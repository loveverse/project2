"""历史回补断点/覆盖、交易日历推导与快照日期保护。"""

from __future__ import annotations

import datetime as dt
import json

import pandas as pd

from qd.sync import daily_sync, history_sync
from qd.sync.daily_sync import latest_trade_date, sync_snapshot
from qd.sync.history_sync import _coverage_ok, a_share_codes, sync_calendar, sync_history
from tests.conftest import basic_frame, make_bar

START = "2026-10-29"
END = "2026-10-30"


def _bars(codes: list[str]) -> pd.DataFrame:
    rows = []
    for code in codes:
        for day in (START, END):
            rows.append(make_bar(day, code, f"股票{code[-2:]}", 10.0, 11.0))
    return pd.DataFrame(rows)


def test_coverage_ok_threshold(tmp_db):
    codes = [f"{600000 + i:06d}" for i in range(10)]
    tmp_db.upsert("daily_bars", _bars(codes[:9]), [
        "code", "date", "open", "high", "low", "close", "preclose", "volume", "amount",
        "turnover", "pct_chg", "is_st", "trade_status", "source",
    ])
    assert _coverage_ok(tmp_db, START, END, 10) is True
    tmp_db.execute("DELETE FROM daily_bars WHERE code = ?", (codes[0],))
    assert _coverage_ok(tmp_db, START, END, 10) is False


def test_sync_history_resets_state_when_coverage_missing(tmp_db, monkeypatch):
    codes = ["600000", "600001"]
    basic = basic_frame({c: (f"股票{c[-2:]}", "半导体") for c in codes})
    tmp_db.upsert(
        "stock_basic", basic,
        ["code", "name", "board", "industry", "list_date", "out_date", "is_st", "source"],
    )
    total = len(codes)
    state_key = f"history_sync:akshare:{START}:{END}:{total}"
    tmp_db.set_state(
        state_key,
        json.dumps({"provider": "akshare", "start": START, "end": END, "done": total, "total": total}),
        "2026-01-01 00:00:00",
    )

    frame = _bars(codes)

    def fake_gap_many(gaps, workers=6, on_progress=None, is_st=None, timeout=None):
        return frame[frame["code"].isin(gaps)].reset_index(drop=True)

    monkeypatch.setattr(history_sync.akshare_history, "daily_gap_many", fake_gap_many)
    monkeypatch.setattr(history_sync.baostock_daily, "daily_many", lambda *a, **k: pd.DataFrame())
    written = sync_history(tmp_db, START, END)
    assert written > 0
    assert tmp_db.query("SELECT COUNT(DISTINCT code) AS n FROM daily_bars").iloc[0]["n"] == 2

    # 覆盖达标且断点完成：再次调用不再重复拉取
    assert sync_history(tmp_db, START, END) == 0


def test_sync_history_retries_batch_once_on_failure(tmp_db, monkeypatch):
    """上游偶发断连时整批丢失：批次失败要立即重试一次，而不是等下一轮自检。"""
    codes = ["600000", "600001"]
    basic = basic_frame({c: (f"股票{c[-2:]}", "半导体") for c in codes})
    tmp_db.upsert(
        "stock_basic", basic,
        ["code", "name", "board", "industry", "list_date", "out_date", "is_st", "source"],
    )
    frame = _bars(codes)
    calls = {"n": 0}

    def flaky_gap_many(gaps, workers=6, on_progress=None, is_st=None, timeout=None):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ConnectionError("remote closed")
        return frame[frame["code"].isin(gaps)].reset_index(drop=True)

    monkeypatch.setattr(history_sync.akshare_history, "daily_gap_many", flaky_gap_many)
    monkeypatch.setattr(history_sync.baostock_daily, "daily_many", lambda *a, **k: pd.DataFrame())

    written = sync_history(tmp_db, START, END)

    assert calls["n"] == 2
    assert written > 0
    assert tmp_db.query("SELECT COUNT(DISTINCT code) AS n FROM daily_bars").iloc[0]["n"] == 2


def test_sync_calendar_prefers_akshare_and_cleans_old_range(tmp_db, monkeypatch):
    cal_start, cal_end = "2026-09-28", "2026-10-09"
    real_days = ["2026-09-28", "2026-09-29", "2026-09-30", "2026-10-08", "2026-10-09"]
    calls: list[tuple[str, str]] = []

    monkeypatch.setattr(history_sync.baostock_daily, "trade_dates", lambda start, end: pd.DataFrame())

    def fake_ak(start, end):
        calls.append((start, end))
        return pd.DataFrame({"date": real_days})

    monkeypatch.setattr(history_sync, "_ak_trade_dates", fake_ak)
    # 旧区间内混入节假日，区间外一条应保留
    tmp_db.upsert(
        "trade_calendar",
        pd.DataFrame({"date": ["2019-12-31", "2026-10-01", "2026-10-02", "2026-10-08"]}),
        ["date"],
    )
    n = sync_calendar(tmp_db, cal_start, cal_end)
    assert calls == [(cal_start, cal_end)]
    assert n == len(real_days)
    got = set(tmp_db.query("SELECT date FROM trade_calendar WHERE date BETWEEN ? AND ?", (cal_start, cal_end))["date"])
    assert got == set(real_days)
    outside = tmp_db.query("SELECT COUNT(*) AS n FROM trade_calendar WHERE date = '2019-12-31'").iloc[0]["n"]
    assert outside == 1


def test_sync_calendar_weekday_fallback_when_sources_unavailable(tmp_db, monkeypatch):
    monkeypatch.setattr(history_sync.baostock_daily, "trade_dates", lambda start, end: pd.DataFrame())
    monkeypatch.setattr(history_sync, "_ak_trade_dates", lambda start, end: pd.DataFrame())
    n = sync_calendar(tmp_db, "2026-10-01", "2026-10-03")
    days = set(tmp_db.query("SELECT date FROM trade_calendar")["date"])
    assert n == 2
    assert days == {"2026-10-01", "2026-10-02"}


def _basic_with_dates() -> pd.DataFrame:
    basic = basic_frame(
        {
            "600000": ("活跃", "半导体"),
            "600001": ("已退市", "半导体"),
            "600002": ("未上市", "半导体"),
            "600003": ("区间后退市", "半导体"),
            "830001": ("北交所", "半导体"),
        }
    )
    basic.loc[basic["code"] == "600001", "out_date"] = "2020-01-01"
    basic.loc[basic["code"] == "600002", "list_date"] = "2027-01-01"
    basic.loc[basic["code"] == "600003", "out_date"] = "2026-12-30"
    basic.loc[basic["code"] == "830001", "board"] = "bj"
    return basic


def test_a_share_codes_excludes_delisted_unlisted_and_bj(tmp_db):
    tmp_db.upsert(
        "stock_basic", _basic_with_dates(),
        ["code", "name", "board", "industry", "list_date", "out_date", "is_st", "source"],
    )
    # 不给区间：仅排除北交所
    assert a_share_codes(tmp_db) == ["600000", "600001", "600002", "600003"]
    # 给定区间：区间前退市、区间后上市均排除
    assert a_share_codes(tmp_db, "2026-01-01", "2026-12-31") == ["600000", "600003"]
    # 同步全市场池需显式包含北交所
    assert a_share_codes(tmp_db, "2026-01-01", "2026-12-31", include_bj=True) == [
        "600000", "600003", "830001",
    ]


def test_sync_history_uses_range_filtered_total(tmp_db, monkeypatch):
    tmp_db.upsert(
        "stock_basic", _basic_with_dates(),
        ["code", "name", "board", "industry", "list_date", "out_date", "is_st", "source"],
    )
    pulled: list[str] = []

    def fake_gap_many(gaps, workers=6, on_progress=None, is_st=None, timeout=None):
        pulled.extend(gaps)
        return pd.DataFrame()

    monkeypatch.setattr(history_sync.akshare_history, "daily_gap_many", fake_gap_many)
    monkeypatch.setattr(history_sync.baostock_daily, "daily_many", lambda *a, **k: pd.DataFrame())
    sync_history(tmp_db, "2026-01-01", "2026-12-31")
    assert pulled == ["600000", "600003", "830001"]
    state = json.loads(tmp_db.get_state("history_sync:akshare:2026-01-01:2026-12-31:3"))
    assert state["total"] == 3


def test_latest_trade_date_derives_when_calendar_stale():
    tz = dt.timezone(dt.timedelta(hours=8))
    morning = dt.datetime(2026, 11, 2, 10, 0, tzinfo=tz)  # 周一 10:00
    assert latest_trade_date(["2025-12-30", "2025-12-31"], morning) == "2026-10-30"
    afternoon = dt.datetime(2026, 11, 2, 16, 0, tzinfo=tz)
    assert latest_trade_date(["2025-12-30", "2025-12-31"], afternoon) == "2026-11-02"


def test_sync_snapshot_rejects_history_date(tmp_db, monkeypatch):
    called: list[int] = []

    def fake_snapshot(force=False):
        called.append(1)
        return pd.DataFrame()

    monkeypatch.setattr(daily_sync.sina_snapshot, "snapshot", fake_snapshot)
    assert sync_snapshot(tmp_db, "2020-02-02") == 0
    assert called == []


def test_sync_basic_preserves_bj_list_date_and_bars(tmp_db, monkeypatch):
    cols = ["code", "name", "board", "industry", "list_date", "out_date", "is_st", "source"]
    old = pd.DataFrame(
        [
            {
                "code": "830001", "name": "北交所旧", "board": "bj", "industry": "",
                "list_date": "2023-01-03", "out_date": "", "is_st": False, "source": "akshare",
            }
        ],
        columns=cols,
    )
    tmp_db.upsert("stock_basic", old, cols)
    tmp_db.upsert(
        "daily_bars", pd.DataFrame([make_bar("2023-01-03", "830001", "北交所旧", 10.0, 10.0)]),
        ["code", "date", "open", "high", "low", "close", "preclose", "volume", "amount",
         "turnover", "pct_chg", "is_st", "trade_status", "source"],
    )

    hs = pd.DataFrame(
        [
            {
                "code": "600000", "name": "浦发银行", "board": "sh", "industry": "银行",
                "list_date": "1999-11-10", "out_date": "", "is_st": False, "source": "baostock",
            }
        ],
        columns=cols,
    )
    bj = old.drop(columns=["list_date"]).assign(list_date="")
    monkeypatch.setattr(history_sync.baostock_daily, "stock_basic", lambda: hs)
    monkeypatch.setattr(history_sync.akshare_history, "stock_basic_bj", lambda: bj)
    n = history_sync.sync_basic(tmp_db)
    assert n == 2
    bj_row = tmp_db.query("SELECT list_date FROM stock_basic WHERE code = '830001'").iloc[0]
    assert bj_row["list_date"] == "2023-01-03"
    assert tmp_db.query("SELECT COUNT(*) AS n FROM daily_bars WHERE code = '830001'").iloc[0]["n"] == 1

    # 上游基础信息失败时不得清空已有股票与日线
    monkeypatch.setattr(history_sync.baostock_daily, "stock_basic", lambda: pd.DataFrame())
    assert history_sync.sync_basic(tmp_db) == 0
    assert tmp_db.query("SELECT COUNT(*) AS n FROM stock_basic").iloc[0]["n"] == 2
