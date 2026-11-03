"""严格每日覆盖：99% 边界、退市/未上市口径与坏交易日。"""

from __future__ import annotations

import pandas as pd

from qd.api.routes_data import _coverage_report
from tests.conftest import basic_frame, make_bar

BARS_COLS = [
    "code", "date", "open", "high", "low", "close", "preclose", "volume",
    "amount", "turnover", "pct_chg", "is_st", "trade_status", "source",
]
BASIC_COLS = ["code", "name", "board", "industry", "list_date", "out_date", "is_st", "source"]


def _seed_universe(db, total: int, covered: int, day: str) -> None:
    codes = [f"{600000 + i:06d}" for i in range(total)]
    basic = basic_frame({code: (f"股票{code[-2:]}", "半导体") for code in codes})
    db.upsert("stock_basic", basic, BASIC_COLS)
    db.upsert("trade_calendar", pd.DataFrame({"date": [day]}), ["date"])
    rows = [make_bar(day, code, f"股票{code[-2:]}", 10.0, 10.0) for code in codes[:covered]]
    db.upsert("daily_bars", pd.DataFrame(rows), BARS_COLS)


def test_coverage_99_boundary_and_bad_day(tmp_db):
    day = "2024-01-02"
    _seed_universe(tmp_db, total=100, covered=99, day=day)
    report = _coverage_report(tmp_db, day, day)
    assert report["summary"]["days"] == 1
    assert report["summary"]["bad_days"] == 0
    row = report["days"][0]
    assert row["expected"] == 100
    assert row["covered"] == 99
    assert row["coverage"] == 0.99
    assert row["is_bad"] is False

    tmp_db.execute("DELETE FROM daily_bars WHERE code = '600098'")
    bad = _coverage_report(tmp_db, day, day)
    assert bad["summary"]["bad_days"] == 1
    row = bad["days"][0]
    assert row["coverage"] == 0.98
    assert row["is_bad"] is True
    assert row["missing_count"] >= 1
    assert "600098" in row["missing_codes"]


def test_coverage_excludes_unlisted_and_delisted(tmp_db):
    day = "2024-01-02"
    basic = basic_frame(
        {
            "600000": ("活跃", "半导体"),
            "600001": ("未上市", "半导体"),
            "600002": ("已退市", "半导体"),
            "600003": ("当日上市", "半导体"),
        }
    )
    basic.loc[basic["code"] == "600001", "list_date"] = "2024-02-01"
    basic.loc[basic["code"] == "600002", "out_date"] = "2024-01-01"
    basic.loc[basic["code"] == "600003", "list_date"] = day
    tmp_db.upsert("stock_basic", basic, BASIC_COLS)
    tmp_db.upsert("trade_calendar", pd.DataFrame({"date": [day]}), ["date"])
    bars = pd.DataFrame(
        [
            make_bar(day, "600000", "活跃", 10.0, 10.0),
            make_bar(day, "600003", "当日上市", 10.0, 10.0),
        ]
    )
    tmp_db.upsert("daily_bars", bars, BARS_COLS)

    report = _coverage_report(tmp_db, day, day)
    row = report["days"][0]
    # 仅 600000 与 600003 计入分母；未上市/已退市不计入
    assert row["expected"] == 2
    assert row["covered"] == 2
    assert row["coverage"] == 1.0
    assert report["summary"]["bad_days"] == 0


def test_coverage_empty_range_returns_empty_summary(tmp_db):
    report = _coverage_report(tmp_db, "2024-01-01", "2024-01-05")
    assert report["summary"]["days"] == 0
    assert report["bad_days"] == []
