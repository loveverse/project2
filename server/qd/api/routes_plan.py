"""次日计划与情绪预测接口（收盘后生成，次日竞价微调）。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from qd.predict.ultra_relay import intraday_watch
from qd.predict.daily_selection import select_daily_top
from qd.strategies.profiles import FOCUS_PROFILES, RELAY_PROFILES, apply_strategy_profile
from qd.utils.calendar import now_cn

from qd.api.deps import get_config, get_database, resolve_date, resolve_live_date
from qd.api.serializers import loads, records, row_dict
from qd.predict import plan_rules
from qd.predict.planner import max_positions_of, normal_risk_state, plan_account, plan_risk_state
from qd.strategies.base import ANCHOR_WARNING, REG_FORBIDDEN_STATES
from qd.utils.symbols import board_of, limit_percent, normalize_code

router = APIRouter(prefix="/api", tags=["plan"])

_NEW_REG_FIELDS = ("reg_state", "is_black_room", "anchor_warning", "anchor_health")


def _flag(value) -> bool:
    return bool(value) if value is not None else False


def _regulation_map(db, date: str) -> dict[str, dict]:
    """读取 target date 的监管状态；缺表/为空时返回空映射。"""
    try:
        frame = db.query(
            "SELECT code, reg_state, is_black_room, trade_forbidden, anchor_health "
            "FROM stock_regulation_daily WHERE date = ?",
            (str(date)[:10],),
        )
    except Exception:  # noqa: BLE001 - 旧库缺表时降级
        return {}
    if frame is None or frame.empty:
        return {}
    out: dict[str, dict] = {}
    for _, row in frame.iterrows():
        code = normalize_code(str(row.get("code") or ""))
        if code:
            out[code] = row.to_dict()
    return out


def _split_anchor(candidates: list[dict], reg_map: dict[str, dict]) -> tuple[list[dict], list[dict]]:
    """按监管日表兜底：禁买候选移入锚定列表，其余保留为买入候选。"""
    buy: list[dict] = []
    anchor: list[dict] = []
    for item in candidates:
        code = normalize_code(str(item.get("code") or ""))
        reg = reg_map.get(code)
        if not reg:
            buy.append(item)
            continue
        item["reg_state"] = str(reg.get("reg_state") or item.get("reg_state") or "")
        item["is_black_room"] = _flag(reg.get("is_black_room")) or _flag(item.get("is_black_room"))
        item["anchor_health"] = str(reg.get("anchor_health") or item.get("anchor_health") or "")
        forbidden = (
            _flag(reg.get("trade_forbidden"))
            or item["is_black_room"]
            or item["reg_state"] in REG_FORBIDDEN_STATES
        )
        if forbidden:
            item["anchor_warning"] = ANCHOR_WARNING
            anchor.append(item)
        else:
            buy.append(item)
    return buy, anchor


def _group_signals(df) -> list[dict]:
    """同一代码可能来自多个策略，合并为一行并保留策略列表。"""
    grouped: dict[str, dict] = {}
    for _, row in df.iterrows():
        code = str(row["code"])
        item = row_dict(row)
        for field, default in (
            ("reg_state", ""), ("is_black_room", False), ("anchor_warning", ""), ("anchor_health", ""),
        ):
            item.setdefault(field, default)
        item["reasons"] = loads(item.pop("reasons_json", None), []) or []
        item["risks"] = loads(item.pop("risks_json", None), []) or []
        item["invalidation"] = loads(item.pop("invalidation_json", None), []) or []
        item["fallback"] = loads(item.pop("fallback_json", None), []) or []
        item["identities"] = loads(item.get("identities"), []) or []
        item["score_breakdown"] = loads(item.pop("score_json", None), {}) or {}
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
            for field in _NEW_REG_FIELDS:
                if not item.get(field) and current.get(field):
                    item[field] = current[field]
            grouped[code] = item
    out = list(grouped.values())
    out.sort(key=lambda x: (int(x.get("priority") or 99), -float(x.get("score") or 0)))
    return out


@router.get("/plan/anchors")
def anchor_panel(date: str | None = None, profile: str = "anchor_relay") -> dict:
    """固定前一交易日的主线与个股，避免用当日收盘反推盘中锚点。"""
    from qd.features.anchor_relay import intraday_groups

    if profile not in ("anchor_relay", *FOCUS_PROFILES):
        raise HTTPException(status_code=422, detail="未知锚定档案")

    db = get_database()
    day = resolve_live_date(db, date)
    sessions = db.query("SELECT date FROM trade_calendar WHERE date <= ? ORDER BY date DESC LIMIT 2", (day,))
    if len(sessions) < 2 or str(sessions.date.iloc[0])[:10] != day:
        raise HTTPException(status_code=404, detail="请选有前一交易日的交易日")
    ref = str(sessions.date.iloc[1])[:10]
    if db.query("SELECT date FROM market_daily WHERE date=?", (ref,)).empty:
        raise HTTPException(status_code=404, detail=f"缺少 {ref} 的收盘行情")
    cfg = apply_strategy_profile(get_config(), profile)
    plan = select_daily_top(db, cfg, ref, include_gem_star=False)
    return dict(date=day, profile=profile, reference=ref, cycle=plan["cycle"], block_reason=plan["block_reason"],
                groups=intraday_groups(db, day, plan))


@router.get("/plan/relay")
def relay_plan(date: str | None = None, include_gem_star: bool = False, profile: str = "ultra_relay") -> dict:
    """只读研究视图，和回测共用收盘选股，盘中观察不改写历史计划。"""
    if profile not in RELAY_PROFILES:
        raise HTTPException(status_code=422, detail="未知的超短研究档案")
    db = get_database()
    cfg = apply_strategy_profile(get_config(), profile)
    day = resolve_date(db, date)
    if not day or db.query("SELECT date FROM market_daily WHERE date=?", (day,)).empty:
        raise HTTPException(status_code=404, detail="该日没有收盘行情，请选择已同步的交易日")
    plan = select_daily_top(db, cfg, day, include_gem_star=include_gem_star)
    settings = cfg["strategies"]["daily_selection"]
    plan["profile"] = profile
    plan["live"] = None if date else intraday_watch(db, now_cn(), plan, settings)
    latest = db.query("SELECT date FROM stock_limit_reason WHERE confidence='exact' "
                      "AND date<=? ORDER BY date DESC LIMIT 1", (day,))
    plan["last_source_date"] = None if latest.empty else str(latest.iloc[0]["date"])[:10]
    return plan


@router.get("/plan")
def plan(
    date: str | None = Query(default=None),
    include_gem_star: bool | None = Query(default=None),
) -> dict:
    db = get_database()
    cfg = get_config()
    target = resolve_date(db, date)
    if not target:
        return {
            "date": "", "available": False, "core": [], "alt": [], "watch": [], "anchor": [],
            "summary": {},
            "capital": 0.0, "equity": 0.0, "capital_source": "reference",
            "max_positions": max_positions_of(cfg), "executable_count": 0,
            "risk_state": normal_risk_state(),
            "include_gem_star": bool(include_gem_star),
        }
    market = db.query("SELECT * FROM market_daily WHERE date = ?", (target,))
    market_row = {} if market.empty else row_dict(market.iloc[0])
    signals = db.query(
        "SELECT * FROM signals WHERE date = ? ORDER BY priority, score DESC", (target,)
    )
    grouped = _group_signals(signals)
    try:
        tier_rows = db.query(
            "SELECT theme_name, tier FROM theme_mainline_daily WHERE date = ?", (target,)
        )
        theme_tiers = {
            str(row["theme_name"]): str(row.get("tier") or "")
            for _, row in tier_rows.iterrows()
        }
    except Exception:  # noqa: BLE001 - 旧库缺表时按空层级
        theme_tiers = {}
    cfg_strategies = cfg.get("strategies", {}) or {}
    ds_cfg = cfg_strategies.get("daily_selection", {}) or {}
    resonance_cfg = cfg_strategies.get("resonance", {}) or {}
    stage = str(market_row.get("stage") or "混沌")
    index_ret = float(market_row.get("index_ret") or 0.0)
    resonance_threshold = float(resonance_cfg.get("index_ret_min", 0.8))
    stage_threshold = (resonance_cfg.get("stage_index_ret_min") or {}).get(stage)
    if stage_threshold is not None:
        resonance_threshold = float(stage_threshold)
    allow_weak = bool(ds_cfg.get("allow_weak_trade", True))
    include_gem = bool(ds_cfg.get("include_gem_star", False)) if include_gem_star is None else bool(include_gem_star)
    if not include_gem:
        grouped = [
            item for item in grouped
            if board_of(normalize_code(str(item.get("code") or ""))) not in ("cy", "kc")
        ]
    weak_market = bool((stage in ("冰点", "退潮") or index_ret < resonance_threshold) and allow_weak)
    risk_cfg = cfg.get("risk", {}) or {}
    if weak_market:
        position_cap = float(ds_cfg.get("weak_position_cap", 0.10))
        single_cap = float(ds_cfg.get("weak_single_cap", 0.05))
        top_n = int(ds_cfg.get("weak_top_n", 3))
    else:
        position_cap = float((risk_cfg.get("stage_position_cap") or {}).get(stage, 0.20))
        single_cap = float(risk_cfg.get("max_single_position", 0.30))
        top_n = int(ds_cfg.get("top_n", 10))
    auction = plan_rules.auction_view(db, target)
    auction_map = auction.get("by_code") or {}
    for item in grouped:
        code = normalize_code(str(item.get("code") or ""))
        item.update(auction_map.get(code, {"auction_action": "pending", "auction_reason": "竞价未定稿"}))
        item["theme_tier"] = theme_tiers.get(str(item.get("theme") or ""), item.get("theme_tier") or "")
        item["role"] = item.get("primary_identity") or item.get("role") or ""
        item["weak_market"] = weak_market
        item["position_cap"] = position_cap
        item["single_cap"] = single_cap
        limit = limit_percent(code, False)
        ref_price = float(item.get("ref_price") or 0.0)
        item["limit_pct"] = round(limit, 4)
        item["limit_up_price"] = round(ref_price * (1 + limit), 2) if ref_price > 0 else 0.0
    # 监管兜底：signals 中残留的禁买票（例如历史数据）移入锚定列表，不参与买入
    candidates, anchor = _split_anchor(grouped, _regulation_map(db, target))
    block_reason = ""
    if not candidates:
        if stage in ("冰点", "退潮") and not allow_weak:
            block_reason = "冰点/退潮阶段禁止新开仓"
        elif index_ret < resonance_threshold:
            block_reason = f"T 日指数 {index_ret:.2f}% 低于共振阈值 {resonance_threshold:.2f}%"
        else:
            block_reason = "今日无符合条件的策略候选"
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
        "forbidden": stage in ("冰点", "退潮") and not allow_weak,
        "forbidden_reason": (
            "冰点/退潮阶段禁止新开仓，只处理持仓"
            if stage in ("冰点", "退潮") and not allow_weak else ""
        ),
        "weak_market": weak_market,
        "position_cap": round(position_cap, 4),
        "single_cap": round(single_cap, 4),
        "top_n": top_n,
        "include_gem_star": include_gem,
        "index_ret": round(index_ret, 4),
        "resonance_threshold": resonance_threshold,
        "block_reason": block_reason,
        "auction_date": str(auction.get("auction_date") or ""),
        "auction_available": bool(auction.get("available")),
        "auction_summary": auction.get("summary") or {},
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
            "anchor": len(anchor),
            "max_score": max((float(c.get("score") or 0) for c in candidates), default=0.0),
        },
        "core": core,
        "alt": alt,
        "watch": watch,
        "anchor": anchor,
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
