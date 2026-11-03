"""增量缺口、同日幂等、断点恢复与后台 job 状态。"""

from __future__ import annotations

import json
import time

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from qd.api import deps, jobs
from qd.api.app import create_app
from qd.config import load_config
from qd.sync import history_sync
from qd.sync.history_sync import sync_history
from tests.conftest import basic_frame, make_bar

BARS_COLS = [
    "code", "date", "open", "high", "low", "close", "preclose", "volume",
    "amount", "turnover", "pct_chg", "is_st", "trade_status", "source",
]
BASIC_COLS = ["code", "name", "board", "industry", "list_date", "out_date", "is_st", "source"]
D1 = "2024-01-02"
D2 = "2024-01-03"


def _seed(tmp_db, with_second_day: bool) -> None:
    basic = basic_frame({"600000": ("A", "半导体"), "600001": ("B", "半导体")})
    tmp_db.upsert("stock_basic", basic, BASIC_COLS)
    tmp_db.upsert("trade_calendar", pd.DataFrame({"date": [D1, D2]}), ["date"])
    rows = [make_bar(D1, "600000", "A", 10.0, 10.0), make_bar(D1, "600001", "B", 10.0, 10.0)]
    if with_second_day:
        rows.append(make_bar(D2, "600000", "A", 10.0, 10.0))
    tmp_db.upsert("daily_bars", pd.DataFrame(rows), BARS_COLS)


def test_sync_history_only_fills_gaps_and_is_idempotent(tmp_db, monkeypatch):
    _seed(tmp_db, with_second_day=True)
    seen: dict[str, list[tuple[str, str]]] = {}

    def fake_gap_many(gaps, workers=6, on_progress=None, is_st=None, timeout=None):
        seen.update(gaps)
        return pd.DataFrame([make_bar(D2, "600001", "B", 10.0, 10.0)])

    monkeypatch.setattr(history_sync.akshare_history, "daily_gap_many", fake_gap_many)
    monkeypatch.setattr(history_sync.baostock_daily, "daily_many", lambda *a, **k: pd.DataFrame())

    written = sync_history(tmp_db, D1, D2)
    assert written == 1
    assert seen == {"600001": [(D2, D2)]}

    before = int(tmp_db.query("SELECT COUNT(*) AS n FROM daily_bars").iloc[0]["n"])
    assert sync_history(tmp_db, D1, D2) == 0
    after = int(tmp_db.query("SELECT COUNT(*) AS n FROM daily_bars").iloc[0]["n"])
    assert before == after == 4
    state = json.loads(tmp_db.get_state("history_sync:akshare:2024-01-02:2024-01-03:2"))
    assert state["missing_codes"] == 0


def test_sync_history_resumes_after_failure(tmp_db, monkeypatch):
    _seed(tmp_db, with_second_day=True)
    responses = {"value": pd.DataFrame()}

    def fake_gap_many(gaps, workers=6, on_progress=None, is_st=None, timeout=None):
        return responses["value"]

    monkeypatch.setattr(history_sync.akshare_history, "daily_gap_many", fake_gap_many)
    monkeypatch.setattr(history_sync.baostock_daily, "daily_many", lambda *a, **k: pd.DataFrame())

    sync_history(tmp_db, D1, D2)
    state_key = "history_sync:akshare:2024-01-02:2024-01-03:2"
    failed_state = json.loads(tmp_db.get_state(state_key))
    assert failed_state["missing_codes"] == 1

    responses["value"] = pd.DataFrame([make_bar(D2, "600001", "B", 10.0, 10.0)])
    written = sync_history(tmp_db, D1, D2)
    assert written == 1
    resumed_state = json.loads(tmp_db.get_state(state_key))
    assert resumed_state["missing_codes"] == 0


def test_job_progress_and_completion():
    job_id = f"test_job_{time.time_ns()}"

    def _run() -> dict:
        jobs.update_progress(job_id, {"done": 1, "total": 2, "written": 10})
        return {"written": 10}

    state = jobs.submit(job_id, "data_test", _run)
    deadline = time.time() + 3
    while state.status == "running" and time.time() < deadline:
        time.sleep(0.01)
    assert state.status == "done"
    assert state.progress["done"] == 1
    assert state.result == {"written": 10}


@pytest.fixture()
def client(tmp_path, monkeypatch):
    cfg = load_config()
    cfg["app"]["db_path"] = str(tmp_path / "sync_api.duckdb")
    monkeypatch.setattr("qd.api.deps.load_config", lambda: cfg)
    deps.get_config.cache_clear()
    deps._READY.clear()
    try:
        yield TestClient(create_app())
    finally:
        deps.get_config.cache_clear()
        deps._READY.clear()


def test_sync_history_job_endpoint(client, monkeypatch):
    monkeypatch.setattr(history_sync, "sync_history", lambda *a, **k: 5)
    resp = client.post("/api/data/sync", json={"scope": "history", "start": D1, "end": D2})
    assert resp.status_code == 200
    body = resp.json()
    job_id = body["job_id"]
    assert body["job"]["status"] in ("running", "done")

    deadline = time.time() + 3
    status = None
    while time.time() < deadline:
        got = client.get(f"/api/data/sync/jobs/{job_id}")
        assert got.status_code == 200
        status = got.json()
        if status["status"] != "running":
            break
        time.sleep(0.02)
    assert status is not None
    assert status["status"] == "done"
    assert status["result"]["daily_bars"] == 5
