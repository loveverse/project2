"""龙虎榜每日披露、席位映射与历史复盘。"""

from __future__ import annotations

import threading
from datetime import date
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from qd.api import jobs
from qd.api.deps import get_database
from qd.api.serializers import records
from qd.features import lhb
from qd.providers import hithink_lhb
from qd.sync.lhb_sync import complete_days, latest_closed_day, sync_lhb, trade_days

router = APIRouter(prefix="/api/lhb", tags=["lhb"])
_JOB = "lhb_sync"
_SUBMIT_LOCK = threading.Lock()


class Mapping(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    seat: str = Field(min_length=2, max_length=150)
    alias: str = Field(min_length=1, max_length=40)
    source: str = Field(default="", max_length=600)
    note: str = Field(default="", max_length=300)
    valid_from: date | None = None
    valid_to: date | None = None
    enabled: bool = True


class SyncRange(BaseModel):
    start: date
    end: date
    force: bool = False


def _range(start: date, end: date, closed: str) -> tuple[str, str]:
    if start > end:
        raise HTTPException(400, "开始日期不能晚于结束日期")
    if end.isoformat() > closed:
        raise HTTPException(400, f"结束日期不能晚于最近已收盘交易日 {closed}")
    return start.isoformat(), end.isoformat()


@router.get("/board")
def get_board(day: date | None = None) -> dict:
    db = get_database()
    closed = latest_closed_day(db)
    dates = db.query("SELECT DISTINCT date FROM lhb_board WHERE date <= ? ORDER BY date DESC", [closed])
    dates = dates["date"].tolist()
    target = day.isoformat() if day else (dates[0] if dates else closed)
    links = lhb.mappings(db)
    calendar = db.query("SELECT date FROM trade_calendar ORDER BY date LIMIT 1")
    return {
        "date": target, "dates": dates, "closed": closed, "mappings": links,
        "calendar_start": calendar.iloc[0]["date"] if not calendar.empty else "",
        "rows": lhb.board(db, target, links) if target in dates else [],
        "sync": sync_status(), "hithink_configured": hithink_lhb.configured(),
    }


@router.get("/hithink")
def hithink_board(day: date, kind: hithink_lhb.BoardType) -> dict:
    db = get_database()
    first, last = _range(day, day, latest_closed_day(db))
    if not trade_days(db, first, last):
        raise HTTPException(400, "请选择已收盘交易日")
    if not hithink_lhb.configured():
        raise HTTPException(503, "后端未配置 HITHINK_FINANCE_API_KEY")
    try:
        return hithink_lhb.fetch_board(first, kind)
    except hithink_lhb.BoardError as exc:
        raise HTTPException(502, str(exc)) from None


@router.put("/mapping")
def save_mapping(item: Mapping) -> dict:
    if item.valid_from and item.valid_to and item.valid_from > item.valid_to:
        raise HTTPException(400, "有效期起始日期不能晚于结束日期")
    if any(word in item.seat for word in ("机构专用", "股通专用", "机构投资者", "自然人")):
        raise HTTPException(400, "匿名或汇总席位不能关联游资别名")
    if item.source:
        try:
            parts = urlsplit(item.source)
            if parts.scheme not in ("https", "http") or not parts.hostname:
                raise ValueError
        except ValueError as exc:
            raise HTTPException(400, "来源请填写完整的网页地址") from exc
    db = get_database()
    db.execute(
        """INSERT OR REPLACE INTO lhb_mapping (seat,alias,source,note,valid_from,valid_to,enabled)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        [item.seat, item.alias, item.source, item.note,
         item.valid_from and item.valid_from.isoformat(), item.valid_to and item.valid_to.isoformat(),
         item.enabled],
    )
    return {"ok": True}


@router.delete("/mapping")
def reset_mapping(seat: str, alias: str) -> dict:
    get_database().execute("DELETE FROM lhb_mapping WHERE seat = ? AND alias = ?", (seat, alias))
    return {"ok": True}


@router.get("/ranking")
def get_ranking(kind: lhb.Kind, start: date, end: date, period: lhb.Period = "daily") -> dict:
    db = get_database()
    first, last = _range(start, end, latest_closed_day(db))
    days = trade_days(db, first, last)
    have = complete_days(db, days)
    return {
        "rows": records(lhb.ranking(db, kind, period, first, last)),
        "expected": len(days), "covered": len(have), "missing": sorted(set(days) - have),
    }


@router.get("/history")
def get_history(
    kind: lhb.Kind, start: date, end: date, subject: str = Query(min_length=1, max_length=150),
    period: lhb.Period = "daily", direction: lhb.Direction = "all",
) -> dict:
    db = get_database()
    closed = latest_closed_day(db)
    first, last = _range(start, end, closed)
    frame = lhb.history(db, kind, subject, period, first, last, direction, closed)
    return {"rows": records(frame), "summary": lhb.summarize(frame), "as_of": closed}


@router.get("/sync")
def sync_status() -> dict:
    job = jobs.get(_JOB)
    if not job:
        return {"status": "idle"}
    result = job.result or job.progress
    return {**result, "status": result.get("status", job.status) if job.status == "done" else job.status,
            "error": job.error, "stopping": job.cancel_requested}


@router.post("/sync")
def start_sync(payload: SyncRange) -> dict:
    db = get_database()
    first, last = _range(payload.start, payload.end, latest_closed_day(db))
    if not trade_days(db, first, last):
        raise HTTPException(400, "区间内没有已收盘交易日，请核对日期与交易日历")
    with _SUBMIT_LOCK:
        current = jobs.get(_JOB)
        if current and current.status == "running":
            raise HTTPException(409, "龙虎榜同步中，请等待当前任务完成")
        jobs.submit(_JOB, _JOB, lambda: sync_lhb(
            db, first, last, force=payload.force,
            progress=lambda state: jobs.update_progress(_JOB, state),
            should_stop=lambda: current_job.cancel_requested if (current_job := jobs.get(_JOB)) else False,
        ))
    return sync_status()


@router.delete("/sync")
def cancel_sync() -> dict:
    jobs.request_cancel(_JOB)
    return sync_status()
