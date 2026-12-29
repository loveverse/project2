"""评分归一化、候选融合与分档。"""

from __future__ import annotations

from typing import Any, Iterable

import pandas as pd

from qd.learn.weights import weights_for_stage
from qd.strategies.base import ALT_GRADE, CORE_GRADE, Candidate, StrategyContext, WATCH_GRADE, grade_of


def stage_weights(ctx: StrategyContext, strategy: str, base: dict[str, float]) -> dict[str, float]:
    """按生效的阶段权重画像调整策略基础权重；无画像时原样返回。"""
    return weights_for_stage(ctx.config, ctx.stage, strategy, base)


def weighted(parts: dict[str, float], weights: dict[str, float]) -> float:
    """各分项均为 0–100，权重和应为 1；返回 0–100。"""
    total = sum(weights.values())
    if total <= 0:
        return 0.0
    score = sum(min(100.0, max(0.0, float(parts.get(k, 0.0)))) * w for k, w in weights.items())
    return round(score / total, 2)


def pct_rank(values: Iterable[float], value: float) -> float:
    """value 在同日样本中的分位（0–100）；样本不足返回 50。"""
    arr = pd.Series(list(values), dtype="float64").dropna()
    if len(arr) < 3:
        return 50.0
    return float((arr <= value).mean() * 100)


def theme_heat_score(ctx: StrategyContext, theme: str) -> float:
    """题材热度分位；题材越靠前越高。"""
    if ctx.themes.empty:
        return 50.0
    heat = ctx.themes["heat"].astype(float)
    target = float(ctx.theme_row(theme).get("heat", 0.0))
    return pct_rank(heat, target)


def ret_over(hist: pd.DataFrame, days: int) -> float:
    """近 N 日收益率（小数）；样本不足返回 0。"""
    if hist is None or len(hist) <= days:
        return 0.0
    close = hist["close"].astype(float)
    base = close.iloc[-days - 1]
    if base <= 0:
        return 0.0
    return float(close.iloc[-1] / base - 1)


def describe_reasons(ctx: StrategyContext, theme: str, extra: list[str] | None = None) -> list[str]:
    """把题材梯队/助攻/锚状态写成可读理由。"""
    tr = ctx.theme_row(theme)
    reasons: list[str] = []
    if tr:
        reasons.append(
            f"题材「{theme}」涨停 {int(tr.get('zt_count') or 0)} 家，最高 {int(tr.get('max_board') or 0)} 板，"
            f"助攻分 {float(tr.get('assist_score') or 0):.0f}"
        )
    anchor_code = str(ctx.market.get("anchor_code") or "")
    if anchor_code:
        reasons.append(f"市场锚 {anchor_code} 状态：{ctx.market.get('anchor_state')}")
    reasons.extend(extra or [])
    return reasons


def fuse(candidates: list[Candidate], max_total: int = 10) -> list[Candidate]:
    """同代码保留最高分策略，按分数排序并重排 priority。"""
    best: dict[str, Candidate] = {}
    for cand in candidates:
        old = best.get(cand.code)
        if old is None or cand.score > old.score:
            best[cand.code] = cand
        elif old is not None and cand.score == old.score:
            old.reasons.append(f"同时命中 {cand.strategy}（{cand.score:.1f}）")
    merged = sorted(best.values(), key=lambda c: (-c.score, c.code, c.strategy))[:max_total]
    for i, cand in enumerate(merged, start=1):
        cand.priority = i
        cand.grade = grade_of(cand.score)
    return merged


def summarize(candidates: list[Candidate]) -> dict[str, Any]:
    return {
        "count": len(candidates),
        "core": sum(1 for c in candidates if c.grade == "核心"),
        "alt": sum(1 for c in candidates if c.grade == "备选"),
        "watch": sum(1 for c in candidates if c.grade == "观察"),
        "max_score": max((c.score for c in candidates), default=0.0),
        "thresholds": {"core": CORE_GRADE, "alt": ALT_GRADE, "watch": WATCH_GRADE},
    }
