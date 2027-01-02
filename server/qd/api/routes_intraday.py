"""盘中实时接口：市场状态、盘中历史、板块强度与活跃个股。"""

from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Query

from qd.api.deps import get_config, get_database, latest_date
from qd.api.serializers import records, row_dict
from qd.scheduler import intraday_interval, intraday_minutes
from qd.store.intraday import display_quotes
from qd.sync.intraday_sync import (
    intraday_bars,
    intraday_history,
    latest_intraday,
    latest_intraday_stocks,
    latest_intraday_themes,
    market_status,
)
from qd.utils.calendar import now_cn
from qd.utils.symbols import normalize_code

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


def _next_sync(now: dt.datetime, status: str, interval: int, close: str) -> str:
    """从各时段开盘起算，与调度器一样保留上午最后一轮和收盘定稿。"""
    if status in ("休市", "已收盘"):
        return ""
    for minute in intraday_minutes(interval):
        candidate = now.replace(hour=minute // 60, minute=minute % 60, second=0, microsecond=0)
        if candidate > now:
            return candidate.strftime("%Y-%m-%d %H:%M")
    return f"{now.date()} {close}" if close > now.strftime("%H:%M") else ""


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
    cfg = get_config()
    interval = intraday_interval(cfg)
    close = str((cfg.get("schedule") or {}).get("intraday_close", "15:00"))
    target = _target_date(db, date)
    market = latest_intraday(db, target)
    ts = market.get("ts") or ""
    now = now_cn()
    status = market_status(db, now)
    cutoff = (now - dt.timedelta(minutes=2 * interval)).strftime("%Y-%m-%d %H:%M:%S")
    live = status == "交易中" and (not date or target == now.date().isoformat())
    expected = market.get("expected") or 0
    return {
        "date": target,
        "available": bool(market),
        "ts": ts,
        "market_status": status,
        "stale": live and (not ts or target != now.date().isoformat() or ts < cutoff),
        "partial": expected > 0 and (market.get("missing") or 0) > expected * 0.01,
        "next_sync": _next_sync(now, status, interval, close),
        "market": market,
        "themes": _record_frame(latest_intraday_themes(db, target, 20, ts=ts)),
        "stocks": _record_frame(latest_intraday_stocks(db, target, 20, ts=ts)),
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


@router.get("/quote")
def stock_quote(code: str = Query(..., min_length=1, max_length=10)) -> dict:
    """终端最新报价只读本地行情，保留真实数据日和时刻，同日收盘后以日线为准。"""
    db = get_database()
    stock = normalize_code(code)
    today = now_cn().date().isoformat()
    frame = display_quotes(db, today, [stock])
    if frame.empty:
        return {"code": stock, "available": False}
    return {"available": True, **row_dict(frame.iloc[0])}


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
