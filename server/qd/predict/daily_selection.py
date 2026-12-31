"""主线强度 Top N：计划与回测共用的唯一选股源。

口径：
- 股票池只取主线/确认/启动题材；
- 综合分 = 题材强度 25% + 个股地位 25% + 板高 15% + 封板质量 15% + 量价 10% + 动量 10%，
  策略候选只作为 0~5 分加分，不再硬性决定是否入选；
- 冰点/退潮/指数不共振时仍选 Top 3，但总仓位上限 10%、单票 5%，由调用方按 weak 字段执行；
- 买点分打板 / 竞价 / 低吸 / 不可买，触发区间与止损目标在这里统一给出。
"""

from __future__ import annotations

import json
import math
import re
from typing import Any

import pandas as pd

from qd.strategies.profiles import RELAY_PROFILES

from qd.features.ladder import first_seal_minutes
from qd.features.theme_view import parse_json
from qd.predict.plan_rules import board_trigger_cap, pick_entry_mode, trigger_range
from qd.strategies.base import StrategyContext, _flag, _num, _text, grade_of
from qd.strategies.dragon_reflux import detect_dragon_reflux
from qd.strategies.emotion_gate import evaluate_emotion
from qd.strategies.first_board_seal import detect_first_board_seal
from qd.strategies.first_board_to_second import detect_first_board_to_second
from qd.strategies.registry import collect
from qd.strategies.resonance import amplitude_10d, index_ret as resonance_index_ret
from qd.strategies.scoring import ret_over
from qd.utils.symbols import is_st_name, limit_percent, normalize_code

LEADER_ROLES = {"总龙", "题材龙", "板块龙", "情绪龙", "前排", "先于", "卡位", "情绪先锋"}
TREND_ROLES = {"中军", "趋势龙", "补涨", "前排", "题材龙"}
GEM_STAR_PREFIXES = ("300", "301", "688", "689")
ROLE_SCORES = {
    "总龙": 100.0, "题材龙": 92.0, "板块龙": 90.0, "情绪龙": 90.0,
    "趋势龙": 88.0, "前排": 82.0, "中军": 72.0, "补涨": 62.0, "跟风": 45.0,
}
DEFAULT_WEIGHTS = {
    "theme": 0.25, "role": 0.25, "board": 0.15, "seal": 0.15, "money": 0.10, "momentum": 0.10,
}
DEFAULT_STOPS = {
    "limit_seal": (-0.06, 0.10, 3),
    "auction": (-0.05, 0.10, 5),
    "open": (-0.05, 0.08, 5),
    "none": (0.0, 0.0, 0),
}
FORBIDDEN_TIERS = ("退潮", "冰点")
# 子镜头 → 镜头族：选强白名单与回测归因共用
SETUP_FAMILY_MAP = {
    "龙头二波·分歧回流": "龙头二波",
    "龙头让位二波": "龙头二波",
    "二波真龙": "龙头二波",
    "绕异动二波": "龙头二波",
    "首板打板": "首板打板",
    "低位1进2": "一进二",
}
DEFAULT_SETUP_FAMILIES = ("龙头二波", "首板打板", "一进二")
# 行业兜底题材：IND_ 前缀，或证监会行业代码命名的板块（如 C38电气机械和器材制造业）
_INDUSTRY_THEME_RE = re.compile(r"^[A-Z]\d{2}")


def _is_industry_theme(theme_id: Any, theme_name: Any) -> bool:
    """行业兜底题材不是炒作主线，不参与选强与主线层级映射。"""
    if _text(theme_id).upper().startswith("IND_"):
        return True
    return bool(_INDUSTRY_THEME_RE.match(_text(theme_name)))


def _mainline_theme_flags(ctx: StrategyContext, themes: pd.Series) -> pd.Series:
    """逐题材判断是否属于锁定父题材下的可交易子题材；行业兜底一律为 False。"""
    normalized = themes.fillna("").astype(str).map(_text)
    keys = {key for key in normalized.unique() if key}
    allowed = {
        key: (not _is_industry_theme("", key)) and ctx.is_theme_in_mainline(key)
        for key in keys
    }
    return normalized.map(lambda key: bool(allowed.get(key, False))).astype(bool)


def _trading_dates(ctx: StrategyContext) -> list[str]:
    """≤T 的交易日列表（取自题材强度历史并去重升序）。"""
    frame = ctx.theme_strength_history
    if frame is None or frame.empty or "date" not in frame.columns:
        return []
    return sorted(
        {_text(value)[:10] for value in frame["date"].tolist() if _text(value)[:10]}
    )


def _recent_dates_within_limit(ctx: StrategyContext, dates: pd.Series, max_days: int) -> pd.Series:
    """涨停主因日期距 T 的交易日数是否在 ``max_days`` 内。"""
    target = _text(ctx.date)[:10]
    trading = _trading_dates(ctx)
    if not trading:
        return pd.Series(False, index=dates.index, dtype=bool)
    position = {day: index for index, day in enumerate(trading)}
    target_pos = position.get(target)
    if target_pos is None:
        target_pos = sum(1 for day in trading if day <= target) - 1
    if target_pos < 0:
        return pd.Series(False, index=dates.index, dtype=bool)

    def check(value) -> bool:
        day = _text(value)[:10]
        if not day or day > target:
            return False
        index = position.get(day)
        if index is not None:
            distance = target_pos - index
        else:
            distance = sum(1 for item in trading if day < item <= target)
        return 0 <= distance <= max_days

    return dates.map(check).astype(bool)


def _settings(cfg: dict[str, Any]) -> dict[str, Any]:
    return (cfg.get("strategies", {}) or {}).get("daily_selection", {}) or {}


def _is_gem_star(code: str) -> bool:
    """创业板（300/301）与科创板（688/689）。"""
    return str(code).startswith(GEM_STAR_PREFIXES)


def _theme_size_flags(ctx: StrategyContext, theme: str) -> tuple[bool, bool]:
    """(是否小主线, 是否大主线)：优先使用旧表的主题状态，否则按强度口径判定。"""
    row = ctx.theme_row(theme)
    if not row:
        return False, False
    state = _text(row.get("theme_state"))
    if state in ("小主线", "大主线"):
        return state == "小主线", state == "大主线"
    zt_count = _num(row, "zt_count")
    prev_zt = _num(row, "prev_zt_count")
    max_board = _num(row, "max_board")
    ladder = _num(row, "zt_2") + _num(row, "zt_3") + _num(row, "zt_4plus")
    persistence = _num(row, "persistence")
    big = zt_count >= 8 and max_board >= 4 and persistence >= 3
    small = (
        not big
        and zt_count >= 5
        and prev_zt >= 5
        and max_board >= 2
        and ladder >= 1
    )
    return small, big


def _clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))


def _theme_maps(ctx: StrategyContext, allowed_tiers: tuple[str, ...]) -> tuple[dict, dict, dict, set]:
    """题材名/ID → 层级、热度、主线分；返回允许的题材键集合。"""
    tier: dict[str, str] = {}
    heat: dict[str, float] = {}
    score: dict[str, float] = {}
    if ctx.mainline is not None and not ctx.mainline.empty:
        for row in ctx.mainline.to_dict("records"):
            if _is_industry_theme(row.get("theme_id"), row.get("theme_name")):
                continue
            value = _text(row.get("tier"))
            item_score = _num(row, "score")
            for key in (row.get("theme_name"), row.get("theme_id")):
                name = _text(key)
                if name:
                    tier[name] = value
                    score[name] = item_score
    if ctx.theme_v2 is not None and not ctx.theme_v2.empty:
        for row in ctx.theme_v2.to_dict("records"):
            if _is_industry_theme(row.get("theme_id"), row.get("theme_name")):
                continue
            value = _num(row, "heat")
            for key in (row.get("theme_name"), row.get("theme_id")):
                name = _text(key)
                if name:
                    heat.setdefault(name, value)
    if ctx.themes is not None and not ctx.themes.empty:
        for row in ctx.themes.to_dict("records"):
            name = _text(row.get("theme"))
            if not name or _is_industry_theme(row.get("theme_code"), name):
                continue
            heat.setdefault(name, _num(row, "heat"))
            if name not in tier:
                state = _text(row.get("theme_state"))
                if state in ("大主线", "小主线", "主线"):
                    tier[name] = "主线"
                elif state == "首板潮":
                    tier[name] = "启动"
                elif state == "轮动":
                    tier[name] = "轮动"
    allowed = {name for name, value in tier.items() if value in allowed_tiers}
    return tier, heat, score, allowed


def _key_maps(ctx: StrategyContext) -> tuple[dict, dict, dict]:
    """(code, theme_id/name) → 定位行、角色行、生命周期行。"""
    identity: dict[tuple[str, str], dict] = {}
    role: dict[tuple[str, str], dict] = {}
    life: dict[tuple[str, str], dict] = {}

    def put(target: dict, row: dict) -> None:
        code = normalize_code(_text(row.get("code")))
        if not code:
            return
        for key in (row.get("theme_id"), row.get("theme_name")):
            name = _text(key)
            if name:
                target[(code, name)] = row

    if ctx.identity is not None and not ctx.identity.empty:
        for row in ctx.identity.to_dict("records"):
            put(identity, row)
    if ctx.theme_roles is not None and not ctx.theme_roles.empty:
        for row in ctx.theme_roles.to_dict("records"):
            put(role, row)
    if ctx.lifecycle is not None and not ctx.lifecycle.empty:
        for row in ctx.lifecycle.to_dict("records"):
            put(life, row)
    return identity, role, life


def _labels_of(identity: dict) -> list[str]:
    raw = identity.get("identities")
    if isinstance(raw, (list, tuple)):
        return [_text(item) for item in raw if _text(item)]
    text = _text(raw)
    if not text:
        return []
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError):
        return [text]
    return [_text(item) for item in parsed if _text(item)] if isinstance(parsed, list) else []


def _role_score(labels: list[str], role: str) -> float:
    values: list[float] = []
    for label in labels:
        key = label.split("·")[0]
        if key in ROLE_SCORES:
            values.append(ROLE_SCORES[key])
    if role:
        values.append(ROLE_SCORES.get(role.split("·")[0], 40.0))
    return max(values) if values else 40.0


def _first_seal(row: dict, metrics: dict) -> float | None:
    minutes = first_seal_minutes(row.get("official_first_seal"))
    if minutes is None:
        minutes = first_seal_minutes(metrics.get("first_seal_time"))
    return minutes


def _entry_mode(
    row: dict, role: str, score: float, support: float, one_word: bool,
    strategy_entry: str, minutes: float | None,
) -> str:
    if one_word:
        return "none"
    if strategy_entry == "limit_seal":
        return "limit_seal"
    is_zt = _flag(row, "is_zt")
    boards = int(_num(row, "boards"))
    if is_zt and boards >= 2 and (role in LEADER_ROLES or score >= 60) and (
        minutes is None or minutes <= 10 * 60 + 30
    ):
        return "limit_seal"
    if is_zt:
        # Top N 内的涨停股至少可按竞价买点执行；1 板由 setup 走 1进2 高开区间
        return "auction"
    if not is_zt and (role in TREND_ROLES or _flag(row, "is_broken")) and support >= 50:
        return "open"
    return "none"


def _setup_of(entry: str, row: dict, strategy_setup: str) -> str:
    if strategy_setup:
        return strategy_setup
    if entry == "limit_seal":
        return "前排打板"
    if entry == "auction" and _flag(row, "is_zt") and int(_num(row, "boards")) <= 1:
        return "低位1进2"
    if entry == "auction":
        return "启动最强"
    if entry == "open":
        return "趋势低吸"
    return "主线选强"


def _emotion_gate(ctx: StrategyContext) -> dict[str, Any]:
    """同一交易日内复用情绪闸门结果，避免逐候选重复计算。"""
    cached = getattr(ctx, "_emotion_gate_cache", None)
    if cached is None:
        cached = evaluate_emotion(ctx, getattr(ctx, "config", None))
        setattr(ctx, "_emotion_gate_cache", cached)
    return cached


def _score_one(
    ctx: StrategyContext, row: dict, theme: str, tier: str, heat: float, strategy,
    identity: dict, role_row: dict, life: dict, settings: dict,
) -> dict[str, Any] | None:
    strict_setups = bool(settings.get("strict_setups", False))
    if (
        bool(settings.get("strict_mainline", False)) or strict_setups
    ) and not ctx.is_theme_in_mainline(theme):
        return None
    code = normalize_code(_text(row.get("code")))
    name = _text(row.get("name"))
    if not code:
        return None
    is_st = _flag(row, "is_st") or is_st_name(name)
    if is_st or _flag(row, "is_dt"):
        return None
    if code.startswith(("4", "8", "92", "900", "200")):
        return None
    if ctx.is_trade_forbidden(code, theme) or ctx.is_exit_only(theme):
        return None

    is_zt = _flag(row, "is_zt")
    boards = int(_num(row, "boards"))
    close = _num(row, "close")
    if close <= 0:
        return None
    limit = limit_percent(code, is_st)
    preclose = _num(row, "preclose")
    open_ = _num(row, "open")
    one_word = _flag(row, "is_one_word") or (
        is_zt and preclose > 0 and open_ > 0 and open_ >= preclose * (1 + limit) * 0.999
    )
    metrics = parse_json((role_row or {}).get("metrics_json"))
    minutes = _first_seal(row, metrics)
    support = float(ctx.support_score(code, theme))
    labels = _labels_of(identity or {})
    primary = _text((identity or {}).get("primary_identity"))
    role = primary or _text((role_row or {}).get("role"))

    # 三类镜头白名单：strict_setups 依次尝试龙头二波 / 首板打板 / 一进二
    first_seal: dict | None = None
    one_to_two: dict | None = None
    family = ""
    if strict_setups:
        divergence = detect_dragon_reflux(ctx, row, code, theme)
        if divergence is None:
            first_seal = detect_first_board_seal(
                ctx, row, code, theme, params=settings.get("first_board_seal")
            )
        if divergence is None and first_seal is None:
            one_to_two = detect_first_board_to_second(
                ctx, row, code, theme,
                params=settings.get("one_to_two"),
                require_mainline=True,
                strict_leader=True,
            )
        setup_hit = divergence or first_seal or one_to_two
        if setup_hit is None:
            return None
        family = SETUP_FAMILY_MAP.get(str(setup_hit.get("mode") or ""), "")
        allowed_families = set(
            settings.get("allowed_setup_families") or DEFAULT_SETUP_FAMILIES
        )
        if family not in allowed_families:
            return None
    else:
        # 买在分歧：T 日必须是龙头二波的分歧回流日；普通回调票不再直接入选
        strict_divergence = bool(settings.get("buy_on_divergence", True))
        divergence = detect_dragon_reflux(ctx, row, code, theme) if strict_divergence else None
        if strict_divergence and divergence is None:
            return None
    # 绕异动二波双闸门：仅对 is_anomaly_second_wave 候选生效，普通龙头二波不受影响
    emotion: dict[str, Any] | None = None
    if divergence is not None and _flag(divergence, "is_anomaly_second_wave"):
        emotion = _emotion_gate(ctx)
        if not emotion.get("allowed", True):
            return None
    small_theme, big_theme = _theme_size_flags(ctx, theme)
    if settings.get("small_mainline_only", False) and not small_theme:
        return None

    # 题材强度 + 层级加成
    tier_bonus = {"主线": 10.0, "确认": 6.0, "启动": 4.0, "观察": 0.0}.get(tier, 0.0)
    theme_score = _clamp(heat + tier_bonus)
    role_score = _role_score(labels, role)
    board_score = _clamp(min(boards, 7) / 7 * 100 if boards > 0 else 40)
    capeak = int(_num((role_row or {}), "cycle_peak_boards"))
    if capeak >= 5:
        board_score = _clamp(board_score + 5)
    if boards > 8:
        board_score = _clamp(board_score - 10)

    # 封板质量：涨停看首封/封单/炸板，非涨停看承接
    if is_zt:
        seal_score = 100.0 - (minutes or 600) * 0.12
        seal = _num(row, "official_seal_amount") or _num(metrics, "seal_amount")
        cap = _num(metrics, "float_market_cap")
        ratio = seal / cap if seal > 0 and cap > 0 else 0.0
        if ratio >= 0.01:
            seal_score += 10
        elif ratio >= 0.005:
            seal_score += 5
        seal_score -= _num(row, "official_broken_times") * 10
        seal_score = _clamp(seal_score)
    else:
        seal_score = _clamp(support)

    amount = _num(row, "amount")
    turnover = _num(row, "turnover")
    money_score = _clamp(min(amount / 10e8, 1.0) * 70 + min(turnover / 20.0, 1.0) * 30)
    pct = _num(row, "pct_chg")
    momentum_score = _clamp((pct + 5.0) / 15.0 * 100)

    weights = {**DEFAULT_WEIGHTS, **(settings.get("score_weights") or {})}
    base = (
        theme_score * float(weights.get("theme", 0.25))
        + role_score * float(weights.get("role", 0.25))
        + board_score * float(weights.get("board", 0.15))
        + seal_score * float(weights.get("seal", 0.15))
        + money_score * float(weights.get("money", 0.10))
        + momentum_score * float(weights.get("momentum", 0.10))
    )
    strategy_bonus = min(5.0, float(getattr(strategy, "score", 0.0) or 0.0) / 20.0) if strategy else 0.0

    penalty = 0.0
    bonus = 0.0
    headroom = ctx.anomaly_headroom(code, theme)
    if headroom is not None and 0 < headroom < 10:
        penalty += 8
    quadrant = ctx.quadrant(code, theme)
    if quadrant == "放弃":
        penalty += 20
    lifecycle = ctx.lifecycle_state(code, theme)
    if lifecycle in ("退潮", "降级", "结束"):
        penalty += 15
    elif lifecycle == "二波启动":
        bonus += 8
    elif lifecycle in ("分歧/首阴", "分歧", "分歧延续"):
        # 买在分歧：有承接的分歧日加分，承接弱才扣分
        if support >= 50:
            bonus += 6
        else:
            penalty += 5
    elif lifecycle == "加速":
        # 一致/加速阶段不追买
        penalty += float(settings.get("consensus_penalty", 15))
    if _flag(row, "is_broken"):
        penalty += 8
    ret5 = ret_over(ctx.hist(code), 5)
    if ret5 > 0.40:
        penalty += 10
    amp = amplitude_10d(ctx, code)
    if amp > 0.09:
        penalty += 5
    # 主要做小主线二波：小主线加权，大主线降权
    if small_theme:
        bonus += float(settings.get("small_mainline_bonus", 10))
    elif big_theme:
        penalty += float(settings.get("big_mainline_penalty", 6))
    if divergence is not None:
        bonus += float(settings.get("divergence_bonus", 8))
        # 龙头二波质量与结构加分，高低切降权
        quality = str(divergence.get("quality") or "")
        bonus += {"S": 10.0, "A": 6.0, "B": 2.0, "C": -12.0}.get(quality, 0.0)
        if _flag(divergence, "is_relay"):
            bonus += 10.0
        if _flag(divergence, "height_exceeds_incumbent"):
            bonus += 10.0
        if float(divergence.get("resilience") or 0.0) > 0 and not _flag(divergence, "peer_degraded"):
            bonus += 6.0
        if float((divergence.get("theme_health") or {}).get("score") or 0.0) >= 60:
            bonus += 4.0
        if _flag(divergence, "is_low_high_switch"):
            penalty += 12.0
    score = _clamp(base + strategy_bonus + bonus - penalty)
    grade = grade_of(score)

    if divergence is not None:
        # 龙头二波结构通过：次日统一低吸，不走竞价/打板逻辑
        entry = "open"
        setup = str(divergence["mode"])
        trigger_low, trigger_high = trigger_range(close, setup, limit, is_st)
    elif first_seal is not None:
        # 首板打板：T 日未涨停，T+1 盘中封首板时按涨停价成交
        entry = "limit_seal"
        setup = "首板打板"
        trigger_low, trigger_high = trigger_range(close, setup, limit, is_st)
    elif one_to_two is not None:
        # 一进二：T+1 竞价按 2%~7% 高开区间接力
        entry = "auction"
        setup = "低位1进2"
        trigger_low, trigger_high = trigger_range(close, setup, limit, is_st)
    else:
        entry = _entry_mode(
            row, role, score, support, one_word,
            str(getattr(strategy, "entry_mode", "") or ""), minutes,
        )
        if score < float(settings.get("min_score", 45)) and entry != "limit_seal":
            return None
        setup = _setup_of(entry, row, str(getattr(strategy, "setup", "") or ""))
        trigger_low, trigger_high = trigger_range(close, setup, limit, is_st)

    if divergence is not None:
        stop_pct, _, _ = DEFAULT_STOPS["open"]
        stop_price = close * (1 + stop_pct)
        if float(divergence.get("pullback_low") or 0) > 0:
            stop_price = max(stop_price, float(divergence["pullback_low"]) * 0.99)
        target_price = close * (1 + 0.12)
        max_hold = 8
    elif first_seal is not None:
        stop_price = close * 0.94
        target_price = close * 1.10
        max_hold = 3
    elif one_to_two is not None:
        stop_price = close * 0.95
        target_price = close * 1.10
        max_hold = 3
    elif strategy is not None and float(getattr(strategy, "stop_price", 0.0) or 0.0) > 0:
        stop_price = float(strategy.stop_price)
        target_price = float(strategy.target_price)
        max_hold = int(getattr(strategy, "max_hold", 5) or 5)
    else:
        stop_pct, target_pct, max_hold = DEFAULT_STOPS.get(entry, DEFAULT_STOPS["none"])
        stop_price = close * (1 + stop_pct)
        target_price = close * (1 + target_pct)

    weak_hint = min(0.05, 0.02 + score / 100 * 0.03)
    normal_hint = max(0.10, min(0.25, 0.10 + (score - 50) / 50 * 0.15))
    position_hint = 0.0 if entry == "none" else weak_hint
    size_mult = 1.0
    if divergence is not None:
        size_mult = max(0.0, min(1.0, float(divergence["size_mult"])))
        weak_hint = _clamp(weak_hint * size_mult, 0.0, 1.0)
        normal_hint = _clamp(normal_hint * size_mult, 0.0, 1.0)
        position_hint = _clamp(position_hint * size_mult, 0.0, 1.0)
    elif first_seal is not None or one_to_two is not None:
        # 新镜头统一试错仓位 15%
        weak_hint = normal_hint = position_hint = 0.15
    take_profit_mode = str(divergence.get("take_profit_mode") or "") if divergence is not None else ""
    if strict_setups and divergence is not None:
        # 三类镜头内所有龙头二波统一移动止盈，不设固定目标
        take_profit_mode = "trailing"

    reasons: list[str] = []
    if divergence is not None:
        reasons.extend(str(item) for item in (divergence.get("reasons") or []))
    elif first_seal is not None:
        reasons.extend(str(item) for item in (first_seal.get("reasons") or []))
    elif one_to_two is not None:
        reasons.extend(str(item) for item in (one_to_two.get("reasons") or []))
    reasons.extend([
        f"主线题材「{theme}」强度 {heat:.0f}，层级「{tier or '未评级'}」",
        f"个股地位：{role or '未标注'}{' / ' + ' / '.join(labels) if labels else ''}",
        f"板高 {boards} 板；封板质量 {seal_score:.0f}；成交额 {amount / 1e8:.2f} 亿",
    ])
    if divergence is not None:
        reasons.append("分歧日收盘选入，T+1 低吸，不追涨停一致")
        if small_theme:
            reasons.append("题材符合小主线口径（涨停≥5家连续2日 + 2板以上梯队）")
        if take_profit_mode:
            reasons.append("二波结构成立，使用移动止盈不设固定目标")
    if strategy is not None:
        reasons.append(f"策略共振：{strategy.strategy} 评分 {strategy.score:.0f}")
    reasons.append(
        f"评分拆解：题材 {theme_score:.0f}×{float(weights.get('theme', 0.25)):.0%} + "
        f"地位 {role_score:.0f}×{float(weights.get('role', 0.25)):.0%} + "
        f"板高 {board_score:.0f}×{float(weights.get('board', 0.15)):.0%} + "
        f"封板 {seal_score:.0f}×{float(weights.get('seal', 0.15)):.0%} + "
        f"量价 {money_score:.0f}×{float(weights.get('money', 0.10)):.0%} + "
        f"动量 {momentum_score:.0f}×{float(weights.get('momentum', 0.10)):.0%} + "
        f"策略 +{strategy_bonus:.1f} - 风险 {penalty:.0f}"
    )
    risks: list[str] = []
    if one_word:
        risks.append("一字板/开盘涨停，次日大概率买不到")
    if headroom is not None and 0 < headroom < 10:
        risks.append(f"异动剩余空间 {headroom:.0f}pp，只减不加")
    if ret5 > 0.40:
        risks.append(f"近5日涨幅 {ret5 * 100:.1f}%，属于先于启动品种，不追")
    if amp > 0.09:
        risks.append(f"近10日平均振幅 {amp * 100:.1f}%，波动偏大")
    if _flag(row, "is_broken"):
        risks.append("T 日炸板，次日需确认承接")
    if tier == "观察":
        risks.append("题材处于观察期，尚未确认主线")
    if divergence is not None:
        risks.append("二波不启动或跌破回调低点即止损")
        if _flag(divergence, "peer_degraded"):
            risks.append("同题材有效成员不足3只，抗跌校验降级")
        if _flag(divergence, "is_relay"):
            risks.append("原龙头进监管，需观察资金是否持续让位")
    elif first_seal is not None:
        risks.extend(str(item) for item in (first_seal.get("risks") or []))
    elif one_to_two is not None:
        risks.extend(str(item) for item in (one_to_two.get("risks") or []))
    if big_theme:
        risks.append("大主线题材，分歧转一致速度快，按一致信号及时离场")

    buy_condition = {
        "limit_seal": f"T+1 触及涨停价打板；一字板放弃（参考 {trigger_low:.2f}~{trigger_high:.2f}）",
        "auction": f"9:25 竞价达标后买入；触发区间 {trigger_low:.2f}~{trigger_high:.2f}",
        "open": f"T+1 开盘在 {trigger_low:.2f}~{trigger_high:.2f} 低吸",
        "none": "不可买：仅展示",
    }.get(entry, "")

    reflux = divergence or {}
    family = SETUP_FAMILY_MAP.get(setup, family)
    # 主线锁定标记：验收口径按候选入场时是否属于锁定父题材统计
    mainline_locked = bool(ctx.is_theme_in_mainline(theme))
    return {
        "code": code,
        "name": name,
        "strategy": "mainline_strength",
        "score": round(score, 2),
        "grade": grade,
        "theme": theme,
        "theme_tier": tier,
        "mainline_locked": mainline_locked,
        "role": role,
        "identities": labels,
        "identity_labels": labels,
        "primary_identity": role,
        "setup": setup,
        "setup_family": family,
        "entry_mode": entry,
        "take_profit_mode": take_profit_mode,
        "trigger_low": trigger_low,
        "trigger_high": trigger_high,
        "ref_price": close,
        "stop_price": round(stop_price, 2),
        "target_price": round(target_price, 2),
        "max_hold": max_hold,
        "position_hint": round(position_hint if entry != "none" else 0.0, 4),
        "normal_hint": round(normal_hint if entry != "none" else 0.0, 4),
        "weak_hint": round(weak_hint if entry != "none" else 0.0, 4),
        "reasons": reasons,
        "risks": risks,
        "score_breakdown": {
            "theme": round(theme_score, 1), "role": round(role_score, 1),
            "board": round(board_score, 1), "seal": round(seal_score, 1),
            "money": round(money_score, 1), "momentum": round(momentum_score, 1),
            "strategy_bonus": round(strategy_bonus, 1), "penalty": round(penalty, 1),
            "weights": weights, "total": round(score, 2),
        },
        "boards": boards,
        "is_zt": is_zt,
        "is_broken": _flag(row, "is_broken"),
        "is_one_word": one_word,
        "executable": entry != "none",
        "buy_condition": buy_condition,
        "anchor_relation": _text(row.get("anchor_relation")) or "none",
        "meta": {
            "boards": boards,
            "executable": entry != "none",
            "theme_tier": tier,
            "mainline_locked": mainline_locked,
            "support": round(support, 1),
            "quadrant": quadrant,
            "lifecycle_state": lifecycle,
            "role": role,
            "theme_id": _text((role_row or {}).get("theme_id")),
            "identities": labels,
            "small_mainline": small_theme,
            "big_mainline": big_theme,
            "divergence": bool(divergence),
            "divergence_setup": reflux,
            "dragon_reflux_quality": str(reflux.get("quality") or ""),
            "emotion_gate": (
                {
                    "level": emotion.get("level"),
                    "signals": dict(emotion.get("signals") or {}),
                    "reasons": list(emotion.get("reasons") or []),
                }
                if emotion is not None
                else {}
            ),
            "size_mult": round(size_mult, 4),
            "incumbent_code": str(reflux.get("incumbent_code") or ""),
            "incumbent_regulated": _flag(reflux, "incumbent_regulated"),
            "height_exceeds_incumbent": _flag(reflux, "height_exceeds_incumbent"),
            "is_relay": _flag(reflux, "is_relay"),
            "resilience": round(float(reflux.get("resilience") or 0.0), 4),
            "peer_degraded": _flag(reflux, "peer_degraded"),
            "theme_health": dict(reflux.get("theme_health") or {}),
            "setup": setup,
            "setup_family": family,
            "take_profit_mode": take_profit_mode,
            **(
                {"first_board_only": True, "stop_pct": -0.06, "target_pct": 0.10}
                if first_seal is not None
                else {}
            ),
            "theme_confidence": _text(
                (ctx._theme_hit(ctx.mainline, theme) if ctx.mainline is not None else {}).get("confidence")
            ),
        },
        "amount": amount,
    }


def _empty_result(
    date: str, stage: str, index_ret: float, threshold: float, weak_market: bool,
    position_cap: float, single_cap: float, limit_top: int, include_gem: bool, reason: str,
) -> dict[str, Any]:
    return {
        "date": str(date)[:10], "stage": stage, "index_ret": round(index_ret, 4),
        "resonance_threshold": threshold, "weak_market": weak_market,
        "position_cap": position_cap, "single_cap": single_cap, "top_n": limit_top,
        "include_gem_star": include_gem,
        "candidates": [], "summary": {"count": 0, "buyable": 0, "unbuyable": 0},
        "block_reason": reason,
    }


def _legacy_view(
    ctx: StrategyContext, date: str, stage: str, index_ret: float, threshold: float,
    weak_market: bool, position_cap: float, single_cap: float, limit_top: int,
    strategy_cands: list, include_gem_star: bool = False,
) -> dict[str, Any]:
    """旧库没有主线层级时退化为策略候选，保持与旧版计划一致。"""
    candidates: list[dict[str, Any]] = []
    for cand in strategy_cands:
        row = ctx.row(cand.code)
        if row is None:
            row = {}
        is_st = _flag(row, "is_st")
        limit = limit_percent(str(cand.code), is_st)
        trigger_low, trigger_high = trigger_range(cand.ref_price, str(cand.setup or ""), limit, is_st)
        mode = str(cand.entry_mode or "") or pick_entry_mode(cand.grade, cand.score, True)
        item = cand.to_dict()
        item.update({
            "entry_mode": mode,
            "trigger_low": trigger_low,
            "trigger_high": trigger_high,
            "theme_tier": "",
            "score_breakdown": {},
            "position_cap": position_cap,
            "single_cap": single_cap,
            "weak_market": weak_market,
            "executable": mode != "none",
            "is_one_word": _flag(row, "is_one_word"),
            "boards": int(_num(row, "boards")),
            "amount": _num(row, "amount"),
            "ref_price": cand.ref_price,
            "meta": {
                **(cand.meta or {}),
                "boards": int(_num(row, "boards")),
                "executable": mode != "none",
            },
        })
        candidates.append(item)
    candidates.sort(key=lambda item: (int(item.get("priority") or 99), -float(item.get("score") or 0)))
    buyable = [item for item in candidates if item.get("entry_mode") != "none"]
    top = buyable[:limit_top]
    for index, item in enumerate(top, start=1):
        item["priority"] = index
    return {
        "date": str(date)[:10],
        "stage": stage,
        "index_ret": round(index_ret, 4),
        "resonance_threshold": threshold,
        "weak_market": weak_market,
        "position_cap": position_cap,
        "single_cap": single_cap,
        "top_n": limit_top,
        "include_gem_star": include_gem_star,
        "candidates": candidates,
        "summary": {"count": len(candidates), "buyable": len(top), "unbuyable": len(candidates) - len(top),
                    "weak_market": weak_market, "position_cap": position_cap, "top_n": limit_top},
        "block_reason": "" if candidates else "旧库没有主线层级且策略候选为空",
    }


def select_daily_top(
    db, cfg: dict[str, Any], date: str, top_n: int | None = None, weak: bool | None = None,
    ctx: StrategyContext | None = None, include_gem_star: bool | None = None,
) -> dict[str, Any]:
    """返回某交易日收盘后的主线强度 Top N 与弱市仓位约束。"""
    settings = _settings(cfg)
    strict_mainline = bool(settings.get("strict_mainline", False))
    strict_setups = bool(settings.get("strict_setups", False))
    # 三类镜头白名单同样要求主升父题材，且禁止退化到旧策略视图
    strict_mode = strict_mainline or strict_setups
    recent_theme_max_days = int(settings.get("recent_theme_max_days", 10) or 10)
    include_gem = bool(settings.get("include_gem_star", False)) if include_gem_star is None else bool(include_gem_star)
    ctx = ctx or StrategyContext.load(db, cfg, date, lookback=45)
    if cfg.get("strategy_profile") in RELAY_PROFILES:
        from qd.predict.ultra_relay import select_relay
        return select_relay(db, ctx, cfg, settings, include_gem, top_n, weak)
    stage = str(ctx.stage or "混沌")
    index_ret = float(resonance_index_ret(ctx))
    resonance = (cfg.get("strategies", {}) or {}).get("resonance", {}) or {}
    threshold = float(resonance.get("index_ret_min", 0.8))
    stage_threshold = (resonance.get("stage_index_ret_min") or {}).get(stage)
    if stage_threshold is not None:
        threshold = float(stage_threshold)
    weak_market = bool(
        stage in FORBIDDEN_TIERS or index_ret < threshold
        if weak is None else weak
    )
    allowed_tiers = tuple(settings.get("allowed_tiers") or ("主线", "确认", "启动"))
    tier_map, heat_map, score_map, allowed = _theme_maps(ctx, allowed_tiers)
    risk_cfg = cfg.get("risk", {}) or {}
    stage_caps = risk_cfg.get("stage_position_cap", {}) or {}
    if weak_market:
        position_cap = float(settings.get("weak_position_cap", 0.10))
        single_cap = float(settings.get("weak_single_cap", 0.05))
        limit_top = int(settings.get("weak_top_n", 3))
    else:
        position_cap = float(stage_caps.get(stage, settings.get("position_cap", 0.20)))
        single_cap = float(risk_cfg.get("max_single_position", 0.30))
        limit_top = int(settings.get("top_n", 10))
    if top_n is not None:
        limit_top = int(top_n)

    if strict_mode and (not ctx.mainline_cycle or not ctx.locked_parents()):
        return _empty_result(
            date, stage, index_ret, threshold, weak_market,
            position_cap, single_cap, limit_top, include_gem, "无主升周期锁定题材",
        )

    identity_map, role_map, life_map = _key_maps(ctx)
    try:
        strategy_cands = collect(ctx, cfg)
    except Exception:  # noqa: BLE001 - 策略异常不影响主线选强
        strategy_cands = []
    strategy_by_code: dict[str, Any] = {}
    for cand in strategy_cands:
        prev = strategy_by_code.get(cand.code)
        if prev is None or float(cand.score) > float(prev.score):
            strategy_by_code[cand.code] = cand

    if not allowed:
        if strict_mode:
            return _empty_result(
                date, stage, index_ret, threshold, weak_market,
                position_cap, single_cap, limit_top, include_gem,
                "主升周期内无可交易题材",
            )
        # 旧库/测试没有主线层级：退化为策略候选，避免计划与回测直接空仓
        if not include_gem:
            strategy_cands = [cand for cand in strategy_cands if not _is_gem_star(cand.code)]
        return _legacy_view(
            ctx, date, stage, index_ret, threshold, weak_market,
            position_cap, single_cap, limit_top, strategy_cands, include_gem,
        )

    features = ctx.features
    if features is None or features.empty:
        return _empty_result(
            date, stage, index_ret, threshold, weak_market,
            position_cap, single_cap, limit_top, include_gem, "今日没有个股特征数据",
        )
    frame = features.copy()
    theme_series = frame["theme"] if "theme" in frame.columns else pd.Series("", index=frame.index)
    frame["_theme"] = theme_series.fillna("").astype(str)
    if "theme_primary" in frame.columns:
        frame["_theme"] = frame["_theme"].where(
            frame["_theme"] != "", frame["theme_primary"].fillna("").astype(str)
        )
    # 当日无 v2 归属的个股：仅回填属于锁定父题材、且距 T 不超过限流的最近涨停主因
    if "theme_recent" in frame.columns:
        recent = frame["theme_recent"].fillna("").astype(str)
        recent_dates = (
            frame["theme_recent_date"].fillna("").astype(str)
            if "theme_recent_date" in frame.columns
            else pd.Series("", index=frame.index)
        )
        v2_id = (
            frame["theme_v2_id"].fillna("").astype(str)
            if "theme_v2_id" in frame.columns
            else pd.Series("", index=frame.index)
        )
        recent_mask = (
            recent.ne("")
            & v2_id.eq("")
            & _mainline_theme_flags(ctx, recent)
            & _recent_dates_within_limit(ctx, recent_dates, recent_theme_max_days)
        )
        frame.loc[recent_mask, "_theme"] = recent[recent_mask]
    if strict_mode:
        # 主升周期硬过滤：行业兜底与跨父题材子题材一律排除
        frame = frame[_mainline_theme_flags(ctx, frame["_theme"])]
    frame = frame[frame["_theme"].isin(allowed)]
    if not include_gem:
        frame = frame[~frame["code"].astype(str).str.startswith(GEM_STAR_PREFIXES)]
    if frame.empty:
        return _empty_result(
            date, stage, index_ret, threshold, weak_market,
            position_cap, single_cap, limit_top, include_gem,
            "主升周期内无可交易题材" if strict_mode else "今日无主线/确认/启动题材",
        )

    scored: list[dict[str, Any]] = []
    for row in frame.to_dict("records"):
        theme = _text(row.get("_theme"))
        tier = tier_map.get(theme, "")
        heat = float(score_map.get(theme) or heat_map.get(theme) or 0.0)
        cand = _score_one(
            ctx, row, theme, tier, heat,
            strategy_by_code.get(normalize_code(_text(row.get("code")))),
            identity_map.get((normalize_code(_text(row.get("code"))), theme), {}),
            role_map.get((normalize_code(_text(row.get("code"))), theme), {}),
            life_map.get((normalize_code(_text(row.get("code"))), theme), {}),
            settings,
        )
        if cand is not None:
            scored.append(cand)

    scored.sort(key=lambda item: (-float(item["score"]), -int(item.get("boards") or 0), -float(item.get("amount") or 0), item["code"]))
    buyable = [item for item in scored if item.get("entry_mode") != "none"]
    top = buyable[:limit_top]
    unbuyable = [item for item in scored if item.get("entry_mode") == "none"][:3]
    for index, item in enumerate(top, start=1):
        item["priority"] = index
        item["position_hint"] = item["weak_hint"] if weak_market else item["normal_hint"]
        item["position_cap"] = position_cap
        item["single_cap"] = single_cap
        item["weak_market"] = weak_market
        if weak_market:
            item["reasons"].append("弱市降仓试错：总仓≤10%、单票≤5%")
            item["risks"].append("弱市试错，次日不达预期即离场")
    for index, item in enumerate(unbuyable, start=len(top) + 1):
        item["priority"] = index
        item["position_hint"] = 0.0
        item["position_cap"] = position_cap
        item["single_cap"] = single_cap
        item["weak_market"] = weak_market
    candidates = top + unbuyable
    block_reason = ""
    if not candidates:
        block_reason = "主线题材内无可执行个股（监管/题材终结/ST/跌停或评分不足）"
    return {
        "date": str(date)[:10],
        "stage": stage,
        "index_ret": round(index_ret, 4),
        "resonance_threshold": threshold,
        "weak_market": weak_market,
        "position_cap": position_cap,
        "single_cap": single_cap,
        "top_n": limit_top,
        "include_gem_star": include_gem,
        "candidates": candidates,
        "summary": {
            "count": len(candidates), "buyable": len(top), "unbuyable": len(unbuyable),
            "weak_market": weak_market, "position_cap": position_cap, "top_n": limit_top,
        },
        "block_reason": block_reason,
    }
