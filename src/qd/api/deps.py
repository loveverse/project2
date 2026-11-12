"""API 依赖：配置、数据库与常用日期解析。"""

from __future__ import annotations

import datetime as dt
from functools import lru_cache
import threading

from qd.config import load_config
from qd.store.db import Database, get_db
from qd.store.repository import Repository
from qd.utils.calendar import now_cn


@lru_cache(maxsize=1)
def get_config() -> dict:
    return load_config()


_READY: set[str] = set()
_READY_LOCK = threading.Lock()


def get_database() -> Database:
    db = get_db(get_config()["app"]["db_path"])
    if db.path not in _READY:
        with _READY_LOCK:
            if db.path not in _READY:
                db.init_schema()
                _READY.add(db.path)
    return db


def get_repo() -> Repository:
    return Repository(get_database())


def latest_date(db: Database, table: str = "market_daily") -> str:
    try:
        df = db.query(f"SELECT date FROM {table} ORDER BY date DESC LIMIT 1")
    except Exception:  # noqa: BLE001 - 空库/无表时返回空
        return ""
    return "" if df.empty else str(df.iloc[0]["date"])[:10]


def resolve_date(db: Database, date: str | None, table: str = "market_daily") -> str:
    date = str(date or "")[:10]
    return date or latest_date(db, table)


def _is_trade_day(db: Database, today: str) -> bool:
    """判断 today 是否交易日：优先交易日历，日历为空/缺表时按工作日兜底。"""
    try:
        frame = db.query(
            "SELECT COUNT(*) AS total, "
            "SUM(CASE WHEN date = ? THEN 1 ELSE 0 END) AS hit FROM trade_calendar",
            (today,),
        )
        if frame is not None and not frame.empty:
            total = int(frame.iloc[0]["total"] or 0)
            if total > 0:
                return int(frame.iloc[0]["hit"] or 0) > 0
    except Exception:  # noqa: BLE001 - 缺表/查询失败按工作日兜底
        pass
    try:
        return dt.date.fromisoformat(today).weekday() < 5
    except ValueError:
        return False


def _has_day_data(db: Database, today: str) -> bool:
    """当日是否已有盘中快照或日线数据。"""
    for table in ("intraday_market", "market_daily"):
        try:
            frame = db.query(f"SELECT COUNT(*) AS n FROM {table} WHERE date = ?", (today,))
        except Exception:  # noqa: BLE001 - 缺表视为当日无数据
            continue
        if frame is not None and not frame.empty and int(frame.iloc[0]["n"] or 0) > 0:
            return True
    return False


def resolve_live_date(db: Database, date: str | None) -> str:
    """工作台默认日期：显式传入原样返回；否则交易日且当日已有数据时取当天，回退最近交易日。"""
    text = str(date or "").strip()
    if text:
        return text[:10]
    try:
        today = now_cn().date().isoformat()
        if _is_trade_day(db, today) and _has_day_data(db, today):
            return today
    except Exception:  # noqa: BLE001 - 任何查询异常都降级到最近交易日
        pass
    return latest_date(db, "market_daily")
