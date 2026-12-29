"""内容数据卡：给 Growth Hub 生成「每日短线情绪复盘」用的只读聚合接口。

一次返回当日情绪温度、主线/次线、主线强度分时、2~3 只强势股及其分时。
所有口径以 QD 库内数据为准；缺表/缺数据时降级为空并在 `missing` 说明，不抛 500。
"""

from __future__ import annotations

import datetime as dt
import json
import math

import pandas as pd
from fastapi import APIRouter, Query

from qd.api.deps import get_database

router = APIRouter(prefix="/api/content", tags=["content"])

EXPECTED_INTRADAY_TICKS = 82
KEY_CHECKPOINTS = ((9, 30), (10, 0), (11, 0), (13, 30), (14, 30), (15, 0))
CHECKPOINT_TOLERANCE_MINUTES = 6
COMPLETE_MIN_TICKS = 60

# 强势股角色优先级：龙头 → 中军 → 补涨 → 跟风
ROLE_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("龙头", ("总龙", "题材龙", "前排/空间龙", "情绪先锋")),
    ("中军", ("中军/容量核心", "中军")),
    ("补涨", ("补涨",)),
    ("跟风", ("跟风",)),
)
ROLE_ORDER = {role: index for index, (_, roles) in enumerate(ROLE_GROUPS) for role in roles}


def _query(db, sql: str, params: tuple | None = None) -> pd.DataFrame:
    try:
        frame = db.query(sql, params)
    except Exception:  # noqa: BLE001 - 缺表/空库时降级为空
        return pd.DataFrame()
    return pd.DataFrame() if frame is None else frame


def _text(value) -> str:
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    return str(value).strip()


def _num(value) -> float | None:
    try:
        if value is None or pd.isna(value):
            return None
        number = float(value)
        return None if math.isnan(number) or math.isinf(number) else round(number, 4)
    except (TypeError, ValueError):
        return None


def _int(value) -> int:
    number = _num(value)
    return 0 if number is None else int(number)


def _pct(value) -> float | None:
    """0~1 小数转百分比数值（保留 2 位）；已是空返回 None。"""
    number = _num(value)
    return None if number is None else round(number * 100.0, 2)


def _hhmm(ts) -> str:
    text = _text(ts)
    if len(text) >= 16 and text[10] in (" ", "T"):
        return text[11:16]
    return text[-5:] if len(text) >= 5 else text


def _ts_minutes(ts) -> int | None:
    hhmm = _hhmm(ts)
    try:
        hour, minute = hhmm.split(":")
        return int(hour) * 60 + int(minute)
    except (ValueError, AttributeError):
        return None


def _symbol_of(code: str) -> str:
    digits = "".join(ch for ch in str(code) if ch.isdigit())
    if len(digits) != 6:
        return digits
    if digits[0] in ("6", "9"):
        return f"sh{digits}"
    if digits[0] in ("0", "2", "3"):
        return f"sz{digits}"
    return f"bj{digits}"


def _role_group(role: str) -> str:
    for group, roles in ROLE_GROUPS:
        if role in roles:
            return group
    return "其他"


def _target_date(db, date: str | None) -> str:
    text = str(date or "").strip()[:10]
    if text:
        return text
    latest = _query(db, "SELECT MAX(date) AS d FROM market_daily")
    return "" if latest.empty else _text(latest.iloc[0]["d"])


def _json_dict(raw) -> dict:
    text = _text(raw)
    if not text:
        return {}
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _market_row(db, target: str) -> dict:
    frame = _query(db, "SELECT * FROM market_daily WHERE date = ? LIMIT 1", (target,))
    return {} if frame.empty else frame.iloc[0].to_dict()


def _mainline_theme_name(market: dict) -> str:
    for key in ("reason_mainline_theme", "concept_mainline_theme", "mainline_theme"):
        value = _text(market.get(key))
        if value:
            return value
    return ""


def _clean_theme_name(value) -> str:
    text = _text(value)
    return text.split("#", 1)[0] if "#" in text else text


def _resolve_theme_id(db, target: str, name: str) -> str:
    if not name:
        return ""
    queries = (
        ("SELECT theme_id FROM theme_mainline_daily WHERE date = ? AND theme_name = ? LIMIT 1", (target, name)),
        ("SELECT theme_id FROM theme_strength_daily WHERE date = ? AND theme_name = ? LIMIT 1", (target, name)),
        (
            "SELECT theme_code AS theme_id FROM theme_daily "
            "WHERE date = ? AND (theme = ? OR theme LIKE ? || '#%') LIMIT 1",
            (target, name, name),
        ),
        ("SELECT theme_code AS theme_id FROM stock_theme_membership WHERE theme_name = ? LIMIT 1", (name,)),
    )
    for sql, params in queries:
        frame = _query(db, sql, params)
        if not frame.empty:
            value = _text(frame.iloc[0]["theme_id"])
            if value:
                return value
    return ""


def _mainline_info(db, target: str, name: str, theme_id: str) -> dict:
    mainline_row: dict = {}
    frame = _query(
        db,
        "SELECT theme_id, theme_name, tier, score, zt_count, max_board, rs_5d, confidence "
        "FROM theme_mainline_daily WHERE date = ? AND (theme_id = ? OR theme_name = ?) "
        "ORDER BY score DESC LIMIT 1",
        (target, theme_id, name),
    )
    if not frame.empty:
        mainline_row = frame.iloc[0].to_dict()

    strength: dict = {}
    frame = _query(
        db,
        "SELECT theme AS theme_name, theme_code AS theme_id, zt_count, max_board, heat, "
        "cycle_stage, theme_days, theme_state, rs_5d FROM theme_daily "
        "WHERE date = ? AND theme_source = 'concept' "
        "AND (theme_code = ? OR theme = ? OR theme LIKE ? || '#%') "
        "ORDER BY heat DESC LIMIT 1",
        (target, theme_id, name, name),
    )
    if not frame.empty:
        strength = frame.iloc[0].to_dict()
    if not strength:
        frame = _query(
            db,
            "SELECT theme_id, theme_name, zt_count, max_board, heat, heat_pct, rs_5d "
            "FROM theme_strength_daily "
            "WHERE date = ? AND (theme_id = ? OR theme_name = ?) ORDER BY heat DESC LIMIT 1",
            (target, theme_id, name),
        )
        if not frame.empty:
            strength = frame.iloc[0].to_dict()

    return {
        "themeId": theme_id or _text(mainline_row.get("theme_id")),
        "themeName": _clean_theme_name(strength.get("theme_name"))
        or _text(mainline_row.get("theme_name"))
        or name,
        "tier": _text(mainline_row.get("tier")) or "观察",
        "score": _num(mainline_row.get("score")),
        "ztCount": _int(strength.get("zt_count") if strength else mainline_row.get("zt_count")),
        "maxBoard": _int(strength.get("max_board") if strength else mainline_row.get("max_board")),
        "cycleStage": _text(strength.get("cycle_stage")) or _text(strength.get("theme_state")),
        "themeDays": _int(strength.get("theme_days")) if strength else 0,
        "heat": _num(strength.get("heat")) if strength else None,
        "rs5d": _num(strength.get("rs_5d") if strength else mainline_row.get("rs_5d")),
    }


def _secondary_mainlines(db, target: str, primary_name: str, limit: int = 2) -> list[dict]:
    out: list[dict] = []
    frame = _query(
        db,
        "SELECT theme_id, theme_name, tier, score, zt_count, max_board "
        "FROM theme_mainline_daily WHERE date = ? ORDER BY score DESC LIMIT 12",
        (target,),
    )
    for _, row in frame.iterrows():
        name = _text(row.get("theme_name"))
        if not name or name == primary_name:
            continue
        out.append({
            "themeId": _text(row.get("theme_id")),
            "themeName": name,
            "tier": _text(row.get("tier")) or "观察",
            "score": _num(row.get("score")),
            "ztCount": _int(row.get("zt_count")),
            "maxBoard": _int(row.get("max_board")),
        })
        if len(out) >= limit:
            return out
    if len(out) >= limit:
        return out
    fallback = _query(
        db,
        "SELECT theme_code AS theme_id, split_part(theme, '#', 1) AS theme_name, zt_count, max_board, heat "
        "FROM theme_daily WHERE date = ? AND theme_source = 'concept' ORDER BY zt_count DESC, heat DESC LIMIT 8",
        (target,),
    )
    for _, row in fallback.iterrows():
        name = _clean_theme_name(row.get("theme_name"))
        if not name or name == primary_name or any(item["themeName"] == name for item in out):
            continue
        out.append({
            "themeId": _text(row.get("theme_id")),
            "themeName": name,
            "tier": "观察",
            "score": None,
            "ztCount": _int(row.get("zt_count")),
            "maxBoard": _int(row.get("max_board")),
        })
        if len(out) >= limit:
            break
    return out


def _intraday_series(db, target: str, theme_id: str, theme_name: str) -> tuple[list[dict], dict]:
    """主线板块强度分时 + 上证分时；返回 (points, quality)。"""
    market_ts = _query(
        db,
        "SELECT DISTINCT ts FROM intraday_market WHERE date = ? ORDER BY ts",
        (target,),
    )
    ts_values = [_text(value) for value in market_ts["ts"].tolist()] if not market_ts.empty else []
    ticks = len([value for value in ts_values if value])

    if theme_id:
        theme_df = _query(
            db,
            "SELECT ts, theme_name, zt_count, broken_count, max_board, leader_pct, "
            "strength, momentum, theme_state FROM intraday_theme "
            "WHERE date = ? AND theme_code = ? ORDER BY ts",
            (target, theme_id),
        )
    else:
        theme_df = pd.DataFrame()
    if theme_df.empty and theme_name:
        theme_df = _query(
            db,
            "SELECT ts, theme_name, zt_count, broken_count, max_board, leader_pct, "
            "strength, momentum, theme_state FROM intraday_theme "
            "WHERE date = ? AND theme_name = ? ORDER BY ts",
            (target, theme_name),
        )

    idx_df = _query(
        db,
        "SELECT ts, pct_chg FROM intraday_index WHERE date = ? AND code = 'sh000001' ORDER BY ts",
        (target,),
    )
    index_map: dict[str, float | None] = {}
    for _, row in idx_df.iterrows():
        index_map[_text(row.get("ts"))] = _num(row.get("pct_chg"))

    # 同一 ts 若有多条同名题材，取 strength 最大的一条
    by_ts: dict[str, dict] = {}
    for _, row in theme_df.iterrows():
        ts = _text(row.get("ts"))
        if not ts:
            continue
        current = {
            "ts": ts,
            "time": _hhmm(ts),
            "indexPctChg": index_map.get(ts),
            "themeStrength": _num(row.get("strength")),
            "themeZtCount": _int(row.get("zt_count")),
            "themeBrokenCount": _int(row.get("broken_count")),
            "themeMaxBoard": _int(row.get("max_board")),
            "leaderPct": _num(row.get("leader_pct")),
            "themeState": _text(row.get("theme_state")),
        }
        previous = by_ts.get(ts)
        if previous is None or (current["themeStrength"] or -1) > (previous["themeStrength"] or -1):
            by_ts[ts] = current
    points = [by_ts[key] for key in sorted(by_ts)]

    market_minutes = {value for value in (_ts_minutes(ts) for ts in ts_values) if value is not None}
    missing_checkpoints: list[str] = []
    for hour, minute in KEY_CHECKPOINTS:
        target_minutes = hour * 60 + minute
        if not any(abs(value - target_minutes) <= CHECKPOINT_TOLERANCE_MINUTES for value in market_minutes):
            missing_checkpoints.append(f"{hour:02d}:{minute:02d}")

    first = _hhmm(ts_values[0]) if ts_values else ""
    last = _hhmm(ts_values[-1]) if ts_values else ""
    theme_first = points[0]["time"] if points else ""
    theme_last = points[-1]["time"] if points else ""
    complete = bool(
        ticks >= COMPLETE_MIN_TICKS
        and not missing_checkpoints
        and len(points) >= 50
    )
    quality = {
        "intradayStart": first,
        "intradayEnd": last,
        "intradayTicks": ticks,
        "expectedTicks": EXPECTED_INTRADAY_TICKS,
        "intradayComplete": complete,
        "missingCheckpoints": missing_checkpoints,
        "themeStart": theme_first,
        "themeEnd": theme_last,
        "themePointCount": len(points),
    }
    return points, quality


def _role_rows(db, target: str, theme_id: str, theme_name: str) -> pd.DataFrame:
    if theme_id:
        frame = _query(
            db,
            "SELECT theme_id, code, name, role, role_rank, metrics_json "
            "FROM theme_role_daily WHERE date = ? AND theme_id = ? ORDER BY role_rank, code",
            (target, theme_id),
        )
        if not frame.empty:
            return frame
    if theme_name:
        return _query(
            db,
            "SELECT rus.theme_id, rus.code, rus.name, rus.role, rus.role_rank, rus.metrics_json "
            "FROM theme_role_daily rus JOIN theme_mainline_daily m "
            "ON rus.theme_id = m.theme_id AND rus.date = m.date "
            "WHERE rus.date = ? AND m.theme_name = ? ORDER BY rus.role_rank, rus.code",
            (target, theme_name),
        )
    return pd.DataFrame()


def _pick_strong_codes(role_df: pd.DataFrame, limit: int = 3) -> list[tuple[str, str, str]]:
    """按 龙头 → 中军 → 补涨 → 跟风 分组各取一只，再用剩余角色补齐。"""
    if role_df.empty:
        return []
    candidates: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    for _, row in role_df.iterrows():
        code = "".join(ch for ch in _text(row.get("code")) if ch.isdigit()).zfill(6)
        if not code or code in seen:
            continue
        seen.add(code)
        candidates.append((code, _text(row.get("name")), _text(row.get("role"))))
    if not candidates:
        return []

    def rank_key(item: tuple[str, str, str]) -> tuple[int, int]:
        code, _, role = item
        role_index = ROLE_ORDER.get(role, len(ROLE_ORDER))
        return (role_index, next(i for i, c in enumerate(candidates) if c[0] == code))

    ordered = sorted(candidates, key=rank_key)
    picked: list[tuple[str, str, str]] = []
    picked_codes: set[str] = set()
    for group, roles in ROLE_GROUPS:
        for item in ordered:
            if item[2] in roles and item[0] not in picked_codes:
                picked.append(item)
                picked_codes.add(item[0])
                break
        if len(picked) >= limit:
            return picked[:limit]
    for item in ordered:
        if item[0] in picked_codes:
            continue
        picked.append(item)
        picked_codes.add(item[0])
        if len(picked) >= limit:
            break
    return picked[:limit]


def _fallback_strong_codes(db, target: str, theme_name: str, limit: int = 3) -> list[tuple[str, str, str]]:
    frame = _query(
        db,
        "SELECT code, name, boards, is_zt, pct_chg, amount FROM stock_daily_features "
        "WHERE date = ? AND is_zt = TRUE "
        "AND (theme = ? OR theme LIKE ? || '#%' OR theme_primary = ? OR theme_primary LIKE ? || '#%') "
        "ORDER BY boards DESC, amount DESC LIMIT ?",
        (target, theme_name, theme_name, theme_name, theme_name, limit),
    )
    out: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    for _, row in frame.iterrows():
        code = "".join(ch for ch in _text(row.get("code")) if ch.isdigit()).zfill(6)
        if not code or code in seen:
            continue
        seen.add(code)
        out.append((code, _text(row.get("name")), "强势"))
    return out


def _stock_quotes(db, target: str, codes: list[str]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {code: [] for code in codes}
    if not codes:
        return out
    placeholders = ",".join("?" for _ in codes)
    for table in ("intraday_quotes", "intraday_snapshots"):
        frame = _query(
            db,
            f"SELECT code, ts, pct_chg FROM {table} WHERE date = ? AND code IN ({placeholders}) "
            "ORDER BY ts",
            (target, *codes),
        )
        if frame.empty:
            continue
        by_code: dict[str, dict[str, float | None]] = {code: {} for code in codes}
        for _, row in frame.iterrows():
            code = "".join(ch for ch in _text(row.get("code")) if ch.isdigit()).zfill(6)
            if code not in by_code:
                continue
            ts = _text(row.get("ts"))
            if ts:
                by_code[code][ts] = _num(row.get("pct_chg"))
        for code, series in by_code.items():
            if series:
                out[code] = [
                    {"ts": ts, "time": _hhmm(ts), "pctChg": series[ts]}
                    for ts in sorted(series)
                ]
        if any(out[code] for code in codes):
            break
    return out


def _strong_stocks(
    db,
    target: str,
    theme_id: str,
    theme_name: str,
    limit: int = 3,
) -> list[dict]:
    role_df = _role_rows(db, target, theme_id, theme_name)
    picked = _pick_strong_codes(role_df, limit)
    if not picked:
        picked = _fallback_strong_codes(db, target, theme_name, limit)
    if not picked:
        return []
    codes = [item[0] for item in picked]
    placeholders = ",".join("?" for _ in codes)
    feature_df = _query(
        db,
        "SELECT code, name, close, pct_chg, boards, is_zt, is_broken, is_one_word, "
        "amount, theme, industry FROM stock_daily_features "
        f"WHERE date = ? AND code IN ({placeholders})",
        (target, *codes),
    )
    features: dict[str, dict] = {}
    for _, row in feature_df.iterrows():
        code = "".join(ch for ch in _text(row.get("code")) if ch.isdigit()).zfill(6)
        features[code] = row.to_dict()
    quotes = _stock_quotes(db, target, codes)
    stocks: list[dict] = []
    for code, role_name, role in picked:
        feature = features.get(code, {})
        stocks.append({
            "code": code,
            "symbol": _symbol_of(code),
            "name": _text(feature.get("name")) or role_name,
            "role": role,
            "roleGroup": _role_group(role),
            "close": _num(feature.get("close")),
            "pctChg": _num(feature.get("pct_chg")),
            "boards": _int(feature.get("boards")),
            "isZt": bool(feature.get("is_zt")),
            "isBroken": bool(feature.get("is_broken")),
            "isOneWord": bool(feature.get("is_one_word")),
            "amount": _num(feature.get("amount")),
            "theme": _text(feature.get("theme")) or theme_name,
            "industry": _text(feature.get("industry")),
            "intraday": quotes.get(code, []),
        })
    return stocks


def build_daily_review(db, date: str | None = None) -> dict:
    """聚合当日内容数据卡；纯读，不写库。"""
    target = _target_date(db, date)
    if not target:
        return {
            "date": "",
            "available": False,
            "missing": ["market"],
            "asOf": "",
            "dataQuality": {
                "intradayStart": "", "intradayEnd": "", "intradayTicks": 0,
                "expectedTicks": EXPECTED_INTRADAY_TICKS, "intradayComplete": False,
                "missingCheckpoints": [f"{h:02d}:{m:02d}" for h, m in KEY_CHECKPOINTS],
                "themeStart": "",
                "themeEnd": "",
                "themePointCount": 0,
            },
            "sentiment": {},
            "mainline": None,
            "secondaryMainlines": [],
            "intraday": {"themeName": "", "indexName": "上证指数", "points": []},
            "strongStocks": [],
        }

    market = _market_row(db, target)
    missing: list[str] = []
    if not market:
        missing.append("market")

    mainline_name = _mainline_theme_name(market)
    if not mainline_name:
        top = _query(
            db,
            "SELECT theme_name FROM theme_mainline_daily WHERE date = ? ORDER BY score DESC LIMIT 1",
            (target,),
        )
        if not top.empty:
            mainline_name = _text(top.iloc[0]["theme_name"])
    if not mainline_name:
        missing.append("mainline")
    theme_id = _resolve_theme_id(db, target, mainline_name)
    mainline = _mainline_info(db, target, mainline_name, theme_id) if mainline_name else None
    secondary = _secondary_mainlines(db, target, mainline_name)

    points, quality = _intraday_series(db, target, theme_id, mainline_name)
    if not points:
        missing.append("themeIntraday")

    strong_stocks = _strong_stocks(db, target, theme_id, mainline_name) if mainline_name else []
    if not strong_stocks:
        missing.append("strongStocks")
    if strong_stocks and not any(stock["intraday"] for stock in strong_stocks):
        missing.append("stockIntraday")

    market_ts = _query(db, "SELECT MAX(ts) AS ts FROM intraday_market WHERE date = ?", (target,))
    as_of = "" if market_ts.empty else _text(market_ts.iloc[0]["ts"])
    if not as_of:
        as_of = target

    sentiment = {
        "stage": _text(market.get("stage")),
        "heat": _num(market.get("heat")),
        "ztCount": _int(market.get("zt_count")),
        "dtCount": _int(market.get("dt_count")),
        "brokenCount": _int(market.get("broken_count")),
        "maxBoard": _int(market.get("max_board")),
        "promotionRatePercent": _pct(market.get("promotion_rate_all")),
        "promotion1to2Percent": _pct(market.get("promotion_1to2")),
        "promotion2to3Percent": _pct(market.get("promotion_2to3")),
        "promotion3to4plusPercent": _pct(market.get("promotion_3to4plus")),
        "brokenRatePercent": _pct(market.get("broken_rate")),
        "prevZtAvgRetPercent": _num(market.get("prev_zt_avg_ret")),
    }

    return {
        "date": target,
        "available": bool(market) and bool(mainline_name) and bool(strong_stocks),
        "missing": missing,
        "asOf": as_of,
        "dataQuality": quality,
        "sentiment": sentiment,
        "mainline": mainline,
        "secondaryMainlines": secondary,
        "intraday": {
            "themeName": mainline["themeName"] if mainline else mainline_name,
            "indexName": "上证指数",
            "points": points,
        },
        "strongStocks": strong_stocks,
    }


@router.get("/daily-review")
def daily_review(date: str | None = Query(default=None)) -> dict:
    """Growth Hub 内容数据卡：按日期返回情绪、主线、联动分时与强势股。"""
    return build_daily_review(get_database(), date)
