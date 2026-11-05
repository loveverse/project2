"""概念题材日度聚合、主题材选择与概念/行业合并优先级测试。"""

from __future__ import annotations

import pandas as pd
import pytest

from qd.config import load_config
from qd.features.ladder import compute_concept_theme_daily
from qd.sync.feature_build import (
    attach_theme_primary,
    build_features,
    combine_theme_daily,
)
from tests.conftest import basic_frame, make_bar

MEMBERSHIP_COLS = ["code", "theme_code", "theme_name", "source", "is_primary", "quality"]

DATES = ["2024-01-02", "2024-01-03", "2024-01-04"]
BK1 = "BK0490"
BK2 = "BK0800"
BK_BROKEN = "BK0990"


def _membership() -> pd.DataFrame:
    rows = [
        # 600001 同时属于两个概念板块，用于验证多标签重复计数
        ("600001", BK1, "机器人概念"),
        ("600001", BK2, "人工智能"),
        ("600002", BK1, "机器人概念"),
        ("600003", BK1, "机器人概念"),
        ("600005", BK1, "机器人概念"),
        ("600006", BK1, "机器人概念"),
        ("600004", BK2, "人工智能"),
        ("600099", BK2, "人工智能"),
        ("600098", BK_BROKEN, "破板概念"),
    ]
    return pd.DataFrame(
        [
            {
                "code": code, "theme_code": theme_code, "theme_name": theme_name,
                "source": "eastmoney", "is_primary": code == "600001" and theme_code == BK2,
                "quality": "snapshot",
            }
            for code, theme_code, theme_name in rows
        ],
        columns=MEMBERSHIP_COLS,
    )


def _row(
    date: str,
    code: str,
    *,
    boards: int = 1,
    zt: bool = True,
    broken: bool = False,
    pct: float = 10.0,
    amount: float = 1e8,
    seal: float | None = 1e7,
) -> dict:
    return {
        "date": date,
        "code": code,
        "name": code,
        "industry": "通用设备",
        "theme": "通用设备",
        "theme_source": "map",
        "boards": boards,
        "is_zt": zt,
        "is_broken": broken,
        "pct_chg": pct if zt else -3.0,
        "amount": amount,
        "official_seal_amount": seal,
        "seal_quality": 0.8 if zt else 0.0,
    }


def _features() -> pd.DataFrame:
    rows = []
    for date in DATES:
        # 五个 BK1 成员连续涨停；600006 第二日升二板
        for code, seal, pct in (
            ("600001", 5e7, 10.0),
            ("600002", 4e7, 9.9),
            ("600003", 3e7, 9.8),
            ("600005", 2e7, 9.6),
            ("600006", 1e7, 9.5),
            ("600004", 2e7, 9.7),
        ):
            boards = 2 if code == "600006" and date == DATES[1] else 1
            zt = date != DATES[2]
            rows.append(_row(date, code, boards=boards, zt=zt, pct=pct, seal=seal))
        if date == DATES[0]:
            # 无历史、仅炸板 → leader_state=炸板
            rows.append(_row(date, "600098", zt=False, broken=True, pct=-4.0, seal=None))
        else:
            rows.append(_row(date, "600099", zt=False, broken=True, pct=-2.0, seal=None))
    return pd.DataFrame(rows)


def _by_theme(out: pd.DataFrame, date: str) -> dict[str, pd.Series]:
    day = out[out["date"] == date]
    return {str(row["theme_code"]): row for _, row in day.iterrows()}


def test_concept_aggregation_counts_multi_label_and_leader():
    out = compute_concept_theme_daily(_features(), _membership())
    assert len(out) > 0
    assert set(out["theme_source"]) == {"concept"}
    assert set(out["quality"]) == {"current_approx"}

    day1 = _by_theme(out, DATES[0])
    robot = day1[BK1]
    ai = day1[BK2]

    # 多标签口径：600001 同时计入机器人与人工智能
    assert int(robot["zt_count"]) == 5
    assert int(ai["zt_count"]) == 2
    market_zt = 6  # 当日 600001~600006 共 6 只涨停
    assert int(out[out["date"] == DATES[0]]["zt_count"].sum()) == market_zt + 1

    assert robot["theme_name"] == "机器人概念"
    assert robot["theme"] == f"机器人概念#{BK1}"
    assert robot["leader_code"] == "600001"  # 同板位时封单额最高
    assert int(robot["leader_boards"]) == 1
    assert int(robot["assist_count"]) == 4
    assert int(robot["catch_up_count"]) == 4
    assert robot["assist_avg_ret"] == pytest.approx(9.7)
    assert float(robot["theme_amount"]) == 5e8
    assert int(robot["breadth_up"]) == 5
    assert int(robot["breadth_down"]) == 0
    assert ai["leader_code"] == "600001"


def test_concept_active_codes_filter():
    out = compute_concept_theme_daily(_features(), _membership(), active_codes={BK2})
    assert set(out["theme_code"]) == {BK2}
    assert set(out["date"]) == set(DATES)


def test_theme_state_streaks_and_leader_state():
    out = compute_concept_theme_daily(_features(), _membership())
    day1, day2, day3 = (_by_theme(out, date) for date in DATES)

    assert day1[BK1]["theme_state"] == "首板潮"
    assert int(day1[BK1]["theme_days"]) == 1
    assert day2[BK1]["theme_state"] == "小主线"
    assert int(day2[BK1]["theme_days"]) == 2
    assert day2[BK1]["leader_code"] == "600006"
    assert int(day2[BK1]["leader_boards"]) == 2

    # 涨停归零：昨日仍有 5 家 → 退潮、断板
    assert day3[BK1]["theme_state"] == "退潮"
    assert day3[BK1]["leader_state"] == "断板"
    assert int(day3[BK1]["catch_up_count"]) == 0
    assert int(day3[BK1]["theme_days"]) == 0

    # 无历史且当日仅炸板 → 炸板
    assert day1[BK_BROKEN]["leader_state"] == "炸板"
    assert int(day1[BK_BROKEN]["catch_up_count"]) == 0


def test_combine_prefers_concept_on_same_name():
    concept = pd.DataFrame(
        [
            {"date": DATES[0], "theme": "机器人", "theme_code": BK1,
             "theme_source": "concept", "quality": "current_approx", "zt_count": 5},
        ]
    )
    industry = pd.DataFrame(
        [
            {"date": DATES[0], "theme": "机器人", "theme_code": "IND_机器人",
             "theme_source": "industry", "quality": "industry", "zt_count": 3},
            {"date": DATES[1], "theme": "机器人", "theme_code": "IND_机器人",
             "theme_source": "industry", "quality": "industry", "zt_count": 1},
        ]
    )
    out = combine_theme_daily(concept, industry)
    assert len(out) == 2  # 同一天同名只保留概念行，次日保留行业行
    first = out[out["date"] == DATES[0]].iloc[0]
    assert first["theme_source"] == "concept"
    assert first["theme_code"] == BK1
    assert int(first["zt_count"]) == 5


def test_attach_theme_primary_concept_first_and_industry_fallback():
    features = pd.DataFrame(
        [
            {"date": DATES[0], "code": "600001", "theme": "通用设备", "industry": "通用设备"},
            {"date": DATES[0], "code": "600002", "theme": "半导体", "industry": "半导体"},
        ]
    )
    membership = pd.DataFrame(
        [
            {"code": "600001", "theme_code": BK2, "theme_name": "人工智能",
             "source": "eastmoney", "is_primary": True, "quality": "snapshot"},
            {"code": "600001", "theme_code": "", "theme_name": "通用设备",
             "source": "industry", "is_primary": False, "quality": "industry"},
        ],
        columns=MEMBERSHIP_COLS,
    )
    out = attach_theme_primary(features, membership)
    names = dict(zip(out["code"], out["theme_primary"]))
    assert names["600001"] == "人工智能"
    assert names["600002"] == "半导体"  # 无概念归属 → 行业兜底


def _seed_industry_only(db) -> None:
    dates = pd.date_range("2024-01-02", periods=3, freq="B").strftime("%Y-%m-%d").tolist()
    rows = []
    pre = 10.0
    for i, date in enumerate(dates):
        close = round(pre * 1.1, 2)
        rows.append(make_bar(date, "600000", "A", pre, close))
        pre = close
        rows.append(make_bar(date, "600001", "B", 10.0, 10.5 if i == 0 else 10.2))
    bars = pd.DataFrame(rows)
    basic = basic_frame({"600000": ("A", "半导体"), "600001": ("B", "半导体")})
    db.upsert(
        "daily_bars",
        bars,
        [
            "code", "date", "open", "high", "low", "close", "preclose", "volume", "amount",
            "turnover", "pct_chg", "is_st", "trade_status", "source",
        ],
    )
    db.upsert(
        "stock_basic", basic,
        ["code", "name", "board", "industry", "list_date", "out_date", "is_st", "source"],
    )
    db.upsert("trade_calendar", pd.DataFrame({"date": dates}), ["date"])
    idx = pd.DataFrame(
        [
            {
                "code": "sh000001", "date": date, "open": 3000, "high": 3010, "low": 2990,
                "close": 3000 + i, "preclose": 3000, "amount": 1e10, "pct_chg": 0.1,
            }
            for i, date in enumerate(dates)
        ]
    )
    db.upsert(
        "index_bars", idx,
        ["code", "date", "open", "high", "low", "close", "preclose", "amount", "pct_chg"],
    )


def test_build_features_without_concept_membership(tmp_db):
    _seed_industry_only(tmp_db)
    cfg = load_config()
    counts = build_features(tmp_db, cfg, start="2024-01-01", end="2024-01-05")
    assert counts["theme_daily"] > 0

    themes = tmp_db.query("SELECT DISTINCT theme_source, quality FROM theme_daily")
    assert themes["theme_source"].tolist() == ["industry"]
    assert themes["quality"].tolist() == ["industry"]

    features = tmp_db.query(
        "SELECT code, theme, theme_primary FROM stock_daily_features WHERE date = '2024-01-02'"
    )
    assert features["theme_primary"].notna().all()
    assert dict(zip(features["code"], features["theme_primary"]))["600000"] == "半导体"

    market = tmp_db.query("SELECT concept_regime FROM market_daily ORDER BY date")
    assert market["concept_regime"].tolist() == ["混沌", "混沌", "混沌"]
