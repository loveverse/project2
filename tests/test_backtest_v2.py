"""回测 v2 题材口径与主线命中率指标（临时 DuckDB，不联网）。"""

from __future__ import annotations

import json

import pandas as pd

from qd.backtest.data import MarketData
from qd.backtest.metrics import compute_metrics
from qd.config import load_config

DATES = ["2024-03-01", "2024-03-04", "2024-03-05"]
CODE = "600000"
THEME_ID = "T_算力"
THEME_NAME = "算力"
OLD_THEME = "半导体"

FEATURE_COLS = [
    "date", "code", "name", "close", "open", "high", "low", "preclose", "pct_chg",
    "amount", "turnover", "boards", "is_zt", "is_dt", "is_broken", "is_one_word",
    "seal_quality", "theme", "industry", "anchor_relation", "anchor_risk", "is_st",
]
MARKET_COLS = ["date", "zt_count", "dt_count", "max_board", "heat", "stage", "raw_stage"]
OLD_THEME_COLS = [
    "date", "theme", "zt_count", "max_board", "leader_code", "leader_boards",
    "heat", "theme_days", "theme_state", "theme_source",
]
STRENGTH_COLS = [
    "date", "theme_id", "theme_name", "zt_count", "max_board", "leader_code",
    "leader_boards", "heat", "persistence", "leader_broken", "divergence_flag",
    "confidence",
]
MEMBERSHIP_COLS = ["date", "code", "theme_id", "theme_name", "membership_type", "role", "confirmed", "confidence"]
ROLE_COLS = ["date", "theme_id", "code", "name", "role", "role_rank", "proxy", "metrics_json"]
MAINLINE_COLS = ["date", "theme_id", "theme_name", "tier", "score", "confidence"]
LIFECYCLE_COLS = [
    "date", "code", "name", "theme_id", "theme_name", "role", "state",
    "stage_days", "money_score", "sector_score", "quadrant",
]
INDEX_COLS = ["code", "date", "close", "preclose", "pct_chg"]

# 每个交易日的 v2 标注：用不同值验证未来行不会渗入 T 日 features
TIERS = {DATES[0]: "主线", DATES[1]: "一日游", DATES[2]: "轮动"}
STATES = {DATES[0]: "确认", DATES[1]: "退潮", DATES[2]: "分歧"}


def _seed_base(db) -> None:
    db.upsert("trade_calendar", pd.DataFrame({"date": DATES}), ["date"])
    bars = []
    for i, date in enumerate(DATES):
        preclose = 20.0
        bars.append(
            {
                "date": date, "code": CODE, "name": "测试股",
                "close": 20.0, "open": 20.0, "high": 20.2, "low": 19.8,
                "preclose": preclose, "pct_chg": 0.0, "amount": 1e8, "turnover": 1.0,
                "boards": 0, "is_zt": False, "is_dt": False, "is_broken": False,
                "is_one_word": False, "seal_quality": 0.0,
                "theme": OLD_THEME, "industry": OLD_THEME,
                "anchor_relation": "none", "anchor_risk": 0.0, "is_st": False,
            }
        )
    db.upsert("stock_daily_features", pd.DataFrame(bars), FEATURE_COLS)
    db.upsert(
        "market_daily",
        pd.DataFrame(
            [{"date": d, "zt_count": 10, "dt_count": 0, "max_board": 3, "heat": 50.0,
              "stage": "启动", "raw_stage": "启动"} for d in DATES]
        ),
        MARKET_COLS,
    )
    db.upsert(
        "index_bars",
        pd.DataFrame(
            [{"code": "sh000001", "date": d, "close": 3000.0, "preclose": 2980.0,
              "pct_chg": 0.5} for d in DATES]
        ),
        INDEX_COLS,
    )


def _seed_old_theme(db) -> None:
    db.upsert(
        "theme_daily",
        pd.DataFrame(
            [{"date": d, "theme": OLD_THEME, "zt_count": 5, "max_board": 2,
              "leader_code": CODE, "leader_boards": 2, "heat": 60.0, "theme_days": 2,
              "theme_state": "发酵", "theme_source": "industry"} for d in DATES]
        ),
        OLD_THEME_COLS,
    )


def _seed_v2(db) -> None:
    db.upsert(
        "theme_strength_daily",
        pd.DataFrame(
            [{"date": d, "theme_id": THEME_ID, "theme_name": THEME_NAME, "zt_count": 5,
              "max_board": 3, "leader_code": CODE, "leader_boards": 3, "heat": 80.0,
              "persistence": 3, "leader_broken": False, "divergence_flag": False,
              "confidence": "exact"} for d in DATES]
        ),
        STRENGTH_COLS,
    )
    db.upsert(
        "theme_membership_daily",
        pd.DataFrame(
            [{"date": d, "code": CODE, "theme_id": THEME_ID, "theme_name": THEME_NAME,
              "membership_type": "core", "role": "前排/空间龙", "confirmed": True,
              "confidence": "exact"} for d in DATES]
        ),
        MEMBERSHIP_COLS,
    )
    db.upsert(
        "theme_role_daily",
        pd.DataFrame(
            [{"date": d, "theme_id": THEME_ID, "code": CODE, "name": "测试股",
              "role": "前排/空间龙", "role_rank": 1, "proxy": False,
              "metrics_json": json.dumps({"quadrant": "真龙头/主升"}, ensure_ascii=False)}
             for d in DATES]
        ),
        ROLE_COLS,
    )
    db.upsert(
        "theme_mainline_daily",
        pd.DataFrame(
            [{"date": d, "theme_id": THEME_ID, "theme_name": THEME_NAME,
              "tier": TIERS[d], "score": 80.0, "confidence": "exact"} for d in DATES]
        ),
        MAINLINE_COLS,
    )
    db.upsert(
        "leader_lifecycle_daily",
        pd.DataFrame(
            [{"date": d, "code": CODE, "name": "测试股", "theme_id": THEME_ID,
              "theme_name": THEME_NAME, "role": "前排/空间龙", "state": STATES[d],
              "stage_days": 2, "money_score": 70.0, "sector_score": 60.0,
              "quadrant": "真龙头/主升"} for d in DATES]
        ),
        LIFECYCLE_COLS,
    )


def _row(md: MarketData, date: str) -> pd.Series:
    return md.features_by_date[date].iloc[0]


def test_default_load_uses_v2_and_enriches_features(tmp_db):
    _seed_base(tmp_db)
    _seed_old_theme(tmp_db)
    _seed_v2(tmp_db)

    md = MarketData.load(tmp_db, DATES[0], DATES[-1], cfg=load_config())

    assert md.v2_active is True
    themes = md.themes_by_date[DATES[0]]
    assert THEME_NAME in themes["theme"].astype(str).tolist()
    assert OLD_THEME not in themes["theme"].astype(str).tolist()

    row = _row(md, DATES[0])
    assert row["theme"] == THEME_NAME          # core 归属覆盖旧行业题材
    assert row["theme_v2_id"] == THEME_ID
    assert row["theme_id"] == THEME_ID
    assert row["theme_tier"] == "主线"
    assert row["role"] == "前排/空间龙"
    assert row["lifecycle_state"] == "确认"
    assert row["quadrant"] == "真龙头/主升"

    ctx = md.context(DATES[0], load_config())
    assert ctx.v2_active
    assert ctx.theme_v2_row(THEME_NAME)
    assert ctx.theme_tier(THEME_NAME) == "主线"


def test_future_v2_rows_do_not_leak_into_t_features(tmp_db):
    _seed_base(tmp_db)
    _seed_old_theme(tmp_db)
    _seed_v2(tmp_db)

    md = MarketData.load(tmp_db, DATES[0], DATES[-1], cfg=load_config())

    assert _row(md, DATES[0])["lifecycle_state"] == "确认"
    assert _row(md, DATES[0])["theme_tier"] == "主线"
    assert _row(md, DATES[1])["lifecycle_state"] == "退潮"
    assert _row(md, DATES[1])["theme_tier"] == "一日游"
    assert _row(md, DATES[2])["lifecycle_state"] == "分歧"


def test_legacy_industry_reads_old_theme_daily(tmp_db):
    _seed_base(tmp_db)
    _seed_old_theme(tmp_db)
    _seed_v2(tmp_db)

    cfg = load_config()
    cfg["backtest"]["legacy_industry"] = True
    md = MarketData.load(tmp_db, DATES[0], DATES[-1], cfg=cfg)

    assert md.v2_active is False
    assert OLD_THEME in md.themes_by_date[DATES[0]]["theme"].astype(str).tolist()
    row = _row(md, DATES[0])
    assert row["theme"] == OLD_THEME
    assert "theme_tier" not in row.index


def test_empty_v2_falls_back_to_old_theme_daily(tmp_db):
    _seed_base(tmp_db)
    _seed_old_theme(tmp_db)

    md = MarketData.load(tmp_db, DATES[0], DATES[-1], cfg=load_config())

    assert md.v2_active is False
    assert OLD_THEME in md.themes_by_date[DATES[0]]["theme"].astype(str).tolist()
    assert _row(md, DATES[0])["theme"] == OLD_THEME
    assert _row(md, DATES[0]).get("theme_tier", "") == ""


def test_compute_metrics_mainline_and_lifecycle():
    equity = pd.DataFrame(
        [
            {"date": DATES[0], "equity": 100000.0, "drawdown": 0.0, "gross_exposure": 0.5},
            {"date": DATES[1], "equity": 101000.0, "drawdown": 0.0, "gross_exposure": 0.5},
        ]
    )
    trades = [
        {"ret": 0.05, "hold_days": 2, "theme_tier": "主线", "lifecycle_state": "确认"},
        {"ret": -0.03, "hold_days": 1, "theme_tier": "一日游", "lifecycle_state": "退潮"},
        {"ret": 0.01, "hold_days": 1, "theme_tier": "一日游", "lifecycle_state": "确认"},
        {"ret": -0.02, "hold_days": 3, "theme_tier": "轮动", "lifecycle_state": "确认"},
    ]
    metrics = compute_metrics(equity, trades, pd.DataFrame(), 100000.0, DATES[0], DATES[1])

    assert metrics["mainline_hit_rate"] == 0.25
    assert metrics["one_day_trades"] == 2
    assert metrics["one_day_misjudgment_rate"] == 0.5
    tier = metrics["theme_tier_distribution"]
    assert tier["主线"]["trades"] == 1
    assert tier["主线"]["win_rate"] == 1.0
    assert tier["一日游"]["trades"] == 2
    assert tier["一日游"]["win_rate"] == 0.5
    assert tier["一日游"]["avg_return"] == -0.01
    life = metrics["lifecycle_attribution"]
    assert life["确认"]["trades"] == 3
    assert life["确认"]["win_rate"] == 0.6667
    assert life["退潮"]["trades"] == 1

    empty = compute_metrics(equity, [], pd.DataFrame(), 100000.0, DATES[0], DATES[1])
    assert empty["mainline_hit_rate"] == 0.0
    assert empty["one_day_trades"] == 0
    assert empty["one_day_misjudgment_rate"] == 0.0
    assert empty["theme_tier_distribution"] == {}
    assert empty["lifecycle_attribution"] == {}

    legacy_trades = [{"ret": 0.01, "hold_days": 1}]
    assert compute_metrics(equity, legacy_trades, pd.DataFrame(), 100000.0)["mainline_hit_rate"] == 0.0


def test_mainline_hit_rate_uses_core_roles_and_confidence_split():
    equity = pd.DataFrame(
        [
            {"date": DATES[0], "equity": 100000.0, "drawdown": 0.0, "gross_exposure": 0.5},
            {"date": DATES[1], "equity": 101000.0, "drawdown": 0.0, "gross_exposure": 0.5},
        ]
    )
    trades = [
        {"ret": 0.05, "hold_days": 2, "theme_tier": "主线",
         "role": "前排/空间龙", "theme_confidence": "exact"},
        {"ret": -0.02, "hold_days": 2, "theme_tier": "轮动",
         "role": "中军/容量核心", "theme_confidence": "low"},
        {"ret": 0.03, "hold_days": 1, "theme_tier": "主线",
         "role": "补涨", "theme_confidence": "exact"},
    ]
    metrics = compute_metrics(equity, trades, pd.DataFrame(), 100000.0, DATES[0], DATES[1])
    assert metrics["mainline_core_trades"] == 2
    assert metrics["mainline_hit_rate"] == 0.5  # 核心票 2 只，1 只落在主线
    assert metrics["confidence_split"]["exact"]["trades"] == 2
    assert metrics["confidence_split"]["low"]["trades"] == 1
