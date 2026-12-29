"""派生涨停/炸板/跌停/昨涨停/强势池与官方覆盖。"""

from __future__ import annotations

import pandas as pd
import pytest

from qd.store.db import Database
from qd.sync import daily_sync
from qd.sync.daily_sync import derive_pools, sync_pools
from tests.conftest import basic_frame, make_bar

DATE1 = "2024-01-02"
DATE2 = "2024-01-03"


def _seed(db: Database) -> None:
    rows = []
    # 连续涨停（10%）
    rows.append(make_bar(DATE1, "600000", "A", 10.0, 11.0))
    rows.append(make_bar(DATE2, "600000", "A", 11.0, 12.1))
    # 创业板 20% 涨停
    rows.append(make_bar(DATE1, "300001", "C", 10.0, 12.0, industry="算力"))
    rows.append(make_bar(DATE2, "300001", "C", 12.0, 14.4, industry="算力"))
    # 炸板：摸到涨停价但收盘未涨停
    high_zb = make_bar(DATE2, "600001", "B", 10.0, 10.5)
    high_zb["high"] = 11.0
    rows.append(high_zb)
    rows.append(make_bar(DATE1, "600001", "B", 10.0, 10.5))
    # 跌停
    rows.append(make_bar(DATE2, "600002", "D", 10.0, 9.0))
    rows.append(make_bar(DATE1, "600002", "D", 10.0, 9.0))
    # 强势（非涨停）
    rows.append(make_bar(DATE2, "600003", "E", 10.0, 10.5))
    rows.append(make_bar(DATE1, "600003", "E", 10.0, 10.5))
    # ST 5% 涨停
    rows.append(make_bar(DATE2, "600004", "*ST美丽", 10.0, 10.5))
    rows.append(make_bar(DATE1, "600004", "*ST美丽", 10.0, 10.5))

    bars = pd.DataFrame(rows)
    db.upsert("daily_bars", bars, [
        "code", "date", "open", "high", "low", "close", "preclose", "volume", "amount",
        "turnover", "pct_chg", "is_st", "trade_status", "source",
    ])
    basic = basic_frame({
        "600000": ("A", "半导体"),
        "300001": ("C", "算力"),
        "600001": ("B", "半导体"),
        "600002": ("D", "银行"),
        "600003": ("E", "汽车"),
        "600004": ("*ST美丽", "医药"),
    })
    db.upsert(
        "stock_basic", basic,
        ["code", "name", "board", "industry", "list_date", "out_date", "is_st", "source"],
    )
    db.upsert("trade_calendar", pd.DataFrame({"date": [DATE1, DATE2]}), ["date"])


def test_derive_pools(tmp_db):
    _seed(tmp_db)
    pools = derive_pools(tmp_db, DATE2)

    zt = pools["zt_pool"]
    assert set(zt["code"]) == {"600000", "300001", "600004"}  # 含 ST 5% 涨停
    boards = zt.set_index("code")["boards"]
    assert (boards >= 1).all()
    # 前一交易日同为涨停的股票连板数递增，不能统一写 1
    assert int(boards.loc["600000"]) == 2
    assert int(boards.loc["300001"]) == 2
    assert int(boards.loc["600004"]) == 2
    assert set(zt["quality"]) == {"derived"}

    assert set(pools["zb_pool"]["code"]) == {"600001"}
    assert set(pools["dt_pool"]["code"]) == {"600002"}
    assert set(pools["zb_pool"]["quality"]) == {"derived"}
    assert set(pools["dt_pool"]["quality"]) == {"derived"}

    prev = pools["prev_zt_pool"]
    assert set(prev["code"]) == {"600000", "300001", "600004"}
    assert prev.set_index("code").loc["600000", "pct_chg"] == pytest.approx(10.0)
    assert set(prev["quality"]) == {"derived"}

    strong = pools["strong_pool"]
    assert "600003" in set(strong["code"])
    assert not (set(strong["code"]) & {"600000", "300001", "600004"})
    assert set(strong["quality"]) == {"derived"}


def test_sync_pools_derived_then_official_overrides(tmp_db, monkeypatch):
    _seed(tmp_db)
    monkeypatch.setattr(daily_sync, "_official_window_ok", lambda date: True)
    for name in ("zt_pool", "zb_pool", "dt_pool", "prev_zt_pool", "strong_pool"):
        monkeypatch.setattr(
            daily_sync.akshare_pool, name, lambda date, _n=name: pd.DataFrame()
        )

    counts = sync_pools(tmp_db, DATE2)
    assert counts["zt_pool"] > 0
    derived = tmp_db.query("SELECT quality FROM zt_pool WHERE date = ?", (DATE2,))
    assert set(derived["quality"]) == {"derived"}

    official = pd.DataFrame(
        [
            {
                "date": DATE2, "code": "600000", "name": "A", "boards": 2,
                "seal_amount": 1e8, "first_seal_time": "09:30:00", "last_seal_time": "",
                "broken_times": 0, "zt_stat": "", "industry": "半导体", "quality": "official",
            }
        ]
    )
    monkeypatch.setattr(daily_sync.akshare_pool, "zt_pool", lambda date: official.copy())
    sync_pools(tmp_db, DATE2)
    row = tmp_db.query(
        "SELECT quality, boards FROM zt_pool WHERE date = ? AND code = '600000'", (DATE2,)
    )
    assert row.iloc[0]["quality"] == "official"
    assert int(row.iloc[0]["boards"]) == 2
