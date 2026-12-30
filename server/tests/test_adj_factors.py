"""复权因子：后复权累计语义、沪深/北交所分流与失败质量标记。"""

from __future__ import annotations

import pandas as pd
import pytest

from qd.sync import history_sync
from qd.sync.history_sync import sync_adj_factors
from tests.conftest import basic_frame, make_bar

BARS_COLS = [
    "code", "date", "open", "high", "low", "close", "preclose", "volume",
    "amount", "turnover", "pct_chg", "is_st", "trade_status", "source",
]
BASIC_COLS = ["code", "name", "board", "industry", "list_date", "out_date", "is_st", "source"]
D1 = "2024-01-02"
D2 = "2024-01-03"


def _seed_bars(db, pairs: dict[str, list[float]]) -> None:
    rows = []
    for code, closes in pairs.items():
        for day, close in zip((D1, D2), closes):
            rows.append(make_bar(day, code, f"股票{code[-2:]}", close - 1, close))
    db.upsert("daily_bars", pd.DataFrame(rows), BARS_COLS)
    db.upsert("trade_calendar", pd.DataFrame({"date": [D1, D2]}), ["date"])


def _seed_basic(db, codes: dict[str, str]) -> None:
    basic = basic_frame({code: (name, "半导体") for code, name in codes.items()})
    db.upsert("stock_basic", basic, BASIC_COLS)


def test_sync_adj_factors_hfq_and_qfq_semantics(tmp_db, monkeypatch):
    _seed_basic(tmp_db, {"600000": "沪深", "830001": "北交所"})
    _seed_bars(tmp_db, {"600000": [10.0, 11.0], "830001": [20.0, 22.0]})

    def fake_baostock(codes, start, end, on_progress=None, should_stop=None):
        rows = []
        for code in codes:
            rows.extend(
                [
                    {"code": code, "date": D1, "factor": 1.0, "source": "baostock", "quality": "official"},
                    {"code": code, "date": D2, "factor": 1.1, "source": "baostock", "quality": "official"},
                ]
            )
        return pd.DataFrame(rows)

    def fake_akshare(codes, start, end, workers=6, on_progress=None):
        rows = []
        for code in codes:
            rows.extend(
                [
                    {"code": code, "date": D1, "factor": 2.0, "source": "akshare", "quality": "official"},
                    {"code": code, "date": D2, "factor": 2.2, "source": "akshare", "quality": "official"},
                ]
            )
        return pd.DataFrame(rows)

    monkeypatch.setattr(history_sync.baostock_daily, "adj_factors", fake_baostock)
    monkeypatch.setattr(history_sync.akshare_history, "adj_factors", fake_akshare)

    result = sync_adj_factors(tmp_db, D1, D2)
    assert result["written"] == 4
    assert result["failed"] == 0

    df = tmp_db.query(
        "SELECT b.code, b.date, b.close, f.factor, f.quality, f.source FROM daily_bars b "
        "JOIN adj_factors f ON b.code = f.code AND b.date = f.date "
        "WHERE b.code = '600000' ORDER BY b.date"
    )
    assert set(df["quality"]) == {"official"}
    assert set(df["source"]) == {"akshare"}
    latest = float(df.iloc[-1]["factor"])
    # hfq = raw * factor
    assert df.iloc[0]["close"] * df.iloc[0]["factor"] == pytest.approx(20.0)
    assert df.iloc[1]["close"] * df.iloc[1]["factor"] == pytest.approx(24.2)
    # qfq = raw * factor / latest_factor
    assert df.iloc[0]["close"] * df.iloc[0]["factor"] / latest == pytest.approx(20.0 / 2.2)
    assert df.iloc[1]["close"] * df.iloc[1]["factor"] / latest == pytest.approx(11.0)

    bj = tmp_db.query("SELECT source, quality FROM adj_factors WHERE code = '830001'")
    assert set(bj["source"]) == {"akshare"}
    assert set(bj["quality"]) == {"official"}


def test_sync_adj_factors_baostock_fallback(tmp_db, monkeypatch):
    _seed_basic(tmp_db, {"600000": "沪深"})
    _seed_bars(tmp_db, {"600000": [10.0, 11.0]})

    monkeypatch.setattr(history_sync.akshare_history, "adj_factors", lambda *a, **k: pd.DataFrame())
    monkeypatch.setattr(
        history_sync.baostock_daily, "adj_factors",
        lambda codes, start, end, on_progress=None, should_stop=None: pd.DataFrame(
            [
                {"code": code, "date": day, "factor": factor, "source": "baostock", "quality": "official"}
                for code in codes
                for day, factor in ((D1, 1.0), (D2, 1.1))
            ]
        ),
    )
    result = sync_adj_factors(tmp_db, D1, D2)
    assert result["written"] == 2
    assert set(tmp_db.query("SELECT source FROM adj_factors")["source"]) == {"baostock"}


def test_sync_adj_factors_retries_batch_once(tmp_db, monkeypatch):
    """复权因子批次整体失败要立即重试一次，避免整轮跑到最后只留 failed 标记。"""
    _seed_basic(tmp_db, {"600000": "沪深"})
    _seed_bars(tmp_db, {"600000": [10.0, 11.0]})
    calls = {"n": 0}

    def flaky_akshare(codes, start, end, workers=6, on_progress=None):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ConnectionError("remote closed")
        return pd.DataFrame(
            [
                {"code": code, "date": day, "factor": factor, "source": "akshare", "quality": "official"}
                for code in codes
                for day, factor in ((D1, 1.0), (D2, 1.1))
            ]
        )

    monkeypatch.setattr(history_sync.akshare_history, "adj_factors", flaky_akshare)
    monkeypatch.setattr(history_sync.baostock_daily, "adj_factors", lambda *a, **k: pd.DataFrame())

    result = sync_adj_factors(tmp_db, D1, D2)

    assert calls["n"] == 2
    assert result["written"] == 2
    assert result["failed"] == 0


def test_sync_adj_factors_marks_failures(tmp_db, monkeypatch):
    _seed_basic(tmp_db, {"600001": "沪深"})
    _seed_bars(tmp_db, {"600001": [10.0, 11.0]})

    monkeypatch.setattr(history_sync.baostock_daily, "adj_factors", lambda *a, **k: pd.DataFrame())
    monkeypatch.setattr(history_sync.akshare_history, "adj_factors", lambda *a, **k: pd.DataFrame())

    result = sync_adj_factors(tmp_db, D1, D2)
    assert result["written"] == 0
    assert result["failed"] == 2

    df = tmp_db.query("SELECT factor, quality FROM adj_factors WHERE code = '600001'")
    assert len(df) == 2
    assert set(df["quality"]) == {"failed"}
    assert df["factor"].isna().all()
