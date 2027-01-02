"""盘中接口：status/history/themes/stocks 结构与 health 扩展。"""

from __future__ import annotations

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from qd.api import deps
from qd.api.app import create_app
from qd.config import load_config

DAY = "2026-11-03"
TS1 = f"{DAY} 10:00:00"
TS2 = f"{DAY} 10:03:00"

MARKET_COLS = [
    "date", "ts", "zt_count", "dt_count", "broken_count", "up_count", "down_count",
    "flat_count", "total_amount", "seal_rate", "broken_rate", "max_board", "heat",
    "stage_est", "prev_zt_count", "zt_ratio",
]
THEME_COLS = [
    "date", "ts", "theme_code", "theme_name", "zt_count", "broken_count", "max_board",
    "leader_code", "leader_pct", "strength", "momentum", "theme_state",
]
SNAPSHOT_COLS = [
    "date", "ts", "code", "name", "price", "pct_chg", "open", "high", "low", "preclose",
    "volume", "amount", "turnover", "is_zt", "is_broken", "is_dt", "boards",
    "theme", "theme_code",
]


@pytest.fixture()
def client(tmp_path, monkeypatch):
    cfg = load_config()
    cfg["app"]["db_path"] = str(tmp_path / "intraday_api.duckdb")
    monkeypatch.setattr("qd.api.deps.load_config", lambda: cfg)
    deps.get_config.cache_clear()
    deps._READY.clear()
    try:
        yield TestClient(create_app())
    finally:
        deps.get_config.cache_clear()
        deps._READY.clear()


def _market_row(ts: str, zt: int, heat: float) -> dict:
    return {
        "date": DAY, "ts": ts, "zt_count": zt, "dt_count": 3, "broken_count": 4,
        "up_count": 2100, "down_count": 1600, "flat_count": 100, "total_amount": 1.1e12,
        "seal_rate": 0.5, "broken_rate": 0.5, "max_board": 5, "heat": heat,
        "stage_est": "延续", "prev_zt_count": 40, "zt_ratio": round(zt / 40, 4),
    }


def _seed():
    db = deps.get_database()
    db.upsert(
        "intraday_market",
        pd.DataFrame([_market_row(TS1, 8, 40.0), _market_row(TS2, 12, 55.0)], columns=MARKET_COLS),
        MARKET_COLS,
    )
    db.upsert(
        "intraday_theme",
        pd.DataFrame(
            [
                {"date": DAY, "ts": TS2, "theme_code": "BK001", "theme_name": "机器人",
                 "zt_count": 5, "broken_count": 1, "max_board": 3, "leader_code": "600001",
                 "leader_pct": 10.0, "strength": 58.0, "momentum": 2, "theme_state": "加强"},
                {"date": DAY, "ts": TS2, "theme_code": "BK002", "theme_name": "半导体",
                 "zt_count": 2, "broken_count": 0, "max_board": 1, "leader_code": "600003",
                 "leader_pct": 10.0, "strength": 26.0, "momentum": 0, "theme_state": "观察"},
            ],
            columns=THEME_COLS,
        ),
        THEME_COLS,
    )
    db.upsert(
        "intraday_snapshots",
        pd.DataFrame(
            [
                {"date": DAY, "ts": TS2, "code": "600001", "name": "龙头", "price": 11.0,
                 "pct_chg": 10.0, "open": 10.0, "high": 11.0, "low": 10.0, "preclose": 10.0,
                 "volume": 1e6, "amount": 1e9, "turnover": 3.0, "is_zt": True,
                 "is_broken": False, "is_dt": False, "boards": 3, "theme": "机器人",
                 "theme_code": "BK001"},
                {"date": DAY, "ts": TS2, "code": "600002", "name": "炸板", "price": 10.4,
                 "pct_chg": 4.0, "open": 10.0, "high": 11.0, "low": 10.2, "preclose": 10.0,
                 "volume": 1e6, "amount": 8e8, "turnover": 2.0, "is_zt": False,
                 "is_broken": True, "is_dt": False, "boards": 2, "theme": "机器人",
                 "theme_code": "BK001"},
                {"date": DAY, "ts": TS2, "code": "600003", "name": "大跌", "price": 9.3,
                 "pct_chg": -7.0, "open": 10.0, "high": 10.0, "low": 9.3, "preclose": 10.0,
                 "volume": 1e6, "amount": 5e8, "turnover": 1.5, "is_zt": False,
                 "is_broken": False, "is_dt": False, "boards": 0, "theme": "半导体",
                 "theme_code": "BK002"},
            ],
            columns=SNAPSHOT_COLS,
        ),
        SNAPSHOT_COLS,
    )


def test_intraday_empty(client):
    for path in ("/api/intraday/status", "/api/intraday/history",
                 "/api/intraday/themes", "/api/intraday/stocks"):
        resp = client.get(path)
        assert resp.status_code == 200, (path, resp.text[:200])
        body = resp.json()
        assert body["available"] is False
    assert client.get("/api/intraday/status").json()["themes"] == []


def test_status_structure(client):
    _seed()
    body = client.get(f"/api/intraday/status?date={DAY}").json()
    assert body["date"] == DAY
    assert body["available"] is True
    assert body["ts"] == TS2
    assert {"market_status", "next_sync", "market", "themes", "stocks"} <= set(body)
    assert body["market"]["zt_count"] == 12
    assert body["market"]["stage_est"] == "延续"

    assert len(body["themes"]) == 2
    assert body["themes"][0]["theme_code"] == "BK001"
    assert len(body["stocks"]) == 3
    assert body["stocks"][0]["code"] == "600001"

    # 不传 date 默认今天；当天无数据回退到最新盘中日期
    default = client.get("/api/intraday/status").json()
    assert default["date"] == DAY
    assert default["available"] is True


def test_history_structure(client):
    _seed()
    body = client.get(f"/api/intraday/history?date={DAY}").json()
    assert body["available"] is True
    assert [row["ts"] for row in body["rows"]] == [TS1, TS2]
    assert body["rows"][-1]["zt_count"] == 12
    assert {"ts", "zt_count", "dt_count", "broken_count", "up_count", "down_count",
            "total_amount", "heat", "stage_est", "zt_ratio"} <= set(body["rows"][0])


def test_themes_and_stocks_limit_and_order(client):
    _seed()
    themes = client.get(f"/api/intraday/themes?date={DAY}&limit=1").json()
    assert themes["available"] is True
    assert len(themes["themes"]) == 1
    assert themes["themes"][0]["theme_code"] == "BK001"

    stocks = client.get(f"/api/intraday/stocks?date={DAY}&limit=2").json()
    assert stocks["available"] is True
    assert [row["code"] for row in stocks["stocks"]] == ["600001", "600002"]

    empty = client.get(f"/api/intraday/themes?date={DAY}&limit=200").json()
    assert len(empty["themes"]) == 2


def test_health_intraday_fields(client):
    _seed()
    body = client.get("/api/health").json()
    assert body["latest"]["intraday"] == DAY
    assert body["intraday"]["date"] == DAY
    assert body["intraday"]["ts"] == TS2
    assert body["intraday"]["zt_count"] == 12
    assert body["intraday"]["dt_count"] == 3
    assert body["intraday"]["broken_count"] == 4
    assert body["intraday"]["total_amount"] == pytest.approx(1.1e12)
    assert {"market_status"} <= set(body["intraday"])
    for key in ("intraday_tick", "intraday_close", "close_verify"):
        assert key in body["last_jobs"]


def test_stock_quote_uses_latest_tick_until_daily_close(client, monkeypatch):
    from datetime import datetime

    monkeypatch.setattr("qd.api.routes_intraday.now_cn", lambda: datetime.fromisoformat(TS2))
    db = deps.get_database()
    path = "/api/intraday/quote?code=600001"
    assert client.get(path).json()["available"] is False
    db.execute("INSERT INTO daily_bars (date, code, close) VALUES ('2026-11-02','600001',10)")
    assert client.get(path).json()["price"] == 10
    db.execute("INSERT INTO intraday_quotes (date, ts, code, price, pct_chg, amount) VALUES "
               "(?, ?, '600001', 10.1, 1, 1000), (?, ?, '600001', 10.2, 2, 2000), "
               "(?, ?, '600002', 9, -10, 800)", (DAY, TS1, DAY, TS2, DAY, TS2))
    row = client.get(path).json()
    assert row["price"] == 10.2
    assert row["ts"] == TS2
    assert row["source"] == "intraday"
    assert row["amount"] == 2000
    db.execute("INSERT INTO daily_bars (date, code, close) VALUES (?, '600001', 10.3)", (DAY,))
    assert client.get(path).json()["price"] == 10.3


def test_status_flags_late_and_incomplete_ticks_only_for_live_requests(client, monkeypatch):
    from datetime import datetime
    from qd.api import routes_intraday

    _seed()
    now = datetime.fromisoformat(f"{DAY} 10:10:00+08:00")
    monkeypatch.setattr(routes_intraday, "now_cn", lambda: now)
    current = client.get("/api/intraday/status").json()
    assert current["stale"] is True
    assert current["next_sync"].endswith("10:12")
    db = deps.get_database()
    db.execute("UPDATE intraday_market SET ts = ?, expected = 100, missing = 3 WHERE ts = ?",
               (f"{DAY} 10:09:00", TS2))
    current = client.get("/api/intraday/status").json()
    assert current["stale"] is False
    assert current["partial"] is True
    assert current["market"]["missing"] == 3
    monkeypatch.setattr(routes_intraday, "now_cn", lambda: now.replace(hour=12))
    assert client.get("/api/intraday/status").json()["stale"] is False


def test_search_reads_current_price_even_when_basic_info_cached(client, monkeypatch):
    from datetime import datetime

    monkeypatch.setattr("qd.api.routes_stocks.now_cn", lambda: datetime.fromisoformat(TS2))
    db = deps.get_database()
    db.execute("INSERT INTO stock_basic (code, name) VALUES ('600001', '普通股')")
    db.execute("INSERT INTO daily_bars (date, code, close) VALUES ('2026-11-02','600001',10)")
    for ts, price in [(TS1, 10.1), (TS2, 10.2)]:
        db.execute("INSERT INTO intraday_quotes (date, ts, code, price) VALUES (?, ?, '600001', ?)",
                   (DAY, ts, price))
        row = client.get("/api/stocks/search?q=600001").json()["items"][0]
        assert row["last_close"] == 10
        assert row["quote"]["price"] == price
        assert row["quote"]["ts"] == ts
