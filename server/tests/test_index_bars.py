"""指数日 K 接口测试：区间、最近 N 天、非法代码与盘中补当日 K。"""

from __future__ import annotations

from datetime import timedelta

import pandas as pd
from fastapi.testclient import TestClient

from qd.api.app import create_app
from qd.utils.calendar import now_cn

DATES = ["2026-11-03", "2026-11-04", "2026-11-05"]
BAR_COLS = [
    "code", "date", "open", "high", "low", "close", "preclose", "pct_chg", "amount",
]


def _seed_bars(db, dates: list[str] = DATES) -> None:
    rows = []
    for index, day in enumerate(dates):
        close = 3200.0 + index * 10
        rows.append({
            "code": "sh000001",
            "date": day,
            "open": close - 5,
            "high": close + 8,
            "low": close - 12,
            "close": close,
            "preclose": close - 10,
            "pct_chg": round((close / (close - 10) - 1) * 100, 4),
            "amount": 1.2e11,
        })
    db.upsert("index_bars", pd.DataFrame(rows), BAR_COLS)


def _client(tmp_db, monkeypatch) -> TestClient:
    for module in ("qd.api.deps", "qd.api.routes_market"):
        monkeypatch.setattr(f"{module}.get_database", lambda: tmp_db, raising=False)
    return TestClient(create_app())


def test_bars_range_returns_ascending_rows(tmp_db, monkeypatch):
    _seed_bars(tmp_db)
    client = _client(tmp_db, monkeypatch)

    response = client.get("/api/market/index/sh000001/bars?start=2026-11-03&end=2026-11-05")
    assert response.status_code == 200
    data = response.json()
    assert data["available"] is True
    assert data["code"] == "sh000001"
    assert data["name"] == "上证指数"
    assert data["source"] == "official"
    assert [row["date"] for row in data["rows"]] == DATES
    assert {"open", "high", "low", "close", "preclose", "pct_chg", "amount"} <= set(
        data["rows"][0]
    )


def test_bars_without_start_returns_latest_limit(tmp_db, monkeypatch):
    _seed_bars(tmp_db)
    client = _client(tmp_db, monkeypatch)

    response = client.get("/api/market/index/sh000001/bars?limit=2")
    assert response.status_code == 200
    data = response.json()
    assert data["available"] is True
    assert [row["date"] for row in data["rows"]] == DATES[-2:]
    assert data["rows"][-1]["close"] == 3220.0


def test_bars_invalid_code_is_not_error(tmp_db, monkeypatch):
    client = _client(tmp_db, monkeypatch)

    response = client.get("/api/market/index/600000/bars")
    assert response.status_code == 200
    data = response.json()
    assert data["available"] is False
    assert data["rows"] == []
    assert data["data_note"]


def test_bars_default_end_uses_intraday_when_today_missing(tmp_db, monkeypatch):
    """默认 end 取日线与盘中最大日期：仅昨日日线 + 今日盘中时也要补出当日 K。"""
    today = now_cn().date()
    yesterday = (today - timedelta(days=1)).isoformat()
    _seed_bars(tmp_db, [yesterday])
    tick = pd.DataFrame([{
        "date": today.isoformat(), "ts": f"{today.isoformat()} 14:57:00",
        "code": "sh000001", "name": "上证指数",
        "open": 3640.0, "preclose": 3600.0, "close": 3655.83, "pct_chg": 1.55,
    }])
    tmp_db.upsert("intraday_index", tick, list(tick.columns))
    client = _client(tmp_db, monkeypatch)

    response = client.get("/api/market/index/sh000001/bars?limit=5")
    assert response.status_code == 200
    data = response.json()
    assert data["available"] is True
    assert data["end"] == today.isoformat()
    assert data["source"] == "intraday"
    assert [row["date"] for row in data["rows"]] == [yesterday, today.isoformat()]
    last = data["rows"][-1]
    assert last["close"] == 3655.83
    assert last["high"] == 3655.83
    assert last["low"] == 3640.0


def test_bars_fills_today_from_intraday_when_missing(tmp_db, monkeypatch):
    _seed_bars(tmp_db, DATES[:2])
    today = now_cn().date().isoformat()
    ts = f"{today} 14:57:00"
    tick = pd.DataFrame([{
        "date": today, "ts": ts, "code": "sh000001", "name": "上证指数",
        "open": 3610.5, "preclose": 3600.0, "close": 3630.25, "pct_chg": 0.84,
    }])
    tmp_db.upsert("intraday_index", tick, list(tick.columns))
    client = _client(tmp_db, monkeypatch)

    response = client.get(f"/api/market/index/sh000001/bars?end={today}")
    assert response.status_code == 200
    data = response.json()
    assert data["available"] is True
    assert data["source"] == "intraday"
    last = data["rows"][-1]
    assert last["date"] == today
    assert last["close"] == 3630.25
    assert last["open"] == 3610.5
    assert last["high"] == 3630.25
    assert last["low"] == 3610.5
    assert last["preclose"] == 3600.0
    assert last["amount"] == 0
