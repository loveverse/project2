"""内容数据卡接口测试：情绪、主线、联动分时与强势股聚合。"""

from __future__ import annotations

import datetime as dt

import pandas as pd
from fastapi.testclient import TestClient

from qd.api.app import create_app
from qd.store.db import Database

DAY = "2026-12-01"


def _ticks(day: str, start: str = "09:30", count: int = 82) -> list[str]:
    """生成 09:30~11:30、13:00~15:00 每 3 分钟的 ts 列表。"""
    base = dt.datetime.fromisoformat(f"{day} {start}:00")
    out: list[str] = []
    current = base
    while len(out) < count:
        minute = current.hour * 60 + current.minute
        if minute <= 11 * 60 + 30 or minute >= 13 * 60:
            out.append(current.strftime("%Y-%m-%d %H:%M:%S"))
        current += dt.timedelta(minutes=3)
    return out


def _client(tmp_path, monkeypatch, seeded: bool = True) -> tuple[TestClient, Database]:
    db = Database(str(tmp_path / "content.duckdb"))
    db.init_schema()
    if seeded:
        _seed(db)
    monkeypatch.setattr("qd.api.routes_content.get_database", lambda: db)
    return TestClient(create_app()), db


def _seed(db: Database, tick_count: int = 82) -> None:
    db.upsert(
        "market_daily",
        pd.DataFrame([{
            "date": DAY,
            "reason_mainline_theme": "机器人",
            "concept_mainline_theme": "人工智能",
            "mainline_theme": "C39计算机、通信和其他电子设备制造业",
            "stage": "升温",
            "heat": 80.0,
            "zt_count": 60,
            "dt_count": 10,
            "broken_count": 20,
            "max_board": 5,
            "promotion_rate_all": 0.25,
            "promotion_1to2": 0.3,
            "promotion_2to3": 0.2,
            "promotion_3to4plus": 0.1,
            "broken_rate": 0.2,
            "prev_zt_avg_ret": 1.5,
        }]),
        [
            "date", "reason_mainline_theme", "concept_mainline_theme", "mainline_theme",
            "stage", "heat", "zt_count", "dt_count", "broken_count", "max_board",
            "promotion_rate_all", "promotion_1to2", "promotion_2to3", "promotion_3to4plus",
            "broken_rate", "prev_zt_avg_ret",
        ],
    )
    db.upsert(
        "theme_mainline_daily",
        pd.DataFrame([
            {"date": DAY, "theme_id": "BK001", "theme_name": "机器人", "tier": "主线",
             "score": 85.0, "zt_count": 6, "max_board": 5},
            {"date": DAY, "theme_id": "BK002", "theme_name": "算力", "tier": "轮动",
             "score": 70.0, "zt_count": 3, "max_board": 2},
        ]),
        ["date", "theme_id", "theme_name", "tier", "score", "zt_count", "max_board"],
    )
    db.upsert(
        "theme_daily",
        pd.DataFrame([
            {"date": DAY, "theme": "机器人#BK001", "theme_code": "BK001", "theme_source": "concept",
             "zt_count": 6, "max_board": 5, "heat": 90.0, "cycle_stage": "发酵",
             "theme_days": 3, "theme_state": "发酵"},
            {"date": DAY, "theme": "算力#BK002", "theme_code": "BK002", "theme_source": "concept",
             "zt_count": 3, "max_board": 2, "heat": 60.0, "cycle_stage": "启动",
             "theme_days": 2, "theme_state": "启动"},
        ]),
        ["date", "theme", "theme_code", "theme_source", "zt_count", "max_board",
         "heat", "cycle_stage", "theme_days", "theme_state"],
    )
    db.upsert(
        "theme_role_daily",
        pd.DataFrame([
            {"date": DAY, "theme_id": "BK001", "code": "600001", "name": "龙头股份",
             "role": "题材龙", "role_rank": 1},
            {"date": DAY, "theme_id": "BK001", "code": "000002", "name": "中军科技",
             "role": "中军/容量核心", "role_rank": 2},
            {"date": DAY, "theme_id": "BK001", "code": "300003", "name": "补涨电子",
             "role": "补涨", "role_rank": 3},
        ]),
        ["date", "theme_id", "code", "name", "role", "role_rank"],
    )
    db.upsert(
        "stock_daily_features",
        pd.DataFrame([
            {"date": DAY, "code": "600001", "name": "龙头股份", "close": 11.0,
             "pct_chg": 10.0, "boards": 5, "is_zt": True, "is_broken": False,
             "is_one_word": False, "amount": 5e8, "theme": "机器人#BK001", "industry": "机器人"},
            {"date": DAY, "code": "000002", "name": "中军科技", "close": 22.0,
             "pct_chg": 7.0, "boards": 2, "is_zt": True, "is_broken": False,
             "is_one_word": False, "amount": 9e8, "theme": "机器人#BK001", "industry": "机器人"},
            {"date": DAY, "code": "300003", "name": "补涨电子", "close": 15.0,
             "pct_chg": 20.0, "boards": 1, "is_zt": True, "is_broken": False,
             "is_one_word": False, "amount": 3e8, "theme": "机器人#BK001", "industry": "机器人"},
        ]),
        ["date", "code", "name", "close", "pct_chg", "boards", "is_zt", "is_broken",
         "is_one_word", "amount", "theme", "industry"],
    )

    ticks = _ticks(DAY, count=tick_count)
    offset = 82 - tick_count
    db.upsert(
        "intraday_market",
        pd.DataFrame([{"date": DAY, "ts": ts, "zt_count": 50, "stage_est": "升温"}
                      for ts in ticks]),
        ["date", "ts", "zt_count", "stage_est"],
    )
    db.upsert(
        "intraday_theme",
        pd.DataFrame([{
            "date": DAY, "ts": ts, "theme_code": "BK001", "theme_name": "机器人",
            "zt_count": 6, "broken_count": 1, "max_board": 5, "leader_pct": 10.0,
            "strength": 70.0 + offset, "momentum": 1, "theme_state": "加强",
        } for ts in ticks]),
        ["date", "ts", "theme_code", "theme_name", "zt_count", "broken_count",
         "max_board", "leader_pct", "strength", "momentum", "theme_state"],
    )
    db.upsert(
        "intraday_index",
        pd.DataFrame([{
            "date": DAY, "ts": ts, "code": "sh000001", "name": "上证指数", "pct_chg": 0.5,
        } for ts in ticks]),
        ["date", "ts", "code", "name", "pct_chg"],
    )
    quote_rows = []
    for code in ("600001", "000002", "300003"):
        for ts in ticks:
            quote_rows.append({
                "date": DAY, "ts": ts, "code": code, "price": 10.0,
                "pct_chg": 5.0, "amount": 1e8, "theme_code": "BK001",
            })
    db.upsert(
        "intraday_quotes",
        pd.DataFrame(quote_rows),
        ["date", "ts", "code", "price", "pct_chg", "amount", "theme_code"],
    )


def test_daily_review_full(tmp_path, monkeypatch):
    client, _ = _client(tmp_path, monkeypatch)
    response = client.get(f"/api/content/daily-review?date={DAY}")
    assert response.status_code == 200
    data = response.json()

    assert data["date"] == DAY
    assert data["available"] is True
    assert data["missing"] == []
    assert data["dataQuality"]["intradayComplete"] is True
    assert data["dataQuality"]["intradayTicks"] == 82

    assert data["sentiment"]["ztCount"] == 60
    assert data["sentiment"]["promotionRatePercent"] == 25.0
    assert data["sentiment"]["prevZtAvgRetPercent"] == 1.5

    assert data["mainline"]["themeName"] == "机器人"
    assert data["mainline"]["tier"] == "主线"
    assert data["mainline"]["cycleStage"] == "发酵"
    assert data["mainline"]["ztCount"] == 6
    assert [item["themeName"] for item in data["secondaryMainlines"]] == ["算力"]

    assert data["intraday"]["themeName"] == "机器人"
    assert len(data["intraday"]["points"]) == 82
    assert data["intraday"]["points"][0]["time"] == "09:30"

    stocks = data["strongStocks"]
    assert [stock["code"] for stock in stocks] == ["600001", "000002", "300003"]
    assert [stock["roleGroup"] for stock in stocks] == ["龙头", "中军", "补涨"]
    assert stocks[0]["symbol"] == "sh600001"
    assert stocks[1]["symbol"] == "sz000002"
    assert len(stocks[0]["intraday"]) == 82


def test_daily_review_incomplete_intraday(tmp_path, monkeypatch):
    db = Database(str(tmp_path / "content-partial.duckdb"))
    db.init_schema()
    _seed(db, tick_count=10)
    monkeypatch.setattr("qd.api.routes_content.get_database", lambda: db)
    client = TestClient(create_app())

    data = client.get(f"/api/content/daily-review?date={DAY}").json()
    assert data["available"] is True
    assert data["dataQuality"]["intradayComplete"] is False
    assert data["dataQuality"]["intradayTicks"] == 10
    assert "11:00" in data["dataQuality"]["missingCheckpoints"]


def test_daily_review_missing_market(tmp_path, monkeypatch):
    client, _ = _client(tmp_path, monkeypatch, seeded=False)
    response = client.get(f"/api/content/daily-review?date={DAY}")
    assert response.status_code == 200
    data = response.json()
    assert data["date"] == DAY
    assert data["available"] is False
    assert "market" in data["missing"]
    assert data["strongStocks"] == []
