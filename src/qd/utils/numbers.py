"""数值工具：涨停价四舍五入、分位、归一化、安全除法。"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Iterable

import numpy as np


def round_price(value: float) -> float:
    """价格按分四舍五入（A 股交易所口径）。"""
    return float(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def limit_prices(preclose: float, pct: float) -> tuple[float, float]:
    if preclose <= 0:
        return 0.0, 0.0
    up = round_price(preclose * (1 + pct))
    down = round_price(preclose * (1 - pct))
    return up, max(down, 0.0)


def safe_div(a: float, b: float, default: float = 0.0) -> float:
    try:
        if b == 0 or b is None or a is None:
            return default
        if np.isnan(a) or np.isnan(b):
            return default
        return float(a) / float(b)
    except (TypeError, ValueError, ZeroDivisionError):
        return default


def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    if value is None or (isinstance(value, float) and np.isnan(value)):
        return low
    return max(low, min(high, float(value)))


def percentile_rank(series: Iterable[float], value: float, min_samples: int = 20) -> float:
    """value 在 series 中的分位（0–100）；样本不足返回 50。"""
    arr = np.asarray([x for x in series if x is not None and not np.isnan(x)], dtype=float)
    if arr.size < min_samples:
        return 50.0
    return float((arr <= value).mean() * 100)


def rolling_percentile(series, window: int = 60, min_samples: int = 20):
    """返回每个点相对自身过去 window（不含当日）的分位；样本不足为 50。"""
    import pandas as pd

    s = pd.Series(series, dtype="float64")
    out = []
    values = s.to_numpy()
    for i, value in enumerate(values):
        start = max(0, i - window)
        hist = values[start:i]
        hist = hist[~np.isnan(hist)]
        if hist.size < min_samples or np.isnan(value):
            out.append(50.0)
        else:
            out.append(float((hist <= value).mean() * 100))
    return pd.Series(out, index=s.index)


def pct_change(current: float, base: float, default: float = 0.0) -> float:
    if not base:
        return default
    return (current / base - 1) * 100
