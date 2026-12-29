"""低位 1 进 2：题材启动/确认日的首个低位首板，次日高开 2%–7% 接力。

口径（对齐 ``align-taoguba-dragon-identity`` spec「选强五镜头 / 低位1进2」）：
- 今日首板（``boards==1``）、非一字、非 ST、非北交所；
- 流通市值 ≤100 亿（20cm ≤150 亿），缺失时允许但注明；
- 首封 ≤10:30，封单/流通 ≥0.5%（有数据时），炸板 ≤1 次；
- 题材层级为启动/确认/主线，或个股带「先于」定位。

``detect_first_board_to_second`` 抽出资格判断，供选强白名单复用；
``require_mainline=True`` 时额外要求主升父题材与周期核心/先于资格。
"""

from __future__ import annotations

from qd.features.ladder import first_seal_minutes
from qd.features.theme_view import parse_json
from qd.strategies.base import Candidate, Strategy, StrategyContext, _flag, _num, _text
from qd.strategies.dragon_reflux import core_qualification
from qd.utils.symbols import is_st_name, limit_percent

_ALLOWED_TIERS = ("主线", "确认", "启动")
_MIN_SEAL_RATIO = 0.005
_EARLY_SEAL = 10 * 60 + 30
_TIER_BONUS = {"主线": 10.0, "确认": 8.0, "启动": 5.0}

DEFAULTS: dict[str, object] = {
    "min_seal_ratio": _MIN_SEAL_RATIO,
    "latest_seal": "10:30",
    "max_float_cap": 100e8,
    "max_float_cap_20cm": 150e8,
}


def _merged_params(ctx: StrategyContext, params: dict | None) -> dict:
    """配置默认值 ← ``strategies.first_board_to_second`` ← 调用方显式参数。"""
    merged = dict(DEFAULTS)
    config = getattr(ctx, "config", None) or {}
    strategies = config.get("strategies") if isinstance(config, dict) else None
    cfg = (strategies or {}).get("first_board_to_second") if isinstance(strategies, dict) else None
    if isinstance(cfg, dict):
        merged.update(cfg)
    if isinstance(params, dict):
        merged.update(params)
    return merged


def _seal_minutes(value) -> int:
    """把 ``HH:MM`` 解析成当日分钟数；非法值退回 10:30。"""
    text = _text(value)
    if not text:
        return _EARLY_SEAL
    try:
        hour, minute = text.split(":")[:2]
        return int(hour) * 60 + int(minute)
    except (TypeError, ValueError):
        return _EARLY_SEAL


def detect_first_board_to_second(
    ctx: StrategyContext,
    row,
    code: str | None = None,
    theme: str | None = None,
    params: dict | None = None,
    require_mainline: bool = False,
    strict_leader: bool = False,
) -> dict | None:
    """返回低位 1 进 2 结构；T 日不满足硬条件时返回 None。

    ``require_mainline=False`` 保持旧策略口径（题材层级或「先于」）；
    选强白名单传 ``True``，额外要求主升父题材与周期核心/先于资格。
    ``strict_leader=True`` 时（选强 strict 路径）核心资格收紧为真正的周期龙头。
    """
    p = _merged_params(ctx, params)
    code = str(code or (row.get("code") if row is not None else "") or "")
    theme = str(theme if theme is not None else (row.get("theme") if row is not None else "") or "")
    if not code:
        return None

    # 1. 首板硬条件
    if not _flag(row, "is_zt") or int(_num(row, "boards")) != 1:
        return None
    if _flag(row, "is_one_word"):
        return None
    name = _text(row.get("name"))
    if _flag(row, "is_st") or is_st_name(name):
        return None
    if limit_percent(code) >= 0.30 or code.startswith(("4", "8", "92")):
        # 北交所 30cm 波动与流动性口径不同，不做 1 进 2
        return None
    if ctx.is_exit_only(theme) or ctx.is_trade_forbidden(code, theme):
        return None

    labels = ctx.identity_labels(code, theme)
    tier = ctx.theme_tier(theme)
    if require_mainline:
        if not ctx.is_theme_in_mainline(theme):
            return None
        qualification = core_qualification(
            ctx, code, theme, strict_leader=strict_leader
        )
        if not qualification["is_core"] and (strict_leader or "先于" not in labels):
            return None
    elif tier not in _ALLOWED_TIERS and "先于" not in labels:
        return None

    # 2. 首封时间与炸板次数
    metrics = parse_json(ctx.theme_role(code, theme).get("metrics_json"))
    minutes = first_seal_minutes(row.get("official_first_seal")) or first_seal_minutes(
        metrics.get("first_seal_time")
    )
    latest = _seal_minutes(p.get("latest_seal"))
    if minutes is None or minutes > latest:
        return None
    if _num(row, "official_broken_times") > 1:
        return None

    # 3. 流通市值与封单比例
    cap = _num(metrics, "float_market_cap")
    cap_limit = float(
        p.get("max_float_cap_20cm") if limit_percent(code) >= 0.20 else p.get("max_float_cap")
    )
    if cap > 0 and cap > cap_limit:
        return None
    seal = _num(row, "official_seal_amount") or _num(metrics, "seal_amount")
    ratio = seal / cap if seal > 0 and cap > 0 else 0.0
    if ratio > 0 and ratio < float(p.get("min_seal_ratio", _MIN_SEAL_RATIO)):
        return None

    support = ctx.support_score(code, theme)
    first_text = f"{int(minutes // 60):02d}:{int(minutes % 60):02d}"
    amount = _num(row, "amount")
    reasons = [
        f"低位 1 进 2：首板，首封 {first_text}，题材层级「{tier or '未评级'}」",
        f"封单/流通 {ratio * 100:.2f}%，成交额 {amount / 1e8:.2f} 亿",
        "T+1 高开 2%~7% 且不破昨收买入；一字板/低开≤-2% 放弃",
    ]
    if "先于" in labels:
        reasons.append("个股定位含「先于」，优先于普通首板")
    if require_mainline:
        reasons.append("主升周期内的周期核心/先于首板，只做主线一进二")
    risks = [
        "1 进 2 失败率高，次日高开超过 7%或一字板不追",
        "断板即走，不做补仓",
    ]
    if cap <= 0:
        risks.append("流通市值数据缺失，未做 ≤100 亿校验")
    if ratio <= 0:
        risks.append("封单/流通数据缺失，未做封单强度校验")
    if cap > cap_limit * 0.9:
        risks.append(f"流通市值接近 {cap_limit / 1e8:.0f} 亿上限，弹性有限")

    return {
        "mode": "低位1进2",
        "setup_family": "一进二",
        "first_seal": first_text,
        "first_seal_minutes": float(minutes),
        "seal_ratio": ratio,
        "float_market_cap": cap,
        "cap_limit": cap_limit,
        "support": support,
        "gap_low": 0.02,
        "gap_high": 0.07,
        "theme_tier": tier,
        "labels": labels,
        "reasons": reasons,
        "risks": risks,
    }


class FirstBoardToSecond(Strategy):
    name = "first_board_to_second"
    stages = ()

    def generate(self, ctx: StrategyContext) -> list[Candidate]:
        out: list[Candidate] = []
        if ctx.features is None or ctx.features.empty:
            return out
        for _, row in ctx.features.iterrows():
            setup = detect_first_board_to_second(ctx, row, params=self.params)
            if setup is None:
                continue
            out.append(self._score(ctx, row, setup))
        top_n = int(self.params.get("top_n", 5))
        return sorted(out, key=lambda c: (-c.score, c.code))[:top_n]

    def _score(self, ctx: StrategyContext, row, setup: dict) -> Candidate:
        code = _text(row.get("code"))
        theme = _text(row.get("theme"))
        amount = _num(row, "amount")
        tier = _text(setup.get("theme_tier"))
        minutes = float(setup.get("first_seal_minutes") or 0.0)
        ratio = float(setup.get("seal_ratio") or 0.0)
        cap = float(setup.get("float_market_cap") or 0.0)
        cap_limit = float(setup.get("cap_limit") or 100e8)
        support = float(setup.get("support") or 0.0)
        labels = list(setup.get("labels") or [])
        score = 60.0
        if minutes <= 9 * 60 + 35:
            score += 10.0
        elif minutes <= 10 * 60:
            score += 7.0
        else:
            score += 4.0
        if ratio >= 0.01:
            score += 10.0
        elif ratio >= _MIN_SEAL_RATIO:
            score += 6.0
        score += _TIER_BONUS.get(tier, 0.0)
        score += min(5.0, amount / 1e8)
        if "先于" in labels:
            score += 5.0
        score = min(100.0, round(score, 2))

        first_text = _text(setup.get("first_seal"))
        reasons = list(setup.get("reasons") or [])
        risks = list(setup.get("risks") or [])

        take_profit_mode = "trailing" if support >= 60 else ""
        if take_profit_mode:
            reasons.append(f"日线承接分 {support:.0f}≥60，按强势票移动止损")

        cand = self.make_candidate(
            ctx,
            row,
            score=score,
            reasons=reasons,
            risks=risks,
            stop_pct=float(self.params.get("stop", -0.06)),
            target_pct=float(self.params.get("target", 0.10)),
            max_hold=int(self.params.get("max_hold", 3)),
            position_hint=0.15,
            extra_stop=_num(row, "low") or None,
            setup="低位1进2",
            take_profit_mode=take_profit_mode,
            identity_labels=labels,
            meta={
                "gap_low": 0.02,
                "gap_high": 0.07,
                "boards": 1,
                "first_seal": first_text,
                "seal_ratio": round(ratio, 4),
                "float_market_cap": round(cap, 2),
                "theme_tier": tier,
                "support_score": round(support, 2),
            },
        )
        cand.buy_condition = "T+1 高开 2%~7% 且不破昨收买入；一字板/低开≤-2% 放弃"
        return cand
