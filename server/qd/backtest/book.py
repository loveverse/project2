"""回测账户：现金、持仓、成交记录与净值曲线。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from qd.backtest.broker import buy_fees, sell_fees


@dataclass
class Position:
    code: str
    name: str
    strategy: str
    stage: str
    theme: str
    shares: int
    orig_shares: int
    buy_date: str
    buy_idx: int
    cost_price: float
    buy_cost: float
    stop_price: float
    tp1_price: float
    target_price: float
    max_hold: int
    risk_amount: float
    last_price: float
    tp1_done: bool = False
    peak_close: float = 0.0
    sell_qty: int = 0
    sell_gross: float = 0.0
    sell_net: float = 0.0
    param_version: str = "default"
    auction_quality: str = "proxy"
    theme_tier: str = ""
    quadrant: str = ""
    lifecycle_state: str = ""
    role: str = ""
    theme_confidence: str = ""
    take_profit_mode: str = ""
    # 镜头族归因：龙头二波 / 首板打板 / 一进二
    setup_family: str = ""
    # 入场时题材是否属于锁定主升父题材（验收口径）
    mainline_locked: bool = False
    volume_half_done: bool = False
    broken_half_done: bool = False
    accel_half_done: bool = False
    ma10_break_days: int = 0
    theme_ended: bool = False
    dt_exit_pending: bool = False
    setup: str = ""
    identities: str = ""
    dragon_state: str = ""
    exit_hint: str = ""
    # 买入原因：记录候选入选时的评分依据、镜头与买点说明
    buy_reason: str = ""
    # 分批卖出明细：每次卖出（含部分卖出）追加一条
    sell_fills: list[dict] = field(default_factory=list)
    # 买入总额与买入费用（用于分摊每次卖出的成本）
    buy_gross: float = 0.0
    buy_fee: float = 0.0


@dataclass
class ClosedTrade:
    code: str
    name: str
    strategy: str
    stage: str
    buy_date: str
    sell_date: str
    buy_price: float
    sell_price: float
    shares: int
    ret: float
    hold_days: int
    auction_quality: str
    param_version: str
    risk_amount: float
    reason: str
    theme: str = ""
    theme_tier: str = ""
    quadrant: str = ""
    lifecycle_state: str = ""
    role: str = ""
    theme_confidence: str = ""
    setup: str = ""
    # 镜头族归因：龙头二波 / 首板打板 / 一进二
    setup_family: str = ""
    # 入场时题材是否属于锁定主升父题材（验收口径）
    mainline_locked: bool = False
    identities: str = ""
    dragon_state: str = ""
    exit_hint: str = ""
    # 买入原因：与 Position 保持一致，便于成交明细直接展示
    buy_reason: str = ""
    # 分批卖出明细（每笔卖出一条，batch 从 1 开始）
    fills: list[dict] = field(default_factory=list)


@dataclass
class Book:
    cash: float
    positions: dict[str, Position] = field(default_factory=dict)
    closed: list[ClosedTrade] = field(default_factory=list)
    equity_rows: list[dict[str, Any]] = field(default_factory=list)
    peak_equity: float = 0.0

    def __post_init__(self) -> None:
        self.peak_equity = max(self.peak_equity, float(self.cash))

    def market_value(self) -> float:
        return sum(p.shares * p.last_price for p in self.positions.values())

    def theme_value(self, theme: str) -> float:
        return sum(p.shares * p.last_price for p in self.positions.values() if p.theme == theme)

    def equity(self) -> float:
        return self.cash + self.market_value()

    def drawdown(self) -> float:
        equity = self.equity()
        if self.peak_equity <= 0:
            return 0.0
        return max(0.0, 1 - equity / self.peak_equity)

    def buy(self, pos: Position, price: float, cfg: dict) -> bool:
        gross = price * pos.shares
        fee = buy_fees(gross, cfg)
        if gross + fee > self.cash + 1e-6:
            return False
        self.cash -= gross + fee
        pos.buy_cost = gross + fee
        pos.buy_gross = gross
        pos.buy_fee = fee
        pos.cost_price = price
        pos.last_price = price
        pos.orig_shares = pos.shares
        self.positions[pos.code] = pos
        return True

    def sell(self, pos: Position, shares: int, price: float, reason: str, sell_date: str, sell_idx: int, cfg: dict) -> None:
        shares = min(int(shares), int(pos.shares))
        if shares <= 0:
            return
        gross = price * shares
        fee = sell_fees(gross, cfg)
        self.cash += gross - fee
        pos.shares -= shares
        pos.sell_qty += shares
        pos.sell_gross += gross
        pos.sell_net += gross - fee
        # 记录本次卖出明细（部分卖出也记录，batch 为该持仓第几次卖出）
        orig_shares = int(pos.orig_shares) or int(shares)
        cost_basis = pos.buy_cost * shares / orig_shares
        pnl = (gross - fee) - cost_basis
        pos.sell_fills.append(
            {
                "batch": len(pos.sell_fills) + 1,
                "code": pos.code,
                "name": pos.name,
                "strategy": pos.strategy,
                "stage": pos.stage,
                "setup": pos.setup,
                "theme": pos.theme,
                "role": pos.role,
                "buy_date": pos.buy_date,
                "buy_price": pos.cost_price,
                "buy_shares": pos.orig_shares,
                "buy_amount": pos.cost_price * pos.orig_shares,
                "buy_reason": pos.buy_reason,
                "sell_date": sell_date,
                "sell_price": price,
                "shares": shares,
                "sell_amount": gross,
                "sell_fee": fee,
                "cost_basis": cost_basis,
                "pnl": pnl,
                "ret": pnl / cost_basis if cost_basis > 0 else 0.0,
                "hold_days": max(0, sell_idx - pos.buy_idx),
                "reason": reason,
            }
        )
        if pos.shares > 0:
            return
        sell_avg = pos.sell_gross / pos.sell_qty if pos.sell_qty else price
        ret = (pos.sell_net - pos.buy_cost) / pos.buy_cost if pos.buy_cost > 0 else 0.0
        self.closed.append(
            ClosedTrade(
                code=pos.code,
                name=pos.name,
                strategy=pos.strategy,
                stage=pos.stage,
                buy_date=pos.buy_date,
                sell_date=sell_date,
                buy_price=pos.cost_price,
                sell_price=sell_avg,
                shares=pos.orig_shares,
                ret=ret,
                hold_days=max(0, sell_idx - pos.buy_idx),
                auction_quality=pos.auction_quality,
                param_version=pos.param_version,
                risk_amount=pos.risk_amount,
                reason=reason,
                theme=pos.theme,
                theme_tier=pos.theme_tier,
                quadrant=pos.quadrant,
                lifecycle_state=pos.lifecycle_state,
                role=pos.role,
                theme_confidence=pos.theme_confidence,
                setup=pos.setup,
                setup_family=pos.setup_family,
                mainline_locked=pos.mainline_locked,
                identities=pos.identities,
                dragon_state=pos.dragon_state,
                exit_hint=pos.exit_hint,
                buy_reason=pos.buy_reason,
                fills=list(pos.sell_fills),
            )
        )
        self.positions.pop(pos.code, None)
