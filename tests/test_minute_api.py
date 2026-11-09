"""分钟线与竞价数据服务测试：provider 归一化、缓存、强制刷新、清理与降级。"""

from __future__ import annotations

import datetime as dt
from types import SimpleNamespace

import pandas as pd
import pytest

from qd.providers import minute as minute_provider
from qd.sync import minute_cache
from qd.sync.minute_cache import load_intraday, load_minutes


def _frame(times, closes, opens=None, volumes=None, amounts=None, avg_prices=None) -> pd.DataFrame:
    n = len(times)
    return pd.DataFrame({
        "ts": times,
        "open": opens if opens is not None else [0.0] * n,
        "high": list(closes),
        "low": list(closes),
        "close": list(closes),
        "volume": volumes if volumes is not None else [1000.0] * n,
        "amount": amounts if amounts is not None else [1e6] * n,
        "avg_price": avg_prices if avg_prices is not None else list(closes),
    })


def _seed_basic(db, code: str = "600000", name: str = "测试股") -> None:
    db.upsert(
        "stock_basic",
        pd.DataFrame([{"code": code, "name": name}]),
        ["code", "name"],
    )


class _FakeAk:
    """模拟东财分钟接口：成交量以“手”返回，开盘价缺失为 0。"""

    def stock_zh_a_hist_min_em(self, symbol, start_date, end_date, period, adjust):
        return pd.DataFrame({
            "时间": ["2024-01-02 09:31:00", "2024-01-02 09:32:00"],
            "开盘": [0.0, 0.0],
            "收盘": [10.0, 10.5],
            "最高": [10.1, 10.6],
            "最低": [9.9, 10.4],
            "成交量": [100, 200],
            "成交额": [1e6, 2e6],
            "均价": [10.0, 10.3],
        })


def test_provider_minute_normalization(monkeypatch):
    monkeypatch.setattr(minute_provider, "_ak", lambda: _FakeAk())
    out = minute_provider.minute_bars(
        "600000.SH", "2024-01-02 09:30:00", "2024-01-02 15:00:00", 1
    )
    assert list(out.columns) == minute_provider.MINUTE_COLS
    # 成交量由手换算为股
    assert out["volume"].tolist() == [10000.0, 20000.0]
    # 开盘缺失：首根用自身收盘，后续用上一根收盘
    assert out["open"].tolist() == [10.0, 10.0]
    assert out["avg_price"].tolist() == [10.0, 10.3]


def test_provider_minute_exception_returns_empty(monkeypatch):
    class _Broken:
        def stock_zh_a_hist_min_em(self, **kwargs):
            raise RuntimeError("数据源不可用")

    monkeypatch.setattr(minute_provider, "_ak", lambda: _Broken())
    out = minute_provider.minute_bars("600000", "2024-01-02 09:30:00", "2024-01-02 15:00:00", 1)
    assert out.empty
    assert list(out.columns) == minute_provider.MINUTE_COLS


def test_premarket_provider_swallows_errors(monkeypatch):
    class _Broken:
        def stock_zh_a_hist_pre_min_em(self, **kwargs):
            raise RuntimeError("竞价未开始")

    monkeypatch.setattr(minute_provider, "_ak", lambda: _Broken())
    out = minute_provider.premarket_path("600000")
    assert out.empty
    assert list(out.columns) == minute_provider.AUCTION_COLS


def test_cache_write_then_read(tmp_db, monkeypatch):
    _seed_basic(tmp_db)
    calls: list[tuple] = []

    def fake_minutes(code, start, end, period):
        calls.append((code, start, end, period))
        return _frame(
            ["2024-01-02 09:31:00", "2024-01-02 09:32:00"],
            [10.0, 10.5],
            volumes=[1000.0, 2000.0],
            amounts=[1e6, 2e6],
        )

    monkeypatch.setattr(minute_cache.minute_provider, "minute_bars", fake_minutes)
    first = load_minutes(tmp_db, "600000", "2024-01-02", period=1)
    assert first["available"] is True
    assert first["source"] == "akshare"
    assert first["name"] == "测试股"
    assert first["rows"][0]["volume"] == 1000.0

    stored = tmp_db.query("SELECT * FROM stock_minute_bars ORDER BY ts")
    assert len(stored) == 2
    assert stored["period"].tolist() == [1, 1]
    assert stored["source"].tolist() == ["akshare", "akshare"]

    second = load_minutes(tmp_db, "600000", "2024-01-02", period=1)
    assert second["available"] is True
    assert second["source"] == "cache"
    assert len(calls) == 1


def test_today_trading_forces_refetch(tmp_db, monkeypatch):
    fixed = dt.datetime(2024, 1, 2, 10, 0, tzinfo=dt.timezone(dt.timedelta(hours=8)))
    monkeypatch.setattr(minute_cache, "now_cn", lambda: fixed)
    monkeypatch.setattr(minute_cache, "market_status", lambda db: "交易中")
    calls: list[int] = []

    def fake_minutes(code, start, end, period):
        calls.append(1)
        return _frame(["2024-01-02 09:31:00"], [10.0])

    monkeypatch.setattr(minute_cache.minute_provider, "minute_bars", fake_minutes)
    load_minutes(tmp_db, "600000", "2024-01-02", period=1)
    load_minutes(tmp_db, "600000", "2024-01-02", period=1)
    assert len(calls) == 2


def test_retention_cleanup_deletes_old_rows(tmp_db, monkeypatch):
    # 归档默认不清理，这里显式打开 10 天保留以验证清理逻辑
    monkeypatch.setattr(minute_cache, "_retention_days", lambda: 10)
    old = pd.DataFrame([{
        "code": "600000", "ts": "2024-01-01 09:31:00", "period": 1,
        "open": 9.0, "high": 9.1, "low": 8.9, "close": 9.0,
        "volume": 1000.0, "amount": 1e6, "avg_price": 9.0, "source": "test",
    }])
    tmp_db.upsert("stock_minute_bars", old, minute_cache.MINUTE_DB_COLS)

    def fake_minutes(code, start, end, period):
        return _frame(["2024-01-15 09:31:00"], [10.0])

    monkeypatch.setattr(minute_cache.minute_provider, "minute_bars", fake_minutes)
    result = load_minutes(tmp_db, "600000", "2024-01-15", period=1)
    assert result["available"] is True

    rows = tmp_db.query("SELECT ts FROM stock_minute_bars ORDER BY ts")
    assert "2024-01-01 09:31:00" not in rows["ts"].tolist()
    assert "2024-01-15 09:31:00" in rows["ts"].tolist()


def test_empty_provider_returns_reason(tmp_db, monkeypatch):
    monkeypatch.setattr(
        minute_cache.minute_provider, "minute_bars", lambda *args, **kwargs: pd.DataFrame()
    )
    result = load_minutes(tmp_db, "600000", "2024-01-02", period=1)
    assert result["available"] is False
    assert result["rows"] == []
    assert result["reason"] == minute_cache.NO_MINUTE_REASON
    assert "分钟数据" in result["reason"]


def _intraday_provider():
    times = [
        "2024-01-02 09:31:00",
        "2024-01-02 11:31:00",
        "2024-01-02 14:56:00",
        "2024-01-02 14:57:00",
        "2024-01-02 15:00:00",
    ]
    closes = [10.0, 10.1, 10.2, 10.25, 10.3]

    def fake_minutes(code, start, end, period):
        return _frame(times, closes)

    return SimpleNamespace(
        minute_bars=fake_minutes,
        premarket_path=lambda code: pd.DataFrame(),
    )


def test_intraday_auction_close_and_history_fallback(tmp_db):
    _seed_basic(tmp_db)
    tmp_db.upsert(
        "daily_bars",
        pd.DataFrame([{
            "code": "600000", "date": "2024-01-02", "close": 10.3, "preclose": 10.0,
        }]),
        ["code", "date", "close", "preclose"],
    )
    snapshots = pd.DataFrame([
        {"date": "2024-01-02", "ts": "09:15:00", "code": "600000",
         "price": 10.0, "volume": 1000.0, "amount": 1e6, "source": "test"},
        {"date": "2024-01-02", "ts": "09:20:00", "code": "600000",
         "price": 10.1, "volume": 2000.0, "amount": 2e6, "source": "test"},
    ])
    tmp_db.insert(
        "auction_snapshots", snapshots,
        ["date", "ts", "code", "price", "volume", "amount", "source"],
    )

    result = load_intraday(tmp_db, "600000", "2024-01-02", provider=_intraday_provider())
    assert result["available"] is True
    assert result["preclose"] == 10.0
    assert result["summary"]["pct"] == pytest.approx(3.0)
    assert [bar["ts"] for bar in result["bars"]] == [
        "09:31", "14:56", "14:57", "15:00",
    ]

    close = result["auction"]["close"]
    assert close["available"] is True
    assert [point["ts"] for point in close["points"]] == ["14:57", "15:00"]

    # 历史日期早盘竞价回退 auction_snapshots
    open_block = result["auction"]["open"]
    assert open_block["available"] is True
    assert [point["ts"] for point in open_block["points"]] == ["09:15", "09:20"]
    assert open_block["label"] == "早盘集合竞价"
