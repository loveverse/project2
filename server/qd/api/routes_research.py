"""研究接口：赚钱效应、叠加序列、主线/双龙与题材分组。

数据来自 v2 题材表与旧行情表；缺表/空表一律降级为空结果，不抛 500。
"""

from __future__ import annotations

import json
from datetime import date as date_type

import pandas as pd
from fastapi import APIRouter, Query

from qd.api.deps import get_database, latest_date
from qd.features.playbook import load_playbook

router = APIRouter(prefix="/api/research", tags=["research"])

TIER_MAINLINE = "主线"
TIER_ROTATION = "轮动"
TIER_RETREAT = "退潮"
_TIER_ACTIVE = (TIER_MAINLINE, TIER_ROTATION)
# 兼容英文字段口径（历史测试/外部特征可能写入英文 tier）
_TIER_ALIASES = {TIER_MAINLINE: ("mainline",), TIER_ROTATION: ("rotation",)}

_ROLE_PRIORITY = {
    "情绪先锋": 1,
    "前排/空间龙": 2,
    "中军/容量核心": 3,
    "跟风": 4,
    "补涨": 5,
}

_STATE_SECOND_WAVE = "二波启动"
_EVENT_TYPES = ("首板", "晋级", "断板", "首阴", "反包", "二波", "补涨", "卡位", "伴生")

_MONEY_FIELDS = (
    "prev_zt_avg_ret", "prev_zt_median_ret", "prev_zt_big_loss_ratio",
    "promotion_rate_all", "promotion_1to2",
    "promotion_2to3", "promotion_3to4plus", "first_board_premium",
    "prev_broken_repair_rate", "limit_amount_ratio", "index_ret",
)

# 定位表核心列与新口径扩展列：旧库可能缺扩展列，按 duckdb_columns 裁剪后降级为空值
_IDENTITY_CORE_COLUMNS = (
    "theme_id", "theme_name", "code", "identities", "primary_identity",
    "is_early", "is_cross", "is_anomaly_ok", "leader_state",
)
_IDENTITY_EXTRA_COLUMNS = (
    "reg_state", "is_black_room", "black_room_until", "trade_forbidden",
    "cycle_peak_boards", "cycle_zt_count", "cycle_dt_count", "cycle_dt_pre_reg",
    "is_arbitrage", "appear_date", "appear_phase", "is_supplement",
    "is_launch_leader", "anchor_health", "next_zt_severe", "next_zt_reason",
)
_STRENGTH_CORE_COLUMNS = ("theme_id", "zt_20cm", "persistence")
_STRENGTH_LEADER_COLUMNS = (
    "leader_mode", "cycle_leader_code", "cycle_leader_name",
    "cycle_leader_peak_boards", "leader_reg_state", "anchor_health",
)


# ---------------------------------------------------------------------------
# 通用工具
# ---------------------------------------------------------------------------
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


def _date_text(value) -> str:
    return _text(value)[:10]


def _num(value) -> float | None:
    try:
        if value is None or pd.isna(value):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _int(value, default: int = 0) -> int:
    try:
        if value is None or pd.isna(value):
            return default
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _flag(value) -> bool:
    return False if value is None or pd.isna(value) else bool(value)


def _limit(value: int, low: int, high: int) -> int:
    return max(low, min(high, int(value)))


def _table_columns(db, table: str) -> set[str]:
    """读取表列名；旧库无 duckdb_columns 或表不存在时返回空集合。"""
    try:
        frame = db.query(
            "SELECT column_name FROM duckdb_columns() WHERE table_name = ?", (table,)
        )
    except Exception:  # noqa: BLE001 - 缺表/旧引擎时按未知列处理
        return set()
    if frame is None or frame.empty or "column_name" not in frame.columns:
        return set()
    return {_text(value) for value in frame["column_name"].tolist() if _text(value)}


def _select_columns(
    db, table: str, required: tuple[str, ...], extra: tuple[str, ...]
) -> list[str]:
    """核心列必选，扩展列按实际表结构裁剪，避免旧库缺列导致整条查询失败。"""
    available = _table_columns(db, table)
    if not available:
        return list(required)
    return [*required, *(column for column in extra if column in available)]


def _parse_codes(raw: str | None, limit: int = 3) -> list[str]:
    out: list[str] = []
    for part in str(raw or "").split(","):
        code = part.strip()
        if not code:
            continue
        if code.endswith(".0"):
            code = code[:-2]
        if code.isdigit() and len(code) < 6:
            code = code.zfill(6)
        if code not in out:
            out.append(code)
        if len(out) >= limit:
            break
    return out


def _target_date(db, date: str | None) -> tuple[str, str]:
    """返回 (查询用日期, 响应展示日期)；无任何数据时展示日期为空。"""
    explicit = _date_text(date)
    latest = latest_date(db, "theme_strength_daily")
    query_date = explicit or latest or date_type.today().isoformat()
    return query_date, (explicit or latest)


def _window_dates(db, target: str, window: int) -> list[str]:
    for table, extra in (
        ("index_bars", " AND code = 'sh000001'"),
        ("market_daily", ""),
        ("theme_strength_daily", ""),
        ("daily_bars", ""),
    ):
        frame = _query(
            db,
            f"SELECT DISTINCT date FROM {table} WHERE date <= ?{extra} "
            f"ORDER BY date DESC LIMIT ?",
            (target, window),
        )
        if not frame.empty:
            return sorted({_date_text(value) for value in frame["date"].tolist() if _date_text(value)})
    return []


def _value_map(db, sql: str, params: tuple, value_col: str) -> dict[str, float]:
    """单值序列 → {date: value}；同日期多行取最大值，保持窗口内唯一。"""
    frame = _query(db, sql, params)
    if frame.empty or "date" not in frame.columns:
        return {}
    out: dict[str, float] = {}
    for _, row in frame.iterrows():
        day = _date_text(row["date"])
        value = _num(row[value_col]) if value_col in row.index else None
        if not day or value is None:
            continue
        current = out.get(day)
        out[day] = value if current is None else max(current, value)
    return out


# ---------------------------------------------------------------------------
# Task 14：赚钱效应
# ---------------------------------------------------------------------------
@router.get("/money-effect")
def money_effect(
    start: str | None = Query(default=None),
    end: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=200),
) -> dict:
    db = get_database()
    columns = ["date", "zt_count", "dt_count", *_MONEY_FIELDS]
    start_text = _date_text(start)
    end_text = _date_text(end)
    conditions: list[str] = []
    params: list = []
    if start_text:
        conditions.append("date >= ?")
        params.append(start_text)
    if end_text:
        conditions.append("date <= ?")
        params.append(end_text)
    params.append(limit)

    frame = _query(
        db,
        f"SELECT {', '.join(columns)} FROM market_daily "
        f"{'WHERE ' + ' AND '.join(conditions) + ' ' if conditions else ''}"
        f"ORDER BY date DESC LIMIT ?",
        tuple(params),
    )
    if frame.empty:
        return {"items": [], "date": None}

    frame = frame.sort_values("date", kind="stable")
    items = []
    for _, row in frame.iterrows():
        item: dict = {"date": _date_text(row["date"])}
        for key in _MONEY_FIELDS:
            item[key] = _num(row[key]) if key in row.index else None
        item["zt_count"] = _int(row["zt_count"], None) if "zt_count" in row.index else None
        item["dt_count"] = _int(row["dt_count"], None) if "dt_count" in row.index else None
        items.append(item)

    return {"items": items, "date": items[-1]["date"] if items else None}


# ---------------------------------------------------------------------------
# Task 15：叠加 K 线
# ---------------------------------------------------------------------------
def _resolve_theme(db, theme: str) -> dict:
    """题材名/代码 → {name, ids}；未知返回空，由调用方给空序列。"""
    text = _text(theme)
    if not text:
        return {"name": "", "ids": []}

    frame = _query(
        db,
        "SELECT DISTINCT theme_id, theme_name FROM theme_strength_daily "
        "WHERE theme_name = ? OR theme_id = ? LIMIT 50",
        (text, text),
    )
    ids = []
    name = text
    if not frame.empty:
        for _, row in frame.iterrows():
            theme_id = _text(row["theme_id"])
            if theme_id and theme_id not in ids:
                ids.append(theme_id)
            if _text(row["theme_name"]) and _text(row["theme_name"]) != text:
                name = _text(row["theme_name"])
        return {"name": name, "ids": ids}

    # 旧题材指数：通过 taxonomy 别名 / registry 解析 theme_id
    tax = _query(
        db,
        "SELECT theme_id, theme_name FROM theme_taxonomy "
        "WHERE theme_name = ? OR theme_id = ? OR aliases LIKE ? LIMIT 5",
        (text, text, f"%{text}%"),
    )
    for table, name_col in (("theme_registry", "theme_name"), ("stock_theme_membership", "theme_name")):
        if not tax.empty:
            break
        tax = _query(
            db,
            f"SELECT theme_code AS theme_id, {name_col} AS theme_name FROM {table} "
            f"WHERE {name_col} = ? OR theme_code = ? LIMIT 5",
            (text, text),
        )
    if not tax.empty:
        row = tax.iloc[0]
        return {"name": _text(row["theme_name"]) or text, "ids": [_text(row["theme_id"])]}
    return {"name": text, "ids": []}


def _theme_series(db, theme: str, dates: list[str]) -> tuple[str, dict[str, float]]:
    """优先 v2 强度指数；为空时回退旧主题指数（别名匹配）。"""
    resolved = _resolve_theme(db, theme)
    name = resolved["name"] or _text(theme)
    if not dates or not _text(theme):
        return name, {}
    date_ph = ",".join("?" for _ in dates)
    ids = resolved["ids"]
    conditions = ["theme_name = ?"]
    params: list = [theme]
    if ids:
        conditions.append(f"theme_id IN ({','.join('?' for _ in ids)})")
        params.extend(ids)
    params.extend(dates)

    values = _value_map(
        db,
        f"SELECT date, index_close FROM theme_strength_daily "
        f"WHERE ({' OR '.join(conditions)}) AND date IN ({date_ph})",
        tuple(params),
        "index_close",
    )
    if values:
        return name, values

    if ids:
        id_ph = ",".join("?" for _ in ids)
        values = _value_map(
            db,
            f"SELECT date, close AS index_close FROM theme_index_daily "
            f"WHERE theme_code IN ({id_ph}) AND date IN ({date_ph})",
            (*ids, *dates),
            "index_close",
        )
    return name, values


def _stock_series(db, code: str, dates: list[str]) -> dict[str, float]:
    if not code or not dates:
        return {}
    ph = ",".join("?" for _ in dates)
    return _value_map(
        db,
        f"SELECT date, close FROM daily_bars WHERE code = ? AND date IN ({ph})",
        (code, *dates),
        "close",
    )


def _normalize(
    series: list[tuple[dict, dict[str, float]]], dates: list[str], base_override: str = ""
) -> tuple[str, list[dict]]:
    """以窗口首个所有序列都有值的日期为基准（都缺失时退化为首个有值日），基准=100。"""
    if not dates:
        return "", []
    complete = [
        day for day in dates
        if all(values.get(day) is not None for _, values in series)
    ]
    if base_override and base_override in dates:
        base = base_override
    elif complete:
        base = complete[0]
    else:
        base = next(
            (day for day in dates if any(values.get(day) is not None for _, values in series)),
            "",
        )
    if not base:
        return "", []

    out: list[dict] = []
    for meta, values in series:
        base_value = values.get(base)
        if base_value is None:
            # 基准日缺失时用基准日之后的首个有效值，保证可显示
            position = dates.index(base)
            base_value = next(
                (values[day] for day in dates[position:] if values.get(day) is not None), None
            )
        points = []
        for day in dates:
            value = values.get(day)
            if value is None or base_value is None or base_value == 0:
                points.append({"date": day, "value": None})
            else:
                points.append({"date": day, "value": round(100.0 * value / base_value, 4)})
        out.append({**meta, "points": points})
    return base, out


def _event_frames(db, dates: list[str], codes: list[str]) -> dict:
    """窗口内的事件原料：特征、角色、生命周期、主线 tier。"""
    if not dates or not codes:
        return {"features": pd.DataFrame(), "role": pd.DataFrame(),
                "life": pd.DataFrame(), "tier": pd.DataFrame()}
    start_day, end_day = dates[0], dates[-1]
    code_ph = ",".join("?" for _ in codes)

    features = _query(
        db,
        f"SELECT date, code, name, boards, is_zt, is_broken FROM stock_daily_features "
        f"WHERE code IN ({code_ph}) AND date BETWEEN ? AND ?",
        (*codes, start_day, end_day),
    )
    role = _query(
        db,
        f"SELECT date, theme_id, code, role FROM theme_role_daily "
        f"WHERE code IN ({code_ph}) AND date BETWEEN ? AND ? AND role IS NOT NULL",
        (*codes, start_day, end_day),
    )
    life = _query(
        db,
        f"SELECT date, theme_id, code, state, money_score, sector_score FROM leader_lifecycle_daily "
        f"WHERE code IN ({code_ph}) AND date BETWEEN ? AND ?",
        (*codes, start_day, end_day),
    )
    tier = _query(
        db,
        "SELECT date, theme_id, tier FROM theme_mainline_daily WHERE date BETWEEN ? AND ?",
        (start_day, end_day),
    )
    return {"features": features, "role": role, "life": life, "tier": tier}


def _overlay_events(frames: dict, theme_ids: list[str]) -> list[dict]:
    features = frames.get("features")
    if features is None or features.empty:
        return []

    theme_id_set = set(theme_ids)

    role_exact: dict[tuple[str, str], str] = {}
    role_any: dict[tuple[str, str], str] = {}
    role = frames.get("role")
    if role is not None and not role.empty:
        for _, row in role.iterrows():
            key = (_date_text(row["date"]), _text(row["code"]))
            value = _text(row["role"])
            if not value:
                continue
            role_any.setdefault(key, value)
            if _text(row["theme_id"]) in theme_id_set:
                role_exact.setdefault(key, value)

    life_exact: dict[tuple[str, str], dict] = {}
    life_any: dict[tuple[str, str], dict] = {}
    life_hist: dict[str, list[tuple[str, str]]] = {}
    life = frames.get("life")
    if life is not None and not life.empty:
        for _, row in life.iterrows():
            day = _date_text(row["date"])
            code = _text(row["code"])
            record = {
                "state": _text(row["state"]),
                "money_score": _num(row["money_score"]),
                "sector_score": _num(row["sector_score"]),
            }
            life_any.setdefault((day, code), record)
            if _text(row["theme_id"]) in theme_id_set:
                life_exact.setdefault((day, code), record)
            if code:
                life_hist.setdefault(code, []).append((day, record["state"]))
    for code in life_hist:
        life_hist[code].sort(key=lambda item: item[0])

    def _prev_state(day: str, code: str) -> str:
        rows = life_hist.get(code) or []
        previous = ""
        for item_day, state in rows:
            if item_day >= day:
                break
            previous = state
        return previous

    retreat_days: set[str] = set()
    tier = frames.get("tier")
    if tier is not None and not tier.empty:
        for _, row in tier.iterrows():
            if _text(row["tier"]) == TIER_RETREAT:
                retreat_days.add(_date_text(row["date"]))

    events: list[dict] = []
    for _, row in features.iterrows():
        day = _date_text(row["date"])
        code = _text(row["code"])
        name = _text(row["name"])
        boards = _int(row["boards"])
        role_value = role_exact.get((day, code)) or role_any.get((day, code), "")
        life_value = life_exact.get((day, code)) or life_any.get((day, code), {})
        state = life_value.get("state", "")
        is_zt = _flag(row["is_zt"])

        types: list[str] = []
        if is_zt:
            types.append("首板" if boards == 1 else "晋级")
        if _flag(row["is_broken"]):
            types.append("断板")
        if state == "分歧/首阴":
            types.append("首阴")
        if is_zt and _prev_state(day, code) == "分歧/首阴":
            types.append("反包")
        if state == _STATE_SECOND_WAVE:
            types.append("二波")
        if role_value == "补涨" and day not in retreat_days:
            types.append("补涨")
        if role_value == "前排/空间龙" and is_zt and boards >= 2:
            types.append("卡位")
        if role_value == "中军/容量核心" and is_zt:
            types.append("伴生")

        for event_type in types:
            events.append({
                "date": day,
                "code": code,
                "type": event_type,
                "label": f"{name} {event_type}".strip(),
                "role": role_value,
                "lifecycle_state": state,
                "money_score": life_value.get("money_score"),
                "sector_score": life_value.get("sector_score"),
            })

    events.sort(key=lambda item: (item["date"], item["code"], _EVENT_TYPES.index(item["type"])
                                  if item["type"] in _EVENT_TYPES else 9))
    return events


@router.get("/overlay")
def overlay(
    date: str | None = Query(default=None),
    theme: str = Query(default=""),
    codes: str = Query(default=""),
    window: int = Query(default=60, ge=1, le=250),
    base: str = Query(default="theme_start"),
) -> dict:
    db = get_database()
    target, _shown = _target_date(db, date)
    window = _limit(window, 1, 250)
    dates = _window_dates(db, target, window)
    candidate_codes = _parse_codes(codes, 3)
    theme_info = _resolve_theme(db, theme)
    theme_ids = theme_info["ids"]

    leader_code = ""
    if dates:
        ph = ",".join("?" for _ in dates)
        leader_rows = _query(
            db,
            f"SELECT date, leader_code FROM theme_strength_daily "
            f"WHERE theme_name = ? AND date IN ({ph}) ORDER BY date DESC",
            (theme, *dates),
        )
        if leader_rows.empty and theme_ids:
            id_ph = ",".join("?" for _ in theme_ids)
            leader_rows = _query(
                db,
                f"SELECT date, leader_code FROM theme_strength_daily "
                f"WHERE theme_id IN ({id_ph}) AND date IN ({ph}) ORDER BY date DESC",
                (*theme_ids, *dates),
            )
        for _, row in leader_rows.iterrows():
            value = _text(row["leader_code"])
            if value:
                leader_code = value
                break

    theme_name, theme_values = _theme_series(db, theme, dates)
    index_values: dict[str, float] = {}
    if dates:
        index_values = _value_map(
            db,
            f"SELECT date, close FROM index_bars WHERE code = 'sh000001' "
            f"AND date IN ({','.join('?' for _ in dates)})",
            tuple(dates),
            "close",
        )
    leader_values = _stock_series(db, leader_code, dates)

    candidate_names: dict[str, str] = {}
    candidate_maps: list[tuple[str, dict[str, float]]] = []
    for code in candidate_codes:
        candidate_maps.append((code, _stock_series(db, code, dates)))

    # 名称：窗口内最新一条特征记录
    all_codes = [code for code in [*candidate_codes, leader_code] if code]
    if all_codes and dates:
        code_ph = ",".join("?" for _ in all_codes)
        names_df = _query(
            db,
            f"SELECT date, code, name FROM stock_daily_features "
            f"WHERE code IN ({code_ph}) AND date BETWEEN ? AND ? ORDER BY date DESC",
            (*all_codes, dates[0], dates[-1]),
        )
        if not names_df.empty:
            for _, row in names_df.iterrows():
                candidate_names.setdefault(_text(row["code"]), _text(row["name"]))

    frames = _event_frames(db, dates, all_codes)
    if frames.get("features") is not None and not frames["features"].empty:
        for _, row in frames["features"].iterrows():
            candidate_names.setdefault(_text(row["code"]), _text(row["name"]))

    series_meta: list[tuple[dict, dict[str, float]]] = [
        ({"key": "index", "name": "上证指数"}, index_values),
        ({"key": "theme", "name": theme_name}, theme_values),
    ]
    if leader_code:
        series_meta.append((
            {"key": "leader", "code": leader_code, "name": candidate_names.get(leader_code, "")},
            leader_values,
        ))
    for code, values in candidate_maps:
        series_meta.append((
            {"key": "candidate", "code": code, "name": candidate_names.get(code, "")},
            values,
        ))

    theme_start = next(
        (day for day in dates if theme_values.get(day) is not None), ""
    )
    base_override = theme_start if base != "window_start" else ""
    base_date, series = _normalize(series_meta, dates, base_override)
    return {
        "base_date": base_date,
        "base_mode": "window_start" if base == "window_start" else "theme_start",
        "theme_start": theme_start,
        "window": window,
        "series": series,
        "events": _overlay_events(frames, theme_ids),
    }


# ---------------------------------------------------------------------------
# Task 16：主线与双龙
# ---------------------------------------------------------------------------
def _market_reason(db, target: str) -> tuple[str | None, str | None]:
    row = _query(
        db,
        "SELECT reason_regime, reason_mainline_theme FROM market_daily WHERE date = ?",
        (target,),
    )
    if row.empty:
        # 旧库无 reason_* 列时退回 theme_regime/mainline_theme
        row = _query(
            db,
            "SELECT theme_regime AS reason_regime, mainline_theme AS reason_mainline_theme "
            "FROM market_daily WHERE date = ?",
            (target,),
        )
        if row.empty:
            return None, None
    record = row.iloc[0]
    return _text(record["reason_regime"]) or None, _text(record["reason_mainline_theme"]) or None


def _tier_wanted(tier: str, include_weak: bool) -> bool:
    if include_weak:
        return True
    return tier in _TIER_ACTIVE or any(
        tier in aliases for aliases in _TIER_ALIASES.values()
    )


_GROUP_TIERS = (TIER_MAINLINE, "启动")


def _group_tier_wanted(tier: str, include_weak: bool) -> bool:
    if include_weak:
        return True
    return tier in _GROUP_TIERS


def _loads_dict(raw) -> dict:
    try:
        value = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _loads_list(raw) -> list[str]:
    try:
        value = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return []
    if not isinstance(value, (list, tuple)):
        return []
    return [_text(item) for item in value if _text(item)]


def _end_events(db, target: str) -> dict[str, dict]:
    """当日有效终结窗口（end_date <= target <= exit_only_until），按 ID/名称双键。"""
    frame = _query(
        db,
        "SELECT theme_id, theme_name, end_date, end_reason FROM theme_end_daily "
        "WHERE end_date <= ? AND exit_only_until >= ?",
        (target, target),
    )
    out: dict[str, dict] = {}
    if frame.empty:
        return out
    for _, row in frame.iterrows():
        record = {
            "ended": True,
            "end_date": _date_text(row["end_date"]),
            "end_reason": _text(row["end_reason"]),
        }
        theme_id = _text(row["theme_id"])
        theme_name = _text(row["theme_name"])
        if theme_id:
            out[theme_id] = record
        if theme_name:
            out.setdefault(theme_name, record)
    return out


def _identity_lookup(
    by_theme_code: dict[tuple[str, str], dict],
    by_code: dict[str, dict],
    theme_id: str,
    code: str,
) -> dict:
    return by_theme_code.get((theme_id, code)) or by_code.get(code, {})


def _identity_extra(identity: dict) -> dict:
    """定位记录中的周期、出现时间与监管字段，统一缺省为空值。"""
    return {
        "reg_state": _text(identity.get("reg_state")),
        "is_black_room": bool(identity.get("is_black_room", False)),
        "black_room_until": _text(identity.get("black_room_until")),
        "trade_forbidden": bool(identity.get("trade_forbidden", False)),
        "cycle_peak_boards": _int(identity.get("cycle_peak_boards")),
        "cycle_zt_count": _int(identity.get("cycle_zt_count")),
        "cycle_dt_count": _int(identity.get("cycle_dt_count")),
        "cycle_dt_pre_reg": _int(identity.get("cycle_dt_pre_reg")),
        "is_arbitrage": bool(identity.get("is_arbitrage", False)),
        "appear_date": _text(identity.get("appear_date")),
        "appear_phase": _text(identity.get("appear_phase")),
        "is_supplement": bool(identity.get("is_supplement", False)),
        "is_launch_leader": bool(identity.get("is_launch_leader", False)),
        "anchor_health": _text(identity.get("anchor_health")),
        "next_zt_severe": _flag(identity.get("next_zt_severe")),
        "next_zt_reason": _text(identity.get("next_zt_reason")),
    }


def _identity_maps(db, target: str) -> tuple[dict[tuple[str, str], dict], dict[str, dict]]:
    """当日个股定位，按 (theme_id, code) 精确匹配，另留 code 兜底。"""
    columns = _select_columns(
        db, "stock_identity_daily", _IDENTITY_CORE_COLUMNS, _IDENTITY_EXTRA_COLUMNS
    )
    frame = _query(
        db,
        f"SELECT {', '.join(columns)} FROM stock_identity_daily WHERE date = ?",
        (target,),
    )
    by_theme_code: dict[tuple[str, str], dict] = {}
    by_code: dict[str, dict] = {}
    if frame.empty:
        return by_theme_code, by_code
    for _, row in frame.iterrows():
        code = _text(row["code"])
        if not code:
            continue
        record = {
            "identities": _loads_list(row["identities"]),
            "primary_identity": _text(row["primary_identity"]),
            "is_early": _flag(row["is_early"]),
            "is_cross": _flag(row["is_cross"]),
            "is_anomaly_ok": _flag(row["is_anomaly_ok"]),
            "leader_state": _text(row["leader_state"]),
            **_identity_extra(row.to_dict()),
        }
        for theme in (row["theme_id"], row["theme_name"]):
            key = _text(theme)
            if key:
                by_theme_code[(key, code)] = record
        by_code.setdefault(code, record)
    return by_theme_code, by_code



def _chain_item(
    label: str, code: str, name: str, role: str, boards, seal, first_seal,
    primary_identity: str = "",
) -> dict:
    return {
        "relation": label,
        "code": code,
        "name": name,
        "role": role,
        "primary_identity": primary_identity,
        "boards": _int(boards),
        "seal_amount": _num(seal),
        "first_seal": _text(first_seal),
    }


def _build_relations(
    dragons: list[dict],
    roles: pd.DataFrame,
    feat_map: dict,
    mainlines: list[dict],
    identity_by_theme_code: dict[tuple[str, str], dict] | None = None,
    identity_by_code: dict[str, dict] | None = None,
) -> list[dict]:
    """只主线内：总龙 → 板块龙 → 补涨龙 → 卡位 → 跟风 → 伴生。"""
    role_rows: dict[str, list[dict]] = {}
    if roles is not None and not roles.empty:
        for _, row in roles.iterrows():
            role_rows.setdefault(_text(row["theme_id"]), []).append(row.to_dict())
    out: list[dict] = []
    for ml in mainlines:
        theme_id = ml["theme_id"]
        scoped = [item for item in dragons if item.get("theme_id") == theme_id]
        if not scoped:
            continue
        total_item = next((item for item in scoped if item["dragon_type"] == "总龙"), scoped[0])
        sector_code = ""
        for item in scoped:
            rel = _loads_dict(item.get("relation_json"))
            if _text(rel.get("sector")):
                sector_code = _text(rel.get("sector"))
                break
        chain: list[dict] = []
        used: set[str] = set()
        chain.append(_chain_item(
            "总龙", total_item["code"], total_item["name"], total_item["role"],
            total_item.get("boards"), total_item.get("seal_amount"), total_item.get("first_seal"),
        ))
        used.add(total_item["code"])
        if sector_code:
            feat = feat_map.get(sector_code, {})
            sector_name = feat.get("name") or ""
            sector_role = "前排/空间龙"
            if sector_code == total_item["code"]:
                sector_name = total_item["name"]
                sector_role = total_item["role"]
                boards = total_item.get("boards")
            else:
                boards = feat.get("boards")
                used.add(sector_code)
            chain.append(_chain_item("板块龙", sector_code, sector_name, sector_role, boards, None, ""))
        for item in scoped:
            if item["dragon_type"] == "总龙":
                continue
            if item["code"] in used and item["dragon_type"] == "板块龙":
                continue
            chain.append(_chain_item(
                item["dragon_type"], item["code"], item["name"], item["role"],
                item.get("boards"), item.get("seal_amount"), item.get("first_seal"),
            ))
            used.add(item["code"])
        for row in role_rows.get(theme_id, []):
            code = _text(row.get("code"))
            role = _text(row.get("role"))
            if not code or code in used:
                continue
            if role == "前排/空间龙":
                label = "卡位"
            elif role == "跟风":
                label = "跟风"
            elif role in ("情绪先锋", "中军/容量核心"):
                label = "伴生"
            else:
                continue
            feat = feat_map.get(code, {})
            chain.append(_chain_item(
                label, code, feat.get("name") or _text(row.get("name")), role,
                feat.get("boards"), None, "",
            ))
            used.add(code)
        primary = next((item for item in scoped if item["dragon_type"] == "板块龙"), scoped[0])
        for item in chain:
            record = _identity_lookup(
                identity_by_theme_code or {}, identity_by_code or {}, theme_id, item["code"]
            )
            item["primary_identity"] = record.get("primary_identity", "")
        out.append({
            "theme_id": theme_id,
            "theme_name": ml["theme_name"],
            "cycle_id": primary.get("cycle_id", ""),
            "cycle_start_date": primary.get("cycle_start_date", ""),
            "chain": chain[:8],
        })
    return out


@router.get("/mainline")
def mainline(
    date: str | None = Query(default=None),
    include_weak: bool = Query(default=False),
) -> dict:
    db = get_database()
    target, shown = _target_date(db, date)
    regime, mainline_theme = _market_reason(db, target) if target else (None, None)

    rows = _query(
        db,
        "SELECT theme_id, theme_name, tier, score, percentile, zt_count, max_board, rs_5d, confidence "
        "FROM theme_mainline_daily WHERE date = ? ORDER BY score DESC",
        (target,),
    )
    strength_columns = _select_columns(
        db, "theme_strength_daily", _STRENGTH_CORE_COLUMNS, _STRENGTH_LEADER_COLUMNS
    )
    strength = _query(
        db,
        f"SELECT {', '.join(strength_columns)} FROM theme_strength_daily WHERE date = ?",
        (target,),
    )
    strength_rows = {
        _text(row["theme_id"]): row.to_dict() for _, row in strength.iterrows()
    } if not strength.empty else {}
    end_map = _end_events(db, target)
    identity_by_theme_code, identity_by_code = _identity_maps(db, target)
    cycle_rows = _query(
        db,
        "SELECT theme_id, max(cycle_start_date) AS cycle_start_date FROM theme_role_daily "
        "WHERE date = ? GROUP BY theme_id",
        (target,),
    ) if target else pd.DataFrame()
    cycle_start_map = {
        _text(row["theme_id"]): _date_text(row["cycle_start_date"])
        for _, row in cycle_rows.iterrows()
    } if not cycle_rows.empty else {}
    calendar = _query(
        db, "SELECT date FROM trade_calendar WHERE date <= ? ORDER BY date", (target,)
    ) if target else pd.DataFrame()
    calendar_dates = [_date_text(value) for value in calendar["date"].tolist()] if not calendar.empty else []
    calendar_index = {day: i for i, day in enumerate(calendar_dates)}

    theme_ids = [
        _text(row["theme_id"]) for _, row in rows.iterrows()
    ] if not rows.empty else []
    roles = _query(
        db,
        f"SELECT theme_id, code, name, role, role_rank, proxy, metrics_json FROM theme_role_daily "
        f"WHERE date = ? AND theme_id IN ({','.join('?' for _ in theme_ids)}) "
        f"ORDER BY role_rank, code",
        (target, *theme_ids),
    ) if theme_ids else pd.DataFrame()

    features = _query(
        db,
        "SELECT code, name, boards, is_zt, is_broken FROM stock_daily_features WHERE date = ?",
        (target,),
    )
    feat_map: dict[str, dict] = {}
    market_max_board = 0
    if not features.empty:
        for _, row in features.iterrows():
            boards = _int(row["boards"])
            if _flag(row["is_zt"]) and boards > market_max_board:
                market_max_board = boards
            feat_map[_text(row["code"])] = {
                "name": _text(row["name"]),
                "boards": boards,
                "is_zt": _flag(row["is_zt"]),
                "is_broken": _flag(row["is_broken"]),
            }

    def _core_stocks(theme_id: str, rs_5d: float | None, limit: int = 8) -> list[dict]:
        out: list[dict] = []
        if roles.empty:
            return out
        for _, row in roles.iterrows():
            if _text(row["theme_id"]) != theme_id:
                continue
            code = _text(row["code"])
            metrics = _loads_dict(row["metrics_json"])
            feat = feat_map.get(code, {})
            ret5 = _num(metrics.get("ret5"))
            diff = None if ret5 is None or rs_5d is None else round(ret5 - rs_5d, 2)
            identity = _identity_lookup(
                identity_by_theme_code, identity_by_code, theme_id, code
            )
            out.append({
                "code": code,
                "name": feat.get("name") or _text(row["name"]),
                "role": _text(row["role"]),
                "boards": _int(feat.get("boards")) or _int(metrics.get("boards")),
                "is_zt": bool(feat.get("is_zt", False)),
                "is_broken": bool(feat.get("is_broken", False)),
                "first_seal": _text(metrics.get("first_seal_time")),
                "seal_amount": _num(metrics.get("seal_amount")),
                "float_market_cap": _num(metrics.get("float_market_cap")),
                "seal_ratio": _num(metrics.get("seal_ratio")),
                "money_score": _num(metrics.get("money_score")),
                "sector_score": _num(metrics.get("sector_score")),
                "quadrant": _text(metrics.get("quadrant")),
                "ret5": ret5,
                "rs_diff": diff,
                "vs_sector": "" if diff is None else ("强于板块" if diff >= 0 else "弱于板块"),
                "proxy": bool(_flag(row.get("proxy")) or metrics.get("proxy_source_date")),
                "identities": identity.get("identities", []),
                "primary_identity": identity.get("primary_identity", ""),
                "is_early": bool(identity.get("is_early", False)),
                "is_cross": bool(identity.get("is_cross", False)),
                "is_anomaly_ok": bool(identity.get("is_anomaly_ok", False)),
                "leader_state": identity.get("leader_state", ""),
                **_identity_extra(identity),
            })
            if len(out) >= limit:
                break
        return out

    mainlines = []
    if not rows.empty:
        for _, row in rows.iterrows():
            tier = _text(row["tier"])
            if not _tier_wanted(tier, include_weak):
                continue
            theme_id = _text(row["theme_id"])
            rs_5d = _num(row["rs_5d"])
            start = cycle_start_map.get(theme_id, "")
            days = (
                len(calendar_dates) - calendar_index.get(start, len(calendar_dates)) + 1
                if start and start in calendar_index else None
            )
            ended_info = end_map.get(theme_id, {})
            strength_row = strength_rows.get(theme_id, {})
            mainlines.append({
                "theme_id": theme_id,
                "theme_name": _text(row["theme_name"]),
                "tier": tier,
                "score": _num(row["score"]),
                "percentile": _num(row["percentile"]),
                "zt_count": _int(row["zt_count"]),
                "max_board": _int(row["max_board"]),
                "zt_20cm": _int(strength_row.get("zt_20cm")),
                "persistence": _int(strength_row.get("persistence")),
                "rs_5d": rs_5d,
                "confidence": _text(row["confidence"]),
                "cycle_start_date": start,
                "theme_days": max(0, days) if days is not None else None,
                "ended": bool(ended_info.get("ended", False)),
                "end_date": ended_info.get("end_date", ""),
                "end_reason": ended_info.get("end_reason", ""),
                "leader_mode": _text(strength_row.get("leader_mode")),
                "cycle_leader_code": _text(strength_row.get("cycle_leader_code")),
                "cycle_leader_name": _text(strength_row.get("cycle_leader_name")),
                "cycle_leader_peak_boards": _int(strength_row.get("cycle_leader_peak_boards")),
                "leader_reg_state": _text(strength_row.get("leader_reg_state")),
                "anchor_health": _text(strength_row.get("anchor_health")),
                "core": _core_stocks(theme_id, rs_5d),
            })
        mainlines.sort(
            key=lambda item: (1 if item["ended"] else 0, -(float(item["score"] or 0.0)))
        )

    life = _query(
        db,
        "SELECT code, name, theme_name, role, state, money_score, sector_score, quadrant, "
        "anomaly_headroom, anomaly_state FROM leader_lifecycle_daily WHERE date = ?",
        (target,),
    )
    life_map = {
        _text(row["code"]): row.to_dict() for _, row in life.iterrows()
    } if not life.empty else {}
    dragon_rows = _query(
        db,
        "SELECT theme_id, theme_name, dragon_type, code, name, role, cycle_id, cycle_start_date, "
        "boards, seal_amount, first_seal_time, relation_json, score, leader_state, score_json "
        "FROM theme_dragon_daily WHERE date = ?",
        (target,),
    )

    dragons = []
    relations: list[dict] = []
    if not dragon_rows.empty:
        for _, row in dragon_rows.iterrows():
            code = _text(row["code"])
            feat = feat_map.get(code, {})
            life_row = life_map.get(code, {})
            theme_id = _text(row["theme_id"])
            identity = _identity_lookup(identity_by_theme_code, identity_by_code, theme_id, code)
            dragons.append({
                "code": code,
                "name": _text(row["name"]) or feat.get("name", ""),
                "theme_id": theme_id,
                "theme_name": _text(row["theme_name"]),
                "role": _text(row["role"]),
                "dragon_type": _text(row["dragon_type"]),
                "state": _text(life_row.get("state")),
                "score": _num(row.get("score")),
                "leader_state": _text(row.get("leader_state")) or _text(life_row.get("state")),
                "score_parts": _loads_dict(row.get("score_json")),
                "identities": identity.get("identities", []),
                "primary_identity": identity.get("primary_identity", ""),
                "boards": _int(row["boards"]) or _int(feat.get("boards")),
                "seal_amount": _num(row["seal_amount"]),
                "first_seal": _text(row["first_seal_time"]),
                "cycle_id": _text(row["cycle_id"]),
                "cycle_start_date": _date_text(row["cycle_start_date"]),
                "relation_json": _text(row["relation_json"]),
                "money_score": _num(life_row.get("money_score")),
                "sector_score": _num(life_row.get("sector_score")),
                "quadrant": _text(life_row.get("quadrant")),
                "anomaly_headroom": _num(life_row.get("anomaly_headroom")),
                "anomaly_state": _text(life_row.get("anomaly_state")),
                **_identity_extra(identity),
            })
        dragons.sort(
            key=lambda item: (
                0 if item["dragon_type"] == "总龙" else 1 if item["dragon_type"] == "板块龙" else 2,
                -item["boards"],
                -(item["money_score"] or 0.0),
                item["code"],
            )
        )
        relations = _build_relations(
            dragons,
            roles,
            feat_map,
            [item for item in mainlines if item["tier"] == TIER_MAINLINE],
            identity_by_theme_code,
            identity_by_code,
        )
    elif not life.empty:
        for _, row in life.iterrows():
            code = _text(row["code"])
            feat = feat_map.get(code, {})
            boards = _int(feat.get("boards"))
            dragon_type = "总龙" if market_max_board and boards >= market_max_board else "板块龙"
            theme_id = _text(row.get("theme_id"))
            identity = _identity_lookup(identity_by_theme_code, identity_by_code, theme_id, code)
            dragons.append({
                "code": code,
                "name": _text(row["name"]) or feat.get("name", ""),
                "theme_name": _text(row["theme_name"]),
                "role": _text(row["role"]),
                "dragon_type": dragon_type,
                "state": _text(row["state"]),
                "score": None,
                "leader_state": _text(row["state"]),
                "score_parts": {},
                "identities": identity.get("identities", []),
                "primary_identity": identity.get("primary_identity", ""),
                "boards": boards,
                "money_score": _num(row["money_score"]),
                "sector_score": _num(row["sector_score"]),
                "quadrant": _text(row["quadrant"]),
                "anomaly_headroom": _num(row["anomaly_headroom"]),
                "anomaly_state": _text(row["anomaly_state"]),
                **_identity_extra(identity),
            })
        dragons.sort(
            key=lambda item: (
                0 if item["dragon_type"] == "总龙" else 1,
                -item["boards"],
                -(item["money_score"] or 0.0),
                item["code"],
            )
        )

    return {
        "date": shown or None,
        "regime": regime,
        "mainline_theme": mainline_theme,
        "mainlines": mainlines,
        "dragons": dragons,
        "relations": relations,
    }


# ---------------------------------------------------------------------------
# Task 17：题材分组
# ---------------------------------------------------------------------------
def _role_sort_key(item: dict) -> tuple:
    return (
        _ROLE_PRIORITY.get(item["role"], 9),
        item.get("_rank", 99),
        -item["boards"],
        item["code"],
    )


@router.get("/theme-groups")
def theme_groups(
    date: str | None = Query(default=None),
    include_weak: bool = Query(default=False),
) -> dict:
    db = get_database()
    target, shown = _target_date(db, date)

    rows = _query(
        db,
        "SELECT theme_id, theme_name, tier, score, zt_count, max_board "
        "FROM theme_mainline_daily WHERE date = ? ORDER BY score DESC",
        (target,),
    )
    if rows.empty:
        return {"date": shown or None, "groups": []}

    selected: list[dict] = []
    for _, row in rows.iterrows():
        tier = _text(row["tier"])
        if not _group_tier_wanted(tier, include_weak):
            continue
        selected.append({
            "theme_id": _text(row["theme_id"]),
            "theme_name": _text(row["theme_name"]),
            "tier": tier,
            "score": _num(row["score"]),
            "zt_count": _int(row["zt_count"]),
            "max_board": _int(row["max_board"]),
        })
        if len(selected) >= 12:
            break
    if not selected:
        return {"date": shown or None, "groups": []}

    theme_ids = [item["theme_id"] for item in selected if item["theme_id"]]
    if not theme_ids:
        return {"date": shown or None, "groups": []}
    id_ph = ",".join("?" for _ in theme_ids)

    strength_columns = _select_columns(
        db, "theme_strength_daily", _STRENGTH_CORE_COLUMNS, _STRENGTH_LEADER_COLUMNS
    )
    strength = _query(
        db,
        f"SELECT {', '.join(strength_columns)} FROM theme_strength_daily "
        f"WHERE date = ? AND theme_id IN ({id_ph})",
        (target, *theme_ids),
    )
    strength_rows = {
        _text(row["theme_id"]): row.to_dict() for _, row in strength.iterrows()
    } if not strength.empty else {}
    end_map = _end_events(db, target)
    identity_by_theme_code, identity_by_code = _identity_maps(db, target)
    cycle_rows = _query(
        db,
        f"SELECT theme_id, max(cycle_start_date) AS cycle_start_date FROM theme_role_daily "
        f"WHERE date = ? AND theme_id IN ({id_ph}) GROUP BY theme_id",
        (target, *theme_ids),
    )
    cycle_start_map = {
        _text(row["theme_id"]): _date_text(row["cycle_start_date"])
        for _, row in cycle_rows.iterrows()
    } if not cycle_rows.empty else {}
    calendar = _query(
        db, "SELECT date FROM trade_calendar WHERE date <= ? ORDER BY date", (target,)
    )
    calendar_dates = [_date_text(value) for value in calendar["date"].tolist()] if not calendar.empty else []
    calendar_index = {day: i for i, day in enumerate(calendar_dates)}
    recent_dates = calendar_dates[-3:]

    roles = _query(
        db,
        f"SELECT theme_id, code, name, role, role_rank, proxy, metrics_json FROM theme_role_daily "
        f"WHERE date = ? AND theme_id IN ({id_ph}) AND role IS NOT NULL AND role <> '' "
        f"ORDER BY role_rank, code",
        (target, *theme_ids),
    )
    features = _query(
        db,
        "SELECT code, name, boards, is_zt, is_broken FROM stock_daily_features WHERE date = ?",
        (target,),
    )
    path_features = _query(
        db,
        f"SELECT date, code, boards, is_zt FROM stock_daily_features "
        f"WHERE date IN ({','.join('?' for _ in recent_dates)})",
        tuple(recent_dates),
    ) if recent_dates else pd.DataFrame()
    life = _query(
        db,
        "SELECT theme_id, code, state, money_score, sector_score, quadrant "
        "FROM leader_lifecycle_daily WHERE date = ?",
        (target,),
    )

    feat_map = {
        _text(row["code"]): {
            "name": _text(row["name"]),
            "boards": _int(row["boards"]),
            "is_zt": _flag(row["is_zt"]),
            "is_broken": _flag(row["is_broken"]),
        }
        for _, row in features.iterrows()
    } if not features.empty else {}
    path_map: dict[str, list[dict]] = {}
    if not path_features.empty:
        for _, row in path_features.iterrows():
            path_map.setdefault(_text(row["code"]), []).append({
                "date": _date_text(row["date"]),
                "boards": _int(row["boards"]),
                "is_zt": _flag(row["is_zt"]),
            })
    for code in path_map:
        path_map[code].sort(key=lambda item: item["date"])

    life_exact: dict[tuple[str, str], dict] = {}
    life_any: dict[str, dict] = {}
    if not life.empty:
        for _, row in life.iterrows():
            record = {
                "state": _text(row["state"]),
                "money_score": _num(row["money_score"]),
                "sector_score": _num(row["sector_score"]),
                "quadrant": _text(row["quadrant"]),
            }
            life_exact.setdefault((_text(row["theme_id"]), _text(row["code"])), record)
            life_any.setdefault(_text(row["code"]), record)

    groups = []
    seen_mid: set[str] = set()
    for group in selected:
        theme_id = group["theme_id"]
        start = cycle_start_map.get(theme_id, "")
        days = (
            len(calendar_dates) - calendar_index.get(start, len(calendar_dates)) + 1
            if start and start in calendar_index else None
        )
        stocks: list[dict] = []
        if not roles.empty:
            for _, row in roles.iterrows():
                if _text(row["theme_id"]) != theme_id:
                    continue
                code = _text(row["code"])
                role = _text(row["role"])
                feat = feat_map.get(code, {})
                record = life_exact.get((theme_id, code)) or life_any.get(code, {})
                # 中军只归最强主线一次：已在更强组出现过的中军不再重复展示
                if role == "中军/容量核心":
                    if code in seen_mid:
                        continue
                    seen_mid.add(code)
                metrics = _loads_dict(row["metrics_json"])
                identity = _identity_lookup(
                    identity_by_theme_code, identity_by_code, theme_id, code
                )
                stocks.append({
                    "code": code,
                    "name": feat.get("name") or _text(row["name"]),
                    "role": role,
                    "boards": _int(feat.get("boards")) or _int(metrics.get("boards")),
                    "is_zt": bool(feat.get("is_zt", False)),
                    "is_broken": bool(feat.get("is_broken", False)),
                    "boards_path": path_map.get(code, []),
                    "first_seal": _text(metrics.get("first_seal_time")),
                    "seal_amount": _num(metrics.get("seal_amount")),
                    "float_market_cap": _num(metrics.get("float_market_cap")),
                    "seal_ratio": _num(metrics.get("seal_ratio")),
                    "money_score": record.get("money_score"),
                    "sector_score": record.get("sector_score"),
                    "quadrant": record.get("quadrant", ""),
                    "lifecycle_state": record.get("state", ""),
                    "proxy": bool(_flag(row.get("proxy")) or metrics.get("proxy_source_date")),
                    "identities": identity.get("identities", []),
                    "primary_identity": identity.get("primary_identity", ""),
                    "is_early": bool(identity.get("is_early", False)),
                    "is_cross": bool(identity.get("is_cross", False)),
                    "is_anomaly_ok": bool(identity.get("is_anomaly_ok", False)),
                    "leader_state": identity.get("leader_state", ""),
                    **_identity_extra(identity),
                    "_rank": _int(row["role_rank"], 99),
                })
                if len(stocks) >= 20:
                    break
        stocks.sort(key=_role_sort_key)
        for stock in stocks:
            stock.pop("_rank", None)
        head = {k: v for k, v in group.items() if k != "theme_id"}
        strength_row = strength_rows.get(theme_id, {})
        persistence = _int(strength_row.get("persistence"))
        ended_info = end_map.get(theme_id, {})
        head.update({
            "zt_20cm": _int(strength_row.get("zt_20cm")),
            "cycle_start_date": start,
            "theme_days": max(0, days) if days is not None else None,
            "persistence": persistence,
            "persistence_label": (
                "长周期" if persistence >= 8 else ("持续性强" if persistence >= 5 else "")
            ),
            "ended": bool(ended_info.get("ended", False)),
            "end_date": ended_info.get("end_date", ""),
            "end_reason": ended_info.get("end_reason", ""),
            "leader_mode": _text(strength_row.get("leader_mode")),
            "cycle_leader_code": _text(strength_row.get("cycle_leader_code")),
            "cycle_leader_name": _text(strength_row.get("cycle_leader_name")),
            "cycle_leader_peak_boards": _int(strength_row.get("cycle_leader_peak_boards")),
            "leader_reg_state": _text(strength_row.get("leader_reg_state")),
            "anchor_health": _text(strength_row.get("anchor_health")),
        })
        groups.append({**head, "stocks": stocks})

    groups.sort(
        key=lambda item: (
            1 if item["ended"] else 0,
            -(float(item["score"] or 0.0)),
        )
    )
    return {"date": shown or None, "groups": groups}


# ---------------------------------------------------------------------------
# Task 6：短线知识库
# ---------------------------------------------------------------------------
@router.get("/playbook")
def playbook() -> dict:
    """短线知识库：返回版本号与全部规则分区。"""
    return load_playbook()
