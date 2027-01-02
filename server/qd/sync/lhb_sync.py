"""龙虎榜按已收盘交易日同步。一次只跑一个区间，榜单与席位逐日原子替换。"""

from __future__ import annotations

import datetime as dt
import threading
from collections.abc import Callable

import pandas as pd

from qd.logging import get_logger
from qd.store.db import Database
from qd.utils.calendar import now_cn, trading_days

log = get_logger("sync.lhb")
_SYNC_LOCK = threading.Lock()


def _cutoff() -> dt.date:
    now = now_cn()
    return now.date() if now.hour >= 15 else now.date() - dt.timedelta(days=1)


def latest_closed_day(db: Database) -> str:
    cutoff = _cutoff()
    rows = db.query("SELECT date FROM trade_calendar WHERE date <= ? ORDER BY date DESC LIMIT 1",
                    (cutoff.isoformat(),))
    if not rows.empty:
        return str(rows.iloc[0]["date"])
    while cutoff.weekday() >= 5:
        cutoff -= dt.timedelta(days=1)
    return cutoff.isoformat()


def trade_days(db: Database, start: str, end: str) -> list[str]:
    """只在日历整表为空时按工作日兜底，避免跨节假日回补时把休市日算成缺口。"""
    first, last = dt.date.fromisoformat(start), dt.date.fromisoformat(end)
    if first > last:
        raise ValueError("开始日期不能晚于结束日期")
    last = min(last, _cutoff())
    if first > last:
        return []
    days = db.query("SELECT date FROM trade_calendar WHERE date BETWEEN ? AND ? ORDER BY date",
                    (first.isoformat(), last.isoformat()))
    if days.empty and not db.count("trade_calendar"):
        return [d.isoformat() for d in trading_days(first, last)]
    return days["date"].tolist()


def complete_days(db: Database, days: list[str]) -> set[str]:
    if not days:
        return set()
    rows = db.query(
        """
        SELECT b.date FROM lhb_board b
        LEFT JOIN lhb_seat s USING (date, code, period)
        WHERE b.date BETWEEN ? AND ?
        GROUP BY b.date HAVING COUNT(s.seat) = COUNT(*)
        """,
        (days[0], days[-1]),
    )
    return set(rows["date"]).intersection(days)


def _replace_day(db: Database, day: str, boards: pd.DataFrame, seats: pd.DataFrame) -> None:
    if boards.empty or seats.empty:
        raise ValueError("龙虎榜或席位为空，可能尚未披露")
    if set(boards["date"]) != {day} or set(seats["date"]) != {day}:
        raise ValueError("龙虎榜数据日期与请求日期不符")
    if not boards["period"].isin(("daily", "multi")).all():
        raise ValueError("无法识别龙虎榜统计周期")
    keys = ["code", "period"]
    if set(boards[keys].itertuples(index=False)) != set(seats[keys].itertuples(index=False)):
        raise ValueError("龙虎榜与席位明细未完整对应")
    # 网络请求在事务外完成，避免阻塞行情查询。重复上榜原因与买卖席位已由数据源归并。
    with db.transaction() as conn:
        conn.register("_lhb_boards", boards)
        conn.register("_lhb_seats", seats)
        conn.execute("DELETE FROM lhb_board WHERE date = ?", (day,))
        conn.execute("DELETE FROM lhb_seat WHERE date = ?", (day,))
        conn.execute("INSERT INTO lhb_board BY NAME SELECT * FROM _lhb_boards")
        conn.execute("INSERT INTO lhb_seat BY NAME SELECT * FROM _lhb_seats")


def sync_lhb(
    db: Database,
    start: str,
    end: str,
    force: bool = False,
    progress: Callable[[dict], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
    *,
    refresh_end: bool = False,
) -> dict:
    """默认仅补缺口。定时任务还会刷新当日，避免过早手动抓取时披露不全。"""
    from qd.providers import lhb

    if not _SYNC_LOCK.acquire(blocking=False):
        raise RuntimeError("已有龙虎榜同步任务运行中")
    try:
        days = trade_days(db, start, end)
        existing = set() if force else complete_days(db, days)
        if refresh_end:
            existing.discard(end)
        result = {
            "status": "running", "total": len(days), "completed": 0, "written": 0,
            "skipped": 0, "failed": 0, "boards": 0, "seats": 0, "errors": [],
        }
        current = ""
        for day in days:
            if should_stop and should_stop():
                result["status"] = "cancelled"
                break
            current = day
            if progress:
                progress({**result, "date": day, "errors": list(result["errors"])})
            if day in existing:
                result["skipped"] += 1
            else:
                try:
                    boards, seats = lhb.fetch_lhb(day)
                    _replace_day(db, day, boards, seats)
                    result["written"] += 1
                    result["boards"] += len(boards)
                    result["seats"] += len(seats)
                except Exception as exc:  # noqa: BLE001 - 单日失败保留旧数据，继续回补其余日期
                    log.warning("%s 龙虎榜同步失败: %s", day, exc)
                    result["failed"] += 1
                    result["errors"].append({"date": day, "error": str(exc)})
            result["completed"] += 1
        else:
            if result["failed"]:
                result["status"] = "failed" if result["failed"] == len(days) else "partial"
            else:
                result["status"] = "done"
        if progress:
            progress({**result, "date": current})
        return result
    finally:
        _SYNC_LOCK.release()
