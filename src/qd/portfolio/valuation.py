"""持仓估值、补全与落库：价格/市值/权重、portfolio_daily 收益曲线。"""

from __future__ import annotations

from typing import Any

import pandas as pd

from qd.portfolio.models import Holding, Snapshot
from qd.store.db import Database
from qd.utils.symbols import normalize_code


def _prev_snapshot(db: Database, trade_date: str) -> dict[str, Any] | None:
    df = db.query(
        "SELECT * FROM portfolio_snapshots WHERE trade_date < ? ORDER BY trade_date DESC LIMIT 1",
        (trade_date,),
    )
    if df.empty:
        return None
    return df.iloc[0].to_dict()


def _prev_positions(db: Database, snapshot_id: str) -> dict[str, int]:
    df = db.query("SELECT code, shares FROM positions WHERE snapshot_id = ?", (snapshot_id,))
    if df.empty:
        return {}
    return {normalize_code(str(r["code"])): int(r["shares"]) for _, r in df.iterrows()}


def enrich(db: Database, snapshot: Snapshot) -> Snapshot:
    """用当日特征补全价格/题材/板块，并按上一快照推断可卖股数（T+1 买入为 0）。"""
    codes = [h.code for h in snapshot.holdings]
    if codes:
        ph = ",".join("?" for _ in codes)
        feats = db.query(
            f"SELECT code, close, theme, industry, boards, is_st FROM stock_daily_features "
            f"WHERE date = ? AND code IN ({ph})",
            [snapshot.trade_date, *codes],
        )
        fmap = {normalize_code(str(r["code"])): r for _, r in feats.iterrows()}
    else:
        fmap = {}

    prev = _prev_snapshot(db, snapshot.trade_date)
    prev_shares = _prev_positions(db, str(prev["snapshot_id"])) if prev else {}
    missing_cost = 0
    for holding in snapshot.holdings:
        row = fmap.get(holding.code)
        if row is not None:
            if holding.current_price is None:
                holding.current_price = float(row["close"])
            holding.theme = str(row["theme"] or row["industry"] or "")
            holding.board = "ST" if bool(row["is_st"]) else ""
        if holding.current_price is None and holding.market_value and holding.shares:
            holding.current_price = float(holding.market_value) / holding.shares
        if holding.market_value is None and holding.current_price:
            holding.market_value = float(holding.current_price) * holding.shares
        if holding.current_price and holding.cost_price is not None:
            holding.pnl = (float(holding.current_price) - float(holding.cost_price)) * holding.shares
        elif holding.cost_price is None:
            missing_cost += 1
        if holding.available_shares is None:
            if prev is None:
                holding.available_shares = holding.shares
            else:
                # 可卖 = 上一快照同票持仓；今日新增买入默认 T+1 不可卖
                holding.available_shares = min(holding.shares, prev_shares.get(holding.code, 0))

    if snapshot.total_equity is None and snapshot.cash is not None:
        snapshot.total_equity = snapshot.market_value + float(snapshot.cash)
    if snapshot.cash is None and snapshot.total_equity is not None:
        snapshot.cash = max(0.0, float(snapshot.total_equity) - snapshot.market_value)
    snapshot.is_complete = snapshot.total_equity is not None
    if missing_cost:
        snapshot.warnings.append(f"{missing_cost} 只持仓缺少成本价，真实盈亏标记 unknown")
    if not snapshot.is_complete:
        snapshot.warnings.append("缺少总资产/可用资金，组合收益仅按持仓市值计算并标记 partial")
    return snapshot


def weights(snapshot: Snapshot) -> dict[str, float]:
    """单票权重；总资产缺失时以持仓市值合计为分母（partial 口径）。"""
    equity = snapshot.total_equity or snapshot.market_value
    if not equity:
        return {h.code: 0.0 for h in snapshot.holdings}
    return {h.code: round(float(h.market_value or 0.0) / float(equity), 4) for h in snapshot.holdings}


def exposure(snapshot: Snapshot) -> dict[str, Any]:
    w = weights(snapshot)
    theme_values: dict[str, float] = {}
    for h in snapshot.holdings:
        theme_values[h.theme or "未分类"] = theme_values.get(h.theme or "未分类", 0.0) + float(h.market_value or 0.0)
    equity = float(snapshot.total_equity or snapshot.market_value or 0.0)
    theme_w = {k: round(v / equity, 4) for k, v in theme_values.items()} if equity else {}
    return {
        "weights": w,
        "single_max": max(w.values()) if w else 0.0,
        "theme_weights": theme_w,
        "theme_max": max(theme_w.values()) if theme_w else 0.0,
        "gross_exposure": round(float(snapshot.market_value) / equity, 4) if equity else 0.0,
    }


def persist_snapshot(db: Database, snapshot: Snapshot, force: bool = False) -> dict[str, Any]:
    """校验后写入快照与持仓，并更新 portfolio_daily。"""
    if snapshot.needs_confirm and not force:
        raise ValueError("解析置信度不足或合计差异过大，需要人工确认后再入库: " + "；".join(snapshot.errors + snapshot.warnings))
    snapshot.ensure_id()
    enrich(db, snapshot)

    db.execute("DELETE FROM positions WHERE snapshot_id = ?", (snapshot.snapshot_id,))
    db.upsert(
        "portfolio_snapshots",
        pd.DataFrame([{
            "snapshot_id": snapshot.snapshot_id,
            "trade_date": snapshot.trade_date,
            "source": snapshot.source,
            "confidence": float(snapshot.confidence),
            "raw_path": snapshot.raw_path,
            "cash": snapshot.cash,
            "total_equity": snapshot.total_equity,
            "is_complete": bool(snapshot.is_complete),
            "created_at": pd.Timestamp.now().isoformat(timespec="seconds"),
        }]),
        ["snapshot_id", "trade_date", "source", "confidence", "raw_path", "cash", "total_equity", "is_complete", "created_at"],
    )
    if snapshot.holdings:
        rows = [
            {
                "snapshot_id": snapshot.snapshot_id,
                "code": h.code,
                "name": h.name,
                "shares": int(h.shares),
                "available_shares": int(h.available_shares or 0),
                "cost_price": h.cost_price,
                "buy_date": h.buy_date,
                "stop_price": h.stop_price,
                "current_price": h.current_price,
                "market_value": h.market_value,
                "pnl": h.pnl,
                "theme": h.theme,
            }
            for h in snapshot.holdings
        ]
        db.upsert(
            "positions",
            pd.DataFrame(rows),
            ["snapshot_id", "code", "name", "shares", "available_shares", "cost_price", "buy_date",
             "stop_price", "current_price", "market_value", "pnl", "theme"],
        )

    daily = update_daily(db, snapshot)
    return {"snapshot": snapshot.to_dict(), "daily": daily}


def update_daily(db: Database, snapshot: Snapshot) -> dict[str, Any]:
    history = db.query("SELECT * FROM portfolio_daily WHERE date < ? ORDER BY date", (snapshot.trade_date,))
    equity = float(snapshot.total_equity or snapshot.market_value or 0.0)
    cash = float(snapshot.cash or 0.0)
    market_value = float(snapshot.market_value)
    prev_equity = float(history["total_equity"].iloc[-1]) if not history.empty else equity
    first_equity = float(history["total_equity"].iloc[0]) if not history.empty else equity
    daily_ret = equity / prev_equity - 1 if prev_equity > 0 else 0.0
    cum_ret = equity / first_equity - 1 if first_equity > 0 else 0.0
    peak = max([float(x) for x in history["total_equity"].tolist()] + [equity]) if not history.empty else equity
    drawdown = max(0.0, 1 - equity / peak) if peak > 0 else 0.0
    expo = exposure(snapshot)
    row = {
        "date": snapshot.trade_date,
        "total_market_value": round(market_value, 2),
        "cash": round(cash, 2),
        "total_equity": round(equity, 2),
        "daily_ret": round(daily_ret, 6),
        "cum_ret": round(cum_ret, 6),
        "drawdown": round(drawdown, 4),
        "gross_exposure": expo["gross_exposure"],
        "single_max": expo["single_max"],
        "theme_max": expo["theme_max"],
        "partial": not snapshot.is_complete,
    }
    db.upsert(
        "portfolio_daily",
        pd.DataFrame([row]),
        ["date", "total_market_value", "cash", "total_equity", "daily_ret", "cum_ret", "drawdown",
         "gross_exposure", "single_max", "theme_max", "partial"],
    )
    return row


def _opt(value) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return None if pd.isna(number) else number


def load_snapshot(db: Database, trade_date: str) -> Snapshot | None:
    """从库中还原某日最新快照。"""
    df = db.query(
        "SELECT * FROM portfolio_snapshots WHERE trade_date = ? ORDER BY created_at DESC LIMIT 1",
        (str(trade_date)[:10],),
    )
    if df.empty:
        return None
    row = df.iloc[0].to_dict()
    positions = db.query("SELECT * FROM positions WHERE snapshot_id = ?", (str(row["snapshot_id"]),))
    holdings = [
        Holding(
            code=normalize_code(str(r["code"])),
            name=str(r["name"] or ""),
            shares=int(r["shares"] or 0),
            available_shares=int(r["available_shares"] or 0),
            cost_price=_opt(r["cost_price"]),
            buy_date=str(r["buy_date"] or ""),
            stop_price=_opt(r["stop_price"]),
            current_price=_opt(r["current_price"]),
            market_value=_opt(r["market_value"]),
            pnl=_opt(r["pnl"]),
            theme=str(r["theme"] or ""),
        )
        for _, r in positions.iterrows()
    ]
    return Snapshot(
        trade_date=str(row["trade_date"]),
        holdings=holdings,
        cash=_opt(row["cash"]),
        total_equity=_opt(row["total_equity"]),
        source=str(row["source"] or "text"),
        confidence=float(row["confidence"] or 0),
        raw_path=str(row["raw_path"] or ""),
        is_complete=bool(row["is_complete"]),
        snapshot_id=str(row["snapshot_id"]),
    )


def equity_curve(db: Database, start: str = "1900-01-01", end: str = "2999-12-31") -> pd.DataFrame:
    return db.query("SELECT * FROM portfolio_daily WHERE date BETWEEN ? AND ? ORDER BY date", (start, end))
