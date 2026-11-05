"""T 日收盘后的题材共振闸门。

对应短线复盘的执行时点：T 日收盘后判断，T+1 竞价/开盘执行。
- 指数共振：T 日指数涨幅不足时不做先手，弱修复的盘中拉升不追；
- 题材抱团：候选题材必须批量涨停，可选要求出现 20cm 标的；
- 不追先于启动：近 5 日涨幅过大的品种直接放弃；
- 波动大降仓：近 10 日平均振幅偏大时按配置减仓。
"""

from __future__ import annotations

from typing import Any

import pandas as pd

from qd.strategies.base import Candidate, StrategyContext
from qd.strategies.scoring import ret_over

_TWENTY_CM_PREFIXES = ("300", "301", "688", "689")


def _num(value: Any, default: float = 0.0) -> float:
    if value is None:
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return default if pd.isna(number) else number


def index_ret(ctx: StrategyContext) -> float:
    """T 日指数涨幅（%，与 market_daily.index_ret 口径一致）。"""
    return _num(ctx.market.get("index_ret"))


def theme_20cm(ctx: StrategyContext, theme: str) -> int:
    """题材内 20cm 涨停数（创业板/科创板）。"""
    df = ctx.features
    if df is None or df.empty or "theme" not in df.columns or "code" not in df.columns:
        return 0
    is_zt = df["is_zt"].astype(bool) if "is_zt" in df.columns else pd.Series(False, index=df.index)
    is_20cm = df["code"].astype(str).str[:3].isin(_TWENTY_CM_PREFIXES)
    return int(((df["theme"].astype(str) == str(theme)) & is_zt & is_20cm).sum())


def amplitude_10d(ctx: StrategyContext, code: str) -> float:
    """近 10 日平均振幅（(high-low)/preclose），数据不足返回 0。"""
    hist = ctx.hist(code)
    if hist is None or hist.empty:
        return 0.0
    if not {"high", "low", "preclose"}.issubset(hist.columns):
        return 0.0
    tail = hist.tail(10)
    high = pd.to_numeric(tail["high"], errors="coerce")
    low = pd.to_numeric(tail["low"], errors="coerce")
    pre = pd.to_numeric(tail["preclose"], errors="coerce")
    mask = (pre > 0) & (high > 0) & (low > 0)
    if not mask.any():
        return 0.0
    return float(((high - low) / pre)[mask].mean())


def _index_threshold(ctx: StrategyContext, params: dict[str, Any]) -> float:
    base = float(params.get("index_ret_min", 0.8))
    by_stage = params.get("stage_index_ret_min") or {}
    stage_min = by_stage.get(ctx.stage) if isinstance(by_stage, dict) else None
    return float(stage_min) if stage_min is not None else base


def index_blocked(ctx: StrategyContext, params: dict[str, Any] | None) -> bool:
    """T 日指数不共振时当日不开仓；策略生成前先短路，避免无谓计算。"""
    params = params or {}
    if not params.get("enabled", False):
        return False
    return index_ret(ctx) < _index_threshold(ctx, params)


def _theme_exempt(ctx: StrategyContext, theme: str) -> bool:
    """启动/确认日的题材豁免指数共振闸门。"""
    regime = str(ctx.market.get("reason_regime") or "")
    if regime == "启动":
        return True
    return ctx.theme_tier(theme) in ("启动", "主线")


def _zt_percentile(ctx: StrategyContext, theme: str) -> float:
    """题材涨停家数在当日横截面上的分位；无数据返回 0。"""
    themes = ctx.themes
    if themes is None or themes.empty or "zt_count" not in themes.columns:
        return 0.0
    values = pd.to_numeric(themes["zt_count"], errors="coerce").fillna(0.0)
    if len(values) < 5:
        return 0.0
    target = _num(ctx.theme_row(theme).get("zt_count"))
    if target <= 0:
        return 0.0
    return float((values <= target).mean())


def _evaluate(ctx: StrategyContext, cand: Candidate, params: dict[str, Any]) -> dict[str, Any]:
    """单只候选的共振检查；passed=False 表示 T 日收盘后放弃。"""
    theme = str(cand.theme or "")
    tr = ctx.theme_row(theme)
    zt_count = int(_num(tr.get("zt_count")))
    max_board = int(_num(tr.get("max_board")))
    cm20 = theme_20cm(ctx, theme)
    ret5 = ret_over(ctx.hist(cand.code), 5)
    amp = amplitude_10d(ctx, cand.code)
    zt_pct = _zt_percentile(ctx, theme)
    exempt = _theme_exempt(ctx, theme)

    min_zt = int(params.get("min_theme_zt", 8))
    min_board = int(params.get("min_theme_board", 0))
    require_20cm = bool(params.get("require_20cm", False))
    max_ret5 = float(params.get("max_ret5", 0.40))
    amp_limit = float(params.get("amplitude_10d_max", 0.09))
    amp_mult = float(params.get("amplitude_size_mult", 0.5))
    zt_ok = zt_count >= min_zt or (zt_pct >= 0.90 and zt_count >= 3)

    reason = ""
    if not tr or not zt_ok:
        reason = (
            f"题材「{theme}」涨停 {zt_count} 家（横截面分位 {zt_pct:.0%}），"
            f"未进入当日抱团前 10% 且不足 {min_zt} 家"
        )
    elif min_board and max_board < min_board:
        reason = f"题材最高 {max_board} 板，不足抱团高度 {min_board}"
    elif require_20cm and cm20 < 1:
        reason = f"题材「{theme}」没有 20cm 涨停标的"
    elif ret5 >= max_ret5:
        reason = f"近 5 日涨幅 {ret5 * 100:.1f}% 已过高，属于先于启动品种，不追"

    size_mult = amp_mult if amp >= amp_limit else 1.0
    return {
        "passed": not reason,
        "reason": reason,
        "index_ret": round(index_ret(ctx), 4),
        "theme_zt": zt_count,
        "theme_zt_pct": round(zt_pct, 4),
        "exempt": exempt,
        "theme_20cm": cm20,
        "theme_max_board": max_board,
        "ret5": round(ret5, 4),
        "amplitude_10d": round(amp, 4),
        "size_mult": round(size_mult, 4),
    }


def apply(
    ctx: StrategyContext,
    candidates: list[Candidate],
    params: dict[str, Any] | None = None,
) -> list[Candidate]:
    """按 T 日指数共振与题材抱团过滤候选；不通过则当日不开仓。"""
    params = params or {}
    if not candidates or not params.get("enabled", False):
        return candidates

    threshold = _index_threshold(ctx, params)
    current = index_ret(ctx)
    has_exempt = any(_theme_exempt(ctx, str(cand.theme or "")) for cand in candidates)
    if current < threshold and not has_exempt:
        return []

    out: list[Candidate] = []
    index_ok = current >= threshold
    for cand in candidates:
        if not index_ok and not _theme_exempt(ctx, str(cand.theme or "")):
            continue
        info = _evaluate(ctx, cand, params)
        if not info["passed"]:
            continue
        cand.meta["resonance"] = {
            key: info[key]
            for key in (
                "index_ret", "theme_zt", "theme_zt_pct", "theme_20cm",
                "theme_max_board", "ret5", "amplitude_10d",
            )
        }
        cand.meta["size_mult"] = info["size_mult"]
        cand.position_hint = round(float(cand.position_hint) * info["size_mult"], 4)
        if info["exempt"]:
            cand.reasons.append(
                f"题材「{cand.theme}」处于启动/确认阶段，豁免指数共振闸门"
            )
        else:
            cand.reasons.append(
                f"T 日指数 +{current:.2f}% 共振，题材「{cand.theme}」涨停 {info['theme_zt']} 家"
                f"（20cm {info['theme_20cm']} 只），符合拿先手条件"
            )
        if info["size_mult"] < 1.0:
            cand.risks.append(
                f"近 10 日平均振幅 {info['amplitude_10d'] * 100:.1f}%，波动偏大，仓位按 {info['size_mult']:.0%} 执行"
            )
        out.append(cand)
    return out
