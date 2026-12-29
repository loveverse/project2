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


def test_repair_day_gaps_includes_bj_and_is_idempotent(tmp_db, monkeypatch):
    """收盘后缺口回补：覆盖北交所缺失代码，停牌股空结果不报错。"""
    from qd.sync.daily_sync import repair_day_gaps

    basic = basic_frame({"600000": ("A", "半导体"), "600001": ("B", "半导体")})
    basic = pd.concat([
        basic,
        pd.DataFrame([{
            "code": "830799", "name": "北交所股", "board": "bj", "industry": "",
            "list_date": "2020-01-01", "out_date": "", "is_st": False, "source": "test",
        }]),
    ], ignore_index=True)
    tmp_db.upsert("stock_basic", basic, BASIC_COLS)
    tmp_db.upsert(
        "daily_bars",
        pd.DataFrame([make_bar(D2, "600000", "A", 10.0, 10.0)]),
        BARS_COLS,
    )
    seen: dict[str, list[tuple[str, str]]] = {}

    def fake_gap_many(gaps, workers=6, on_progress=None, is_st=None, timeout=None):
        seen.update(gaps)
        # 830799 在上游无数据（模拟老代码/停牌），只有 600001 能回补
        if "600001" not in gaps:
            return pd.DataFrame()
        return pd.DataFrame([make_bar(D2, "600001", "B", 10.0, 10.0)])

    monkeypatch.setattr(history_sync.akshare_history, "daily_gap_many", fake_gap_many)

    result = repair_day_gaps(tmp_db, D2)
    assert result == {"missing": 2, "written": 1, "empty": 1}
    assert set(seen) == {"600001", "830799"}
    assert int(tmp_db.query(
        "SELECT COUNT(*) AS n FROM daily_bars WHERE date = ?", (D2,)
    ).iloc[0]["n"]) == 2

    # 再次执行只剩上游永久无数据的 830799，不重复写库
    assert repair_day_gaps(tmp_db, D2) == {"missing": 1, "written": 0, "empty": 1}


def test_sync_history_writes_each_batch_and_resumes(tmp_db, monkeypatch):
    """按 batch_codes 分批写库：第一批成功后立即落库，第二批失败可下次续传。"""
    _seed(tmp_db, with_second_day=False)
    calls: list[list[str]] = []
    responses = {"600000": True, "600001": False}

    def fake_gap_many(gaps, workers=6, on_progress=None, is_st=None, timeout=None):
        calls.append(list(gaps))
        rows = []
        for code in gaps:
            if responses.get(code):
                rows.append(make_bar(D2, code, "A" if code == "600000" else "B", 10.0, 10.0))
        return pd.DataFrame(rows)

    monkeypatch.setattr(history_sync.akshare_history, "daily_gap_many", fake_gap_many)
    monkeypatch.setattr(history_sync.baostock_daily, "daily_many", lambda *a, **k: pd.DataFrame())

    first = sync_history(tmp_db, D1, D2, batch_codes=1)
    assert first == 1
    assert len(calls) == 2
    assert int(tmp_db.query(
        "SELECT COUNT(*) AS n FROM daily_bars WHERE date = ?", (D2,)
    ).iloc[0]["n"]) == 1
    state = json.loads(tmp_db.get_state("history_sync:akshare:2024-01-02:2024-01-03:2"))
    assert state["missing_codes"] == 1

    responses["600001"] = True
    second = sync_history(tmp_db, D1, D2, batch_codes=1)
    assert second == 1
    assert int(tmp_db.query(
        "SELECT COUNT(*) AS n FROM daily_bars WHERE date = ?", (D2,)
    ).iloc[0]["n"]) == 2
    resumed = json.loads(tmp_db.get_state("history_sync:akshare:2024-01-02:2024-01-03:2"))
    assert resumed["missing_codes"] == 0


def test_bj_sina_normalization_uses_shares_and_percent_turnover():
    from qd.providers import akshare_history

    raw = pd.DataFrame({
        "date": ["2026-11-11", "2026-11-12"],
        "open": [4.60, 4.58],
        "high": [4.65, 4.61],
        "low": [4.55, 4.52],
        "close": [4.60, 4.52],
        "volume": [100000.0, 1541111.0],
        "amount": [460000.0, 7031422.0],
        "outstanding_share": [1e8, 1e8],
        "turnover": [0.0100, 0.0154],
    })
    out = akshare_history._normalize_sina(raw, "920964", False)
    assert list(out.columns) == BARS_COLS
    assert out.iloc[-1]["code"] == "920964"
    assert out.iloc[-1]["pct_chg"] == pytest.approx(-1.7391, rel=1e-4)
    assert out.iloc[-1]["turnover"] == pytest.approx(1.54)
    assert out.iloc[-1]["source"] == "akshare_sina"


def test_merge_nearby_gap_ranges_reduces_requests():
    from qd.providers import akshare_history

    merged = akshare_history._merge_ranges([
        ("2024-01-02", "2024-01-03"),
        ("2024-01-05", "2024-01-06"),
        ("2024-03-01", "2024-03-02"),
    ])
    assert merged == [("2024-01-02", "2024-01-06"), ("2024-03-01", "2024-03-02")]
