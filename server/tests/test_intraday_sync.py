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
    """测试不联网：默认 THS 涨停池为空，走概念主题材回退；指数实时报价同样置空。"""
    monkeypatch.setattr(
        intraday_sync.ths_limit_pool,
        "pool",
        lambda date, limit=200: pd.DataFrame(columns=intraday_sync.ths_limit_pool.COLUMNS),
    )
    monkeypatch.setattr(
        intraday_sync.sina_snapshot,
        "index_quote",
        lambda symbols: pd.DataFrame(columns=["code", "name", "open", "preclose", "close"]),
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


def test_sync_intraday_indices_persists_and_is_idempotent(tmp_db, monkeypatch):
    frame = pd.DataFrame(
        [
            {"code": "sh000001", "name": "上证指数", "open": 3200.0, "preclose": 3200.0, "close": 3232.0},
            {"code": "sz399001", "name": "深证成指", "open": 10500.0, "preclose": 10500.0, "close": 10395.0},
            {"code": "sz399006", "name": "创业板指", "open": 2100.0, "preclose": 2100.0, "close": 2102.1},
            # open 为空/0 时用昨收兜底
            {"code": "sh000688", "name": "科创50", "open": 0.0, "preclose": 900.0, "close": 909.0},
        ]
    )
    monkeypatch.setattr(
        intraday_sync.sina_snapshot, "index_quote", lambda symbols: frame.copy()
    )

    ts = f"{DAY} 10:05:00"
    assert intraday_sync.sync_intraday_indices(tmp_db, ts) == 4

    rows = tmp_db.query("SELECT * FROM intraday_index WHERE date = ? ORDER BY code", (DAY,))
    assert len(rows) == 4
    by_code = rows.set_index("code")
    assert set(by_code.index) == set(intraday_sync.INDEX_SYMBOLS)
    assert by_code.loc["sh000001", "pct_chg"] == pytest.approx(1.0)
    assert by_code.loc["sz399001", "pct_chg"] == pytest.approx(-1.0)
    assert by_code.loc["sz399006", "pct_chg"] == pytest.approx(0.1)
    assert by_code.loc["sh000688", "open"] == pytest.approx(900.0)
    assert by_code.loc["sh000688", "ts"] == ts

    # 同一 ts 重复调用：主键幂等，行数不翻倍
    assert intraday_sync.sync_intraday_indices(tmp_db, ts) == 4
    assert tmp_db.count("intraday_index") == 4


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


def test_intraday_tick_persists_limit_reason(tmp_db, monkeypatch):
    _seed_common(tmp_db)
    _patch_snapshot(monkeypatch, fake_snapshot())
    pool = pd.DataFrame(
        [
            {
                "code": "600001", "name": "涨停股", "reason_raw": "机器人+减速器",
                "first_seal_time": "09:35:00", "last_seal_time": "09:35:00",
                "seal_amount": 1.2e8, "open_count": 0, "boards": 3,
                "boards_desc": "3连板", "limit_type": "涨停", "seal_success_rate": 0.9,
                "float_market_cap": 5e9, "turnover_rate": 8.0, "close": 11.0, "pct_chg": 10.0,
            }
        ],
        columns=intraday_sync.ths_limit_pool.COLUMNS,
    )
    monkeypatch.setattr(
        intraday_sync.ths_limit_pool, "pool", lambda date, limit=200: pool.copy()
    )

    result = intraday_sync.sync_intraday_snapshot(
        tmp_db, load_config(), ts=f"{DAY} 10:05:00", force=True
    )
    assert "error" not in result
    assert result["reason_source"] == "ths_intraday"

    rows = tmp_db.query("SELECT * FROM stock_limit_reason WHERE date = ?", (DAY,))
    assert len(rows) == 1
    assert rows.iloc[0]["code"] == "600001"
    assert rows.iloc[0]["source"] == "ths_intraday"
    assert rows.iloc[0]["reason_raw"] == "机器人+减速器"


def test_intraday_zt_frame_returns_only_limit_up_rows(tmp_db):
    _seed_common(tmp_db)
    ts = f"{DAY} 10:00:00"
    snapshots = pd.DataFrame(
        [
            {
                "date": DAY, "ts": ts, "code": "600001", "name": "涨停股",
                "price": 11.0, "pct_chg": 10.0, "open": 11.0, "high": 11.0, "low": 10.9,
                "preclose": 10.0, "volume": 1e6, "amount": 9e8, "turnover": 3.0,
                "is_zt": True, "is_broken": False, "is_dt": False, "boards": 2,
                "theme": "机器人", "theme_code": "BK001",
            },
            {
                "date": DAY, "ts": ts, "code": "300001", "name": "创业涨停",
                "price": 12.0, "pct_chg": 20.0, "open": 10.2, "high": 12.0, "low": 10.2,
                "preclose": 10.0, "volume": 1e6, "amount": 4e8, "turnover": 4.0,
                "is_zt": True, "is_broken": False, "is_dt": False, "boards": 1,
                "theme": "半导体", "theme_code": "BK002",
            },
            {
                "date": DAY, "ts": ts, "code": "600002", "name": "普通股",
                "price": 10.1, "pct_chg": 1.0, "open": 10.0, "high": 10.2, "low": 9.9,
                "preclose": 10.0, "volume": 1e6, "amount": 5e8, "turnover": 2.0,
                "is_zt": False, "is_broken": False, "is_dt": False, "boards": 0,
                "theme": "机器人", "theme_code": "BK001",
            },
        ],
        columns=intraday_sync.SNAPSHOT_COLS,
    )
    tmp_db.upsert("intraday_snapshots", snapshots, intraday_sync.SNAPSHOT_COLS)
    tmp_db.upsert(
        "stock_limit_reason",
        pd.DataFrame(
            [
                {
                    "date": DAY, "code": "600001", "name": "涨停股",
                    "reason_raw": "机器人+减速器", "reason_tags": '["机器人", "减速器"]',
                    "primary_theme_id": "T001", "primary_theme_name": "机器人",
                    "source": "ths_intraday", "confidence": "exact",
                    "seal_amount": 1.2e8, "first_seal_time": "09:35:00",
                    "float_market_cap": 5e9, "boards": 3,
                }
            ]
        ),
        [
            "date", "code", "name", "reason_raw", "reason_tags",
            "primary_theme_id", "primary_theme_name", "source", "confidence",
            "seal_amount", "first_seal_time", "float_market_cap", "boards",
        ],
    )

    frame = intraday_sync.intraday_zt_frame(tmp_db, DAY)
    assert list(frame.columns) == intraday_sync.ZT_FRAME_COLS
    assert len(frame) == 2
    rows = frame.set_index("code")
    row = rows.loc["600001"]
    assert row["industry"] == "半导体"
    assert bool(row["is_zt"]) is True
    assert bool(row["is_one_word"]) is True
    assert row["primary_theme"] == "机器人"
    assert row["reason_raw"] == "机器人+减速器"
    assert row["reason_confidence"] == "exact"
    assert int(row["ths_boards"]) == 3

    # 当日无 stock_limit_reason 行：ths_boards 回退快照 boards，主因回退快照 theme
    fallback = rows.loc["300001"]
    assert int(fallback["boards"]) == 1
    assert int(fallback["ths_boards"]) == 1
    assert fallback["primary_theme"] == "半导体"
    assert fallback["reason_raw"] == ""
    assert fallback["reason_confidence"] == ""

    # 无数据日期返回带固定列名的空帧
    empty = intraday_sync.intraday_zt_frame(tmp_db, PREV)
    assert empty.empty
    assert list(empty.columns) == intraday_sync.ZT_FRAME_COLS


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


def test_quiet_stock_keeps_updating_between_full_ticks(tmp_db, monkeypatch):
    from qd.features.core_roles import _intraday_feature_rows
    from qd.features.theme_bars import _intraday_rows

    frame = pd.DataFrame([
        _snap_row(str(600000 + i), "普通股", 10, 10.01, amount=1e8 - i)
        for i in range(201)
    ])
    code = "600200"
    _patch_snapshot(monkeypatch, frame)
    cfg = load_config()
    intraday_sync.sync_intraday_snapshot(tmp_db, cfg, ts=f"{DAY} 10:00:00", force=True)
    frame.loc[200, ["close", "high", "volume", "amount"]] = [10.1, 10.2, 1e6 + 80, 1e8 - 199.5]
    result = intraday_sync.sync_intraday_snapshot(tmp_db, cfg, ts=f"{DAY} 10:03:00", force=True)
    assert result["snapshots_written"] == 200
    assert result["quotes_written"] == 201
    bars = intraday_sync.intraday_bars(tmp_db, code, DAY)
    assert bars["close"].tolist() == [10.01, 10.1]
    assert bars["volume"].tolist() == [1e6, 80]
    assert _intraday_feature_rows(tmp_db, [code], DAY)[code]["close"] == 10.1
    assert _intraday_rows(tmp_db, DAY, [code])[code]["high"] == 10.2


def test_partial_sina_repairs_only_missing_eligible_codes(tmp_db, monkeypatch):
    _seed_common(tmp_db)
    tmp_db.execute("INSERT INTO stock_basic(code, board, out_date) VALUES "
                   "('600007', 'sh', '2020-01-01'), ('830001', 'bj', ''), "
                   "('600008', 'sh', '')")
    tmp_db.execute("UPDATE stock_basic SET list_date = '2027-01-01' WHERE code = '600008'")
    frame = fake_snapshot()
    frame.loc[1, "high"] = 0
    _patch_snapshot(monkeypatch, frame.iloc[[0, 0, 1, 3, 4, 5, 6]])
    calls = []

    def fallback(codes):
        calls.append(codes)
        # 备用源多返回一个重叠代码，主源有效价格优先
        return fake_snapshot().iloc[:3].assign(close=[10.1, 10.4, 9])

    monkeypatch.setattr(intraday_sync.tencent_snapshot, "snapshot", fallback)
    result = intraday_sync.sync_intraday_snapshot(tmp_db, {}, ts=f"{DAY} 10:03:00", force=True)
    assert calls == [["600002", "600003"]]
    assert result["source"] == "sina+tencent"
    assert result["quotes_written"] == 7
    assert result["repaired"] == 2
    assert result["missing"] == 0
    assert result["zt_count"] == 3


def test_partial_repair_failure_keeps_primary_and_reports_gap(tmp_db, monkeypatch):
    _seed_common(tmp_db)
    _patch_snapshot(monkeypatch, fake_snapshot().iloc[:6])

    def unavailable(codes):
        raise RuntimeError("备用源断开")

    monkeypatch.setattr(intraday_sync.tencent_snapshot, "snapshot", unavailable)
    result = intraday_sync.sync_intraday_snapshot(tmp_db, {}, ts=f"{DAY} 10:03:00", force=True)
    assert result["quotes_written"] == 6
    assert result["missing"] == 1
    assert result["repaired"] == 0


def test_live_theme_cache_refreshes_after_new_tick(tmp_db, monkeypatch):
    from qd.features.theme_cluster import _price_history, zt_frame

    _seed_common(tmp_db)
    _patch_snapshot(monkeypatch, fake_snapshot())
    assert zt_frame(tmp_db, DAY).empty
    intraday_sync.sync_intraday_snapshot(tmp_db, {}, ts=f"{DAY} 10:00:00", force=True)
    assert "600001" in set(zt_frame(tmp_db, DAY)["code"])
    assert _price_history(tmp_db, [DAY], ["600001"]).iloc[0]["close"] == 11
    frame = fake_snapshot()
    frame.loc[0, "close"] = 10.2
    _patch_snapshot(monkeypatch, frame)
    intraday_sync.sync_intraday_snapshot(tmp_db, {}, ts=f"{DAY} 10:03:00", force=True)
    assert "600001" not in set(zt_frame(tmp_db, DAY)["code"])
    assert _price_history(tmp_db, [DAY], ["600001"]).iloc[0]["close"] == 10.2


def test_sina_page_failure_keeps_other_pages_and_uses_backup(tmp_db, monkeypatch):
    provider = intraday_sync.sina_snapshot
    monkeypatch.setattr(provider, "_CACHE", {"ts": 0.0, "df": None})
    tmp_db.execute("INSERT INTO stock_basic(code, board) VALUES ('920001', 'bj'), ('600001', 'sh')")
    calls = []

    def page(n):
        if n == 1:
            return [{"code": "600001", "name": "甲", "trade": 10.2, "settlement": 10, "open": 10,
                     "high": 10.25, "low": 10, "volume": 100, "amount": 1020,
                     "turnoverratio": 0.03, "changepercent": 2}]
        if n == 2:
            raise TimeoutError("第二页失败")
        return []

    def backup(codes):
        calls.append(codes)
        return pd.DataFrame([_snap_row("920001", "乙", 10, 10.3)])

    monkeypatch.setattr(provider, "_fetch_page", page)
    monkeypatch.setattr(intraday_sync.tencent_snapshot, "snapshot", backup)
    result = intraday_sync.sync_intraday_snapshot(tmp_db, {}, ts=f"{DAY} 10:00:00", force=True)
    assert calls == [["920001"]]
    assert result["quotes_written"] == 2
    assert provider._CACHE["df"] is None


def test_tencent_bj_price_volume_and_stale_day(monkeypatch):
    from io import BytesIO

    provider = intraday_sync.tencent_snapshot
    monkeypatch.setattr(provider, "now_cn", lambda: dt.datetime.fromisoformat(f"{DAY} 10:03:10"), raising=False)

    def response(req, timeout):
        assert "bj920001" in req.full_url
        lines = []
        for code, ts in [("920001", "20261103100300"), ("600001", "20261102150000")]:
            fields = ["0"] * 50
            fields[1:7] = ["甲", code, "10.2", "10", "10", "123"]
            fields[30] = ts
            fields[33:35] = ["10.3", "10"]
            lines.append('v_x="' + "~".join(fields) + '";')
        return BytesIO("\n".join(lines).encode("gbk"))

    monkeypatch.setattr(provider.urllib.request, "urlopen", response)
    frame = provider.snapshot(["920001", "600001"])
    assert frame["code"].tolist() == ["920001"]
    assert frame.iloc[0]["volume"] == 12300


def test_replacing_tick_rolls_back_if_a_quote_insert_fails(tmp_db, monkeypatch):
    _patch_snapshot(monkeypatch, fake_snapshot())
    ts = f"{DAY} 10:00:00"
    intraday_sync.sync_intraday_snapshot(tmp_db, {}, ts=ts, force=True)
    tmp_db.execute("ALTER TABLE intraday_quotes RENAME COLUMN volume TO legacy_volume")
    _patch_snapshot(monkeypatch, fake_snapshot().iloc[:2])
    import duckdb

    with pytest.raises(duckdb.BinderException):
        intraday_sync.sync_intraday_snapshot(tmp_db, {}, ts=ts, force=True)
    assert tmp_db.count("intraday_snapshots") == tmp_db.count("intraday_quotes") == 7
    assert intraday_sync.latest_intraday(tmp_db, DAY)["zt_count"] == 3


def test_legacy_quote_migration_keeps_prior_prices_and_does_not_double_count_volume(tmp_db):
    tmp_db.execute("ALTER TABLE intraday_quotes DROP COLUMN volume")
    tmp_db.execute("INSERT INTO intraday_quotes(date, ts, code, price) VALUES (?, ?, '600001', 10.1)",
                   (DAY, f"{DAY} 10:03:00"))
    tmp_db.init_schema()
    tmp_db.init_schema()
    tmp_db.execute("INSERT INTO intraday_snapshots(date, ts, code, price, volume) VALUES "
                   "(?, ?, '600001', 10, 100), (?, ?, '600001', 10.2, 140)",
                   (DAY, f"{DAY} 10:00:00", DAY, f"{DAY} 10:06:00"))
    bars = intraday_sync.intraday_bars(tmp_db, "600001", DAY)
    assert bars["close"].tolist() == [10, 10.1, 10.2]
    assert bars["volume"].tolist() == [100, 0, 40]
