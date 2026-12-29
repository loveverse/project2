"""阶段画像：按情绪阶段统计指标分布与阈值分位，并落库 stage_profile。"""

from __future__ import annotations

import json
from typing import Any

import numpy as np
import pandas as pd

from qd.features.cycle import STAGES

PROFILE_METRICS = [
    "zt_count", "max_board", "prev_zt_median_ret", "promotion_rate_all",
    "broken_rate", "assist_score", "heat", "dt_count", "seal_rate",
    "prev_zt_big_loss_ratio",
]

PROFILE_COLS = ["version", "stage", "metrics_json", "weights_json", "samples", "effective_date"]


def _quantiles(
    values: pd.Series,
    qs: tuple[float, ...] = (0.10, 0.15, 0.20, 0.25, 0.50, 0.75, 0.80, 0.90),
) -> dict[str, float]:
    arr = pd.to_numeric(values, errors="coerce").dropna()
    if arr.empty:
        return {f"p{int(q * 100)}": 0.0 for q in qs}
    return {f"p{int(q * 100)}": round(float(np.percentile(arr.to_numpy(), q * 100)), 4) for q in qs}


def build_stage_profile(market: pd.DataFrame, as_of: str, min_samples: int = 5) -> dict[str, Any]:
    """只使用 date <= as_of 的数据；样本不足的阶段返回空 metrics。"""
    if market is None or market.empty:
        return {"date": str(as_of)[:10], "stages": {}, "max_date": ""}
    df = market.copy()
    df["date"] = df["date"].astype(str).str[:10]
    df = df[df["date"] <= str(as_of)[:10]].sort_values("date").reset_index(drop=True)
    if df.empty:
        return {"date": str(as_of)[:10], "stages": {}, "max_date": ""}
    for col in PROFILE_METRICS + ["stage"]:
        if col not in df.columns:
            df[col] = 0
    df["stage"] = df["stage"].astype(str)

    stages: dict[str, dict[str, Any]] = {}
    for stage in STAGES:
        rows = df[df["stage"] == stage]
        if len(rows) < min_samples:
            stages[stage] = {"samples": int(len(rows)), "metrics": {}, "thresholds": {}, "ready": False}
            continue
        metrics = {col: _quantiles(rows[col]) for col in PROFILE_METRICS}
        thresholds = {
            "heat_high": metrics["heat"]["p80"],
            "heat_low": metrics["heat"]["p15"],
            "zt_high": metrics["zt_count"]["p80"],
            "zt_low": metrics["zt_count"]["p20"],
            "height_high": metrics["max_board"]["p80"],
            "premium_low": metrics["prev_zt_median_ret"]["p20"],
            "broken_high": metrics["broken_rate"]["p80"],
            "loss_high": metrics["prev_zt_big_loss_ratio"]["p80"],
            "assist_low": metrics["assist_score"]["p20"],
        }
        stages[stage] = {"samples": int(len(rows)), "metrics": metrics, "thresholds": thresholds, "ready": True}

    return {
        "date": str(as_of)[:10],
        "max_date": str(df["date"].max()),
        "stages": stages,
    }


def persist_profile(db, version: str, profile: dict[str, Any], weights: dict[str, Any], effective_date: str) -> int:
    """把阶段画像与权重画像写入 stage_profile（同版本覆盖）。"""
    rows = []
    for stage, payload in (profile.get("stages") or {}).items():
        rows.append(
            {
                "version": version,
                "stage": stage,
                "metrics_json": json.dumps(payload.get("metrics") or {}, ensure_ascii=False, default=str),
                "weights_json": json.dumps((weights or {}).get(stage) or {}, ensure_ascii=False, default=str),
                "samples": int(payload.get("samples") or 0),
                "effective_date": str(effective_date)[:10],
            }
        )
    if not rows:
        return 0
    return db.upsert("stage_profile", pd.DataFrame(rows), PROFILE_COLS)


def stage_metrics(profile: dict[str, Any], stage: str) -> dict[str, Any]:
    return ((profile.get("stages") or {}).get(stage) or {}).get("metrics") or {}
