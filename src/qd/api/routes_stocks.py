"""股票搜索、个股资料与 K 线接口。

复权口径（与 adj_factors 表契约一致）：factor 为后复权累计因子，
hfq = raw * factor，qfq = raw * factor / 该股票最新 factor。
"""

from __future__ import annotations

import re
import threading
import time
from datetime import date, timedelta
from functools import lru_cache

import pandas as pd
from fastapi import APIRouter, HTTPException, Query
from pypinyin import Style, lazy_pinyin

from qd.api.deps import get_database
from qd.chan import compute_segments
from qd.utils.symbols import is_st_name, normalize_code

router = APIRouter(prefix="/api", tags=["stocks"])

ADJUST_MODES = ("none", "qfq", "hfq")
DEFAULT_LIMIT = 20
MAX_LIMIT = 200
SNAPSHOT_TTL = 300.0  # 秒；股票基础信息与最新行情变化很慢

# code_exact/name_exact > code_prefix/name_prefix > name_contains > pinyin
MATCH_TIER = {
    "code_exact": 0,
    "name_exact": 0,
    "code_prefix": 1,
    "name_prefix": 1,
    "name_contains": 2,
    "pinyin": 3,
}
MATCH_SCORE = {
    "code_exact": 100.0,
    "name_exact": 100.0,
    "code_prefix": 80.0,
    "name_prefix": 80.0,
    "name_contains": 60.0,
    "pinyin": 40.0,
}

_SNAPSHOT: dict[str, tuple[float, pd.DataFrame]] = {}
_SNAPSHOT_LOCK = threading.Lock()


@lru_cache(maxsize=20000)
def _initials(name: str) -> str:
    """拼音首字母（小写），按名称缓存，避免全表重复计算。"""
    return "".join(lazy_pinyin(str(name or ""), style=Style.FIRST_LETTER)).lower()


def _num(value, digits: int = 4) -> float | None:
    try:
        if value is None or pd.isna(value):
            return None
        return round(float(value), digits)
    except (TypeError, ValueError):
        return None


def _text(value) -> str:
    return "" if value is None or pd.isna(value) else str(value)[:10]


def _flag(value) -> bool:
    return False if value is None or pd.isna(value) else bool(value)


def _is_delisted(out_date) -> bool:
    return bool(_text(out_date))


# --------------------------------------------------------------------- 搜索
def _snapshot(db) -> pd.DataFrame:
    """股票基础信息 + 每只股票最新日线，带 TTL 缓存。"""
    key = str(db.path)
    now = time.monotonic()
    cached = _SNAPSHOT.get(key)
    if cached and now - cached[0] < SNAPSHOT_TTL:
        return cached[1]

    basic = db.query(
        "SELECT code, name, board, industry, list_date, out_date, is_st FROM stock_basic"
    )
    latest = db.query(
        """
        SELECT code,
               MAX(date) AS last_date,
               arg_max(close, date) AS last_close,
               arg_max(pct_chg, date) AS pct_chg,
               arg_max(amount, date) AS amount
        FROM daily_bars
        GROUP BY code
        """
    )
    frame = basic.copy()
    if frame.empty:
        frame = pd.DataFrame(columns=[
            "code", "name", "board", "industry", "list_date", "out_date", "is_st",
            "last_date", "last_close", "pct_chg", "amount", "is_delisted", "initials",
        ])
    else:
        if not latest.empty:
            frame = frame.merge(latest, on="code", how="left")
        else:
            for col in ("last_date", "last_close", "pct_chg", "amount"):
                frame[col] = None
        frame["code"] = frame["code"].astype(str).str.zfill(6)
        frame["name"] = frame["name"].fillna("").astype(str)
        frame["board"] = frame["board"].fillna("").astype(str)
        frame["industry"] = frame["industry"].fillna("").astype(str)
        frame["is_st"] = frame["is_st"].fillna(False).astype(bool) | frame["name"].map(is_st_name)
        frame["is_delisted"] = frame["out_date"].map(_is_delisted)
        frame["initials"] = frame["name"].map(_initials)

    with _SNAPSHOT_LOCK:
        _SNAPSHOT[key] = (now, frame)
    return frame


def _match_type(code: str, name: str, initials: str, digits: str, ql: str, letters: str) -> str | None:
    name_l = name.lower()
    if len(digits) == 6 and code == digits:
        return "code_exact"
    if ql and name_l == ql:
        return "name_exact"
    if digits and code.startswith(digits):
        return "code_prefix"
    if ql and name_l.startswith(ql):
        return "name_prefix"
    if ql and ql in name_l:
        return "name_contains"
    if letters and initials.startswith(letters):
        return "pinyin"
    return None


@router.get("/stocks/search")
def search_stocks(
    q: str = Query(default=""),
    limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    include_delisted: bool = Query(default=False),
) -> dict:
    query = str(q or "").strip()
    if not query:
        return {"q": "", "count": 0, "items": []}

    digits = re.sub(r"\D", "", query)
    letters = re.sub(r"[^A-Za-z]", "", query).lower()
    ql = query.lower()

    frame = _snapshot(get_database())
    if frame.empty:
        return {"q": query, "count": 0, "items": []}

    rows: list[dict] = []
    for row in frame.itertuples(index=False):
        if bool(row.is_delisted) and not include_delisted:
            continue
        match_type = _match_type(row.code, row.name, row.initials, digits, ql, letters)
        if not match_type:
            continue
        rows.append({
            "code": row.code,
            "name": row.name,
            "board": row.board,
            "industry": row.industry,
            "is_st": bool(row.is_st),
            "is_delisted": bool(row.is_delisted),
            "list_date": _text(row.list_date),
            "out_date": _text(row.out_date),
            "last_date": _text(row.last_date),
            "last_close": _num(row.last_close),
            "pct_chg": _num(row.pct_chg),
            "amount": _num(row.amount, 2),
            "match_type": match_type,
            "score": MATCH_SCORE[match_type],
        })

    if not rows:
        return {"q": query, "count": 0, "items": []}

    rows.sort(
        key=lambda item: (
            MATCH_TIER[item["match_type"]],
            -(item["amount"] or 0.0),
            item["code"],
        )
    )
    return {"q": query, "count": len(rows), "items": rows[:limit]}


# --------------------------------------------------------------------- 资料
def _find_stock(db, code: str) -> pd.Series:
    norm = normalize_code(code)
    if not norm:
        raise HTTPException(status_code=404, detail=f"股票代码非法: {code}")
    df = db.query(
        "SELECT code, name, board, industry, list_date, out_date, is_st "
        "FROM stock_basic WHERE code = ?",
        (norm,),
    )
    if df.empty:
        raise HTTPException(status_code=404, detail=f"股票不存在: {code}")
    return df.iloc[0]


def _factor_count(db, code: str) -> int:
    try:
        df = db.query("SELECT COUNT(*) AS n FROM adj_factors WHERE code = ?", (code,))
    except Exception:  # noqa: BLE001 - 旧库可能尚未建复权因子表
        return 0
    return 0 if df.empty else int(df.iloc[0]["n"] or 0)


def _close_on_or_before(db, code: str, cutoff: str) -> float | None:
    df = db.query(
        "SELECT close FROM daily_bars WHERE code = ? AND date <= ? ORDER BY date DESC LIMIT 1",
        (code, cutoff),
    )
    if df.empty:
        return None
    value = _num(df.iloc[0]["close"])
    return None if value is None else value


@router.get("/stocks/{code}/profile")
def stock_profile(code: str) -> dict:
    db = get_database()
    stock = _find_stock(db, code)
    stock_code = str(stock["code"])
    name = str(stock["name"] or "")
    is_st = _flag(stock["is_st"]) or is_st_name(name)
    is_delisted = _is_delisted(stock["out_date"])

    agg = db.query(
        "SELECT COUNT(*) AS n, MIN(date) AS first_bar, MAX(date) AS last_bar "
        "FROM daily_bars WHERE code = ?",
        (stock_code,),
    )
    bar_count = 0 if agg.empty else int(agg.iloc[0]["n"] or 0)
    first_bar = "" if agg.empty else _text(agg.iloc[0]["first_bar"])
    last_bar = "" if agg.empty else _text(agg.iloc[0]["last_bar"])

    latest = db.query(
        "SELECT date, close, pct_chg, amount FROM daily_bars "
        "WHERE code = ? ORDER BY date DESC LIMIT 1",
        (stock_code,),
    )
    latest_row = {} if latest.empty else latest.iloc[0]
    last_close = _num(latest_row.get("close")) if latest_row is not None and len(latest_row) else None
    latest_pct = _num(latest_row.get("pct_chg")) if last_close is not None else None
    latest_amount = _num(latest_row.get("amount"), 2) if last_close is not None else None

    adj_count = _factor_count(db, stock_code)
    coverage = round(min(1.0, adj_count / bar_count), 4) if bar_count else 0.0

    return_1y = None
    return_3y = None
    if last_bar and last_close is not None:
        base_day = date.fromisoformat(last_bar)
        cutoff_1y = (base_day - timedelta(days=365)).isoformat()
        base_1y = _close_on_or_before(db, stock_code, cutoff_1y)
        if base_1y:
            return_1y = round((last_close / base_1y - 1) * 100, 4)
        cutoff_3y = (base_day - timedelta(days=365 * 3)).isoformat()
        base_3y = _close_on_or_before(db, stock_code, cutoff_3y)
        if base_3y:
            return_3y = round((last_close / base_3y - 1) * 100, 4)

    return {
        "code": stock_code,
        "name": name,
        "board": str(stock["board"] or ""),
        "industry": str(stock["industry"] or ""),
        "is_st": is_st,
        "is_delisted": is_delisted,
        "list_date": _text(stock["list_date"]),
        "out_date": _text(stock["out_date"]),
        "last_date": last_bar,
        "last_close": last_close,
        "latest_pct_chg": latest_pct,
        "latest_amount": latest_amount,
        "bar_count": bar_count,
        "first_bar": first_bar,
        "last_bar": last_bar,
        "adj_factor_count": adj_count,
        "factor_coverage": coverage,
        "return_1y": return_1y,
        "return_3y": return_3y,
        "adjust_available": adj_count > 0,
    }


# --------------------------------------------------------------------- K 线
def _parse_date(value: str, field: str) -> date:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"日期格式非法: {field}={value}") from exc


def _factor_frame(db, code: str) -> pd.DataFrame:
    try:
        return db.query(
            "SELECT date, factor FROM adj_factors WHERE code = ? ORDER BY date",
            (code,),
        )
    except Exception:  # noqa: BLE001 - 无复权因子表时按缺失处理
        return pd.DataFrame(columns=["date", "factor"])


def _load_adjusted_bars(
    db,
    stock_code: str,
    name: str,
    start_day: date | None,
    end_day: date | None,
    mode: str,
) -> dict:
    """读取日线并按 none/qfq/hfq 复权，供 bars 与 chan 接口复用。"""
    latest = db.query("SELECT MAX(date) AS latest FROM daily_bars")
    db_latest = "" if latest.empty else _text(latest.iloc[0]["latest"])
    if not db_latest:
        return {
            "code": stock_code, "name": name, "start": "", "end": "", "adjust": mode,
            "latest_factor": None, "factor_missing": 0, "available": False, "rows": [],
        }

    if end_day is None:
        end_day = date.fromisoformat(db_latest)
    if end_day.isoformat() > db_latest:
        raise HTTPException(status_code=400, detail=f"end 不得超过数据库最新日期 {db_latest}")

    if start_day is None:
        start_day = end_day - timedelta(days=365)
    if start_day > end_day:
        raise HTTPException(status_code=400, detail="start 不得晚于 end")

    bars = db.query(
        """
        SELECT date, open, high, low, close, preclose, volume, amount, turnover,
               pct_chg, is_st, trade_status
        FROM daily_bars
        WHERE code = ? AND date BETWEEN ? AND ?
        ORDER BY date
        """,
        (stock_code, start_day.isoformat(), end_day.isoformat()),
    )

    factors = _factor_frame(db, stock_code)
    factor_map: dict[str, float | None] = {}
    latest_factor: float | None = None
    if not factors.empty:
        for row in factors.itertuples(index=False):
            value = _num(row.factor, 6)
            factor_map[_text(row.date)] = value
            if value is not None:
                latest_factor = value

    if bars.empty:
        return {
            "code": stock_code, "name": name,
            "start": start_day.isoformat(), "end": end_day.isoformat(),
            "adjust": mode, "latest_factor": latest_factor,
            "factor_missing": 0, "available": False, "rows": [],
        }

    rows = []
    missing = 0
    for row in bars.itertuples(index=False):
        day = _text(row.date)
        factor = factor_map.get(day)
        if factor is None:
            missing += 1
        scale = 1.0
        if mode == "hfq":
            scale = factor if factor is not None else 1.0
        elif mode == "qfq":
            scale = factor / latest_factor if factor is not None and latest_factor else 1.0
        rows.append({
            "date": day,
            "open": _num(row.open) if scale == 1.0 else _num(float(row.open) * scale, 6),
            "high": _num(row.high) if scale == 1.0 else _num(float(row.high) * scale, 6),
            "low": _num(row.low) if scale == 1.0 else _num(float(row.low) * scale, 6),
            "close": _num(row.close) if scale == 1.0 else _num(float(row.close) * scale, 6),
            "preclose": _num(row.preclose) if scale == 1.0 else _num(float(row.preclose) * scale, 6),
            "volume": _num(row.volume, 2),
            "amount": _num(row.amount, 2),
            "turnover": _num(row.turnover, 4),
            "pct_chg": _num(row.pct_chg, 4),
            "factor": factor,
            "is_st": _flag(row.is_st) or is_st_name(name),
            "trade_status": _text(row.trade_status) or "normal",
        })

    return {
        "code": stock_code,
        "name": name,
        "start": start_day.isoformat(),
        "end": end_day.isoformat(),
        "adjust": mode,
        "latest_factor": latest_factor,
        "factor_missing": missing,
        "available": True,
        "rows": rows,
    }


def _normalize_adjust(adjust: str) -> str:
    mode = str(adjust or "none").lower()
    if mode not in ADJUST_MODES:
        raise HTTPException(status_code=400, detail=f"adjust 仅支持 {'/'.join(ADJUST_MODES)}")
    return mode


@router.get("/stocks/{code}/bars")
def stock_bars(
    code: str,
    start: str | None = Query(default=None),
    end: str | None = Query(default=None),
    adjust: str = Query(default="none"),
) -> dict:
    mode = _normalize_adjust(adjust)
    db = get_database()
    stock = _find_stock(db, code)
    start_day = _parse_date(start, "start") if start else None
    end_day = _parse_date(end, "end") if end else None
    return _load_adjusted_bars(
        db, str(stock["code"]), str(stock["name"] or ""), start_day, end_day, mode
    )


@router.get("/stocks/{code}/chan")
def stock_chan(
    code: str,
    start: str | None = Query(default=None),
    end: str | None = Query(default=None),
    adjust: str = Query(default="none"),
) -> dict:
    """个股简化缠论段（包含处理 → 分型 → 笔 → 段）。"""
    mode = _normalize_adjust(adjust)
    db = get_database()
    stock = _find_stock(db, code)
    stock_code = str(stock["code"])
    name = str(stock["name"] or "")
    start_day = _parse_date(start, "start") if start else None
    end_day = _parse_date(end, "end") if end else None

    loaded = _load_adjusted_bars(db, stock_code, name, start_day, end_day, mode)
    if not loaded["available"]:
        return {
            "code": stock_code,
            "name": name,
            "start": loaded["start"],
            "end": loaded["end"],
            "adjust": mode,
            "available": False,
            "bar_count": 0,
            "algorithm": "chan_simplified",
            "segments": [],
        }

    rows = loaded["rows"]
    segments = compute_segments(pd.DataFrame(rows))
    return {
        "code": stock_code,
        "name": name,
        "start": loaded["start"],
        "end": loaded["end"],
        "adjust": mode,
        "available": True,
        "bar_count": len(rows),
        "algorithm": "chan_simplified",
        "segments": segments,
    }
