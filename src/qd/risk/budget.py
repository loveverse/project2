"""回撤刹车与连亏保护。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class BrakeState:
    drawdown: float = 0.0
    exposure_mult: float = 1.0
    score_min: float = 0.0
    no_add: bool = False
    reduce_only: bool = False
    pause_new: bool = False
    reason: str = ""


def evaluate_brakes(drawdown: float, cfg: dict) -> BrakeState:
    """按回撤档位返回仓位乘数与动作。drawdown 用正数（0.12=回撤12%）。"""
    drawdown = max(0.0, float(drawdown or 0.0))
    rows = sorted(cfg.get("brakes", []) or [], key=lambda r: float(r.get("drawdown", 0.0)))
    state = BrakeState(drawdown=drawdown)
    for row in rows:
        if drawdown + 1e-12 < float(row.get("drawdown", 0.0)):
            continue
        state = BrakeState(
            drawdown=drawdown,
            exposure_mult=float(row.get("exposure_mult", 1.0)),
            score_min=float(row.get("score_min", 0.0)),
            no_add=bool(row.get("no_add", False)),
            reduce_only=bool(row.get("reduce_only", False)),
            pause_new=bool(row.get("pause_new", False)),
            reason=f"回撤 {drawdown * 100:.0f}% 触发刹车（档位 {row.get('drawdown')}）",
        )
    return state


def risk_multiplier(consecutive_losses: int, cfg: dict) -> float:
    """连续 3 笔亏损后单笔风险减半。"""
    halve = int(cfg.get("consecutive_loss_halve", 3))
    return 0.5 if int(consecutive_losses) >= halve else 1.0


def pause_days_for(consecutive_losses: int, cfg: dict) -> int:
    """连续 5 笔亏损暂停开仓 2 个交易日。"""
    pause = cfg.get("consecutive_loss_pause", {}) or {}
    if int(consecutive_losses) >= int(pause.get("count", 5)):
        return int(pause.get("days", 2))
    return 0
