"""涨停价、连板、炸板与市场分布测试。"""

from __future__ import annotations

import pandas as pd

from qd.features.limit import add_limit_fields, limit_board_counts
from tests.conftest import basic_frame, make_bar


def test_main_board_limit_and_boards():
    rows = [
        make_bar("2024-01-02", "600000", "甲", 10.0, 11.0),
        make_bar("2024-01-03", "600000", "甲", 11.0, 12.1),
        make_bar("2024-01-04", "600000", "甲", 12.1, 13.0),  # 断板
        make_bar("2024-01-02", "300001", "乙", 10.0, 12.0, industry="算力"),
        make_bar("2024-01-03", "300001", "乙", 12.0, 14.4, industry="算力"),
    ]
    basic = basic_frame({"600000": ("甲", "半导体"), "300001": ("乙", "算力")})
    df = add_limit_fields(pd.DataFrame(rows), basic)
    jia = df[df["code"] == "600000"].sort_values("date")
    assert jia["is_zt"].tolist() == [True, True, False]
    assert jia["boards"].tolist() == [1, 2, 0]
    yi = df[df["code"] == "300001"].sort_values("date")
    assert yi["boards"].tolist() == [1, 2]  # 创业板 20% 连续涨停


def test_broken_board_and_market_counts():
    rows = [
        make_bar("2024-01-02", "600000", "甲", 10.0, 11.0),
        make_bar("2024-01-02", "600001", "乙", 10.0, 10.5),
        # 乙盘中触及涨停但收在涨停下方 → 炸板
        {
            **make_bar("2024-01-02", "600002", "丙", 10.0, 10.8),
            "high": 11.0,
        },
    ]
    df = add_limit_fields(pd.DataFrame(rows))
    assert bool(df[df["code"] == "600002"].iloc[0]["is_broken"]) is True
    counts = limit_board_counts(df).iloc[0]
    assert counts["zt_count"] == 1
    assert counts["broken_count"] == 1
    assert counts["max_board"] == 1


def test_one_word_detection():
    row = {
        **make_bar("2024-01-02", "600000", "甲", 10.0, 11.0),
        "open": 11.0,
        "high": 11.0,
        "low": 11.0,
    }
    df = add_limit_fields(pd.DataFrame([row]))
    assert bool(df.iloc[0]["is_zt"]) is True
