"""找龙头榜单、分项对照与财报同步。所有行情和缓存均在临时目录。"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from threading import Barrier, Event
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from qd.api import jobs, routes_leaders
from qd.api.app import create_app
from qd.features.business import make_reports, match_revenue, summary_for
from qd.store.db import Database
from qd.sync import business_sync, daily_sync


URL = "/api/leaders"
DETAIL = f"{URL}/business/000001"


def item(name="印制电路板", revenue=125, pct=12.5, dimension="product",
         period="2024-06-30", announced="2024-08-20"):
    return {
        "name": name, "dimension": dimension, "revenue": revenue, "revenue_pct": pct,
        "report_date": period, "announced_at": announced, "total_revenue": 1000,
    }


@pytest.fixture
def db(tmp_path):
    database = Database(str(tmp_path / "leaders-api.duckdb"))
    database.init_schema()
    database.execute("""
        INSERT INTO trade_calendar VALUES ('2025-01-09'), ('2025-01-10'), ('2025-01-13');
        INSERT INTO stock_basic (code,name,industry) VALUES ('000001','甲','C35设备');
        INSERT INTO stock_theme_membership (code,theme_code,theme_name) VALUES
          ('000001','BK1','PCB概念'), ('000001','BK2','光伏');
        INSERT INTO daily_bars (date,code,close,pct_chg) VALUES
          ('2025-01-09','000001',11,10), ('2025-01-10','000001',10,-9.09),
          ('2025-01-13','000001',10.5,5);
    """)
    return database


@pytest.fixture
def fetch(monkeypatch):
    mock = Mock(return_value=[item(), item("太阳能光伏业务", 300, 30), item("设备", 0, 0, "industry")])
    monkeypatch.setattr(business_sync, "fetch_business", mock)
    return mock


@pytest.fixture
def client(db, tmp_path, monkeypatch, fetch):
    cfg = {"app": {"cache_dir": str(tmp_path)}, "universe": {"min_list_days": 20}}
    monkeypatch.setattr(routes_leaders, "get_database", lambda: db)
    monkeypatch.setattr(routes_leaders, "get_config", lambda: cfg)
    for module in (routes_leaders, business_sync, daily_sync):
        monkeypatch.setattr(module, "now_cn", lambda: datetime(2025, 1, 10, 14))
    monkeypatch.setattr(jobs, "_JOBS", {})
    with ThreadPoolExecutor(max_workers=1) as executor:
        monkeypatch.setattr(jobs, "_EXECUTOR", executor)
        # 不运行应用 lifespan，避免触发启动自检及调度器。
        yield TestClient(create_app())


def test_closed_trade_day_without_network_and_empty_data(client, db, fetch, monkeypatch):
    before = client.get(URL).json()
    assert before["date"] == before["closed"] == "2025-01-09"
    assert before["sync"]["status"] == "idle" and len(before["boards"]) == 3
    assert all(b["leaders"][0]["business"] is None for b in before["boards"])
    db.execute("DELETE FROM trade_calendar WHERE date = '2025-01-09'")
    assert client.get(URL).json()["date"] == "2025-01-09"
    monkeypatch.setattr(daily_sync, "now_cn", lambda: datetime(2025, 1, 10, 15))
    after = client.get(URL, params={"mode": "change"}).json()
    assert after["mode"] == "change" and after["date"] == after["closed"] == "2025-01-10"
    db.execute("DELETE FROM daily_bars WHERE date <= '2025-01-10'")
    empty = client.get(URL).json()
    assert empty["date"] == "" and empty["boards"] == []
    assert client.get(URL, params={"mode": "typo"}).status_code == 422
    assert client.get(f"{URL}/business/abc", params={"theme": "PCB"}).status_code == 422
    assert client.get(DETAIL, params={"theme": ""}).status_code == 422
    fetch.assert_not_called()


def test_same_company_shared_cache_with_separate_matches_per_board(client, fetch):
    detail = client.get(DETAIL, params={"theme": "ＰＣＢ 概念"}).json()
    assert detail["source_url"].startswith("https://") and "000001" in detail["source_url"]
    report = detail["reports"][0]
    assert report["total_revenue"] == 1000 and report["announced_at"] == "2024-08-20"
    assert report["items"][report["match"]["index"]]["revenue"] == 125
    assert report["match"]["revenue_pct"] == 12.5 and not detail["summary"]["stale"]
    other = client.get(DETAIL, params={"theme": "光伏"}).json()
    assert other["summary"]["revenue_pct"] == 30
    boards = client.get(URL).json()["boards"]
    summaries = {b["theme_name"]: b["leaders"][0]["business"] for b in boards}
    assert {k: v["revenue_pct"] for k, v in summaries.items()} == {"设备": 0, "PCB概念": 12.5, "光伏": 30}
    assert all(v["status"] == "matched" for v in summaries.values())
    fetch.assert_called_once_with("000001")


def test_stale_cache_survives_failure_or_empty_refresh_and_retries(client, fetch, monkeypatch):
    first = client.get(DETAIL, params={"theme": "PCB"}).json()
    for module in (routes_leaders, business_sync):
        monkeypatch.setattr(module, "now_cn", lambda: datetime(2025, 1, 11, 9))
    fetch.side_effect = [TimeoutError(), [], [item(revenue=400, pct=40)]]
    assert all(b["leaders"][0]["business"]["stale"] for b in client.get(URL).json()["boards"])
    for _ in range(2):
        stale = client.get(DETAIL, params={"theme": "PCB"}).json()
        assert stale["fetched_at"] == first["fetched_at"] and stale["summary"]["stale"]
        assert stale["summary"]["revenue_pct"] == 12.5
    fresh = client.get(DETAIL, params={"theme": "PCB"}).json()
    assert not fresh["summary"]["stale"] and fresh["summary"]["revenue_pct"] == 40
    assert fetch.call_count == 4


def test_failure_without_cache_is_distinct_from_no_disclosed_items(client, fetch):
    fetch.side_effect = [TimeoutError("上游调试信息"), []]
    failure = client.get(DETAIL, params={"theme": "PCB"})
    assert failure.status_code == 502 and "上游调试信息" not in failure.text
    for _ in range(2):
        data = client.get(DETAIL, params={"theme": "PCB"}).json()
        assert data["reports"] == [] and data["summary"]["status"] == "empty"
        assert data["summary"]["revenue_pct"] is None
    assert fetch.call_count == 2


def test_damaged_company_cache_does_not_break_rankings_or_trigger_network(client, fetch, tmp_path):
    folder = tmp_path / "business"
    folder.mkdir(exist_ok=True)
    file = folder / "000001.json"
    for content in ("{", '{"code":"000001","fetched_at":"2025-01-10 12:00:00","reports":[{}]}'):
        file.write_text(content, encoding="utf-8")
        boards = client.get(URL).json()["boards"]
        assert len(boards) == 3 and all(row["leaders"][0]["business"] is None for row in boards)
    fetch.assert_not_called()
    assert client.get(DETAIL, params={"theme": "PCB"}).json()["summary"]["revenue_pct"] == 12.5
    fetch.assert_called_once_with("000001")


@pytest.mark.parametrize("revenue, pct", [(120, 12.5), (125, 12), (125, None)])
def test_conflicting_product_and_industry_values_are_never_summed(revenue, pct):
    report = {"items": [item(), item("PCB", revenue, pct, "industry"), item("PCB设备")]}
    match = match_revenue("印刷电路板", report)
    assert match["status"] == "conflict" and match["index"] is None
    assert match["revenue_pct"] is None and set(match["related"]) == {0, 1, 2}


def test_same_values_are_counted_once_and_missing_percent_is_not_zero():
    duplicate = match_revenue("PCB", {"items": [item(), item("PCB", dimension="industry")]})
    assert duplicate["status"] == "matched" and duplicate["revenue_pct"] == 12.5
    missing = match_revenue("PCB", {"items": [item(pct=None)]})
    assert missing["status"] == "unverified" and missing["revenue_pct"] is None


def test_summary_uses_latest_period_without_carrying_forward_an_older_match():
    rows = [
        item(period="2024-12-31", announced=None, revenue=None, pct=None),
        item(period="2024-12-31", announced="2025-04-25"),
        item("PCB设备", period="2024-09-30", announced="2024-10-20"),
        item(period="2025-03-31", announced=None),
        item(),
        *[item(period=f"{year}-12-31", announced=f"{year + 1}-04-20") for year in range(2020, 2024)],
    ]
    reports = make_reports(rows, "2025-01-10")
    assert [r["report_date"] for r in reports] == ["2024-09-30", "2024-06-30", "2023-12-31", "2022-12-31"]
    assert match_revenue("PCB", reports[0])["related"] == [0]
    assert match_revenue("PCB", reports[1])["revenue_pct"] == 12.5
    latest = summary_for("PCB", {"reports": reports})
    assert latest["status"] == "unmatched" and latest["revenue_pct"] is None
    assert latest["report_date"] == "2024-09-30"


def test_related_product_is_not_a_disclosed_concept_total():
    report = {"items": [item("核能设备", 160, 16), item("其他", 840, 84)]}
    match = match_revenue("核能核电", report)
    assert match["related"] == [0]
    assert match["status"] == "unmatched" and match["revenue_pct"] is None


def test_report_sync_prioritizes_first_places_and_deduplicates_companies(tmp_path, monkeypatch):
    boards = [{"leaders": [{"code": code} for code in codes]} for codes in [
        ["000001", "000002", "000003"], ["000004", "000001"], ["000004"],
    ]]
    load = Mock(side_effect=[{"reports": [{}]}, {"reports": []}, {"stale": True}, TimeoutError()])
    monkeypatch.setattr(business_sync, "load_company", load)
    progress = []
    state = business_sync.sync_leader_reports(tmp_path, boards, lambda p: progress.append(p.copy()), lambda: False)
    assert [call.args[1] for call in load.call_args_list] == ["000001", "000004", "000002", "000003"]
    assert [p["done"] for p in progress] == [0, 1, 2, 3, 4]
    assert state == {"total": 4, "done": 4, "failed": 2, "empty": 1}


def test_simultaneous_lookups_for_one_stock_share_a_single_fetch(tmp_path, fetch, monkeypatch):
    monkeypatch.setattr(business_sync, "now_cn", lambda: datetime(2025, 1, 10, 14))
    start = Barrier(4)

    def lookup(_):
        start.wait(timeout=5)
        return business_sync.load_company(tmp_path, "000001")

    with ThreadPoolExecutor(max_workers=4) as readers:
        companies = list(readers.map(lookup, range(4)))
    assert companies[0]["reports"] and all(company == companies[0] for company in companies)
    fetch.assert_called_once_with("000001")


def test_report_job_prevents_duplicate_submissions_and_supports_cancellation(client, db, fetch, monkeypatch):
    db.execute("""
        INSERT INTO stock_basic (code,name,industry) VALUES ('000002','乙','C35设备');
        INSERT INTO daily_bars (date,code,close,pct_chg) VALUES ('2025-01-09','000002',10,0);
    """)
    started, release = Event(), Event()

    def blocked_fetch(code):
        started.set()
        release.wait(timeout=5)
        return [item()]

    fetch.side_effect = blocked_fetch
    registry = Mock(return_value=0)
    monkeypatch.setattr(routes_leaders, "sync_theme_registry", registry)
    try:
        assert client.post(f"{URL}/sync?scope=reports").is_success and started.wait(timeout=5)
        state = client.get(f"{URL}/sync").json()
        assert state["status"] == "running" and state["total"] == 2
        for scope in ("reports", "concepts"):
            assert client.post(f"{URL}/sync?scope={scope}").status_code == 409
        assert client.delete(f"{URL}/sync").json()["stopping"]
    finally:
        release.set()
    jobs._EXECUTOR.submit(lambda: None).result(timeout=5)
    final = client.get(f"{URL}/sync").json()
    assert final["status"] == "cancelled" and final["done"] == 1
    fetch.assert_called_once_with("000001")
    registry.assert_not_called()


def test_concept_sync_requests_all_boards_and_surfaces_empty_source(client, fetch, monkeypatch):
    def sync_members(db, cfg, *, include_inactive, progress):
        assert include_inactive
        progress({"done": 2, "total": 2, "failed": 0})
        return 2

    registry = Mock(side_effect=[0, 2])
    monkeypatch.setattr(routes_leaders, "sync_theme_registry", registry)
    monkeypatch.setattr(routes_leaders, "sync_theme_members", sync_members)
    for expected in ("failed", "done"):
        assert client.post(f"{URL}/sync?scope=concepts").is_success
        jobs._EXECUTOR.submit(lambda: None).result(timeout=5)
        state = client.get(f"{URL}/sync").json()
        assert state["scope"] == "concepts" and state["status"] == expected
        if expected == "failed":
            assert state["error"]
        else:
            assert state["total"] == state["done"] == 2
    fetch.assert_not_called()
