"""成交约束、费用与涨跌停判断。"""

from __future__ import annotations

import math

from qd.utils.numbers import round_price
from qd.utils.symbols import limit_percent


def _bt(cfg: dict) -> dict:
    return cfg.get("backtest", {}) or {}


def buy_fees(amount: float, cfg: dict, min_commission: float = 5.0) -> float:
    bt = _bt(cfg)
    commission = max(min_commission, amount * float(bt.get("commission", 0.00025)))
    transfer = amount * float(bt.get("transfer_fee", 0.00001))
    return commission + transfer


def sell_fees(amount: float, cfg: dict, min_commission: float = 5.0) -> float:
    bt = _bt(cfg)
    commission = max(min_commission, amount * float(bt.get("commission", 0.00025)))
    stamp = amount * float(bt.get("stamp_duty", 0.0005))
    transfer = amount * float(bt.get("transfer_fee", 0.00001))
    return commission + stamp + transfer


def slippage(cfg: dict) -> float:
    return float(_bt(cfg).get("slippage_bps", 10)) / 10000.0


def limit_prices_of(bar: dict) -> tuple[float, float]:
    preclose = float(bar.get("preclose") or 0)
    if not math.isfinite(preclose) or preclose <= 0:
        return 0.0, 0.0
    pct = limit_percent(str(bar.get("code") or ""), bool(bar.get("is_st")))
    return round_price(preclose * (1 + pct)), round_price(preclose * (1 - pct))


def can_buy(bar: dict) -> bool:
    open_ = float(bar.get("open") or 0)
    if not math.isfinite(open_) or open_ <= 0:
        return False
    up, _ = limit_prices_of(bar)
    return not (up > 0 and open_ >= up * 0.995)


def can_sell(bar: dict) -> bool:
    open_ = float(bar.get("open") or 0)
    if not math.isfinite(open_) or open_ <= 0:
        return False
    _, down = limit_prices_of(bar)
    return not (down > 0 and open_ <= down * 1.005)


def buy_price(bar: dict, cfg: dict) -> float:
    return float(bar.get("open") or 0) * (1 + slippage(cfg))


def sell_price(price: float, cfg: dict) -> float:
    return float(price) * (1 - slippage(cfg))
