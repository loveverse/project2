"""策略注册、执行与候选融合。"""

from __future__ import annotations

from typing import Any

from qd.strategies import resonance
from qd.strategies.base import FORBIDDEN_STAGES, Candidate, Strategy, StrategyContext
from qd.strategies.catch_up import CatchUp
from qd.strategies.dragon_capture import DragonCapture
from qd.strategies.front_row import FrontRowLimitUp
from qd.strategies.high_low_switch import HighLowSwitch
from qd.strategies.mainline_swing import MainlineSwing
from qd.strategies.scoring import fuse
from qd.strategies.second_wave import SecondWave

_CLASSES = (DragonCapture, SecondWave, HighLowSwitch, CatchUp, MainlineSwing, FrontRowLimitUp)


def build_registry(cfg: dict[str, Any]) -> list[Strategy]:
    params = cfg.get("strategies", {})
    return [cls(params.get(cls.name, {}), cfg) for cls in _CLASSES]


def collect(ctx: StrategyContext, cfg: dict[str, Any] | None = None) -> list[Candidate]:
    """逐策略生成、过滤 score_min、合并去重；冰点/退潮禁止开仓。"""
    cfg = cfg or ctx.config
    if ctx.stage in FORBIDDEN_STAGES:
        return []
    params = cfg.get("strategies", {})
    resonance_cfg = params.get("resonance") or {}
    # T 日指数不共振：直接空仓，不必再跑策略
    if resonance.index_blocked(ctx, resonance_cfg):
        return []
    out: list[Candidate] = []
    for strat in build_registry(cfg):
        if not strat.eligible(ctx):
            continue
        cands = strat.generate(ctx)
        score_min = float(params.get(strat.name, {}).get("score_min", 60.0))
        out.extend(c for c in cands if c.score >= score_min)
    # T 日收盘后的共振闸门：指数不共振或题材不够强，当日不开仓
    out = resonance.apply(ctx, out, params.get("resonance") or {})
    # 候选总量上限可由 strategies.max_total 配置；默认 10
    max_total = int(params.get("max_total", 10) or 10)
    return fuse(out, max_total=max_total)
