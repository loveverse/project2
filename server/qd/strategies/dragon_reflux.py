"""龙头二波 · 分歧回流识别。

口径（对齐 ``optimize-dragon-second-wave-reflux`` spec）：
- 题材已完成批量启动（周期内涨停家数达标，且出现 20cm 或连续涨停持续性）；
- 候选具备龙头资格：定位为核心，或周期累计涨幅达到原龙头的 ``min_first_wave_ratio``，
  或高度已反超原龙头；
- 首波见顶后回调 1–10 个交易日，期间无涨停、跌停 ≤1 次且不连续，缩量、回撤可控、
  收盘不破 MA10 容差；
- 同题材成员与原龙头同期更抗跌；中军无强负反馈；
- 原龙头进入监管时识别「龙头让位二波」，高度反超时识别「二波真龙」。

函数只读取 ≤T 的行情与特征，供统一选强、二波策略与回测共用。
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd

from qd.strategies.base import (
    REG_FORBIDDEN_STATES,
    StrategyContext,
    _flag,
    _num,
    _text,
)

DEFAULTS: dict[str, object] = {
    "min_launch_zt": 5,
    "min_persistence": 2,
    "min_peak_boards": 2,
    "min_first_wave_ratio": 0.60,
    "min_pullback_days": 1,
    "max_pullback_days": 10,
    "min_drawdown": 0.04,
    "max_drawdown": 0.35,
    "max_shrink": 0.90,
    "max_dt_in_window": 1,
    "ma10_tolerance": 0.97,
    "min_support": 40.0,
    "min_today_pct": -7.0,
    "min_theme_health": 50.0,
    "peer_tolerance": 0.05,
    "incumbent_tolerance": 0.05,
    "min_theme_zt": 3,
    "dragon_reflux_only": True,
    "allow_low_high_switch": False,
    "quality_size_mult": {"S": 1.0, "A": 0.85, "B": 0.65, "C": 0.4},
    "member_drawdown_window": None,
    "min_close_position": 0.35,
}

CORE_TOKENS = frozenset(
    {
        "总龙", "题材龙", "板块龙", "情绪龙", "趋势龙", "前排", "中军",
        "先于", "情绪先锋", "卡位", "空间龙",
    }
)
FOLLOW_TOKENS = frozenset({"跟风", "补涨", "伴生"})


def _split_tokens(value) -> list[str]:
    """解析 role / identities：支持列表、JSON 数组，并按 ``/``、``·`` 拆分 token。"""
    if isinstance(value, (list, tuple)):
        items = [_text(item) for item in value]
    else:
        text = _text(value)
        if not text:
            return []
        items: list[str] = []
        if text.startswith("["):
            try:
                parsed = json.loads(text)
            except (TypeError, ValueError):
                parsed = None
            if isinstance(parsed, list):
                items = [_text(item) for item in parsed]
        if not items:
            items = [text]
    tokens: list[str] = []
    for item in items:
        for part in item.replace("·", "/").replace("／", "/").split("/"):
            part = part.strip()
            if part:
                tokens.append(part)
    return tokens


def _identity_tokens(ctx: StrategyContext, code: str, theme: str, role_row: dict) -> list[str]:
    """T 日题材角色与个股定位的合并 token 集合（去重保序）。"""
    tokens = _split_tokens((role_row or {}).get("role"))
    tokens.extend(_split_tokens(ctx.identity_labels(code, theme)))
    return list(dict.fromkeys(tokens))


def _merged_params(ctx: StrategyContext, params: dict | None) -> dict:
    """配置默认值 ← ``strategies.dragon_reflux`` ← 调用方显式参数。"""
    merged = dict(DEFAULTS)
    config = getattr(ctx, "config", None) or {}
    strategies = config.get("strategies") if isinstance(config, dict) else None
    cfg = (strategies or {}).get("dragon_reflux") if isinstance(strategies, dict) else None
    if isinstance(cfg, dict):
        merged.update(cfg)
    if isinstance(params, dict):
        merged.update(params)
    return merged


def core_qualification(
    ctx: StrategyContext,
    code: str,
    theme: str,
    *,
    role_row: dict | None = None,
    strength_row: dict | None = None,
    strict_leader: bool = False,
) -> dict[str, object]:
    """当前周期核心资格：T 日身份含核心角色且达到龙头级条件。

    口径对齐 spec「周期核心资格」：
    - 身份只含 ``跟风/补涨/伴生`` 时直接拒绝；
    - 含 ``总龙/题材龙/板块龙/情绪龙/趋势龙/前排/中军`` 等核心 token；
    - ``role_rank<=3``、周期最高板≥3、``is_launch_leader``、高度反超原龙头、
      等于题材周期最高板，任一成立即为龙头级。

    ``strict_leader=True`` 时（首板打板/一进二）再收紧为真正的周期龙头：
    必须同时满足「龙头级」与「核心成员」；``member_ok`` 数据缺失时回退
    ``has_core``。龙头二波保持默认 ``False``，避免误杀趋势龙二波。

    供龙头二波、首板打板、一进二共用，避免三处各写一份判定。
    """
    code = str(code or "")
    theme = str(theme or "")
    role_row = role_row if role_row is not None else ctx.theme_role(code, theme)
    if strength_row is None:
        strength_row = ctx.theme_strength_row(theme)
    tokens = _identity_tokens(ctx, code, theme, role_row)
    has_core = bool(CORE_TOKENS.intersection(tokens))
    has_follow = bool(FOLLOW_TOKENS.intersection(tokens))
    role_rank = int(_num(role_row, "role_rank"))
    cycle_peak_boards = int(_num(role_row, "cycle_peak_boards"))
    theme_peak_boards = int(ctx.theme_cycle_peak_boards(theme))
    incumbent_code = _text(role_row.get("incumbent_code")) or _text(
        strength_row.get("cycle_leader_code")
    )
    incumbent_peak_boards = int(
        _num(role_row, "incumbent_peak_boards")
        or _num(strength_row, "cycle_leader_peak_boards")
    )
    height_exceeds_incumbent = _flag(role_row, "height_exceeds_incumbent") or (
        incumbent_peak_boards > 0 and cycle_peak_boards > incumbent_peak_boards
    )
    is_launch_leader = _flag(role_row, "is_launch_leader")
    at_theme_peak = cycle_peak_boards > 0 and cycle_peak_boards == theme_peak_boards
    # 「首板打板/一进二」只认真正的连板周期最高板：全题材均为 1 板时不算龙头高度
    strict_peak = at_theme_peak and cycle_peak_boards >= 2
    dragon_level = bool(
        (0 < role_rank <= 3)
        or cycle_peak_boards >= 3
        or is_launch_leader
        or height_exceeds_incumbent
        or at_theme_peak
    )
    # 真正的周期龙头：启动龙头/高度反超/题材最高板/原龙头本人/龙头级 token
    leader_tokens = {"总龙", "题材龙", "板块龙", "情绪龙", "先于"}
    leader_level = bool(
        is_launch_leader
        or height_exceeds_incumbent
        or strict_peak
        or (incumbent_code and incumbent_code == code)
        or (leader_tokens & set(tokens))
    )
    member_ok = ctx.is_core_member(code, theme)
    if member_ok is None:
        member_ok = has_core
    strict_leader_ok = (not strict_leader) or (leader_level and member_ok)
    follow_only = bool(has_follow and not has_core)
    return {
        "tokens": tokens,
        "has_core": has_core,
        "has_follow": has_follow,
        "follow_only": follow_only,
        "role_rank": role_rank,
        "cycle_peak_boards": cycle_peak_boards,
        "theme_peak_boards": theme_peak_boards,
        "incumbent_code": incumbent_code,
        "incumbent_peak_boards": incumbent_peak_boards,
        "height_exceeds_incumbent": bool(height_exceeds_incumbent),
        "is_launch_leader": is_launch_leader,
        "at_theme_peak": bool(at_theme_peak),
        "dragon_level": dragon_level,
        "leader_level": leader_level,
        "member_ok": bool(member_ok),
        "strict_leader_ok": bool(strict_leader_ok),
        "is_core": bool(
            has_core and dragon_level and not follow_only and strict_leader_ok
        ),
    }


def _as_bool(value) -> bool:
    return bool(value) if value is not None and not pd.isna(value) else False


def _window_drawdown(hist: pd.DataFrame, window: int) -> float | None:
    """窗口内（tail）峰值到最新收盘的回撤；数据不足返回 None。"""
    if hist is None or hist.empty or "close" not in hist.columns:
        return None
    frame = hist.tail(max(1, int(window)))
    closes = pd.to_numeric(frame["close"], errors="coerce").dropna()
    if len(closes) < 2:
        return None
    peak = float(closes.max())
    if peak <= 0:
        return None
    return max(0.0, 1.0 - float(closes.iloc[-1]) / peak)


def _cycle_gain(hist: pd.DataFrame, cycle_start: str) -> float:
    """周期累计高度：cycle_start..T 最高收盘 / 起点前一根收盘 − 1。"""
    if hist is None or hist.empty or "close" not in hist.columns:
        return 0.0
    frame = hist
    start_pos = 0
    if cycle_start and "date" in hist.columns:
        dates = hist["date"].astype(str).str[:10]
        mask = (dates >= str(cycle_start)[:10]).to_numpy()
        hit = np.flatnonzero(mask)
        if hit.size:
            start_pos = int(hit[0])
            frame = hist.iloc[start_pos:]
    closes = pd.to_numeric(frame["close"], errors="coerce").dropna()
    if closes.empty:
        return 0.0
    base = 0.0
    if start_pos > 0:
        prev_close = pd.to_numeric(hist["close"].iloc[start_pos - 1], errors="coerce")
        if pd.notna(prev_close):
            base = float(prev_close)
    if base <= 0:
        base = float(closes.iloc[0])
    if base <= 0:
        return 0.0
    return float(closes.max()) / base - 1.0


def detect_dragon_reflux(
    ctx: StrategyContext,
    row,
    code: str | None = None,
    theme: str | None = None,
    params: dict | None = None,
) -> dict | None:
    """返回龙头二波结构；T 日不满足结构或硬门槛时返回 None。"""
    p = _merged_params(ctx, params)
    code = str(code or (row.get("code") if row is not None else "") or "")
    theme = str(theme if theme is not None else (row.get("theme") if row is not None else "") or "")
    if not code:
        return None

    # 1. 题材退潮 / 终结后禁买窗口直接排除
    if ctx.is_exit_only(theme) or ctx.theme_tier(theme) == "退潮":
        return None

    # 2. 题材批量启动（旧库无强度历史时用当日强度行兜底）
    min_launch_zt = int(p["min_launch_zt"])
    min_peak_boards = int(p["min_peak_boards"])
    launch = ctx.theme_launch_info(theme, min_launch_zt, int(p["min_persistence"]))
    strength_row = ctx.theme_strength_row(theme)
    if not launch.get("ok"):
        history_empty = (
            ctx.theme_strength_history is None or ctx.theme_strength_history.empty
        )
        if not history_empty:
            return None
        fallback = strength_row or ctx.theme_row(theme)
        if (
            _num(fallback, "zt_count") < min_launch_zt
            or _num(fallback, "max_board") < min_peak_boards
        ):
            return None

    # 4. 历史行情与首波顶点
    hist = ctx.hist(code)
    if hist is None or hist.empty or len(hist) < 16:
        return None
    if not {"boards", "is_zt", "close", "amount"}.issubset(hist.columns):
        return None

    today = row if row is not None else hist.iloc[-1]

    # 3. T 日必须处于分歧：非涨跌停、非一字、跌幅不过深
    if _flag(today, "is_zt") or _flag(today, "is_dt") or _flag(today, "is_one_word"):
        return None
    if _num(today, "pct_chg") < float(p["min_today_pct"]):
        return None

    prev = hist.iloc[:-1]
    boards = pd.to_numeric(prev["boards"], errors="coerce").fillna(0).astype(int).to_numpy()
    zt = prev["is_zt"].map(_as_bool).to_numpy()
    zt_idx = np.flatnonzero(zt)
    if zt_idx.size == 0:
        return None
    peak_idx = int(zt_idx[-1])
    peak_board = int(boards[peak_idx])
    if peak_board < min_peak_boards:
        return None
    pullback_days = len(prev) - peak_idx - 1
    if pullback_days < int(p["min_pullback_days"]) or pullback_days > int(p["max_pullback_days"]):
        return None
    if zt[peak_idx + 1:].any():
        return None

    pullback = prev.iloc[peak_idx + 1:]

    # 5. 回调期跌停次数与连续性
    if "is_dt" in prev.columns:
        dt_flags = pullback["is_dt"].map(_as_bool).to_numpy()
    else:
        dt_flags = np.zeros(len(pullback), dtype=bool)
    dt_count = int(dt_flags.sum())
    if dt_count > int(p["max_dt_in_window"]):
        return None
    if dt_flags.size >= 2 and bool((dt_flags[:-1] & dt_flags[1:]).any()):
        return None

    # 6. 回撤与 MA10
    peak_close = float(prev.iloc[peak_idx]["close"])
    close = _num(today, "close")
    if peak_close <= 0 or close <= 0:
        return None
    drawdown = 1.0 - close / peak_close
    if not (float(p["min_drawdown"]) <= drawdown <= float(p["max_drawdown"])):
        return None
    closes = pd.to_numeric(hist["close"], errors="coerce")
    ma10 = float(closes.tail(10).mean()) if closes.tail(10).notna().any() else 0.0
    if ma10 > 0 and close < ma10 * float(p["ma10_tolerance"]):
        return None

    # 7. 缩量
    peak_amount = _num(prev.iloc[peak_idx], "amount")
    pullback_avg = (
        float(pd.to_numeric(pullback["amount"], errors="coerce").mean())
        if len(pullback) and "amount" in pullback.columns
        else 0.0
    )
    shrink = pullback_avg / peak_amount if peak_amount > 0 else 1.0
    if shrink > float(p["max_shrink"]):
        return None

    # 8. 日线承接
    support = ctx.support_score(code, theme)
    if support < float(p["min_support"]):
        return None

    member_window = p.get("member_drawdown_window")
    window = int(member_window) if member_window else max(3, pullback_days + 1)

    # 9. 题材健康（中军负反馈禁入）
    health = ctx.theme_health(theme, window=window)
    if health.get("negative_feedback"):
        return None
    if float(health.get("score") or 0.0) < float(p["min_theme_health"]):
        return None

    # 10. 周期累计高度与原龙头
    role_row = ctx.theme_role(code, theme)
    cycle_start = (
        _text(role_row.get("cycle_start_date"))
        or _text(role_row.get("theme_launch_date"))
        or ctx._cycle_start_date(theme)
    )
    candidate_gain = _cycle_gain(hist, cycle_start)

    incumbent_code = (
        _text(role_row.get("incumbent_code"))
        or _text(strength_row.get("cycle_leader_code"))
        or _text(strength_row.get("leader_code"))
    )
    incumbent_hist = ctx.hist(incumbent_code) if incumbent_code else pd.DataFrame()
    incumbent_gain = (
        _cycle_gain(incumbent_hist, cycle_start) if incumbent_code else 0.0
    )

    # 11. 当前周期核心资格：跟风-only 直接拒绝，含核心 token 且达龙头级才放行
    qualification = core_qualification(
        ctx, code, theme, role_row=role_row, strength_row=strength_row
    )
    if not qualification["is_core"]:
        return None
    tokens = qualification["tokens"]
    role_rank = qualification["role_rank"]
    is_launch_leader = qualification["is_launch_leader"]
    at_theme_peak = qualification["at_theme_peak"]
    cycle_peak_boards = int(qualification["cycle_peak_boards"])
    theme_peak_boards = int(qualification["theme_peak_boards"])
    incumbent_peak_boards = int(qualification["incumbent_peak_boards"])
    height_exceeds_incumbent = bool(qualification["height_exceeds_incumbent"])

    # 原龙头缺失/累计涨幅为 0：不再默认 first_wave_ratio=1.0
    if incumbent_gain > 0:
        first_wave_ratio = candidate_gain / incumbent_gain
    else:
        if not (0 < role_rank <= 2 or at_theme_peak or is_launch_leader):
            return None
        first_wave_ratio = 0.0

    # 跟风-only 已在核心资格拒绝；含核心 token 的票不再按高低切降权
    is_low_high_switch = False

    # 12. 必选抗跌：同题材成员中位数 + 原龙头同期
    peer = ctx.theme_pullback_stats(theme, window=window)
    peer_members = int(peer.get("members") or 0)
    peer_degraded = peer_members < 3
    peer_median = float(peer.get("median_drawdown") or 0.0)
    if not peer_degraded and drawdown > peer_median + float(p["peer_tolerance"]):
        return None

    incumbent_drawdown = _window_drawdown(incumbent_hist, window)
    if incumbent_drawdown is not None:
        if drawdown > incumbent_drawdown + float(p["incumbent_tolerance"]):
            return None
        incumbent_resilience = incumbent_drawdown - drawdown
    else:
        incumbent_resilience = 0.0
    resilience = 0.0 if peer_degraded else peer_median - drawdown

    # 13. 监管让位
    incumbent_identity = ctx.identity_row(incumbent_code, theme) if incumbent_code else {}
    incumbent_regulated = bool(
        incumbent_code
        and incumbent_code != code
        and (
            ctx.is_trade_forbidden(incumbent_code, theme)
            or _text(incumbent_identity.get("reg_state")) in REG_FORBIDDEN_STATES
            or _text(strength_row.get("leader_reg_state")) in REG_FORBIDDEN_STATES
        )
    )
    if ctx.is_trade_forbidden(code, theme):
        return None
    is_relay = incumbent_regulated and first_wave_ratio >= 0.70

    # 14. 回流质量
    high = _num(today, "high")
    low = _num(today, "low")
    if high <= low:
        high = _num(hist.iloc[-1], "high")
        low = _num(hist.iloc[-1], "low")
    close_position = (close - low) / (high - low) if high > low else 1.0
    if close_position < float(p["min_close_position"]):
        return None
    rs_recent = 0.0
    close_series = pd.to_numeric(hist["close"], errors="coerce")
    if len(close_series) >= 6 and close_series.iloc[-6] > 0:
        rs_recent = float(close_series.iloc[-1]) / float(close_series.iloc[-6]) - 1.0

    min_theme_zt = int(p["min_theme_zt"])
    if strength_row:
        if int(_num(strength_row, "zt_count")) < min_theme_zt:
            return None
    elif peer_members > 0:
        if int(peer.get("zt_count") or 0) < min_theme_zt:
            return None

    # 15. 质量分级
    health_score = float(health.get("score") or 0.0)
    if is_low_high_switch:
        quality = "C"
    elif (
        (is_relay or height_exceeds_incumbent)
        and resilience >= 0
        and health_score >= 60
        and first_wave_ratio >= 0.70
    ):
        quality = "S"
    elif (
        is_relay
        or height_exceeds_incumbent
        or (first_wave_ratio >= 0.70 and resilience >= 0)
        or health_score >= 65
    ):
        quality = "A"
    else:
        quality = "B"
    size_map = p.get("quality_size_mult") or {}
    size_mult = float(size_map.get(quality, 0.4)) if isinstance(size_map, dict) else 0.4

    # 16. 镜头名
    if is_low_high_switch:
        mode = "高低切"
    elif is_relay:
        mode = "龙头让位二波"
    elif height_exceeds_incumbent:
        mode = "二波真龙"
    else:
        mode = "龙头二波·分歧回流"
    take_profit_mode = "" if quality == "C" else "trailing"

    pullback_low = close
    if "low" in pullback.columns and len(pullback):
        lows = pd.to_numeric(pullback["low"], errors="coerce").dropna()
        if not lows.empty:
            pullback_low = float(lows.min())

    theme_tier = ctx.theme_tier(theme)
    headroom = ctx.anomaly_headroom(code, theme)
    is_anomaly_second_wave = bool(
        peak_board in (5, 6, 7)
        and (
            "绕异动" in tokens
            or (headroom is not None and headroom >= 10)
        )
    )

    # 17. 理由
    reasons = [
        f"题材启动：周期内{int(launch.get('launch_zt') or 0)}家涨停，"
        f"最高{int(launch.get('max_board') or 0)}板",
        f"首波{peak_board}板后回调{pullback_days}日，回撤{drawdown:.0%}、"
        f"缩量至{shrink:.0%}",
    ]
    if is_relay:
        reasons.append(
            f"原龙头{incumbent_code}进入监管，资金让位，"
            f"候选累计高度达其{first_wave_ratio:.0%}"
        )
    elif height_exceeds_incumbent:
        reasons.append(
            f"候选累计高度已反超原龙头（{candidate_gain:.0%} vs {incumbent_gain:.0%}）"
        )
    elif qualification["is_core"]:
        reasons.append(f"核心资格：累计高度为首波龙头的{first_wave_ratio:.0%}")
    if is_low_high_switch:
        reasons.append("高低切频繁，降低仓位")
    elif peer_degraded:
        reasons.append("同题材有效成员不足3只，抗跌校验降级")
    else:
        reasons.append(f"回调期较成员中位数抗跌{resilience:.1%}，{health.get('reason', '')}")

    return {
        "mode": mode,
        "setup_family": "龙头二波",
        "quality": quality,
        "size_mult": size_mult,
        "peak_board": peak_board,
        "peak_idx": peak_idx,
        "pullback_days": pullback_days,
        "drawdown": round(drawdown, 4),
        "shrink": round(shrink, 4),
        "pullback_low": pullback_low,
        "trigger_zt": False,
        "support": round(support, 2),
        "ma10": round(ma10, 3),
        "candidate_gain": round(candidate_gain, 4),
        "incumbent_gain": round(incumbent_gain, 4),
        "first_wave_ratio": round(first_wave_ratio, 4),
        "incumbent_code": incumbent_code,
        "incumbent_peak_boards": incumbent_peak_boards,
        "incumbent_regulated": incumbent_regulated,
        "height_exceeds_incumbent": height_exceeds_incumbent,
        "is_relay": is_relay,
        "is_low_high_switch": is_low_high_switch,
        "resilience": round(resilience, 4),
        "incumbent_resilience": round(incumbent_resilience, 4),
        "peer_members": peer_members,
        "peer_degraded": peer_degraded,
        "rs_recent": round(rs_recent, 4),
        "theme_health": health,
        "theme_tier": theme_tier,
        "launch": launch,
        "take_profit_mode": take_profit_mode,
        "is_anomaly_second_wave": is_anomaly_second_wave,
        "reasons": reasons[:4],
    }
