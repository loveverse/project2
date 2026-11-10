"""分歧买点识别（买在分歧）。

口径：
- 首波已经走出高度（小主线 2 板起），随后断板回调 1–6 个交易日；
- T 日仍处于分歧/回调状态：不涨停、不跌停，收在 MA10 附近或上方；
- 回调期量能缩至首波峰值日的 85% 以内，日线承接分不低于阈值；
- T+1 只做低吸，不追涨停确认。

该函数只读取 ≤T 的行情，供统一选强与二波策略共用，保证计划与回测同源。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from qd.strategies.base import StrategyContext, _flag, _num

MIN_PEAK_BOARDS = 2
MIN_PULLBACK_DAYS = 1
MAX_PULLBACK_DAYS = 6
MIN_DRAWDOWN = 0.05
MAX_DRAWDOWN = 0.30
MAX_SHRINK = 0.85
MIN_SUPPORT = 40.0
MIN_TODAY_PCT = -6.0
MA10_TOLERANCE = 0.98


def detect_divergence_second_wave(
    ctx: StrategyContext,
    row,
    code: str | None = None,
    theme: str | None = None,
    *,
    min_peak_boards: int = MIN_PEAK_BOARDS,
    min_pullback_days: int = MIN_PULLBACK_DAYS,
    max_pullback_days: int = MAX_PULLBACK_DAYS,
    min_drawdown: float = MIN_DRAWDOWN,
    max_drawdown: float = MAX_DRAWDOWN,
    max_shrink: float = MAX_SHRINK,
    min_support: float = MIN_SUPPORT,
) -> dict | None:
    """返回分歧二波结构；T 日不是分歧日或结构不成立时返回 None。"""
    code = str(code or (row.get("code") if row is not None else "") or "")
    theme = str(theme if theme is not None else (row.get("theme") if row is not None else "") or "")
    if not code:
        return None
    hist = ctx.hist(code)
    if hist is None or hist.empty or len(hist) < 14:
        return None
    if not {"boards", "is_zt", "close"}.issubset(hist.columns):
        return None

    today = hist.iloc[-1]
    # 买在分歧：T 日必须是分歧日，涨停属于一致，不追
    if _flag(today, "is_zt") or _flag(today, "is_dt"):
        return None
    pct = _num(today, "pct_chg")
    if pct < MIN_TODAY_PCT:
        return None

    prev = hist.iloc[:-1]
    boards = pd.to_numeric(prev["boards"], errors="coerce").fillna(0).astype(int).to_numpy()
    zt = prev["is_zt"].astype(bool).to_numpy()
    zt_idx = np.flatnonzero(zt)
    if zt_idx.size == 0:
        return None

    # 首波顶点 = 回调前最后一个涨停日
    peak_idx = int(zt_idx[-1])
    peak_board = int(boards[peak_idx])
    if peak_board < int(min_peak_boards):
        return None
    pullback_days = len(prev) - peak_idx - 1
    if pullback_days < int(min_pullback_days) or pullback_days > int(max_pullback_days):
        return None
    if zt[peak_idx + 1:].any():
        return None

    peak_close = float(prev.iloc[peak_idx]["close"])
    close = _num(today, "close")
    if peak_close <= 0 or close <= 0:
        return None
    drawdown = 1 - close / peak_close
    if not (float(min_drawdown) <= drawdown <= float(max_drawdown)):
        return None

    closes = pd.to_numeric(hist["close"], errors="coerce")
    ma10 = float(closes.tail(10).mean()) if closes.tail(10).notna().any() else 0.0
    if ma10 <= 0 or close < ma10 * MA10_TOLERANCE:
        return None

    peak_amount = float(pd.to_numeric(prev.iloc[peak_idx]["amount"], errors="coerce") or 0.0)
    pullback = prev.iloc[peak_idx + 1:]
    pullback_avg = float(pd.to_numeric(pullback["amount"], errors="coerce").mean()) if len(pullback) else 0.0
    shrink = pullback_avg / peak_amount if peak_amount > 0 else 1.0
    if shrink > float(max_shrink):
        return None

    support = ctx.support_score(code, theme) if ctx is not None else 0.0
    if support < float(min_support):
        return None

    pullback_low = float(pd.to_numeric(pullback["low"], errors="coerce").min()) if len(pullback) else close
    return {
        "peak_board": peak_board,
        "peak_idx": peak_idx,
        "pullback_days": pullback_days,
        "drawdown": round(drawdown, 4),
        "shrink": round(shrink, 4),
        "pullback_low": pullback_low,
        "trigger_zt": False,
        "prior_anchor": code in getattr(ctx, "anchor_codes", set()),
        "support": round(support, 2),
        "ma10": round(ma10, 3),
        "mode": "分歧低吸",
    }
