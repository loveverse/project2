"""次日计划：情绪预测 + 四策略候选 + 写入可执行的 signals。"""

from __future__ import annotations

import json
from typing import Any

import pandas as pd

from qd.features.stock_identity import IDENTITY_PRIORITY
from qd.learn.params import active_params, apply_params
from qd.predict import plan_rules
from qd.predict.daily_selection import select_daily_top
from qd.predict.forecast import compute_forecast, save_forecast
from qd.risk.budget import evaluate_brakes
from qd.risk.sizing import (
    liquidity_cap,
    single_cap,
    size_shares,
    stage_budget as stage_budget_value,
    theme_budget,
)
from qd.store.db import Database
from qd.store.repository import Repository
from qd.strategies.base import FORBIDDEN_STAGES, StrategyContext, grade_of
from qd.strategies.registry import collect
from qd.strategies.scoring import summarize
from qd.utils.symbols import is_st_name, limit_percent, normalize_code

SIGNAL_COLS = [
    "date", "strategy", "code", "name", "score", "grade", "buy_condition",
    "ref_price", "stop_price", "target_price", "max_hold", "priority",
    "reasons_json", "risks_json", "theme", "anchor_relation", "auction_state",
    "entry_mode", "trigger_low", "trigger_high", "shares", "risk_amount",
    "invalidation_json", "capital_source", "position_hint",
    "boards", "theme_state", "fallback_json",
    "setup", "identities", "primary_identity", "dragon_state", "exit_hint", "take_profit_mode",
    "reg_state", "is_black_room", "anchor_warning", "anchor_health", "score_json",
]

DEFAULT_CAPITAL = 100000.0
DEFAULT_STAGE_CAP = 0.20
AUCTION_SCORE_MIN = 70.0
LIQUIDITY_LOOKBACK = 20


def _opt(value: Any) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return None if pd.isna(number) else number


def _flag(row: Any, key: str) -> bool:
    if row is None:
        return False
    try:
        value = row.get(key) if isinstance(row, dict) else row[key]
    except (KeyError, IndexError, TypeError):
        return False
    return bool(value) if value is not None and not pd.isna(value) else False


def plan_account(db: Database, cfg: dict[str, Any], date: str) -> dict[str, Any]:
    """读取真实资金/持仓；没有可用快照时回退到配置参考资金。"""
    date = str(date)[:10]
    capital_ref = float(_opt(cfg.get("backtest", {}).get("capital")) or DEFAULT_CAPITAL)
    snap = db.query(
        "SELECT snapshot_id, cash, total_equity FROM portfolio_snapshots "
        "WHERE trade_date <= ? ORDER BY trade_date DESC, created_at DESC LIMIT 1",
        (date,),
    )
    if snap.empty:
        return {
            "snapshot_id": "",
            "cash": capital_ref,
            "capital": capital_ref,
            "equity": capital_ref,
            "gross_value": 0.0,
            "theme_values": {},
            "positions_count": 0,
            "capital_source": "reference",
        }

    row = snap.iloc[0]
    equity = _opt(row.get("total_equity"))
    if equity is None or equity <= 0:
        return {
            "snapshot_id": "",
            "cash": capital_ref,
            "capital": capital_ref,
            "equity": capital_ref,
            "gross_value": 0.0,
            "theme_values": {},
            "positions_count": 0,
            "capital_source": "reference",
        }

    snapshot_id = str(row.get("snapshot_id") or "")
    pos = db.query(
        "SELECT code, theme, shares, market_value, current_price FROM positions WHERE snapshot_id = ?",
        (snapshot_id,),
    )
    gross_value = 0.0
    theme_values: dict[str, float] = {}
    for _, item in pos.iterrows():
        market_value = _opt(item.get("market_value"))
        if market_value is None:
            market_value = (_opt(item.get("current_price")) or 0.0) * int(item.get("shares") or 0)
        market_value = max(0.0, float(market_value or 0.0))
        gross_value += market_value
        theme = str(item.get("theme") or "")
        theme_values[theme] = theme_values.get(theme, 0.0) + market_value

    cash = _opt(row.get("cash"))
    if cash is None:
        cash = max(0.0, equity - gross_value)
    return {
        "snapshot_id": snapshot_id,
        "cash": float(cash),
        "capital": float(cash),
        "equity": float(equity),
        "gross_value": gross_value,
        "theme_values": theme_values,
        "positions_count": len(pos),
        "capital_source": "portfolio",
    }


def normal_risk_state() -> dict[str, Any]:
    return {
        "state": "normal",
        "drawdown": 0.0,
        "exposure_mult": 1.0,
        "score_min": 0.0,
        "no_add": False,
        "reduce_only": False,
        "pause_new": False,
        "reason": "",
    }


def plan_risk_state(db: Database, cfg: dict[str, Any], date: str) -> dict[str, Any]:
    """最近一次组合回撤 → 刹车档位；无收益曲线时视为 normal。"""
    df = db.query(
        "SELECT drawdown FROM portfolio_daily WHERE date <= ? ORDER BY date DESC LIMIT 1", (date,)
    )
    if df.empty:
        return normal_risk_state()
    drawdown = max(0.0, _opt(df.iloc[0].get("drawdown")) or 0.0)
    brake = evaluate_brakes(drawdown, cfg.get("risk") or {})
    active = (
        brake.exposure_mult < 1.0
        or brake.no_add
        or brake.reduce_only
        or brake.pause_new
    )
    return {
        "state": "brake" if active else "normal",
        "drawdown": brake.drawdown,
        "exposure_mult": brake.exposure_mult,
        "score_min": brake.score_min,
        "no_add": brake.no_add,
        "reduce_only": brake.reduce_only,
        "pause_new": brake.pause_new,
        "reason": brake.reason,
    }


def max_positions_of(cfg: dict[str, Any]) -> int:
    risk = cfg.get("risk", {}) or {}
    backtest = cfg.get("backtest", {}) or {}
    return int(risk.get("max_positions", backtest.get("max_positions", 4)))


def board_trigger_cap(limit: float, is_st: bool) -> float:
    """触发价允许的最高涨幅（统一由 plan_rules 提供）。"""
    return plan_rules.board_trigger_cap(limit, is_st)


def _feature_rows(db: Database, date: str, codes: list[str]) -> dict[str, dict[str, Any]]:
    if not codes:
        return {}
    placeholders = ",".join("?" for _ in codes)
    df = db.query(
        "SELECT code, name, is_st, is_one_word, is_zt, open, high, low, close, preclose, boards "
        f"FROM stock_daily_features WHERE date = ? AND code IN ({placeholders})",
        [date, *codes],
    )
    if df.empty:
        return {}
    return {normalize_code(str(row["code"])): row.to_dict() for _, row in df.iterrows()}


def _avg_amount(db: Database, code: str, date: str) -> float:
    df = db.query(
        "SELECT AVG(amount) AS avg_amount FROM ("
        "SELECT amount FROM daily_bars WHERE code = ? AND date <= ? ORDER BY date DESC LIMIT ?"
        ")",
        (code, date, LIQUIDITY_LOOKBACK),
    )
    if df.empty:
        return 0.0
    return max(0.0, _opt(df.iloc[0].get("avg_amount")) or 0.0)


def _event_bonus_map(db: Database, date: str, codes: list[str]) -> dict[str, int]:
    """读取当日涨停原因的事件催化加分（统一由 plan_rules 提供）。"""
    return plan_rules.event_bonus_map(db, date, codes)


def _apply_event_bonus(candidates: list[dict[str, Any]], bonuses: dict[str, int]) -> None:
    """把事件催化加分合并进候选分（统一由 plan_rules 提供）。"""
    plan_rules.apply_event_bonus(candidates, bonuses)


def _entry_mode(grade: str, score: float, executable: bool) -> str:
    return plan_rules.pick_entry_mode(grade, score, executable)


def _primary_identity(labels: list[str]) -> str:
    """按定位优先级取最高者；未知标签排在最后。"""
    if not labels:
        return ""
    return min(labels, key=lambda item: IDENTITY_PRIORITY.get(item, 99))


def _identity_maps(db: Database, date: str) -> tuple[dict[tuple[str, str], str], dict[str, str], set[str]]:
    """一次性读取当日定位/终结数据，供无 ctx 时补齐总龙状态与离场提示。"""
    state_by_key: dict[tuple[str, str], str] = {}
    state_by_code: dict[str, str] = {}
    try:
        frame = db.query(
            "SELECT theme_id, theme_name, code, leader_state FROM stock_identity_daily "
            "WHERE date = ?",
            (str(date)[:10],),
        )
    except Exception:  # noqa: BLE001 - 旧库缺表时降级
        frame = pd.DataFrame()
    if frame is not None and not frame.empty:
        for _, row in frame.iterrows():
            code = normalize_code(str(row.get("code") or ""))
            if not code:
                continue
            state = str(row.get("leader_state") or "")
            for theme in (row.get("theme_id"), row.get("theme_name")):
                key = str(theme or "")
                if key:
                    state_by_key[(key, code)] = state
            state_by_code.setdefault(code, state)

    exit_themes: set[str] = set()
    try:
        ends = db.query(
            "SELECT theme_id, theme_name FROM theme_end_daily "
            "WHERE end_date <= ? AND exit_only_until >= ?",
            (str(date)[:10], str(date)[:10]),
        )
    except Exception:  # noqa: BLE001 - 旧库缺表时降级
        ends = pd.DataFrame()
    if ends is not None and not ends.empty:
        for _, row in ends.iterrows():
            for theme in (row.get("theme_id"), row.get("theme_name")):
                key = str(theme or "")
                if key:
                    exit_themes.add(key)
    return state_by_key, state_by_code, exit_themes


def _decorate_candidate(
    db: Database,
    cfg: dict[str, Any],
    date: str,
    stage: str,
    cand: dict[str, Any],
    feature: dict[str, Any] | None,
    account: dict[str, Any],
    risk_state: dict[str, Any],
    theme_state: str = "",
    theme_days: int = 0,
    ctx: StrategyContext | None = None,
    state_by_key: dict[tuple[str, str], str] | None = None,
    state_by_code: dict[str, str] | None = None,
    exit_themes: set[str] | None = None,
    stage_cap_override: float | None = None,
    single_cap_override: float | None = None,
) -> dict[str, Any]:
    """补全竞价/开盘方式、触发区间、股数、失效条件与资金来源。"""
    risk_cfg = cfg.get("risk", {}) or {}
    code = normalize_code(str(cand.get("code") or ""))
    name = str(cand.get("name") or (feature or {}).get("name") or "")
    is_st = _flag(feature, "is_st") or is_st_name(name)
    boards = int((cand.get("meta") or {}).get("boards") or (feature or {}).get("boards") or 0)
    limit = limit_percent(code, is_st)
    cap = board_trigger_cap(limit, is_st)
    theme = str(cand.get("theme") or "")
    setup = str(cand.get("setup") or "")

    ref_price = float(cand.get("ref_price") or 0.0)
    limit_up = ref_price * (1 + limit)
    trigger_low, trigger_high = plan_rules.trigger_range(ref_price, setup, limit, is_st)

    preclose = _opt((feature or {}).get("preclose")) or 0.0
    open_price = _opt((feature or {}).get("open")) or 0.0
    open_at_limit = bool(
        _flag(feature, "is_zt")
        and preclose > 0
        and open_price > 0
        and open_price >= preclose * (1 + limit) * 0.999
    )
    one_word = _flag(feature, "is_one_word") or open_at_limit
    executable = not (is_st or one_word)

    grade = str(cand.get("grade") or "")
    preferred = str(cand.get("entry_mode") or "")
    if preferred == "none" or not executable:
        entry_mode = "none"
    elif preferred in ("auction", "open", "limit_seal"):
        # 保留主线选强给出的买点（打板/竞价/低吸），避免被分数档位覆盖
        entry_mode = preferred
    else:
        entry_mode = _entry_mode(grade, float(cand.get("score") or 0.0), executable)

    equity = float(account.get("equity") or 0.0)
    cash = float(account.get("cash") or 0.0)
    stage_cap = float((risk_cfg.get("stage_position_cap") or {}).get(stage, DEFAULT_STAGE_CAP))
    if stage_cap_override is not None:
        stage_cap = float(stage_cap_override)
    budget = stage_budget_value(
        equity,
        float(account.get("gross_value") or 0.0),
        stage_cap,
        float(risk_state.get("exposure_mult") or 1.0),
    )
    single_cap_ratio = float(
        single_cap_override
        if single_cap_override is not None
        else risk_cfg.get("max_single_position", 0.30)
    )
    single = single_cap(equity, single_cap_ratio)
    theme_value = float((account.get("theme_values") or {}).get(str(cand.get("theme") or ""), 0.0))
    theme_budget_value = theme_budget(
        equity, theme_value, float(risk_cfg.get("max_theme_exposure", 0.50))
    )
    liq = liquidity_cap(
        _avg_amount(db, code, date), float(risk_cfg.get("liquidity_ratio", 0.05))
    )

    shares = 0
    risk_amount = 0.0
    if executable and entry_mode != "none":
        stress_loss = limit + float(risk_cfg.get("stress_gap", 0.05))
        shares, risk_amount = size_shares(
            equity=equity,
            cash=cash,
            price=ref_price,
            stop=float(cand.get("stop_price") or 0.0),
            stage_budget=budget,
            single_cap=single,
            theme_budget=theme_budget_value,
            liquidity_cap=liq,
            risk_per_trade=float(risk_cfg.get("risk_per_trade", 0.02)),
            risk_mult=float(risk_cfg.get("risk_mult", 1.0)),
            stress_loss=stress_loss,
            max_risk_per_trade=float(risk_cfg.get("max_risk_per_trade", 0.03)),
        )
    shares = int(shares // 100 * 100) if shares >= 100 else 0
    # 波动大标的降仓：共振闸门给出的仓位系数同时作用于实际股数
    size_mult = max(0.0, min(1.0, float((cand.get("meta") or {}).get("size_mult") or 1.0)))
    if shares and size_mult < 1.0:
        shares = int(shares * size_mult) // 100 * 100

    low_pct = 2 if setup == "低位1进2" else 1
    high_pct = 7 if setup == "低位1进2" else int(round(cap * 100))
    if ref_price > 0:
        # 文案与触发区间保持一致：分歧低吸为 -2%~+5%，1进2 为 +2%~+7%
        low_pct = int(round(abs(trigger_low / ref_price - 1) * 100))
        high_pct = int(round((trigger_high / ref_price - 1) * 100))
    invalidation = [
        f"低开超过 {low_pct}%（开盘价低于 {trigger_low:.2f} 元）",
        f"开盘/竞价涨幅超过 {high_pct}%（高于 {trigger_high:.2f} 元）",
        "同题材锚定股断板或炸板",
        "可用资金/仓位不足（阶段仓位、单票/题材上限或现金不足时放弃）",
    ]
    if is_st:
        invalidation.append("ST 股票，不参与本计划执行")
    if one_word:
        invalidation.append("一字板/开盘涨停，次日大概率无法买入")
    if theme_state == "首板潮" and boards == 1:
        if theme_days >= 2:
            invalidation.append(
                f"老题材回流再爆发（已持续 {theme_days} 日）：只买题材内封单/首封第一，其余首板不跟"
            )
        else:
            invalidation.append("首板潮卡位：只买题材内封单/首封第一，其余首板不跟")
    if theme_state == "轮动":
        invalidation.append("题材轮动，持续性弱：只做最强首板卡位，不追连板")
    if shares <= 0 and executable and grade != "观察":
        invalidation.append("按现有资金与仓位约束不足一手，计划股数为 0")

    labels = [str(item) for item in (cand.get("identity_labels") or []) if str(item)]
    dragon_state = ""
    exit_hint = ""
    reg_state = str(cand.get("reg_state") or "")
    is_black_room = bool(cand.get("is_black_room"))
    anchor_warning = str(cand.get("anchor_warning") or "")
    anchor_health = str(cand.get("anchor_health") or "")
    if ctx is not None:
        identity = ctx.identity_row(code, theme)
        reg_state = str(identity.get("reg_state") or reg_state)
        is_black_room = _flag(identity, "is_black_room") or is_black_room
        anchor_warning = ctx.anchor_warning(code, theme) or anchor_warning
        anchor_health = (
            ctx.anchor_health(theme) or str(identity.get("anchor_health") or "") or anchor_health
        )
        dragon_state = str(identity.get("leader_state") or "")
        exit_hint = ctx.exit_hint(theme)
    if not dragon_state:
        dragon_state = (state_by_key or {}).get((theme, code), "") or (state_by_code or {}).get(code, "")
    if not exit_hint and exit_themes and theme in exit_themes:
        exit_hint = "题材已终结，反抽即离场"

    out = dict(cand)
    out.update(
        {
            "entry_mode": entry_mode,
            "trigger_low": trigger_low,
            "trigger_high": trigger_high,
            "shares": shares,
            "risk_amount": round(float(risk_amount), 2),
            "invalidation": invalidation,
            "capital_source": str(account.get("capital_source") or "reference"),
            "position_hint": round(float(cand.get("position_hint") or 0.0), 4),
            "boards": boards,
            "theme_state": theme_state,
            "fallback": [],
            "setup": setup,
            "identities": labels,
            "primary_identity": str(cand.get("primary_identity") or _primary_identity(labels)),
            "dragon_state": dragon_state,
            "exit_hint": exit_hint,
            "take_profit_mode": str(cand.get("take_profit_mode") or ""),
            "reg_state": reg_state,
            "is_black_room": is_black_room,
            "anchor_warning": anchor_warning,
            "anchor_health": anchor_health,
        }
    )
    return out


def _fallback_from_db(
    db: Database, date: str, theme: str, boards: int, exclude: set[str]
) -> list[dict[str, Any]]:
    """同一题材、板位更低且非一字/ST 的备选；用于龙头或补涨二板买不到时改单。"""
    if not theme:
        return []
    df = db.query(
        "SELECT code, name, boards, close, pct_chg, amount FROM stock_daily_features "
        "WHERE date = ? AND theme = ? AND is_zt AND NOT is_st AND NOT is_one_word "
        "AND boards < ? ORDER BY boards ASC, amount DESC LIMIT 6",
        (date, theme, max(1, boards)),
    )
    out: list[dict[str, Any]] = []
    if df.empty:
        return out
    for _, row in df.iterrows():
        code = normalize_code(str(row["code"]))
        if not code or code in exclude:
            continue
        out.append(
            {
                "code": code,
                "name": str(row.get("name") or ""),
                "boards": int(row.get("boards") or 0),
                "score": 0.0,
                "strategy": "theme_fallback",
                "close": round(float(row.get("close") or 0.0), 2),
            }
        )
        if len(out) >= 2:
            break
    return out


def attach_fallbacks(
    candidates: list[dict[str, Any]],
    db: Database | None = None,
    date: str = "",
) -> None:
    """高位股买不到时的同题材低位备选：只提示，不改动原候选动作。

    竞价高开超过触发上限/一字板时，原计划视为“买不到”而不是失败；
    若同题材存在更低板位且可执行的候选，则写入 fallback，供竞价阶段改单。
    已在候选池里的优先；候选池没有时从当日涨停特征中补一组低位备选。
    """
    by_theme: dict[str, list[dict[str, Any]]] = {}
    for cand in candidates:
        by_theme.setdefault(str(cand.get("theme") or ""), []).append(cand)

    for cand in candidates:
        boards = int(cand.get("boards") or 0)
        executable = (
            int(cand.get("shares") or 0) > 0 and str(cand.get("entry_mode") or "") != "none"
        )
        if boards < 2 and executable:
            continue
        alternatives = [
            other
            for other in by_theme.get(str(cand.get("theme") or ""), [])
            if other is not cand
            and other.get("code") != cand.get("code")
            and int(other.get("shares") or 0) > 0
            and str(other.get("entry_mode") or "") != "none"
            and int(other.get("boards") or 0) < boards
        ]
        alternatives.sort(key=lambda x: (int(x.get("boards") or 0), -float(x.get("score") or 0)))
        fallback = [
            {
                "code": str(item.get("code") or ""),
                "name": str(item.get("name") or ""),
                "boards": int(item.get("boards") or 0),
                "score": round(float(item.get("score") or 0.0), 2),
                "strategy": str(item.get("strategy") or ""),
                "close": round(float(item.get("ref_price") or 0.0), 2),
            }
            for item in alternatives[:2]
        ]
        if not fallback and db is not None:
            exclude = {str(item.get("code") or "") for item in candidates}
            fallback = _fallback_from_db(db, date, str(cand.get("theme") or ""), boards, exclude)
        cand["fallback"] = fallback
        if fallback:
            names = "、".join(f"{item['code']} {item['name']}" for item in fallback)
            cand["invalidation"].append(
                f"T+1 高开超过触发上限或一字板买不到时不追，改看同题材低位备选：{names}"
            )
        else:
            cand["invalidation"].append(
                "T+1 高开超过触发上限或一字板买不到时不追；无同题材低位可执行备选，空仓等待"
            )


def make_plan(
    db: Database,
    cfg: dict[str, Any],
    date: str | None = None,
    write: bool = True,
    include_gem_star: bool | None = None,
) -> dict[str, Any]:
    """生成 T 日收盘后的 T+1 计划；冰点/退潮只输出风险提示，不给候选。"""
    repo = Repository(db)
    if not date:
        latest = db.query("SELECT date FROM market_daily ORDER BY date DESC LIMIT 1")
        if latest.empty:
            raise ValueError("market_daily 为空，请先执行 build-features")
        date = str(latest.iloc[0]["date"])
    date = str(date)[:10]
    market_df = repo.market_daily(date, date)
    if market_df.empty:
        raise ValueError(f"{date} 缺少 market_daily")
    market = market_df.iloc[0].to_dict()
    stage = str(market.get("stage") or "混沌")

    version, model_params = active_params(db, cfg)
    cfg_eff = apply_params(cfg, model_params)

    market_hist = repo.market_daily()
    forecast = compute_forecast(
        market_hist,
        date,
        min_samples=int(cfg.get("holdout", {}).get("forecast_min_samples", 20)),
    )

    account = plan_account(db, cfg_eff, date)
    risk_state = plan_risk_state(db, cfg_eff, date)

    theme_df = db.query(
        "SELECT theme, zt_count, max_board, zt_1, zt_1_ratio, theme_state, theme_days, "
        "leader_code, leader_boards, heat FROM theme_daily WHERE date = ? "
        "ORDER BY zt_count DESC, heat DESC",
        (date,),
    )
    theme_states = {
        str(row["theme"]): str(row.get("theme_state") or "") for _, row in theme_df.iterrows()
    }
    theme_days_map = {
        str(row["theme"]): int(row.get("theme_days") or 0) for _, row in theme_df.iterrows()
    }
    theme_structure = [
        {
            "theme": str(row["theme"]),
            "state": str(row.get("theme_state") or ""),
            "zt_count": int(row.get("zt_count") or 0),
            "max_board": int(row.get("max_board") or 0),
            "zt_1": int(row.get("zt_1") or 0),
            "zt_1_ratio": round(float(row.get("zt_1_ratio") or 0.0), 4),
            "theme_days": int(row.get("theme_days") or 0),
            "leader_code": str(row.get("leader_code") or ""),
            "leader_boards": int(row.get("leader_boards") or 0),
        }
        for _, row in theme_df.head(10).iterrows()
        if int(row.get("zt_count") or 0) > 0
    ]

    # 主线强度 Top N：弱市也输出 Top 3（降仓试错），不再因冰点/退潮直接空仓
    selection = select_daily_top(db, cfg_eff, date, include_gem_star=include_gem_star)
    weak_market = bool(selection.get("weak_market"))
    forbidden = False
    candidates: list[dict[str, Any]] = []
    ctx = StrategyContext.load(db, cfg_eff, date, lookback=45)
    state_by_key, state_by_code, exit_themes = _identity_maps(db, date)
    raw_candidates = list(selection.get("candidates") or [])
    _apply_event_bonus(
        raw_candidates,
        _event_bonus_map(db, date, [str(c["code"]) for c in raw_candidates]),
    )
    features = _feature_rows(db, date, [c["code"] for c in raw_candidates])
    position_cap = float(selection.get("position_cap") or DEFAULT_STAGE_CAP)
    single_cap_override = float(selection.get("single_cap") or 0.0) if weak_market else None
    candidates = [
        _decorate_candidate(
            db,
            cfg_eff,
            date,
            stage,
            cand,
            features.get(normalize_code(str(cand["code"]))),
            account,
            risk_state,
            theme_states.get(str(cand.get("theme") or ""), ""),
            theme_days_map.get(str(cand.get("theme") or ""), 0),
            ctx=ctx,
            state_by_key=state_by_key,
            state_by_code=state_by_code,
            exit_themes=exit_themes,
            stage_cap_override=position_cap if weak_market else None,
            single_cap_override=single_cap_override,
        )
        for cand in raw_candidates
    ]
    attach_fallbacks(candidates, db, date)
    candidates.sort(key=lambda c: (int(c.get("priority") or 99), -float(c.get("score") or 0)))

    executable_count = sum(
        1
        for c in candidates
        if int(c.get("shares") or 0) > 0 and str(c.get("entry_mode") or "") != "none"
    )

    if write:
        db.execute("DELETE FROM signals WHERE date = ?", (date,))
        if candidates:
            rows = []
            for cand in candidates:
                rows.append(
                    {
                        "date": date,
                        "strategy": "mainline_strength",
                        "code": cand["code"],
                        "name": cand["name"],
                        "score": cand["score"],
                        "grade": cand["grade"],
                        "buy_condition": cand["buy_condition"],
                        "ref_price": cand["ref_price"],
                        "stop_price": cand["stop_price"],
                        "target_price": cand["target_price"],
                        "max_hold": cand["max_hold"],
                        "priority": cand["priority"],
                        "reasons_json": json.dumps(cand["reasons"], ensure_ascii=False),
                        "risks_json": json.dumps(cand["risks"], ensure_ascii=False),
                        "theme": cand["theme"],
                        "anchor_relation": cand["anchor_relation"],
                        "auction_state": "pending",
                        "entry_mode": cand["entry_mode"],
                        "trigger_low": cand["trigger_low"],
                        "trigger_high": cand["trigger_high"],
                        "shares": cand["shares"],
                        "risk_amount": cand["risk_amount"],
                        "invalidation_json": json.dumps(cand["invalidation"], ensure_ascii=False),
                        "capital_source": cand["capital_source"],
                        "position_hint": cand["position_hint"],
                        "boards": cand["boards"],
                        "theme_state": cand["theme_state"],
                        "fallback_json": json.dumps(cand.get("fallback") or [], ensure_ascii=False),
                        "setup": cand.get("setup") or "",
                        "identities": json.dumps(cand.get("identities") or [], ensure_ascii=False),
                        "primary_identity": cand.get("primary_identity") or "",
                        "dragon_state": cand.get("dragon_state") or "",
                        "exit_hint": cand.get("exit_hint") or "",
                        "take_profit_mode": cand.get("take_profit_mode") or "",
                        "reg_state": cand.get("reg_state") or "",
                        "is_black_room": bool(cand.get("is_black_room")),
                        "anchor_warning": cand.get("anchor_warning") or "",
                        "anchor_health": cand.get("anchor_health") or "",
                        "score_json": json.dumps(cand.get("score_breakdown") or {}, ensure_ascii=False),
                    }
                )
            db.upsert("signals", pd.DataFrame(rows), SIGNAL_COLS)
        save_forecast(db, forecast)

    return {
        "date": date,
        "stage": stage,
        "raw_stage": market.get("raw_stage"),
        "confidence": market.get("confidence"),
        "position_suggestion": market.get("position_suggestion"),
        "param_version": version,
        "forbidden": forbidden,
        "forbidden_reason": "",
        "weak_market": weak_market,
        "position_cap": round(float(selection.get("position_cap") or 0.0), 4),
        "single_cap": round(float(selection.get("single_cap") or 0.0), 4),
        "top_n": int(selection.get("top_n") or 0),
        "include_gem_star": bool(selection.get("include_gem_star")),
        "index_ret": selection.get("index_ret"),
        "resonance_threshold": selection.get("resonance_threshold"),
        "block_reason": selection.get("block_reason") or "",
        "forecast": forecast,
        "capital": round(float(account.get("capital") or 0.0), 2),
        "equity": round(float(account.get("equity") or 0.0), 2),
        "capital_source": account.get("capital_source"),
        "max_positions": max_positions_of(cfg_eff),
        "executable_count": executable_count,
        "risk_state": risk_state,
        "theme_regime": market.get("theme_regime"),
        "mainline_theme": market.get("mainline_theme"),
        "mainline_state": market.get("mainline_state"),
        "first_board_ratio": market.get("first_board_ratio"),
        "rotation_flag": bool(market.get("rotation_flag")),
        "theme_structure": theme_structure,
        "summary": summarize_from_dicts(candidates),
        "candidates": candidates,
    }


def summarize_from_dicts(candidates: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "count": len(candidates),
        "core": sum(1 for c in candidates if c["grade"] == "核心"),
        "alt": sum(1 for c in candidates if c["grade"] == "备选"),
        "watch": sum(1 for c in candidates if c["grade"] == "观察"),
        "max_score": max((c["score"] for c in candidates), default=0.0),
    }
