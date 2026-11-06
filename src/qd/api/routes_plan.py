"""次日计划与情绪预测接口（收盘后生成，次日竞价微调）。"""

from __future__ import annotations

from fastapi import APIRouter, Query

from qd.api.deps import get_config, get_database, resolve_date
from qd.api.serializers import loads, records, row_dict
from qd.predict.planner import max_positions_of, normal_risk_state, plan_account, plan_risk_state

router = APIRouter(prefix="/api", tags=["plan"])


def _group_signals(df) -> list[dict]:
    """同一代码可能来自多个策略，合并为一行并保留策略列表。"""
    grouped: dict[str, dict] = {}
    for _, row in df.iterrows():
        code = str(row["code"])
        item = row_dict(row)
        item["reasons"] = loads(item.pop("reasons_json", None), []) or []
        item["risks"] = loads(item.pop("risks_json", None), []) or []
        item["invalidation"] = loads(item.pop("invalidation_json", None), []) or []
        item["fallback"] = loads(item.pop("fallback_json", None), []) or []
        item["identities"] = loads(item.get("identities"), []) or []
        item["strategies"] = [item.get("strategy")]
        current = grouped.get(code)
        if current is None:
            grouped[code] = item
            continue
        current["strategies"].extend(item["strategies"])
        current["reasons"] = list(dict.fromkeys(current["reasons"] + item["reasons"]))
        current["risks"] = list(dict.fromkeys(current["risks"] + item["risks"]))
        if float(item.get("score") or 0) > float(current.get("score") or 0):
            item["strategies"] = current["strategies"]
            item["reasons"] = current["reasons"]
            item["risks"] = current["risks"]
            grouped[code] = item
    out = list(grouped.values())
    out.sort(key=lambda x: (int(x.get("priority") or 99), -float(x.get("score") or 0)))
    return out


@router.get("/plan")
def plan(date: str | None = Query(default=None)) -> dict:
    db = get_database()
    cfg = get_config()
    target = resolve_date(db, date)
    if not target:
        return {
            "date": "", "available": False, "core": [], "alt": [], "watch": [], "summary": {},
            "capital": 0.0, "equity": 0.0, "capital_source": "reference",
            "max_positions": max_positions_of(cfg), "executable_count": 0,
            "risk_state": normal_risk_state(),
        }
    market = db.query("SELECT * FROM market_daily WHERE date = ?", (target,))
    market_row = {} if market.empty else row_dict(market.iloc[0])
    signals = db.query(
        "SELECT * FROM signals WHERE date = ? ORDER BY priority, score DESC", (target,)
    )
    candidates = _group_signals(signals)
    core = [c for c in candidates if c.get("grade") == "核心"]
    alt = [c for c in candidates if c.get("grade") == "备选"]
    watch = [c for c in candidates if c.get("grade") == "观察"]
    account = plan_account(db, cfg, target)
    risk_state = plan_risk_state(db, cfg, target)
    executable_count = sum(
        1
        for c in candidates
        if int(c.get("shares") or 0) > 0 and str(c.get("entry_mode") or "") != "none"
    )
    themes = db.query(
        "SELECT theme, zt_count, max_board, zt_1, zt_1_ratio, theme_state, "
        "leader_code, leader_boards FROM theme_daily WHERE date = ? "
        "ORDER BY zt_count DESC, heat DESC LIMIT 10",
        (target,),
    )
    theme_structure = [
        {
            "theme": str(row["theme"]),
            "state": str(row.get("theme_state") or ""),
            "zt_count": int(row.get("zt_count") or 0),
            "max_board": int(row.get("max_board") or 0),
            "zt_1": int(row.get("zt_1") or 0),
            "zt_1_ratio": round(float(row.get("zt_1_ratio") or 0.0), 4),
            "leader_code": str(row.get("leader_code") or ""),
            "leader_boards": int(row.get("leader_boards") or 0),
        }
        for _, row in themes.iterrows()
        if int(row.get("zt_count") or 0) > 0
    ]
    return {
        "date": target,
        "available": not market.empty or bool(candidates),
        "stage": market_row.get("stage") or "混沌",
        "raw_stage": market_row.get("raw_stage"),
        "heat": market_row.get("heat"),
        "confidence": market_row.get("confidence"),
        "position_suggestion": market_row.get("position_suggestion"),
        "forbidden": str(market_row.get("stage") or "") in ("冰点", "退潮"),
        "forbidden_reason": "冰点/退潮阶段禁止新开仓，只处理持仓",
        "capital": round(float(account.get("capital") or 0.0), 2),
        "equity": round(float(account.get("equity") or 0.0), 2),
        "capital_source": account.get("capital_source"),
        "max_positions": max_positions_of(cfg),
        "executable_count": executable_count,
        "risk_state": risk_state,
        "theme_regime": market_row.get("theme_regime"),
        "mainline_theme": market_row.get("mainline_theme"),
        "mainline_state": market_row.get("mainline_state"),
        "first_board_ratio": market_row.get("first_board_ratio"),
        "rotation_flag": bool(market_row.get("rotation_flag")),
        "theme_structure": theme_structure,
        "summary": {
            "count": len(candidates),
            "core": len(core),
            "alt": len(alt),
            "watch": len(watch),
            "max_score": max((float(c.get("score") or 0) for c in candidates), default=0.0),
        },
        "core": core,
        "alt": alt,
        "watch": watch,
        "candidates": candidates,
    }


@router.get("/forecast")
def forecast(date: str | None = Query(default=None)) -> dict:
    db = get_database()
    target = resolve_date(db, date)
    if not target:
        return {"date": "", "available": False}
    stored = db.query("SELECT * FROM cycle_forecast WHERE date = ?", (target,))
    if not stored.empty:
        return {"date": target, "available": True, **row_dict(stored.iloc[0])}
    market = db.query("SELECT * FROM market_daily WHERE date <= ? ORDER BY date", (target,))
    if market.empty:
        return {"date": target, "available": False}
    from qd.predict.forecast import compute_forecast

    min_samples = int(get_config().get("holdout", {}).get("forecast_min_samples", 20))
    result = compute_forecast(market, target, min_samples)
    return {"available": True, **result}
