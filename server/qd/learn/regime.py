"""市场 regime：20/60 日中枢、跟随与状态标签。

用途：
1. 情绪阶段判定时提供相对阈值，解决“最高板从 7 板变 6 板”的语义漂移；
2. 自适应校准中的漂移检测（当前高度/涨停数相对近期中枢的比率）。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from qd.utils.numbers import safe_div


def _state(ratio: float, low: float, high: float) -> str:
    if ratio >= high:
        return "高"
    if ratio <= low:
        return "低"
    return "中"


def compute_regime(
    market: pd.DataFrame,
    short: int = 20,
    long: int = 60,
    ewma_halflife: tuple[int, int] = (10, 20),
    thresholds: tuple[float, float] = (0.85, 1.15),
) -> pd.DataFrame:
    """输入 market_daily 基础指标，输出 regime_daily。"""
    if market.empty:
        return pd.DataFrame()
    df = market.copy()
    df["date"] = df["date"].astype(str).str[:10]
    df = df.sort_values("date").reset_index(drop=True)
    low, high = thresholds

    for col in ("max_board", "zt_count", "prev_zt_median_ret", "dt_count", "broken_rate", "total_amount"):
        df[col] = pd.to_numeric(df.get(col, 0), errors="coerce").fillna(0.0)

    out = pd.DataFrame({"date": df["date"]})
    for col, name in (
        ("max_board", "height"),
        ("zt_count", "zt"),
        ("prev_zt_median_ret", "premium"),
    ):
        out[f"{name}_center_{short}"] = df[col].rolling(short, min_periods=max(5, short // 4)).median()
        out[f"{name}_center_{long}"] = df[col].rolling(long, min_periods=max(10, long // 4)).median()
    out["dt_center_60"] = df["dt_count"].rolling(long, min_periods=max(10, long // 4)).median()
    out["broken_center_60"] = df["broken_rate"].rolling(long, min_periods=max(10, long // 4)).median()

    out["height_ratio"] = [
        safe_div(v, c, 1.0) if c else 1.0 for v, c in zip(df["max_board"], out[f"height_center_{short}"])
    ]
    out["zt_ratio"] = [
        safe_div(v, c, 1.0) if c else 1.0 for v, c in zip(df["zt_count"], out[f"zt_center_{short}"])
    ]
    out["premium_ratio"] = [
        (v - c) if pd.notna(c) else 0.0 for v, c in zip(df["prev_zt_median_ret"], out[f"premium_center_{short}"])
    ]
    amount_center = df["total_amount"].rolling(short, min_periods=max(5, short // 4)).median()
    out["amount_ratio"] = [safe_div(v, c, 1.0) if c else 1.0 for v, c in zip(df["total_amount"], amount_center)]

    out["height_state"] = out["height_ratio"].map(lambda x: _state(float(x), low, high))
    out["amount_state"] = out["amount_ratio"].map(lambda x: _state(float(x), low, high))
    out["premium_state"] = np.select(
        [out["premium_ratio"] >= 1.0, out["premium_ratio"] <= -1.0],
        ["强", "弱"],
        default="中",
    )

    out["ewma_height"] = df["max_board"].ewm(halflife=ewma_halflife[0], adjust=False).mean()
    out["ewma_zt"] = df["zt_count"].ewm(halflife=ewma_halflife[0], adjust=False).mean()
    out["ewma_premium"] = df["prev_zt_median_ret"].ewm(halflife=ewma_halflife[1], adjust=False).mean()
    return out
