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
        return _frame(["2024-01-02 10:00:00"], [10.0])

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


@pytest.mark.parametrize(
    ("status", "period", "before", "end"),
    [
        ("午间休市", 1, "2024-01-02 11:28:00", "2024-01-02 11:30:00"),
        ("已收盘", 1, "2024-01-02 14:58:00", "2024-01-02 15:00:00"),
        ("已收盘", 5, "2023-12-29 15:00:00", "2024-01-02 15:00:00"),
    ],
)
def test_session_end_repairs_missing_tail_once(tmp_db, monkeypatch, status, period, before, end):
    fixed = dt.datetime(2024, 1, 2, 12 if status == "午间休市" else 16)
    monkeypatch.setattr(minute_cache, "now_cn", lambda: fixed)
    monkeypatch.setattr(minute_cache, "market_status", lambda db: status)
    minute_cache._upsert(tmp_db, "600000", period, _frame([before], [10.0]))
    calls = []

    def fetch(*args):
        calls.append(args)
        return _frame([end], [10.5])

    provider = SimpleNamespace(minute_bars=fetch)
    for _ in range(2):
        result = load_minutes(tmp_db, "600000", "2024-01-02", period=period,
                              days=5 if period > 1 else 1, provider=provider)
        assert [row["ts"] for row in result["rows"]] == [before, end]
    assert len(calls) == 1


def test_partial_intraday_responses_preserve_cached_minutes(tmp_db, monkeypatch):
    monkeypatch.setattr(minute_cache, "now_cn", lambda: dt.datetime(2024, 1, 2, 10))
    monkeypatch.setattr(minute_cache, "market_status", lambda db: "交易中")
    minute_cache._upsert(tmp_db, "600000", 1, _frame(
        ["2024-01-02 09:31:00", "2024-01-02 09:32:00", "2024-01-02 10:00:00"],
        [10.0, 10.1, 10.4],
    ))
    provider = SimpleNamespace(
        minute_bars=lambda *args: _frame(
            ["2024-01-01 15:00:00", "2024-01-02 09:33:00", "2024-01-02 09:32:00"],
            [9.9, 10.3, 10.2],
        ),
        premarket_path=lambda code: pd.DataFrame(),
    )
    for _ in range(2):
        result = load_intraday(tmp_db, "600000", provider=provider)
        assert [row["ts"] for row in result["bars"]] == ["09:31", "09:32", "09:33", "10:00"]
        assert result["bars"][1]["price"] == 10.2
        assert result["summary"]["last"] == 10.4
        assert "缓存" in result["reason"] and "10:00" in result["reason"]
        provider.minute_bars = lambda *args: pd.DataFrame()


def test_closed_market_uses_latest_actual_stock_date(tmp_db, monkeypatch):
    monkeypatch.setattr(minute_cache, "now_cn", lambda: dt.datetime(2024, 1, 6, 10))
    monkeypatch.setattr(minute_cache, "market_status", lambda db: "休市")
    minute_cache._upsert(tmp_db, "600000", 1, _frame(["2024-01-03 15:00:00"], [10.1]))
    tmp_db.upsert("daily_bars", pd.DataFrame([
        {"code": "600000", "date": day, "close": 10.0}
        for day in ("2024-01-05", "2024-01-08")
    ]), ["code", "date", "close"])
    provider = SimpleNamespace(minute_bars=lambda *args: _frame(["2024-01-05 15:00:00"], [10.3]))
    result = load_intraday(tmp_db, "600000", provider=provider)
    assert result["date"] == "2024-01-05"
    assert result["summary"]["last"] == 10.3


def test_auction_only_skips_continuous_quotes_and_reuses_completed_path(tmp_db, monkeypatch):
    monkeypatch.setattr(minute_cache, "now_cn", lambda: dt.datetime(2024, 1, 2, 9, 26))
    monkeypatch.setattr(minute_cache, "market_status", lambda db: "集合竞价")
    calls = []

    def auction(code):
        calls.append(code)
        return pd.DataFrame([
            {"ts": ts, "price": 10.0, "volume": 1000, "amount": 10000}
            for ts in ("2023-12-29 09:25:00", "2024-01-02 09:20:00", "2024-01-02 09:25:00")
        ])

    provider = SimpleNamespace(
        minute_bars=lambda *args: pytest.fail("竞价阶段没有连续交易分钟线"),
        premarket_path=auction,
    )
    for _ in range(2):
        result = load_intraday(tmp_db, "600000", provider=provider)
        assert not result["bars"]
        assert [item["ts"] for item in result["auction"]["open"]["points"]] == ["09:20", "09:25"]
    assert calls == ["600000"]


def test_live_minutes_use_tencent_when_eastmoney_fails(tmp_db, monkeypatch):
    from qd.providers import tencent_minute

    monkeypatch.setattr(minute_cache, "now_cn", lambda: dt.datetime(2024, 1, 2, 10))
    monkeypatch.setattr(minute_cache, "market_status", lambda db: "交易中")
    monkeypatch.setattr(minute_provider, "minute_bars", lambda *args: pd.DataFrame())
    minute_cache._upsert(tmp_db, "600000", 1, _frame(["2024-01-02 09:31:00"], [10.0]))
    rows = [
        ["202401011500", 1, 1, 1, 1, 200],
        ["202401020931", 10, 10.1, 10.1, 10, 100],
        ["202401020932", 10.1, 10.3, 10.3, 10.1, 100],
    ]
    monkeypatch.setattr(tencent_minute, "minute_bars", lambda code, **kw: tencent_minute.parse_rows(rows, code))
    result = load_minutes(tmp_db, "600000", "2024-01-02")
    assert result["source"] == "tencent"
    assert "估算" in result["reason"]
    assert [row["close"] for row in result["rows"]] == [10.0, 10.3]
    assert result["rows"][-1]["avg_price"] == pytest.approx(10.2)
    stored = tmp_db.query("SELECT source FROM stock_minute_bars ORDER BY ts")
    assert stored["source"].tolist() == ["akshare", "tencent_live"]
    monkeypatch.setattr(minute_provider, "minute_bars", lambda *args: _frame(["2024-01-02 09:32:00"], [10.4]))
    recovered = load_minutes(tmp_db, "600000", "2024-01-02")
    assert recovered["source"] == "akshare"
    assert "估算" not in recovered["reason"]
    assert recovered["rows"][-1]["close"] == 10.4


def test_lagging_minutes_fill_missing_tail_without_replacing_actual_amounts(tmp_db, monkeypatch):
    monkeypatch.setattr(minute_cache, "now_cn", lambda: dt.datetime(2024, 1, 2, 10))
    monkeypatch.setattr(minute_cache, "market_status", lambda db: "交易中")
    times = ["2024-01-02 09:50:00", "2024-01-02 09:59:00"]
    monkeypatch.setattr(minute_provider, "minute_bars", lambda *args: _frame(times[:1], [10.1]))
    monkeypatch.setattr(minute_cache.tencent_minute, "minute_bars",
                        lambda *a, **kw: _frame(times, [10.2, 10.5], amounts=[12, 15]))
    result = load_minutes(tmp_db, "600000", "2024-01-02")
    assert [r["amount"] for r in result["rows"]] == [1e6, 15]
    assert "估算" in result["reason"]
    assert tmp_db.query("SELECT source FROM stock_minute_bars ORDER BY ts")["source"].tolist() == [
        "akshare", "tencent_live",
    ]


def test_auction_merges_incremental_points(tmp_db, monkeypatch):
    monkeypatch.setattr(minute_cache, "now_cn", lambda: dt.datetime(2024, 1, 2, 9, 26))
    updates = iter(["2024-01-02 09:20:00", "2024-01-02 09:25:00"])
    provider = SimpleNamespace(premarket_path=lambda code: pd.DataFrame([
        {"ts": next(updates), "price": 10, "volume": 50, "amount": 500},
    ]))
    for expected in (["09:20"], ["09:20", "09:25"], ["09:20", "09:25"]):
        block = minute_cache._open_auction(tmp_db, "600000", "2024-01-02", provider)
        assert [point["ts"] for point in block["points"]] == expected


@pytest.mark.parametrize(("hour", "minute", "status"), [(11, 30, "午间休市"), (15, 0, "已收盘")])
def test_forming_last_bar_cannot_freeze_the_close(tmp_db, monkeypatch, hour, minute, status):
    end = dt.datetime(2024, 1, 2, hour, minute)
    now = end - dt.timedelta(seconds=30)
    monkeypatch.setattr(minute_cache, "now_cn", lambda: now)
    monkeypatch.setattr(minute_cache, "market_status", lambda db: "交易中" if now < end else status)
    prices = iter([10.1, 10.3])
    provider = SimpleNamespace(minute_bars=lambda *args: _frame([str(end)], [next(prices)]))
    live = load_minutes(tmp_db, "600000", "2024-01-02", provider=provider)
    assert live["rows"][-1]["close"] == 10.1
    now = end + dt.timedelta(seconds=30)
    for _ in range(2):
        final = load_minutes(tmp_db, "600000", "2024-01-02", provider=provider)
        assert final["rows"][-1]["close"] == 10.3
