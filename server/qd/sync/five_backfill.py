"""本机候选分区与逐股票日对账。严格区分覆盖完整和量价一致。"""

from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import duckdb
import httpx

from qd.providers.five_monthly import DATASET, REVISION, atomic_json, catalog, download
from qd.store.daily_archive import _check_file, _encode, _files, _path
from qd.sync.five_audit import SLOTS

VERSION = 1


def _clock(c):
    # 上海时间。第一段共六个观测，09:30 的集合竞价与 09:31–09:35 合并。
    records = [("0930", 0, 32)]
    for slot, end in enumerate(SLOTS):
        minute = int(end[:2]) * 60 + int(end[3:])
        for i in range(5):
            t = minute - 4 + i
            records.append((f"{t // 60:02d}{t % 60:02d}", slot, 1 << i))
    c.execute("CREATE TEMP TABLE clock(t VARCHAR, slot UTINYINT, mask UTINYINT)")
    c.executemany("INSERT INTO clock VALUES (?,?,?)", records)
    c.execute("CREATE TEMP TABLE ends(slot UTINYINT, ending VARCHAR)")
    c.executemany("INSERT INTO ends VALUES (?,?)", list(enumerate(SLOTS)))


def aggregate(c, raw: Path, files: list[str]):
    """分组计数和位掩码同时核对，避免缺一分钟恰好被另一分钟重复抵消。"""
    # 无成交的开盘占位不参与价格；15:00 即便零量仍保留源端收盘价及对应高低价。
    _clock(c)
    c.execute("CREATE TEMP TABLE daily AS SELECT * FROM read_parquet(?)", [files])
    c.execute(
        """
        CREATE TEMP TABLE bars AS
        WITH ticks AS (
            SELECT code, date::VARCHAR AS date, slot, mask, time, open, high, low, close, volume, money,
                time='0930' AND volume=0 AND money=0 AND open=0 AND high=0 AND low=0 AS empty_auction,
                CASE WHEN volume>0 THEN time END AS seq
            FROM read_parquet(?) LEFT JOIN clock ON time=t
            WHERE date BETWEEN (SELECT min(date)::DATE FROM daily) AND (SELECT max(date)::DATE FROM daily)
        )
        SELECT code,date,slot,
            coalesce(arg_min(open,seq),arg_min(open,time) FILTER (WHERE NOT empty_auction)) AS open,
            coalesce(max(high) FILTER (WHERE volume>0 OR time='1500'),max(high) FILTER (WHERE NOT empty_auction)) AS high,
            coalesce(min(low) FILTER (WHERE volume>0 OR time='1500'),min(low) FILTER (WHERE NOT empty_auction)) AS low,
            arg_max(close,time) AS close,
            sum(volume)::BIGINT AS volume, sum(money)::BIGINT AS amount,
            count(*)::INTEGER AS n, bit_or(mask) AS seen, bool_or(empty_auction) AS empty_auction,
            bool_or(NOT coalesce(empty_auction OR (low>0 AND high>=open AND high>=close
                AND low<=open AND low<=close AND volume>=0 AND money>=0
                AND (volume>0 OR money=0)),false)) AS invalid
        FROM ticks GROUP BY code,date,slot ORDER BY date,code,slot
    """,
        [str(raw)],
    )
    bad = c.execute("""
        SELECT code,date,slot FROM bars WHERE slot IS NULL OR date IS NULL OR code IS NULL
          OR date NOT IN (SELECT date FROM daily) LIMIT 1
    """).fetchone()
    if bad:
        raise ValueError(f"原始数据存在异常时段、日期或代码 {bad}")
    c.execute("""
        CREATE TEMP TABLE stock_days AS
        WITH g AS (
            SELECT code,date,count(*) AS slots,sum(n)::INTEGER AS input_rows,
                sum(n-bit_count(seen))::INTEGER AS duplicates,
                bool_or(empty_auction) AS empty_auction,
                string_agg(ending,'|' ORDER BY slot) FILTER (
                    WHERE seen<>if(slot=0,63,31) OR n<>bit_count(seen)) AS incomplete,
                string_agg(ending,'|' ORDER BY slot) FILTER (WHERE invalid OR close>high OR close<low OR open>high OR open<low) AS invalid_slots,
                arg_min(open,slot) FILTER (WHERE volume>0) AS open,
                max(high) FILTER (WHERE volume>0) AS high, min(low) FILTER (WHERE volume>0) AS low,
                arg_max(close,slot) AS close,
                sum(volume)::BIGINT AS volume,sum(amount)::BIGINT AS amount
            FROM bars JOIN ends USING(slot) GROUP BY code,date
        ), joined AS (
            SELECT code,date,d.source AS daily_source,d.trade_status,
                coalesce(d.volume>0 AND d.trade_status<>'suspended',false) AS traded,
                d.code IS NULL AS extra, coalesce(g.slots,0) AS slots, coalesce(input_rows,0) AS input_rows,
                duplicates,empty_auction,incomplete,invalid_slots,
                g.volume AS volume,g.amount AS amount,
                round(g.open-d.open,6) AS delta_open, round(g.high-d.high,6) AS delta_high,
                round(g.low-d.low,6) AS delta_low, round(g.close-d.close,6) AS delta_close,
                g.volume-d.volume AS delta_volume,round(g.amount-d.amount,6) AS delta_amount
            FROM daily d FULL JOIN g USING(code,date)
        ), missing AS (
            SELECT j.code,j.date,string_agg(e.ending,'|' ORDER BY e.slot) AS missing_slots
            FROM (SELECT * FROM joined WHERE traded AND slots<48) j CROSS JOIN ends e
            ANTI JOIN bars b ON j.code=b.code AND j.date=b.date AND e.slot=b.slot
            GROUP BY j.code,j.date
        )
        SELECT *, CASE
            WHEN extra THEN 'extra'
            WHEN NOT traded AND (volume>0 OR amount>0) THEN 'unexpected_trade'
            WHEN NOT traded AND trade_status='suspended' THEN 'suspended'
            WHEN NOT traded THEN 'daily_zero_volume'
            WHEN slots<>48 OR incomplete IS NOT NULL THEN 'gap'
            WHEN invalid_slots IS NOT NULL OR coalesce(volume,0)<=0 THEN 'invalid'
            WHEN delta_open<>0 OR delta_high<>0 OR delta_low<>0 OR delta_close<>0 THEN 'price'
            WHEN abs(delta_volume)>50 OR abs(delta_amount)>1 THEN 'quantity'
            WHEN delta_volume<>0 THEN 'small_volume_diff'
            ELSE 'matched' END AS state
        FROM joined LEFT JOIN missing USING(code,date) ORDER BY date,code
    """)
    c.execute("""
        CREATE TEMP VIEW candidate AS
        SELECT b.code,b.date,cast(b.date || ' ' || e.ending AS TIMESTAMP) AS ts,
               b.open,b.high,b.low,b.close,b.volume,b.amount
        FROM bars b JOIN ends e USING(slot) JOIN stock_days s USING(code,date)
        WHERE s.traded AND s.state NOT IN ('gap','invalid')
    """)


def _table(c, query, params=None):
    cursor = c.sql(query, params=params or [])
    return cursor.to_arrow_table() if hasattr(cursor, "to_arrow_table") else cursor.fetch_arrow_table()


def write_days(c, out, days, keys, progress):
    with TemporaryDirectory(dir=out) as tmp:
        for day in days:
            entry = {"key": keys[day]}
            for name, order in (("candidate", "code,ts"), ("stock_days", "code")):
                table = _table(c, f"SELECT * FROM {name} WHERE date=? ORDER BY {order}", [day])
                part = _encode(name, day, table, Path(tmp))
                dest = out / part["path"]
                dest.parent.mkdir(exist_ok=True)
                os.replace(Path(tmp) / part["path"], dest)
                entry[name] = part
            progress[day] = entry
            atomic_json(out / "progress.json", progress)


def reusable(out, day, entry, key):
    if not entry or entry.get("key") != key:
        return False
    try:
        for name in ("candidate", "stock_days"):
            part = entry[name]
            if part["path"] != _path(name, day, part["sha256"]):
                return False
            _check_file(out, part)
    except (KeyError, OSError, ValueError):
        return False
    return True


def summarize(out, progress):
    reports = [str(out / part["stock_days"]["path"]) for part in progress.values()]
    with duckdb.connect(config={"threads": 4}) as c:
        c.read_parquet(reports).create_view("checks")
        states = dict(c.sql("SELECT state,count(*) FROM checks GROUP BY state").fetchall())
        row = c.sql("""
            SELECT count(DISTINCT code) FILTER (WHERE NOT extra) AS codes,
                count(*) FILTER (WHERE NOT extra) AS expected_days,
                sum(traded)::BIGINT AS traded_days, sum(input_rows)::BIGINT AS minute_rows,
                sum(empty_auction)::BIGINT AS empty_auctions, sum(duplicates)::BIGINT AS duplicates,
                count(*) FILTER (WHERE traded AND (incomplete IS NOT NULL OR slots<>48)) AS gaps,
                count(*) FILTER (WHERE traded AND (delta_open<>0 OR delta_close<>0
                    OR delta_high<>0 OR delta_low<>0)) AS price_diff,
                count(*) FILTER (WHERE traded AND abs(delta_volume)>50) AS volume_diff_gt_50,
                count(*) FILTER (WHERE traded AND abs(delta_amount)>1) AS amount_diff_gt_1
            FROM checks
        """)
        totals = dict(zip(row.columns, row.fetchall()[0]))
        c.sql("""
            SELECT * FROM checks WHERE state NOT IN ('matched','suspended','small_volume_diff')
            ORDER BY date,code
        """).write_csv(str(out / "review.tmp"), header=True)
        os.replace(out / "review.tmp", out / "review.csv")
        c.sql("""
            SELECT daily_source,state,count(*) AS stock_days FROM checks
            GROUP BY daily_source,state ORDER BY daily_source,state
        """).write_csv(str(out / "sources.tmp"), header=True)
        os.replace(out / "sources.tmp", out / "sources.csv")
    totals["rows"] = sum(part["candidate"]["rows"] for part in progress.values())
    totals["bytes"] = sum(part["candidate"]["bytes"] for part in progress.values())
    totals["audit_bytes"] = sum(part["stock_days"]["bytes"] for part in progress.values())
    totals["coverage_complete"] = (
        totals["rows"] == totals["traded_days"] * 48
        and not totals["gaps"]
        and not ({"invalid", "extra", "unexpected_trade"} & states.keys())
    )
    return {"states": states, **totals}


def run(root: Path, out: Path, *, offline=False, recheck=(), notify=print):
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    if manifest["format"] != "qd-daily" or manifest["version"] != 1 or not manifest["audit"]["complete"]:
        raise ValueError("日线清单未通过验证")
    if root.resolve() == out.resolve() or root.resolve() in out.resolve().parents:
        raise ValueError("候选数据须保存在正式数据仓外")
    daily = manifest["partitions"]["daily_bars"]
    _files(root, "daily_bars", daily)
    if set(recheck) - daily.keys():
        raise ValueError("指定的复查日期不在日线清单中")
    months = sorted({day[:7] for day in daily})
    tmp = out / "tmp"
    tmp.mkdir(exist_ok=True, parents=True)
    counts = {"catalog": 0, "files": 0, "bytes": 0}
    # DuckDB 文件锁防止同一候选目录被多个进程同时更新。行情表只存在于临时连接。
    with (
        duckdb.connect(str(out / "writer.duckdb")),
        httpx.Client(timeout=60, follow_redirects=True) as client,
    ):
        checkpoint = out / "progress.json"
        progress = json.loads(checkpoint.read_text(encoding="utf-8")) if checkpoint.exists() else {}
        if offline and not (out / f"{REVISION}.json").exists():
            raise ValueError("本地没有源文件清单")
        entries = catalog(client, out, counts)
        for month in months:
            if month not in entries:
                raise ValueError(f"固定快照未提供 {month}")
            days = sorted(day for day in daily if day.startswith(month))
            keys = {d: [VERSION, REVISION, entries[month]["sha256"], daily[d]["sha256"]] for d in days}
            todo = [d for d in days if d in recheck or not reusable(out, d, progress.get(d), keys[d])]
            if not todo:
                continue
            if offline:
                raise ValueError(f"{todo[0]} 分区缺失或校验错误，需联网重建")
            notify(f"{month} 处理 {len(todo)} 个交易日")
            raw = download(client, tmp, month, entries[month], counts)
            with duckdb.connect(
                config={"threads": 4, "memory_limit": "1200MB", "temp_directory": str(tmp / "spill")}
            ) as c:
                aggregate(c, raw, [str(root / daily[d]["path"]) for d in days])
                write_days(c, out, todo, keys, progress)
                notify(
                    f"{month} {dict(c.sql('SELECT state,count(*) FROM stock_days GROUP BY state').fetchall())}"
                )
            raw.unlink()
        current = {d: progress[d] for d in sorted(daily)}
        totals = summarize(out, current)
        result = {
            "dataset": DATASET,
            "revision": REVISION,
            "version": VERSION,
            "frequency": 5,
            "timezone": "Asia/Shanghai",
            "status": "candidate",
            "days": len(current),
            "summary": totals,
            "partitions": current,
        }
        if totals["expected_days"] != manifest["audit"]["expected_stock_days"]:
            raise ValueError("核验明细与预期股票日数不一致")
        if (
            not (out / "candidate.json").exists()
            or json.loads((out / "candidate.json").read_text()) != result
        ):
            atomic_json(out / "candidate.json", result)
        return {"summary": totals, "requests": counts}
