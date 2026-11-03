"""API 依赖：配置、数据库与常用日期解析。"""

from __future__ import annotations

from functools import lru_cache
import threading

from qd.config import load_config
from qd.store.db import Database, get_db
from qd.store.repository import Repository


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
