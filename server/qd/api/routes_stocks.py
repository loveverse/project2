"""股票搜索、个股资料与 K 线接口。

复权口径（与 adj_factors 表契约一致）：factor 为后复权累计因子，
hfq = raw * factor，qfq = raw * factor / 该股票最新 factor。
"""

from __future__ import annotations

import json
import re
import threading
import time
from datetime import date, timedelta
from functools import lru_cache

import pandas as pd
from fastapi import APIRouter, HTTPException, Query
from pypinyin import Style, lazy_pinyin

from qd.api.deps import get_database
from qd.api.serializers import records
from qd.store.intraday import display_quotes
from qd.chan import analyze_chan
from qd.features.deviation import benchmark_info, compute_deviation, simulate_next_day
from qd.logging import get_logger
from qd.sync.minute_cache import load_intraday, load_minutes
from qd.utils.calendar import now_cn
from qd.utils.symbols import is_st_name, normalize_code

router = APIRouter(prefix="/api", tags=["stocks"])
log = get_logger("api.stocks")

ADJUST_MODES = ("none", "qfq", "hfq")
DEFAULT_LIMIT = 20
MAX_LIMIT = 200
SNAPSHOT_TTL = 300.0  # 秒；股票基础信息与最新行情变化很慢
SINCE_2023 = date(2023, 1, 3)  # 个股 K 线默认区间起点下限

# 行情工作台接口约束
MINUTE_PERIODS = (5, 15, 30, 60)
MAX_COMPARE = 5
INDEX_NAMES = {
    "sh000001": "上证指数",
    "sz399001": "深证成指",
    "sz399006": "创业板指",
    "sh000688": "科创50",
    "sh000002": "上证A指",
    "sz399107": "深证A指",
    "sz399102": "创业板综指",
}
MAX_PICKS_LIMIT = 50
NO_PICKS_REASON = "当日暂无符合条件的强势股"
MAINLINE_TIERS = {"主线", "启动", "mainline", "launch"}
TIER_WEIGHTS = {
    "主线": 25.0, "mainline": 25.0,
    "启动": 18.0, "launch": 18.0,
    "轮动": 8.0, "rotation": 8.0,
}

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


def _raw(value) -> str:
    """完整文本（不截断）：用于题材 ID / 题材名称等可能超过 10 字符的字段。"""
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    return str(value).strip()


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

    db = get_database()
    frame = _snapshot(db)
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
    # 仅为命中页批量取行情，不能把盘中价格放进基础信息的五分钟缓存。
    items = rows[:limit]
    quotes = display_quotes(db, now_cn().date().isoformat(), [item["code"] for item in items])
    by_code = {quote["code"]: quote for quote in records(quotes)}
    for item in items:
        item["quote"] = by_code.get(item["code"])
    return {"q": query, "count": len(rows), "items": items}


# ------------------------------------------------------- 分时 / 分钟 / 对比 / 选股
def _int(value) -> int:
    try:
        if value is None or pd.isna(value):
            return 0
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def _compare_codes(raw: str) -> list[str]:
    """解析逗号分隔代码：仅保留 6 位数字，去重后最多 5 只。"""
    codes: list[str] = []
    for item in str(raw or "").split(","):
        digits = re.sub(r"\D", "", item)
        if len(digits) != 6:
            continue
        code = normalize_code(digits)
        if code and code not in codes:
            codes.append(code)
    return codes[:MAX_COMPARE]


def _ohlc_map(frame: pd.DataFrame) -> dict[str, dict[str, float]]:
    """date -> 开高低收；缺少开/高/低时用收盘价兜底，保证柱体可绘制。"""
    result: dict[str, dict[str, float]] = {}
    if frame is None or frame.empty:
        return result
    for item in frame.to_dict("records"):
        day = _text(item.get("date"))
        close = _num(item.get("close"), 6)
        if not day or close is None or close <= 0:
            continue
        ohlc = {"close": close}
        for key in ("open", "high", "low"):
            value = _num(item.get(key), 6)
            ohlc[key] = value if value is not None and value > 0 else close
        ohlc["high"] = max(ohlc["high"], ohlc["open"], ohlc["close"])
        ohlc["low"] = min(ohlc["low"], ohlc["open"], ohlc["close"])
        result[day] = ohlc
    return result


def _continuous_bars(frame: pd.DataFrame) -> dict[str, dict[str, float]]:
    """题材指数跨数据源拼接：量级跳变时按比例接续，避免叠加柱体出现断层。"""
    if frame is None or frame.empty:
        return {}
    records = sorted(frame.to_dict("records"), key=lambda item: str(item.get("date") or ""))
    factor = 1.0
    prev_close: float | None = None
    prev_source = ""
    result: dict[str, dict[str, float]] = {}
    for item in records:
        day = _text(item.get("date"))
        close = _num(item.get("close"), 6)
        if not day or close is None or close <= 0:
            continue
        source = _text(item.get("source"))
        if prev_close and prev_close > 0 and source != prev_source:
            ratio = close / prev_close
            if ratio > 3 or ratio < 1 / 3:
                factor *= prev_close / close
        prev_close, prev_source = close, source
        ohlc = {"close": close}
        for key in ("open", "high", "low"):
            value = _num(item.get(key), 6)
            ohlc[key] = value if value is not None and value > 0 else close
        ohlc = {key: value * factor for key, value in ohlc.items()}
        ohlc["high"] = max(ohlc["high"], ohlc["open"], ohlc["close"])
        ohlc["low"] = min(ohlc["low"], ohlc["open"], ohlc["close"])
        result[day] = ohlc
    return result


def _theme_index_code(db, theme_id: str) -> str:
    """从题材强度证据里取对应的概念指数代码（BKxxxx），用于板块柱体开高低收。"""
    if not theme_id:
        return ""
    try:
        row = db.query(
            "SELECT evidence_json FROM theme_strength_daily WHERE theme_id = ? "
            "ORDER BY date DESC LIMIT 1",
            (theme_id,),
        )
    except Exception:  # noqa: BLE001 - 缺表时按无指数处理
        return ""
    if row.empty:
        return ""
    raw = row.iloc[0]["evidence_json"]
    try:
        payload = json.loads(raw) if isinstance(raw, str) else {}
    except (TypeError, ValueError):
        return ""
    return _raw(payload.get("index_code"))


def _compare_series(
    key: str, code: str, name: str, dates: list[str], bars: dict[str, dict[str, float]]
) -> tuple[dict, list[float | None]]:
    """按窗口内首个有效收盘价归一化为 100，并输出归一化开高低收（叠加柱体）。"""
    closes = [(bars.get(day) or {}).get("close") for day in dates]
    base = next((value for value in closes if value is not None and value > 0), None)
    if base is None:
        points = [
            {"date": day, "value": None, "open": None, "high": None, "low": None, "close": None}
            for day in dates
        ]
        last_ret = None
    else:
        points = []
        for day, bar in zip(dates, (bars.get(day) for day in dates)):
            if not bar or bar.get("close") is None:
                points.append(
                    {"date": day, "value": None, "open": None, "high": None, "low": None, "close": None}
                )
                continue
            points.append({
                "date": day,
                "value": round(bar["close"] / base * 100, 4),
                "open": round(bar["open"] / base * 100, 4),
                "high": round(bar["high"] / base * 100, 4),
                "low": round(bar["low"] / base * 100, 4),
                "close": round(bar["close"] / base * 100, 4),
            })
        valid = [value for value in closes if value is not None and value > 0]
        last_ret = round((valid[-1] / base - 1) * 100, 4) if valid else None
    return {"key": key, "code": code, "name": name, "points": points, "last_ret": last_ret}, closes


@router.get("/stocks/compare")
def compare_stocks(
    codes: str = Query(default=""),
    window: int = Query(default=60, ge=1, le=250),
    start: str | None = Query(default=None),
    end: str | None = Query(default=None),
    include_index: bool = Query(default=True),
    index_code: str = Query(default="sh000001"),
    theme_id: str = Query(default=""),
    theme_name: str = Query(default=""),
) -> dict:
    """走势叠加：窗口内首个有效收盘价归一化为 100，支持指数/板块/个股。

    ``start`` 与 ``end`` 同时提供时按主 K 线区间取交易日，保证叠加与上方筛选一致。
    """
    db = get_database()
    selected = _compare_codes(codes)
    empty = {"dates": [], "base_date": "", "window": int(window), "series": []}
    theme_key = _raw(theme_id)
    theme_label = _raw(theme_name)
    # 未提供任何叠加对象时返回空。
    if not selected and not include_index and not theme_key and not theme_label:
        return empty

    latest = db.query("SELECT MAX(date) AS date FROM daily_bars")
    db_latest = "" if latest.empty else _text(latest.iloc[0]["date"])
    end_day = _parse_date(end, "end").isoformat() if end else db_latest
    if not end_day:
        return empty
    start_day = _parse_date(start, "start").isoformat() if start else ""

    if start_day:
        rows = db.query(
            "SELECT DISTINCT date FROM daily_bars WHERE date BETWEEN ? AND ? ORDER BY date",
            (start_day, end_day),
        )
    else:
        rows = db.query(
            "SELECT DISTINCT date FROM daily_bars WHERE date <= ? ORDER BY date DESC LIMIT ?",
            (end_day, int(window)),
        )
    dates = [] if rows.empty else rows["date"].astype(str).str[:10].tolist()
    if not start_day:
        dates.reverse()
    if not dates:
        return empty

    series: list[dict] = []
    raw_values: dict[str, list[float | None]] = {}
    if include_index:
        code = _raw(index_code) or "sh000001"
        index_rows = db.query(
            "SELECT date, open, high, low, close FROM index_bars "
            "WHERE code = ? AND date BETWEEN ? AND ?",
            (code, dates[0], dates[-1]),
        )
        entry, values = _compare_series(
            "index", code, INDEX_NAMES.get(code, code), dates, _ohlc_map(index_rows)
        )
        series.append(entry)
        raw_values[f"index:{code}"] = values

    if theme_key or theme_label:
        resolved = theme_key
        if not resolved and theme_label:
            registry = db.query(
                "SELECT theme_code FROM theme_registry WHERE theme_name = ? LIMIT 1",
                (theme_label,),
            )
            if not registry.empty:
                resolved = _raw(registry.iloc[0]["theme_code"])
            else:
                strength = db.query(
                    "SELECT theme_id FROM theme_strength_daily WHERE theme_name = ? "
                    "ORDER BY date DESC LIMIT 1",
                    (theme_label,),
                )
                if not strength.empty:
                    resolved = _raw(strength.iloc[0]["theme_id"])
        theme_display = theme_label
        theme_bars: dict[str, dict[str, float]] = {}
        if resolved:
            # 优先取题材对应的概念指数（含官方开高低收），再退回题材自身指数
            for index_code in (_theme_index_code(db, resolved), resolved):
                if not index_code:
                    continue
                index_rows = db.query(
                    "SELECT date, open, high, low, close, source FROM theme_index_daily "
                    "WHERE theme_code = ? AND date BETWEEN ? AND ?",
                    (index_code, dates[0], dates[-1]),
                )
                theme_bars = _continuous_bars(index_rows)
                if theme_bars:
                    break
            if not theme_display:
                registry = db.query(
                    "SELECT theme_name FROM theme_registry WHERE theme_code = ? LIMIT 1",
                    (resolved,),
                )
                if not registry.empty:
                    theme_display = _raw(registry.iloc[0]["theme_name"])
            if not theme_bars:
                # 概念指数缺失时退回题材强度表的等权指数收盘
                fallback = db.query(
                    "SELECT date, index_close AS close FROM theme_strength_daily "
                    "WHERE theme_id = ? AND date BETWEEN ? AND ?",
                    (resolved, dates[0], dates[-1]),
                )
                theme_bars = _ohlc_map(fallback)
                if not theme_display:
                    name_row = db.query(
                        "SELECT theme_name FROM theme_strength_daily WHERE theme_id = ? "
                        "ORDER BY date DESC LIMIT 1",
                        (resolved,),
                    )
                    if not name_row.empty:
                        theme_display = _raw(name_row.iloc[0]["theme_name"])
        entry, values = _compare_series(
            "theme", resolved, theme_display or resolved or "板块", dates, theme_bars
        )
        series.append(entry)
        raw_values[f"theme:{resolved}"] = values

    for code in selected:
        stock_rows = db.query(
            "SELECT date, open, high, low, close FROM daily_bars "
            "WHERE code = ? AND date BETWEEN ? AND ?",
            (code, dates[0], dates[-1]),
        )
        basic = db.query("SELECT name FROM stock_basic WHERE code = ?", (code,))
        name = "" if basic.empty else _text(basic.iloc[0]["name"])
        entry, values = _compare_series("stock", code, name, dates, _ohlc_map(stock_rows))
        series.append(entry)
        raw_values[code] = values

    base_date = ""
    for index, day in enumerate(dates):
        if any(values[index] is not None and values[index] > 0 for values in raw_values.values()):
            base_date = day
            break

    return {"dates": dates, "base_date": base_date, "window": int(window), "series": series}


def _tier_weight(tier: str) -> float:
    return TIER_WEIGHTS.get(str(tier or "").strip().lower(), 0.0)


def _is_mainline(tier: str) -> bool:
    return str(tier or "").strip().lower() in MAINLINE_TIERS


def _picks_reasons(
    is_zt: bool, boards: int, theme: str, tier: str, pct: float, amount: float
) -> list[str]:
    reasons: list[str] = []
    if is_zt:
        reasons.append("涨停")
    if boards > 1:
        reasons.append(f"{boards}连板")
    tier_key = str(tier or "").strip().lower()
    label = ""
    if tier_key in ("主线", "mainline"):
        label = "主线"
    elif tier_key in ("启动", "launch"):
        label = "启动"
    elif tier_key in ("轮动", "rotation"):
        label = "轮动"
    if label and theme:
        reasons.append(f"{label}:{theme}")
    reasons.append(f"成交额 {amount / 1e8:.1f} 亿")
    reasons.append(f"涨幅 {pct:.1f}%")
    return reasons


def _picks_item(
    code: str, name: str, price: float, pct: float, amount: float, boards: int,
    is_zt: bool, is_broken: bool, theme: str, tier: str, role: str,
) -> dict:
    score = (
        (40.0 if is_zt else 0.0)
        + float(boards or 0) * 10.0
        + _tier_weight(tier)
        + float(pct) * 1.5
        + min(float(amount) / 1e8, 5.0)
    )
    return {
        "code": code,
        "name": name,
        "price": round(float(price), 4),
        "pct_chg": round(float(pct), 4),
        "amount": round(float(amount), 2),
        "boards": int(boards or 0),
        "is_zt": bool(is_zt),
        "is_broken": bool(is_broken),
        "theme": theme,
        "theme_tier": tier,
        "role": role,
        "score": round(score, 4),
        "reasons": _picks_reasons(is_zt, int(boards or 0), theme, tier, float(pct), float(amount)),
    }


def _role_map(db, date: str) -> dict[str, str]:
    try:
        frame = db.query(
            "SELECT code, role FROM theme_role_daily WHERE date = ? ORDER BY role_rank",
            (date,),
        )
    except Exception:  # noqa: BLE001 - 缺表时无角色
        return {}
    result: dict[str, str] = {}
    for item in frame.to_dict("records"):
        code = normalize_code(item.get("code"))
        role = _raw(item.get("role"))
        if code and role and code not in result:
            result[code] = role
    return result


def _tier_map(db, date: str) -> dict[str, str]:
    try:
        frame = db.query(
            "SELECT theme_name, tier FROM theme_mainline_daily WHERE date = ?", (date,)
        )
    except Exception:  # noqa: BLE001 - 缺表时无主线层级
        return {}
    result: dict[str, str] = {}
    for item in frame.to_dict("records"):
        name = _raw(item.get("theme_name"))
        if name and name not in result:
            result[name] = _raw(item.get("tier"))
    return result


def _picks_pass(
    name: str, is_st: bool, out_date: str, pct: float, amount: float,
    min_pct: float, min_amount: float,
) -> bool:
    if _flag(is_st) or is_st_name(name) or _text(out_date):
        return False
    return pct >= min_pct and amount >= min_amount


def _intraday_theme_map(db, date: str) -> tuple[dict[str, dict], str]:
    """盘中题材上下文：取不晚于 date 的最近主线/强度日，按 theme_id 映射名称与层级。

    盘中 theme_code 来自当日涨停原因分类（R_*），与盘后主题表同一 ID 体系，
    但当日盘后表通常尚未生成，因此向前回退到最近一个已有日。
    """
    ref_date = ""
    try:
        row = db.query(
            "SELECT MAX(date) AS date FROM theme_mainline_daily WHERE date <= ?", (date,)
        )
        if not row.empty and row.iloc[0]["date"] is not None:
            ref_date = str(row.iloc[0]["date"])[:10]
    except Exception:  # noqa: BLE001 - 缺表时无主线上下文
        return {}, ""
    if not ref_date:
        return {}, ""

    result: dict[str, dict] = {}
    try:
        frame = db.query(
            "SELECT theme_id, theme_name, tier FROM theme_mainline_daily WHERE date = ?",
            (ref_date,),
        )
        for item in frame.to_dict("records"):
            theme_id = _raw(item.get("theme_id"))
            if theme_id:
                result[theme_id] = {"name": _raw(item.get("theme_name")), "tier": _raw(item.get("tier"))}
    except Exception:  # noqa: BLE001
        pass
    try:
        frame = db.query(
            "SELECT theme_id, theme_name FROM theme_strength_daily WHERE date = ?",
            (ref_date,),
        )
        for item in frame.to_dict("records"):
            theme_id = _raw(item.get("theme_id"))
            if theme_id and theme_id not in result:
                result[theme_id] = {"name": _raw(item.get("theme_name")), "tier": ""}
    except Exception:  # noqa: BLE001
        pass
    # 当日盘中聚合已带最新题材名称，可补齐盘后表尚未生成的新题材。
    try:
        frame = db.query(
            "SELECT DISTINCT theme_code, theme_name FROM intraday_theme WHERE date = ?",
            (date,),
        )
        for item in frame.to_dict("records"):
            theme_id = _raw(item.get("theme_code"))
            if theme_id and theme_id not in result:
                result[theme_id] = {"name": _raw(item.get("theme_name")), "tier": ""}
    except Exception:  # noqa: BLE001
        pass
    return result, ref_date


def _intraday_picks(
    db, date: str, ts: str, min_pct: float, min_amount: float, mainline_only: bool
) -> list[dict]:
    if not ts:
        return []
    try:
        frame = db.query(
            """
            SELECT q.code, q.price, q.pct_chg, q.amount, q.boards, q.is_zt, q.is_broken,
                   q.theme_code, b.name, b.is_st, b.out_date
            FROM intraday_quotes q
            LEFT JOIN stock_basic b ON b.code = q.code
            WHERE q.date = ? AND q.ts = ?
            ORDER BY q.amount DESC
            """,
            (date, ts),
        )
    except Exception as exc:  # noqa: BLE001 - 缺表时返回空列表
        log.warning("盘中选股查询失败 %s: %s", date, exc)
        return []

    theme_map, ref_date = _intraday_theme_map(db, date)
    role_map = _role_map(db, ref_date) if ref_date else {}
    items: list[dict] = []
    for item in frame.to_dict("records"):
        code = normalize_code(item.get("code"))
        pct = _num(item.get("pct_chg")) or 0.0
        amount = _num(item.get("amount")) or 0.0
        if not code or not _picks_pass(
            _text(item.get("name")), item.get("is_st"), item.get("out_date"),
            pct, amount, min_pct, min_amount,
        ):
            continue
        info = theme_map.get(_raw(item.get("theme_code")), {})
        theme = info.get("name", "")
        tier = info.get("tier", "")
        if mainline_only and not _is_mainline(tier):
            continue
        items.append(_picks_item(
            code=code,
            name=_text(item.get("name")),
            price=_num(item.get("price")) or 0.0,
            pct=pct,
            amount=amount,
            boards=_int(item.get("boards")),
            is_zt=_flag(item.get("is_zt")),
            is_broken=_flag(item.get("is_broken")),
            theme=theme,
            tier=tier,
            role=role_map.get(code, ""),
        ))
    return items


def _latest_feature_date(db, date: str) -> str:
    try:
        row = db.query(
            "SELECT MAX(date) AS date FROM stock_daily_features WHERE date <= ?", (date,)
        )
    except Exception:  # noqa: BLE001
        return ""
    return "" if row.empty else _text(row.iloc[0]["date"])[:10]


def _daily_picks(
    db, date: str, min_pct: float, min_amount: float, mainline_only: bool
) -> list[dict]:
    feature_date = _latest_feature_date(db, date)
    if not feature_date:
        return []
    try:
        frame = db.query(
            "SELECT code, name, close, pct_chg, amount, boards, is_zt, is_broken, "
            "theme, theme_primary, is_st FROM stock_daily_features WHERE date = ?",
            (feature_date,),
        )
    except Exception as exc:  # noqa: BLE001 - 缺表时返回空列表
        log.warning("盘后选股查询失败 %s: %s", feature_date, exc)
        return []

    tier_map = _tier_map(db, feature_date)
    role_map = _role_map(db, feature_date)
    items: list[dict] = []
    for item in frame.to_dict("records"):
        code = normalize_code(item.get("code"))
        name = _text(item.get("name"))
        pct = _num(item.get("pct_chg")) or 0.0
        amount = _num(item.get("amount")) or 0.0
        if not code or not _picks_pass(
            name, item.get("is_st"), "", pct, amount, min_pct, min_amount
        ):
            continue
        theme = _raw(item.get("theme_primary")) or _raw(item.get("theme"))
        tier = tier_map.get(theme, "")
        if mainline_only and not _is_mainline(tier):
            continue
        items.append(_picks_item(
            code=code,
            name=name,
            price=_num(item.get("close")) or 0.0,
            pct=pct,
            amount=amount,
            boards=_int(item.get("boards")),
            is_zt=_flag(item.get("is_zt")),
            is_broken=_flag(item.get("is_broken")),
            theme=theme,
            tier=tier,
            role=role_map.get(code, ""),
        ))
    return items


def _resolve_picks_date(db, date: str | None) -> str:
    """指定日期优先；否则今日有盘中聚合取今日，再回退最新特征日期。"""
    if date:
        return _parse_date(date, "date").isoformat()
    today = now_cn().date().isoformat()
    try:
        row = db.query("SELECT COUNT(*) AS n FROM intraday_market WHERE date = ?", (today,))
        if not row.empty and int(row.iloc[0]["n"] or 0) > 0:
            return today
    except Exception:  # noqa: BLE001
        pass
    latest = _latest_feature_date(db, today)
    return latest or today


def _intraday_ts(db, date: str) -> str:
    try:
        row = db.query("SELECT MAX(ts) AS ts FROM intraday_quotes WHERE date = ?", (date,))
    except Exception:  # noqa: BLE001 - 缺表视为无盘中数据
        return ""
    if row.empty or row.iloc[0]["ts"] is None or pd.isna(row.iloc[0]["ts"]):
        return ""
    # 盘中 tick 时间必须保留完整时刻，不能用日期截断（否则按 ts 关联查不到任何行）。
    return str(row.iloc[0]["ts"]).strip()


@router.get("/stocks/picks")
def stock_picks(
    date: str | None = Query(default=None),
    mode: str = Query(default="auto"),
    min_pct: float = Query(default=3.0),
    min_amount: float = Query(default=1e8),
    mainline_only: bool = Query(default=False),
    limit: int = Query(default=20, ge=1, le=MAX_PICKS_LIMIT),
) -> dict:
    """当日强势股：盘中用最新 tick，盘后用最新特征；涨停/连板/主线优先。"""
    mode = str(mode or "auto").strip().lower()
    if mode not in ("auto", "intraday", "daily"):
        raise HTTPException(status_code=400, detail="mode 仅支持 auto/intraday/daily")

    db = get_database()
    target = _resolve_picks_date(db, date)
    ts = _intraday_ts(db, target)
    resolved = mode
    if mode == "auto":
        resolved = "intraday" if ts else "daily"

    if resolved == "intraday":
        items = _intraday_picks(db, target, ts, min_pct, min_amount, mainline_only)
    else:
        items = _daily_picks(db, target, min_pct, min_amount, mainline_only)

    items.sort(key=lambda item: (-item["score"], -item["amount"], item["code"]))
    items = items[:limit]

    payload = {
        "date": target,
        "mode": resolved,
        "available": bool(items),
        "criteria": {
            "min_pct": min_pct,
            "min_amount": min_amount,
            "mainline_only": bool(mainline_only),
            "limit": int(limit),
        },
        "reason": "" if items else NO_PICKS_REASON,
        "items": items,
    }
    if resolved == "intraday":
        payload["ts"] = ts
    return payload


@router.get("/stocks/{code}/intraday")
def stock_intraday(code: str, date: str | None = Query(default=None)) -> dict:
    """个股分时：连续竞价 bars、均价、昨收、汇总与早/尾盘竞价。"""
    return load_intraday(get_database(), code, date)


@router.get("/stocks/{code}/minutes")
def stock_minutes(
    code: str,
    date: str | None = Query(default=None),
    period: int = Query(default=5),
    days: int = Query(default=5, ge=1, le=64),
) -> dict:
    """按交易日分页。下一页用返回的 older_date 作为 date，归档每页最多 64 日。"""
    if period not in MINUTE_PERIODS:
        allowed = "/".join(str(item) for item in MINUTE_PERIODS)
        raise HTTPException(status_code=400, detail=f"period 仅支持 {allowed}")
    target = str(date)[:10] if date else now_cn().date().isoformat()
    return load_minutes(get_database(), code, target, period=period, days=days)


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


def _first_bar_date(db, code: str) -> date | None:
    """该股票首根日线日期；无行情或日期异常时返回 None。"""
    df = db.query("SELECT MIN(date) AS first_bar FROM daily_bars WHERE code = ?", (code,))
    if df.empty:
        return None
    value = _text(df.iloc[0]["first_bar"])
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _close_on_or_before(db, code: str, cutoff: str) -> float | None:
    df = db.query(
        "SELECT close FROM daily_bars WHERE code = ? AND date <= ? ORDER BY date DESC LIMIT 1",
        (code, cutoff),
    )
    if df.empty:
        return None
    value = _num(df.iloc[0]["close"])
    return None if value is None else value


def _json_list(raw) -> list[str]:
    """公告/定位表中的 JSON 字符串数组，非法或缺失时返回空列表。"""
    try:
        payload = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return []
    if not isinstance(payload, (list, tuple)):
        return []
    return [_raw(item) for item in payload if _raw(item)]


def _stock_regulation(db, code: str, cutoff: str) -> dict:
    """该股最新监管状态（不晚于最新 K 线日期）；缺表或空表返回空对象。"""
    conditions = ["code = ?"]
    params: list = [code]
    if cutoff:
        conditions.append("date <= ?")
        params.append(cutoff)
    try:
        frame = db.query(
            f"SELECT * FROM stock_regulation_daily WHERE {' AND '.join(conditions)} "
            f"ORDER BY date DESC LIMIT 1",
            tuple(params),
        )
    except Exception:  # noqa: BLE001 - 旧库可能尚未建监管日表
        return {}
    if frame.empty:
        return {}
    row = frame.iloc[0]
    return {
        "date": _text(row.get("date")),
        "reg_state": _raw(row.get("reg_state")),
        "is_watch": _flag(row.get("is_watch")),
        "is_severe": _flag(row.get("is_severe")),
        "is_black_room": _flag(row.get("is_black_room")),
        "trade_forbidden": _flag(row.get("trade_forbidden")),
        "dev3": _num(row.get("dev3")),
        "dev10": _num(row.get("dev10")),
        "dev30": _num(row.get("dev30")),
        "monitor_start": _text(row.get("monitor_start")),
        "monitor_until": _text(row.get("monitor_until")),
        "black_room_until": _text(row.get("black_room_until")),
        "reg_reason": _raw(row.get("reg_reason")),
        "anchor_health": _raw(row.get("anchor_health")),
        "next_zt_severe": _flag(row.get("next_zt_severe")),
        "next_zt_reason": _raw(row.get("next_zt_reason")),
    }


def _stock_cycle(db, code: str) -> dict:
    """该股最新一条定位记录中的周期与出现时间字段；缺表或空表返回空对象。"""
    try:
        frame = db.query(
            "SELECT * FROM stock_identity_daily WHERE code = ? "
            "ORDER BY date DESC, theme_id LIMIT 1",
            (code,),
        )
    except Exception:  # noqa: BLE001 - 旧库可能尚未建定位日表
        return {}
    if frame.empty:
        return {}
    row = frame.iloc[0]
    return {
        "date": _text(row.get("date")),
        "theme_id": _raw(row.get("theme_id")),
        "theme_name": _raw(row.get("theme_name")),
        "identities": _json_list(row.get("identities")),
        "primary_identity": _raw(row.get("primary_identity")),
        "leader_state": _raw(row.get("leader_state")),
        "cycle_peak_boards": _int(row.get("cycle_peak_boards")),
        "cycle_zt_count": _int(row.get("cycle_zt_count")),
        "cycle_dt_count": _int(row.get("cycle_dt_count")),
        "cycle_dt_pre_reg": _int(row.get("cycle_dt_pre_reg")),
        "is_arbitrage": _flag(row.get("is_arbitrage")),
        "appear_date": _text(row.get("appear_date")),
        "appear_phase": _raw(row.get("appear_phase")),
        "is_supplement": _flag(row.get("is_supplement")),
        "anchor_health": _raw(row.get("anchor_health")),
        "reg_state": _raw(row.get("reg_state")),
        "is_black_room": _flag(row.get("is_black_room")),
        "trade_forbidden": _flag(row.get("trade_forbidden")),
    }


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
        "regulation": _stock_regulation(db, stock_code, last_bar),
        "cycle": _stock_cycle(db, stock_code),
    }


# ------------------------------------------------------- 偏离值 / T+1 测算
def _deviation_latest(row) -> dict:
    return {
        "date": _text(row.get("date")),
        "dev1": _num(row.get("dev1")),
        "dev3": _num(row.get("dev3")),
        "dev10": _num(row.get("dev10")),
        "dev30": _num(row.get("dev30")),
        "abn_up_count_10d": _int(row.get("abn_up_count_10d")),
        "abn_down_count_10d": _int(row.get("abn_down_count_10d")),
        "severe_up": _flag(row.get("severe_up")),
        "severe_down": _flag(row.get("severe_down")),
        "severe_direction": _raw(row.get("severe_direction")),
        "severe_reasons": [str(item) for item in (row.get("severe_reasons") or [])],
    }


def _deviation_point(row) -> dict:
    return {
        "date": _text(row.get("date")),
        "dev3": _num(row.get("dev3")),
        "dev10": _num(row.get("dev10")),
        "dev30": _num(row.get("dev30")),
        "hit_dev3_up": _flag(row.get("hit_dev3_up")),
        "hit_dev3_down": _flag(row.get("hit_dev3_down")),
        "hit_dev10_up": _flag(row.get("hit_dev10_up")),
        "hit_dev10_down": _flag(row.get("hit_dev10_down")),
        "hit_dev30_up": _flag(row.get("hit_dev30_up")),
        "hit_dev30_down": _flag(row.get("hit_dev30_down")),
    }


def _simulation_payload(simulation: dict) -> dict:
    payload = dict(simulation)
    for key in ("next_pct", "next_index_pct", "dev3", "dev10", "dev30", "headroom_dev10", "headroom_dev30"):
        payload[key] = _num(payload.get(key))
    payload["abn_up_count_10d"] = _int(payload.get("abn_up_count_10d"))
    payload["abn_down_count_10d"] = _int(payload.get("abn_down_count_10d"))
    payload["severe"] = _flag(payload.get("severe"))
    payload["severe_down"] = _flag(payload.get("severe_down"))
    payload["reasons"] = [str(item) for item in (payload.get("reasons") or [])]
    return payload


@router.get("/stocks/{code}/deviation")
def stock_deviation(
    code: str,
    next_pct: float | None = Query(default=None, ge=-100, le=1000),
    next_index_pct: float = Query(default=0.0, ge=-100, le=1000),
    days: int = Query(default=250, ge=30, le=750),
) -> dict:
    """个股相对板块基准的 3/10/30 日复利偏离与 T+1 严重异动测算。"""
    db = get_database()
    stock = _find_stock(db, code)
    stock_code = normalize_code(str(stock["code"]))
    name = str(stock["name"] or "")
    info = benchmark_info(stock_code, name)
    bench = info["benchmark"]

    first_day = _first_bar_date(db, stock_code)
    start_day = max(SINCE_2023, first_day) if first_day else SINCE_2023
    bars = db.query(
        "SELECT date, close, pct_chg FROM daily_bars "
        "WHERE code = ? AND date >= ? ORDER BY date",
        (stock_code, start_day.isoformat()),
    )
    index_frame = pd.DataFrame(columns=["date", "code", "close", "pct_chg"])
    if bench["code"]:
        index_frame = db.query(
            "SELECT date, code, close, pct_chg FROM index_bars "
            "WHERE code = ? AND date >= ? ORDER BY date",
            (bench["code"], SINCE_2023.isoformat()),
        )

    threshold_payload = info["thresholds"]
    base_payload = {
        "code": stock_code,
        "name": name,
        "board": info["board"],
        "board_label": info["board_label"],
        "supported": bool(info["supported"]),
    }
    benchmark_missing = not bench["code"] or index_frame.empty
    if not info["supported"] or benchmark_missing:
        reason = (
            "本工具暂不支持北交所标的"
            if not info["supported"]
            else "基准指数数据缺失，请先同步 sh000002/sz399107/sz399102"
        )
        return {
            **base_payload,
            "benchmark": {
                "code": bench["code"],
                "name": bench["name"],
                "available": False,
                "close": None,
            },
            "thresholds": threshold_payload,
            "latest": None,
            "series": [],
            "simulation": None,
            "reason": reason,
        }

    series_frame = compute_deviation(bars, index_frame, stock_code, name)
    if series_frame.empty:
        return {
            **base_payload,
            "benchmark": {
                "code": bench["code"],
                "name": bench["name"],
                "available": True,
                "close": _num(index_frame.iloc[-1].get("close")),
            },
            "thresholds": threshold_payload,
            "latest": None,
            "series": [],
            "simulation": None,
            "reason": "个股日线数据缺失",
        }

    latest = _deviation_latest(series_frame.iloc[-1])
    series = [
        _deviation_point(row)
        for row in series_frame.tail(int(days)).to_dict("records")
    ]
    simulation = simulate_next_day(
        series_frame,
        stock_code,
        name,
        next_pct=next_pct,
        next_index_pct=next_index_pct,
    )
    return {
        **base_payload,
        "benchmark": {
            "code": bench["code"],
            "name": bench["name"],
            "available": True,
            "close": _num(index_frame.iloc[-1].get("close")),
        },
        "thresholds": threshold_payload,
        "latest": latest,
        "series": series,
        "simulation": _simulation_payload(simulation),
        "reason": "",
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
    *,
    default_start: date | None = None,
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
        start_day = default_start or SINCE_2023
    if start_day < SINCE_2023:
        start_day = SINCE_2023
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
        # 晚于 2023 上市的股票，实际首行才是可查看起点；用它替换请求起点，避免状态条误报 2023-01-03。
        "start": str(rows[0]["date"]) if rows else start_day.isoformat(),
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
    first_day = _first_bar_date(db, str(stock["code"]))
    default_start = max(SINCE_2023, first_day) if first_day else SINCE_2023
    return _load_adjusted_bars(
        db,
        str(stock["code"]),
        str(stock["name"] or ""),
        start_day,
        end_day,
        mode,
        default_start=default_start,
    )


@router.get("/stocks/{code}/chan")
def stock_chan(
    code: str,
    start: str | None = Query(default=None),
    end: str | None = Query(default=None),
    adjust: str = Query(default="none"),
) -> dict:
    """个股缠论全景（包含处理 → 分型 → 笔 → 段 → 中枢/背驰/买卖点）。"""
    mode = _normalize_adjust(adjust)
    db = get_database()
    stock = _find_stock(db, code)
    stock_code = str(stock["code"])
    name = str(stock["name"] or "")
    # start 仅做格式与区间关系校验；计算窗口固定从 2023-01-03 或该股首根 K 线开始。
    start_day = _parse_date(start, "start") if start else None
    end_day = _parse_date(end, "end") if end else None
    if start_day is not None and end_day is not None and start_day > end_day:
        raise HTTPException(status_code=400, detail="start 不得晚于 end")

    first_day = _first_bar_date(db, stock_code)
    calc_start = max(SINCE_2023, first_day) if first_day else SINCE_2023
    loaded = _load_adjusted_bars(db, stock_code, name, calc_start, end_day, mode)

    rows = loaded["rows"]
    latest_context = None
    if rows:
        last = rows[-1]
        latest_context = {
            "code": stock_code,
            "name": name,
            "is_st": bool(last.get("is_st")),
            "trade_status": str(last.get("trade_status") or "normal"),
            "factor_missing": int(loaded.get("factor_missing") or 0),
        }
    analysis = analyze_chan(pd.DataFrame(rows), latest_context=latest_context)

    return {
        "code": stock_code,
        "name": name,
        "start": loaded["start"],
        "end": loaded["end"],
        "adjust": mode,
        "available": bool(loaded["available"] and analysis["available"]),
        "bar_count": len(rows),
        "algorithm": "chan_simplified",
        "version": "v2",
        "fractals": analysis["fractals"],
        "strokes": analysis["strokes"],
        "segments": analysis["segments"],
        "zhongshu": analysis["zhongshu"],
        "trend": analysis["trend"],
        "divergences": analysis["divergences"],
        "signals": analysis["signals"],
        "summary": analysis["summary"],
    }
