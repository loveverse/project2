"""上涨异动反算。矩阵按交易日 × 股票排列，一次处理同一板块的全部股票。"""

from __future__ import annotations

import numpy as np


def limit_prices(preclose: np.ndarray, limit_pct) -> tuple[np.ndarray, np.ndarray]:
    """涨跌停价按分四舍五入。用整数分避免 10.05 × 1.10 等半分边界误差。"""
    cents = np.rint(preclose * 100)
    upper = np.maximum(cents + 1, np.floor((cents * (100 + limit_pct) + 50) / 100))
    lower = np.minimum(cents - 1, np.floor((cents * (100 - limit_pct) + 50) / 100))
    return lower / 100, upper / 100


def _events(
    growth: np.ndarray, index_before: np.ndarray, index_close: np.ndarray,
    threshold: np.ndarray, repeat: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """用历史收盘估算公告重算点。普通、严重各自重算，同一轮只记一次。"""
    n, size = index_close.shape
    normal_start = np.zeros(size, dtype=int)
    severe_start = np.zeros(size, dtype=int)
    events = np.zeros((n, size), dtype=np.int8)
    days = np.arange(n)[:, None]

    for end in range(n):
        start = max(0, end - 29)
        window = slice(start, end + 1)
        deviation = 100 * (
            growth[end + 1] / growth[window] - index_close[end] / index_before[window]
        )
        deviation = np.round(deviation, 9)
        ordinary = (days[window][-3:] >= normal_start) & (np.abs(deviation[-3:]) >= threshold[end])
        hit = ordinary.any(axis=0)
        events[end] = np.where(hit, np.sign(np.where(ordinary, deviation[-3:], 0).sum(axis=0)), 0)
        normal_start[hit] = end + 1

        # 既往下跌严重异动也会重置严重偏离窗口。
        active = days[window] >= severe_start
        extreme = active & ((deviation >= 200) | (deviation <= -70))
        extreme[-10:] |= active[-10:] & ((deviation[-10:] >= 100) | (deviation[-10:] <= -50))
        recent = events[max(0, end - 9):end + 1]
        repeated = ((recent == 1).sum(axis=0) >= repeat) | ((recent == -1).sum(axis=0) >= repeat)
        severe = extreme.any(axis=0) | repeated
        severe_start[severe] = end + 1
        events[:, severe] = 0

    return normal_start, severe_start, (events[-9:] == 1).sum(axis=0)


def thresholds(
    ratios: np.ndarray, index_before: np.ndarray, index_close: np.ndarray,
    ordinary: np.ndarray, *, price: np.ndarray, preclose: np.ndarray,
    target_index: float, last_index: float, ceilings: np.ndarray,
    repeat: int, include_unreachable: bool,
) -> tuple[np.ndarray, list[tuple[int, list[dict]]]]:
    """反求各窗口最低可触发收盘价。输入历史不含目标日，ordinary 另含目标日阈值。

    对起点 s，设之前个股累计倍率为 R，目标基准点位为 I，目标日昨收为 P。
    触发条件为 R × 收盘价 / P - I / 起点前指数 ≥ 阈值 / 100。
    """
    n, size = ratios.shape
    growth = np.vstack([np.ones(size), np.cumprod(ratios, axis=0)])
    normal_start, severe_start, events = _events(
        growth, index_before, index_close, ordinary, repeat,
    )
    index_bases = np.vstack([index_before, np.full(size, last_index)])
    columns = np.arange(size)
    reference = price / preclose
    candidates = []
    reachable = np.zeros(size, dtype=bool)

    for span, barrier, kind, label in (
        (3, ordinary[-1], "normal", "3 日异动"),
        (10, np.full(size, 100.0), "dev10", "10 日严重异动"),
        (30, np.full(size, 200.0), "dev30", "30 日严重异动"),
    ):
        # 从近到远遍历，若触发价相同，优先显示较短的区间。
        starts = np.arange(n, max(n - span, -1), -1)
        stock_ratio = growth[n] / growth[starts]
        index_ratio = target_index / index_bases[starts]
        raw = preclose * (index_ratio + barrier / 100) / stock_ratio
        cents = np.ceil(np.round(raw * 100, 8))
        reset = normal_start if span == 3 else severe_start
        cents[(starts[:, None] < reset) | ~np.isfinite(cents)] = np.inf
        best = cents.argmin(axis=0)
        trigger = cents[best, columns] / 100
        deviation = 100 * (reference * stock_ratio[best, columns] - index_ratio[best, columns])
        reachable |= trigger <= ceilings
        candidates.append((span, kind, label, barrier, best, trigger, deviation))

    results = []
    for col in columns if include_unreachable else columns[reachable]:
        rules = []
        for span, kind, label, barrier, best, trigger, deviation in candidates:
            goal = float(trigger[col])
            rule = {
                "kind": kind, "label": label, "days": int(best[col]) + 1,
                "threshold": float(barrier[col]), "deviation": round(float(deviation[col]), 6),
                "trigger_price": goal, "trigger_pct": round(float((goal / preclose[col] - 1) * 100), 6),
                "remaining_pct": max(0.0, round(float((goal / price[col] - 1) * 100), 6)),
                "reachable": bool(goal <= ceilings[col]), "hit": bool(goal <= price[col]),
            }
            rules.append(rule)
            if span == 3 and events[col] + 1 >= repeat:
                rules.append({**rule, "kind": "repeat", "label": f"10 日同向第 {repeat} 次"})
        results.append((int(col), rules))
    return events, results
