"""启动自检：缺口检测、顺序回补、单步失败隔离与单飞占位。"""

from __future__ import annotations

import json

import pandas as pd

import qd.features.catchup_pool as catchup_pool
import qd.features.dual_axis as dual_axis
import qd.features.leader_lifecycle as leader_lifecycle
import qd.features.mainline as mainline
import qd.features.regulation as regulation
import qd.features.stock_identity as stock_identity
import qd.features.theme_end as theme_end
import qd.features.theme_rebuild as theme_rebuild
import qd.features.theme_roles as theme_roles
import qd.predict.planner as planner
import qd.scheduler as scheduler
import qd.sync.daily_sync as daily_sync
import qd.sync.feature_build as feature_build
import qd.sync.history_sync as history_sync
import qd.sync.reason_sync as reason_sync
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
    "limit_reason": (reason_sync, "sync_limit_reason"),
    "features": (feature_build, "build_features"),
    "theme_chain": (scheduler, "_theme_v2_chain"),
    "plan": (planner, "make_plan"),
}

# 题材链路的 10 个子步骤：逐条打桩，避免真实计算
THEME_TARGETS = [
    (reason_sync, "sync_limit_reason", "limit_reason"),
    (theme_rebuild, "rebuild_theme_v2", "theme_v2"),
    (regulation, "rebuild_stock_regulation", "regulation"),
    (mainline, "rebuild_mainline", "mainline"),
    (theme_roles, "rebuild_theme_roles", "theme_roles"),
    (dual_axis, "rebuild_dual_axis", "dual_axis"),
    (leader_lifecycle, "rebuild_leader_lifecycle", "leader_lifecycle"),
    (stock_identity, "rebuild_stock_identity", "stock_identity"),
    (catchup_pool, "rebuild_catchup_pool", "catchup"),
    (theme_end, "rebuild_theme_end", "theme_end"),
]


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


def _patch_theme_chain(monkeypatch, calls: list[str]) -> None:
    def _fake(name: str):
        def _run(*args, **kwargs):
            calls.append(name)
            return {"step": name}

        return _run

    for module, attr, name in THEME_TARGETS:
        monkeypatch.setattr(module, attr, _fake(name))


def _clean_gaps_after(monkeypatch, times: int = 2) -> None:
    """前 ``times`` 次走真实检测（初始 + 日历后），之后视为步骤已补齐——隔离部分复核。"""
    real = startup_sync.detect_gaps
    counter = {"n": 0}

    def _fake(db, cfg=None):
        counter["n"] += 1
        if counter["n"] <= times:
            return real(db, cfg)
        return {
            "target": "2024-01-03",
            "daily_days": [],
            "factor_missing_pairs": 0,
            "feature_days": [],
            "min_date": "",
            "has_gap": False,
        }

    monkeypatch.setattr(startup_sync, "detect_gaps", _fake)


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


def test_detect_gaps_ignores_factor_gap_on_non_trading_day(tmp_db):
    """非交易日脏日线（如周末）上游不可能有复权因子，不能算作缺口。"""
    codes = _codes(2)
    _seed_basic(tmp_db, codes)
    trading_day, weekend = "2024-01-02", "2023-12-31"
    _seed_calendar(tmp_db, [trading_day])
    _seed_bars(tmp_db, trading_day, codes)
    _seed_adj(tmp_db, trading_day, codes)
    _seed_bars(tmp_db, weekend, codes[:1])
    _seed_features(tmp_db, [trading_day])

    gap = startup_sync.detect_gaps(tmp_db, {})

    assert gap["factor_missing_pairs"] == 0
    assert gap["has_gap"] is False


def test_detect_gaps_empty_db_asks_for_full_window(tmp_db):
    gap = startup_sync.detect_gaps(tmp_db, {})

    assert gap["has_gap"] is True
    assert gap["min_date"] == startup_sync.DEFAULT_START
    assert gap["daily_days"] == []


def test_run_startup_sync_runs_calendar_before_gap_check(tmp_db, monkeypatch):
    """日历只覆盖到今天之前：目标日不在日历内，必须先跑日历再判缺口。"""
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

    # 旧实现会直接按“无缺口”早退，日历步骤永不执行
    assert calls == ["calendar"]
    assert result["status"] == "done"
    assert "start" in result["steps"]["calendar"]
    state = startup_sync.startup_sync_state(tmp_db)
    assert state["status"] == "done"
    assert state["message"] == "无缺口"
    assert state["total"] == 10


def test_run_startup_sync_step_failure_marks_partial(tmp_db, monkeypatch):
    calls: list[str] = []
    _patch_sync(monkeypatch, calls, failing=("features",))

    result = startup_sync.run_startup_sync(tmp_db, {})

    assert result["status"] == "partial"
    # 涨停原因是独立一步，顺序在情绪池与派生特征之间
    assert calls == [
        "calendar", "basic", "daily", "daily_repair", "adj_factors",
        "indices", "pools", "limit_reason", "features", "theme_chain", "plan",
    ]
    assert "down" in result["steps"]["features"]["error"]
    assert result["steps"]["theme_chain"] == {"step": "theme_chain"}
    assert result["steps"]["plan"] == {"step": "plan"}
    state = startup_sync.startup_sync_state(tmp_db)
    assert state["status"] == "partial"
    assert "features" in state["error"]


def test_run_startup_sync_marks_partial_when_gaps_remain(tmp_db, monkeypatch):
    """步骤都“成功”但没真正落库：跑完重扫仍有缺口，必须 partial 而不是 done。"""
    codes = _codes(3)
    days = ["2024-01-02", "2024-01-03"]
    _seed_basic(tmp_db, codes)
    _seed_calendar(tmp_db, days)
    # 每天只写一只股票：日线覆盖率、复权因子、派生表全部仍有缺口
    for day in days:
        _seed_bars(tmp_db, day, codes[:1])

    calls: list[str] = []
    _patch_sync(monkeypatch, calls)

    result = startup_sync.run_startup_sync(tmp_db, {})

    assert result["status"] == "partial"
    assert result["gap"]["has_gap"] is True
    state = startup_sync.startup_sync_state(tmp_db)
    assert state["status"] == "partial"
    assert state["message"].startswith("仍有")
    assert "交易日缺口" in state["message"]
    assert "复权因子缺口" in state["message"]
    assert "派生缺日" in state["message"]


def test_run_startup_sync_treats_nested_error_as_failure(tmp_db, monkeypatch):
    calls: list[str] = []
    _patch_sync(monkeypatch, calls)
    _clean_gaps_after(monkeypatch)

    def fake_chain(*args, **kwargs):
        calls.append("theme_chain")
        return {"theme_v2": {"error": "RuntimeError: boom"}, "mainline": {"step": "mainline"}}

    monkeypatch.setattr(scheduler, "_theme_v2_chain", fake_chain)

    result = startup_sync.run_startup_sync(tmp_db, {})

    assert result["status"] == "partial"
    state = startup_sync.startup_sync_state(tmp_db)
    assert state["message"] == "1 个步骤失败"
    assert "theme_chain.theme_v2" in state["error"]


def test_run_startup_sync_passes_with_reason_false_to_theme_chain(tmp_db, monkeypatch):
    calls: list[str] = []
    _patch_sync(monkeypatch, calls)
    seen: dict = {}

    def fake_chain(*args, **kwargs):
        calls.append("theme_chain")
        seen.update(kwargs)
        return {"step": "theme_chain"}

    monkeypatch.setattr(scheduler, "_theme_v2_chain", fake_chain)

    result = startup_sync.run_startup_sync(tmp_db, {})

    assert seen == {"with_reason": False}
    assert result["steps"]["limit_reason"] == {"step": "limit_reason"}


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
    assert state["message"] == "已停止（日线 前）"


def test_run_startup_sync_reports_progress_stages(tmp_db, monkeypatch):
    calls: list[str] = []
    _patch_sync(monkeypatch, calls)
    seen: list[dict] = []

    startup_sync.run_startup_sync(tmp_db, {}, progress=seen.append)

    assert seen
    assert {item["stage"] for item in seen} >= {"calendar", "plan"}
    assert seen[-1]["done"] == seen[-1]["total"] == 10
    # 文案走中文标签，不出现 “开始 adj_factors” 这类英文步骤名
    assert all("adj_factors" not in item["message"] for item in seen)
    assert "复权因子 完成" in {item["message"] for item in seen}


def test_run_startup_sync_forwards_batch_progress_and_stop(tmp_db, monkeypatch):
    calls: list[str] = []
    _patch_sync(monkeypatch, calls)
    _clean_gaps_after(monkeypatch)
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
    assert "日线" in state["message"]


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


def test_theme_chain_with_reason_false_skips_limit_reason(tmp_db, monkeypatch):
    calls: list[str] = []
    _patch_theme_chain(monkeypatch, calls)

    result = scheduler._theme_v2_chain(tmp_db, {}, "2024-01-03", "2024-01-05", with_reason=False)

    assert "limit_reason" not in calls
    assert "limit_reason" not in result
    assert calls[0] == "theme_v2"
    assert len(calls) == 9


def test_theme_chain_limit_reason_call_shape(tmp_db, monkeypatch):
    calls: list[str] = []
    _patch_theme_chain(monkeypatch, calls)
    captured: list[dict] = []

    def fake_reason(db, cfg, **kwargs):
        captured.append(kwargs)
        calls.append("limit_reason")
        return {"step": "limit_reason"}

    monkeypatch.setattr(reason_sync, "sync_limit_reason", fake_reason)

    # 单日沿用 date= 形态：区间形态会按 trade_calendar 过滤，单日不在日历里会静默返回空
    scheduler._theme_v2_chain(tmp_db, {}, "2024-01-03")
    assert captured == [{"date": "2024-01-03", "force": True}]

    captured.clear()
    scheduler._theme_v2_chain(tmp_db, {}, "2024-01-03", "2024-01-05")
    assert captured == [{"start": "2024-01-03", "end": "2024-01-05", "force": True}]
    assert calls[0] == "limit_reason"


def test_claim_startup_lock_is_single_flight(tmp_db):
    assert startup_sync.startup_sync_state(tmp_db) == {"status": "idle"}

    assert startup_sync.claim_startup_lock(tmp_db) is True
    # 有活任务才拒绝；没有活任务时 running 只是残留
    assert startup_sync.claim_startup_lock(tmp_db, live_job=True) is False
    assert startup_sync.startup_sync_state(tmp_db)["status"] == "running"


def test_claim_startup_lock_reclaims_stale_running(tmp_db):
    """进程重启后残留的 running 没有活任务：视为上次中断，直接重新占位。"""
    tmp_db.set_state(
        "startup_sync",
        json.dumps({"status": "running", "started_at": "2020-01-01 00:00:00"}),
        "2020-01-01 00:00:00",
    )

    assert startup_sync.claim_startup_lock(tmp_db, live_job=False) is True
    state = startup_sync.startup_sync_state(tmp_db)
    assert state["status"] == "running"
    assert state["message"] == "上次自检中断，重新开始"
    assert state["started_at"] != "2020-01-01 00:00:00"


def test_release_startup_lock_clears_running(tmp_db):
    assert startup_sync.claim_startup_lock(tmp_db) is True

    startup_sync.release_startup_lock(tmp_db)

    state = startup_sync.startup_sync_state(tmp_db)
    assert state["status"] == "failed"
    assert state["message"] == "启动自检提交失败"


def test_startup_sync_state_tolerates_bad_value(tmp_db):
    tmp_db.set_state("startup_sync", "not-json", "2024-01-02 00:00:00")
    assert startup_sync.startup_sync_state(tmp_db) == {"status": "idle"}
