"""次日情绪情景预测：历史 stage+heat 分桶的转移概率与指标区间。

只使用 as_of 及以前的数据；预测是概率区间，不做确定性承诺。
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd

_RANK = {"退潮": -1.0, "冰点": 0.0, "修复": 1.0, "混沌": 1.5, "启动": 2.0, "发酵": 3.0, "分歧": 3.5, "高潮": 4.0}
_DIRECTIONS = ("升温", "延续", "降温")
_HEAT_WIDTH = 20.0


def direction(prev: str, nxt: str) -> str:
    if prev == nxt:
        return "延续"
    if nxt in ("退潮", "冰点"):
        return "降温"
    if nxt == "分歧" and prev in ("高潮", "发酵", "启动"):
        return "降温"
    if prev in ("分歧", "退潮") and nxt in ("冰点", "混沌"):
        return "降温"
    if prev == "混沌":
        return "延续"
    if nxt == "混沌":
        return "降温"
    return "升温" if _RANK.get(nxt, 2.0) > _RANK.get(prev, 2.0) else "降温"


def heat_bucket(heat: float, width: float = _HEAT_WIDTH) -> str:
    heat = max(0.0, min(99.999, float(heat or 0.0)))
    lo = int(math.floor(heat / width) * width)
    return f"{lo}-{lo + int(width)}"


def _quantiles(values: list[float]) -> tuple[float, float, float]:
    if not values:
        return 0.0, 0.0, 0.0
    arr = np.asarray(values, dtype=float)
    p25, p50, p75 = np.percentile(arr, [25, 50, 75])
    return round(float(p25), 2), round(float(p50), 2), round(float(p75), 2)


def _probabilities(dirs: list[str]) -> dict[str, float]:
    n = len(dirs)
    counts = {d: sum(1 for x in dirs if x == d) for d in _DIRECTIONS}
    denom = n + 1.5
    return {d: round((counts[d] + 0.5) / denom, 4) for d in _DIRECTIONS}


def compute_forecast(market: pd.DataFrame, as_of: str, min_samples: int = 20) -> dict[str, Any]:
    """返回次日情景：阶段方向概率、涨停家数与溢价区间。"""
    if market is None or market.empty:
        raise ValueError("market_daily 为空，无法预测")
    df = market.copy()
    df["date"] = df["date"].astype(str).str[:10]
    df = df[df["date"] <= str(as_of)[:10]].sort_values("date").reset_index(drop=True)
    if df.empty:
        raise ValueError(f"{as_of} 之前无 market_daily 数据")
    for col in ("stage", "heat", "zt_count", "prev_zt_median_ret"):
        if col not in df.columns:
            df[col] = 0.0
    cur = df.iloc[-1]
    cur_stage = str(cur["stage"])
    cur_bucket = heat_bucket(cur["heat"])

    pairs: list[dict] = []
    for i in range(len(df) - 1):
        a, b = df.iloc[i], df.iloc[i + 1]
        pairs.append(
            {
                "stage": str(a["stage"]),
                "bucket": heat_bucket(a["heat"]),
                "dir": direction(str(a["stage"]), str(b["stage"])),
                "zt": float(b["zt_count"] or 0),
                "premium": float(b["prev_zt_median_ret"] or 0),
                "next_stage": str(b["stage"]),
            }
        )

    def pick(mode: str) -> list[dict]:
        if mode == "stage_bucket":
            return [p for p in pairs if p["stage"] == cur_stage and p["bucket"] == cur_bucket]
        if mode == "stage":
            return [p for p in pairs if p["stage"] == cur_stage]
        return pairs

    fallback = "stage_bucket"
    sample = pick(fallback)
    if len(sample) < min_samples:
        fallback = "stage"
        sample = pick(fallback)
        if len(sample) < min_samples:
            fallback = "all"
            sample = pick(fallback)

    dirs = [p["dir"] for p in sample]
    probs = _probabilities(dirs)
    zt_q = _quantiles([p["zt"] for p in sample])
    prem_q = _quantiles([p["premium"] for p in sample])
    return {
        "date": str(as_of)[:10],
        "stage": cur_stage,
        "heat": round(float(cur["heat"] or 0), 2),
        "bucket": cur_bucket,
        "fallback": fallback,
        "samples": len(sample),
        "stage_up_prob": probs["升温"],
        "stage_flat_prob": probs["延续"],
        "stage_down_prob": probs["降温"],
        "zt_p25": zt_q[0],
        "zt_p50": zt_q[1],
        "zt_p75": zt_q[2],
        "premium_p25": prem_q[0],
        "premium_p50": prem_q[1],
        "premium_p75": prem_q[2],
        "next_stage_top": max(
            {s: sum(1 for p in sample if p["next_stage"] == s) for s in set(p["next_stage"] for p in sample)}.items(),
            key=lambda kv: kv[1],
        )[0]
        if sample
        else "",
    }


FORECAST_COLS = [
    "date", "stage_up_prob", "stage_flat_prob", "stage_down_prob",
    "zt_p25", "zt_p50", "zt_p75", "premium_p25", "premium_p50", "premium_p75", "samples",
]


def save_forecast(db, forecast: dict[str, Any]) -> int:
    row = {k: forecast.get(k) for k in FORECAST_COLS}
    return db.upsert("cycle_forecast", pd.DataFrame([row]), FORECAST_COLS)
