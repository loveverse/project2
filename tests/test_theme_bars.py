"""板块指数 K 线测试：官方指数路径、等权合成路径、空数据降级与阶段标注。"""

from __future__ import annotations

import json

import pandas as pd
import pytest

from qd.features.theme_bars import build_theme_bars
from qd.features.theme_cluster import build_theme_tree, theme_cycle

STRENGTH_COLS = ["date", "theme_id", "theme_name", "evidence_json"]
INDEX_COLS = [
    "theme_code", "date", "open", "high", "low", "close",
    "pct_chg", "amount", "source", "quality",
]
MEMBERSHIP_COLS = ["code", "theme_code", "theme_name", "source", "is_primary"]

FEATURE_COLS = [
    "date", "code", "name", "industry", "close", "preclose", "pct_chg", "amount",
    "boards", "is_zt", "is_broken", "is_one_word", "is_dt", "zt_5d", "zt_10d",
    "seal_quality",
]
REASON_COLS = [
    "date", "code", "name", "reason_raw", "primary_theme_name", "float_market_cap",
    "first_seal_time", "seal_amount", "boards",
]
BAR_COLS = [
    "date", "code", "open", "high", "low", "close", "preclose",
    "volume", "amount",
]


def _seed_calendar(db, dates: list[str]) -> None:
    db.upsert("trade_calendar", pd.DataFrame([{"date": day} for day in dates]), ["date"])


def _seed_membership(db, pairs: list[tuple[str, str, str]]) -> None:
    db.upsert(
        "stock_theme_membership",
        pd.DataFrame([
            {
                "code": code, "theme_code": theme_code, "theme_name": theme_name,
                "source": "eastmoney", "is_primary": True,
            }
            for code, theme_code, theme_name in pairs
        ]),
        MEMBERSHIP_COLS,
    )


def test_official_index_normalized_to_100(tmp_db):
    dates = ["2026-10-16", "2026-10-19", "2026-10-20"]
    _seed_calendar(tmp_db, dates)
    tmp_db.upsert(
        "theme_strength_daily",
        pd.DataFrame([{
            "date": dates[-1], "theme_id": "R_ROBOT", "theme_name": "机器人",
            "evidence_json": json.dumps({"index_code": "BK9999"}),
        }]),
        STRENGTH_COLS,
    )
    tmp_db.upsert(
        "theme_index_daily",
        pd.DataFrame([
            {
                "theme_code": "BK9999", "date": dates[0], "open": 1000.0,
                "high": 1010.0, "low": 990.0, "close": 1005.0,
                "pct_chg": 0.5, "amount": 1e9, "source": "eastmoney", "quality": "ok",
            },
            {
                "theme_code": "BK9999", "date": dates[1], "open": 1005.0,
                "high": 1030.0, "low": 1000.0, "close": 1020.0,
                "pct_chg": 1.49, "amount": 1.1e9, "source": "eastmoney", "quality": "ok",
            },
            {
                "theme_code": "BK9999", "date": dates[2], "open": 1020.0,
                "high": 1040.0, "low": 1010.0, "close": 1035.0,
                "pct_chg": 1.47, "amount": 1.2e9, "source": "eastmoney", "quality": "ok",
            },
        ]),
        INDEX_COLS,
    )
    _seed_membership(tmp_db, [("600001", "BK9999", "机器人概念")])

    result = build_theme_bars(tmp_db, "机器人", start=dates[0], end=dates[-1])

    assert result["available"] is True
    assert result["source"] == "official"
    assert result["base"] == 100
    assert result["base_date"] == dates[0]
    assert len(result["rows"]) == 3
    assert result["rows"][0]["close"] == pytest.approx(100.0)
    assert result["rows"][1]["open"] == pytest.approx(100.0)
    assert result["cycle"]["cycle_start"] == ""
    assert set(result) >= {"theme", "stages", "warnings"}


def test_equal_weight_index_from_members(tmp_db):
    dates = ["2026-10-16", "2026-10-19", "2026-10-20"]
    _seed_calendar(tmp_db, dates)
    _seed_membership(tmp_db, [
        ("600001", "BK1090", "机器人概念"),
        ("600002", "BK1090", "机器人概念"),
        ("600003", "BK1090", "机器人概念"),
    ])
    bars = [
        # code, date, open, high, low, close, preclose, amount
        ("600001", dates[0], 10.2, 10.5, 10.1, 10.4, 10.0, 1.0e8),
        ("600001", dates[1], 10.5, 10.9, 10.4, 10.8, 10.4, 1.2e8),
        ("600001", dates[2], 10.9, 11.2, 10.7, 11.0, 10.8, 1.1e8),
        ("600002", dates[0], 20.2, 20.8, 20.0, 20.6, 20.0, 2.0e8),
        ("600002", dates[1], 20.7, 21.0, 20.5, 20.9, 20.6, 2.1e8),
        ("600002", dates[2], 21.0, 21.5, 20.8, 21.2, 20.9, 2.2e8),
        ("600003", dates[0], 30.1, 30.5, 29.9, 30.3, 30.0, 3.0e8),
        ("600003", dates[1], 30.4, 30.8, 30.2, 30.6, 30.3, 3.1e8),
        ("600003", dates[2], 30.7, 31.2, 30.5, 31.0, 30.6, 3.2e8),
    ]
    tmp_db.upsert(
        "daily_bars",
        pd.DataFrame([
            {
                "date": date, "code": code, "open": open_, "high": high,
                "low": low, "close": close, "preclose": preclose,
                "volume": 1e6, "amount": amount,
            }
            for code, date, open_, high, low, close, preclose, amount in bars
        ]),
        BAR_COLS,
    )
    tmp_db.upsert(
        "stock_daily_features",
        pd.DataFrame([
            {"date": dates[-1], "code": "600001", "amount": 1.1e8},
            {"date": dates[-1], "code": "600002", "amount": 2.2e8},
            {"date": dates[-1], "code": "600003", "amount": 3.2e8},
        ]),
        ["date", "code", "amount"],
    )

    result = build_theme_bars(tmp_db, "机器人", start=dates[0], end=dates[-1])

    assert result["available"] is True
    assert result["source"] == "equal_weight"
    assert result["base_date"] == dates[0]
    assert len(result["rows"]) == 3
    first = result["rows"][0]
    assert first["close"] == pytest.approx(100.0, abs=5.0)
    open_high_low_close = {
        (row["open"], row["high"], row["low"], row["close"]) for row in result["rows"]
    }
    assert len(open_high_low_close) > 1
    assert result["rows"][2]["amount"] == pytest.approx(3.2e8 + 2.2e8 + 1.1e8)
    assert result["rows"][0]["amount"] == pytest.approx(6.0e8)


def test_no_members_returns_unavailable(tmp_db):
    result = build_theme_bars(tmp_db, "机器人", start="2026-10-01", end="2026-10-02")

    assert result["available"] is False
    assert result["rows"] == []
    assert result["warnings"]
    assert result["theme"] == "机器人"


def _seed_cycle(db, days: list[tuple[str, list[str]]]) -> None:
    features, reasons = [], []
    for date, codes in days:
        for code in codes:
            features.append({
                "date": date, "code": code, "name": code, "industry": "机器人",
                "close": 11.0, "preclose": 10.0,
                "pct_chg": 10.0, "amount": 1e8, "boards": 1,
                "is_zt": True, "is_broken": False, "is_one_word": False,
                "is_dt": False, "zt_5d": 1, "zt_10d": 1, "seal_quality": 0.8,
            })
            reasons.append({
                "date": date, "code": code, "name": code,
                "reason_raw": "机器人", "primary_theme_name": "机器人",
                "float_market_cap": 5e9, "first_seal_time": "09:35:00",
                "seal_amount": 1e7, "boards": 1,
            })
    db.upsert("stock_daily_features", pd.DataFrame(features), FEATURE_COLS)
    db.upsert("stock_limit_reason", pd.DataFrame(reasons), REASON_COLS)


def test_stages_match_theme_cycle(tmp_db):
    days = [
        ("2026-10-12", ["600001", "600002", "600003"]),
        ("2026-10-13", ["600001", "600002", "600003"]),
        ("2026-10-14", ["600001", "600002", "600003"]),
    ]
    _seed_calendar(tmp_db, [date for date, _ in days])
    _seed_cycle(tmp_db, days)

    result = build_theme_bars(tmp_db, "机器人", start=days[0][0], end=days[-1][0])
    cycle = theme_cycle(tmp_db, "机器人", days[-1][0], category="机器人")

    assert result["stages"] == cycle["cycle_stages"]
    assert len(result["stages"]) >= 1
    assert result["cycle"]["cycle_start"] == "2026-10-12"
    assert result["cycle"]["launch_leader"]["code"] == "600001"


def _seed_tree_day(db, date: str, themes: dict[str, int]) -> None:
    features, reasons = [], []
    index = 0
    for theme, count in themes.items():
        for _ in range(count):
            code = f"60{index:04d}"
            features.append({
                "date": date, "code": code, "name": code, "industry": theme,
                "boards": 1, "pct_chg": 10.0, "amount": 1e8,
                "is_zt": True, "is_broken": False, "is_one_word": False,
                "zt_5d": 1, "zt_10d": 1, "seal_quality": 0.8,
            })
            reasons.append({
                "date": date, "code": code, "name": code, "reason_raw": theme,
                "primary_theme_name": theme, "float_market_cap": 5e9,
                "first_seal_time": "09:45:00", "seal_amount": 1e7, "boards": 1,
            })
            index += 1
    db.upsert(
        "stock_daily_features",
        pd.DataFrame(features),
        [
            "date", "code", "name", "industry", "boards", "pct_chg", "amount",
            "is_zt", "is_broken", "is_one_word", "zt_5d", "zt_10d", "seal_quality",
        ],
    )
    db.upsert("stock_limit_reason", pd.DataFrame(reasons), REASON_COLS)


def test_theme_tree_node_has_index_flag(tmp_db):
    _seed_tree_day(tmp_db, "2026-11-04", {"机器人": 2, "固态电池": 1, "PCB": 1})
    tree = build_theme_tree(tmp_db, "2026-11-04")
    nodes = {node["theme"]: node for node in tree["nodes"]}
    assert nodes["机器人"]["has_index"] is True
    assert nodes["其他概念"]["has_index"] is True

    _seed_tree_day(tmp_db, "2026-11-05", {"机器人": 2, "固态电池": 1})
    tree = build_theme_tree(tmp_db, "2026-11-05")
    nodes = {node["theme"]: node for node in tree["nodes"]}
    assert nodes["机器人"]["has_index"] is True
    assert nodes["其他概念"]["has_index"] is False
