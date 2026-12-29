"""板块等权指数回补测试：累计收益、缺口填补与官方数据保护。"""

from __future__ import annotations

import pandas as pd
import pytest

from qd.sync.theme_index import fill_equal_weight_index, load_theme_index

MEMBERSHIP_COLS = ["code", "theme_code", "theme_name", "source", "is_primary", "quality"]
WRITE_COLS = [
    "theme_code", "date", "open", "high", "low", "close",
    "pct_chg", "amount", "turnover", "source", "quality",
]
DATES = ["2024-01-02", "2024-01-03"]


def _bars() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {"code": "600001", "date": DATES[0], "pct_chg": 10.0, "amount": 1e8},
            {"code": "600002", "date": DATES[0], "pct_chg": 0.0, "amount": 1e8},
            {"code": "600001", "date": DATES[1], "pct_chg": 0.0, "amount": 1e8},
            {"code": "600002", "date": DATES[1], "pct_chg": 10.0, "amount": 1e8},
        ]
    )


def _membership() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {"code": "600001", "theme_code": "BK0490", "theme_name": "机器人概念",
             "source": "eastmoney", "is_primary": False, "quality": "snapshot"},
            {"code": "600002", "theme_code": "BK0490", "theme_name": "机器人概念",
             "source": "eastmoney", "is_primary": False, "quality": "snapshot"},
        ],
        columns=MEMBERSHIP_COLS,
    )


def test_fill_equal_weight_index_cumulative(tmp_db):
    tmp_db.upsert("daily_bars", _bars(), ["code", "date", "pct_chg", "amount"])
    written = fill_equal_weight_index(
        tmp_db, {}, "2024-01-01", "2024-01-31", membership=_membership()
    )
    assert written == 2

    rows = tmp_db.query(
        "SELECT theme_code, date, close, pct_chg, amount, source, quality "
        "FROM theme_index_daily ORDER BY date"
    )
    assert rows["close"].tolist() == pytest.approx([105.0, 110.25])
    assert rows["pct_chg"].tolist() == pytest.approx([5.0, 5.0])
    assert rows["amount"].tolist() == pytest.approx([2e8, 2e8])
    assert rows["source"].tolist() == ["equal_weight", "equal_weight"]
    assert rows["quality"].tolist() == ["derived", "derived"]

    # 幂等：已存在的日期不再重复改写
    assert fill_equal_weight_index(
        tmp_db, {}, "2024-01-01", "2024-01-31", membership=_membership()
    ) == 0
    assert tmp_db.count("theme_index_daily") == 2


def test_fill_equal_weight_index_keeps_official(tmp_db):
    tmp_db.upsert("daily_bars", _bars(), ["code", "date", "pct_chg", "amount"])
    official = pd.DataFrame(
        [{"theme_code": "BK0490", "date": DATES[0], "open": 1.0, "high": 1.0, "low": 1.0,
          "close": 999.0, "pct_chg": 1.0, "amount": 1e8, "turnover": 1.0,
          "source": "eastmoney", "quality": "official"}]
    )
    tmp_db.upsert("theme_index_daily", official, WRITE_COLS)

    written = fill_equal_weight_index(
        tmp_db, {}, "2024-01-01", "2024-01-31", membership=_membership()
    )
    assert written == 1  # 只补缺失的第二天
    kept = tmp_db.query(
        "SELECT close, source, quality FROM theme_index_daily WHERE date = ?", (DATES[0],)
    ).iloc[0]
    assert kept["close"] == 999.0
    assert kept["source"] == "eastmoney"
    assert kept["quality"] == "official"


def test_industry_fallback_uses_stable_key(tmp_db):
    tmp_db.upsert("daily_bars", _bars(), ["code", "date", "pct_chg", "amount"])
    basic = pd.DataFrame(
        [{"code": "600001", "industry": "通用设备"}, {"code": "600002", "industry": "通用设备"}]
    )
    tmp_db.upsert("stock_basic", basic, ["code", "industry"])
    cfg = {"themes": {"机器人": ["通用设备"]}}

    written = fill_equal_weight_index(tmp_db, cfg, "2024-01-01", "2024-01-31")
    assert written == 2
    rows = tmp_db.query("SELECT DISTINCT theme_code FROM theme_index_daily")
    assert rows["theme_code"].tolist() == ["IND_机器人"]


def test_load_theme_index_restores_name(tmp_db):
    tmp_db.upsert(
        "theme_registry",
        pd.DataFrame([{"theme_code": "BK0490", "theme_name": "机器人概念"}]),
        ["theme_code", "theme_name"],
    )
    tmp_db.upsert("daily_bars", _bars(), ["code", "date", "pct_chg", "amount"])
    fill_equal_weight_index(tmp_db, {}, "2024-01-01", "2024-01-31", membership=_membership())
    out = load_theme_index(tmp_db, "2024-01-01", "2024-01-31")
    assert list(out.columns) == [
        "theme_code", "theme_name", "date", "open", "high", "low", "close",
        "pct_chg", "amount", "turnover", "source", "quality",
    ]
    assert out["theme_name"].tolist() == ["机器人概念", "机器人概念"]
