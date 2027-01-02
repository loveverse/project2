"""对照固定样本。按日检查完整性，并在同股同日同一时点比较各来源。"""

from __future__ import annotations

import json
import time
from pathlib import Path

import httpx
import pandas as pd

from qd.providers import baostock_five, five_candidates
from qd.sync.five_audit import reconcile
from qd.sync.five_sample import SAMPLE, daily_sample

KEY = ["code", "date"]


def _bars(report, daily, offline):
    """每月只缓存样本的 5 分钟聚合结果。固定快照之外的日期不外推。"""
    months = sorted(set(daily.date.str[:7]))
    monthly = []
    quotes = {"sina": [], "tencent": []}
    bao = []
    with httpx.Client(timeout=30, follow_redirects=True) as client:
        for month in months:
            path = report / f"month-{month}.parquet"
            if not offline:
                bars = five_candidates.month_sample(client, month, SAMPLE)
                bars.to_parquet(path, index=False)
            monthly.append(pd.read_parquet(path))
        for code in SAMPLE:
            ref = daily[daily.code == code]
            raw = pd.read_parquet(report / "verified-sample" / f"{code}.parquet")
            if raw.attrs.get("terminal") != "end":
                raise ValueError(f"{code} BaoStock 分页未确认结束")
            bao.append(baostock_five.normalize(raw, code, ref.date.min(), ref.date.max()))
            for name, samples in quotes.items():
                path = report / f"{name}-{code}.json"
                if not offline:
                    rows = five_candidates.quote_rows(client, name, code)
                    path.write_text(json.dumps(rows), encoding="utf-8")
                    time.sleep(1)
                samples.append(five_candidates.quotes(name, code, json.loads(path.read_text())))
    result = {}
    for name, frames in {"monthly": monthly, "baostock": bao, **quotes}.items():
        frame = pd.concat(frames, ignore_index=True)
        result[name] = frame[frame.date.between(daily.date.min(), daily.date.max())]
    return result


def compare(daily: pd.DataFrame, sources: dict[str, pd.DataFrame]):
    summaries, complete, reports = {}, {}, []
    for name, bars in sources.items():
        days = pd.concat(
            [reconcile(bars[bars.code == code], ref) for code, ref in daily.groupby("code")],
            ignore_index=True,
        )
        reports.append(days.assign(source=name))
        traded = days[days.traded]
        full = traded[
            traded.rows.eq(48)
            & traded.duplicates.eq(0)
            & traded.missing.eq("")
            & traded.unexpected.eq("")
            & ~traded["flags"].str.contains("missing_minutes|invalid_prices")
        ]
        complete[name] = bars.merge(full[KEY], on=KEY, validate="many_to_one")
        diff = full.reindex(columns=["delta_high", "delta_low", "delta_open", "delta_close"]).ne(0)
        summaries[name] = {
            "expected": len(traded),
            "complete": len(full),
            "missing_days": int(traded.rows.eq(0).sum()),
            "first": full.date.min() if len(full) else None,
            "last": full.date.max() if len(full) else None,
            "high_low_diff": int(diff.iloc[:, :2].any(axis=1).sum()),
            "open_close_diff": int(diff.iloc[:, 2:].any(axis=1).sum()),
            "volume_diff_gt_50": int(full.get("delta_volume", pd.Series(dtype=float)).abs().gt(50).sum()),
            "amount_diff_gt_1": int(full.get("delta_amount", pd.Series(dtype=float)).abs().gt(1).sum()),
            "missing_amount": int(full["flags"].str.contains("missing_amount").sum()),
        }
    for name, bars in complete.items():
        if name == "monthly":
            continue
        pair = bars.merge(complete["monthly"], on=[*KEY, "ts"], validate="one_to_one")
        diff = {
            k: (pair[k + "_x"] - pair[k + "_y"]).abs().gt(0.000001)
            for k in ["high", "low", "open", "close", "volume"]
        }
        summaries[name]["vs_monthly"] = {
            "common_bars": len(pair),
            "high_low_diff": int((diff["high"] | diff["low"]).sum()),
            "open_close_diff": int((diff["open"] | diff["close"]).sum()),
            "volume_diff": int(diff["volume"].sum()),
        }
    return summaries, pd.concat(reports, ignore_index=True)


def _check_daily(report, daily, monthly, offline):
    """使用单独拉取的同口径日线复验混合来源的本地量额差异。"""
    if not offline:
        with baostock_five.session() as bs:
            for code, ref in daily.groupby("code"):
                rs = bs.query_history_k_data_plus(
                    baostock_five.baostock_daily._symbol(code),
                    "date,code,open,high,low,close,volume,amount,tradestatus",
                    start_date=ref.date.min(),
                    end_date=ref.date.max(),
                    frequency="d",
                    adjustflag="3",
                )
                if rs.error_code != "0":
                    raise baostock_five.SourceError(f"{code} 日线 {rs.error_msg}")
                rs.get_data().to_csv(report / f"{code}-daily.csv", index=False)
    results = []
    for code, expected in daily.groupby("code"):
        ref = pd.read_csv(report / f"{code}-daily.csv")
        if not ref.code.eq(baostock_five.baostock_daily._symbol(code)).all() or set(ref.date) != set(
            expected.date
        ):
            raise ValueError(f"{code} 辅助日线覆盖异常")
        ref["trade_status"] = ref.tradestatus.map({0: "suspended", 1: "normal"})
        if ref.trade_status.isna().any():
            raise ValueError(f"{code} 未知交易状态")
        results.append(reconcile(monthly[monthly.code == code], ref.assign(code=code, source="baostock")))
    check = pd.concat(results, ignore_index=True)
    check.to_csv(report / "monthly-vs-daily.csv", index=False)
    return {
        "matched": int(check.state.eq("matched").sum()),
        "suspended": int(check.state.eq("suspended").sum()),
        "review": int(check.state.eq("review").sum()),
        "max_amount_difference": float(check.delta_amount.abs().max())
        if check.traded.any() and "delta_amount" in check
        else None,
    }


def run_compare(root: Path, report: Path, *, offline: bool):
    daily = daily_sample(root, SAMPLE)
    if set(daily.code) != set(SAMPLE) or set(daily.date.str[:4]) != {"2026"}:
        raise ValueError("本次对照实验仅支持 2026 年的固定样本")
    sources = _bars(report, daily, offline)
    summaries, detail = compare(daily, sources)
    auxiliary = _check_daily(report, daily, sources["monthly"], offline)
    detail.to_csv(report / "comparison-days.csv", index=False)
    result = {
        "dataset": five_candidates.DATASET,
        "revision": five_candidates.REVISION,
        "sources": summaries,
        "monthly_vs_baostock_daily": auxiliary,
    }
    (report / "comparison.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result
