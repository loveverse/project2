"""配置加载：settings.yaml + risk.yaml + learn.yaml + strategies.yaml + theme_map.yaml。"""

from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]

DEFAULT_CONFIG: dict[str, Any] = {
    "app": {
        "timezone": "Asia/Shanghai",
        "db_path": "data/qd.duckdb",
        "cache_dir": "data/cache",
        "reports_dir": "data/reports",
        "portfolio_dir": "data/portfolio",
    },
    "universe": {
        "include_boards": ["sh", "sz", "cy", "kc"],
        "exclude_st": True,
        "exclude_delisted": True,
        "exclude_bj": True,
        "min_list_days": 20,
    },
    "backtest": {
        "start": "2023-01-01",
        "end": "latest",
        "capital": 100000,
        "max_positions": 4,
        "max_per_theme": 2,
        "slippage_bps": 10,
        "commission": 0.00025,
        "stamp_duty": 0.0005,
        "transfer_fee": 0.00001,
        "auction_mode": "archive_first",
        "adaptive": False,
    },
    "risk": {
        "max_drawdown": 0.25,
        "soft_drawdown": 0.18,
        "risk_per_trade": 0.02,
        "max_gross_exposure": 0.95,
        "max_single_position": 0.30,
        "max_theme_exposure": 0.50,
        "max_positions": 4,
        "liquidity_ratio": 0.05,
        "entry_stop": 0.0,
        "stage_position_cap": {
            "冰点": 0.10,
            "修复": 0.30,
            "启动": 0.50,
            "发酵": 0.70,
            "高潮": 0.40,
            "分歧": 0.20,
            "退潮": 0.00,
            "混沌": 0.20,
        },
        "brakes": [
            {"drawdown": 0.10, "exposure_mult": 0.80, "score_min": 75},
            {"drawdown": 0.15, "exposure_mult": 0.50, "score_min": 80, "no_add": True},
            {"drawdown": 0.20, "exposure_mult": 0.25, "score_min": 85, "reduce_only": True},
            {"drawdown": 0.25, "exposure_mult": 0.00, "score_min": 100, "pause_new": True},
        ],
        "daily_loss_halt": 0.04,
        "consecutive_loss_halve": 3,
        "consecutive_loss_pause": {"count": 5, "days": 2},
        "exits": {
            "trail_cost_at": 0.05,
            "trail_lock_at": 0.10,
            "trail_lock_gain": 0.04,
            "trail_track_at": 0.15,
            "trail_track_drawdown": 0.05,
            "take_profit_1": 0.06,
            "take_profit_1_ratio": 0.50,
            "take_profit_2": 0.10,
        },
    },
    "strategies": {
        "dragon_capture": {"enabled": True, "score_min": 60, "top_n": 5, "stop": -0.05, "target": 0.10, "max_hold": 5},
        "second_wave": {"enabled": True, "score_min": 60, "top_n": 5, "stop": -0.06, "target": 0.12, "max_hold": 8},
        "high_low_switch": {"enabled": True, "score_min": 60, "top_n": 5, "stop": -0.05, "target": 0.08, "max_hold": 3},
        "catch_up": {"enabled": False, "score_min": 60, "top_n": 5, "stop": -0.04, "target": 0.08, "max_hold": 4},
        "resonance": {
            "enabled": True,
            "index_ret_min": 0.8,
            "stage_index_ret_min": {"修复": 1.0},
            "min_theme_zt": 8,
            "min_theme_board": 0,
            "require_20cm": False,
            "max_ret5": 0.40,
            "amplitude_10d_max": 0.09,
            "amplitude_size_mult": 0.5,
        },
    },
    "auction": {
        "capture_times": ["09:20", "09:23", "09:25", "09:26"],
        "max_candidates": 30,
        "strong_pct_min": 0.03,
        "strong_pct_max_10pct_board": 0.07,
        "strong_pct_max_20pct_board": 0.12,
        "strong_amount_ratio_min": 0.03,
        "path_drawdown_max": 0.02,
        "theme_strength_min": 40.0,
    },
    "learn": {
        "regime": {
            "short_window": 20,
            "long_window": 60,
            "ewma_halflife": [10, 20],
            "height_ratio_threshold": [0.85, 1.15],
        },
        "guardrails": {
            "min_trades": 10,
            "min_days": 20,
            "max_param_change": 0.10,
            "shadow_window": 20,
            "shadow_return_tolerance": 0.01,
            "shadow_drawdown_tolerance": 0.02,
            "rollback_drawdown": 0.15,
            "rollback_10d_return": -0.08,
            "auto_disable_expectancy": -0.02,
            "auto_disable_strategy_drawdown": 0.08,
        },
    },
    "portfolio": {
        "ocr_enabled": False,
        "ocr_min_confidence": 0.85,
        "reconcile_price": "close",
        "require_total_equity": True,
    },
    "schedule": {
        "close_sync": "15:10",
        "auction_capture": "09:15-09:26",
        "finalize_auction": "09:26",
        "daily_stats": "17:00",
        "daily_report": "17:30",
        "weekly_calibrate": "FRI 17:30",
    },
    "themes": {},
}


def _read_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        with path.open("r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}
        return data if isinstance(data, dict) else {}
    except (OSError, yaml.YAMLError):
        return {}


def _merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def load_config(base_dir: str | Path | None = None) -> dict[str, Any]:
    """读取全部配置并合并默认值。环境变量 QD_DB_PATH 可覆盖数据库路径。"""
    root = Path(base_dir) if base_dir else ROOT
    cfg_dir = root / "config"
    merged = copy.deepcopy(DEFAULT_CONFIG)
    for name in ("settings", "risk", "learn", "strategies"):
        merged = _merge(merged, _read_yaml(cfg_dir / f"{name}.yaml"))
    theme_cfg = _read_yaml(cfg_dir / "theme_map.yaml")
    if isinstance(theme_cfg.get("themes"), dict):
        merged["themes"] = theme_cfg["themes"]

    env_db = os.environ.get("QD_DB_PATH")
    if env_db:
        merged["app"]["db_path"] = env_db

    db_path = Path(merged["app"]["db_path"])
    if not db_path.is_absolute():
        merged["app"]["db_path"] = str(root / db_path)
    for key in ("cache_dir", "reports_dir", "portfolio_dir"):
        p = Path(merged["app"][key])
        if not p.is_absolute():
            merged["app"][key] = str(root / p)
    merged["app"]["root"] = str(root)
    return merged
