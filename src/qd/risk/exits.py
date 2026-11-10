"""卖出规则：硬止损、移动止损、爆量/断板分批减仓、破位清仓、时间止损。"""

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
    stage: str = ""            # 爆天量减半 / 断板再减半 / 异动受限清仓 / 破位清仓 / 跌停清仓
    mark_volume_half: bool = False
    mark_broken_half: bool = False
    mark_accel_half: bool = False


def _num(value, default: float = 0.0) -> float:
    if value is None:
        return default
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    return out if out == out else default


def _opt_num(value) -> float | None:
    """可选数值：缺失/NaN 返回 None，避免把缺字段当成 0 触发规则。"""
    if value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if out == out else None


def _flag(value) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y"}
    if isinstance(value, (int, float, bool)):
        return bool(value) if value == value else False
    try:
        out = float(value)
    except (TypeError, ValueError):
        return bool(value)
    return out == out and out != 0.0


def _half(shares: int) -> int:
    return math.floor(int(shares) / 2 / 100) * 100


def _exits_cfg(cfg: dict) -> dict:
    """兼容两种传参：完整配置（risk.exits）与仅 risk 子配置。"""
    exits = cfg.get("exits")
    if isinstance(exits, dict) and exits:
        return exits
    risk = cfg.get("risk") or {}
    return risk.get("exits", {}) or {}


def evaluate_exit(pos, bar: dict, hold_days: int, cfg: dict) -> ExitDecision:
    """按当日 K 线判断卖出；同日冲突先止损（保守），再按题材/跌停/爆量/断板/破位顺序。"""
    if pos.shares <= 0:
        return ExitDecision()
    open_ = _num(bar.get("open"))
    high = _num(bar.get("high"))
    low = _num(bar.get("low"))
    close = _num(bar.get("close"))

    # 0. 前一交易日跌停无承接：次日竞价直接清仓
    if bool(getattr(pos, "dt_exit_pending", False)):
        pos.dt_exit_pending = False
        return ExitDecision(
            pos.shares, open_ or close, "跌停无承接，次日竞价清仓", close_all=True, stage="跌停清仓"
        )

    # 1. 硬止损：跳空低开与盘中止损全清
    if open_ > 0 and open_ <= pos.stop_price:
        return ExitDecision(pos.shares, open_, "跳空低开触发止损", close_all=True)
    if low > 0 and low <= pos.stop_price:
        return ExitDecision(pos.shares, pos.stop_price, "盘中触发止损", close_all=True)

    is_zt = _flag(bar.get("is_zt"))
    is_dt = _flag(bar.get("is_dt"))
    theme_ended = _flag(bar.get("theme_ended"))
    headroom = _opt_num(bar.get("headroom"))

    # 2. 题材终结 / 异动空间耗尽
    if theme_ended or (headroom is not None and headroom <= 0):
        return ExitDecision(
            pos.shares, close, "题材已终结/异动空间耗尽", close_all=True, stage="异动受限清仓"
        )

    exits_cfg = _exits_cfg(cfg)
    lifecycle_state = str(bar.get("lifecycle_state") or "")
    market_stage = str(bar.get("market_stage") or "")
    gain = close / pos.cost_price - 1 if getattr(pos, "cost_price", 0) else 0.0

    # 3. 卖在一致：龙头进入加速先减半；市场情绪高潮直接清仓
    if (
        lifecycle_state == "加速"
        and gain >= float(exits_cfg.get("consensus_accel_min_gain", 0.03))
        and not bool(getattr(pos, "accel_half_done", False))
    ):
        partial = _half(pos.shares)
        if partial >= 100:
            return ExitDecision(
                partial, close, "一致加速减半", stage="一致加速减半", mark_accel_half=True
            )
    if (
        bool(exits_cfg.get("consensus_climax_clear", True))
        and market_stage == "高潮"
        and gain > 0
    ):
        return ExitDecision(pos.shares, close, "情绪高潮一致，清仓", close_all=True, stage="一致高潮清仓")

    # 4. 跌停无承接：封单/流通 ≥0.5%
    seal_amount = _num(bar.get("official_seal_amount"))
    float_cap = _num(bar.get("float_market_cap"))
    if is_dt and float_cap > 0 and seal_amount / float_cap >= 0.005:
        # 跌停当天无法成交，标记次日竞价清仓
        pos.dt_exit_pending = True
        return ExitDecision()

    amount = _num(bar.get("amount"))
    avg_amount_5 = _num(bar.get("avg_amount_5"))
    max_amount_20 = _num(bar.get("max_amount_20"))
    turnover = _num(bar.get("turnover"))

    # 5. 爆天量：一致高潮信号，默认清仓；关闭时退回减半
    volume_half_done = bool(getattr(pos, "volume_half_done", False))
    broken_half_done = bool(getattr(pos, "broken_half_done", False))
    if not volume_half_done and avg_amount_5 > 0 and amount >= avg_amount_5 * 2.5:
        hot = turnover >= 20 or (max_amount_20 > 0 and amount >= max_amount_20)
        if hot:
            if bool(exits_cfg.get("volume_climax_clear", True)):
                return ExitDecision(pos.shares, close, "爆天量一致，清仓", close_all=True, stage="一致爆量清仓")
            partial = _half(pos.shares)
            if partial >= 100:
                return ExitDecision(
                    partial, close, "爆天量减半", stage="爆天量减半", mark_volume_half=True
                )

    # 5. 断板再减半 / 未爆量断板破 MA5 减半
    ma5 = _num(bar.get("ma5"))
    if volume_half_done and not is_zt and not broken_half_done:
        partial = _half(pos.shares)
        if partial >= 100:
            return ExitDecision(
                partial, close, "断板再减半", stage="断板再减半", mark_broken_half=True
            )
    if not volume_half_done and not is_zt and ma5 > 0 and close > 0 and close < ma5 and not broken_half_done:
        partial = _half(pos.shares)
        if partial >= 100:
            return ExitDecision(partial, close, "断板减半", stage="断板减半", mark_broken_half=True)

    # 6. 跌破 MA10 两日不修复清仓
    ma10 = _num(bar.get("ma10"))
    break_days = int(getattr(pos, "ma10_break_days", 0) or 0)
    break_days = break_days + 1 if ma10 > 0 and close > 0 and close < ma10 else 0
    pos.ma10_break_days = break_days
    if break_days >= 2:
        return ExitDecision(pos.shares, close, "跌破 MA10 两日未修复清仓", close_all=True, stage="破位清仓")

    # 7/8. 强势不止盈：trailing 模式跳过 TP1 与固定目标价
    if str(getattr(pos, "take_profit_mode", "") or "") != "trailing":
        if not pos.tp1_done and high >= pos.tp1_price:
            partial = _half(pos.shares)
            if partial >= 100:
                return ExitDecision(partial, pos.tp1_price, "第一目标分批止盈", mark_tp1=True)
        if high >= pos.target_price:
            return ExitDecision(pos.shares, pos.target_price, "触及止盈目标", close_all=True)

    # 9. 时间止损
    if hold_days >= pos.max_hold:
        return ExitDecision(pos.shares, close, f"持有 {hold_days} 日达上限，收盘退出", close_all=True)
    return ExitDecision()


def update_trailing(pos, close: float, cfg: dict) -> None:
    """按收盘涨幅上移止损：+5% 到成本、+10% 到 +4%、峰值跟踪最高收盘 -5%。

    ``take_profit_mode=trailing`` 的强势票把峰值跟踪阈值提前到 +10%，更早保护利润。
    """
    if close <= 0:
        return
    exits = _exits_cfg(cfg)
    pos.peak_close = max(float(getattr(pos, "peak_close", 0) or 0), close)
    gain = close / pos.cost_price - 1 if pos.cost_price > 0 else 0.0
    if gain >= float(exits.get("trail_cost_at", 0.05)):
        pos.stop_price = max(pos.stop_price, pos.cost_price)
    if gain >= float(exits.get("trail_lock_at", 0.10)):
        pos.stop_price = max(pos.stop_price, pos.cost_price * (1 + float(exits.get("trail_lock_gain", 0.04))))
    track_at = float(exits.get("trail_track_at", 0.15))
    if str(getattr(pos, "take_profit_mode", "") or "") == "trailing":
        track_at = min(track_at, 0.10)
    if gain >= track_at:
        pos.stop_price = max(pos.stop_price, pos.peak_close * (1 - float(exits.get("trail_track_drawdown", 0.05))), close * 0.95)
