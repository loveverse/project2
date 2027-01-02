"""在临时数据库、固定北京时间下验证盘中任务，不启动线程或访问行情源。"""

import datetime as dt
import json

import pandas as pd
import pytest

from qd import scheduler
from qd.sync import history_sync, intraday_sync


def _time(hms: str) -> dt.datetime:
    return dt.datetime.fromisoformat(f"2026-11-03 {hms}+08:00")


@pytest.fixture
def jobs(tmp_db, monkeypatch):
    tmp_db.execute("INSERT INTO trade_calendar VALUES ('2026-11-03')")
    monkeypatch.setattr(scheduler, "_SCHEDULER", None)
    monkeypatch.setattr(scheduler, "get_db", lambda path: tmp_db)
    monkeypatch.setattr(scheduler, "_now", lambda: _time("10:01:05"))
    monkeypatch.setattr(intraday_sync, "now_cn", scheduler._now)
    return scheduler.build_scheduler()


@pytest.mark.parametrize("result", [{"error": "上游超时"}, {"ok": False}])
def test_guard_records_failure_result(tmp_db, jobs, monkeypatch, result):
    monkeypatch.setattr(intraday_sync, "sync_intraday_snapshot", lambda *a, **kw: result)
    jobs.get_job("intraday_tick").func()
    state = json.loads(tmp_db.get_state("job_last_intraday_tick"))
    assert state["ok"] is False
    assert state["detail"] == result


def test_close_captures_full_market(tmp_db, jobs, monkeypatch):
    def capture(db, cfg, **kw):
        return kw

    monkeypatch.setattr(intraday_sync, "sync_intraday_snapshot", capture)
    jobs.get_job("intraday_close").func()
    state = json.loads(tmp_db.get_state("job_last_intraday_close"))
    assert state["detail"]["force"]
    assert state["detail"]["full"]


def test_next_snapshot_respects_session_boundaries(jobs):
    trigger = jobs.get_job("intraday_tick").trigger
    for now, expected in [
        ("09:17:05", "09:30:00"),
        ("10:01:05", "10:03:00"),
        ("11:29:01", "11:30:00"),
        ("11:30:01", "13:00:00"),
    ]:
        assert trigger.get_next_fire_time(None, _time(now)) == _time(expected)


@pytest.mark.parametrize(
    "hms, recent, immediate",
    [
        ("10:01:05", None, True),
        ("10:01:05", "09:57:00", True),
        ("10:01:05", "10:00:02", False),
        ("10:02:55", None, False),
        ("12:01:05", None, False),
        ("15:01:05", None, False),
    ],
)
def test_startup_only_refreshes_stale_session(tmp_db, jobs, monkeypatch, hms, recent, immediate):
    if recent:
        tmp_db.execute(
            "INSERT INTO intraday_market (date, ts) VALUES (?, ?)", ("2026-11-03", f"2026-11-03 {recent}")
        )
    now = _time(hms)
    monkeypatch.setattr(scheduler, "_now", lambda: now)
    monkeypatch.setattr(jobs, "start", lambda: None)
    scheduler.start_scheduler()
    tick = jobs.get_job("intraday_tick")
    assert (getattr(tick, "next_run_time", None) == now) is immediate
    if immediate:
        assert tick.trigger.get_next_fire_time(now, now) == _time("10:03:00")


def test_nonstandard_interval_preserves_open_and_lunch():
    assert scheduler.intraday_minutes(60) == [570, 630, 690, 780, 840]
    trigger = scheduler._intraday_trigger(60, "Asia/Shanghai")
    for now, expected in [
        ("09:20:00", "09:30:00"),
        ("09:30:01", "10:30:00"),
        ("10:30:01", "11:30:00"),
        ("11:30:01", "13:00:00"),
    ]:
        assert trigger.get_next_fire_time(None, _time(now)) == _time(expected)


def test_late_morning_tick_only_within_1130(tmp_db, jobs, monkeypatch):
    # 任务唤醒较晚时 11:30:01 已属午休，但仍需要上午收盘价。
    now = _time("11:30:03")
    monkeypatch.setattr(scheduler, "_now", lambda: now)
    monkeypatch.setattr(intraday_sync, "now_cn", scheduler._now)

    def failed_snapshot(*args, **kwargs):
        raise RuntimeError("行情已请求")

    monkeypatch.setattr(intraday_sync, "_snapshot_with_fallback", failed_snapshot)
    job = jobs.get_job("intraday_tick")
    job.func()
    state = json.loads(tmp_db.get_state("job_last_intraday_tick"))
    assert "行情已请求" in state["detail"].get("error", "")
    assert job.misfire_grace_time >= 3
    now = _time("11:31:00")
    job.func()
    state = json.loads(tmp_db.get_state("job_last_intraday_tick"))
    assert state["detail"]["skipped"]


def test_stale_calendar_runs_off_startup_path_then_primes_tick(jobs, tmp_db, monkeypatch):
    tmp_db.execute("INSERT INTO trade_calendar VALUES ('2026-12-31')")
    now = dt.datetime.fromisoformat("2027-01-04 10:01:05+08:00")
    monkeypatch.setattr(scheduler, "_now", lambda: now)
    monkeypatch.setattr(jobs, "start", lambda: None)
    calls = []

    def dates(start, end):
        calls.append((start, end))
        return pd.DataFrame({"date": ["2027-01-04", "2027-01-05"]})

    monkeypatch.setattr(history_sync, "_ak_trade_dates", dates)
    scheduler.start_scheduler()
    assert not calls
    refresh = jobs.get_job("calendar_refresh")
    assert refresh.next_run_time == now
    refresh.func()
    assert calls == [("2027-01-01", "2027-12-31")]
    assert tmp_db.count("trade_calendar") == 4
    assert scheduler.is_trading_day(tmp_db)
    assert jobs.get_job("intraday_tick").next_run_time == now
    assert not scheduler.is_trading_day(tmp_db, "2027-01-01")
    refresh.func()
    assert len(calls) == 1


def test_calendar_covered_holiday_does_not_fetch(jobs, tmp_db, monkeypatch):
    tmp_db.execute("INSERT INTO trade_calendar VALUES ('2026-11-05')")
    now = dt.datetime.fromisoformat("2026-11-04 10:01:05+08:00")
    monkeypatch.setattr(scheduler, "_now", lambda: now)
    monkeypatch.setattr(jobs, "start", lambda: None)
    monkeypatch.setattr(history_sync, "_ak_trade_dates", lambda *a: pytest.fail("已覆盖休市日"))
    scheduler.start_scheduler()
    refresh = jobs.get_job("calendar_refresh")
    assert getattr(refresh, "next_run_time", None) is None
    refresh.func()
    assert not scheduler.is_trading_day(tmp_db)
    assert getattr(jobs.get_job("intraday_tick"), "next_run_time", None) is None


def test_stale_calendar_fails_closed_and_can_retry(jobs, tmp_db, monkeypatch):
    tmp_db.execute("UPDATE trade_calendar SET date = '2026-11-02'")
    monkeypatch.setattr(history_sync, "_ak_trade_dates", lambda *a: pd.DataFrame())
    refresh = jobs.get_job("calendar_refresh")
    refresh.func()
    assert not json.loads(tmp_db.get_state("job_last_calendar_refresh"))["ok"]
    assert tmp_db.count("trade_calendar") == 1
    assert not scheduler.is_trading_day(tmp_db)
    monkeypatch.setattr(intraday_sync, "sync_intraday_snapshot", lambda *a, **k: pytest.fail("未确认交易日"))
    jobs.get_job("intraday_tick").func()
    assert not json.loads(tmp_db.get_state("job_last_intraday_tick"))["ok"]
    monkeypatch.setattr(history_sync, "_ak_trade_dates", lambda *a: pd.DataFrame({"date": ["2026-11-03"]}))
    refresh.func()
    assert scheduler.is_trading_day(tmp_db)
    assert refresh.trigger.get_next_fire_time(None, _time("08:00:00")) < _time("09:15:00")


def test_empty_calendar_left_to_startup_sync(jobs, tmp_db, monkeypatch):
    tmp_db.execute("DELETE FROM trade_calendar")
    monkeypatch.setattr(history_sync, "_ak_trade_dates", lambda *a: pytest.fail("空库由启动自检处理"))
    jobs.get_job("calendar_refresh").func()
    assert scheduler.is_trading_day(tmp_db)
    assert tmp_db.count("trade_calendar") == 0
