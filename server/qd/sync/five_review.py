"""复查较大的量价差异。仅使用额外日 K 作为旁证，不拼接或改写分钟线。"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import duckdb

from qd.providers import baostock_daily, baostock_five
from qd.providers.five_monthly import atomic_json, digest
from qd.store.daily_archive import _files

FIELDS = "date,code,open,high,low,close,volume,amount,tradestatus"


def _fetch(directory, codes, start, end):
    if not codes:
        return
    with baostock_five.session() as bs:
        for code in codes:
            symbol = baostock_daily._symbol(code)
            rs = bs.query_history_k_data_plus(
                symbol, FIELDS, start_date=start, end_date=end, frequency="d", adjustflag="3"
            )
            if rs.error_code != "0":
                raise baostock_five.SourceError(f"{code} {rs.error_msg}")
            frame = rs.get_data()
            if frame.empty or not frame.code.eq(symbol).all() or frame.date.duplicated().any():
                raise ValueError(f"{code} 辅助日线缺失或不唯一")
            frame.code = code
            for column in ("open", "high", "low", "close", "volume", "amount"):
                frame[column] = frame[column].replace("", None).astype(float)
            tmp = directory / f"{code}.tmp"
            frame.to_parquet(tmp, index=False)
            os.replace(tmp, directory / f"{code}.parquet")
            time.sleep(0.15)


def review(c, daily, out, *, offline):
    """checks 包含逐日差值，daily 是同版本日 K。仅对例外下载日线。"""
    folder = out / "daily-check"
    folder.mkdir(exist_ok=True)
    c.read_parquet(daily).create_view("daily")
    c.execute("""
        CREATE TEMP TABLE exceptions AS
        SELECT s.*, round(d.open+s.delta_open,6) AS minute_open,
               round(d.high+s.delta_high,6) AS minute_high,
               round(d.low+s.delta_low,6) AS minute_low,
               round(d.close+s.delta_close,6) AS minute_close
        FROM checks s LEFT JOIN daily d USING(code,date)
        WHERE state NOT IN ('matched','suspended','small_volume_diff')
    """)
    pending = c.sql("""
        SELECT DISTINCT e.code FROM exceptions e WHERE NOT extra ORDER BY e.code
    """).fetchall()
    start, end = c.sql("SELECT min(date),max(date) FROM daily").fetchall()[0]
    missing = [code for (code,) in pending if not (folder / f"{code}.parquet").is_file()]
    if not offline:
        _fetch(folder, missing, start, end)
    paths = [str(folder / f"{code}.parquet") for (code,) in pending if (folder / f"{code}.parquet").exists()]
    if paths:
        c.read_parquet(paths).create_view("reference_daily")
    else:
        c.execute("CREATE TEMP VIEW reference_daily AS SELECT *,NULL AS tradestatus FROM daily WHERE false")
    c.execute("""
        CREATE TEMP TABLE results AS
        SELECT e.*,r.tradestatus,round(minute_close-r.close,6) AS ref_close_diff,
            e.volume-r.volume AS ref_volume_diff,round(e.amount-r.amount,6) AS ref_amount_diff,
            CASE WHEN r.code IS NULL THEN 'missing_reference'
                 WHEN e.state='daily_zero_volume' AND r.tradestatus='0'
                      AND coalesce(e.volume,0)=0 AND coalesce(e.amount,0)=0 THEN 'reference_suspended'
                 WHEN e.state IN ('price','quantity') AND r.tradestatus='1'
                      AND minute_open=r.open AND minute_high=r.high AND minute_low=r.low
                      AND minute_close=r.close AND e.volume=r.volume AND abs(e.amount-r.amount)<=1
                      THEN 'reference_match'
                 ELSE 'unresolved' END AS verdict
        FROM exceptions e LEFT JOIN reference_daily r USING(code,date)
        ORDER BY e.date,e.code
    """)
    if (
        c.sql("SELECT count(*) FROM results").fetchall()
        != c.sql("SELECT count(*) FROM exceptions").fetchall()
    ):
        raise ValueError("辅助日线存在重复记录")
    for name, where in (
        ("cross-check", ""),
        ("unresolved", "WHERE verdict IN ('unresolved','missing_reference')"),
    ):
        c.sql(f"SELECT * FROM results {where} ORDER BY date,code").write_csv(
            str(out / f"{name}.tmp"), header=True
        )
        os.replace(out / f"{name}.tmp", out / f"{name}.csv")
    return dict(c.sql("SELECT verdict,count(*) FROM results GROUP BY verdict").fetchall())


def cross_check(root: Path, out: Path, *, offline=False):
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    daily = manifest["partitions"]["daily_bars"]
    candidate = json.loads((out / "candidate.json").read_text(encoding="utf-8"))
    parts = candidate["partitions"]
    if set(daily) != set(parts) or any(parts[d]["key"][-1] != daily[d]["sha256"] for d in daily):
        raise ValueError("日线版本已变化，请先重新运行 five-backfill")
    from qd.sync.five_backfill import reusable

    if not all(reusable(out, d, entry, entry["key"]) for d, entry in parts.items()):
        raise ValueError("候选分区校验失败")
    with duckdb.connect(config={"threads": 4}) as c:
        c.read_parquet([str(out / part["stock_days"]["path"]) for part in parts.values()]).create_view(
            "checks"
        )
        counts = review(c, _files(root, "daily_bars", daily), out, offline=offline)
    result = {"candidate_sha256": digest(out / "candidate.json"), "exceptions": counts,
              "unresolved_sha256": digest(out / "unresolved.csv")}
    atomic_json(out / "cross-check.json", result)
    return result
