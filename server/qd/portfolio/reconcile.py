"""快照对账、交易推断与计划执行偏差。"""

from __future__ import annotations

from typing import Any, Iterable

import pandas as pd

from qd.portfolio.models import Snapshot
from qd.portfolio.valuation import exposure
from qd.store.db import Database
from qd.utils.symbols import normalize_code

TRADE_COLS = ["trade_id", "trade_date", "code", "side", "shares", "price", "amount_estimated"]
OUTCOME_COLS = [
    "date", "code", "action", "planned_shares", "actual_shares", "executed",
    "slippage", "actual_ret", "violated_stop", "violated_cap",
]


def snapshot_holdings(db: Database, snapshot_id: str) -> dict[str, dict[str, Any]]:
    df = db.query("SELECT * FROM positions WHERE snapshot_id = ?", (snapshot_id,))
    if df.empty:
        return {}
    return {normalize_code(str(r["code"])): r.to_dict() for _, r in df.iterrows()}


def previous_snapshot_row(db: Database, trade_date: str) -> dict[str, Any] | None:
    df = db.query(
        "SELECT * FROM portfolio_snapshots WHERE trade_date < ? ORDER BY trade_date DESC LIMIT 1",
        (trade_date,),
    )
    return None if df.empty else df.iloc[0].to_dict()


def infer_trades(
    prev: dict[str, dict[str, Any]] | None,
    curr: Snapshot,
    prices: dict[str, float] | None = None,
) -> list[dict[str, Any]]:
    """对比相邻快照推断买卖：增持=BUY，减持/消失=SELL；成交价未知按当日价格估算。"""
    prev = prev or {}
    prices = prices or {}
    curr_map = {h.code: h for h in curr.holdings}
    trades: list[dict[str, Any]] = []
    for code, holding in curr_map.items():
        before = int(prev.get(code, {}).get("shares", 0) or 0)
        if holding.shares > before:
            price = prices.get(code) or holding.current_price or holding.cost_price or 0.0
            trades.append({
                "trade_id": f"tr_{curr.trade_date}_{code}_buy",
                "trade_date": curr.trade_date,
                "code": code,
                "side": "buy",
                "shares": holding.shares - before,
                "price": float(price),
                "amount_estimated": code not in prices,
            })
    for code, row in prev.items():
        after = curr_map[code].shares if code in curr_map else 0
        before = int(row.get("shares", 0) or 0)
        if after < before:
            price = prices.get(code) or (curr_map[code].current_price if code in curr_map else None) \
                or float(row.get("current_price") or row.get("cost_price") or 0.0)
            trades.append({
                "trade_id": f"tr_{curr.trade_date}_{code}_sell",
                "trade_date": curr.trade_date,
                "code": code,
                "side": "sell",
                "shares": before - after,
                "price": float(price),
                "amount_estimated": code not in prices,
            })
    return sorted(trades, key=lambda t: (t["trade_date"], t["code"], t["side"]))


def save_trades(db: Database, trades: Iterable[dict[str, Any]]) -> int:
    rows = list(trades)
    if not rows:
        return 0
    return db.upsert("inferred_trades", pd.DataFrame(rows), TRADE_COLS)


def _features(db: Database, date: str, codes: Iterable[str]) -> dict[str, dict[str, Any]]:
    codes = list(codes)
    if not codes:
        return {}
    ph = ",".join("?" for _ in codes)
    df = db.query(
        f"SELECT code, close, theme, boards FROM stock_daily_features WHERE date = ? AND code IN ({ph})",
        [date, *codes],
    )
    return {normalize_code(str(r["code"])): r.to_dict() for _, r in df.iterrows()}


def compare_with_plan(
    db: Database,
    snapshot: Snapshot,
    plan_date: str,
    cfg: dict[str, Any],
) -> list[dict[str, Any]]:
    """把实际持仓/推断成交与 plan_date 收盘生成的 signals 对比。"""
    signals = db.query("SELECT * FROM signals WHERE date = ?", (plan_date,))
    prev_row = previous_snapshot_row(db, snapshot.trade_date)
    prev_pos = snapshot_holdings(db, str(prev_row["snapshot_id"])) if prev_row else {}
    curr_map = {h.code: h for h in snapshot.holdings}
    trades = db.query(
        "SELECT code, side, shares, price FROM inferred_trades WHERE trade_date = ?",
        (snapshot.trade_date,),
    )
    tmap = {(normalize_code(str(r["code"])), str(r["side"])): r for _, r in trades.iterrows()} if not trades.empty else {}
    expo = exposure(snapshot)
    risk_cfg = cfg.get("risk", {}) or {}
    max_single = float(risk_cfg.get("max_single_position", 0.30))
    max_theme = float(risk_cfg.get("max_theme_exposure", 0.50))

    codes = {normalize_code(str(r["code"])) for _, r in signals.iterrows()} if not signals.empty else set()
    codes |= set(curr_map) | set(prev_pos)
    feats = _features(db, snapshot.trade_date, codes)
    outcomes: list[dict[str, Any]] = []

    signal_map = {normalize_code(str(r["code"])): r.to_dict() for _, r in signals.iterrows()} if not signals.empty else {}

    for code in sorted(codes):
        before = int(prev_pos.get(code, {}).get("shares", 0) or 0)
        after = curr_map[code].shares if code in curr_map else 0
        actual_shares = after - before
        sig = signal_map.get(code)
        # signals 只给优先级与风险参数，不固定股数；实际计划股数由持仓页 advice 计算
        planned_shares = 0
        action = str(sig.get("strategy") or "") if sig else ("hold" if after > 0 else "exit")
        slippage = None
        if actual_shares > 0 and (code, "buy") in tmap:
            buy_price = float(tmap[(code, "buy")]["price"])
            ref = float(sig.get("ref_price")) if sig is not None and sig.get("ref_price") else None
            if ref:
                slippage = round(buy_price / ref - 1, 4)
        holding = curr_map.get(code)
        actual_ret = None
        if holding is not None and holding.cost_price:
            price = float(feats.get(code, {}).get("close") or holding.current_price or 0)
            actual_ret = round(price / float(holding.cost_price) - 1, 4) if price else None

        violated_stop = False
        if holding is not None and holding.cost_price:
            stop = float(holding.stop_price) if holding.stop_price else float(holding.cost_price) * 0.95
            price = float(feats.get(code, {}).get("close") or holding.current_price or 0)
            violated_stop = bool(price and price < stop and holding.available_shares == holding.shares)
        weight = expo["weights"].get(code, 0.0)
        theme = holding.theme if holding is not None else str(feats.get(code, {}).get("theme") or "")
        theme_weight = expo["theme_weights"].get(theme or "未分类", 0.0)
        violated_cap = bool(weight > max_single or theme_weight > max_theme)

        outcomes.append({
            "date": snapshot.trade_date,
            "code": code,
            "action": action,
            "planned_shares": planned_shares,
            "actual_shares": actual_shares,
            "executed": actual_shares > 0,
            "slippage": slippage,
            "actual_ret": actual_ret,
            "violated_stop": violated_stop,
            "violated_cap": violated_cap,
        })
    return outcomes


def save_outcomes(db: Database, outcomes: Iterable[dict[str, Any]]) -> int:
    rows = list(outcomes)
    if not rows:
        return 0
    frame = pd.DataFrame(rows)
    frame["date"] = frame["date"].astype(str)
    return db.upsert("recommendation_outcomes", frame, OUTCOME_COLS)


def reconcile(
    db: Database,
    snapshot: Snapshot,
    cfg: dict[str, Any],
    plan_date: str | None = None,
) -> dict[str, Any]:
    prev_row = previous_snapshot_row(db, snapshot.trade_date)
    prev_pos = snapshot_holdings(db, str(prev_row["snapshot_id"])) if prev_row else None
    # 免费数据源没有真实成交回报：成交价按当日价格估算并标记 amount_estimated
    trades = infer_trades(prev_pos, snapshot, {})
    save_trades(db, trades)
    outcomes = []
    if plan_date:
        outcomes = compare_with_plan(db, snapshot, plan_date, cfg)
        save_outcomes(db, outcomes)
    return {
        "date": snapshot.trade_date,
        "previous_date": str(prev_row["trade_date"]) if prev_row else "",
        "trades": trades,
        "outcomes": outcomes,
        "summary": {
            "buys": sum(1 for t in trades if t["side"] == "buy"),
            "sells": sum(1 for t in trades if t["side"] == "sell"),
            "violated_stop": sum(1 for o in outcomes if o["violated_stop"]),
            "violated_cap": sum(1 for o in outcomes if o["violated_cap"]),
        },
    }
