"""盘中实时接口：市场状态、盘中历史、板块强度与活跃个股。"""

from __future__ import annotations

from fastapi import APIRouter, Query

from qd.api.deps import get_config, get_database, latest_date
from qd.api.serializers import records
from qd.sync.intraday_sync import (
    intraday_bars,
    intraday_history,
    latest_intraday,
    latest_intraday_stocks,
    latest_intraday_themes,
    market_status,
)
from qd.utils.calendar import now_cn

router = APIRouter(prefix="/api/intraday", tags=["intraday"])

HISTORY_FIELDS = [
    "ts", "zt_count", "dt_count", "broken_count", "up_count", "down_count",
    "total_amount", "heat", "stage_est", "zt_ratio",
]


def _target_date(db, date: str | None = None) -> str:
    """默认今天（盘中页面始终显示当天）；当天无盘中数据时回退最新日期。"""
    if date:
        return str(date)[:10]
    today = now_cn().date().isoformat()
    try:
        df = db.query("SELECT COUNT(*) AS n FROM intraday_market WHERE date = ?", (today,))
        if not df.empty and int(df.iloc[0]["n"] or 0) > 0:
            return today
    except Exception:  # noqa: BLE001 - 空库/无表时按今天
        pass
    return latest_date(db, "intraday_market") or today


def _interval(schedule: dict) -> int:
    try:
        return max(1, min(int(schedule.get("intraday_interval_minutes", 3)), 60))
    except (TypeError, ValueError):
        return 3


def _next_sync(db) -> str:
    """下一个预计盘中同步时间；收盘/休市返回空串。"""
    cfg = get_config()
    interval = _interval(cfg.get("schedule", {}) or {})
    now = now_cn()
    status = market_status(db, now)
    if status in ("休市", "已收盘"):
        return ""

    minutes: list[int] = []
    for start, end in ((9 * 60 + 30, 11 * 60 + 30), (13 * 60, 15 * 60)):
        minute = start
        while minute <= end:
            minutes.append(minute)
            minute += interval
    for minute in sorted(set(minutes)):
        candidate = now.replace(
            hour=minute // 60, minute=minute % 60, second=0, microsecond=0
        )
        if candidate > now:
            return candidate.strftime("%Y-%m-%d %H:%M")
    if status in ("未开盘", "集合竞价"):
        return now.replace(hour=9, minute=30, second=0, microsecond=0).strftime(
            "%Y-%m-%d %H:%M"
        )
    return ""


def _record_frame(df, fields: list[str] | None = None) -> list[dict]:
    if df is None or df.empty:
        return []
    if fields:
        cols = [col for col in fields if col in df.columns]
        if not cols:
            return []
        df = df[cols]
    return records(df)


@router.get("/status")
def intraday_status(date: str | None = Query(default=None)) -> dict:
    db = get_database()
    target = _target_date(db, date)
    market = latest_intraday(db, target)
    return {
        "date": target,
        "available": bool(market),
        "ts": market.get("ts") or "",
        "market_status": market_status(db),
        "next_sync": _next_sync(db),
        "market": market,
        "themes": _record_frame(latest_intraday_themes(db, target, 20)),
        "stocks": _record_frame(latest_intraday_stocks(db, target, 20)),
    }


@router.get("/history")
def intraday_history_api(date: str | None = Query(default=None)) -> dict:
    db = get_database()
    target = _target_date(db, date)
    hist = intraday_history(db, target)
    return {
        "date": target,
        "available": bool(hist is not None and not hist.empty),
        "rows": _record_frame(hist, HISTORY_FIELDS),
    }


@router.get("/themes")
def intraday_themes_api(
    date: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=200),
) -> dict:
    db = get_database()
    target = _target_date(db, date)
    df = latest_intraday_themes(db, target, limit)
    return {
        "date": target,
        "available": bool(df is not None and not df.empty),
        "ts": "" if df is None or df.empty else str(df.iloc[0]["ts"]),
        "themes": _record_frame(df),
    }


@router.get("/stocks")
def intraday_stocks_api(
    date: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=200),
) -> dict:
    db = get_database()
    target = _target_date(db, date)
    df = latest_intraday_stocks(db, target, limit)
    return {
        "date": target,
        "available": bool(df is not None and not df.empty),
        "ts": "" if df is None or df.empty else str(df.iloc[0]["ts"]),
        "stocks": _record_frame(df),
    }


@router.get("/bars")
def intraday_bars_api(
    code: str = Query(..., min_length=1, max_length=10),
    date: str | None = Query(default=None),
    interval: int = Query(default=3, ge=1, le=30),
) -> dict:
    """池内股票当日 3 分钟价格 K；数据源为盘中快照/轻量报价。"""
    db = get_database()
    target = _target_date(db, date)
    df = intraday_bars(db, code, target, interval)
    return {
        "date": target,
        "code": str(code).strip().zfill(6),
        "interval_minutes": interval,
        "available": bool(df is not None and not df.empty),
        "rows": records(df) if df is not None and not df.empty else [],
    }
