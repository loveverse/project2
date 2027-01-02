"""异动监控反算、滑动起点、重算、实际涨停价与跨行情日期。"""

from datetime import datetime

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from qd.api import routes_anomaly
from qd.api.app import create_app
from qd.features.anomaly_monitor import scan_market
from qd.features.deviation import BENCHMARK_INDEX_CODES


def _days(n):
    return pd.bdate_range("2026-09-01", periods=n).strftime("%Y-%m-%d").tolist()


def _seed(db, prices, index=None, names=None):
    n = len(next(iter(prices.values())))
    days = _days(n + 1)
    db.upsert("trade_calendar", pd.DataFrame({"date": days}))
    db.upsert("stock_basic", pd.DataFrame([
        {"code": code, "name": (names or {}).get(code, code), "list_date": "2022-04-06"}
        for code in prices
    ]))
    db.upsert("daily_bars", pd.DataFrame([
        {"code": code, "date": day, "close": price}
        for code, closes in prices.items() for day, price in zip(days, closes)
    ]))
    db.upsert("index_bars", pd.DataFrame([
        {"code": code, "date": day, "close": price}
        for code in BENCHMARK_INDEX_CODES
        for day, price in zip(days, (index or {}).get(code, [100] * n))
    ]))
    return datetime.fromisoformat(days[-2] + " 15:15:00")


def _rule(row, kind="normal"):
    return next(item for item in row["rules"] if item["kind"] == kind)


def test_shorter_window_wins_and_index_moves_price(tmp_db):
    now = _seed(tmp_db, {"600111": [10, 9.5, 10.45, 11.0]}, {"sh000002": [100, 102, 102, 103]})
    data = scan_market(tmp_db, now, "current")
    row, = data["rows"]
    r = _rule(row)
    # 最优为两日窗口，9.5 × (103 / 102 + 0.2) = 11.4931…，最低触发价 11.50。
    assert r["days"] == 2
    assert r["trigger_price"] == row["limit_price"] == 11.50
    assert r["trigger_pct"] == pytest.approx((11.50 / 10.45 - 1) * 100)
    assert r["remaining_pct"] == pytest.approx((11.50 / 11 - 1) * 100)
    assert not r["hit"]
    assert scan_market(tmp_db, now, "current", 2)["rows"] == []
    other, = scan_market(tmp_db, now, "current", 2, "600111")["rows"]
    assert not _rule(other)["reachable"]
    assert _rule(other)["trigger_price"] == 11.59


def test_exact_cent_and_no_reusing_previous_event(tmp_db):
    now = _seed(tmp_db, {"600111": [10, 11, 12], "600112": [10, 10.50, 11.0]})
    actual, = scan_market(tmp_db, now, "current")["rows"]
    assert _rule(actual)["hit"]
    assert _rule(actual)["remaining_pct"] == 0
    assert _rule(actual)["trigger_price"] == 12
    forecast = scan_market(tmp_db, now)
    assert forecast["mode"] == "next"
    assert forecast["base_date"] == _days(4)[2] and forecast["target_date"] == _days(4)[3]
    row, = forecast["rows"]
    assert row["code"] == "600112" and _rule(row)["trigger_price"] == 12
    recent, = scan_market(tmp_db, now, query="600111")["rows"]
    assert recent["events"] == 1 and not _rule(recent)["reachable"]
    assert _rule(recent)["days"] == 1


def test_severe_and_repeat_overlap_then_restart(tmp_db):
    # 每两日 21% 的区间涨幅。第八日能同时触发第四次普通异动和 10 日严重异动。
    now = _seed(tmp_db, {"600111": [10, 11, 12.10, 13.31, 14.64, 16.10, 17.71, 19.48, 21.42]})
    row, = scan_market(tmp_db, now, "current")["rows"]
    assert row["events"] == 3
    assert _rule(row, "repeat")["trigger_price"] == _rule(row)["trigger_price"] == 21.26
    assert _rule(row, "dev10")["trigger_price"] == 20
    assert _rule(row, "dev10")["days"] == 8
    next_row, = scan_market(tmp_db, now, query="600111")["rows"]
    assert next_row["events"] == 0
    assert _rule(next_row, "dev10")["days"] == 1
    assert not any(item["reachable"] for item in next_row["rules"])


def test_severe_30_days_compounds_not_sum(tmp_db):
    # 29 个交易日约 2.95 倍，并未触发 3 日或 10 日异动。
    prices = [round(10 * 2.95 ** (i / 29), 2) for i in range(30)]
    now = _seed(tmp_db, {"300111": prices})
    result, = scan_market(tmp_db, now)["rows"]
    severe = _rule(result, "dev30")
    assert severe["days"] == 30 and severe["trigger_price"] == 30
    assert severe["remaining_pct"] == pytest.approx(100 * (30 / 29.5 - 1))
    assert not _rule(result)["reachable"] and not _rule(result, "dev10")["reachable"]


def test_limits_st_ipo_delisting_and_benchmarks(tmp_db):
    names = {"600111": "*ST样例", "000111": "深样例", "300111": "ST创业", "688111": "科创",
             "600112": "新股", "600113": "样例退", "920111": "北证"}
    now = _seed(tmp_db, {code: [10, 11, 11.88] for code in names}, names=names)
    tmp_db.execute("UPDATE stock_basic SET list_date = '2026-09-01' WHERE code = '600112'")
    data = scan_market(tmp_db, now)
    assert data["scanned"] == 4
    rows = {row["code"]: row for row in data["rows"]}
    assert {r["benchmark"] for r in rows.values()} == {"上证A指", "深证A指", "创业板综指", "科创50"}
    for code in ("600111", "000111"):
        assert rows[code]["limit_price"] == 13.07
        assert _rule(rows[code])["trigger_price"] == 12
    for code in ("300111", "688111"):
        assert rows[code]["limit_price"] == 14.26
        assert _rule(rows[code])["trigger_price"] == 13


def test_suspension_and_ex_rights(tmp_db):
    now = _seed(tmp_db, {"600111": [20, 21, 21, 11]})
    tmp_db.execute("""
        UPDATE daily_bars SET trade_status = 'suspended' WHERE date = '2026-09-03';
        UPDATE daily_bars SET preclose = 10.50 WHERE date = '2026-09-04';
    """)
    row, = scan_market(tmp_db, now)["rows"]
    assert _rule(row)["trigger_price"] == 12
    assert _rule(row)["days"] == 3
    assert row["preclose"] == 11


def test_live_api_uses_one_snapshot_ignores_future_and_replays_close(tmp_db, monkeypatch):
    _seed(tmp_db, {"600111": [10, 11, 11, 12], "600112": [10, 10, 11, 12]})
    tmp_db.execute("""
        INSERT INTO intraday_quotes (date,ts,code,price,preclose) VALUES
          ('2026-09-03','2026-09-03 09:36:00','600112',11,10),
          ('2026-09-03','2026-09-03 09:39:00','600111',11.60,11),
          ('2026-09-03','2026-09-03 14:30:00','600111',12,11);
        INSERT INTO intraday_index (date,ts,code,close) VALUES
          ('2026-09-03','2026-09-03 09:39:00','sh000002',101);
    """)
    monkeypatch.setattr(routes_anomaly, "get_database", lambda: tmp_db)
    monkeypatch.setattr(routes_anomaly, "now_cn", lambda: datetime(2026, 9, 3, 9, 40))
    client = TestClient(create_app())
    path = "/api/anomaly/monitor"
    data = client.get(path).json()
    assert data["mode"] == "current" and data["source"] == "intraday"
    assert data["ts"].endswith("09:39:00") and data["scanned"] == 1
    row, = data["rows"]
    assert row["price"] == 11.60 and _rule(row)["trigger_price"] == 12.10
    assert row["index_pct"] == 1
    assert _rule(client.get(path, params={"index_pct": 0}).json()["rows"][0])["trigger_price"] == 12
    forecast = client.get(path, params={"mode": "next"}).json()
    assert forecast["base_date"] == "2026-09-03" and forecast["target_date"] == "2026-09-04"
    assert forecast["warnings"] and forecast["rows"][0]["preclose"] == 11.60
    assert _rule(forecast["rows"][0])["trigger_price"] == 12.10
    assert client.get(path + "?index_pct=nan").status_code == 422
    assert client.get(path + "?mode=other").status_code == 422
    assert client.get(path + "?q=不存在").json()["rows"] == []
    monkeypatch.setattr(routes_anomaly, "now_cn", lambda: datetime(2026, 9, 3, 16))
    assert client.get(path).json()["source"] == "daily"


def test_missing_benchmark_skips_board_and_targeted_repair(tmp_db, monkeypatch):
    from qd.sync import history_sync

    now = _seed(tmp_db, {"600111": [10, 11, 11.5], "000111": [10, 11, 11.5]})
    tmp_db.execute("DELETE FROM index_bars WHERE code = 'sh000002'")
    monkeypatch.setattr(routes_anomaly, "get_database", lambda: tmp_db)
    monkeypatch.setattr(routes_anomaly, "now_cn", lambda: now)
    client = TestClient(create_app())
    data = client.get("/api/anomaly/monitor").json()
    assert data["missing_indices"] == ["sh000002"]
    assert data["warnings"] and [r["code"] for r in data["rows"]] == ["000111"]

    def repair(db, code, start, end):
        assert code == "sh000002" and start == "2026-09-01" and end == "2026-09-03"
        db.execute("INSERT INTO index_bars (date,code,close) SELECT date, ?, 100 FROM trade_calendar WHERE date <= ?", (code, end))
        return 3

    monkeypatch.setattr(history_sync, "sync_index", repair)
    assert client.post("/api/anomaly/benchmarks").json()["updated"] == {"sh000002": 3}
    assert client.post("/api/anomaly/benchmarks").json()["updated"] == {}
    assert len(client.get("/api/anomaly/monitor").json()["rows"]) == 2


def test_missing_indices_never_assumed_flat_and_ignore_stale_ticks(tmp_db):
    _seed(tmp_db, {"600111": [10, 11]})
    tmp_db.execute("""
        INSERT INTO intraday_quotes (date,ts,code,price,preclose) VALUES
          ('2026-09-03','2026-09-03 10:30:00','600111',11.60,11);
        INSERT INTO intraday_index (date,ts,code,close) VALUES
          ('2026-09-03','2026-09-03 10:27:00','sh000002',100);
    """)
    now = datetime(2026, 9, 3, 10, 31)
    missing = scan_market(tmp_db, now)
    assert missing["pending_indices"] and missing["warnings"]
    assert not missing["rows"]
    assert len(scan_market(tmp_db, now, index_pct=0)["rows"]) == 1

    tmp_db.execute("DELETE FROM index_bars")
    empty = scan_market(tmp_db, now, index_pct=0)
    assert not empty["rows"] and len(empty["missing_indices"]) == 4


def test_excludes_unlisted_ipo_and_preserves_sixth_day(tmp_db):
    _seed(tmp_db, {"688111": [10, 14, 15, 16]}, names={"688111": "C测试"})
    tmp_db.execute("""
        UPDATE stock_basic SET list_date = '2026-09-01';
        INSERT INTO intraday_snapshots (date,ts,code,name,price,preclose) VALUES
          ('2026-09-07','2026-09-07 10:00:00','301111','N新股',28.50,7.20),
          ('2026-09-07','2026-09-07 10:00:00','688111','C测试',20,16);
        INSERT INTO intraday_index (date,ts,code,close) VALUES
          ('2026-09-07','2026-09-07 10:00:00','sh000688',100),
          ('2026-09-07','2026-09-07 10:00:00','sz399102',100);
    """)
    now = datetime(2026, 9, 7, 10, 1)
    assert scan_market(tmp_db, now, query="股")["scanned"] == 0
    assert scan_market(tmp_db, now, query="688111")["scanned"] == 0
    assert scan_market(tmp_db, now, "next", query="301111")["scanned"] == 0
    row, = scan_market(tmp_db, now, "next", query="688111")["rows"]
    assert _rule(row)["days"] == 1 and row["limit_price"] == 24


def test_no_data_and_no_crossing_a_missing_day(tmp_db):
    assert scan_market(tmp_db, datetime(2026, 9, 7))["warnings"]
    now = _seed(tmp_db, {"600111": [10, 11, 11, 11.7]})
    tmp_db.execute("DELETE FROM daily_bars WHERE date = '2026-09-03'")
    row, = scan_market(tmp_db, now, query="600111")["rows"]
    assert _rule(row)["days"] == 1
    assert not _rule(row)["reachable"]
