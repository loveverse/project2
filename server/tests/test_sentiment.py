"""T-1 涨停溢价、晋级率、封板率、炸板回封测试。"""

from __future__ import annotations

import pandas as pd
import pytest

from qd.features.limit import add_limit_fields
from qd.features.sentiment import build_market_daily
from qd.features.stock import add_stock_fields
from tests.conftest import basic_frame, make_bar


def _features():
    rows = [
        # A：首板 → 二板 → 断板
        make_bar("2024-01-02", "600000", "A", 10.0, 11.0),
        make_bar("2024-01-03", "600000", "A", 11.0, 12.1),
        make_bar("2024-01-04", "600000", "A", 12.1, 12.0),
        # B：首板 → 炸板
        make_bar("2024-01-02", "600001", "B", 10.0, 10.5),
        make_bar("2024-01-03", "600001", "B", 10.5, 11.55),
        {**make_bar("2024-01-04", "600001", "B", 11.55, 12.0), "high": 12.71},
        # C：首板 → 大面
        make_bar("2024-01-02", "600002", "C", 10.0, 11.0),
        make_bar("2024-01-03", "600002", "C", 11.0, 10.34),
        make_bar("2024-01-04", "600002", "C", 10.34, 10.5),
        # E：炸板 → 回封
        {**make_bar("2024-01-02", "600004", "E", 10.0, 10.8), "high": 11.0},
        make_bar("2024-01-03", "600004", "E", 10.8, 11.88),
        make_bar("2024-01-04", "600004", "E", 11.88, 13.07),
    ]
    basic = basic_frame({c: (n, "半导体") for c, n in [("600000", "A"), ("600001", "B"), ("600002", "C"), ("600004", "E")]})
    df = add_limit_fields(pd.DataFrame(rows), basic)
    return add_stock_fields(df, {"半导体": ["半导体"]})


def test_prev_zt_premium_and_promotion():
    f = _features()
    market = build_market_daily(f).set_index("date")

    day2 = market.loc["2024-01-03"]
    # T-1 涨停 A(+10%)、C(-6%)、E 炸板未涨停
    assert day2["zt_count"] == 3  # A、B、E
    assert day2["broken_count"] == 0
    assert day2["seal_rate"] == 1.0
    assert day2["prev_zt_median_ret"] == pytest.approx(2.0, abs=1e-6)
    assert day2["prev_zt_up_ratio"] == 0.5
    assert day2["prev_zt_big_loss_ratio"] == 0.5
    assert day2["promotion_rate_all"] == 0.5
    assert day2["promotion_1to2"] == 0.5
    assert day2["prev_broken_repair_rate"] == 1.0
    assert day2["max_board"] == 2

    day3 = market.loc["2024-01-04"]
    # T-1 涨停 A(2板)、B(1板)、E(1板)
    assert day3["promotion_rate_all"] == 1 / 3
    assert day3["broken_count"] == 1
    assert day3["seal_rate"] == 0.5
    assert day3["max_board"] == 2


def test_market_breadth():
    market = build_market_daily(_features()).set_index("date")
    day2 = market.loc["2024-01-03"]
    assert day2["up_count"] + day2["down_count"] + day2["flat_count"] == 4
