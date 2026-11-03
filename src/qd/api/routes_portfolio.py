"""实盘持仓：解析预览、确认入库、对账、组合分析与收益曲线。"""

from __future__ import annotations

import shutil
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query

from qd.api.deps import get_config, get_database, latest_date, resolve_date
from qd.api.schemas import PortfolioParseRequest, PortfolioSaveRequest, ReconcileRequest
from qd.api.serializers import records, row_dict
from qd.portfolio.models import Holding, Snapshot
from qd.portfolio.reconcile import reconcile
from qd.portfolio.valuation import enrich, exposure, load_snapshot, persist_snapshot

router = APIRouter(prefix="/api/portfolio", tags=["portfolio"])


def _prev_trade_date(db, date: str) -> str:
    df = db.query("SELECT date FROM trade_calendar WHERE date < ? ORDER BY date DESC LIMIT 1", (str(date)[:10],))
    return "" if df.empty else str(df.iloc[0]["date"])


def _latest_snapshot_date(db) -> str:
    df = db.query("SELECT trade_date FROM portfolio_snapshots ORDER BY trade_date DESC LIMIT 1")
    return "" if df.empty else str(df.iloc[0]["trade_date"])


def _build_snapshot(payload: PortfolioParseRequest):
    db = get_database()
    date = str(payload.trade_date or "")[:10] or latest_date(db)
    if not date:
        raise HTTPException(status_code=400, detail="缺少持仓日期且 market_daily 为空，请先构建特征")
    holdings_in = getattr(payload, "holdings", None)
    if holdings_in is not None:
        holdings = [Holding(**h.model_dump()) for h in holdings_in]
        snapshot = Snapshot(trade_date=date, holdings=holdings, source=payload.source or "manual")
    elif payload.image_path:
        from qd.ocr.table import image_to_snapshot

        snapshot = image_to_snapshot(payload.image_path, date)
    elif payload.text:
        from qd.portfolio.text_parser import parse_text

        snapshot = parse_text(payload.text, date, payload.source or "text")
    else:
        raise HTTPException(status_code=400, detail="请提供 text、holdings 或 image_path")
    if payload.cash is not None:
        snapshot.cash = float(payload.cash)
    if payload.total_equity is not None:
        snapshot.total_equity = float(payload.total_equity)
    enrich(db, snapshot)
    return snapshot


def _preview(snapshot: Snapshot) -> dict:
    return {
        "snapshot": snapshot.to_dict(),
        "needs_confirm": bool(snapshot.needs_confirm),
        "errors": list(snapshot.errors),
        "warnings": list(snapshot.warnings),
        "totals": {
            "market_value": round(float(snapshot.market_value), 2),
            "cost_value": round(float(snapshot.cost_value), 2),
            "cash": snapshot.cash,
            "total_equity": snapshot.total_equity,
        },
    }


@router.post("/parse")
def parse(payload: PortfolioParseRequest) -> dict:
    """解析文本/截图 → 预览，不入库。"""
    return _preview(_build_snapshot(payload))


@router.post("/snapshots")
def save_snapshot(payload: PortfolioSaveRequest) -> dict:
    db = get_database()
    cfg = get_config()
    snapshot = _build_snapshot(payload)
    if snapshot.needs_confirm and not payload.force:
        raise HTTPException(
            status_code=400,
            detail={"message": "解析置信度不足或合计差异过大，需要人工确认", "preview": _preview(snapshot)},
        )
    portfolio_dir = Path(cfg["app"]["portfolio_dir"]) / snapshot.trade_date
    portfolio_dir.mkdir(parents=True, exist_ok=True)
    if payload.text:
        archived = portfolio_dir / f"{snapshot.source}_holdings.txt"
        archived.write_text(payload.text, encoding="utf-8")
        snapshot.raw_path = str(archived)
    elif payload.image_path and Path(payload.image_path).exists():
        archived_img = portfolio_dir / f"{snapshot.source}_{Path(payload.image_path).name}"
        shutil.copyfile(payload.image_path, archived_img)
        snapshot.raw_path = str(archived_img)
    try:
        saved = persist_snapshot(db, snapshot, force=payload.force)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    plan_date = _prev_trade_date(db, snapshot.trade_date)
    rec = reconcile(db, snapshot, cfg, plan_date or None) if plan_date else {"trades": [], "summary": {}}
    return {"saved": saved, "reconcile": rec}


@router.get("/snapshots")
def list_snapshots(date: str | None = Query(default=None)) -> dict:
    db = get_database()
    if date:
        target = str(date)[:10]
        df = db.query(
            "SELECT * FROM portfolio_snapshots WHERE trade_date = ? ORDER BY created_at DESC LIMIT 1",
            (target,),
        )
        if df.empty:
            return {"date": target, "available": False, "snapshot": {}, "positions": []}
        snapshot_row = row_dict(df.iloc[0])
        pos = db.query("SELECT * FROM positions WHERE snapshot_id = ?", (str(snapshot_row["snapshot_id"]),))
        return {
            "date": target,
            "available": True,
            "snapshot": snapshot_row,
            "positions": records(pos),
        }
    rows = db.query("SELECT * FROM portfolio_snapshots ORDER BY trade_date DESC, created_at DESC")
    return {"snapshots": records(rows)}


@router.get("/positions")
def positions(date: str | None = Query(default=None)) -> dict:
    db = get_database()
    target = str(date or "")[:10] or _latest_snapshot_date(db)
    if not target:
        return {"date": "", "available": False, "positions": [], "summary": {}}
    snapshot = load_snapshot(db, target)
    if snapshot is None:
        snapshot = load_snapshot(db, _previous_snapshot_date(db, target))
    if snapshot is None:
        return {"date": target, "available": False, "positions": [], "summary": {}}
    expo = exposure(snapshot)
    equity = float(snapshot.total_equity or snapshot.market_value or 0.0)
    rows = []
    for h in snapshot.holdings:
        weight = float(expo["weights"].get(h.code, 0.0))
        cost = h.cost_price
        pnl_pct = (h.current_price / cost - 1) if h.current_price and cost else None
        rows.append(
            {
                **h.to_dict(),
                "weight": round(weight, 4),
                "equity": equity,
                "pnl_pct": round(pnl_pct, 4) if pnl_pct is not None else None,
                "stop_price": h.stop_price,
            }
        )
    return {
        "date": snapshot.trade_date,
        "snapshot_id": snapshot.snapshot_id,
        "available": True,
        "equity": round(equity, 2),
        "cash": snapshot.cash,
        "gross_exposure": expo["gross_exposure"],
        "single_max": expo["single_max"],
        "theme_max": expo["theme_max"],
        "theme_weights": expo["theme_weights"],
        "partial": not snapshot.is_complete,
        "warnings": list(snapshot.warnings),
        "positions": rows,
    }


def _previous_snapshot_date(db, date: str) -> str:
    df = db.query(
        "SELECT trade_date FROM portfolio_snapshots WHERE trade_date < ? ORDER BY trade_date DESC LIMIT 1",
        (date,),
    )
    return "" if df.empty else str(df.iloc[0]["trade_date"])


@router.post("/reconcile")
def reconcile_endpoint(payload: ReconcileRequest) -> dict:
    db = get_database()
    cfg = get_config()
    date = str(payload.date or "")[:10] or _latest_snapshot_date(db)
    snapshot = load_snapshot(db, date) if date else None
    if snapshot is None:
        raise HTTPException(status_code=404, detail=f"{date or '最新'} 没有持仓快照，请先导入")
    plan_date = payload.plan_date or _prev_trade_date(db, snapshot.trade_date) or None
    return reconcile(db, snapshot, cfg, plan_date)


@router.get("/analysis")
def analysis(date: str | None = Query(default=None), plan_date: str | None = Query(default=None)) -> dict:
    db = get_database()
    cfg = get_config()
    target = str(date or "")[:10] or _latest_snapshot_date(db)
    snapshot = load_snapshot(db, target) if target else None
    if snapshot is None:
        return {
            "date": target,
            "available": False,
            "stage": "",
            "summary": {},
            "advice": [],
            "openings": [],
            "warnings": ["暂无持仓快照，请先在持仓页导入"],
        }
    from qd.portfolio.advice import build_advice

    plan = plan_date or _prev_trade_date(db, snapshot.trade_date) or None
    result = build_advice(db, cfg, snapshot, plan)
    return {"available": True, **result}


@router.get("/equity")
def equity(start: str = Query(default="1900-01-01"), end: str = Query(default="2999-12-31")) -> dict:
    db = get_database()
    from qd.portfolio.valuation import equity_curve

    df = equity_curve(db, str(start)[:10], str(end)[:10])
    return {"start": start, "end": end, "rows": records(df)}
