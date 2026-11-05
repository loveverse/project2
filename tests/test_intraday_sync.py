"""盘中同步：指标口径、聚合写入、幂等、交易时段与收盘完整性校验。"""

from __future__ import annotations

import datetime as dt
import json

import pandas as pd
import pytest

from qd.config import load_config
from qd.sync import intraday_sync
from qd.store.db import Database

TZ = dt.timezone(dt.timedelta(hours=8))
DAY = "2026-11-03"
PREV = "2026-11-02"


@pytest.fixture(autouse=True)
def _offline_ths(monkeypatch):
    """测试不联网：默认 THS 涨停池为空，走概念主题材回退。"""
    monkeypatch.setattr(
        intraday_sync.ths_limit_pool,
        "pool",
        lambda date, limit=200: pd.DataFrame(columns=intraday_sync.ths_limit_pool.COLUMNS),
    )


def _snap_row(code, name, preclose, close, high=None, low=None, amount=1e8):
    high = max(preclose, close) if high is None else high
    low = min(preclose, close) if low is None else low
    return {
        "code": code,
        "name": name,
        "close": close,
        "preclose": preclose,
        "open": preclose,
        "high": high,
        "low": low,
        "volume": 1e6,
        "amount": amount,
        "turnover": 2.0,
        "pct_chg": (close / preclose - 1) * 100,
    }


def fake_snapshot():
    rows = [
        _snap_row("600001", "涨停股", 10.0, 11.0, high=11.0, low=10.1, amount=9e8),
        _snap_row("600002", "炸板股", 10.0, 10.4, high=11.0, low=10.2, amount=8e8),
        _snap_row("600003", "跌停股", 10.0, 9.0, high=9.6, low=9.0, amount=7e8),
        _snap_row("600004", "普通涨", 10.0, 10.5, high=10.6, low=10.0, amount=6e8),
        _snap_row("600005", "普通股", 10.0, 10.1, high=10.2, low=10.0, amount=5e8),
        _snap_row("300001", "创业涨停", 10.0, 12.0, high=12.0, low=10.2, amount=4e8),
        _snap_row("600006", "ST测试", 10.0, 10.5, high=10.5, low=10.0, amount=3e8),
        _snap_row("ABC", "非法代码", 10.0, 10.2),
        _snap_row("600009", "停牌股", 10.0, 0.0),
    ]
    return pd.DataFrame(rows)


def _seed_common(db: Database):
    basic = pd.DataFrame(
        [
            {"code": code, "name": name, "industry": "半导体"}
            for code, name in (
                ("600001", "涨停股"), ("600002", "炸板股"), ("600003", "跌停股"),
                ("600004", "普通涨"), ("600005", "普通股"), ("600006", "ST测试"),
                ("300001", "创业涨停"),
            )
        ]
    )
    db.upsert("stock_basic", basic, ["code", "name", "industry"])
    db.upsert(
        "theme_registry",
        pd.DataFrame(
            [
                {"theme_code": "BK001", "theme_name": "机器人", "source": "eastmoney", "is_active": True},
                {"theme_code": "BK002", "theme_name": "半导体", "source": "eastmoney", "is_active": True},
            ]
        ),
        ["theme_code", "theme_name", "source", "is_active"],
    )
    members = [
        ("600001", "BK001", "机器人", True),
        ("600002", "BK001", "机器人", False),
        ("600004", "BK001", "机器人", False),
        ("600005", "BK001", "机器人", False),
        ("600006", "BK001", "机器人", False),
        ("600003", "BK002", "半导体", False),
        ("300001", "BK002", "半导体", False),
    ]
    db.upsert(
        "stock_theme_membership",
        pd.DataFrame(
            [
                {
                    "code": code, "theme_code": theme_code, "theme_name": theme_name,
                    "source": "eastmoney", "is_primary": primary, "quality": "snapshot",
                }
                for code, theme_code, theme_name, primary in members
            ]
        ),
        ["code", "theme_code", "theme_name", "source", "is_primary", "quality"],
    )
    db.upsert(
        "stock_daily_features",
        pd.DataFrame(
            [
                {"date": PREV, "code": "600001", "boards": 2},
                {"date": PREV, "code": "600002", "boards": 3},
            ]
        ),
        ["date", "code", "boards"],
    )
    db.upsert("market_daily", pd.DataFrame([{"date": PREV, "zt_count": 40}]), ["date", "zt_count"])


def _patch_snapshot(monkeypatch, frame):
    monkeypatch.setattr(intraday_sync.sina_snapshot, "snapshot", lambda force=False: frame.copy())


def test_compute_snapshot_metrics_limits_and_boards():
    df = intraday_sync.compute_snapshot_metrics(
        fake_snapshot(), {"600001": 2, "600002": 3, "600003": 1}
    )
    assert len(df) == 7
    rows = df.set_index("code")

    assert bool(rows.loc["600001", "is_zt"])
    assert int(rows.loc["600001", "boards"]) == 3

    assert bool(rows.loc["600002", "is_broken"])
    assert not bool(rows.loc["600002", "is_zt"])
    # 炸板保留昨日板数，不虚增
    assert int(rows.loc["600002", "boards"]) == 3

    assert bool(rows.loc["600003", "is_dt"])
    assert int(rows.loc["600003", "boards"]) == 0

    assert not bool(rows.loc["600004", "is_zt"])
    assert int(rows.loc["600004", "boards"]) == 0

    # 创业板 20cm
    assert bool(rows.loc["300001", "is_zt"])
    assert int(rows.loc["300001", "boards"]) == 1

    # ST 5cm 涨停
    assert bool(rows.loc["600006", "is_zt"])
    assert int(rows.loc["600006", "boards"]) == 1

    assert df["theme"].eq("").all()
    assert df["theme_code"].eq("").all()
    # 非法代码与停牌（价格 0）被过滤
    assert "ABC" not in rows.index
    assert "600009" not in rows.index


def test_sync_intraday_snapshot_persists_and_is_idempotent(tmp_db, monkeypatch):
    _seed_common(tmp_db)
    _patch_snapshot(monkeypatch, fake_snapshot())
    cfg = load_config()

    ts = f"{DAY} 10:05:00"
    first = intraday_sync.sync_intraday_snapshot(tmp_db, cfg, ts=ts, force=True)
    assert "error" not in first
    assert first["zt_count"] == 3
    assert first["dt_count"] == 1
    assert first["broken_count"] == 1

    market = tmp_db.query("SELECT * FROM intraday_market WHERE ts = ?", (ts,))
    assert len(market) == 1
    assert int(market.iloc[0]["prev_zt_count"]) == 40
    assert round(float(market.iloc[0]["zt_ratio"]), 4) == pytest.approx(0.075)
    assert market.iloc[0]["stage_est"] == "降温"

    themes = tmp_db.query("SELECT * FROM intraday_theme WHERE ts = ?", (ts,))
    assert len(themes) == 2
    top = themes.sort_values("strength", ascending=False).iloc[0]
    assert top["theme_code"] == "BK001"
    assert int(top["zt_count"]) == 2
    assert int(top["broken_count"]) == 1

    snapshots = tmp_db.query("SELECT * FROM intraday_snapshots WHERE ts = ?", (ts,))
    assert len(snapshots) == 7
    assert set(snapshots["code"].astype(str)) >= {"600001", "600002", "600003"}
    assert snapshots.loc[snapshots["code"] == "600001", "theme"].iloc[0] == "机器人"

    # 同一 ts 重复写入：行数不变（先删后写）
    first_rows = {
        table: int(tmp_db.query(f"SELECT COUNT(*) AS n FROM {table}").iloc[0]["n"])
        for table in ("intraday_market", "intraday_theme", "intraday_snapshots")
    }
    second = intraday_sync.sync_intraday_snapshot(tmp_db, cfg, ts=ts, force=True)
    assert second["snapshots_written"] == first["snapshots_written"]
    after_rows = {
        table: int(tmp_db.query(f"SELECT COUNT(*) AS n FROM {table}").iloc[0]["n"])
        for table in ("intraday_market", "intraday_theme", "intraday_snapshots")
    }
    assert after_rows == first_rows


def test_sync_saves_all_rows_on_full_flag(tmp_db, monkeypatch):
    rows = []
    for i in range(260):
        code = f"60{i:04d}"
        if i < 3:
            rows.append(_snap_row(code, f"涨停{i}", 10.0, 11.0, high=11.0, amount=1e9))
        elif i == 3:
            rows.append(_snap_row(code, "炸板", 10.0, 10.4, high=11.0, amount=1e9))
        elif i == 4:
            rows.append(_snap_row(code, "跌停", 10.0, 9.0, amount=1e9))
        else:
            rows.append(_snap_row(code, f"普通{i}", 10.0, 10.1, amount=1e5))
    _patch_snapshot(monkeypatch, pd.DataFrame(rows))
    cfg = load_config()

    normal = intraday_sync.sync_intraday_snapshot(
        tmp_db, cfg, ts=f"{DAY} 09:33:00", force=True
    )
    assert normal["snapshots_written"] == 200  # 活跃股 + 成交额 Top 200
    full = intraday_sync.sync_intraday_snapshot(
        tmp_db, cfg, ts=f"{DAY} 09:31:00", force=True, full=True
    )
    assert full["snapshots_written"] == 260


def test_intraday_quotes_and_three_minute_bars(tmp_db, monkeypatch):
    _seed_common(tmp_db)
    _patch_snapshot(monkeypatch, fake_snapshot())
    intraday_sync.sync_intraday_snapshot(
        tmp_db, load_config(), ts=f"{DAY} 10:05:00", force=True
    )

    quotes = tmp_db.query("SELECT * FROM intraday_quotes WHERE date = ?", (DAY,))
    assert len(quotes) == 7  # 过滤非法代码与停牌后剩余股票
    assert set(quotes["code"]) == {"600001", "600002", "600003", "600004", "600005", "600006", "300001"}

    bars = intraday_sync.intraday_bars(tmp_db, "600001", DAY)
    assert len(bars) == 1
    row = bars.iloc[0]
    assert row["open"] == pytest.approx(11.0)
    assert row["high"] == pytest.approx(11.0)
    assert row["low"] == pytest.approx(11.0)
    assert row["close"] == pytest.approx(11.0)


def test_market_status_and_session_guard(tmp_db, monkeypatch):
    assert intraday_sync.market_status(tmp_db, dt.datetime(2026, 11, 7, 10, 0, tzinfo=TZ)) == "休市"
    assert intraday_sync.market_status(tmp_db, dt.datetime(2026, 11, 3, 9, 0, tzinfo=TZ)) == "未开盘"
    assert intraday_sync.market_status(tmp_db, dt.datetime(2026, 11, 3, 9, 20, tzinfo=TZ)) == "集合竞价"
    assert intraday_sync.market_status(tmp_db, dt.datetime(2026, 11, 3, 10, 0, tzinfo=TZ)) == "交易中"
    assert intraday_sync.market_status(tmp_db, dt.datetime(2026, 11, 3, 12, 0, tzinfo=TZ)) == "午间休市"
    assert intraday_sync.market_status(tmp_db, dt.datetime(2026, 11, 3, 16, 0, tzinfo=TZ)) == "已收盘"

    assert intraday_sync.is_intraday_session(tmp_db, dt.datetime(2026, 11, 3, 10, 0, tzinfo=TZ))
    assert not intraday_sync.is_intraday_session(tmp_db, dt.datetime(2026, 11, 3, 12, 0, tzinfo=TZ))

    # 非交易日非 force 调用直接跳过，不抓取
    monkeypatch.setattr(intraday_sync, "now_cn", lambda: dt.datetime(2026, 11, 7, 10, 0, tzinfo=TZ))
    result = intraday_sync.sync_intraday_snapshot(tmp_db, load_config())
    assert result["skipped"] is True
    assert result["reason"] == "休市"
    assert tmp_db.count("intraday_market") == 0


def test_sync_returns_error_when_provider_fails(tmp_db, monkeypatch):
    def _boom(force=False):
        raise RuntimeError("网络失败")

    monkeypatch.setattr(intraday_sync.sina_snapshot, "snapshot", _boom)
    result = intraday_sync.sync_intraday_snapshot(
        tmp_db, load_config(), ts=f"{DAY} 10:00:00", force=True
    )
    assert "网络失败" in result["error"]


def _seed_close_rows(db: Database, date: str, bars: int, features: int):
    db.upsert(
        "daily_bars",
        pd.DataFrame(
            [{"code": f"60{i:04d}", "date": date, "close": 10.0} for i in range(bars)]
        ),
        ["code", "date", "close"],
    )
    db.upsert(
        "stock_daily_features",
        pd.DataFrame(
            [{"date": date, "code": f"60{i:04d}", "boards": 0, "is_zt": False} for i in range(features)]
        ),
        ["date", "code", "boards", "is_zt"],
    )
    db.upsert("market_daily", pd.DataFrame([{"date": date, "zt_count": 30}]), ["date", "zt_count"])
    db.upsert(
        "theme_daily",
        pd.DataFrame([{"date": date, "theme": "机器人", "zt_count": 3}]),
        ["date", "theme", "zt_count"],
    )


def test_verify_close_complete_ok(tmp_db):
    _seed_close_rows(tmp_db, PREV, 10, 10)
    _seed_close_rows(tmp_db, DAY, 10, 10)

    result = intraday_sync.verify_close_complete(tmp_db, DAY)
    assert result["ok"] is True
    assert result["retried"] is False
    assert result["ratios"]["bars_ratio"] == 1.0
    assert result["ratios"]["feat_ratio"] == 1.0
    assert result["counts"]["market_daily"] == 1
    assert result["counts"]["theme_daily"] == 1

    raw = tmp_db.get_state(f"close_complete_{DAY}")
    payload = json.loads(raw)
    assert payload["ok"] is True
    assert payload["counts"]["daily_bars"] == 10
    assert payload["retried"] is False


def test_verify_close_complete_incomplete_and_retry(tmp_db, monkeypatch):
    _seed_close_rows(tmp_db, PREV, 10, 10)
    _seed_close_rows(tmp_db, DAY, 2, 2)

    result = intraday_sync.verify_close_complete(tmp_db, DAY)
    assert result["ok"] is False
    assert result["ratios"]["bars_ratio"] == pytest.approx(0.2)

    calls: list[str] = []

    def _fake_sync(db, date, with_pools=True):
        calls.append("sync_daily")
        return {"date": date}

    monkeypatch.setattr("qd.sync.daily_sync.sync_daily", _fake_sync)
    monkeypatch.setattr(
        "qd.sync.feature_build.build_features",
        lambda db, cfg, start=None, end=None: calls.append("build_features") or {},
    )
    monkeypatch.setattr(
        "qd.predict.planner.make_plan",
        lambda db, cfg, date=None, write=True: calls.append("make_plan") or {},
    )

    retried = intraday_sync.verify_close_complete(tmp_db, DAY, retry=True, cfg={})
    assert retried["retried"] is True
    assert calls == ["sync_daily", "build_features", "make_plan"]
    assert retried["ok"] is False  # 假同步未补数据
    assert json.loads(tmp_db.get_state(f"close_complete_{DAY}"))["retried"] is True
