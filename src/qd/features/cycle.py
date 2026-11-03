"""情绪周期状态机与市场热度合成。"""

from __future__ import annotations

import json
from typing import Any

import numpy as np
import pandas as pd

from qd.utils.numbers import clamp, rolling_percentile

STAGES = ["冰点", "修复", "启动", "发酵", "高潮", "分歧", "退潮", "混沌"]


def _r(value: Any, default: float) -> float:
    try:
        if value is None:
            return default
        value = float(value)
        if np.isnan(value):
            return default
        return value
    except (TypeError, ValueError):
        return default


def classify(
    row: dict[str, Any],
    regime: dict[str, Any],
    prev3_zt_avg: float,
    premium_3d_peak: float,
) -> tuple[str, float, dict]:
    """按“相对近期中枢”的阈值判定 raw_stage，返回 (stage, score, evidence)。"""
    heat = float(row.get("heat") or 0)
    zt = float(row.get("zt_count") or 0)
    dt = float(row.get("dt_count") or 0)
    broken_rate = float(row.get("broken_rate") or 0)
    seal = float(row.get("seal_rate") or 0)
    promo = float(row.get("promotion_rate_all") or 0)
    premium = float(row.get("prev_zt_median_ret") or 0)
    max_board = float(row.get("max_board") or 0)
    assist = float(row.get("assist_score") or 0)
    anchor_broken = bool(row.get("anchor_broken"))
    max_board_drop = float(row.get("max_board_drop") or 0)
    high_break = float(row.get("theme_leader_break_count") or 0)

    zt_center = _r(regime.get("zt_center_20"), 50.0)
    height_center = _r(regime.get("height_center_20"), 5.0)
    premium_center = _r(regime.get("premium_center_20"), 1.5)
    dt_center = _r(regime.get("dt_center_60"), 12.0)
    broken_center = _r(regime.get("broken_center_60"), 0.25)

    zt_rel = zt / zt_center if zt_center > 0 else 1.0
    height_rel = max_board / height_center if height_center > 0 else 1.0
    dt_rel = dt / dt_center if dt_center > 0 else 1.0
    broken_rel = broken_rate / broken_center if broken_center > 0 else 1.0
    premium_delta = premium - premium_center

    evidence = {
        "heat": round(heat, 2),
        "zt": zt,
        "max_board": max_board,
        "premium": round(premium, 2),
        "dt": dt,
        "broken_rate": round(broken_rate, 4),
        "seal_rate": round(seal, 4),
        "promotion_rate_all": round(promo, 4),
        "assist_score": round(assist, 2),
        "zt_rel": round(zt_rel, 3),
        "height_rel": round(height_rel, 3),
        "premium_delta": round(premium_delta, 3),
        "dt_rel": round(dt_rel, 3),
        "broken_rel": round(broken_rel, 3),
        "anchor_broken": anchor_broken,
        "max_board_drop": max_board_drop,
        "theme_leader_break_count": high_break,
        "thresholds": {
            "zt_center": round(zt_center, 2),
            "height_center": round(height_center, 2),
            "premium_center": round(premium_center, 2),
            "dt_center": round(dt_center, 2),
            "broken_center": round(broken_center, 4),
        },
    }

    # 1 退潮
    if heat < 35 and (anchor_broken or max_board_drop >= 2) and (
        premium < 0 or dt_rel >= 1.6 or broken_rel >= 1.4
    ):
        return "退潮", 80.0, evidence
    # 2 冰点
    if heat <= 25 and zt_rel <= 0.75 and premium <= 0 and dt_rel >= 1.0:
        return "冰点", 75.0, evidence
    # 3 高潮
    if heat >= 80 or (zt_rel >= 1.6 and height_rel >= 1.15) or (
        premium_delta >= 2.0 and zt_rel >= 1.2 and broken_rel <= 1.0
    ):
        return "高潮", 85.0, evidence
    # 4 分歧
    if heat >= 55 and (
        anchor_broken
        or broken_rel >= 1.2
        or (premium_3d_peak - premium) >= 2.5
        or high_break >= 2
    ):
        return "分歧", 78.0, evidence
    # 5 发酵
    if heat >= 60 and height_rel >= 0.85 and assist >= 60 and promo >= 0.35 and zt_rel >= 0.8:
        return "发酵", 82.0, evidence
    # 6 启动
    if (
        heat >= 40
        and (zt >= prev3_zt_avg * 1.2 or zt_rel >= 1.0)
        and seal >= 0.60
        and height_rel >= 0.70
        and premium >= premium_center * 0.6
    ):
        return "启动", 74.0, evidence
    # 7 修复
    if heat >= 25 and premium >= 0 and seal >= 0.50 and heat < 40 and dt_rel <= 1.2:
        return "修复", 68.0, evidence
    return "混沌", 50.0, evidence


def apply_stability(raw: list[str]) -> list[str]:
    """冰点/修复需连续 2 个交易日确认，其余当日生效。"""
    stable: list[str] = []
    for i, stage in enumerate(raw):
        if stage in ("冰点", "修复"):
            # 首日未确认时落到更保守的“混沌”，避免沿用修复的较高仓位上限
            stable.append(stage if i > 0 and raw[i - 1] == stage else "混沌")
        else:
            stable.append(stage)
    return stable


def confidence_of(evidence: dict) -> float:
    checks = [
        evidence.get("heat", 0) >= 55,
        evidence.get("zt_rel", 0) >= 0.8,
        evidence.get("height_rel", 0) >= 0.8,
        evidence.get("premium_delta", 0) >= 0,
        evidence.get("broken_rel", 1) <= 1.2,
        evidence.get("promotion_rate_all", 0) >= 0.30,
    ]
    return round(clamp(sum(checks) / len(checks), 0.3, 1.0), 2)


def position_for_stage(stage: str, caps: dict[str, float]) -> float:
    return float(caps.get(stage, 0.0))


def build_market_stages(market: pd.DataFrame, regime: pd.DataFrame, caps: dict[str, float]) -> pd.DataFrame:
    """补充 heat、raw_stage、stage_stable、stage_score、confidence、position_suggestion。"""
    if market.empty:
        return market.copy()
    df = market.copy().reset_index(drop=True)
    df["date"] = df["date"].astype(str).str[:10]
    if "broken_rate" not in df.columns:
        df["broken_rate"] = df.apply(
            lambda r: r["broken_count"] / (r["zt_count"] + r["broken_count"])
            if (r["zt_count"] + r["broken_count"])
            else 0.0,
            axis=1,
        )

    weights = {
        "zt_count": 0.22,
        "max_board": 0.15,
        "prev_zt_median_ret": 0.18,
        "promotion_rate_all": 0.15,
        "seal_rate": 0.10,
        "total_amount": 0.10,
    }
    pct_cols = {
        col: rolling_percentile(df[col].astype(float), window=60, min_samples=20)
        for col in weights
    }
    loss_pct = rolling_percentile(df["prev_zt_big_loss_ratio"].astype(float), 60, 20)
    broken_pct = rolling_percentile(df["broken_rate"].astype(float), 60, 20)
    heat = (
        0.22 * pct_cols["zt_count"]
        + 0.15 * pct_cols["max_board"]
        + 0.18 * pct_cols["prev_zt_median_ret"]
        + 0.15 * pct_cols["promotion_rate_all"]
        + 0.10 * pct_cols["seal_rate"]
        + 0.10 * df["assist_score"].fillna(0)
        + 0.10 * pct_cols["total_amount"]
        - 0.10 * loss_pct
        - 0.05 * broken_pct
    )
    df["heat"] = heat.clip(0, 100)

    regime_map = (
        {str(r["date"])[:10]: r for _, r in regime.iterrows()} if regime is not None and not regime.empty else {}
    )
    raw_stages, scores, confidences, evidences = [], [], [], []
    zt_series = df["zt_count"].tolist()
    premium_series = df["prev_zt_median_ret"].tolist()
    for i, row in df.iterrows():
        prev3 = zt_series[max(0, i - 3):i]
        prev3_avg = sum(prev3) / len(prev3) if prev3 else float(row["zt_count"])
        peak = max(premium_series[max(0, i - 3):i + 1])
        reg = regime_map.get(str(row["date"]), {})
        stage, score, ev = classify(row.to_dict(), dict(reg) if reg is not None else {}, prev3_avg, peak)
        raw_stages.append(stage)
        scores.append(score)
        confidences.append(confidence_of(ev))
        evidences.append(json.dumps(ev, ensure_ascii=False, default=str))

    df["raw_stage"] = raw_stages
    df["stage_stable"] = apply_stability(raw_stages)
    df["stage"] = df["stage_stable"]
    df["stage_score"] = scores
    df["confidence"] = confidences
    df["position_suggestion"] = df["stage"].map(lambda s: position_for_stage(str(s), caps))
    df["evidence_json"] = evidences
    return df
