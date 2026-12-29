"""启动自检：缺口检测、顺序回补、单步失败隔离与单飞占位。"""

from __future__ import annotations

import json

import pandas as pd

import qd.predict.planner as planner
import qd.scheduler as scheduler
import qd.sync.daily_sync as daily_sync
import qd.sync.feature_build as feature_build
import qd.sync.history_sync as history_sync
from qd.sync import startup_sync
from tests.conftest import basic_frame, make_bar

BARS_COLS = [
    "code", "date", "open", "high", "low", "close", "preclose", "volume",
    "amount", "turnover", "pct_chg", "is_st", "trade_status", "source",
]
BASIC_COLS = ["code", "name", "board", "industry", "list_date", "out_date", "is_st", "source"]
ADJ_COLS = ["code", "date", "factor", "source", "quality"]

# 全部网络入口：任何一个被真实调用都会破坏测试隔离
STUB_TARGETS = {
    "calendar": (history_sync, "sync_calendar"),
    "basic": (history_sync, "sync_basic"),
    "daily": (history_sync, "sync_history"),
    "daily_repair": (daily_sync, "repair_day_gaps"),
    "adj_factors": (history_sync, "sync_adj_factors"),
    "indices": (history_sync, "sync_indices"),
    "pools": (history_sync, "sync_pools_range"),
    "features": (feature_build, "build_features"),
    "theme_chain": (scheduler, "_theme_v2_chain"),
    "plan": (planner, "make_plan"),
}


def _patch_sync(monkeypatch, calls: list[str], failing: tuple[str, ...] = ()) -> None:
    def _fake(name: str):
        def _run(*args, **kwargs):
            calls.append(name)
            if name in failing:
                raise RuntimeError(f"{name} down")
            return {"step": name}

        return _run

    for name, (module, attr) in STUB_TARGETS.items():
        monkeypatch.setattr(module, attr, _fake(name))


def _codes(total: int) -> list[str]:
    return [f"{600000 + i:06d}" for i in range(total)]


def _seed_basic(db, codes: list[str]) -> None:
    basic = basic_frame({code: (f"股票{code[-2:]}", "半导体") for code in codes})
    db.upsert("stock_basic", basic, BASIC_COLS)


def _seed_calendar(db, days: list[str]) -> None:
    db.upsert("trade_calendar", pd.DataFrame({"date": list(days)}), ["date"])


def _seed_bars(db, day: str, codes: list[str]) -> None:
    rows = [make_bar(day, code, f"股票{code[-2:]}", 10.0, 10.0) for code in codes]
    db.upsert("daily_bars", pd.DataFrame(rows), BARS_COLS)


def _seed_adj(db, day: str, codes: list[str], failed: tuple[str, ...] = ()) -> None:
    rows = [
        {
            "code": code,
            "date": day,
            "factor": None if code in failed else 1.0,
            "source": "test",
            "quality": "failed" if code in failed else "ok",
        }
        for code in codes
    ]
    db.upsert("adj_factors", pd.DataFrame(rows), ADJ_COLS)


def _seed_features(db, days: list[str]) -> None:
    db.upsert("market_daily", pd.DataFrame({"date": list(days)}), ["date"])
    db.upsert(
        "stock_daily_features",
        pd.DataFrame([{"date": day, "code": "600000"} for day in days]),
        ["date", "code"],
    )
    db.upsert(
        "theme_strength_daily",
        pd.DataFrame([{"date": day, "theme_id": "t1"} for day in days]),
        ["date", "theme_id"],
    )


def test_detect_gaps_whole_day_missing_and_coverage_boundary(tmp_db):
    codes = _codes(100)
    _seed_basic(tmp_db, codes)
    missing_day, low_day, ok_day = "2024-01-02", "2024-01-03", "2024-01-04"
    _seed_calendar(tmp_db, [missing_day, low_day, ok_day])
    # 98% 覆盖判缺；99% 覆盖判不缺
    _seed_bars(tmp_db, low_day, codes[:98])
    _seed_bars(tmp_db, ok_day, codes[:99])

    gap = startup_sync.detect_gaps(tmp_db, {})

    assert gap["has_gap"] is True
    assert gap["daily_days"] == sorted([missing_day, low_day])
    assert ok_day not in gap["daily_days"]
    assert gap["min_date"] == missing_day
    assert isinstance(gap["target"], str) and gap["target"]


def test_detect_gaps_counts_factor_pairs_and_feature_days(tmp_db):
    codes = _codes(3)
    _seed_basic(tmp_db, codes)
    day = "2024-01-02"
    _seed_calendar(tmp_db, [day])
    _seed_bars(tmp_db, day, codes)
    # 一只正常、一只 quality='failed'、一只完全没有因子行
    _seed_adj(tmp_db, day, codes[:2], failed=(codes[1],))

    gap = startup_sync.detect_gaps(tmp_db, {})

    assert gap["factor_missing_pairs"] == 2
    # 三张派生表都缺该日
    assert gap["feature_days"] == [day]
    assert gap["has_gap"] is True
    assert gap["min_date"] == day

    _seed_features(tmp_db, [day])
    filled = startup_sync.detect_gaps(tmp_db, {})
    assert filled["feature_days"] == []
    # 因子缺口仍在，仍然需要回补
    assert filled["has_gap"] is True

    _seed_adj(tmp_db, day, codes)
    clean = startup_sync.detect_gaps(tmp_db, {})
    assert clean["factor_missing_pairs"] == 0
    assert clean["has_gap"] is False
    assert clean["min_date"] == ""


def test_detect_gaps_factor_gap_does_not_drag_span_start(tmp_db):
    """复权因子是 (股票, 交易日) 级缺口，不能把区间回补的起点拖回早期日期。"""
    codes = _codes(2)
    _seed_basic(tmp_db, codes)
    early, later = "2023-01-03", "2024-01-03"
    _seed_calendar(tmp_db, [early, later])
    _seed_bars(tmp_db, early, codes)
    # 早期缺一只因子（quality='failed'），后期派生表缺日
    _seed_adj(tmp_db, early, codes, failed=(codes[0],))
    _seed_bars(tmp_db, later, codes)
    _seed_adj(tmp_db, later, codes)
    _seed_features(tmp_db, [early])

    gap = startup_sync.detect_gaps(tmp_db, {})

    assert gap["factor_missing_pairs"] == 1
    assert gap["factor_min_date"] == early
    assert gap["daily_days"] == []
    assert gap["min_date"] == later


def test_detect_gaps_empty_db_asks_for_full_window(tmp_db):
    gap = startup_sync.detect_gaps(tmp_db, {})

    assert gap["has_gap"] is True
    assert gap["min_date"] == startup_sync.DEFAULT_START
    assert gap["daily_days"] == []


def test_run_startup_sync_no_gap_finishes_without_network(tmp_db, monkeypatch):
    codes = _codes(5)
    days = ["2024-01-02", "2024-01-03"]
    _seed_basic(tmp_db, codes)
    _seed_calendar(tmp_db, days)
    for day in days:
        _seed_bars(tmp_db, day, codes)
        _seed_adj(tmp_db, day, codes)
    _seed_features(tmp_db, days)

    calls: list[str] = []
    _patch_sync(monkeypatch, calls)

    result = startup_sync.run_startup_sync(tmp_db, {})

    assert result["status"] == "done"
    assert result["steps"] == {}
    assert calls == []
    state = startup_sync.startup_sync_state(tmp_db)
    assert state["status"] == "done"
    assert state["message"] == "无缺口"


def test_run_startup_sync_step_failure_marks_partial(tmp_db, monkeypatch):
    calls: list[str] = []
    _patch_sync(monkeypatch, calls, failing=("features",))

    result = startup_sync.run_startup_sync(tmp_db, {})

    assert result["status"] == "partial"
    assert calls == [
        "calendar", "basic", "daily", "daily_repair", "adj_factors",
        "indices", "pools", "features", "theme_chain", "plan",
    ]
    assert "down" in result["steps"]["features"]["error"]
    assert result["steps"]["theme_chain"] == {"step": "theme_chain"}
    assert result["steps"]["plan"] == {"step": "plan"}
    state = startup_sync.startup_sync_state(tmp_db)
    assert state["status"] == "partial"
    assert "features" in state["error"]


def test_run_startup_sync_should_stop_cancels_between_steps(tmp_db, monkeypatch):
    calls: list[str] = []
    _patch_sync(monkeypatch, calls)
    checks = {"n": 0}

    def should_stop() -> bool:
        checks["n"] += 1
        return checks["n"] > 2

    result = startup_sync.run_startup_sync(tmp_db, {}, should_stop=should_stop)

    assert result["status"] == "cancelled"
    assert calls == ["calendar", "basic"]
    state = startup_sync.startup_sync_state(tmp_db)
    assert state["status"] == "cancelled"
    assert state["stage"] == "daily"


def test_run_startup_sync_reports_progress_stages(tmp_db, monkeypatch):
    calls: list[str] = []
    _patch_sync(monkeypatch, calls)
    seen: list[dict] = []

    startup_sync.run_startup_sync(tmp_db, {}, progress=seen.append)

    assert seen
    assert {item["stage"] for item in seen} >= {"calendar", "plan"}
    assert seen[-1]["done"] == seen[-1]["total"] == 9


def test_run_startup_sync_forwards_batch_progress_and_stop(tmp_db, monkeypatch):
    calls: list[str] = []
    _patch_sync(monkeypatch, calls)
    forwarded: dict = {}

    def fake_history(*args, progress=None, should_stop=None, **kwargs):
        calls.append("daily")
        forwarded["should_stop"] = should_stop
        progress({"stage": "daily_bars", "done": 3, "total": 55, "message": "批次 3/55 拉取 600000"})
        return 0

    monkeypatch.setattr(history_sync, "sync_history", fake_history)
    seen: list[dict] = []

    result = startup_sync.run_startup_sync(tmp_db, {}, progress=seen.append, should_stop=lambda: False)

    assert result["status"] == "done"
    assert forwarded["should_stop"] is not None
    batch = [item for item in seen if item["stage"] == "daily" and item["total"] == 55]
    assert batch and batch[0]["message"] == "日线 批次 3/55 拉取 600000"
    assert batch[0]["done"] == 3


def test_run_startup_sync_cancelled_inside_daily_step(tmp_db, monkeypatch):
    calls: list[str] = []
    _patch_sync(monkeypatch, calls)

    def fake_history(*args, progress=None, should_stop=None, **kwargs):
        calls.append("daily")
        return {"written": 0, "stopped": True}

    monkeypatch.setattr(history_sync, "sync_history", fake_history)

    result = startup_sync.run_startup_sync(tmp_db, {})

    assert result["status"] == "cancelled"
    # 批次间停止后不再执行复权因子及后续步骤
    assert calls == ["calendar", "basic", "daily"]
    assert result["steps"]["daily"] == {"written": 0, "stopped": True}
    state = startup_sync.startup_sync_state(tmp_db)
    assert state["status"] == "cancelled"
    assert state["stage"] == "daily"
    assert "daily" in state["message"]


def test_sync_history_stops_between_batches(tmp_db, monkeypatch):
    codes = ["600000", "600001"]
    _seed_basic(tmp_db, codes)
    _seed_calendar(tmp_db, ["2024-01-02"])
    pulled: list[str] = []

    def fake_gap_many(gaps, workers=6, on_progress=None, is_st=None, timeout=None):
        pulled.extend(list(gaps))
        return pd.DataFrame(
            [make_bar("2024-01-02", code, f"股票{code[-2:]}", 10.0, 10.0) for code in gaps]
        )

    monkeypatch.setattr(history_sync.akshare_history, "daily_gap_many", fake_gap_many)
    monkeypatch.setattr(history_sync.baostock_daily, "daily_many", lambda *a, **k: pd.DataFrame())
    checks = {"n": 0}

    def should_stop() -> bool:
        checks["n"] += 1
        return checks["n"] > 1

    result = history_sync.sync_history(
        tmp_db, "2024-01-02", "2024-01-02", batch_codes=1, should_stop=should_stop,
    )

    assert result["stopped"] is True
    assert result["written"] == 1
    assert pulled == ["600000"]
    assert tmp_db.query("SELECT COUNT(*) AS n FROM daily_bars").iloc[0]["n"] == 1


def test_claim_startup_lock_is_single_flight(tmp_db):
    assert startup_sync.startup_sync_state(tmp_db) == {"status": "idle"}

    assert startup_sync.claim_startup_lock(tmp_db) is True
    assert startup_sync.claim_startup_lock(tmp_db) is False
    assert startup_sync.startup_sync_state(tmp_db)["status"] == "running"

    # 超过 6 小时的残留 running 视为已失效，允许重新占位
    tmp_db.set_state(
        "startup_sync",
        json.dumps({"status": "running", "started_at": "2020-01-01 00:00:00"}),
        "2020-01-01 00:00:00",
    )
    assert startup_sync.claim_startup_lock(tmp_db) is True


def test_startup_sync_state_tolerates_bad_value(tmp_db):
    tmp_db.set_state("startup_sync", "not-json", "2024-01-02 00:00:00")
    assert startup_sync.startup_sync_state(tmp_db) == {"status": "idle"}
