"""策略注册、执行与候选融合。"""

from __future__ import annotations

from typing import Any

from qd.strategies import resonance
from qd.strategies.anomaly_second_wave import AnomalySecondWave
from qd.strategies.base import FORBIDDEN_STAGES, Candidate, Strategy, StrategyContext
from qd.strategies.catch_up import CatchUp
from qd.strategies.dragon_capture import DragonCapture
from qd.strategies.first_board_to_second import FirstBoardToSecond
from qd.strategies.front_row import FrontRowLimitUp
from qd.strategies.high_low_switch import HighLowSwitch
from qd.strategies.mainline_swing import MainlineSwing
from qd.strategies.scoring import fuse
from qd.strategies.second_wave import SecondWave

_CLASSES = (
    DragonCapture,
    SecondWave,
    AnomalySecondWave,
    FirstBoardToSecond,
    HighLowSwitch,
    CatchUp,
    MainlineSwing,
    FrontRowLimitUp,
)

_MAINLINE_TIERS = ("主线", "确认")


def _default_setup(cand: Candidate) -> str:
    """未显式打标的候选按策略与板高归入唯一镜头，避免“未标注”流出。"""
    if cand.strategy == "anomaly_second_wave":
        return "绕异动二波"
    if cand.strategy == "second_wave":
        return "波段二波"
    if cand.strategy == "first_board_to_second":
        return "低位1进2"
    if cand.strategy == "front_row_limit_up":
        return "启动最强"
    boards = int((cand.meta or {}).get("boards") or 0)
    return "低位1进2" if boards <= 1 else "启动最强"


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
    # 监管股只锚定、不交易：在主线加成前统一剔除，避免进入 signals
    out = [c for c in out if not ctx.is_trade_forbidden(c.code, c.theme)]
    # 已终结题材禁止买入（双保险：策略内已过滤，这里再兜底一次）
    out = [c for c in out if not ctx.is_exit_only(c.theme)]
    # 主线加成 / 非主线只做启动最强与 1 进 2
    kept: list[Candidate] = []
    for cand in out:
        tier = ctx.theme_tier(cand.theme)
        if not cand.setup:
            cand.setup = _default_setup(cand)
        if tier in _MAINLINE_TIERS:
            cand.score = min(100.0, cand.score + 8.0)
            cand.position_hint = min(0.35, cand.position_hint + 0.10)
            cand.reasons.append("主线题材加成 +8")
        elif tier not in ("主线", "确认", "启动"):
            cand.position_hint = min(cand.position_hint, 0.10)
            cand.risks.append("非主线题材，仓位压至 1 成以内")
        # 异动空间预警：0 < headroom < 10pp 只减不加
        headroom = ctx.anomaly_headroom(cand.code, cand.theme)
        if headroom is not None and 0 < headroom < 10:
            cand.risks.append("异动剩余空间不足10pp，只减不加")
        kept.append(cand)
    out = kept
    # T 日收盘后的共振闸门：指数不共振或题材不够强，当日不开仓
    out = resonance.apply(ctx, out, params.get("resonance") or {})
    # 候选总量上限可由 strategies.max_total 配置；默认 10
    max_total = int(params.get("max_total", 10) or 10)
    return fuse(out, max_total=max_total)
