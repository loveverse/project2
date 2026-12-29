"""实盘持仓数据模型：持仓行、快照与解析结果。"""

from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, field
from typing import Any

from qd.utils.symbols import normalize_code


@dataclass
class Holding:
    code: str
    name: str
    shares: int
    available_shares: int | None = None
    cost_price: float | None = None
    buy_date: str = ""
    stop_price: float | None = None
    current_price: float | None = None
    market_value: float | None = None
    pnl: float | None = None
    theme: str = ""
    board: str = ""
    warnings: list[str] = field(default_factory=list)

    def key(self) -> str:
        return normalize_code(self.code)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["warnings"] = list(self.warnings)
        return data


@dataclass
class Snapshot:
    trade_date: str
    holdings: list[Holding]
    cash: float | None = None
    total_equity: float | None = None
    source: str = "text"
    confidence: float = 1.0
    raw_path: str = ""
    is_complete: bool = True
    stated_market_value: float | None = None
    stated_pnl: float | None = None
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    needs_confirm: bool = False
    snapshot_id: str = ""

    @property
    def market_value(self) -> float:
        return sum(float(h.market_value or 0.0) for h in self.holdings)

    @property
    def cost_value(self) -> float:
        return sum(float(h.cost_price or 0.0) * h.shares for h in self.holdings if h.cost_price)

    def holding(self, code: str) -> Holding | None:
        code = normalize_code(code)
        for h in self.holdings:
            if h.key() == code:
                return h
        return None

    def ensure_id(self, salt: str = "") -> str:
        if not self.snapshot_id:
            digest = hashlib.sha1(f"{self.trade_date}|{self.source}|{salt}".encode("utf-8")).hexdigest()[:8]
            self.snapshot_id = f"ps_{self.trade_date.replace('-', '')}_{self.source}_{digest}"
        return self.snapshot_id

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["snapshot_id"] = self.ensure_id()
        data["market_value"] = round(self.market_value, 2)
        data["cost_value"] = round(self.cost_value, 2)
        data["holdings"] = [h.to_dict() for h in self.holdings]
        return data
