"""交易流水与账户推导：手续费、成交流水、账户权益与快照底仓导入。"""

from __future__ import annotations

import uuid
from typing import Any

import pandas as pd

from qd.store.db import Database
from qd.utils.calendar import now_cn, to_date
from qd.utils.symbols import normalize_code

TRADE_COLS = [
    "trade_id", "trade_date", "ts", "code", "name", "side",
    "shares", "price", "amount", "fee", "note", "created_at",
]


def _opt(value) -> float | None:
    """把 None / NaN 统一转成 None，其余转 float。"""
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return None if pd.isna(number) else number


def fee_for(amount: float, side: str, cfg: dict) -> float:
    """按回测费率计算单笔手续费：佣金最低 5 元，卖出另计印花税。"""
    backtest = cfg.get("backtest", {})
    amount = abs(float(amount or 0.0))
    commission = max(5.0, amount * float(backtest.get("commission", 0.00025)))
    transfer = amount * float(backtest.get("transfer_fee", 0.00001))
    stamp = amount * float(backtest.get("stamp_duty", 0.0005)) if str(side) == "sell" else 0.0
    return round(commission + transfer + stamp, 2)


def trade_date_default() -> str:
    """默认成交日期：中国时区的今天。"""
    return now_cn().date().isoformat()


def _is_trade_day(db: Database, day: str) -> bool:
    """优先按已入库交易日历判断；日历为空时退化为工作日。"""
    try:
        total = int(db.query("SELECT COUNT(*) AS n FROM trade_calendar").iloc[0]["n"])
    except Exception:  # noqa: BLE001 - 日历缺失不影响日线兜底
        total = 0
    if total > 0:
        df = db.query("SELECT COUNT(*) AS n FROM trade_calendar WHERE date = ?", (day,))
        return int(df.iloc[0]["n"]) > 0
    try:
        return to_date(day).weekday() < 5
    except (TypeError, ValueError):
        return False


def initial_cash(db: Database, cfg: dict) -> float:
    """账户初始资金：优先 trade_settings 的设置，否则取配置默认值。"""
    fallback = float((cfg.get("trading") or {}).get("initial_cash", 100000.0))
    try:
        df = db.query("SELECT initial_cash FROM trade_settings WHERE id = 'default'")
    except Exception:  # noqa: BLE001 - 旧库尚未建表时使用配置默认值
        return fallback
    if df.empty:
        return fallback
    value = _opt(df.iloc[0]["initial_cash"])
    return fallback if value is None else value


def set_initial_cash(db: Database, value: float, cfg: dict | None = None) -> Any:
    """写入初始资金设置；传入 cfg 时返回最新账户，否则返回写入的数值。"""
    value = round(float(value), 2)
    now = now_cn()
    db.upsert(
        "trade_settings",
        pd.DataFrame([{
            "id": "default",
            "initial_cash": value,
            "updated_at": now.isoformat(timespec="seconds"),
        }]),
        ["id", "initial_cash", "updated_at"],
    )
    if cfg is not None:
        return derive_account(db, cfg)
    return value


def list_trades(
    db: Database,
    start: str | None = None,
    end: str | None = None,
    code: str | None = None,
    limit: int = 200,
) -> list[dict[str, Any]]:
    """按成交日期/代码查询流水，最新成交在前。"""
    clauses: list[str] = []
    params: list[Any] = []
    if start:
        clauses.append("trade_date >= ?")
        params.append(str(start)[:10])
    if end:
        clauses.append("trade_date <= ?")
        params.append(str(end)[:10])
    if code:
        clauses.append("code = ?")
        params.append(normalize_code(code))
    sql = "SELECT * FROM trade_records"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY trade_date DESC, ts DESC, created_at DESC, trade_id DESC LIMIT ?"
    params.append(max(1, int(limit or 200)))
    df = db.query(sql, params)
    if df.empty:
        return []
    return df.where(pd.notna(df), None).to_dict(orient="records")


def latest_price(db: Database, code: str) -> tuple[float | None, float | None, str, str]:
    """返回 (最新价, 昨收, 价格日期, 来源)；来源为 intraday/daily，缺失时全为 None。"""
    code = normalize_code(code)
    today = trade_date_default()
    last_price: float | None = None
    prev_close: float | None = None
    price_date = ""
    source = ""

    if _is_trade_day(db, today):
        intraday = db.query(
            "SELECT price FROM intraday_quotes WHERE date = ? AND code = ? ORDER BY ts DESC LIMIT 1",
            (today, code),
        )
        if not intraday.empty:
            last_price = _opt(intraday.iloc[0]["price"])
            price_date = today
            source = "intraday"
            same_day = db.query(
                "SELECT preclose FROM daily_bars WHERE code = ? AND date = ? LIMIT 1",
                (code, today),
            )
            if not same_day.empty:
                prev_close = _opt(same_day.iloc[0]["preclose"])
            else:
                before = db.query(
                    "SELECT close FROM daily_bars WHERE code = ? AND date < ? ORDER BY date DESC LIMIT 1",
                    (code, today),
                )
                if not before.empty:
                    prev_close = _opt(before.iloc[0]["close"])
            return last_price, prev_close, price_date, source

    daily = db.query(
        "SELECT date, close, preclose FROM daily_bars WHERE code = ? ORDER BY date DESC LIMIT 1",
        (code,),
    )
    if daily.empty:
        return None, None, "", ""
    row = daily.iloc[0]
    price_date = str(row["date"])[:10]
    source = "daily"
    last_price = _opt(row["close"])
    prev_close = _opt(row["preclose"])
    return last_price, prev_close, price_date, source


def derive_account(db: Database, cfg: dict) -> dict[str, Any]:
    """按全部成交流水推导账户：现金、持仓、浮动/已实现盈亏与今日盈亏。"""
    today = trade_date_default()
    cash = initial_cash(db, cfg)
    df = db.query(
        "SELECT * FROM trade_records ORDER BY trade_date, ts, created_at, trade_id"
    )

    state: dict[str, dict[str, Any]] = {}
    for _, row in df.iterrows():
        code = normalize_code(str(row["code"]))
        side = str(row["side"] or "").strip().lower()
        shares = int(_opt(row["shares"]) or 0)
        price = _opt(row["price"]) or 0.0
        amount = _opt(row["amount"])
        if amount is None:
            amount = shares * price
        fee = _opt(row["fee"]) or 0.0
        trade_date = str(row["trade_date"] or "")[:10]
        item = state.setdefault(code, {
            "name": "",
            "shares": 0,
            "avg_cost": 0.0,
            "realized_pnl": 0.0,
            "today_bought_shares": 0,
            "today_buy_cost": 0.0,
            "today_sold_shares": 0,
            "today_sell_proceeds": 0.0,
            "last_trade_date": "",
        })
        if str(row["name"] or ""):
            item["name"] = str(row["name"])
        if trade_date:
            item["last_trade_date"] = trade_date

        if side == "buy":
            old_shares = int(item["shares"])
            new_shares = old_shares + shares
            if new_shares > 0:
                item["avg_cost"] = (old_shares * float(item["avg_cost"]) + amount) / new_shares
            item["shares"] = new_shares
            cash -= amount + fee
            if trade_date == today:
                item["today_bought_shares"] += shares
                item["today_buy_cost"] += amount + fee
        elif side == "sell":
            realized = (price - float(item["avg_cost"])) * shares - fee
            item["realized_pnl"] += realized
            cash += amount - fee
            item["shares"] = max(0, int(item["shares"]) - shares)
            if trade_date == today:
                item["today_sold_shares"] += shares
                item["today_sell_proceeds"] += amount - fee

    basics: dict[str, dict[str, Any]] = {}
    if state:
        codes = list(state)
        placeholders = ",".join("?" for _ in codes)
        rows = db.query(
            f"SELECT code, name, industry FROM stock_basic WHERE code IN ({placeholders})",
            codes,
        )
        basics = {normalize_code(str(r["code"])): r for _, r in rows.iterrows()}

    positions: list[dict[str, Any]] = []
    market_value_total = 0.0
    prev_value_total = 0.0
    today_buy_cost_total = 0.0
    today_sell_proceeds_total = 0.0
    float_pnl_total = 0.0
    cost_basis_total = 0.0
    realized_total = 0.0
    missing_price = 0

    for code, item in state.items():
        shares = int(item["shares"])
        avg_cost = float(item["avg_cost"])
        last_price, prev_close, price_date, source = latest_price(db, code)
        if last_price is None:
            last_price = avg_cost
            if shares > 0:
                missing_price += 1
        prev_price = prev_close if prev_close is not None else last_price
        prev_price = prev_price if prev_price is not None else 0.0

        market_value = shares * last_price
        shares_start = max(0, shares - int(item["today_bought_shares"]) + int(item["today_sold_shares"]))
        market_value_total += market_value
        prev_value_total += shares_start * prev_price
        today_buy_cost_total += float(item["today_buy_cost"])
        today_sell_proceeds_total += float(item["today_sell_proceeds"])
        realized_total += float(item["realized_pnl"])
        float_pnl_total += (last_price - avg_cost) * shares
        cost_basis_total += avg_cost * shares

        if shares <= 0:
            continue
        basic = basics.get(code)
        theme = str(basic["industry"] or "") if basic is not None else ""
        name = str(item["name"] or (basic["name"] if basic is not None else "") or "")
        position_today_pnl = (
            market_value
            + float(item["today_sell_proceeds"])
            - (shares_start * prev_price + float(item["today_buy_cost"]))
        )
        pnl = (last_price - avg_cost) * shares
        positions.append({
            "code": code,
            "name": name,
            "shares": shares,
            "available_shares": max(0, shares - int(item["today_bought_shares"])),
            "avg_cost": round(avg_cost, 4),
            "last_price": round(last_price, 4),
            "prev_close": round(prev_price, 4),
            "price_date": price_date,
            "price_source": source,
            "market_value": round(market_value, 2),
            "pnl": round(pnl, 2),
            "pnl_pct": round(pnl / (avg_cost * shares), 4) if avg_cost * shares else 0.0,
            "today_pnl": round(position_today_pnl, 2),
            "weight": 0.0,
            "last_trade_date": item["last_trade_date"],
            "theme": theme,
        })

    total_equity = cash + market_value_total
    today_pnl = market_value_total + today_sell_proceeds_total - prev_value_total - today_buy_cost_total
    yesterday_equity = total_equity - today_pnl
    positions.sort(key=lambda p: p["market_value"], reverse=True)
    for position in positions:
        position["weight"] = round(position["market_value"] / total_equity, 4) if total_equity > 0 else 0.0

    warnings: list[str] = []
    if missing_price:
        warnings.append("部分持仓缺少最新价，按成本价计算")

    return {
        "initial_cash": round(initial_cash(db, cfg), 2),
        "cash": round(cash, 2),
        "market_value": round(market_value_total, 2),
        "total_equity": round(total_equity, 2),
        "gross_exposure": round(market_value_total / total_equity, 4) if total_equity > 0 else 0.0,
        "float_pnl": round(float_pnl_total, 2),
        "float_pnl_pct": round(float_pnl_total / cost_basis_total, 4) if cost_basis_total else 0.0,
        "realized_pnl": round(realized_total, 2),
        "today_pnl": round(today_pnl, 2),
        "today_pnl_pct": round(today_pnl / yesterday_equity, 4) if yesterday_equity > 0 else 0.0,
        "trade_date": today,
        "positions": positions,
        "warnings": warnings,
    }


def submit_order(
    db: Database,
    cfg: dict,
    code: str,
    side: str,
    shares: int,
    price: float,
    note: str = "",
    trade_date: str | None = None,
) -> dict[str, Any]:
    """校验并写入一笔成交流水，返回新流水与最新账户。"""
    code = normalize_code(code)
    if len(code) != 6 or not code.isdigit():
        raise ValueError(f"股票代码无效: {code}")
    basic = db.query("SELECT name FROM stock_basic WHERE code = ?", (code,))
    if basic.empty:
        raise ValueError(f"股票不存在: {code}")
    name = str(basic.iloc[0]["name"] or "")

    side = str(side or "").strip().lower()
    if side not in ("buy", "sell"):
        raise ValueError("方向仅支持 buy/sell")

    try:
        shares = int(shares)
    except (TypeError, ValueError):
        raise ValueError("股数必须大于 0") from None
    if shares <= 0:
        raise ValueError("股数必须大于 0")
    if side == "buy" and shares % 100 != 0:
        raise ValueError("买入股数必须为 100 的整数倍")

    try:
        price = float(price)
    except (TypeError, ValueError):
        raise ValueError("成交价必须大于 0") from None
    if price <= 0:
        raise ValueError("成交价必须大于 0")

    today = trade_date_default()
    trade_date = str(trade_date or "")[:10] or today
    if trade_date > today:
        raise ValueError("成交日期不能晚于今天")

    amount = round(shares * price, 2)
    fee = fee_for(amount, side, cfg)
    account = derive_account(db, cfg)
    if side == "buy":
        need = amount + fee
        available_cash = float(account["cash"])
        if need > available_cash:
            raise ValueError(f"可用资金不足（需 {need:.2f}，可用 {available_cash:.2f}）")
    else:
        position = next((p for p in account["positions"] if p["code"] == code), None)
        if position is None or int(position["shares"]) <= 0:
            raise ValueError("未持有该股票")
        sellable = int(position["available_shares"])
        if shares > sellable:
            raise ValueError(f"可用股数不足（可卖 {sellable} 股）")

    now = now_cn()
    trade_id = f"tr_{trade_date.replace('-', '')}_{uuid.uuid4().hex[:8]}"
    row = {
        "trade_id": trade_id,
        "trade_date": trade_date,
        "ts": now.strftime("%Y-%m-%d %H:%M:%S"),
        "code": code,
        "name": name,
        "side": side,
        "shares": shares,
        "price": price,
        "amount": amount,
        "fee": fee,
        "note": note or "",
        "created_at": now.isoformat(timespec="seconds"),
    }
    db.upsert("trade_records", pd.DataFrame([row]), TRADE_COLS)
    return {"trade": row, "account": derive_account(db, cfg)}


def delete_trade(db: Database, trade_id: str) -> bool:
    """删除一笔成交流水；不存在返回 False。"""
    exists = db.query("SELECT trade_id FROM trade_records WHERE trade_id = ?", (trade_id,))
    if exists.empty:
        return False
    db.execute("DELETE FROM trade_records WHERE trade_id = ?", (trade_id,))
    return True


def import_snapshot(db: Database, cfg: dict, date: str | None = None) -> dict[str, Any]:
    """把一份券商持仓快照作为底仓导入成买入流水；仅允许首次导入。"""
    if db.count("trade_records") > 0:
        raise ValueError("已存在成交流水，不能重复导入底仓")

    target = str(date or "")[:10]
    if target:
        snapshots = db.query(
            "SELECT * FROM portfolio_snapshots WHERE trade_date <= ? "
            "ORDER BY trade_date DESC, created_at DESC LIMIT 1",
            (target,),
        )
    else:
        snapshots = db.query(
            "SELECT * FROM portfolio_snapshots ORDER BY trade_date DESC, created_at DESC LIMIT 1"
        )
    if snapshots.empty:
        raise ValueError("暂无持仓快照，请先在持仓页导入")

    snapshot = snapshots.iloc[0]
    snapshot_id = str(snapshot["snapshot_id"])
    trade_date = str(snapshot["trade_date"])[:10]
    positions = db.query("SELECT * FROM positions WHERE snapshot_id = ?", (snapshot_id,))

    ts = f"{trade_date} 09:30:00"
    created_at = now_cn().strftime("%Y-%m-%d %H:%M:%S")
    rows: list[dict[str, Any]] = []
    for _, position in positions.iterrows():
        shares = int(_opt(position["shares"]) or 0)
        if shares <= 0:
            continue
        cost = _opt(position["cost_price"])
        if cost is None:
            cost = _opt(position["current_price"])
        if cost is None or cost <= 0:
            continue
        code = normalize_code(str(position["code"]))
        amount = round(shares * cost, 2)
        rows.append({
            "trade_id": f"tr_{trade_date.replace('-', '')}_{uuid.uuid4().hex[:8]}",
            "trade_date": trade_date,
            "ts": ts,
            "code": code,
            "name": str(position["name"] or ""),
            "side": "buy",
            "shares": shares,
            "price": cost,
            "amount": amount,
            "fee": 0.0,
            "note": "快照导入",
            "created_at": created_at,
        })

    if rows:
        db.upsert("trade_records", pd.DataFrame(rows), TRADE_COLS)

    snapshot_cash = _opt(snapshot["cash"])
    if snapshot_cash is not None:
        set_initial_cash(db, snapshot_cash)

    return {
        "created": len(rows),
        "date": trade_date,
        "account": derive_account(db, cfg),
    }
