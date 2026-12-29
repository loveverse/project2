"""全市场分时归档测试：腾讯解析、主机切换、归档落库、竞价回退。"""

from __future__ import annotations

import datetime as dt
from types import SimpleNamespace

import pandas as pd
import pytest

from qd.providers import tencent_minute
from qd.sync import minute_archive, minute_cache


def _frame(date: str = "2026-11-06", bars: int = 3, base: float = 10.0) -> pd.DataFrame:
    times = [f"{date} 09:{30 + i:02d}:00" for i in range(bars)]
    return pd.DataFrame({
        "ts": times,
        "open": [base] * bars,
        "high": [base] * bars,
        "low": [base] * bars,
        "close": [base] * bars,
        "volume": [1000.0] * bars,
        "amount": [base * 1000.0] * bars,
        "avg_price": [base] * bars,
    })


def _seed_basic(db) -> None:
    db.upsert(
        "stock_basic",
        pd.DataFrame([
            {"code": "600000", "name": "浦发银行", "board": "sh", "out_date": "", "is_st": False},
            {"code": "300001", "name": "特锐德", "board": "cy", "out_date": "", "is_st": False},
            {"code": "920001", "name": "北交测试", "board": "bj", "out_date": "", "is_st": False},
        ]),
        ["code", "name", "board", "out_date", "is_st"],
    )


def test_parse_rows_units_and_vwap():
    rows = [
        ["202611060930", "10.00", "10.00", "10.00", "10.00", "100.0", {}, "0.1"],
        ["202611060931", "10.00", "10.20", "10.20", "10.00", "200.0", {}, "0.2"],
    ]
    main = tencent_minute.parse_rows(rows, "600000")
    assert main["ts"].tolist() == ["2026-11-06 09:30:00", "2026-11-06 09:31:00"]
    # 主板成交量由手换算为股，成交额按收盘价估算
    assert main["volume"].tolist() == [10000.0, 20000.0]
    assert main["amount"].tolist() == [100000.0, 204000.0]
    assert main["avg_price"].iloc[-1] == pytest.approx((100000.0 + 204000.0) / 30000.0)

    # 科创板成交量本身就是股，不再乘 100
    kcb = tencent_minute.parse_rows(rows, "688001")
    assert kcb["volume"].tolist() == [100.0, 200.0]


def test_minute_bars_host_failover(monkeypatch):
    tencent_minute.reset_host_state()
    calls: list[str] = []

    def fake_request(host, symbol, count, timeout):
        calls.append(host)
        if host == tencent_minute._HOSTS[0]:
            raise RuntimeError("blocked")
        return [["202611060930", "10", "10", "10", "10", "10", {}, "0.1"]]

    monkeypatch.setattr(tencent_minute, "_request", fake_request)
    frame = tencent_minute.minute_bars("600000")
    assert not frame.empty
    assert calls[:2] == tencent_minute._HOSTS[:2]
    tencent_minute.reset_host_state()


def test_minute_bars_skips_beijing(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(tencent_minute, "_request", lambda *args: calls.append("x") or [])
    assert tencent_minute.minute_bars("920001").empty
    assert not calls


def test_archive_writes_minutes_and_auction(tmp_db, monkeypatch):
    _seed_basic(tmp_db)
    monkeypatch.setattr(minute_archive, "COMPLETE_BARS", 2)
    calls: list[str] = []

    def fake_provider(code: str) -> pd.DataFrame:
        calls.append(code)
        return _frame()

    stats = minute_archive.archive_minute_day(
        tmp_db, {"schedule": {"minute_archive_interval": 0}},
        date="2026-11-06", interval=0, provider=fake_provider,
    )
    # 北交所被排除
    assert stats["total"] == 2
    assert sorted(calls) == ["300001", "600000"]
    assert stats["written"] == 2
    assert stats["bars"] == 6
    assert stats["auctions"] == 2

    bars = tmp_db.query("SELECT code, ts, volume, source FROM stock_minute_bars ORDER BY code, ts")
    assert len(bars) == 6
    assert set(bars["source"]) == {"tencent"}
    auction = tmp_db.query("SELECT code, ts, price, volume FROM stock_auction_bars ORDER BY code")
    assert len(auction) == 2
    assert set(auction["ts"]) == {"09:25"}
    assert set(auction["price"]) == {10.0}

    # 第二次运行按已完成跳过，不重复请求
    calls.clear()
    again = minute_archive.archive_minute_day(
        tmp_db, {"schedule": {"minute_archive_interval": 0}},
        date="2026-11-06", interval=0, provider=fake_provider,
    )
    assert again["skipped"] == 2
    assert again["written"] == 0
    assert calls == []


def test_auction_row_requires_0930():
    day = _frame().copy()
    day.loc[0, "ts"] = "2026-11-06 09:35:00"
    assert minute_archive._auction_row("600000", "2026-11-06", day) is None


def test_theme_group_stocks_are_archived_first(tmp_db):
    _seed_basic(tmp_db)
    tmp_db.upsert(
        "theme_role_daily",
        pd.DataFrame([{
            "date": "2026-11-06", "theme_id": "T1", "code": "600000", "name": "浦发银行", "role": "总龙",
        }]),
        ["date", "theme_id", "code", "name", "role"],
    )
    targets = minute_archive._ordered_targets(tmp_db, "2026-11-06")
    assert targets[0] == "600000"
    assert "920001" not in targets


def test_akshare_cache_is_rearchived_for_auction(tmp_db, monkeypatch):
    """用户点开个股写入的 akshare 缓存没有竞价，归档仍需补一次。"""
    _seed_basic(tmp_db)
    monkeypatch.setattr(minute_archive, "COMPLETE_BARS", 2)
    cached = _frame().copy()
    cached["code"] = "600000"
    cached["period"] = 1
    cached["source"] = "akshare"
    tmp_db.upsert("stock_minute_bars", cached[minute_archive.MINUTE_DB_COLS], minute_archive.MINUTE_DB_COLS)

    stats = minute_archive.archive_minute_day(
        tmp_db, {"schedule": {"minute_archive_interval": 0}},
        date="2026-11-06", codes=["600000"], interval=0,
        provider=lambda code: _frame(),
    )
    assert stats["written"] == 1
    assert stats["auctions"] == 1
    assert tmp_db.query("SELECT DISTINCT source FROM stock_minute_bars")["source"].tolist() == ["tencent"]


def test_today_auction_falls_back_to_archive(tmp_db, monkeypatch):
    date = "2024-01-02"
    fixed = dt.datetime(2024, 1, 2, 16, 0, tzinfo=dt.timezone(dt.timedelta(hours=8)))
    monkeypatch.setattr(minute_cache, "now_cn", lambda: fixed)
    tmp_db.upsert(
        "stock_auction_bars",
        pd.DataFrame([{
            "code": "600000", "date": date, "segment": "open", "ts": "09:25",
            "price": 10.0, "volume": 1000.0, "amount": 10000.0, "source": "tencent",
        }]),
        minute_cache.AUCTION_DB_COLS,
    )
    provider = SimpleNamespace(premarket_path=lambda code: pd.DataFrame())
    block = minute_cache._open_auction(tmp_db, "600000", date, provider)
    assert block["available"] is True
    assert [point["ts"] for point in block["points"]] == ["09:25"]
