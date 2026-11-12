"""API 请求模型。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class HoldingIn(BaseModel):
    code: str
    name: str = ""
    shares: int = 0
    available_shares: int | None = None
    cost_price: float | None = None
    buy_date: str = ""
    stop_price: float | None = None
    current_price: float | None = None
    market_value: float | None = None
    pnl: float | None = None
    theme: str = ""
    board: str = ""
    warnings: list[str] = Field(default_factory=list)


class PortfolioParseRequest(BaseModel):
    trade_date: str | None = None
    text: str | None = None
    image_path: str | None = None
    cash: float | None = None
    total_equity: float | None = None
    source: str = "text"


class PortfolioSaveRequest(PortfolioParseRequest):
    holdings: list[HoldingIn] | None = None
    force: bool = False


class ReconcileRequest(BaseModel):
    date: str | None = None
    plan_date: str | None = None


class TradeOrderRequest(BaseModel):
    code: str
    side: str
    shares: int
    price: float
    note: str = ""
    trade_date: str | None = None


class TradeSettingsRequest(BaseModel):
    initial_cash: float


class ImportSnapshotRequest(BaseModel):
    date: str | None = None


class AuctionCaptureRequest(BaseModel):
    date: str | None = None
    plan_date: str | None = None
    codes: list[str] | None = None
    finalize: bool = False


class CalibrateRequest(BaseModel):
    date: str | None = None
    mode: str = "manual"
    shadow: bool = True
    apply: bool = True
    force: bool = False


class RollbackRequest(BaseModel):
    to_version: str | None = None
    reason: str = "manual"


class LockRequest(BaseModel):
    locked: bool = True


class SaveVersionRequest(BaseModel):
    run_id: str | None = None
    version: str | None = None
    note: str = ""


class PinVersionRequest(BaseModel):
    pinned: bool = True


class DataSyncRequest(BaseModel):
    scope: str = "daily"
    date: str | None = None
    start: str | None = None
    end: str | None = None
    with_pools: bool = True
    write: bool = True
    finalize: bool = False
    provider: str = "akshare"
    limit: int | None = None
    recent_days: int | None = None
    include_gem_star: bool | None = None


class BacktestRequest(BaseModel):
    start: str | None = None
    end: str | None = None
    capital: float | None = None
    adaptive: bool | None = None
    auction_mode: str | None = None
    max_positions: int | None = None
    max_per_theme: int | None = None
    slippage_bps: float | None = None
    allow_weak_trade: bool | None = None
    include_gem_star: bool | None = None
    strategies: dict[str, bool] | None = None
    # 顶层策略：默认短线连板，由策略注册表解析
    strategy_profile: str | None = None
    strategy_version: str | None = None
    overrides: dict[str, Any] = Field(default_factory=dict)
