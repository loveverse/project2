"""阶段权重画像与策略权重混合。

不同情绪阶段看不同信号：修复看风险和回调质量，启动看高度与梯队，
发酵看小弟助攻，高潮/分歧看风险与低位切换。画像以乘法形式叠加在
策略自带的基础权重上，且单次变动受护栏限制。
"""

from __future__ import annotations

from typing import Any

# 组件名与策略内权重键一致；未命中的键不受影响。
STAGE_EMPHASIS: dict[str, dict[str, float]] = {
    "修复": {"risk": 1.10, "history": 1.10, "theme_alive": 1.10, "pullback": 1.05, "trigger": 0.95},
    "启动": {"theme_heat": 1.10, "ladder": 1.10, "leader_strength": 1.05, "trigger": 1.05},
    "发酵": {"assist": 1.15, "ladder": 1.10, "theme_alive": 1.10, "theme_heat": 1.05},
    "高潮": {"risk": 1.15, "low_position": 1.10, "early_seal": 1.05, "stage_fit": 0.95},
    "分歧": {"risk": 1.15, "anchor_break": 1.10, "low_position": 1.10, "stage_fit": 0.95},
    "退潮": {"risk": 1.20},
    "冰点": {"risk": 1.20},
    "混沌": {},
}


def mix_expectancy(
    actual: float,
    shadow: float,
    prior: float,
    n_actual: int = 0,
    n_shadow: int = 0,
    n_prior: int = 20,
) -> float:
    """实际反馈 + 影子回测 + 先验的样本量加权，先验给固定伪样本。"""
    wa, ws, wp = max(0, int(n_actual)), max(0, int(n_shadow)), max(0, int(n_prior))
    total = wa + ws + wp
    if total <= 0:
        return float(prior)
    return float((float(actual) * wa + float(shadow) * ws + float(prior) * wp) / total)


def strategy_multiplier(perf: dict[str, Any] | None, max_change: float = 0.10) -> float:
    """策略权重乘数：期望收益 +10% → +10%，-10% → -10%，同幅受限。"""
    if not perf:
        return 1.0
    exp = float(perf.get("expectancy") or 0.0)
    raw = 1.0 + max(-max_change, min(max_change, exp / 0.10 * max_change))
    return round(raw, 4)


def stage_weight_profile(
    perf_by_stage: dict[str, dict[str, dict]],
    max_change: float = 0.10,
    emphasis: dict[str, dict[str, float]] | None = None,
) -> dict[str, dict[str, Any]]:
    """生成 {阶段: {components, strategies}} 权重画像。"""
    base = dict(STAGE_EMPHASIS)
    for stage, comps in (emphasis or {}).items():
        merged = dict(base.get(stage) or {})
        merged.update({k: float(v) for k, v in comps.items()})
        base[stage] = merged

    out: dict[str, dict[str, Any]] = {}
    for stage, comps in base.items():
        strategies = {
            name: strategy_multiplier(perf, max_change)
            for name, perf in (perf_by_stage.get(stage) or {}).items()
        }
        out[stage] = {
            "components": {k: round(float(v), 4) for k, v in comps.items()},
            "strategies": strategies,
        }
    return out


def weights_for_stage(
    cfg: dict[str, Any],
    stage: str,
    strategy: str,
    base: dict[str, float],
) -> dict[str, float]:
    """按当前生效的 model.stage_weights 调整策略基础权重。"""
    model = cfg.get("model") or {}
    profile = (model.get("stage_weights") or {}).get(stage) or {}
    comps = profile.get("components") or {}
    strat = (profile.get("strategies") or {}).get(strategy, 1.0)
    if not comps and float(strat or 1.0) == 1.0:
        return dict(base)
    return {
        key: float(weight) * float(comps.get(key, 1.0)) * float(strat or 1.0)
        for key, weight in base.items()
    }
