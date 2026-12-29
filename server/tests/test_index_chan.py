"""指数缠论接口测试：合成锯齿数据、非法代码与空库降级。"""

from __future__ import annotations

from datetime import timedelta

import pandas as pd
from fastapi.testclient import TestClient

from qd.api.app import create_app

BAR_COLS = [
    "code", "date", "open", "high", "low", "close", "preclose", "pct_chg", "amount",
]


def _zigzag_closes() -> list[float]:
    """6 涨 / 5 跌交替的锯齿序列，共 40 根，保证形成顶底分型与笔。"""
    legs = [15.0] * 6 + [-15.0] * 5 + [15.0] * 6 + [-15.0] * 5
    legs += [15.0] * 6 + [-15.0] * 5 + [15.0] * 7
    closes = [3000.0]
    for delta in legs[:-1]:
        closes.append(closes[-1] + delta)
    return closes


def _seed_zigzag(db) -> list[str]:
    first_day = pd.Timestamp("2023-01-03")
    closes = _zigzag_closes()
    rows = []
    dates = []
    preclose = closes[0]
    for index, close in enumerate(closes):
        day = (first_day + timedelta(days=index)).strftime("%Y-%m-%d")
        dates.append(day)
        rows.append({
            "code": "sh000001",
            "date": day,
            "open": close - 2,
            "high": close + 8,
            "low": close - 8,
            "close": close,
            "preclose": preclose,
            "pct_chg": round((close / preclose - 1) * 100, 4) if preclose else 0.0,
            "amount": 1.2e11,
        })
        preclose = close
    db.upsert("index_bars", pd.DataFrame(rows), BAR_COLS)
    return dates


def _client(tmp_db, monkeypatch) -> TestClient:
    for module in ("qd.api.deps", "qd.api.routes_market"):
        monkeypatch.setattr(f"{module}.get_database", lambda: tmp_db, raising=False)
    return TestClient(create_app())


def test_chan_returns_zigzag_structure(tmp_db, monkeypatch):
    dates = _seed_zigzag(tmp_db)
    client = _client(tmp_db, monkeypatch)

    response = client.get("/api/market/index/sh000001/chan")
    assert response.status_code == 200
    data = response.json()
    assert data["code"] == "sh000001"
    assert data["name"] == "上证指数"
    assert data["available"] is True
    assert data["bar_count"] == 40
    assert data["start"] == dates[0]
    assert data["end"] == dates[-1]
    assert data["algorithm"] == "chan_simplified"
    assert data["version"] == "v2"
    for key in (
        "fractals", "strokes", "segments", "zhongshu",
        "signals", "divergences", "summary",
    ):
        assert key in data
    assert len(data["fractals"]) > 0
    assert len(data["strokes"]) > 0


def test_chan_invalid_code_is_not_error(tmp_db, monkeypatch):
    client = _client(tmp_db, monkeypatch)

    response = client.get("/api/market/index/600000/chan")
    assert response.status_code == 200
    data = response.json()
    assert data["available"] is False
    assert data["bar_count"] == 0
    assert data["strokes"] == []
    assert data["data_note"]


def test_chan_empty_database_degrades(tmp_db, monkeypatch):
    client = _client(tmp_db, monkeypatch)

    response = client.get("/api/market/index/sh000001/chan")
    assert response.status_code == 200
    data = response.json()
    assert data["available"] is False
    assert data["bar_count"] == 0
    assert data["fractals"] == []
    assert data["data_note"]
