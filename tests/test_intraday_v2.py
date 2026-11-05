"""盘中 3 分钟富化：唯一主因、题材聚合不重复计数、降级与幂等。"""

from __future__ import annotations

import pandas as pd
import pytest

from qd.config import load_config
from qd.providers import ths_limit_pool
from qd.sync import intraday_sync
from qd.store.db import Database

DAY = "2026-11-03"
PREV = "2026-11-02"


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


def fake_snapshot() -> pd.DataFrame:
    return pd.DataFrame(
        [
            _snap_row("600001", "机器人A", 10.0, 11.0, amount=1e8),
            _snap_row("600002", "机器人B", 10.0, 11.0, amount=9e8),
            _snap_row("600003", "半导体C", 10.0, 11.0, amount=2e8),
            _snap_row("600004", "炸板D", 10.0, 10.4, high=11.0, amount=3e8),
            _snap_row("600005", "跌停E", 10.0, 9.0, amount=4e8),
            _snap_row("600006", "普通F", 10.0, 10.5, amount=5e8),
        ]
    )


def fake_pool() -> pd.DataFrame:
    """3 只涨停：2 只同一主因（机器人），1 只半导体设备。"""
    return pd.DataFrame(
        [
            {
                "code": "600001", "name": "机器人A", "reason_raw": "机器人+减速器",
                "first_seal_time": "09:35:00", "last_seal_time": "09:35:00",
                "seal_amount": 5e8, "open_count": 0, "boards": 2, "boards_desc": "2天2板",
                "limit_type": "换手板", "seal_success_rate": 0.9,
                "float_market_cap": 2e9, "turnover_rate": 3.0, "close": 11.0, "pct_chg": 10.0,
            },
            {
                "code": "600002", "name": "机器人B", "reason_raw": "机器人",
                "first_seal_time": "10:10:00", "last_seal_time": "10:10:00",
                "seal_amount": 1e8, "open_count": 0, "boards": 2, "boards_desc": "2天2板",
                "limit_type": "换手板", "seal_success_rate": 0.8,
                "float_market_cap": 1e9, "turnover_rate": 4.0, "close": 11.0, "pct_chg": 10.0,
            },
            {
                "code": "600003", "name": "半导体C", "reason_raw": "半导体设备",
                "first_seal_time": "09:45:00", "last_seal_time": "09:45:00",
                "seal_amount": 2e8, "open_count": 0, "boards": 1, "boards_desc": "首板",
                "limit_type": "换手板", "seal_success_rate": 0.7,
                "float_market_cap": 1.5e9, "turnover_rate": 2.0, "close": 11.0, "pct_chg": 10.0,
            },
        ],
        columns=ths_limit_pool.COLUMNS,
    )


def _seed(db: Database) -> None:
    db.upsert(
        "stock_basic",
        pd.DataFrame(
            [
                {"code": code, "name": name, "industry": industry}
                for code, name, industry in (
                    ("600001", "机器人A", "专用设备"),
                    ("600002", "机器人B", "专用设备"),
                    ("600003", "半导体C", "半导体"),
                    ("600004", "炸板D", "计算机"),
                    ("600005", "跌停E", "医药"),
                    ("600006", "普通F", "公用事业"),
                )
            ]
        ),
        ["code", "name", "industry"],
    )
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
    db.upsert(
        "stock_theme_membership",
        pd.DataFrame(
            [
                {"code": "600001", "theme_code": "BK001", "theme_name": "机器人",
                 "source": "eastmoney", "is_primary": True, "quality": "snapshot"},
                {"code": "600002", "theme_code": "BK001", "theme_name": "机器人",
                 "source": "eastmoney", "is_primary": False, "quality": "snapshot"},
                {"code": "600003", "theme_code": "BK002", "theme_name": "半导体",
                 "source": "eastmoney", "is_primary": False, "quality": "snapshot"},
            ]
        ),
        ["code", "theme_code", "theme_name", "source", "is_primary", "quality"],
    )
    db.upsert(
        "stock_daily_features",
        pd.DataFrame(
            [
                {"date": PREV, "code": "600001", "boards": 1},
                {"date": PREV, "code": "600002", "boards": 1},
            ]
        ),
        ["date", "code", "boards"],
    )


def _patch_snapshot(monkeypatch, frame: pd.DataFrame) -> None:
    monkeypatch.setattr(intraday_sync.sina_snapshot, "snapshot", lambda force=False: frame.copy())


def _patch_pool(monkeypatch, func) -> None:
    monkeypatch.setattr(intraday_sync.ths_limit_pool, "pool", func)


def test_theme_rows_unique_primary_no_duplicate_count():
    metrics = intraday_sync.compute_snapshot_metrics(fake_snapshot(), {"600001": 1, "600002": 1})
    metrics["theme"] = ["机器人", "机器人", "半导体设备", "", "", ""]
    metrics["theme_code"] = ["机器人", "机器人", "半导体设备", "", "", ""]
    metrics["seal_amount"] = [5e8, 1e8, 2e8, 0.0, 0.0, 0.0]
    metrics["float_market_cap"] = [2e9, 1e9, 1.5e9, 0.0, 0.0, 0.0]
    metrics["first_seal_time"] = ["09:35:00", "10:10:00", "09:45:00", "", "", ""]

    rows = intraday_sync._theme_rows(metrics, DAY, f"{DAY} 10:05:00")

    by_code = rows.set_index("theme_code")
    assert int(by_code.loc["机器人", "zt_count"]) == 2
    assert int(by_code.loc["半导体设备", "zt_count"]) == 1
    # 同一股票只进入一个题材，涨停家数总和等于全市场涨停数
    assert int(rows["zt_count"].sum()) == int(metrics["is_zt"].sum()) == 3
    assert len(rows[rows["zt_count"] > 0]) == 2
    # 封单/流通市值优先于成交额（600002 成交额更大但封单占比更低）
    assert by_code.loc["机器人", "leader_code"] == "600001"
    assert int(by_code.loc["未归类", "broken_count"]) == 1
    assert by_code.loc["未归类", "zt_count"] == 0
    assert bool(rows["intraday_estimate"].all())
    assert set(rows["confidence"]) == {"snapshot"}


def test_intraday_sync_ths_reason_exact_and_leader(tmp_db, monkeypatch):
    _seed(tmp_db)
    _patch_snapshot(monkeypatch, fake_snapshot())
    _patch_pool(monkeypatch, lambda date, limit=200: fake_pool())

    result = intraday_sync.sync_intraday_snapshot(
        tmp_db, load_config(), ts=f"{DAY} 10:05:00", force=True
    )
    assert "error" not in result

    themes = tmp_db.query("SELECT * FROM intraday_theme WHERE ts = '2026-11-03 10:05:00'")
    by_name = themes.set_index("theme_name")
    robot = by_name.loc["机器人"]
    assert int(robot["zt_count"]) == 2
    assert robot["leader_code"] == "600001"
    assert robot["confidence"] == "exact"
    assert bool(robot["intraday_estimate"]) is True
    assert int(themes["zt_count"].sum()) == 3
    assert int(themes[themes["zt_count"] > 0].shape[0]) == 2

    # 无 THS 原因的炸板股不强行塞进概念题材
    snapshots = tmp_db.query("SELECT * FROM intraday_snapshots WHERE ts = '2026-11-03 10:05:00'")
    broken = snapshots.set_index("code").loc["600004"]
    assert str(broken["theme"]) == ""
    assert str(broken["theme_code"]) == ""


def test_intraday_sync_ths_failure_falls_back_snapshot(tmp_db, monkeypatch):
    _seed(tmp_db)
    _patch_snapshot(monkeypatch, fake_snapshot())

    def _boom(date, limit=200):
        raise RuntimeError("network down")

    _patch_pool(monkeypatch, _boom)
    result = intraday_sync.sync_intraday_snapshot(
        tmp_db, load_config(), ts=f"{DAY} 10:05:00", force=True
    )
    assert "error" not in result

    themes = tmp_db.query("SELECT * FROM intraday_theme WHERE ts = '2026-11-03 10:05:00'")
    assert set(themes["confidence"].astype(str)) == {"snapshot"}
    assert bool(themes["intraday_estimate"].all()) is True
    assert set(themes["theme_code"].astype(str)) >= {"BK001", "BK002"}
    assert int(themes["zt_count"].sum()) <= int(result["zt_count"])


def test_intraday_sync_same_ts_idempotent(tmp_db, monkeypatch):
    _seed(tmp_db)
    _patch_snapshot(monkeypatch, fake_snapshot())
    _patch_pool(monkeypatch, lambda date, limit=200: fake_pool())
    ts = f"{DAY} 10:05:00"

    first = intraday_sync.sync_intraday_snapshot(tmp_db, load_config(), ts=ts, force=True)
    counts = {
        table: int(tmp_db.query(f"SELECT COUNT(*) AS n FROM {table}").iloc[0]["n"])
        for table in ("intraday_market", "intraday_theme", "intraday_snapshots")
    }
    second = intraday_sync.sync_intraday_snapshot(tmp_db, load_config(), ts=ts, force=True)
    after = {
        table: int(tmp_db.query(f"SELECT COUNT(*) AS n FROM {table}").iloc[0]["n"])
        for table in ("intraday_market", "intraday_theme", "intraday_snapshots")
    }
    assert first["theme_written"] == second["theme_written"]
    assert after == counts
