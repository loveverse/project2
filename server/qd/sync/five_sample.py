"""低频、串行的 5 分钟样本验证。报告和原始样本与正式数据仓分开保存。"""

from __future__ import annotations

import json
import os
from pathlib import Path

import duckdb
import pandas as pd

from qd.providers import baostock_five as provider
from qd.store.daily_archive import _files
from qd.sync.five_audit import reconcile

SAMPLE = ("600000", "000001", "300750", "688981", "301698", "002731", "000008", "600717")


def daily_sample(root: Path, codes: tuple[str, ...]) -> pd.DataFrame:
    meta = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    if meta["format"] != "qd-daily" or meta["version"] != 1 or not meta["audit"]["complete"]:
        raise ValueError("需要已通过核验的日 K 清单")
    files = _files(root, "daily_bars", meta["partitions"]["daily_bars"])
    with duckdb.connect(":memory:") as c:
        return c.execute(
            "SELECT * FROM read_parquet(?) WHERE code IN (SELECT unnest(?)) ORDER BY code,date",
            [files, list(codes)],
        ).df()


def summarize(daily: pd.DataFrame, raw: pd.DataFrame, meta: dict) -> tuple[dict, pd.DataFrame]:
    code = daily["code"].iloc[0]
    first, last = daily["date"].min(), daily["date"].max()
    bars = provider.normalize(raw, code, first, last)
    days = reconcile(bars, daily)
    valid = days[days["traded"]]
    counts = days["flags"].str.get_dummies(sep="|").sum()
    info = {
        "code": code,
        "source": "baostock",
        "start": first,
        "end": last,
        **meta,
        "rows": len(bars),
        "first_bar": str(bars.ts.min()),
        "last_bar": str(bars.ts.max()),
        "trading_days": len(valid),
        "days_with_bars": int(valid["rows"].gt(0).sum()),
        "missing_days": int(valid["rows"].eq(0).sum()),
        "missing_slots_days": int(valid["missing"].ne("").sum()),
        "duplicates": int(days["duplicates"].sum()),
        "unexpected_days": int(days["unexpected"].ne("").sum()),
        "review_days": int(days["state"].eq("review").sum()),
        "high_low_diff_days": int(
            valid.reindex(columns=["delta_high", "delta_low"]).fillna(0).ne(0).any(axis=1).sum()
        ),
        "flags": {k: int(v) for k, v in counts.items() if k},
    }
    return info, days


def run_sample(root: Path, report: Path, codes=SAMPLE, *, offline=False) -> dict:
    """离线复核只读原始样本；联网时每个请求成功后才保存该股票的分页信息。"""
    codes = tuple(dict.fromkeys(codes))
    if not codes or len(codes) > 30:
        raise ValueError("样本需指定 1 至 30 个不同代码")
    daily = daily_sample(root, codes)
    unknown = set(codes) - set(daily.code)
    if unknown:
        raise ValueError(f"样本不在日线清单中 {sorted(unknown)}")
    report.mkdir(parents=True, exist_ok=True)
    frames, summaries, failures = [], [], []
    if not offline:
        with provider.session() as bs:
            for code in codes:
                ref = daily[daily.code == code]
                try:
                    raw, stats = provider.fetch(bs, code, ref.date.min(), ref.date.max())
                    provider.normalize(raw, code, ref.date.min(), ref.date.max())
                except (provider.SourceError, ValueError, OSError) as exc:
                    failures.append({"code": code, "error": str(exc)})
                    break
                # 同一文件包含原始字段和查询信息，断线后不把旧数据计入本次成功结果。
                raw.attrs.update(stats)
                tmp = report / f"{code}.tmp"
                raw.to_parquet(tmp, index=False, engine="pyarrow", compression="zstd")
                os.replace(tmp, report / f"{code}.parquet")
    for code in codes:
        if failures and code == failures[0]["code"]:
            break
        raw = pd.read_parquet(report / f"{code}.parquet", engine="pyarrow")
        stats = {name: raw.attrs.get(name) for name in ("pages", "seconds", "terminal")}
        info, days = summarize(daily[daily.code == code], raw, stats)
        frames.append(days)
        summaries.append(info)
    if frames:
        stock_days = pd.concat(frames, ignore_index=True)
        stock_days.to_csv(report / "stock-days.csv", index=False)
    else:
        (report / "stock-days.csv").unlink(missing_ok=True)
    result = {
        "requested": list(codes),
        "samples": summaries,
        "failures": failures,
        "source": "baostock",
        "frequency": 5,
        "adjustflag": "3",
        "verified": bool(
            len(summaries) == len(codes)
            and all(i["terminal"] == "end" and not i["review_days"] for i in summaries)
        ),
    }
    (report / "sample.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return result
