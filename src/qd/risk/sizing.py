"""按风险预算、阶段仓位、单票/题材上限、流动性与现金计算股数。"""

from __future__ import annotations

import math

from qd.utils.numbers import safe_div


def size_shares(
    *,
    equity: float,
    cash: float,
    price: float,
    stop: float,
    stage_budget: float,
    single_cap: float,
    theme_budget: float,
    liquidity_cap: float,
    risk_per_trade: float = 0.02,
    risk_mult: float = 1.0,
    stress_loss: float = 0.0,
    max_risk_per_trade: float = 0.03,
    lot: int = 100,
) -> tuple[int, float]:
    """返回 (股数, 该笔风险金额)。任一约束不足一手则返回 (0, 0)。

    stress_loss 为压力情景下的单股最大损失率（买入日跌停 + 次日跳空），
    用于覆盖 T+1 无法当日止损的制度风险；单笔风险硬上限 max_risk_per_trade。
    """
    if equity <= 0 or cash <= 0 or price <= 0 or stage_budget <= 0 or theme_budget <= 0:
        return 0, 0.0
    risk_amount = min(
        equity * risk_per_trade * risk_mult,
        equity * max(0.0, float(max_risk_per_trade or 0.0)),
    )
    per_share_risk = max(price - stop, price * 0.01, price * max(0.0, float(stress_loss)))
    shares_by_risk = math.floor(risk_amount / per_share_risk / lot) * lot

    max_value = min(
        max(0.0, stage_budget),
        max(0.0, cash),
        max(0.0, single_cap),
        max(0.0, theme_budget),
        max(0.0, liquidity_cap),
    )
    shares_by_value = math.floor(max_value / price / lot) * lot
    shares = min(shares_by_risk, shares_by_value)
    if shares < lot:
        return 0, 0.0
    return int(shares), risk_amount


def liquidity_cap(avg_amount_20d: float, ratio: float = 0.05) -> float:
    return max(0.0, float(avg_amount_20d or 0.0) * ratio)


def theme_budget(equity: float, theme_value: float, max_theme_exposure: float) -> float:
    return max(0.0, equity * max_theme_exposure - theme_value)


def single_cap(equity: float, max_single: float) -> float:
    return equity * max_single


def stage_budget(equity: float, gross_value: float, stage_cap: float, exposure_mult: float) -> float:
    cap = equity * max(0.0, stage_cap) * max(0.0, exposure_mult)
    return max(0.0, cap - gross_value)


def value_ratio(value: float, equity: float) -> float:
    return safe_div(value, equity)
