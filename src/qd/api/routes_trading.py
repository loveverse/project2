"""实盘交易流水：账户概览、下单、流水查询/删除、底仓导入与初始资金设置。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from qd.api.deps import get_config, get_database
from qd.api.schemas import ImportSnapshotRequest, TradeOrderRequest, TradeSettingsRequest
from qd.portfolio.ledger import (
    delete_trade,
    derive_account,
    import_snapshot,
    list_trades,
    set_initial_cash,
    submit_order,
)

router = APIRouter(prefix="/api/trading", tags=["trading"])


@router.get("/account")
def account() -> dict:
    """账户概览：现金、持仓、浮动/已实现盈亏与今日盈亏。"""
    return derive_account(get_database(), get_config())


@router.post("/orders")
def create_order(payload: TradeOrderRequest) -> dict:
    """录入一笔手工成交，校验资金/可卖股数后返回最新账户。"""
    db = get_database()
    cfg = get_config()
    try:
        return submit_order(
            db,
            cfg,
            code=payload.code,
            side=payload.side,
            shares=payload.shares,
            price=payload.price,
            note=payload.note,
            trade_date=payload.trade_date,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/trades")
def trades(
    start: str | None = Query(default=None),
    end: str | None = Query(default=None),
    code: str | None = Query(default=None),
    limit: int = Query(default=200),
) -> dict:
    """查询成交流水，按成交日期/代码过滤。"""
    rows = list_trades(get_database(), start=start, end=end, code=code, limit=limit)
    return {"rows": rows, "count": len(rows)}


@router.delete("/trades/{trade_id}")
def remove_trade(trade_id: str) -> dict:
    """删除一笔成交流水并返回重算后的账户。"""
    db = get_database()
    if not delete_trade(db, trade_id):
        raise HTTPException(status_code=404, detail=f"成交记录不存在: {trade_id}")
    return {"deleted": True, "account": derive_account(db, get_config())}


@router.post("/import-snapshot")
def import_snapshot_endpoint(payload: ImportSnapshotRequest) -> dict:
    """把最新持仓快照作为底仓导入；已有流水时禁止重复导入。"""
    db = get_database()
    try:
        return import_snapshot(db, get_config(), payload.date)
    except ValueError as exc:
        status = 409 if "已存在" in str(exc) else 400
        raise HTTPException(status_code=status, detail=str(exc)) from exc


@router.put("/settings")
def update_settings(payload: TradeSettingsRequest) -> dict:
    """更新账户初始资金，返回重算后的账户。"""
    if float(payload.initial_cash) <= 0:
        raise HTTPException(status_code=400, detail="初始资金必须大于 0")
    return set_initial_cash(get_database(), payload.initial_cash, get_config())
