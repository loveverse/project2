"""工作台快照接口测试：区块完整、题材联动与空库降级。"""

from __future__ import annotations

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from qd.api.app import create_app
from qd.store.db import Database
from qd.utils.calendar import now_cn

DATE = "2026-11-06"
DATES = ["2026-11-02", "2026-11-03", "2026-11-04", "2026-11-05", "2026-11-06"]

FEATURE_COLS = [
    "date", "code", "name", "industry", "boards", "pct_chg", "amount",
    "is_zt", "is_broken", "is_one_word", "zt_5d", "zt_10d", "seal_quality",
]
REASON_COLS = [
    "date", "code", "name", "primary_theme_name", "float_market_cap",
    "first_seal_time", "seal_amount", "boards",
]


def _seed(db: Database) -> None:
    db.upsert(
        "market_daily",
        pd.DataFrame([
            {"date": day, "total_amount": 2.1e12, "stage": "发酵", "zt_count": 10}
            for day in DATES
        ]),
        ["date", "total_amount", "stage", "zt_count"],
    )
    features, reasons = [], []
    for index in range(10):
        code = f"60{index:04d}"
        features.append({
            "date": DATE, "code": code, "name": code, "industry": "C39计算机、通信和其他电子设备制造业",
            "boards": 3 if index == 0 else 1, "pct_chg": 10.0, "amount": 2e8,
            "is_zt": True, "is_broken": False, "is_one_word": False,
            "zt_5d": 2, "zt_10d": 2, "seal_quality": 0.8,
        })
        reasons.append({
            "date": DATE, "code": code, "name": code, "primary_theme_name": "机器人",
            "float_market_cap": 12e9, "first_seal_time": "09:40:00",
            "seal_amount": 1e7, "boards": 3 if index == 0 else 1,
        })
    db.upsert("stock_daily_features", pd.DataFrame(features), FEATURE_COLS)
    db.upsert("stock_limit_reason", pd.DataFrame(reasons), REASON_COLS)
    bars = []
    for index, day in enumerate(DATES):
        for code, base in (("sh000001", 3000.0), ("sz399006", 2000.0), ("sh000688", 1000.0)):
            bars.append({"code": code, "date": day, "close": base * (1 + index * 0.02)})
    db.upsert("index_bars", pd.DataFrame(bars), ["code", "date", "close"])


def _make_client(tmp_path, monkeypatch, seeded: bool = True):
    db = Database(str(tmp_path / "workbench.duckdb"))
    db.init_schema()
    if seeded:
        _seed(db)
    for module in (
        "qd.api.deps",
        "qd.api.routes_workbench",
        "qd.api.routes_market",
        "qd.api.routes_plan",
        "qd.api.routes_trading",
        "qd.api.routes_intraday",
    ):
        monkeypatch.setattr(f"{module}.get_database", lambda: db, raising=False)
    return TestClient(create_app()), db


def _client(tmp_path, monkeypatch, seeded: bool = True) -> TestClient:
    return _make_client(tmp_path, monkeypatch, seeded)[0]


def test_groups_endpoint(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    response = client.get(f"/api/workbench/groups?date={DATE}")
    assert response.status_code == 200
    data = response.json()
    assert data["date"] == DATE
    assert data["style"]["available"] is True
    assert data["theme_tree"]["available"] is True
    assert data["selected_theme"] == "机器人"
    assert data["core"]["available"] is True


def test_groups_before_first_sync(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch, seeded=False)
    response = client.get("/api/workbench/groups")
    assert response.status_code == 200
    data = response.json()
    assert data["date"] == ""
    assert data["style"]["available"] is False
    assert data["theme_tree"]["nodes"] == []
    assert data["selected_theme"] == ""


def test_snapshot_blocks(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    response = client.get(f"/api/workbench/snapshot?date={DATE}")
    assert response.status_code == 200
    data = response.json()
    assert data["date"] == DATE
    for key in ("market", "style", "theme_tree", "core", "plan", "portfolio", "intraday", "blocks"):
        assert key in data
    assert data["blocks"]["style"]["available"] is True
    assert data["style"]["style"] in ("科技主升", "微盘抱团", "混沌")
    assert data["theme_tree"]["available"] is True
    assert data["selected_theme"] == "机器人"
    assert data["core"]["available"] is True
    assert data["core"]["stocks"][0]["role"] in ("周期龙", "阶段龙", "涨幅龙")


def test_snapshot_theme_filter(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    response = client.get(f"/api/workbench/snapshot?date={DATE}&theme=不存在")
    assert response.status_code == 200
    data = response.json()
    assert data["selected_theme"] == "不存在"
    assert data["core"]["available"] is False
    assert data["blocks"]["core"]["available"] is False


def test_snapshot_empty_db(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch, seeded=False)
    response = client.get("/api/workbench/snapshot")
    assert response.status_code == 200
    data = response.json()
    assert data["blocks"]
    assert data["theme_tree"]["available"] is False
    assert data["core"]["available"] is False


def test_groups_default_today_when_trading(tmp_path, monkeypatch):
    client, db = _make_client(tmp_path, monkeypatch)
    today = now_cn().date().isoformat()
    db.upsert("trade_calendar", pd.DataFrame([{"date": today}]), ["date"])
    db.upsert(
        "intraday_market",
        pd.DataFrame([{"date": today, "ts": f"{today} 10:30:00", "zt_count": 5}]),
        ["date", "ts", "zt_count"],
    )

    response = client.get("/api/workbench/groups")
    assert response.status_code == 200
    data = response.json()
    assert data["date"] == today
    assert isinstance(data["live"], bool)
    assert isinstance(data["data_time"], str)
    assert isinstance(data["trading_status"], str)


def test_market_cycle_returns_intraday_indices_without_market_row(tmp_path, monkeypatch):
    client, db = _make_client(tmp_path, monkeypatch)
    today = now_cn().date().isoformat()
    db.upsert("trade_calendar", pd.DataFrame([{"date": today}]), ["date"])
    db.upsert(
        "intraday_market",
        pd.DataFrame([{"date": today, "ts": f"{today} 10:30:00", "zt_count": 5}]),
        ["date", "ts", "zt_count"],
    )
    ts = f"{today} 10:30:00"
    indices = [
        {
            "date": today, "ts": ts, "code": code, "name": name,
            "open": close - 10.0, "preclose": close - 10.0, "close": close, "pct_chg": pct,
        }
        for code, name, close, pct in (
            ("sh000001", "上证指数", 3688.054, 1.0),
            ("sz399001", "深证成指", 12000.0, -0.2),
            ("sz399006", "创业板指", 2500.0, 1.1),
            ("sh000688", "科创50", 1200.0, 0.3),
        )
    ]
    db.upsert("intraday_index", pd.DataFrame(indices), list(indices[0].keys()))

    response = client.get("/api/market/cycle")
    assert response.status_code == 200
    data = response.json()
    assert data["date"] == today
    assert data["available"] is False
    assert len(data["indices"]) == 4
    assert {row["code"] for row in data["indices"]} == {
        "sh000001", "sz399001", "sz399006", "sh000688",
    }


def test_market_cycle_prefers_official_index_bars_over_intraday(tmp_path, monkeypatch):
    client, db = _make_client(tmp_path, monkeypatch)
    today = now_cn().date().isoformat()
    db.upsert("trade_calendar", pd.DataFrame([{"date": today}]), ["date"])
    ts = f"{today} 14:57:00"
    db.upsert(
        "intraday_market",
        pd.DataFrame([{"date": today, "ts": ts, "zt_count": 5}]),
        ["date", "ts", "zt_count"],
    )
    specs = (
        ("sh000001", "上证指数"),
        ("sz399001", "深证成指"),
        ("sz399006", "创业板指"),
        ("sh000688", "科创50"),
    )
    intraday = [
        {
            "date": today, "ts": ts, "code": code, "name": name,
            "open": 3600.0, "preclose": 3600.0, "close": 3610.0, "pct_chg": 0.28,
        }
        for code, name in specs
    ]
    db.upsert("intraday_index", pd.DataFrame(intraday), list(intraday[0].keys()))

    official = [
        {"code": code, "date": today, "close": 3700.0, "preclose": 3650.0,
         "pct_chg": 1.37, "amount": 1.2e11}
        for code, _name in specs
    ]
    db.upsert(
        "index_bars",
        pd.DataFrame(official),
        ["code", "date", "close", "preclose", "pct_chg", "amount"],
    )

    response = client.get("/api/market/cycle")
    assert response.status_code == 200
    data = response.json()
    assert data["date"] == today
    assert len(data["indices"]) == 4
    # 收盘同步后以官方日线覆盖盘中值
    assert {row["close"] for row in data["indices"]} == {3700.0}
    assert {row["code"] for row in data["indices"]} == {code for code, _ in specs}


def test_groups_default_falls_back_when_not_trading(tmp_path, monkeypatch):
    client, db = _make_client(tmp_path, monkeypatch)
    # 日历非空但不含今天：判定为非交易日，回退最近交易日
    db.upsert("trade_calendar", pd.DataFrame([{"date": "2020-01-02"}]), ["date"])

    response = client.get("/api/workbench/groups")
    assert response.status_code == 200
    assert response.json()["date"] == DATE
