"""每日持仓建议：HOLD / ADD / REDUCE / EXIT / STOP，附目标股数与理由。

动作优先级：止损 > 退出 > 减仓 > 加仓 > 持有。
"""

from __future__ import annotations

import math
from typing import Any

from qd.portfolio.models import Snapshot
from qd.portfolio.valuation import exposure
from qd.risk.budget import evaluate_brakes
from qd.store.db import Database

ACTION_PRIORITY = {"STOP": 1, "EXIT": 2, "REDUCE": 3, "ADD": 4, "HOLD": 5}
LOT = 100
REG_FORBIDDEN_STATES = ("严重异常", "停牌核查", "重点监控")
REG_REASON = "监管/重点监控，持仓只卖不买，清仓"


def _lot(shares: float) -> int:
    return max(0, math.floor(float(shares) / LOT) * LOT)


def _truthy(value) -> bool:
    if value is None:
        return False
    try:
        if isinstance(value, float) and math.isnan(value):
            return False
        return bool(value)
    except (TypeError, ValueError):
        return False


def _regulation_row(db: Database, date: str, code: str) -> dict[str, Any]:
    """读取监管日表；表缺失/无行时返回空字典。"""
    try:
        df = db.query(
            "SELECT reg_state, is_black_room, trade_forbidden FROM stock_regulation_daily "
            "WHERE date = ? AND code = ?",
            (str(date)[:10], str(code)),
        )
    except Exception:  # noqa: BLE001 - 旧库缺表时降级
        return {}
    return {} if df is None or df.empty else df.iloc[0].to_dict()


def _is_forbidden(reg: dict[str, Any]) -> bool:
    if not reg:
        return False
    return (
        _truthy(reg.get("trade_forbidden"))
        or _truthy(reg.get("is_black_room"))
        or str(reg.get("reg_state") or "") in REG_FORBIDDEN_STATES
    )


def _stage_cap(risk_cfg: dict, stage: str) -> float:
    return float((risk_cfg.get("stage_position_cap", {}) or {}).get(stage, 0.20))


def _target_cap_value(
    *,
    equity: float,
    price: float,
    current_value: float,
    gross_value: float,
    theme_value: float,
    cash: float,
    stage_cap: float,
    exposure_mult: float,
    max_single: float,
    max_theme: float,
) -> float:
    stage_value = equity * stage_cap * exposure_mult - (gross_value - current_value)
    single_value = equity * max_single
    theme_value_cap = equity * max_theme - (theme_value - current_value)
    return max(0.0, min(stage_value, single_value, theme_value_cap, cash + current_value))


def _finite(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def build_advice(
    db: Database,
    cfg: dict[str, Any],
    snapshot: Snapshot,
    plan_date: str | None = None,
) -> dict[str, Any]:
    """按实际持仓生成次日建议；不假设计划已成交。"""
    risk_cfg = cfg.get("risk", {}) or {}
    max_single = float(risk_cfg.get("max_single_position", 0.30))
    max_theme = float(risk_cfg.get("max_theme_exposure", 0.50))
    risk_per_trade = float(risk_cfg.get("risk_per_trade", 0.02))

    market = db.query("SELECT stage, position_suggestion FROM market_daily WHERE date = ?", (snapshot.trade_date,))
    stage = str(market.iloc[0]["stage"]) if not market.empty else "混沌"
    exposure_mult = evaluate_brakes(_portfolio_drawdown(db, snapshot.trade_date), risk_cfg).exposure_mult

    equity = float(snapshot.total_equity or snapshot.market_value or 0.0)
    cash = float(snapshot.cash or 0.0)
    gross = float(snapshot.market_value)
    expo = exposure(snapshot)
    stage_cap = _stage_cap(risk_cfg, stage)

    signals = db.query("SELECT * FROM signals WHERE date = ? ORDER BY priority, score DESC", (plan_date,)) \
        if plan_date else None
    sig_map: dict[str, dict[str, Any]] = {}
    if signals is not None and not signals.empty:
        sig_map = {str(r["code"]): r.to_dict() for _, r in signals.iterrows()}

    advice: list[dict[str, Any]] = []
    for holding in snapshot.holdings:
        price = float(holding.current_price or 0.0)
        cost = _finite(holding.cost_price)
        value = float(holding.market_value or 0.0)
        weight = float(expo["weights"].get(holding.code, 0.0))
        theme_weight = float(expo["theme_weights"].get(holding.theme or "未分类", 0.0))
        stop = _finite(holding.stop_price) or (cost * 0.95 if cost else (price * 0.95 if price else 0.0))
        pnl_pct = (price / cost - 1) if value and cost else None

        in_stage_cap = gross <= equity * stage_cap * exposure_mult + 1e-9
        over_cap = weight > max_single or theme_weight > max_theme or not in_stage_cap
        reg = _regulation_row(db, snapshot.trade_date, holding.code)

        if _is_forbidden(reg):
            # 监管/小黑屋优先于止损与仓位规则：持仓只卖不买
            action, target_shares, reason = "EXIT", 0, REG_REASON
        elif price > 0 and stop > 0 and price <= stop:
            action, target_shares, reason = "STOP", 0, f"现价 {price:.2f} 已跌破止损 {stop:.2f}，次日开盘止损"
        elif stage == "退潮" and (float(_boards(db, snapshot.trade_date, holding.code)) >= 3 or (pnl_pct or 0) >= 0.10):
            action, target_shares, reason = "EXIT", 0, "阶段转退潮且持仓偏高，优先清仓"
        elif stage == "冰点":
            cap_value = _target_cap_value(
                equity=equity, price=price, current_value=value, gross_value=gross,
                theme_value=theme_weight * equity, cash=cash, stage_cap=stage_cap,
                exposure_mult=exposure_mult, max_single=max_single, max_theme=max_theme,
            )
            target_shares = min(holding.shares, _lot(cap_value / price)) if price else 0
            action = "REDUCE" if target_shares < holding.shares else "HOLD"
            reason = "阶段冰点，收缩至高仓位上限"
        elif over_cap:
            cap_value = _target_cap_value(
                equity=equity, price=price, current_value=value, gross_value=gross,
                theme_value=theme_weight * equity, cash=cash, stage_cap=stage_cap,
                exposure_mult=exposure_mult, max_single=max_single, max_theme=max_theme,
            )
            target_shares = min(holding.shares, _lot(cap_value / price)) if price else holding.shares
            action = "REDUCE" if target_shares < holding.shares else "HOLD"
            reason = f"仓位超限（单票 {weight:.1%} / 题材 {theme_weight:.1%}），降至上限"
        elif stage in ("启动", "发酵") and holding.code in sig_map and price > 0:
            add_risk = max(price - stop, price * 0.01)
            add_shares = _lot(equity * risk_per_trade / add_risk)
            cap_value = _target_cap_value(
                equity=equity, price=price, current_value=value, gross_value=gross,
                theme_value=theme_weight * equity, cash=cash, stage_cap=stage_cap,
                exposure_mult=exposure_mult, max_single=max_single, max_theme=max_theme,
            )
            target_shares = min(_lot(cap_value / price), holding.shares + add_shares)
            action = "ADD" if target_shares > holding.shares else "HOLD"
            reason = "阶段发酵且为核心候选，未超限可加仓"
        else:
            action, target_shares, reason = "HOLD", holding.shares, "未触发风控或阶段规则，继续持有"

        advice.append({
            "code": holding.code,
            "name": holding.name,
            "action": action,
            "priority": ACTION_PRIORITY[action],
            "shares": holding.shares,
            "available_shares": holding.available_shares,
            "target_shares": int(target_shares),
            "current_weight": weight,
            "theme": holding.theme,
            "theme_weight": theme_weight,
            "price": price,
            "stop_price": round(stop, 2),
            "stop_distance": round(price / stop - 1, 4) if price and stop else None,
            "pnl_pct": round(pnl_pct, 4) if pnl_pct is not None else None,
            "reason": reason,
        })

    orders = sorted(advice, key=lambda x: (x["priority"], -x["current_weight"]))
    summary = {a: sum(1 for x in advice if x["action"] == a) for a in ("STOP", "EXIT", "REDUCE", "ADD", "HOLD")}
    return {
        "date": snapshot.trade_date,
        "plan_date": plan_date or "",
        "stage": stage,
        "equity": round(equity, 2),
        "cash": round(cash, 2),
        "gross_exposure": expo["gross_exposure"],
        "single_max": expo["single_max"],
        "theme_max": expo["theme_max"],
        "exposure_mult": exposure_mult,
        "summary": summary,
        "advice": orders,
        "openings": _openings_for(db, cfg, snapshot, plan_date, stage, equity, cash, gross),
        "warnings": list(snapshot.warnings),
    }


def _boards(db: Database, date: str, code: str) -> int:
    df = db.query("SELECT boards FROM stock_daily_features WHERE date = ? AND code = ?", (date, code))
    return int(df.iloc[0]["boards"] or 0) if not df.empty else 0


def _portfolio_drawdown(db: Database, date: str) -> float:
    df = db.query("SELECT drawdown FROM portfolio_daily WHERE date <= ? ORDER BY date DESC LIMIT 1", (date,))
    return float(df.iloc[0]["drawdown"] or 0.0) if not df.empty else 0.0


def _openings_for(
    db: Database,
    cfg: dict[str, Any],
    snapshot: Snapshot,
    plan_date: str | None,
    stage: str,
    equity: float,
    cash: float,
    gross: float,
) -> list[dict[str, Any]]:
    """把次日候选转成可执行的开仓建议，股数受实际现金/仓位/题材约束。"""
    if not plan_date or stage in ("冰点", "退潮"):
        return []
    signals = db.query("SELECT * FROM signals WHERE date = ? ORDER BY priority, score DESC", (plan_date,))
    if signals.empty:
        return []
    risk_cfg = cfg.get("risk", {}) or {}
    max_single = float(risk_cfg.get("max_single_position", 0.30))
    max_theme = float(risk_cfg.get("max_theme_exposure", 0.50))
    max_positions = int(risk_cfg.get("max_positions", 4))
    stage_cap = _stage_cap(risk_cfg, stage)
    expo = exposure(snapshot)
    held = {h.code for h in snapshot.holdings}
    openings: list[dict[str, Any]] = []
    for _, row in signals.iterrows():
        code = str(row["code"])
        if code in held or len(held) + len(openings) >= max_positions:
            continue
        # 监管兜底：监管/小黑屋股票不得作为新开仓候选
        if _is_forbidden(_regulation_row(db, plan_date, code)):
            continue
        price = float(row["ref_price"] or 0.0)
        stop = float(row["stop_price"] or 0.0)
        theme = str(row["theme"] or "")
        if price <= 0 or stop <= 0 or stop >= price:
            continue
        theme_value = float(expo["theme_weights"].get(theme or "未分类", 0.0)) * equity
        theme_cap_value = equity * max_theme - theme_value
        single_value = equity * max_single
        stage_value = equity * stage_cap - gross
        budget = min(theme_cap_value, single_value, stage_value, cash)
        risk_shares = _lot(equity * float(risk_cfg.get("risk_per_trade", 0.02)) / max(price - stop, price * 0.01))
        shares = min(risk_shares, _lot(budget / price))
        if shares < LOT:
            continue
        openings.append({
            "code": code,
            "name": str(row["name"] or ""),
            "strategy": str(row["strategy"] or ""),
            "score": float(row["score"] or 0),
            "grade": str(row["grade"] or ""),
            "theme": theme,
            "ref_price": price,
            "stop_price": stop,
            "target_shares": int(shares),
            "estimated_value": round(shares * price, 2),
            "buy_condition": str(row["buy_condition"] or ""),
            "reasons": str(row["reasons_json"] or ""),
            "risks": str(row["risks_json"] or ""),
        })
    return openings


def save_advice(db: Database, result: dict[str, Any]) -> None:
    """建议本身不落库（避免把预览当成交）；仅记录动作到 recommendation_outcomes 由对账负责。"""
    return None
