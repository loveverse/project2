"""策略注册表：解析 strategy_profiles 并应用到配置副本。

只做纯配置合并，不导入 API / 回测 / 策略实现，避免循环导入。
新增策略时只需在 server/config/strategies.yaml 增加 profile 与对应选股实现，
回测主流程无需修改。
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

DEFAULT_PROFILE = "mainline_core_three"
SINGLE_CORE_PROFILES = ("mainline_only", "mainline_handover")
FOCUS_PROFILES = ("mainline_attack", "mainline_focus", *SINGLE_CORE_PROFILES)
ANCHOR_PROFILES = ("anchor_relay", "anchor_divergence", *FOCUS_PROFILES)
LEADER_PROFILES = ("dragon_leader", "dragon_cycle", *ANCHOR_PROFILES)
RELAY_PROFILES = ("ultra_relay", *LEADER_PROFILES)

# 内置默认：无 strategies.yaml 或旧配置缺字段时兜底
DEFAULT_PROFILES: dict[str, dict[str, Any]] = {
    "mainline_core_three": {
        "label": "主线核心三招",
        "enabled_strategies": [
            "anomaly_second_wave",
            "first_board_to_second",
        ],
        "selection": {
            "allowed_tiers": ["主线", "确认", "启动", "观察", "退潮", "轮动"],
            "include_gem_star": False,
            "top_n": 5,
            "weak_top_n": 2,
            "min_score": 45,
            "allow_weak_trade": True,
            "buy_on_divergence": True,
            "strict_mainline": True,
            "strict_setups": True,
            "allowed_setup_families": ["龙头二波", "首板打板", "一进二"],
            "recent_theme_max_days": 10,
            "small_mainline_only": False,
        },
        "calibration": {
            "enabled": True,
            "max_param_change": 0.10,
            "height_break_aggression": 1.10,
            "promotion_break_extra": 1.05,
            "anomaly_break_extra": 1.10,
            "weak_contraction": 0.90,
        },
    },
    "short_term_limitup": {
        "label": "短线连板",
        "enabled_strategies": [
            "dragon_capture",
            "second_wave",
            "anomaly_second_wave",
            "first_board_to_second",
            "high_low_switch",
            "catch_up",
            "mainline_swing",
            "front_row_limit_up",
        ],
        "selection": {
            "allowed_tiers": ["主线", "确认", "启动"],
            "include_gem_star": False,
            "top_n": 10,
            "weak_top_n": 3,
            "min_score": 45,
            "allow_weak_trade": True,
            "buy_on_divergence": True,
            "small_mainline_only": False,
        },
        "calibration": {
            "enabled": True,
            "max_param_change": 0.10,
            "height_break_aggression": 1.10,
            "promotion_break_extra": 1.05,
            "anomaly_break_extra": 1.10,
            "weak_contraction": 0.90,
        },
    },
}

# strategies 中不是选股子策略的控制项，不参与 enabled 开关
PROFILE_META_KEYS = ("daily_selection", "resonance")


def _merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = deepcopy(value)
    return out


def _profiles(cfg: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    """合并内置默认与配置中的 strategy_profiles。"""
    merged = deepcopy(DEFAULT_PROFILES)
    custom = (cfg or {}).get("strategy_profiles") or {}
    if isinstance(custom, dict):
        for name, profile in custom.items():
            if not isinstance(profile, dict):
                continue
            merged[str(name)] = _merge(merged.get(str(name), {}), profile)
    return merged


def resolve_strategy_profile(
    cfg: dict[str, Any] | None, name: str | None = None
) -> tuple[str, dict[str, Any]]:
    """返回 (策略名, 策略档案)；未指定或不存在时回退默认 mainline_core_three。"""
    profiles = _profiles(cfg)
    requested = str(name or "").strip()
    chosen = requested if requested in profiles else DEFAULT_PROFILE
    if chosen not in profiles:
        chosen = next(iter(profiles), DEFAULT_PROFILE)
    return chosen, deepcopy(profiles.get(chosen) or {})


def list_profiles(cfg: dict[str, Any] | None) -> list[dict[str, Any]]:
    """列出可选策略档案，供回测页策略选择器与状态接口使用。

    附带 enabled_strategies，前端可据此同步子策略勾选，避免请求里的
    strategy flags 与策略档案口径不一致。
    """
    return [
        {
            "name": str(name),
            "label": str((profile or {}).get("label") or name),
            "enabled_strategies": [
                str(item) for item in ((profile or {}).get("enabled_strategies") or [])
            ],
        }
        for name, profile in _profiles(cfg).items()
    ]


def apply_strategy_profile(cfg: dict[str, Any], name: str | None = None) -> dict[str, Any]:
    """把策略档案写入配置副本：启用子策略、合并选股条件、写入校准参数。"""
    out = deepcopy(cfg or {})
    profile_name, profile = resolve_strategy_profile(out, name)
    strategies = out.setdefault("strategies", {})
    enabled = [str(item) for item in (profile.get("enabled_strategies") or [])]
    enabled_set = set(enabled)
    for strategy in enabled:
        strategies.setdefault(strategy, {})["enabled"] = True
    # 未列入档案的子策略显式关闭，保证策略口径可复现；控制项不受影响
    for key, value in list(strategies.items()):
        if key in PROFILE_META_KEYS or not isinstance(value, dict):
            continue
        if key not in enabled_set:
            value["enabled"] = False

    selection = profile.get("selection") or {}
    if selection:
        strategies.setdefault("daily_selection", {}).update(deepcopy(selection))
    calibration = profile.get("calibration") or {}
    if calibration:
        out["strategy_calibration"] = deepcopy(calibration)
        strategies.setdefault("daily_selection", {})["calibration"] = deepcopy(calibration)

    out["strategy_profile"] = profile_name
    out["strategy_profile_label"] = str(profile.get("label") or profile_name)
    return out
