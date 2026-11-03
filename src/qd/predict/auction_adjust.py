"""竞价微调：竞价评分、direct_buy/wait/cancel 决策与组合约束降级。

竞价涨幅统一用百分数（3.5 表示 3.5%）；配置阈值用小数（0.03）。
"""

from __future__ import annotations

import json
from typing import Any

import pandas as pd

from qd.risk.budget import BrakeState, evaluate_brakes
from qd.utils.symbols import limit_percent

DECISION_COLS = [
    "date", "code", "score", "pct_amount_ratio", "path_slope",
    "path_drawdown", "theme_strength", "action", "reason", "fallback_json",
]

SCORE_WEIGHTS = {"gap": 0.35, "amount": 0.25, "path": 0.25, "theme": 0.15}


def _auction_cfg(cfg: dict) -> dict:
    return cfg.get("auction", {}) or {}


def strong_range(cfg: dict, code: str, is_st: bool = False) -> tuple[float, float, float]:
    """返回 (强买涨幅下限, 上限, 涨停幅度)，均为小数。"""
    auc = _auction_cfg(cfg)
    limit = limit_percent(code, is_st)
    key = "strong_pct_max_20pct_board" if limit >= 0.20 else "strong_pct_max_10pct_board"
    return (
        float(auc.get("strong_pct_min", 0.03)),
        float(auc.get(key, 0.12 if limit >= 0.20 else 0.07)),
        float(limit),
    )


def _pct_fraction(metrics: dict) -> float:
    try:
        return float(metrics.get("auction_pct") or 0.0) / 100.0
    except (TypeError, ValueError):
        return 0.0


def score_auction(
    metrics: dict,
    cfg: dict,
    code: str,
    theme_strength: float | None = None,
    is_st: bool = False,
) -> dict:
    """按竞价涨幅、量能、路径与题材强度加权评分；缺失项自动降权。"""
    min_pct, max_pct, _ = strong_range(cfg, code, is_st)
    pct = _pct_fraction(metrics)
    parts: dict[str, tuple[float, float]] = {}

    if min_pct <= pct <= max_pct:
        gap = 100.0
    elif pct < min_pct:
        gap = max(0.0, 100.0 * (1 - (min_pct - pct) / max(min_pct, 1e-6)))
    else:
        gap = max(0.0, 100.0 * (1 - (pct - max_pct) / max(max_pct, 1e-6)))
    parts["gap"] = (gap, SCORE_WEIGHTS["gap"])

    ratio = metrics.get("prev_amount_ratio")
    if ratio is not None:
        floor = float(_auction_cfg(cfg).get("strong_amount_ratio_min", 0.03))
        parts["amount"] = (min(1.0, float(ratio) / max(floor, 1e-6)) * 100.0, SCORE_WEIGHTS["amount"])

    slope = metrics.get("path_slope")
    drawdown = metrics.get("path_drawdown")
    if slope is not None or drawdown is not None:
        slope_score = 100.0 if float(slope or 0.0) >= 0.5 else max(0.0, 50.0 + float(slope or 0.0) * 20.0)
        dd_limit = float(_auction_cfg(cfg).get("path_drawdown_max", 0.02)) * 100.0
        dd_score = 100.0 if dd_limit <= 0 else max(0.0, 100.0 * (1 - float(drawdown or 0.0) / dd_limit))
        parts["path"] = (0.6 * slope_score + 0.4 * dd_score, SCORE_WEIGHTS["path"])

    if theme_strength is not None:
        parts["theme"] = (max(0.0, min(100.0, float(theme_strength))), SCORE_WEIGHTS["theme"])

    total_weight = sum(w for _, w in parts.values()) or 1.0
    score = sum(v * w for v, w in parts.values()) / total_weight
    return {
        "score": round(score, 2),
        "components": {k: round(v, 2) for k, (v, _) in parts.items()},
    }


def decide_action(
    metrics: dict,
    cfg: dict,
    code: str,
    stage_allowed: bool = True,
    theme_strength: float | None = None,
    is_st: bool = False,
    entry_mode: str = "auction",
) -> dict:
    """真实竞价动作：满足强买条件 direct_buy，边缘 wait，破位 cancel。

    entry_mode="auction" 要求竞价涨幅≥3% 且量能/路径/题材达标；
    entry_mode="open" 表示开盘买入，只要开盘涨幅在 -2%~上限区间即可，不强制竞价量能。
    """
    min_pct, max_pct, limit = strong_range(cfg, code, is_st)
    pct = _pct_fraction(metrics)
    scored = score_auction(metrics, cfg, code, theme_strength, is_st)
    reasons: list[str] = []
    open_mode = str(entry_mode or "auction") == "open"
    if open_mode:
        # 开盘买入不接明显低开：低开超过 1% 视为走弱
        min_pct = float(_auction_cfg(cfg).get("open_pct_min", -0.01))

    if not stage_allowed:
        return {**scored, "action": "cancel", "reason": "当前情绪阶段禁止新开仓"}
    if open_mode:
        if pct < min_pct:
            return {**scored, "action": "cancel", "reason": f"开盘低开/涨幅不足 {pct * 100:.1f}%"}
    else:
        if pct < 0:
            return {**scored, "action": "cancel", "reason": f"竞价低开 {pct * 100:.1f}%"}
        if pct < min_pct:
            return {**scored, "action": "wait", "reason": f"竞价涨幅 {pct * 100:.1f}% 低于强买下限 {min_pct * 100:.0f}%"}
    if pct > max_pct:
        if pct >= limit * 0.95:
            return {**scored, "action": "cancel", "reason": "高开接近涨停，无法保证成交"}
        return {**scored, "action": "wait", "reason": f"高开 {pct * 100:.1f}% 超过 {max_pct * 100:.0f}% 上限"}

    if open_mode:
        reasons.append("开盘涨幅处于可买入区间")
        return {**scored, "action": "direct_buy", "reason": "；".join(reasons)}

    ratio = metrics.get("prev_amount_ratio")
    if ratio is not None and float(ratio) < float(_auction_cfg(cfg).get("strong_amount_ratio_min", 0.03)):
        return {**scored, "action": "wait", "reason": f"竞价额/昨日额仅 {float(ratio) * 100:.1f}%，量能不足"}

    slope = metrics.get("path_slope")
    if slope is not None and float(slope) < 0:
        return {**scored, "action": "wait", "reason": "9:20 后竞价路径走弱"}
    drawdown = metrics.get("path_drawdown")
    dd_limit = float(_auction_cfg(cfg).get("path_drawdown_max", 0.02)) * 100.0
    if drawdown is not None and float(drawdown) > dd_limit:
        return {**scored, "action": "wait", "reason": f"竞价路径回撤 {float(drawdown):.1f}% 过大"}

    theme_min = float(_auction_cfg(cfg).get("theme_strength_min", 40.0))
    if theme_strength is not None and float(theme_strength) < theme_min:
        return {**scored, "action": "wait", "reason": f"同题材竞价强度 {float(theme_strength):.0f} 偏弱"}

    reasons.append("竞价涨幅、量能、路径与题材强度均达标")
    return {**scored, "action": "direct_buy", "reason": "；".join(reasons)}


def proxy_decision(
    open_price: float,
    preclose: float,
    cfg: dict,
    code: str,
    stage_allowed: bool = True,
    is_st: bool = False,
    entry_mode: str = "auction",
) -> dict:
    """开盘价代理：历史无真实竞价时，用开盘涨幅复用 decide_action 口径。"""
    if preclose <= 0 or open_price <= 0:
        return {"action": "cancel", "score": 0.0, "reason": "缺少开盘价/昨收", "quality": "proxy"}
    pct = open_price / preclose - 1
    metrics = {"auction_price": open_price, "auction_pct": pct * 100}
    decision = decide_action(
        metrics, cfg, code,
        stage_allowed=stage_allowed,
        is_st=is_st,
        entry_mode=entry_mode,
    )
    return {**decision, "quality": "proxy"}


def _fallback_of(row) -> list[dict]:
    try:
        raw = row.get("fallback_json")
    except (AttributeError, TypeError):
        return []
    if raw is None or (isinstance(raw, float) and pd.isna(raw)):
        return []
    try:
        data = json.loads(str(raw))
    except (TypeError, ValueError, json.JSONDecodeError):
        return []
    return data if isinstance(data, list) else []


def _unfillable(decision: dict) -> bool:
    """竞价/开盘涨幅过高或一字板导致的“买不到”，不是策略失败。"""
    if str(decision.get("action") or "") not in ("cancel", "wait"):
        return False
    reason = str(decision.get("reason") or "")
    if "低开" in reason:
        return False
    return any(token in reason for token in ("高开", "涨停", "一字"))


def _downgrade(decision: dict, action: str, reason: str) -> dict:
    out = dict(decision)
    out["action"] = action
    out["reason"] = f"{decision.get('reason', '')}；{reason}" if decision.get("reason") else reason
    out["downgraded"] = True
    return out


def apply_constraints(
    decision: dict,
    cfg: dict,
    theme: str = "",
    theme_exposure: float = 0.0,
    gross_exposure: float = 0.0,
    stage_allowed: bool = True,
    brake: BrakeState | None = None,
    cash_ratio: float | None = None,
) -> dict:
    """在竞价动作上叠加组合约束：同题材上限、总仓位、刹车与现金。"""
    if decision.get("action") == "cancel":
        return decision
    risk = cfg.get("risk", {}) or {}
    if not stage_allowed:
        return _downgrade(decision, "cancel", "当前情绪阶段禁止新开仓")
    if brake is not None and (brake.pause_new or brake.reduce_only):
        return _downgrade(decision, "cancel", brake.reason or "回撤刹车禁止开仓")
    max_theme = float(risk.get("max_theme_exposure", 0.50))
    if theme and float(theme_exposure) >= max_theme:
        return _downgrade(decision, "cancel", f"同题材仓位已达 {float(theme_exposure) * 100:.0f}% 上限")
    max_gross = float(risk.get("max_gross_exposure", 0.95))
    if float(gross_exposure) >= max_gross:
        return _downgrade(decision, "wait", f"总仓位 {float(gross_exposure) * 100:.0f}% 已达上限")
    if cash_ratio is not None and float(cash_ratio) < 0.05:
        return _downgrade(decision, "wait", "可用资金不足")
    return decision


def _portfolio_state(db, cfg: dict, date: str) -> dict:
    snap = db.query(
        "SELECT snapshot_id, cash, total_equity FROM portfolio_snapshots WHERE trade_date <= ? "
        "ORDER BY trade_date DESC LIMIT 1",
        (date,),
    )
    brake = None
    dd_df = db.query("SELECT drawdown FROM portfolio_daily WHERE date <= ? ORDER BY date DESC LIMIT 1", (date,))
    if not dd_df.empty:
        brake = evaluate_brakes(float(dd_df.iloc[0]["drawdown"] or 0.0), cfg.get("risk", {}) or {})
    if snap.empty:
        return {"brake": brake}
    sid = str(snap.iloc[0]["snapshot_id"])
    cash = float(snap.iloc[0]["cash"] or 0.0)
    equity = float(snap.iloc[0]["total_equity"] or 0.0)
    pos = db.query("SELECT theme, market_value FROM positions WHERE snapshot_id = ?", (sid,))
    theme_values: dict[str, float] = {}
    if not pos.empty:
        for _, row in pos.iterrows():
            theme = str(row.get("theme") or "")
            theme_values[theme] = theme_values.get(theme, 0.0) + float(row.get("market_value") or 0.0)
    gross = sum(theme_values.values()) / equity if equity > 0 else 0.0
    return {
        "cash": cash,
        "equity": equity,
        "gross_exposure": gross,
        "theme_values": theme_values,
        "cash_ratio": cash / equity if equity > 0 else None,
        "brake": brake,
    }


def build_decisions(
    db,
    cfg: dict,
    date: str,
    plan_date: str | None = None,
    write: bool = True,
) -> dict:
    """读取 auction_daily + T 日 signals，生成最终买入/观察/放弃清单。"""
    date = str(date)[:10]
    if not plan_date:
        df = db.query("SELECT date FROM signals WHERE date < ? ORDER BY date DESC LIMIT 1", (date,))
        plan_date = "" if df.empty else str(df.iloc[0]["date"])
    plan_date = str(plan_date)[:10]

    market = db.query("SELECT stage FROM market_daily WHERE date = ?", (plan_date,))
    stage = str(market.iloc[0]["stage"] or "混沌") if not market.empty else "混沌"
    from qd.strategies.base import FORBIDDEN_STAGES

    stage_allowed = stage not in FORBIDDEN_STAGES

    signals = db.query(
        "SELECT date, strategy, code, name, theme, score, priority, entry_mode, shares, "
        "trigger_low, trigger_high, boards, theme_state, fallback_json FROM signals WHERE date = ? "
        "ORDER BY priority, score DESC",
        (plan_date,),
    )
    auction = db.query("SELECT * FROM auction_daily WHERE date = ?", (date,))
    auction_map = {str(r["code"]): r.to_dict() for _, r in auction.iterrows()} if not auction.empty else {}

    portfolio = _portfolio_state(db, cfg, date)
    brake = portfolio.get("brake")

    decisions: list[dict] = []
    seen: set[str] = set()
    for _, sig in signals.iterrows():
        code = str(sig["code"])
        if code in seen:
            continue
        seen.add(code)
        theme = str(sig.get("theme") or "")
        entry_mode = str(sig.get("entry_mode") or "auction")
        plan_shares = sig.get("shares")
        plan_none = entry_mode == "none"
        if plan_shares is not None and not pd.isna(plan_shares):
            plan_none = plan_none or int(plan_shares) <= 0
        row = auction_map.get(code)
        if row is None:
            decision = {"action": "wait", "score": 0.0, "reason": "无竞价数据，等开盘确认"}
            metrics = {}
        else:
            metrics = {
                "auction_price": row.get("auction_price"),
                "auction_pct": row.get("auction_pct"),
                "prev_amount_ratio": row.get("prev_amount_ratio"),
                "path_slope": row.get("path_slope"),
                "path_drawdown": row.get("path_drawdown"),
            }
            decision = decide_action(
                metrics, cfg, code,
                stage_allowed=stage_allowed,
                theme_strength=row.get("theme_strength"),
                entry_mode=entry_mode,
            )
        theme_value = float((portfolio.get("theme_values") or {}).get(theme, 0.0))
        equity = float(portfolio.get("equity") or 0.0)
        decision = apply_constraints(
            decision, cfg, theme=theme,
            theme_exposure=theme_value / equity if equity > 0 else 0.0,
            gross_exposure=float(portfolio.get("gross_exposure") or 0.0),
            stage_allowed=stage_allowed,
            brake=brake,
            cash_ratio=portfolio.get("cash_ratio"),
        )
        if plan_none:
            decision = {
                **decision,
                "action": "cancel",
                "reason": f"{decision.get('reason', '')}；计划股数为 0（观察/一字板/仓位不足），不执行买入"
                if decision.get("reason") else "计划股数为 0（观察/一字板/仓位不足），不执行买入",
            }
        fallback = _fallback_of(sig)
        decision["fallback"] = fallback
        if fallback and _unfillable(decision):
            names = "、".join(f"{item.get('code', '')} {item.get('name', '')}" for item in fallback)
            decision["reason"] = f"{decision.get('reason', '')}；买不到不追，同题材低位备选：{names}"
        decisions.append({
            "date": date,
            "plan_date": plan_date,
            "code": code,
            "name": str(sig.get("name") or ""),
            "strategy": str(sig.get("strategy") or ""),
            "theme": theme,
            "score": float(decision.get("score") or 0.0),
            "pct_amount_ratio": metrics.get("prev_amount_ratio"),
            "path_slope": metrics.get("path_slope"),
            "path_drawdown": metrics.get("path_drawdown"),
            "theme_strength": (auction_map.get(code) or {}).get("theme_strength"),
            "action": str(decision.get("action") or "wait"),
            "reason": str(decision.get("reason") or ""),
            "downgraded": bool(decision.get("downgraded")),
            "entry_mode": entry_mode,
            "shares": int(plan_shares) if plan_shares is not None and not pd.isna(plan_shares) else 0,
            "trigger_low": sig.get("trigger_low"),
            "trigger_high": sig.get("trigger_high"),
            "buy_price": round(float(metrics.get("auction_price") or 0.0), 2)
            if str(decision.get("action")) == "direct_buy" and entry_mode == "auction"
            else 0.0,
            "fallback": fallback,
            "fallback_json": json.dumps(fallback, ensure_ascii=False),
        })

    if write and decisions:
        db.execute("DELETE FROM auction_decisions WHERE date = ?", (date,))
        db.upsert(
            "auction_decisions",
            pd.DataFrame(decisions),
            DECISION_COLS,
        )
        for sig_row in signals.itertuples(index=True):
            match = next((d for d in decisions if d["code"] == str(sig_row.code)), None)
            if match:
                db.execute(
                    "UPDATE signals SET auction_state = ? WHERE date = ? AND strategy = ? AND code = ?",
                    (match["action"], plan_date, str(sig_row.strategy), str(sig_row.code)),
                )

    summary = {
        "direct_buy": sum(1 for d in decisions if d["action"] == "direct_buy"),
        "wait": sum(1 for d in decisions if d["action"] == "wait"),
        "cancel": sum(1 for d in decisions if d["action"] == "cancel"),
    }
    return {
        "date": date,
        "plan_date": plan_date,
        "stage": stage,
        "stage_allowed": stage_allowed,
        "summary": summary,
        "decisions": decisions,
    }
