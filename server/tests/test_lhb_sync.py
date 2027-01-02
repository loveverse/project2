"""龙虎榜回补、原子写入、盘后定时任务。所有用例均使用临时库与模拟数据源。"""

import datetime as dt
import json

import pandas as pd
import pytest

from qd import scheduler
from qd.providers import lhb
from qd.sync import lhb_sync


def _day(day, name="示例", periods=("daily",)):
    boards, seats = [], []
    for period in periods:
        key = {"date": day, "code": "000001", "period": period}
        boards.append({
            **key, "name": name, "reason": "测试原因", "close": 15.8,
            "pct_chg": 4.8, "buy": 500, "sell": 100, "net": 400,
        })
        for rank in (1, 2):
            seats.append({
                **key, "seat": "机构专用", "buy_rank": rank, "sell_rank": None,
                "buy": 400 - 100 * rank, "sell": 50, "net": 350 - 100 * rank,
            })
    return pd.DataFrame(boards), pd.DataFrame(seats)


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    monkeypatch.setattr(lhb_sync, "now_cn", lambda: dt.datetime.fromisoformat("2024-01-09 18:30+08:00"))
    monkeypatch.setattr(lhb, "fetch_lhb", _day)


def test_trade_days_use_closed_calendar_and_empty_calendar_fallback(tmp_db, monkeypatch):
    assert lhb_sync.trade_days(tmp_db, "2024-01-05", "2024-01-10") == [
        "2024-01-05", "2024-01-08", "2024-01-09"
    ]
    assert lhb_sync.latest_closed_day(tmp_db) == "2024-01-09"
    tmp_db.execute("INSERT INTO trade_calendar VALUES ('2024-01-05'), ('2024-01-09'), ('2024-01-10')")
    assert lhb_sync.trade_days(tmp_db, "2024-01-08", "2024-01-08") == []
    monkeypatch.setattr(lhb_sync, "now_cn", lambda: dt.datetime(2024, 1, 9, 14, 59))
    assert lhb_sync.latest_closed_day(tmp_db) == "2024-01-05"
    assert lhb_sync.trade_days(tmp_db, "2024-01-05", "2024-01-10") == ["2024-01-05"]
    monkeypatch.setattr(lhb_sync, "now_cn", lambda: dt.datetime(2024, 1, 9, 15))
    assert lhb_sync.latest_closed_day(tmp_db) == "2024-01-09"
    with pytest.raises(ValueError):
        lhb_sync.sync_lhb(tmp_db, "2024-01-09", "2024-01-08")


def test_replace_idempotent_preserves_anonymous_seats_and_repairs_gap(tmp_db, monkeypatch):
    target = "2024-01-09"
    monkeypatch.setattr(lhb, "fetch_lhb", lambda d: _day(d, periods=("daily", "multi")))
    run = lhb_sync.sync_lhb(tmp_db, target, target)
    assert (run["written"], run["boards"], run["seats"]) == (1, 2, 4)
    assert lhb_sync.sync_lhb(tmp_db, target, target)["skipped"] == 1
    tmp_db.execute("DELETE FROM lhb_seat WHERE period='multi'")
    assert lhb_sync.sync_lhb(tmp_db, target, target)["written"] == 1
    assert tmp_db.count("lhb_seat") == 4
    monkeypatch.setattr(lhb, "fetch_lhb", lambda day: _day(day, name="更正"))
    assert lhb_sync.sync_lhb(tmp_db, target, target, force=True)["status"] == "done"
    assert tmp_db.query("SELECT name FROM lhb_board")["name"].tolist() == ["更正"]
    assert tmp_db.query("SELECT seat FROM lhb_seat")["seat"].tolist() == ["机构专用", "机构专用"]


def test_rollback_both_tables_if_seat_insert_fails(tmp_db, monkeypatch):
    target = "2024-01-09"
    lhb_sync.sync_lhb(tmp_db, target, target)
    boards, seats = _day(target, name="错误批次")
    seats["net"] = None  # 触发第二张表的非空约束
    monkeypatch.setattr(lhb, "fetch_lhb", lambda day: (boards, seats))
    result = lhb_sync.sync_lhb(tmp_db, target, target, force=True)
    assert result["status"] == "failed"
    assert tmp_db.query("SELECT name FROM lhb_board")["name"].tolist() == ["示例"]
    assert tmp_db.count("lhb_seat") == 2


def test_partial_failure_continues_and_tracks_progress(tmp_db, monkeypatch):
    def fetch(day):
        if day == "2024-01-03":
            raise TimeoutError("超时")
        boards, seats = _day(day)
        if day == "2024-01-04":
            seats = seats.head(0)
        if day == "2024-01-05":
            boards["date"] = "2024-01-04"
        if day == "2024-01-08":
            seats["period"] = "multi"
        return boards, seats

    monkeypatch.setattr(lhb, "fetch_lhb", fetch)
    progress = []
    run = lhb_sync.sync_lhb(tmp_db, "2024-01-03", "2024-01-10", progress=progress.append)
    assert run["status"] == "partial"
    assert run["failed"] == 4
    assert run["errors"][0] == {"date": "2024-01-03", "error": "超时"}
    assert progress[0]["errors"] == []
    assert progress[-1]["completed"] == progress[-1]["total"] == 5
    assert tmp_db.query("SELECT date FROM lhb_board")["date"].tolist() == ["2024-01-09"]


def test_cancel_keeps_finished_days_and_releases_lock(tmp_db, monkeypatch):
    calls = []

    def fetch(day):
        with pytest.raises(RuntimeError, match="运行中"):
            lhb_sync.sync_lhb(tmp_db, day, day)
        calls.append(day)
        return _day(day)

    monkeypatch.setattr(lhb, "fetch_lhb", fetch)
    run = lhb_sync.sync_lhb(tmp_db, "2024-01-08", "2024-01-09", should_stop=lambda: bool(calls))
    assert run["status"] == "cancelled"
    assert run["written"] == 1
    assert lhb_sync.sync_lhb(tmp_db, "2024-01-08", "2024-01-09")["skipped"] == 1
    assert calls == ["2024-01-08", "2024-01-09"]


def test_evening_scheduler_refreshes_today_and_repairs_previous_four(tmp_db, monkeypatch):
    monkeypatch.setattr(scheduler, "_SCHEDULER", None)
    monkeypatch.setattr(scheduler, "get_db", lambda path: tmp_db)
    monkeypatch.setattr(scheduler, "_now", lhb_sync.now_cn)
    lhb_sync.sync_lhb(tmp_db, "2024-01-08", "2024-01-09")
    job = scheduler.build_scheduler().get_job("lhb_sync")
    assert job.trigger.get_next_fire_time(None, scheduler._now()) == scheduler._now()
    job.func()
    state = json.loads(tmp_db.get_state("job_last_lhb_sync"))
    assert state["ok"]
    assert state["detail"]["skipped"] == 1
    assert state["detail"]["written"] == 4
    assert tmp_db.count("lhb_board") == 5
    monkeypatch.setattr(lhb, "fetch_lhb", lambda day: (pd.DataFrame(), pd.DataFrame()))
    job.func()
    assert not json.loads(tmp_db.get_state("job_last_lhb_sync"))["ok"]
    assert tmp_db.count("lhb_board") == 5
