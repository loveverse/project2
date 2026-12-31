"""API 冒烟：空库、数据、持仓入库、竞价空抓取与并发读。"""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from qd.api import deps, jobs
from qd.api.app import create_app
from qd.config import load_config
from qd.utils.calendar import now_cn


@pytest.fixture()
def client(tmp_path, monkeypatch):
    cfg = load_config()
    cfg["app"]["db_path"] = str(tmp_path / "api.duckdb")
    cfg["app"]["portfolio_dir"] = str(tmp_path / "portfolio")
    monkeypatch.setattr("qd.api.deps.load_config", lambda: cfg)
    deps.get_config.cache_clear()
    deps._READY.clear()
    # 启动自检任务在进程内单例（job_id 固定），逐用例清理避免串味
    jobs._JOBS.pop("startup_sync", None)
    try:
        yield TestClient(create_app())
    finally:
        jobs._JOBS.pop("startup_sync", None)
        deps.get_config.cache_clear()
        deps._READY.clear()


def _seed_market_row() -> None:
    row = {
        "date": "2024-12-31",
        "zt_count": 42, "dt_count": 5, "broken_count": 18, "seal_rate": 0.70, "broken_rate": 0.30,
        "up_count": 2100, "down_count": 1600, "flat_count": 80, "total_amount": 1.2e12,
        "zt_1_count": 30, "zt_2_count": 8, "zt_3_count": 3, "zt_4plus_count": 1,
        "max_board": 4, "avg_board": 1.6, "high_board_count": 4,
        "prev_zt_avg_ret": 0.02, "prev_zt_median_ret": 0.015, "prev_zt_up_ratio": 0.55,
        "prev_zt_big_loss_ratio": 0.08,
        "promotion_rate_all": 0.35, "promotion_1to2": 0.40, "promotion_2to3": 0.30, "promotion_3to4plus": 0.20,
        "first_board_premium": 0.018, "high_board_promotion": 0.25,
        "prev_broken_repair_rate": 0.22,
        "index_ret": 0.005, "index_amount": 8e11, "limit_amount_ratio": 0.11, "amount_chg_5d": 0.03,
        "theme_top_concentration": 0.28, "theme_hhi": 0.10, "theme_count_ge3": 6,
        "assist_score": 55.0, "theme_leader_break_count": 1,
        "anchor_code": "600000", "anchor_boards": 4, "anchor_is_zt": True, "anchor_broken": False,
        "anchor_state": "加速", "anchor_ret": 0.02, "anchor_amount_chg": 0.1, "max_board_drop": 0,
        "prev_anchor_code": "600000", "prev_anchor_state": "加速",
        "heat": 62.0, "stage": "启动", "raw_stage": "启动", "stage_stable": "启动", "stage_score": 3.0,
        "confidence": 0.8, "position_suggestion": 0.5, "evidence_json": "[]",
    }
    db = deps.get_database()
    db.upsert("market_daily", pd.DataFrame([row]), list(row.keys()))


def test_health_and_empty_state(client):
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["ok"] is True
    assert health.json()["ready"] is False  # 空库尚未同步行情

    cycle = client.get("/api/market/cycle")
    assert cycle.status_code == 200
    assert cycle.json()["available"] is False

    for path in ("/api/plan", "/api/forecast", "/api/themes", "/api/portfolio/analysis",
                 "/api/data/status", "/api/backtest/strategy/status", "/api/backtest/runs"):
        resp = client.get(path)
        assert resp.status_code == 200, (path, resp.text[:200])


def test_cycle_with_market_row(client):
    _seed_market_row()
    resp = client.get("/api/market/cycle?date=2024-12-31")
    assert resp.status_code == 200
    body = resp.json()
    assert body["available"] is True
    assert body["date"] == "2024-12-31"
    assert body["stage"] == "启动"
    assert body["metrics"]["zt_count"] == 42
    assert client.get("/api/market/history?start=2024-12-01&end=2024-12-31").status_code == 200


def test_portfolio_parse_save_and_positions(client, tmp_path):
    payload = {
        "trade_date": "2024-12-31",
        "text": "平安银行 000001 1000股 成本 10.5\n可用资金 5000",
        "cash": 5000,
        "source": "text",
    }
    preview = client.post("/api/portfolio/parse", json=payload)
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["snapshot"]["holdings"][0]["code"] == "000001"
    assert body["snapshot"]["holdings"][0]["shares"] == 1000
    assert body["totals"]["cash"] == 5000

    saved = client.post("/api/portfolio/snapshots", json={**payload, "force": True})
    assert saved.status_code == 200, saved.text
    assert saved.json()["saved"]["snapshot"]["holdings"][0]["code"] == "000001"
    archive = tmp_path / "portfolio" / payload["trade_date"] / "text_holdings.txt"
    assert archive.read_text(encoding="utf-8") == payload["text"]

    positions = client.get("/api/portfolio/positions?date=2024-12-31")
    assert positions.status_code == 200
    assert positions.json()["available"] is True
    assert positions.json()["positions"][0]["code"] == "000001"

    analysis = client.get("/api/portfolio/analysis?date=2024-12-31")
    assert analysis.status_code == 200


def test_auction_capture_empty_codes(client):
    resp = client.post("/api/auction/capture", json={"codes": [], "finalize": False})
    assert resp.status_code == 200
    assert resp.json()["captured"] == 0
    assert client.get("/api/auction/decisions").status_code == 200
    assert client.get("/api/auction/live").status_code == 200


def test_concurrent_reads_do_not_conflict(client):
    _seed_market_row()
    paths = ["/api/market/cycle", "/api/plan", "/api/backtest/strategy/status", "/api/data/status", "/api/themes"]

    def hit(path: str) -> int:
        return client.get(path).status_code

    with ThreadPoolExecutor(max_workers=8) as pool:
        codes = list(pool.map(hit, paths * 4))
    assert all(code == 200 for code in codes), codes


def test_startup_sync_state_starts_idle(client):
    body = client.get("/api/data/startup-sync").json()
    assert body["status"] == "idle"
    # 数据抽屉直接读 /api/data/status 里的同一份状态
    assert client.get("/api/data/status").json()["startup_sync"]["status"] == "idle"


def test_health_reports_startup_sync(client):
    body = client.get("/api/health").json()
    assert body["startup_sync"]["status"] == "idle"


def _mark_startup_running() -> None:
    stamp = now_cn().strftime("%Y-%m-%d %H:%M:%S")
    deps.get_database().set_state(
        "startup_sync", json.dumps({"status": "running", "started_at": stamp}), stamp
    )


def test_startup_sync_stop_without_job_conflicts(client):
    resp = client.post("/api/data/startup-sync/stop")

    assert resp.status_code == 409


def _hold_startup_job():
    """占住进程内同名任务不放：模拟本进程确有自检在跑。"""
    import threading

    release = threading.Event()
    jobs.submit("startup_sync", "startup_sync", lambda: release.wait(5) or {"status": "done"})
    return release


def test_startup_sync_stop_writes_cancel_flag(client):
    release = _hold_startup_job()
    _mark_startup_running()
    try:
        resp = client.post("/api/data/startup-sync/stop")

        assert resp.status_code == 200
        body = client.get("/api/data/startup-sync").json()
        assert body["cancel_requested"] is True
        assert body["message"] == "已请求停止"
        # 其余字段保留
        assert body["status"] == "running"
    finally:
        release.set()


def test_startup_scope_conflicts_when_already_running(client):
    # 本进程已有同名活任务：claim 失败直接 409，并在 detail 里带上当前状态
    release = _hold_startup_job()
    _mark_startup_running()
    try:
        resp = client.post("/api/data/sync", json={"scope": "startup"})

        assert resp.status_code == 409
        detail = resp.json()["detail"]
        assert "启动自检" in detail["message"]
        assert detail["startup_sync"]["status"] == "running"
    finally:
        release.set()
