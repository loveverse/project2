"""卖出规则：硬止损、移动止损、分批止盈、时间止损。"""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass
class ExitDecision:
    shares: int = 0
    price: float = 0.0
    reason: str = ""
    close_all: bool = False
    mark_tp1: bool = False


def evaluate_exit(pos, bar: dict, hold_days: int, cfg: dict) -> ExitDecision:
    """按当日 K 线判断卖出；同日冲突时先止损（保守）。"""
    if pos.shares <= 0:
        return ExitDecision()
    open_ = float(bar.get("open") or 0)
    high = float(bar.get("high") or 0)
    low = float(bar.get("low") or 0)
    close = float(bar.get("close") or 0)

    if open_ > 0 and open_ <= pos.stop_price:
        return ExitDecision(pos.shares, open_, "跳空低开触发止损", close_all=True)
    if low > 0 and low <= pos.stop_price:
        return ExitDecision(pos.shares, pos.stop_price, "盘中触发止损", close_all=True)

    exits = cfg.get("exits", {}) or {}
    if not pos.tp1_done and high >= pos.tp1_price:
        partial = math.floor(pos.shares / 2 / 100) * 100
        if partial >= 100:
            return ExitDecision(partial, pos.tp1_price, "第一目标分批止盈", mark_tp1=True)
    if high >= pos.target_price:
        return ExitDecision(pos.shares, pos.target_price, "触及止盈目标", close_all=True)
    if hold_days >= pos.max_hold:
        return ExitDecision(pos.shares, close, f"持有 {hold_days} 日达上限，收盘退出", close_all=True)
    return ExitDecision()


def update_trailing(pos, close: float, cfg: dict) -> None:
    """按收盘涨幅上移止损：+5% 到成本、+10% 到 +4%、+15% 跟踪最高收盘 -5%。"""
    if close <= 0:
        return
    exits = cfg.get("exits", {}) or {}
    pos.peak_close = max(float(getattr(pos, "peak_close", 0) or 0), close)
    gain = close / pos.cost_price - 1 if pos.cost_price > 0 else 0.0
    if gain >= float(exits.get("trail_cost_at", 0.05)):
        pos.stop_price = max(pos.stop_price, pos.cost_price)
    if gain >= float(exits.get("trail_lock_at", 0.10)):
        pos.stop_price = max(pos.stop_price, pos.cost_price * (1 + float(exits.get("trail_lock_gain", 0.04))))
    if gain >= float(exits.get("trail_track_at", 0.15)):
        pos.stop_price = max(pos.stop_price, pos.peak_close * (1 - float(exits.get("trail_track_drawdown", 0.05))), close * 0.95)
