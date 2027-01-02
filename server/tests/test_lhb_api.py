"""按股票、席位、游资标签研究同一批披露。"""

from __future__ import annotations

from datetime import datetime
from threading import Event

import pytest
import yaml
from fastapi.testclient import TestClient

from qd.api import jobs, routes_lhb
from qd.api.app import create_app
from qd.config import CONFIG_DIR
from qd.features import lhb
from qd.store.db import Database
from qd.sync import lhb_sync


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db = Database(str(tmp_path / "api.duckdb"))
    db.init_schema()
    monkeypatch.setattr(routes_lhb, "get_database", lambda: db)
    monkeypatch.setattr(lhb_sync, "now_cn", lambda: datetime(2025, 1, 10, 14))
    monkeypatch.setattr(lhb, "_defaults", lambda: {
        ("甲营业部", "测试游资"): {
            "seat": "甲营业部", "alias": "测试游资", "valid_from": None, "valid_to": None,
            "enabled": True, "builtin": True, "edited": False, "source": "", "note": "",
        },
    })
    db.execute("""
        INSERT INTO trade_calendar VALUES ('2025-01-02'), ('2025-01-03'), ('2025-01-06'),
            ('2025-01-07'), ('2025-01-08'), ('2025-01-09'), ('2025-01-10');
        INSERT INTO lhb_board VALUES
          ('2025-01-02','000001','测试','daily','振幅',10,5,1000,300,700),
          ('2025-01-02','000001','测试','multi','偏离',10,5,3000,400,2600),
          ('2025-01-03','000001','测试','daily','换手',5,0,300,400,-100);
        INSERT INTO lhb_seat VALUES
          ('2025-01-02','000001','daily','甲营业部',1,2,200,100,100),
          ('2025-01-02','000001','daily','乙营业部',NULL,1,50,130,-80),
          ('2025-01-02','000001','multi','甲营业部',2,NULL,800,0,800),
          ('2025-01-03','000001','daily','甲营业部',NULL,1,0,100,-100);
        INSERT INTO daily_bars (date,code,close,trade_status) VALUES
          ('2025-01-02','000001',10,'normal'), ('2025-01-03','000001',5,'normal'),
          ('2025-01-06','000001',4,'suspended'), ('2025-01-07','000001',6,'normal'),
          ('2025-01-09','000001',7,'normal'), ('2025-01-10','000001',8,'normal');
        INSERT INTO adj_factors (date,code,factor) VALUES
          ('2025-01-02','000001',1), ('2025-01-03','000001',2), ('2025-01-06','000001',2),
          ('2025-01-07','000001',2), ('2025-01-10','000001',2)
    """)
    return TestClient(create_app())


RANGE = {"start": "2025-01-02", "end": "2025-01-06", "kind": "alias"}


def test_board_and_date_sensitive_mapping(client):
    data = client.get("/api/lhb/board").json()
    assert data["closed"] == "2025-01-09" and data["date"] == "2025-01-03"
    assert data["rows"][0]["seats"][0]["aliases"] == ["测试游资"]
    key = {"seat": "甲营业部", "alias": "测试游资"}
    assert client.put("/api/lhb/mapping", json={**key, "valid_to": "2025-01-02"}).is_success
    assert not client.get("/api/lhb/board").json()["rows"][0]["seats"][0]["aliases"]
    rows = client.get("/api/lhb/board?day=2025-01-02").json()["rows"]
    assert len(rows) == 2
    daily = next(r for r in rows if r["period"] == "daily")
    assert daily["seats"][0]["aliases"] == ["测试游资"] and daily["seats"][1]["buy_rank"] is None
    assert client.get("/api/lhb/ranking", params=RANGE).json()["rows"][0]["appearances"] == 1
    client.put("/api/lhb/mapping", json={**key, "enabled": False})
    assert client.get("/api/lhb/ranking", params=RANGE).json()["rows"] == []
    client.delete("/api/lhb/mapping", params=key)
    assert client.get("/api/lhb/ranking", params=RANGE).json()["rows"][0]["appearances"] == 2


def test_history_aggregation_uses_exact_trading_days(client):
    client.put("/api/lhb/mapping", json={"seat": "乙营业部", "alias": "测试游资"})
    client.put("/api/lhb/mapping", json={"seat": "甲营业部", "alias": "同席另一个标签"})
    ranking = client.get("/api/lhb/ranking", params=RANGE).json()
    assert ranking["covered"] == 2 and ranking["missing"] == ["2025-01-06"]
    params = {**RANGE, "subject": "测试游资"}
    response = client.get("/api/lhb/history", params=params).json()
    assert [r["net"] for r in response["rows"]] == [-100, 20]
    summary = response["summary"]
    assert summary["net"] == -80 and summary["appearances"] == 2 and summary["stocks"] == 1
    assert summary["ret1"] == {"count": 1, "mean": 0, "positive_pct": 0}
    assert summary["ret3"]["mean"] == pytest.approx(20)
    assert summary["ret5"] == {"count": 0, "mean": None, "positive_pct": None}
    for extra, net in [
        ({"kind": "stock", "subject": "000001"}, 600),
        ({"kind": "seat", "subject": "甲营业部"}, 0),
        ({"period": "multi"}, 800), ({"direction": "buy"}, 20), ({"direction": "sell"}, -100),
    ]:
        assert client.get("/api/lhb/history", params={**params, **extra}).json()["summary"]["net"] == net


def test_invalid_and_empty_inputs(client):
    mapping = {"seat": "测试营业部", "alias": "自定义"}
    for item in [{"seat": "机构专用"}, {"alias": "  "}, {"source": "javascript:alert()"},
                 {"valid_from": "2025-01-03", "valid_to": "2025-01-02"}]:
        assert client.put("/api/lhb/mapping", json={**mapping, **item}).is_client_error
    params = {**RANGE, "subject": "未上榜"}
    assert client.get("/api/lhb/history", params=params).json()["summary"]["appearances"] == 0
    assert client.get("/api/lhb/history", params={**params, "period": "both"}).status_code == 422
    assert client.get("/api/lhb/history", params={**params, "end": "2025-01-10"}).status_code == 400
    assert client.post("/api/lhb/sync", json={"start": "2025-01-04", "end": "2025-01-05"}).status_code == 400


def test_sync_job_lock_and_cancel(client, monkeypatch):
    running, release, stopped = Event(), Event(), Event()
    monkeypatch.setattr(jobs, "_JOBS", {})

    def sync(*args, progress, should_stop, **kwargs):
        progress({"completed": 1, "total": 3})
        running.set()
        release.wait(timeout=5)
        if should_stop():
            stopped.set()
        return {"status": "cancelled"}

    monkeypatch.setattr(routes_lhb, "sync_lhb", sync)
    try:
        assert client.post("/api/lhb/sync", json=RANGE).is_success and running.wait(timeout=5)
        assert client.post("/api/lhb/sync", json=RANGE).status_code == 409
        assert client.get("/api/lhb/sync").json()["completed"] == 1
        assert client.delete("/api/lhb/sync").json()["stopping"]
    finally:
        release.set()
    assert stopped.wait(timeout=5)


def test_builtin_links_are_distinct_and_traceable():
    source = yaml.safe_load((CONFIG_DIR / "lhb_seats.yaml").read_text(encoding="utf-8"))
    links = lhb._defaults()
    assert len(source) == len(links) > 0
    for link in links.values():
        parsed = routes_lhb.Mapping(**link)
        assert parsed.source.startswith("https://") and parsed.note.strip()
        assert not (parsed.valid_from and parsed.valid_to and parsed.valid_from > parsed.valid_to)


def test_missing_seats_make_whole_day_incomplete(client):
    db = routes_lhb.get_database()
    db.execute("DELETE FROM lhb_seat WHERE period='multi'")
    data = client.get("/api/lhb/ranking", params=RANGE).json()
    assert data["covered"] == 1
    assert data["missing"] == ["2025-01-02", "2025-01-06"]


def test_builtin_seat_labels_follow_disclosed_names():
    labels = lhb._defaults()
    assert ("国泰海通证券股份有限公司总部", "量化常用") in labels
    assert ("开源证券股份有限公司西安西大街证券营业部", "量化打板") in labels
    assert ("方正证券股份有限公司重庆金开大道证券营业部", "金开大道") in labels
    assert {"量化常用", "古北路"} <= {
        alias for seat, alias in labels if seat == "中信证券股份有限公司上海分公司"
    }
    assert not any("机构专用" in seat or "股通专用" in seat for seat, _ in labels)


def test_hithink_explicit_lookup_only(client, monkeypatch):
    provider = routes_lhb.hithink_lhb
    monkeypatch.delenv("HITHINK_FINANCE_API_KEY", raising=False)
    calls = []

    def lookup(day, kind):
        calls.append((day, kind))
        return {"date": day, "kind": kind, "rows": []}

    monkeypatch.setattr(provider, "fetch_board", lookup)
    path = "/api/lhb/hithink"
    params = {"day": "2025-01-02", "kind": "org"}
    assert not client.get("/api/lhb/board").json()["hithink_configured"]
    assert client.get(path, params=params).status_code == 503
    monkeypatch.setenv("HITHINK_FINANCE_API_KEY", "test-only")
    board = client.get("/api/lhb/board").json()
    assert board["hithink_configured"] and "test-only" not in str(board)
    for invalid in [{"day": "2025-01-04"}, {"day": "2025-01-10"}, {"kind": "other"}]:
        assert client.get(path, params={**params, **invalid}).is_client_error
    assert calls == []
    assert client.get(path, params=params).json()["kind"] == "org"
    assert calls == [("2025-01-02", "org")]
    assert client.get("/api/lhb/board").json() == board
