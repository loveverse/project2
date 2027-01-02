"""配置加载：settings.yaml + risk.yaml + learn.yaml + strategies.yaml + theme_map.yaml。"""

from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
SERVER_DIR = Path(__file__).resolve().parents[1]
CONFIG_DIR = SERVER_DIR / "config"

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
        "daily_selection": {
            "enabled": True,
            "allowed_tiers": ["主线", "确认", "启动", "观察"],
            "include_gem_star": False,
            "top_n": 10,
            "weak_top_n": 3,
            "min_score": 45,
            "allow_weak_trade": True,
            "weak_position_cap": 0.10,
            "weak_single_cap": 0.05,
            "score_weights": {
                "theme": 0.25, "role": 0.25, "board": 0.15,
                "seal": 0.15, "money": 0.10, "momentum": 0.10,
            },
            "strict_mainline": False,
            "recent_theme_max_days": 10,
            # 三类镜头白名单：只做龙头二波 / 首板打板 / 一进二
            "strict_setups": False,
            "allowed_setup_families": ["龙头二波", "首板打板", "一进二"],
            "first_board_seal": {
                "min_amount": 50000000,
                "max_ret5": 0.30,
                "ma10_tolerance": 0.97,
                "min_support": 50,
            },
            "one_to_two": {
                "min_seal_ratio": 0.005,
                "latest_seal": "10:30",
                "max_float_cap": 10000000000,
                "max_float_cap_20cm": 15000000000,
            },
        },
        "mainline_cycle": {
            "window_days": 10,
            "weights": {
                "day_height": 0.30, "day_breadth": 0.30, "window_height": 0.15,
                "window_breadth": 0.15, "persistence": 0.10,
            },
            "umbrella_parents": ["科技", "高端制造", "消费", "新能源"],
            "min_breadth_zt": 3,
            "min_breadth_zt3": 8,
            "second_ratio": 0.85,
            "min_score": 40,
            "end_days": 5,
            "switch_days": 3,
            "switch_ratio": 1.20,
            "subtheme_top_k": 2,
        },
        # 绕异动二波双闸门：前一只绕异动票反馈 + 全场情绪周期
        "emotion_gate": {
            "enabled": True,
            "anomaly_feedback_min": -0.02,
            "height_window": 20,
            "promotion_window": 5,
            "weak_stages": ["冰点", "退潮"],
            "strong_min_conditions": 2,
        },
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
    # 策略注册表：无 strategies.yaml 时仍可使用默认主线核心三招策略
    "strategy_profiles": {
        "mainline_core_three": {
            "label": "主线核心三招",
            "enabled_strategies": ["anomaly_second_wave", "first_board_to_second"],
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
                "dragon_capture", "second_wave", "anomaly_second_wave", "first_board_to_second",
                "high_low_switch", "catch_up", "mainline_swing", "front_row_limit_up",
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
    "trading": {
        "initial_cash": 100000,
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
        # 盘中实时：交易时段每 N 分钟抓取，收盘定稿与收盘完整性校验
        "intraday_interval_minutes": 3,
        "intraday_full_times": ["10:00", "11:00", "13:30", "14:30"],
        "intraday_close": "15:00",
        "close_verify": "15:40",
        # 0 = 不清理；全市场分时归档需长期保留供回测
        "minute_retention_days": 0,
        "minute_archive": "15:50",
        "minute_archive_interval": 0.2,
    },
    "themes": {},
    "concept": {
        "enabled": True,
        "history_start": "2023-01-01",
        "max_boards": 0,
        "request_interval": 0.2,
        "retries": 3,
        "cache_dir": "data/cache/concept_boards",
        "min_members": 8,
        "max_members": 1000,
        "exclude_keywords": [
            # 指数/宽基/资金属性
            "融资融券", "深股通", "沪股通", "机构", "基金", "私募", "外资", "QFII",
            "社保", "保险", "券商", "信托", "MSCI", "富时", "标普", "标准普尔",
            "中证", "上证", "深成", "深证", "创业板", "科创", "HS300", "沪深300",
            "AH股", "AH", "B股", "H股", "红筹", "中概",
            # 盘口/情绪池/事件
            "昨日", "今日", "最近", "热股", "东方财富", "人气", "题材股", "多板", "首板",
            "连板", "涨停", "跌停", "高振幅", "低振幅", "换手", "量能",
            "新高", "新低", "百日", "年内", "历史", "活跃股", "热门股", "强势股", "弱势股",
            "调研", "连涨", "连跌", "成份", "成分", "标的", "样本",
            "连续亏损", "亏损", "扭亏", "预增", "预亏", "预减", "业绩", "中报",
            "年报", "季报", "高送转", "分红", "股息",
            # 风格/事件/资金动作
            "次新股", "次新", "新股", "转债", "ST", "举牌", "重仓", "增仓",
            "减仓", "加仓", "增持", "减持", "回购", "定增", "增发", "股权",
            "破发", "破净", "破增发", "超跌", "小盘", "中盘", "大盘", "微盘",
            "低价", "高价", "百元", "市盈率", "市净率", "贬值受益", "外资背景",
            "创投", "参股", "激励",
        ],
    },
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
    # 数据根为 server/（config、data 都在其下）；app.root 仍指向仓库根，用于定位 admin/dist
    root = Path(base_dir) if base_dir else SERVER_DIR
    cfg_dir = root / "config"
    merged = copy.deepcopy(DEFAULT_CONFIG)
    for name in ("settings", "risk", "learn", "strategies"):
        merged = _merge(merged, _read_yaml(cfg_dir / f"{name}.yaml"))
    theme_cfg = _read_yaml(cfg_dir / "theme_map.yaml")
    if isinstance(theme_cfg.get("themes"), dict):
        merged["themes"] = theme_cfg["themes"]

    # 本机开关不随代码分发。切换数据库或远端后必须重新显式开启。
    local_git = {}
    if not base_dir and not any(os.getenv(key) for key in ("QD_DB_PATH", "QD_MARKET_REPO", "QD_MARKET_STORE")):
        local_git = _read_yaml(ROOT / ".dev" / "market-sync.yaml")
    merged["market_git"] = {
        "enabled": os.getenv("QD_MARKET_SYNC", "1" if local_git.get("enabled") is True else "0") == "1",
        "store": os.getenv("QD_MARKET_STORE"),
        "repo": os.getenv("QD_MARKET_REPO", ""),
        "authorized": os.getenv("QD_MARKET_AUTHORIZED") == "1",
        "five": os.getenv("QD_MARKET_FIVE", "1" if local_git.get("five") is True else "0") == "1",
        "five_authorized": os.getenv("QD_MARKET_FIVE_AUTHORIZED") == "1",
    }
    env_db = os.environ.get("QD_DB_PATH")
    if env_db:
        merged["app"]["db_path"] = env_db

    five_root = os.environ.get("QD_FIVE_ROOT") or merged["app"].get("five_root")
    if five_root:
        merged["app"]["five_root"] = str(root / Path(five_root).expanduser())
    db_path = Path(merged["app"]["db_path"])
    if not db_path.is_absolute():
        merged["app"]["db_path"] = str(root / db_path)
    for key in ("cache_dir", "reports_dir", "portfolio_dir"):
        p = Path(merged["app"][key])
        if not p.is_absolute():
            merged["app"][key] = str(root / p)
    concept = merged.get("concept")
    if isinstance(concept, dict) and concept.get("cache_dir"):
        p = Path(concept["cache_dir"])
        if not p.is_absolute():
            concept["cache_dir"] = str(root / p)
    merged["app"]["root"] = str(Path(base_dir) if base_dir else ROOT)
    return merged
