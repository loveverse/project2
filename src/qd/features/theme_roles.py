"""板块内角色引擎与市场总龙/板块龙双轨。

口径：
- 基础角色按 ``date × theme`` 计算：情绪先锋、前排/空间龙、中军/容量核心、
  跟风、补涨；每只股票每个题材每日只保留一个主角色；
- 在此之上由 ``leader_structure`` 按启动期确定题材龙（含情绪龙）、趋势龙与
  补涨龙，覆盖到对应股票的角色行；
- 市场总龙只能来自启动期龙头，或高度严格超过原龙头且当日封板的挑战者；
  排序先看周期最高板、累计涨停、监管前跌停，再看出现与启动时间，五维分数
  只作质量分与状态机，不参与排序；断板不摘帽，监管只加锚定标记；
- 板块龙取每个未终结、涨停 ≥2 或主线/轮动题材的启动期龙头，补涨票不得入选；
  补涨龙单独写入 ``theme_dragon_daily``。

纯函数 ``assign_roles`` / ``classify_leader_structure`` / ``select_dragons``
不读写库；``rebuild_theme_roles`` 负责读库、向前多读 warmup 交易日并幂等写入
``theme_role_daily`` / ``theme_dragon_daily``，同步回写题材强度龙头字段。
"""

from __future__ import annotations

import bisect
import json
from typing import Any

import numpy as np
import pandas as pd

from qd.features.cycle_stats import CYCLE_STATS_COLS, compute_cycle_stats
from qd.features.ladder import first_seal_minutes
from qd.features.leader_structure import (
    LEADER_MODE_NONE,
    ROLE_ANCHOR,
    ROLE_CATCHUP,
    ROLE_EMOTION,
    ROLE_SUPPLEMENT,
    ROLE_THEME,
    ROLE_THEME_EMOTION,
    ROLE_TREND,
    classify_leader_structure,
)
from qd.features.mainline import TIER_MAINLINE, TIER_RETREAT, TIER_ROTATION
from qd.logging import get_logger
from qd.utils.calendar import to_date

log = get_logger("features.theme_roles")

ROLE_PIONEER = "情绪先锋"
ROLE_FRONT = "前排/空间龙"
ROLE_MID = "中军/容量核心"
ROLE_FOLLOWER = "跟风"
ROLE_PRIORITY = {
    ROLE_ANCHOR: 0,
    ROLE_THEME: 1,
    ROLE_EMOTION: 1,
    ROLE_THEME_EMOTION: 1,
    ROLE_PIONEER: 1,
    ROLE_FRONT: 2,
    ROLE_TREND: 2,
    ROLE_MID: 3,
    ROLE_SUPPLEMENT: 3,
    ROLE_FOLLOWER: 4,
    ROLE_CATCHUP: 5,
}
# 龙头结构输出的 seed 角色（总龙/板块龙候选来源）
SEED_ROLES = (ROLE_ANCHOR, ROLE_THEME, ROLE_EMOTION, ROLE_THEME_EMOTION)

ROLE_BASE_COLS = [
    "date", "theme_id", "code", "name", "role", "role_rank", "proxy", "metrics_json",
    "cycle_id", "cycle_start_date", "role_event",
]
# 周期与出现时间字段（Task 2），由 compute_cycle_stats 计算后并入角色行
ROLE_CYCLE_COLS = [col for col in CYCLE_STATS_COLS if col not in ("date", "theme_id", "code")]
ROLE_COLS = ROLE_BASE_COLS + ROLE_CYCLE_COLS

_CYCLE_FLAG_COLS = (
    "is_launch_leader", "is_supplement", "height_exceeds_incumbent", "is_arbitrage",
)
_CYCLE_INT_COLS = (
    "cycle_peak_boards", "cycle_zt_count", "cycle_dt_count", "cycle_dt_pre_reg",
    "incumbent_peak_boards",
)
_CYCLE_TEXT_COLS = (
    "theme_launch_date", "appear_date", "appear_phase", "leader_divergence_date",
    "cycle_first_zt_date", "incumbent_code",
)
_CYCLE_FLOAT_COLS = ("appear_lag", "cycle_max_drawdown")
DRAGON_COLS = [
    "date", "code", "name", "theme_id", "theme_name", "role", "dragon_type",
    "boards", "seal_amount", "first_seal_time",
    "cycle_id", "cycle_start_date", "relation_json",
    "score", "leader_state", "score_json",
    "appear_date", "appear_phase", "cycle_peak_boards", "cycle_zt_count",
    "cycle_dt_pre_reg", "reg_state", "is_black_room", "trade_forbidden",
]

DRAGON_TOTAL = "总龙"
DRAGON_SECTOR = "板块龙"
DRAGON_CATCHUP = "补涨龙"

LEADER_STATE_CANDIDATE = "候选"
LEADER_STATE_CONFIRMED = "确认"
LEADER_STATE_ACKNOWLEDGED = "公认总龙"
LEADER_STATE_ENDED = "结束"
DRAGON_SCORE_MIN = 60.0
DRAGON_SCORE_STREAK = 70.0

_FEATURE_COLS = [
    "date", "code", "name", "close", "amount", "pct_chg", "boards",
    "is_zt", "is_broken", "turnover",
]
_REASON_COLS = [
    "date", "code", "seal_amount", "first_seal_time", "open_count", "float_market_cap",
]
_MEMBERSHIP_COLS = [
    "date", "code", "theme_id", "theme_name", "membership_type", "confirmed",
]
_STRENGTH_COLS = [
    "date", "theme_id", "theme_name", "leader_code", "leader_boards", "zt_count",
    "max_board", "persistence", "leader_seal", "leader_broken", "rs_5d", "confidence",
]
_MAINLINE_COLS = ["date", "theme_id", "tier"]
_END_COLS = ["date", "theme_id", "end_date", "exit_only_until"]

CATCHUP_MIN_GAP = 5.0
CATCHUP_LIMIT = 5
# 周期统计需要覆盖完整周期，回读历史默认不少于 120 个交易日
CYCLE_WARMUP_DAYS = 120


# ---------------------------------------------------------------------------
# 字段清洗
# ---------------------------------------------------------------------------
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
    text = _text(value)
    return text[:10] if text else ""


def _norm_code(value) -> str:
    text = _text(value)
    if text.endswith(".0"):
        text = text[:-2]
    if text.isdigit() and text:
        return text.zfill(6)
    return text


def _num(value, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return default if np.isnan(number) else number


def _truthy(value) -> bool:
    if value is None:
        return False
    try:
        if pd.isna(value):
            return False
    except (TypeError, ValueError):
        pass
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "y", "t")
    return bool(value)


def _json_number(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return None if np.isnan(number) else round(number, 4)


def _empty(cols: list[str]) -> pd.DataFrame:
    return pd.DataFrame(columns=cols)


def _finalize_cycle_cols(frame: pd.DataFrame) -> pd.DataFrame:
    """补齐周期字段并统一类型/列顺序；缺失列与 NaN 一律走默认值。"""
    out = frame.copy()
    for col in _CYCLE_TEXT_COLS:
        if col not in out.columns:
            out[col] = ""
        out[col] = out[col].map(_date_text if col.endswith("_date") else _text)
    for col in _CYCLE_FLAG_COLS:
        if col not in out.columns:
            out[col] = False
        out[col] = out[col].map(_truthy)
    for col in _CYCLE_INT_COLS:
        if col not in out.columns:
            out[col] = 0
        out[col] = pd.to_numeric(out[col], errors="coerce").fillna(0).astype(int)
    for col in _CYCLE_FLOAT_COLS:
        if col not in out.columns:
            out[col] = np.nan if col == "appear_lag" else 0.0
        out[col] = pd.to_numeric(out[col], errors="coerce")
    for col in ROLE_COLS:
        if col not in out.columns:
            out[col] = None
    return out[ROLE_COLS]


# ---------------------------------------------------------------------------
# 输入标准化
# ---------------------------------------------------------------------------
def _normalize_features(features: pd.DataFrame | None) -> pd.DataFrame:
    if features is None or features.empty or not {"date", "code"}.issubset(features.columns):
        return _empty(_FEATURE_COLS)
    df = features.copy()
    for col, default in (
        ("name", ""), ("close", np.nan), ("amount", 0.0), ("pct_chg", 0.0),
        ("boards", 0.0), ("turnover", 0.0), ("is_zt", False), ("is_broken", False),
    ):
        if col not in df.columns:
            df[col] = default
    df["date"] = df["date"].map(_date_text)
    df["code"] = df["code"].map(_norm_code)
    df["name"] = df["name"].map(_text)
    for col in ("amount", "pct_chg", "boards", "turnover"):
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0.0)
    df["close"] = pd.to_numeric(df["close"], errors="coerce")
    for col in ("is_zt", "is_broken"):
        df[col] = df[col].map(_truthy)
    df = df[df["date"].ne("") & df["code"].ne("")]
    return df.drop_duplicates(["date", "code"], keep="last").reset_index(drop=True)


def _normalize_reasons(reasons: pd.DataFrame | None) -> pd.DataFrame:
    if reasons is None or reasons.empty or not {"date", "code"}.issubset(reasons.columns):
        return _empty(_REASON_COLS)
    df = reasons.copy()
    for col, default in (
        ("seal_amount", 0.0), ("first_seal_time", ""), ("open_count", 0.0),
        ("float_market_cap", 0.0),
    ):
        if col not in df.columns:
            df[col] = default
    df["date"] = df["date"].map(_date_text)
    df["code"] = df["code"].map(_norm_code)
    df["first_seal_time"] = df["first_seal_time"].map(_text)
    for col in ("seal_amount", "open_count", "float_market_cap"):
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0.0)
    df = df[df["date"].ne("") & df["code"].ne("")]
    return df.drop_duplicates(["date", "code"], keep="last").reset_index(drop=True)[_REASON_COLS]


def _normalize_membership(membership: pd.DataFrame | None) -> pd.DataFrame:
    if membership is None or membership.empty or not {"date", "code"}.issubset(membership.columns):
        return _empty(_MEMBERSHIP_COLS)
    df = membership.copy()
    for col, default in (
        ("theme_id", ""), ("theme_name", ""), ("membership_type", ""), ("confirmed", False),
    ):
        if col not in df.columns:
            df[col] = default
    df["date"] = df["date"].map(_date_text)
    df["code"] = df["code"].map(_norm_code)
    df["theme_id"] = df["theme_id"].map(_text)
    df["theme_name"] = df["theme_name"].map(_text)
    df["membership_type"] = df["membership_type"].map(lambda v: _text(v).lower())
    df["confirmed"] = df["confirmed"].map(_truthy)
    df = df[df["date"].ne("") & df["code"].ne("") & df["theme_id"].ne("")]
    return df.drop_duplicates(["date", "code", "theme_id"], keep="last").reset_index(drop=True)[
        _MEMBERSHIP_COLS
    ]


def _normalize_strength(strength: pd.DataFrame | None) -> pd.DataFrame:
    if strength is None or strength.empty or not {"date", "theme_id"}.issubset(strength.columns):
        return _empty(_STRENGTH_COLS)
    df = strength.copy()
    for col, default in (
        ("theme_name", ""), ("leader_code", ""), ("leader_boards", 0.0), ("zt_count", 0.0),
        ("max_board", 0.0), ("persistence", 0.0), ("leader_seal", 0.0),
        ("leader_broken", False), ("rs_5d", 0.0), ("confidence", ""),
    ):
        if col not in df.columns:
            df[col] = default
    df["date"] = df["date"].map(_date_text)
    df["theme_id"] = df["theme_id"].map(_text)
    df["theme_name"] = df["theme_name"].map(_text)
    df["leader_code"] = df["leader_code"].map(_norm_code)
    for col in ("leader_boards", "zt_count", "max_board", "persistence", "leader_seal", "rs_5d"):
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0.0)
    df["leader_broken"] = df["leader_broken"].map(_truthy)
    df = df[df["date"].ne("") & df["theme_id"].ne("")]
    return df.drop_duplicates(["date", "theme_id"], keep="last").reset_index(drop=True)[_STRENGTH_COLS]


def _normalize_mainline(mainline: pd.DataFrame | None) -> pd.DataFrame:
    if mainline is None or mainline.empty or not {"date", "theme_id"}.issubset(mainline.columns):
        return _empty(_MAINLINE_COLS)
    df = mainline.copy()
    if "tier" not in df.columns:
        df["tier"] = ""
    df["date"] = df["date"].map(_date_text)
    df["theme_id"] = df["theme_id"].map(_text)
    df["tier"] = df["tier"].map(_text)
    df = df[df["date"].ne("") & df["theme_id"].ne("")]
    return df.drop_duplicates(["date", "theme_id"], keep="last").reset_index(drop=True)[_MAINLINE_COLS]


def _normalize_theme_ends(ends: pd.DataFrame | None) -> pd.DataFrame:
    if ends is None or ends.empty or not {"theme_id", "end_date"}.issubset(ends.columns):
        return _empty(_END_COLS)
    df = ends.copy()
    for col, default in (("date", ""), ("exit_only_until", "")):
        if col not in df.columns:
            df[col] = default
    for col in _END_COLS:
        df[col] = df[col].map(_date_text)
    df = df[df["theme_id"].map(_text).ne("") & df["end_date"].ne("")]
    df["theme_id"] = df["theme_id"].map(_text)
    return df[_END_COLS].drop_duplicates(["date", "theme_id"], keep="last").reset_index(drop=True)


def _active_theme_ends(ends: pd.DataFrame | None) -> dict[str, list[tuple[str, str]]]:
    """题材 -> [(end_date, exit_only_until)]，用于判定某日是否处于终结窗口。"""
    df = _normalize_theme_ends(ends)
    out: dict[str, list[tuple[str, str]]] = {}
    if df.empty:
        return out
    for row in df.to_dict("records"):
        out.setdefault(str(row["theme_id"]), []).append(
            (str(row["end_date"]), str(row["exit_only_until"]))
        )
    return out


def _theme_ended(active: dict[str, list[tuple[str, str]]], theme_id: str, date: str) -> bool:
    for end_date, exit_until in active.get(theme_id, []):
        if date < end_date:
            continue
        if exit_until and date > exit_until:
            continue
        return True
    return False


def _normalize_roles(roles: pd.DataFrame | None) -> pd.DataFrame:
    if roles is None or roles.empty or not {"date", "code", "theme_id"}.issubset(roles.columns):
        return _empty(ROLE_COLS)
    df = roles.copy()
    for col, default in (
        ("name", ""), ("role", ""), ("role_rank", 1), ("proxy", False), ("metrics_json", ""),
        ("cycle_id", ""), ("cycle_start_date", ""), ("role_event", ""),
        ("theme_launch_date", ""), ("appear_date", ""), ("appear_lag", np.nan),
        ("appear_phase", ""), ("leader_divergence_date", ""), ("is_launch_leader", False),
        ("is_supplement", False), ("height_exceeds_incumbent", False),
        ("cycle_peak_boards", 0), ("cycle_zt_count", 0), ("cycle_dt_count", 0),
        ("cycle_dt_pre_reg", 0), ("cycle_first_zt_date", ""), ("cycle_max_drawdown", 0.0),
        ("is_arbitrage", False), ("incumbent_code", ""), ("incumbent_peak_boards", 0),
        ("reg_state", ""), ("is_black_room", False), ("black_room_until", ""),
        ("trade_forbidden", False), ("anchor_health", ""),
    ):
        if col not in df.columns:
            df[col] = default
    df["date"] = df["date"].map(_date_text)
    df["code"] = df["code"].map(_norm_code)
    df["theme_id"] = df["theme_id"].map(_text)
    df["name"] = df["name"].map(_text)
    df["role"] = df["role"].map(_text)
    df["role_rank"] = pd.to_numeric(df["role_rank"], errors="coerce").fillna(1.0).astype(int)
    df["proxy"] = df["proxy"].map(_truthy)
    df["metrics_json"] = df["metrics_json"].map(_text)
    df["cycle_id"] = df["cycle_id"].map(_text)
    df["cycle_start_date"] = df["cycle_start_date"].map(_date_text)
    df["role_event"] = df["role_event"].map(_text)
    for col in _CYCLE_TEXT_COLS + ("reg_state", "black_room_until", "anchor_health"):
        df[col] = df[col].map(_date_text if col.endswith("_date") else _text)
    for col in _CYCLE_FLAG_COLS + ("is_black_room", "trade_forbidden"):
        df[col] = df[col].map(_truthy)
    for col in _CYCLE_INT_COLS:
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0).astype(int)
    for col in _CYCLE_FLOAT_COLS:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df[df["date"].ne("") & df["code"].ne("") & df["theme_id"].ne("")]
    return df.drop_duplicates(["date", "theme_id", "code"], keep="last").reset_index(drop=True)


# ---------------------------------------------------------------------------
# 5 日涨幅与周期起点
# ---------------------------------------------------------------------------
def _ret5_map(features: pd.DataFrame, history: pd.DataFrame | None) -> dict[tuple[str, str], float]:
    source = history if history is not None and not history.empty else features
    if source is None or source.empty or not {"date", "code", "close"}.issubset(source.columns):
        return {}
    df = source[["date", "code", "close"]].copy()
    df["date"] = df["date"].map(_date_text)
    df["code"] = df["code"].map(_norm_code)
    df["close"] = pd.to_numeric(df["close"], errors="coerce")
    df = df[df["date"].ne("") & df["code"].ne("")]
    df = df.drop_duplicates(["date", "code"], keep="last").sort_values(
        ["code", "date"], kind="stable"
    )
    prior = df.groupby("code")["close"].shift(5)
    df["ret5"] = (df["close"] / prior - 1.0) * 100.0
    df["ret5"] = df["ret5"].replace([np.inf, -np.inf], np.nan)
    return {
        (str(date), str(code)): float(value) if pd.notna(value) else np.nan
        for date, code, value in zip(df["date"], df["code"], df["ret5"])
    }


def _cycle_start_date(
    theme_id: str,
    date: str,
    dates: list[str],
    position: dict[str, int],
    theme_zt_dates: dict[str, set[str]],
    persistence: float,
) -> str:
    if date not in position:
        return date
    limit = max(1, int(persistence)) if persistence else 1
    index = position[date]
    start = date
    for _ in range(limit - 1):
        if index - 1 < 0:
            break
        previous = dates[index - 1]
        if previous not in theme_zt_dates.get(theme_id, set()):
            break
        start = previous
        index -= 1
    return start


def _est_market_cap(rec: dict) -> float:
    turnover = _num(rec.get("turnover"))
    if turnover <= 0:
        return 0.0
    return _num(rec.get("amount")) / (turnover / 100.0)


def _market_cap(rec: dict) -> float:
    cap = _num(rec.get("float_market_cap"))
    return cap if cap > 0 else _est_market_cap(rec)


def _seal_ratio(rec: dict) -> float:
    cap = _market_cap(rec)
    if cap <= 0:
        return 0.0
    return _num(rec.get("seal_amount")) / cap


def _minutes(value) -> float | None:
    return first_seal_minutes(value)


def _minutes_key(rec: dict) -> float:
    value = _minutes(rec.get("first_seal_time"))
    return np.inf if value is None else value


def _stock_rec(
    date: str,
    code: str,
    feat_by_date: dict[str, dict[str, dict]],
    reason_by_key: dict[tuple[str, str], dict],
) -> dict | None:
    feat = feat_by_date.get(date, {}).get(code)
    if feat is None:
        return None
    reason = reason_by_key.get((date, code), {})
    return {
        "date": date,
        "code": code,
        "name": _text(feat.get("name")),
        "close": feat.get("close", np.nan),
        "amount": _num(feat.get("amount")),
        "pct_chg": _num(feat.get("pct_chg")),
        "boards": _num(feat.get("boards")),
        "is_zt": bool(feat.get("is_zt")),
        "is_broken": bool(feat.get("is_broken")),
        "turnover": _num(feat.get("turnover")),
        "seal_amount": _num(reason.get("seal_amount")),
        "first_seal_time": _text(reason.get("first_seal_time")),
        "float_market_cap": _num(reason.get("float_market_cap")),
        "open_count": _num(reason.get("open_count")),
    }


# ---------------------------------------------------------------------------
# 角色
# ---------------------------------------------------------------------------
def _role_row(
    date: str,
    theme_id: str,
    rec: dict,
    role: str,
    rank: int,
    proxy: bool,
    ret5: float,
    reason: str,
    cycle_id: str = "",
    cycle_start_date: str = "",
    role_event: str = "",
) -> dict:
    metrics = {
        "boards": int(rec["boards"]),
        "seal_amount": round(_num(rec.get("seal_amount")), 4),
        "first_seal_time": _text(rec.get("first_seal_time")),
        "ret5": _json_number(ret5),
        "reason": reason,
        "pct_chg": round(_num(rec.get("pct_chg")), 4),
        "amount": round(_num(rec.get("amount")), 4),
        "float_market_cap": round(_market_cap(rec), 4),
        "seal_ratio": round(_seal_ratio(rec), 4),
        "role_priority": ROLE_PRIORITY.get(role, 99),
    }
    if role_event:
        metrics["role_event"] = role_event
    if proxy:
        metrics["proxy_source_date"] = rec["date"]
    return {
        "date": date,
        "theme_id": theme_id,
        "code": rec["code"],
        "name": rec["name"],
        "role": role,
        "role_rank": rank,
        "proxy": proxy,
        "metrics_json": json.dumps(metrics, ensure_ascii=False),
        "cycle_id": cycle_id,
        "cycle_start_date": cycle_start_date,
        "role_event": role_event,
    }


def _pick_pioneer(
    date: str,
    theme_id: str,
    core_recs: list[dict],
    strength_by_key: dict[tuple[str, str], dict],
    theme_groups_by_date: dict[str, dict[str, dict]],
    feat_by_date: dict[str, dict[str, dict]],
    reason_by_key: dict[tuple[str, str], dict],
    dates: list[str],
    position: dict[str, int],
    theme_zt_dates: dict[str, set[str]],
) -> tuple[dict, bool]:
    timed = []
    for rec in core_recs:
        minutes = _minutes(rec.get("first_seal_time"))
        if minutes is not None:
            timed.append((minutes, rec))
    if timed:
        pick = min(
            timed,
            key=lambda item: (
                item[0],
                -_seal_ratio(item[1]),
                -_num(item[1].get("seal_amount")),
                item[1]["code"],
            ),
        )[1]
        return pick, False

    # 无首封时间：用本轮题材周期首个涨停日的最高板代理
    strength = strength_by_key.get((date, theme_id), {})
    cycle_date = _cycle_start_date(
        theme_id,
        date,
        dates,
        position,
        theme_zt_dates,
        _num(strength.get("persistence")),
    )
    cycle_core = theme_groups_by_date.get(cycle_date, {}).get(theme_id, {}).get("core", [])
    candidates = [
        rec
        for rec in (
            _stock_rec(cycle_date, code, feat_by_date, reason_by_key) for code in cycle_core
        )
        if rec is not None
    ]
    if not candidates:
        candidates = core_recs
    pick = min(
        candidates,
        key=lambda rec: (
            -rec["boards"],
            -_seal_ratio(rec),
            -rec["amount"],
            rec["code"],
        ),
    )
    return pick, True


def assign_roles(
    features: pd.DataFrame | None,
    membership: pd.DataFrame | None,
    reasons: pd.DataFrame | None,
    strength: pd.DataFrame | None,
    mainline: pd.DataFrame | None,
    history: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """逐日 × 题材分配情绪先锋/前排/中军/跟风/补涨五类主角色。"""
    feat = _normalize_features(features)
    mem = _normalize_membership(membership)
    if feat.empty or mem.empty:
        return _empty(ROLE_COLS)

    reasons_df = _normalize_reasons(reasons)
    strength_df = _normalize_strength(strength)
    mainline_df = _normalize_mainline(mainline)

    ret5_map = _ret5_map(feat, history)
    reason_by_key = {
        (row["date"], row["code"]): row for row in reasons_df.to_dict("records")
    }
    feat_by_date: dict[str, dict[str, dict]] = {}
    for date, group in feat.groupby("date", sort=False):
        feat_by_date[str(date)] = {
            str(row["code"]): row for row in group.to_dict("records")
        }

    theme_groups_by_date: dict[str, dict[str, dict]] = {}
    for (date, theme_id), group in mem.groupby(["date", "theme_id"], sort=True):
        theme_name = next((name for name in group["theme_name"] if name), str(theme_id))
        core = sorted(set(group.loc[group["membership_type"] == "core", "code"].tolist()))
        extended = sorted(
            set(group.loc[group["membership_type"] == "extended", "code"].tolist()) - set(core)
        )
        theme_groups_by_date.setdefault(str(date), {})[str(theme_id)] = {
            "theme_name": theme_name,
            "core": core,
            "extended": extended,
        }

    strength_by_key = {
        (row["date"], row["theme_id"]): row for row in strength_df.to_dict("records")
    }
    theme_zt_dates: dict[str, set[str]] = {}
    for row in strength_df.to_dict("records"):
        if _num(row.get("zt_count")) > 0:
            theme_zt_dates.setdefault(str(row["theme_id"]), set()).add(str(row["date"]))

    tier_by_key = {
        (row["date"], row["theme_id"]): row["tier"] for row in mainline_df.to_dict("records")
    }

    dates = sorted(
        set(feat_by_date)
        | set(theme_groups_by_date)
        | {str(date) for date in strength_df["date"].tolist()}
    )
    position = {date: index for index, date in enumerate(dates)}

    rows: list[dict] = []
    cycle_pioneer: dict[str, tuple[dict, bool, str]] = {}
    cycle_mid: dict[str, tuple[dict | None, dict]] = {}
    space_by_cycle: dict[str, str] = {}
    for date in sorted(theme_groups_by_date):
        day_feat = feat_by_date.get(date)
        if not day_feat:
            continue
        for theme_id, group in sorted(theme_groups_by_date[date].items()):
            core_recs = [
                rec
                for rec in (
                    _stock_rec(date, code, feat_by_date, reason_by_key)
                    for code in group["core"]
                )
                if rec is not None
            ]
            if not core_recs:
                continue
            extended_recs = [
                rec
                for rec in (
                    _stock_rec(date, code, feat_by_date, reason_by_key)
                    for code in group["extended"]
                )
                if rec is not None
            ]

            strength_row = strength_by_key.get((date, theme_id), {})
            theme_max_board = max(
                _num(strength_row.get("max_board")),
                max(rec["boards"] for rec in core_recs),
            )
            cycle_start = _cycle_start_date(
                theme_id,
                date,
                dates,
                position,
                theme_zt_dates,
                _num(strength_row.get("persistence")),
            )
            cycle_id = f"{theme_id}@{cycle_start}"
            assigned: set[str] = set()

            # 1) 空间龙：周期内板高最高的核心股；被超越时记录切换事件
            front = min(
                core_recs,
                key=lambda rec: (
                    -rec["boards"],
                    -_seal_ratio(rec),
                    _minutes_key(rec),
                    -rec["amount"],
                    rec["code"],
                ),
            )
            previous_space = space_by_cycle.get(cycle_id)
            if previous_space and previous_space != front["code"]:
                front_event = "晋级/切换"
            else:
                front_event = ""
            space_by_cycle[cycle_id] = front["code"]

            # 2) 周期先锋：本轮首个涨停日首封最早的核心股，周期内不变
            if cycle_id not in cycle_pioneer:
                pioneer, proxy = _pick_pioneer(
                    date,
                    theme_id,
                    core_recs,
                    strength_by_key,
                    theme_groups_by_date,
                    feat_by_date,
                    reason_by_key,
                    dates,
                    position,
                    theme_zt_dates,
                )
                if proxy:
                    pioneer_reason = (
                        f"核心成员无首封时间，以周期首板日 {pioneer['date']} 的"
                        f"最高板 {int(pioneer['boards'])} 板代理"
                    )
                else:
                    pioneer_reason = (
                        f"首封 {_text(pioneer.get('first_seal_time'))} 最早"
                        f"（封单/流通市值 {_seal_ratio(pioneer):.2f}）"
                    )
                cycle_pioneer[cycle_id] = (pioneer, proxy, pioneer_reason)
            pioneer_rec, pioneer_proxy, pioneer_reason = cycle_pioneer[cycle_id]

            if pioneer_rec["code"] == front["code"]:
                # 空间龙兼先锋：只保留一个主角色，事件合并展示
                front_event = f"{front_event}/先锋" if front_event else "空间龙兼先锋"
                pioneer_row = None
            else:
                today_pioneer = next(
                    (rec for rec in core_recs if rec["code"] == pioneer_rec["code"]), None
                )
                if today_pioneer is not None:
                    pioneer_rec = today_pioneer
                    pioneer_proxy = False
                else:
                    pioneer_proxy = True
                pioneer_row = (pioneer_rec, pioneer_proxy, pioneer_reason)

            reason_text = (
                f"板高 {int(front['boards'])} 居前"
                f"（封单/流通市值 {_seal_ratio(front):.2f}）"
            )
            rows.append(
                _role_row(
                    date, theme_id, front, ROLE_FRONT, 1, False,
                    ret5_map.get((date, front["code"]), np.nan), reason_text,
                    cycle_id, cycle_start, front_event,
                )
            )
            assigned.add(front["code"])

            if pioneer_row is not None:
                rec, proxy, reason = pioneer_row
                ret5 = ret5_map.get(
                    (date, rec["code"]), ret5_map.get((rec["date"], rec["code"]), np.nan)
                )
                event = "周期先锋" if proxy else ""
                rows.append(
                    _role_row(
                        date, theme_id, rec, ROLE_PIONEER, 1, proxy, ret5, reason,
                        cycle_id, cycle_start, event,
                    )
                )
                assigned.add(rec["code"])

            # 3) 中军/容量核心：只允许 core，且需当日成交额分位 ≥70%；周期内保持稳定
            if cycle_id not in cycle_mid:
                remaining = [
                    rec
                    for rec in core_recs
                    if rec["code"] not in assigned and rec["pct_chg"] > 0
                ]
                mid = None
                if remaining:
                    amount_rank = pd.Series(
                        [rec["amount"] for rec in core_recs], dtype="float64"
                    ).rank(pct=True)
                    position_map = {
                        rec["code"]: index for index, rec in enumerate(core_recs)
                    }
                    qualified = [
                        rec
                        for rec in remaining
                        if float(amount_rank.iloc[position_map[rec["code"]]]) >= 0.7
                    ]
                    if qualified:
                        mid = min(
                            qualified,
                            key=lambda rec: (-_market_cap(rec), -rec["amount"], rec["code"]),
                        )
                        mid_metrics = {
                            "amount_pct": float(amount_rank.iloc[position_map[mid["code"]]]),
                            "market_cap": _market_cap(mid),
                        }
                    else:
                        mid_metrics = {}
                else:
                    mid_metrics = {}
                cycle_mid[cycle_id] = (mid, mid_metrics)
            mid, mid_metrics = cycle_mid[cycle_id]
            mid_proxy = False
            if mid is not None and mid["code"] in assigned:
                mid = None
            elif mid is not None:
                today_mid = next(
                    (rec for rec in core_recs if rec["code"] == mid["code"]), None
                )
                if today_mid is not None:
                    mid = today_mid
                else:
                    ext_mid = next(
                        (rec for rec in extended_recs if rec["code"] == mid["code"]), None
                    )
                    if ext_mid is None or ext_mid["pct_chg"] <= 0:
                        mid = None
                    else:
                        mid = ext_mid
                        mid_proxy = True
            if mid is not None:
                percentile = mid_metrics.get("amount_pct", 0.0)
                reason_text = (
                    f"流通市值 {_market_cap(mid) / 1e8:.1f} 亿，"
                    f"周期启动日成交额居核心股前 {percentile * 100:.0f}%"
                )
                rows.append(
                    _role_row(
                        date, theme_id, mid, ROLE_MID, 1, mid_proxy,
                        ret5_map.get((date, mid["code"]), np.nan), reason_text,
                        cycle_id, cycle_start,
                    )
                )
                assigned.add(mid["code"])

            # 4) 跟风：启动顺序靠后、板高落后 ≥2 板
            follower_cands = [
                rec
                for rec in core_recs
                if rec["code"] not in assigned and rec["boards"] < theme_max_board
            ]
            follower_cands.sort(
                key=lambda rec: (-rec["boards"], -rec["amount"], rec["code"])
            )
            for rank, rec in enumerate(follower_cands, start=1):
                reason_text = (
                    f"板高 {int(rec['boards'])} 低于题材最高板 {int(theme_max_board)}"
                )
                event = "跟风" if rec["boards"] <= theme_max_board - 2 else ""
                rows.append(
                    _role_row(
                        date, theme_id, rec, ROLE_FOLLOWER, rank, False,
                        ret5_map.get((date, rec["code"]), np.nan), reason_text,
                        cycle_id, cycle_start, event,
                    )
                )
                assigned.add(rec["code"])

            # 5) 补涨：低位 0-2 板 + 5 日涨幅落后前排 ≥5pp（包含当日涨停）
            tier = _text(tier_by_key.get((date, theme_id)))
            if tier == TIER_RETREAT:
                continue
            front_ret5 = ret5_map.get((date, front["code"]), np.nan)
            if pd.isna(front_ret5):
                core_ret5 = [
                    ret5_map.get((date, rec["code"]), np.nan) for rec in core_recs
                ]
                valid = [value for value in core_ret5 if pd.notna(value)]
                front_ret5 = max(valid) if valid else np.nan
            if pd.isna(front_ret5):
                continue
            catch_cands = []
            for rec in [*core_recs, *extended_recs]:
                if rec["code"] in assigned or rec["boards"] > 2:
                    continue
                if not rec["is_zt"] and rec["pct_chg"] <= 0:
                    continue
                ret5_value = ret5_map.get((date, rec["code"]), np.nan)
                if pd.isna(ret5_value):
                    continue
                if ret5_value <= front_ret5 - CATCHUP_MIN_GAP:
                    catch_cands.append((ret5_value, rec))
            catch_cands.sort(
                key=lambda item: (
                    item[1]["boards"], item[0], -item[1]["pct_chg"], item[1]["code"]
                )
            )
            for rank, (ret5_value, rec) in enumerate(catch_cands[:CATCHUP_LIMIT], start=1):
                reason_text = (
                    f"低位 {int(rec['boards'])} 板，5 日涨幅 {ret5_value:.1f}%"
                    f" 落后前排 {front_ret5:.1f}% 达 {front_ret5 - ret5_value:.1f} 个百分点"
                )
                rows.append(
                    _role_row(
                        date, theme_id, rec, ROLE_CATCHUP, rank, False,
                        ret5_value, reason_text, cycle_id, cycle_start, "补涨",
                    )
                )
                assigned.add(rec["code"])

    if not rows:
        return _empty(ROLE_COLS)
    out = pd.DataFrame(rows, columns=ROLE_BASE_COLS)
    out["_priority"] = out["role"].map(lambda role: ROLE_PRIORITY.get(str(role), 99))
    out = out.sort_values(
        ["date", "theme_id", "_priority", "role_rank", "code"],
        ascending=[True, True, True, True, True],
        kind="stable",
    ).drop(columns="_priority")
    return _finalize_cycle_cols(out.reset_index(drop=True))


# ---------------------------------------------------------------------------
# 双龙
# ---------------------------------------------------------------------------
def _parse_metrics(value) -> dict:
    text = _text(value)
    if not text:
        return {}
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _role_order(row: dict) -> tuple[int, int, str]:
    return (
        ROLE_PRIORITY.get(_text(row.get("role")), 99),
        int(_num(row.get("role_rank"), 1)),
        _text(row.get("code")),
    )


SECTOR_ROLE_ORDER = {
    ROLE_FRONT: 1,
    ROLE_PIONEER: 2,
    ROLE_MID: 3,
    ROLE_FOLLOWER: 4,
    ROLE_CATCHUP: 5,
}


def _sector_order(row: dict) -> tuple[int, int, str]:
    """板块龙优先取空间龙，其次周期先锋，再退到中军/跟风/补涨。"""
    return (
        SECTOR_ROLE_ORDER.get(_text(row.get("role")), 99),
        int(_num(row.get("role_rank"), 1)),
        _text(row.get("code")),
    )


def _pct_value(value) -> float:
    """兼容 0-1 与 0-100 两种百分比写法。"""
    number = _num(value, np.nan)
    if np.isnan(number):
        return np.nan
    return number * 100.0 if abs(number) <= 1.0 else number


def score_dragon(
    candidate: dict,
    *,
    market_max_board: float,
    zt_count: float,
    prev_zt_count: float,
    sector_pct_median: float,
    stock_ret5: float,
    sector_ret5: float,
    divergence: bool,
    persistence: float,
    tier: str,
    ended: bool,
    drag_boards: float = 0.0,
) -> tuple[float, dict]:
    """总龙四要素打分（0-100），返回 ``(总分, 分项)``。

    ``stock_ret5`` / ``sector_ret5`` 用小数（0.1 = 10%），内部换算成百分点。
    分项含 ``boards/rs/drive/defense/support/bonus/confidence``。
    """
    boards = _num(candidate.get("boards"))
    pct_chg = _num(candidate.get("pct_chg"))
    is_zt = _truthy(candidate.get("is_zt"))

    # 板高 25
    board_score = min(1.0, boards / max(_num(market_max_board), 1.0)) * 25.0

    # 强于板块 25
    rs_pp = (_num(stock_ret5) - _num(sector_ret5)) * 100.0
    if rs_pp >= 10.0:
        rs_score = 25.0
    elif rs_pp >= 5.0:
        rs_score = 20.0
    elif rs_pp >= 2.0:
        rs_score = 12.0
    elif rs_pp >= 0.0:
        rs_score = 6.0
    else:
        rs_score = 0.0
    if divergence and (is_zt or pct_chg > 0.0):
        rs_score = 25.0

    # 带动性 20
    if zt_count >= 5:
        drive_score = 20.0
    elif zt_count == 4:
        drive_score = 15.0
    elif zt_count == 3:
        drive_score = 10.0
    else:
        drive_score = 0.0
    if _num(drag_boards) >= 2:
        drive_score = min(20.0, drive_score + 5.0)

    # 分歧抗跌 15
    if divergence:
        gap = pct_chg - _num(sector_pct_median)
        if gap >= 0.0:
            defense_score = 15.0
        elif gap >= -2.0:
            defense_score = 10.0
        elif gap >= -5.0:
            defense_score = 5.0
        else:
            defense_score = 0.0
    else:
        defense_score = 8.0

    # 承接强度 15：日线代理 0-10 + 分钟增强 0-5
    close = _num(candidate.get("close"), np.nan)
    high = _num(candidate.get("high"), np.nan)
    low = _num(candidate.get("low"), np.nan)
    open_price = _num(candidate.get("open"), close if not np.isnan(close) else np.nan)
    daily = 0.0
    if not np.isnan(close) and close > 0 and not np.isnan(high) and not np.isnan(low):
        if high > low:
            position_ratio = (close - low) / (high - low)
        else:
            position_ratio = 1.0 if close >= high else 0.0
        if position_ratio >= 0.8:
            daily += 6.0
        elif position_ratio >= 0.6:
            daily += 4.0
        shadow_base = open_price if not np.isnan(open_price) else close
        shadow_ratio = (min(shadow_base, close) - low) / close
        if shadow_ratio <= 0.01:
            daily += 2.0
    open_count = candidate.get("open_count")
    if open_count is not None and pd.notna(open_count) and _num(open_count) == 0:
        daily += 2.0
    daily = min(10.0, daily)

    has_minute = (
        pd.notna(candidate.get("minute_drawdown"))
        or pd.notna(candidate.get("vwap_above_ratio"))
    )
    if has_minute:
        minute_score = 0.0
        drawdown = _num(candidate.get("minute_drawdown"), np.nan)
        if not np.isnan(drawdown) and abs(drawdown) <= 3.0:
            minute_score += 3.0
        above = _pct_value(candidate.get("vwap_above_ratio"))
        if not np.isnan(above) and above >= 60.0:
            minute_score += 2.0
        confidence = "normal"
    else:
        minute_score = daily / 10.0 * 5.0
        confidence = "low"
    support_score = min(15.0, daily + minute_score)

    # 加成：题材持续性 + 主线/确认题材
    bonus = 0.0
    if not ended:
        if persistence >= 8:
            bonus += 6.0
        elif persistence >= 5:
            bonus += 3.0
    if tier == TIER_MAINLINE:
        bonus += 3.0
    elif tier == "确认":
        bonus += 2.0

    total = min(
        100.0,
        board_score + rs_score + drive_score + defense_score + support_score + bonus,
    )
    parts = {
        "boards": round(board_score, 2),
        "rs": round(rs_score, 2),
        "drive": round(drive_score, 2),
        "defense": round(defense_score, 2),
        "support": round(support_score, 2),
        "bonus": round(bonus, 2),
        "confidence": confidence,
    }
    return round(total, 2), parts


def _dragon_row(
    *,
    date: str,
    code: str,
    name: str,
    theme_id: str,
    theme_name: str,
    role: str,
    dragon_type: str,
    boards: float,
    seal_amount: float,
    first_seal_time: str,
    cycle_id: str = "",
    cycle_start_date: str = "",
    relation_json: str = "",
    score: float | None = None,
    leader_state: str = "",
    score_json: str = "",
    appear_date: str = "",
    appear_phase: str = "",
    cycle_peak_boards: int = 0,
    cycle_zt_count: int = 0,
    cycle_dt_pre_reg: int = 0,
    reg_state: str = "",
    is_black_room: bool = False,
    trade_forbidden: bool = False,
) -> dict:
    return {
        "date": date,
        "code": code,
        "name": name,
        "theme_id": theme_id,
        "theme_name": theme_name,
        "role": role,
        "dragon_type": dragon_type,
        "boards": int(boards),
        "seal_amount": round(float(seal_amount), 4),
        "first_seal_time": first_seal_time,
        "cycle_id": cycle_id,
        "cycle_start_date": cycle_start_date,
        "relation_json": relation_json,
        "score": None if score is None else round(float(score), 2),
        "leader_state": leader_state,
        "score_json": score_json,
        "appear_date": appear_date,
        "appear_phase": appear_phase,
        "cycle_peak_boards": int(cycle_peak_boards),
        "cycle_zt_count": int(cycle_zt_count),
        "cycle_dt_pre_reg": int(cycle_dt_pre_reg),
        "reg_state": reg_state,
        "is_black_room": bool(is_black_room),
        "trade_forbidden": bool(trade_forbidden),
    }


def _select_dragons_legacy(
    roles: pd.DataFrame | None,
    strength: pd.DataFrame | None,
    features: pd.DataFrame | None,
    mainline: pd.DataFrame | None,
    max_focus: int = 3,
    history: pd.DataFrame | None = None,
    reasons: pd.DataFrame | None = None,
    theme_ends: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """旧口径：无龙头结构/周期统计时的兜底（按四要素总分选总龙）。

    仅在未传入 ``leader_structure`` 与 ``cycle_stats`` 时使用，保证历史调用与
    老测试向前兼容；真实链路一律走启动期龙头 + 周期高度新口径。
    """
    feat = _normalize_features(features)
    if feat.empty:
        return _empty(DRAGON_COLS)
    role_df = _normalize_roles(roles)
    strength_df = _normalize_strength(strength)
    mainline_df = _normalize_mainline(mainline)
    reason_df = _normalize_reasons(reasons)
    max_focus = max(0, int(max_focus))

    ret5_pct_map = _ret5_map(feat, history)
    active_ends = _active_theme_ends(theme_ends)
    reason_by_key = {
        (row["date"], row["code"]): row for row in reason_df.to_dict("records")
    }

    strength_by_key = {
        (row["date"], row["theme_id"]): row for row in strength_df.to_dict("records")
    }
    tier_by_key = {
        (row["date"], row["theme_id"]): _text(row["tier"])
        for row in mainline_df.to_dict("records")
    }
    leader_theme: dict[tuple[str, str], tuple[str, str]] = {}
    for row in strength_df.to_dict("records"):
        leader = _text(row.get("leader_code"))
        if leader:
            leader_theme.setdefault(
                (row["date"], leader), (row["theme_id"], _text(row.get("theme_name")))
            )

    role_by_key: dict[tuple[str, str], dict] = {}
    role_by_theme: dict[tuple[str, str], list[dict]] = {}
    for row in role_df.to_dict("records"):
        key = (row["date"], row["code"])
        existing = role_by_key.get(key)
        if existing is None or _role_order(row) < _role_order(existing):
            role_by_key[key] = row
        role_by_theme.setdefault((row["date"], row["theme_id"]), []).append(row)

    mainline_themes: dict[str, list[str]] = {}
    for row in mainline_df.to_dict("records"):
        if row["tier"] == TIER_MAINLINE:
            mainline_themes.setdefault(row["date"], []).append(row["theme_id"])

    feat_by_key = {
        (str(row["date"]), str(row["code"])): row for row in feat.to_dict("records")
    }

    trade_dates = sorted(set(feat["date"].astype(str)) | set(strength_df["date"].astype(str)))
    position = {date: index for index, date in enumerate(trade_dates)}
    previous_date = {
        date: (trade_dates[index - 1] if index > 0 else "")
        for date, index in position.items()
    }
    market_board: dict[str, float] = {}
    for date, day in feat.groupby("date", sort=True):
        boards = [_num(row.get("boards")) for row in day.to_dict("records") if _truthy(row.get("is_zt"))]
        market_board[str(date)] = max(boards) if boards else 0.0

    def _theme_of(date: str, code: str) -> str:
        role = role_by_key.get((date, code))
        if role is not None:
            return _text(role.get("theme_id"))
        return leader_theme.get((date, code), ("", ""))[0]

    def _ret5_frac(date: str, code: str) -> float:
        value = ret5_pct_map.get((date, code), np.nan)
        if pd.notna(value):
            return float(value) / 100.0
        role = role_by_key.get((date, code))
        metrics = _parse_metrics(role.get("metrics_json")) if role else {}
        fallback = _num(metrics.get("ret5"), np.nan)
        return 0.0 if np.isnan(fallback) else float(fallback) / 100.0

    streak_map: dict[tuple[str, str], int] = {}
    drive_map: dict[tuple[str, str], float] = {}

    rows: list[dict] = []
    for date, day in feat.groupby("date", sort=True):
        date = str(date)
        zt_rows = [row for row in day.to_dict("records") if bool(row["is_zt"])]
        if not zt_rows:
            continue
        day_market_board = market_board.get(date, 0.0)

        zt_by_theme: dict[str, list[dict]] = {}
        for rec in zt_rows:
            zt_by_theme.setdefault(_theme_of(date, _text(rec.get("code"))), []).append(rec)

        # 市场总龙：四要素打分降序；题材非退潮、涨停 ≥3、未终结、总分 ≥60
        candidates: list[dict] = []
        for theme_id, theme_zt in zt_by_theme.items():
            strength_row = strength_by_key.get((date, theme_id), {})
            if tier_by_key.get((date, theme_id), "") == TIER_RETREAT:
                continue
            zt_count = _num(strength_row.get("zt_count"))
            if zt_count < 3:
                continue
            prev_row = strength_by_key.get((previous_date.get(date, ""), theme_id), {})
            prev_zt_count = _num(prev_row.get("zt_count"))
            divergence = bool(prev_zt_count > 0 and zt_count <= prev_zt_count * 0.6)
            pct_values = [_num(rec.get("pct_chg")) for rec in theme_zt]
            sector_pct_median = float(np.median(pct_values)) if pct_values else 0.0
            ret5_values = [_ret5_frac(date, _text(rec.get("code"))) for rec in theme_zt]
            sector_ret5 = float(np.median(ret5_values)) if ret5_values else 0.0
            drag_boards = sum(
                1
                for row in role_by_theme.get((date, theme_id), [])
                if _text(row.get("role")) == ROLE_FOLLOWER
            )
            persistence = _num(strength_row.get("persistence"))
            tier = tier_by_key.get((date, theme_id), "")
            ended = _theme_ended(active_ends, theme_id, date)

            for rec in theme_zt:
                code = _text(rec.get("code"))
                role = role_by_key.get((date, code))
                metrics = _parse_metrics(role.get("metrics_json")) if role else {}
                reason_row = reason_by_key.get((date, code), {})
                scoring_candidate = {
                    **rec,
                    "open_count": _num(reason_row.get("open_count")),
                }
                score, parts = score_dragon(
                    scoring_candidate,
                    market_max_board=day_market_board,
                    zt_count=zt_count,
                    prev_zt_count=prev_zt_count,
                    sector_pct_median=sector_pct_median,
                    stock_ret5=_ret5_frac(date, code),
                    sector_ret5=sector_ret5,
                    divergence=divergence,
                    persistence=persistence,
                    tier=tier,
                    ended=ended,
                    drag_boards=drag_boards,
                )
                key = (code, theme_id)
                streak = streak_map.get(key, 0) + 1 if score >= DRAGON_SCORE_STREAK else 0
                streak_map[key] = streak
                previous_drive = drive_map.get(key, 0.0)
                drive_now = _num(parts.get("drive"))
                if ended:
                    leader_state = LEADER_STATE_ENDED
                elif (
                    streak >= 3
                    and persistence >= 5
                    and _num(rec.get("boards")) >= day_market_board
                ):
                    leader_state = LEADER_STATE_ACKNOWLEDGED
                elif streak >= 2 and (drive_now > 0 or previous_drive > 0):
                    leader_state = LEADER_STATE_CONFIRMED
                else:
                    leader_state = LEADER_STATE_CANDIDATE
                drive_map[key] = drive_now
                candidates.append(
                    {
                        "rec": rec,
                        "role": role,
                        "metrics": metrics,
                        "seal": _num(metrics.get("seal_amount")) or _num(rec.get("seal_amount")),
                        "theme_id": theme_id,
                        "zt_count": zt_count,
                        "rs_5d": _num(strength_row.get("rs_5d")),
                        "money": _num(metrics.get("money_score")),
                        "sector": _num(metrics.get("sector_score")),
                        "cap": _num(metrics.get("float_market_cap")) or _est_market_cap(rec),
                        "score": score,
                        "parts": parts,
                        "leader_state": leader_state,
                        "ended": ended,
                    }
                )

        scored_keys = {(item["rec"]["code"], item["theme_id"]) for item in candidates}
        for key in list(streak_map):
            if key not in scored_keys:
                streak_map[key] = 0
                drive_map[key] = 0.0

        eligible = [
            item
            for item in candidates
            if item["score"] >= DRAGON_SCORE_MIN
            and not item["ended"]
            and item["leader_state"] != LEADER_STATE_ENDED
        ]
        total = (
            min(
                eligible,
                key=lambda item: (
                    -item["score"],
                    -_num(item["rec"].get("boards")),
                    -_num(item["rec"].get("amount")),
                    _text(item["rec"].get("code")),
                ),
            )
            if eligible
            else None
        )
        total_code = _text(total["rec"].get("code")) if total else ""
        total_role = total["role"] if total else None
        if total is not None and total_role is not None:
            total_theme_id = _text(total_role.get("theme_id"))
            total_name = _text(strength_by_key.get((date, total_theme_id), {}).get("theme_name"))
            total_role_name = _text(total_role.get("role"))
            total_cycle_id = _text(total_role.get("cycle_id"))
            total_cycle_start = _text(total_role.get("cycle_start_date"))
        elif total is not None:
            total_theme_id = total["theme_id"]
            total_name = _text(leader_theme.get((date, total_code), ("", ""))[1])
            total_role_name = ""
            total_cycle_id = total_cycle_start = ""
        else:
            total_theme_id = ""
            total_name = ""
            total_role_name = ""
            total_cycle_id = total_cycle_start = ""

        # 主线板块龙：主线题材内角色优先级最高者
        day_codes = {_text(row.get("code")) for row in day.to_dict("records")}
        theme_dragons = []
        for theme_id in mainline_themes.get(date, []):
            theme_roles = [
                row
                for row in role_by_theme.get((date, theme_id), [])
                if _text(row.get("code")) in day_codes
            ]
            if not theme_roles:
                continue
            best_role = min(theme_roles, key=_sector_order)
            strength_row = strength_by_key.get((date, theme_id), {})
            metrics = _parse_metrics(best_role.get("metrics_json"))
            theme_dragons.append(
                (
                    -_num(strength_row.get("zt_count")),
                    -_num(strength_row.get("max_board")),
                    _sector_order(best_role),
                    -_num(metrics.get("boards")),
                    theme_id,
                    best_role,
                )
            )
        theme_dragons.sort(key=lambda item: item[:5])
        sector_roles = [item[-1] for item in theme_dragons][:max_focus]

        def _catchup_of(theme_id: str) -> dict | None:
            picks = [
                row
                for row in role_by_theme.get((date, theme_id), [])
                if _text(row.get("role")) == ROLE_CATCHUP
                and _text(row.get("code")) in day_codes
            ]
            return min(picks, key=_role_order) if picks else None

        catchup_role = None
        for sector_role in sector_roles:
            candidate = _catchup_of(_text(sector_role.get("theme_id")))
            if candidate is not None:
                catchup_role = candidate
                break

        def _relation(theme_id: str) -> str:
            scoped_sector = next(
                (row for row in sector_roles if _text(row.get("theme_id")) == theme_id), None
            )
            scoped_catchup = _catchup_of(theme_id) if theme_id else None
            followers = [
                _text(row.get("code"))
                for row in role_by_theme.get((date, theme_id), [])
                if _text(row.get("role")) == ROLE_FOLLOWER
            ][:5]
            return json.dumps(
                {
                    "total": total_code,
                    "sector": _text(scoped_sector.get("code")) if scoped_sector else "",
                    "catchup": _text(scoped_catchup.get("code")) if scoped_catchup else "",
                    "followers": followers,
                },
                ensure_ascii=False,
            )

        total_relation = _relation(
            _text(sector_roles[0].get("theme_id")) if sector_roles else total_theme_id
        )

        focus: list[dict] = []
        if max_focus > 0 and total_code:
            focus.append(
                _dragon_row(
                    date=date,
                    code=total_code,
                    name=_text(total["rec"].get("name")),
                    theme_id=total_theme_id,
                    theme_name=total_name or total_theme_id,
                    role=total_role_name,
                    dragon_type=DRAGON_TOTAL,
                    boards=_num(total["rec"].get("boards")),
                    seal_amount=total["seal"],
                    first_seal_time=_text(total["metrics"].get("first_seal_time"))
                    or _text(total["rec"].get("first_seal_time")),
                    cycle_id=total_cycle_id,
                    cycle_start_date=total_cycle_start,
                    relation_json=total_relation,
                    score=total["score"],
                    leader_state=total["leader_state"],
                    score_json=json.dumps(total["parts"], ensure_ascii=False),
                )
            )

        for sector_role in sector_roles:
            if len(focus) >= max_focus:
                break
            sector_code = _text(sector_role.get("code"))
            if sector_code in {row["code"] for row in focus}:
                continue
            metrics = _parse_metrics(sector_role.get("metrics_json"))
            theme_id = _text(sector_role.get("theme_id"))
            strength_row = strength_by_key.get((date, theme_id), {})
            feat_row = feat_by_key.get((date, sector_code), {})
            focus.append(
                _dragon_row(
                    date=date,
                    code=sector_code,
                    name=_text(feat_row.get("name")) or _text(sector_role.get("name")),
                    theme_id=theme_id,
                    theme_name=_text(strength_row.get("theme_name")) or theme_id,
                    role=_text(sector_role.get("role")),
                    dragon_type=DRAGON_SECTOR,
                    boards=_num(feat_row.get("boards")) if feat_row else _num(
                        metrics.get("boards")
                    ),
                    seal_amount=_num(metrics.get("seal_amount")),
                    first_seal_time=_text(metrics.get("first_seal_time")),
                    cycle_id=_text(sector_role.get("cycle_id")),
                    cycle_start_date=_text(sector_role.get("cycle_start_date")),
                    relation_json=_relation(theme_id),
                )
            )

        if catchup_role is not None and len(focus) < max_focus:
            catchup_code = _text(catchup_role.get("code"))
            if catchup_code not in {row["code"] for row in focus}:
                metrics = _parse_metrics(catchup_role.get("metrics_json"))
                theme_id = _text(catchup_role.get("theme_id"))
                strength_row = strength_by_key.get((date, theme_id), {})
                feat_row = feat_by_key.get((date, catchup_code), {})
                focus.append(
                    _dragon_row(
                        date=date,
                        code=catchup_code,
                        name=_text(feat_row.get("name")) or _text(catchup_role.get("name")),
                        theme_id=theme_id,
                        theme_name=_text(strength_row.get("theme_name")) or theme_id,
                        role=_text(catchup_role.get("role")),
                        dragon_type=DRAGON_CATCHUP,
                        boards=_num(feat_row.get("boards")) if feat_row else _num(
                            metrics.get("boards")
                        ),
                        seal_amount=_num(metrics.get("seal_amount")),
                        first_seal_time=_text(metrics.get("first_seal_time")),
                        cycle_id=_text(catchup_role.get("cycle_id")),
                        cycle_start_date=_text(catchup_role.get("cycle_start_date")),
                        relation_json=_relation(theme_id),
                    )
                )

        rows.extend(focus)

    if not rows:
        return _empty(DRAGON_COLS)
    return pd.DataFrame(rows, columns=DRAGON_COLS).reset_index(drop=True)


# ---------------------------------------------------------------------------
# 龙头结构 → 总龙/板块龙/补涨龙
# ---------------------------------------------------------------------------
_LEADER_INPUT_COLS = [
    "date", "theme_id", "theme_name", "code", "name", "role", "leader_mode",
    "appear_date", "appear_phase", "cycle_peak_boards", "cycle_zt_count",
    "cycle_dt_pre_reg", "cycle_start_date", "cycle_id", "is_supplement",
    "height_exceeds_incumbent", "is_arbitrage", "reg_state", "is_black_room",
    "trade_forbidden", "anchor_health",
]
_STAT_INPUT_COLS = [
    "date", "theme_id", "code", "appear_date", "appear_phase", "cycle_peak_boards",
    "cycle_zt_count", "cycle_dt_pre_reg", "cycle_start_date", "is_supplement",
    "height_exceeds_incumbent", "is_launch_leader", "is_arbitrage", "incumbent_code",
    "incumbent_peak_boards",
]
_REG_INPUT_COLS = [
    "date", "code", "reg_state", "is_black_room", "trade_forbidden", "anchor_health",
]


def _normalize_leaders(leader_structure: pd.DataFrame | None) -> pd.DataFrame:
    if leader_structure is None or leader_structure.empty or not {
        "date", "theme_id", "code"
    }.issubset(leader_structure.columns):
        return _empty(_LEADER_INPUT_COLS)
    df = leader_structure.copy()
    for col, default in (
        ("theme_name", ""), ("name", ""), ("role", ""), ("leader_mode", ""),
        ("appear_date", ""), ("appear_phase", ""), ("cycle_peak_boards", 0),
        ("cycle_zt_count", 0), ("cycle_dt_pre_reg", 0), ("cycle_start_date", ""),
        ("cycle_id", ""), ("is_supplement", False), ("height_exceeds_incumbent", False),
        ("is_arbitrage", False), ("reg_state", ""), ("is_black_room", False),
        ("trade_forbidden", False), ("anchor_health", ""),
    ):
        if col not in df.columns:
            df[col] = default
    df["date"] = df["date"].map(_date_text)
    df["theme_id"] = df["theme_id"].map(_text)
    df["code"] = df["code"].map(_norm_code)
    for col in ("theme_name", "name", "role", "leader_mode", "appear_phase",
                "cycle_id", "reg_state", "anchor_health"):
        df[col] = df[col].map(_text)
    for col in ("appear_date", "cycle_start_date"):
        df[col] = df[col].map(_date_text)
    for col in ("is_supplement", "height_exceeds_incumbent", "is_arbitrage",
                "is_black_room", "trade_forbidden"):
        df[col] = df[col].map(_truthy)
    for col in ("cycle_peak_boards", "cycle_zt_count", "cycle_dt_pre_reg"):
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0).astype(int)
    df = df[df["date"].ne("") & df["theme_id"].ne("") & df["code"].ne("")]
    return df.drop_duplicates(["date", "theme_id", "code"], keep="last").reset_index(drop=True)[
        _LEADER_INPUT_COLS
    ]


def _normalize_dragon_stats(cycle_stats: pd.DataFrame | None) -> pd.DataFrame:
    if cycle_stats is None or cycle_stats.empty or not {
        "date", "theme_id", "code"
    }.issubset(cycle_stats.columns):
        return _empty(_STAT_INPUT_COLS)
    df = cycle_stats.copy()
    for col, default in (
        ("appear_date", ""), ("appear_phase", ""), ("cycle_peak_boards", 0),
        ("cycle_zt_count", 0), ("cycle_dt_pre_reg", 0), ("theme_launch_date", ""),
        ("is_supplement", False), ("height_exceeds_incumbent", False),
        ("is_launch_leader", False), ("is_arbitrage", False), ("incumbent_code", ""),
        ("incumbent_peak_boards", 0),
    ):
        if col not in df.columns:
            df[col] = default
    df["date"] = df["date"].map(_date_text)
    df["theme_id"] = df["theme_id"].map(_text)
    df["code"] = df["code"].map(_norm_code)
    df["appear_date"] = df["appear_date"].map(_date_text)
    df["appear_phase"] = df["appear_phase"].map(_text)
    df["cycle_start_date"] = df["theme_launch_date"].map(_date_text)
    df["incumbent_code"] = df["incumbent_code"].map(_norm_code)
    for col in ("is_supplement", "height_exceeds_incumbent", "is_launch_leader", "is_arbitrage"):
        df[col] = df[col].map(_truthy)
    for col in ("cycle_peak_boards", "cycle_zt_count", "cycle_dt_pre_reg",
                "incumbent_peak_boards"):
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0).astype(int)
    df = df[df["date"].ne("") & df["theme_id"].ne("") & df["code"].ne("")]
    return df.drop_duplicates(["date", "theme_id", "code"], keep="last").reset_index(drop=True)[
        _STAT_INPUT_COLS
    ]


def _normalize_regulation_input(regulation: pd.DataFrame | None) -> pd.DataFrame:
    if regulation is None or regulation.empty or not {"date", "code"}.issubset(
        regulation.columns
    ):
        return _empty(_REG_INPUT_COLS)
    df = regulation.copy()
    for col, default in (
        ("reg_state", ""), ("is_black_room", False), ("trade_forbidden", False),
        ("anchor_health", ""),
    ):
        if col not in df.columns:
            df[col] = default
    df["date"] = df["date"].map(_date_text)
    df["code"] = df["code"].map(_norm_code)
    df["reg_state"] = df["reg_state"].map(_text)
    df["anchor_health"] = df["anchor_health"].map(_text)
    for col in ("is_black_room", "trade_forbidden"):
        df[col] = df[col].map(_truthy)
    df = df[df["date"].ne("") & df["code"].ne("")]
    return df.drop_duplicates(["date", "code"], keep="last").reset_index(drop=True)[
        _REG_INPUT_COLS
    ]


def _candidate_order(item: dict) -> tuple:
    """总龙/板块龙排序：周期高度优先，五维分数不参与排序。"""
    return (
        -int(_num(item.get("cycle_peak_boards"))),
        -int(_num(item.get("cycle_zt_count"))),
        int(_num(item.get("cycle_dt_pre_reg"))),
        _text(item.get("appear_date")) or "9999-12-31",
        _text(item.get("cycle_start_date")) or "9999-12-31",
        -_num(item.get("amount")),
        _text(item.get("code")),
    )


def _is_seed_role(role: str) -> bool:
    return _text(role) in SEED_ROLES


def _select_dragons_structured(
    roles: pd.DataFrame | None,
    strength: pd.DataFrame | None,
    features: pd.DataFrame | None,
    mainline: pd.DataFrame | None,
    max_focus: int,
    history: pd.DataFrame | None,
    reasons: pd.DataFrame | None,
    theme_ends: pd.DataFrame | None,
    leader_df: pd.DataFrame,
    stats_df: pd.DataFrame,
    regulation: pd.DataFrame | None,
) -> pd.DataFrame:
    feat = _normalize_features(features)
    if feat.empty:
        return _empty(DRAGON_COLS)
    role_df = _normalize_roles(roles)
    strength_df = _normalize_strength(strength)
    mainline_df = _normalize_mainline(mainline)
    reason_df = _normalize_reasons(reasons)
    reg_df = _normalize_regulation_input(regulation)
    max_focus = max(0, int(max_focus))
    if max_focus <= 0:
        return _empty(DRAGON_COLS)

    ret5_pct_map = _ret5_map(feat, history)
    active_ends = _active_theme_ends(theme_ends)
    reason_by_key = {
        (str(row["date"]), str(row["code"])): row for row in reason_df.to_dict("records")
    }
    reg_by_key = {
        (str(row["date"]), str(row["code"])): row for row in reg_df.to_dict("records")
    }
    feat_by_key = {
        (str(row["date"]), str(row["code"])): row for row in feat.to_dict("records")
    }
    strength_by_key = {
        (str(row["date"]), str(row["theme_id"])): row
        for row in strength_df.to_dict("records")
    }
    tier_by_key = {
        (str(row["date"]), str(row["theme_id"])): _text(row["tier"])
        for row in mainline_df.to_dict("records")
    }
    leader_by_key = {
        (str(row["date"]), str(row["theme_id"]), str(row["code"])): row
        for row in leader_df.to_dict("records")
    }
    leader_theme_by_key = {
        (str(row["date"]), str(row["code"])): str(row["theme_id"])
        for row in leader_df.to_dict("records")
    }
    leader_theme_by_code: dict[str, str] = {}
    for row in leader_df.to_dict("records"):
        leader_theme_by_code.setdefault(str(row["code"]), str(row["theme_id"]))
    role_by_key: dict[tuple[str, str], dict] = {}
    role_by_theme: dict[tuple[str, str], list[dict]] = {}
    for row in role_df.to_dict("records"):
        key = (str(row["date"]), str(row["code"]))
        existing = role_by_key.get(key)
        if existing is None or _role_order(row) < _role_order(existing):
            role_by_key[key] = row
        role_by_theme.setdefault((str(row["date"]), str(row["theme_id"])), []).append(row)

    trade_dates = sorted(set(feat["date"].astype(str)) | set(leader_df["date"].astype(str)))
    position = {date: index for index, date in enumerate(trade_dates)}
    previous_date = {
        date: (trade_dates[index - 1] if index > 0 else "")
        for date, index in position.items()
    }
    market_board: dict[str, float] = {}
    for date, day in feat.groupby("date", sort=True):
        boards = [
            _num(row.get("boards"))
            for row in day.to_dict("records")
            if _truthy(row.get("is_zt"))
        ]
        market_board[str(date)] = max(boards) if boards else 0.0

    def _theme_of(date: str, code: str) -> str:
        theme_id = leader_theme_by_key.get((date, code))
        if theme_id:
            return theme_id
        role = role_by_key.get((date, code))
        if role is not None:
            return _text(role.get("theme_id"))
        return leader_theme_by_code.get(code, "")

    def _ret5_frac(date: str, code: str) -> float:
        value = ret5_pct_map.get((date, code), np.nan)
        return 0.0 if pd.isna(value) else float(value) / 100.0

    zt_theme_count: dict[tuple[str, str], float] = {}
    theme_board: dict[tuple[str, str], float] = {}
    for row in feat.to_dict("records"):
        if not _truthy(row.get("is_zt")):
            continue
        key = (str(row["date"]), _theme_of(str(row["date"]), str(row["code"])))
        zt_theme_count[key] = zt_theme_count.get(key, 0.0) + 1.0
        theme_board[key] = max(theme_board.get(key, 0.0), _num(row.get("boards")))

    def _theme_zt(date: str, theme_id: str) -> float:
        row = strength_by_key.get((date, theme_id), {})
        return max(_num(row.get("zt_count")), zt_theme_count.get((date, theme_id), 0.0))

    def _theme_max_board(date: str, theme_id: str) -> float:
        row = strength_by_key.get((date, theme_id), {})
        return max(_num(row.get("max_board")), theme_board.get((date, theme_id), 0.0))

    def _reg(date: str, code: str) -> dict:
        return reg_by_key.get((date, code), {})

    def _make_candidate(
        *,
        date: str,
        theme_id: str,
        code: str,
        role: str,
        peak: int,
        zt_count: int,
        dt_pre: int,
        appear_date: str,
        appear_phase: str,
        cycle_start: str,
        cycle_id: str,
        source: str,
        trade_forbidden: bool = False,
        reg_state: str = "",
        is_black_room: bool = False,
    ) -> dict:
        feature = feat_by_key.get((date, code), {})
        reason = reason_by_key.get((date, code), {})
        reg = _reg(date, code)
        return {
            "date": date,
            "theme_id": theme_id,
            "code": code,
            "name": _text(feature.get("name"))
            or _text(leader_by_key.get((date, theme_id, code), {}).get("name")),
            "role": role,
            "cycle_peak_boards": int(peak),
            "cycle_zt_count": int(zt_count),
            "cycle_dt_pre_reg": int(dt_pre),
            "appear_date": _text(appear_date),
            "appear_phase": _text(appear_phase),
            "cycle_start_date": _text(cycle_start),
            "cycle_id": cycle_id,
            "boards": _num(feature.get("boards")),
            "is_zt": _truthy(feature.get("is_zt")),
            "amount": _num(feature.get("amount")),
            "seal_amount": _num(reason.get("seal_amount")),
            "first_seal_time": _text(reason.get("first_seal_time")),
            "reg_state": _text(reg.get("reg_state")) or reg_state,
            "is_black_room": _truthy(reg.get("is_black_room")) or is_black_room,
            "trade_forbidden": _truthy(reg.get("trade_forbidden")) or trade_forbidden,
            "source": source,
        }

    rows: list[dict] = []
    streak_map: dict[tuple[str, str], int] = {}
    drive_map: dict[tuple[str, str], float] = {}

    for date in trade_dates:
        day_leader = leader_df[leader_df["date"] == date]
        day_stats = stats_df[stats_df["date"] == date]
        if day_leader.empty and day_stats.empty:
            continue
        day_features = [
            row for (item_date, _), row in feat_by_key.items() if item_date == date
        ]
        if not day_features:
            continue
        day_market_board = market_board.get(date, 0.0)
        zt_rows = [row for row in day_features if _truthy(row.get("is_zt"))]

        candidates: dict[tuple[str, str], dict] = {}

        # 1) 启动期龙头（leader_structure 的 seed）
        for row in day_leader.to_dict("records"):
            theme_id = _text(row.get("theme_id"))
            if not _is_seed_role(_text(row.get("role"))):
                continue
            if _truthy(row.get("is_supplement")) or _truthy(row.get("is_arbitrage")):
                continue
            if _theme_ended(active_ends, theme_id, date):
                continue
            tier = tier_by_key.get((date, theme_id), "")
            # 日线 tier 退潮不等于周期终结：原总龙断板/退潮标签下仍保持锚定，
            # 只有 theme_end_daily 终结或出现更高周期峰值才接替。
            if _theme_zt(date, theme_id) < 3 and tier not in (TIER_MAINLINE, TIER_ROTATION):
                continue
            code = _text(row.get("code"))
            candidates[(theme_id, code)] = _make_candidate(
                date=date,
                theme_id=theme_id,
                code=code,
                role=_text(row.get("role")),
                peak=int(_num(row.get("cycle_peak_boards"))),
                zt_count=int(_num(row.get("cycle_zt_count"))),
                dt_pre=int(_num(row.get("cycle_dt_pre_reg"))),
                appear_date=_text(row.get("appear_date")),
                appear_phase=_text(row.get("appear_phase")),
                cycle_start=_text(row.get("cycle_start_date")),
                cycle_id=_text(row.get("cycle_id")),
                source="seed",
            )

        # 1b) 无 leader_structure 时用周期统计里的启动期龙头兜底
        if not candidates and not day_stats.empty:
            for row in day_stats.to_dict("records"):
                if not _truthy(row.get("is_launch_leader")):
                    continue
                if _truthy(row.get("is_supplement")) or _truthy(row.get("is_arbitrage")):
                    continue
                theme_id = _text(row.get("theme_id"))
                if _theme_ended(active_ends, theme_id, date):
                    continue
                tier = tier_by_key.get((date, theme_id), "")
                if _theme_zt(date, theme_id) < 3 and tier not in (TIER_MAINLINE, TIER_ROTATION):
                    continue
                code = _text(row.get("code"))
                candidates[(theme_id, code)] = _make_candidate(
                    date=date,
                    theme_id=theme_id,
                    code=code,
                    role=ROLE_THEME,
                    peak=int(_num(row.get("cycle_peak_boards"))),
                    zt_count=int(_num(row.get("cycle_zt_count"))),
                    dt_pre=int(_num(row.get("cycle_dt_pre_reg"))),
                    appear_date=_text(row.get("appear_date")),
                    appear_phase=_text(row.get("appear_phase")),
                    cycle_start=_text(row.get("cycle_start_date")),
                    cycle_id=f"{theme_id}@{_text(row.get('cycle_start_date'))}",
                    source="seed",
                )

        # 2) 挑战者：高度严格超过原龙头且当日封板
        for row in day_stats.to_dict("records"):
            if not _truthy(row.get("height_exceeds_incumbent")):
                continue
            if _truthy(row.get("is_supplement")) or _truthy(row.get("is_arbitrage")):
                continue
            theme_id = _text(row.get("theme_id"))
            code = _text(row.get("code"))
            feature = feat_by_key.get((date, code))
            if feature is None or not _truthy(feature.get("is_zt")):
                continue
            if _theme_ended(active_ends, theme_id, date):
                continue
            tier = tier_by_key.get((date, theme_id), "")
            if _theme_zt(date, theme_id) < 3 and tier not in (TIER_MAINLINE, TIER_ROTATION):
                continue
            if (theme_id, code) in candidates:
                continue
            candidates[(theme_id, code)] = _make_candidate(
                date=date,
                theme_id=theme_id,
                code=code,
                role="卡位",
                peak=int(_num(row.get("cycle_peak_boards"))),
                zt_count=int(_num(row.get("cycle_zt_count"))),
                dt_pre=int(_num(row.get("cycle_dt_pre_reg"))),
                appear_date=_text(row.get("appear_date")),
                appear_phase=_text(row.get("appear_phase")),
                cycle_start=_text(row.get("cycle_start_date")),
                cycle_id=f"{theme_id}@{_text(row.get('cycle_start_date'))}",
                source="challenger",
            )

        if not candidates:
            continue

        ordered = sorted(candidates.values(), key=_candidate_order)
        total = ordered[0]
        total_code = _text(total.get("code"))
        total_theme = _text(total.get("theme_id"))
        theme_name = _text(
            strength_by_key.get((date, total_theme), {}).get("theme_name")
        ) or total_theme
        ended = _theme_ended(active_ends, total_theme, date)

        # 五维分数只作为质量分与状态机，不参与总龙排序
        theme_zt = _theme_zt(date, total_theme)
        prev_row = strength_by_key.get((previous_date.get(date, ""), total_theme), {})
        prev_zt_count = _num(prev_row.get("zt_count"))
        divergence = bool(prev_zt_count > 0 and theme_zt <= prev_zt_count * 0.6)
        theme_zt_rows = [
            row for row in zt_rows if _theme_of(date, _text(row.get("code"))) == total_theme
        ]
        pct_values = [_num(row.get("pct_chg")) for row in theme_zt_rows]
        sector_pct_median = float(np.median(pct_values)) if pct_values else 0.0
        ret5_values = [_ret5_frac(date, _text(row.get("code"))) for row in theme_zt_rows]
        sector_ret5 = float(np.median(ret5_values)) if ret5_values else 0.0
        drag_boards = sum(
            1
            for row in role_by_theme.get((date, total_theme), [])
            if _text(row.get("role")) == ROLE_FOLLOWER
        )
        scoring = {
            **feat_by_key.get((date, total_code), {}),
            "open_count": _num(reason_by_key.get((date, total_code), {}).get("open_count")),
        }
        score, parts = score_dragon(
            scoring,
            market_max_board=day_market_board,
            zt_count=theme_zt,
            prev_zt_count=prev_zt_count,
            sector_pct_median=sector_pct_median,
            stock_ret5=_ret5_frac(date, total_code),
            sector_ret5=sector_ret5,
            divergence=divergence,
            persistence=_num(strength_by_key.get((date, total_theme), {}).get("persistence")),
            tier=tier_by_key.get((date, total_theme), ""),
            ended=ended,
            drag_boards=drag_boards,
        )
        key = (total_code, total_theme)
        if _truthy(total.get("is_zt")):
            streak = streak_map.get(key, 0) + 1 if score >= DRAGON_SCORE_STREAK else 0
            streak_map[key] = streak
            previous_drive = drive_map.get(key, 0.0)
            drive_now = _num(parts.get("drive"))
            if ended:
                leader_state = LEADER_STATE_ENDED
            elif _truthy(total.get("trade_forbidden")):
                leader_state = "锚定/监管"
            elif (
                streak >= 3
                and _num(strength_by_key.get((date, total_theme), {}).get("persistence")) >= 5
                and _num(total.get("boards")) >= day_market_board
            ):
                leader_state = LEADER_STATE_ACKNOWLEDGED
            elif streak >= 2 and (drive_now > 0 or previous_drive > 0):
                leader_state = LEADER_STATE_CONFIRMED
            else:
                leader_state = LEADER_STATE_CANDIDATE
            drive_map[key] = drive_now
        elif _truthy(total.get("trade_forbidden")) or _text(total.get("role")) == ROLE_ANCHOR:
            leader_state = "锚定/监管"
        elif ended:
            leader_state = LEADER_STATE_ENDED
        elif int(_num(total.get("cycle_peak_boards"))) >= 2:
            # 断板/炸板不摘帽：周期峰值股票非涨停日仍保持总龙锚定
            leader_state = "锚定"
        else:
            leader_state = LEADER_STATE_CANDIDATE

        # 板块龙：每个未终结、zt_count>=2 或主线/轮动的题材取 seed/挑战者第一名
        sector_by_theme: dict[str, dict] = {}
        for theme_id in sorted({_text(item.get("theme_id")) for item in ordered}):
            if _theme_ended(active_ends, theme_id, date):
                continue
            tier = tier_by_key.get((date, theme_id), "")
            if _theme_zt(date, theme_id) < 2 and tier not in (TIER_MAINLINE, TIER_ROTATION):
                continue
            theme_candidates = [
                item for item in ordered if _text(item.get("theme_id")) == theme_id
            ]
            if theme_candidates:
                sector_by_theme[theme_id] = theme_candidates[0]

        sector_themes = sorted(
            sector_by_theme,
            key=lambda theme_id: (
                -_theme_zt(date, theme_id),
                -_theme_max_board(date, theme_id),
                theme_id,
            ),
        )[:max_focus]

        # 补涨龙：每个题材把 role=补涨龙 的股票单独写出
        catchup_by_theme: dict[str, dict] = {}
        for row in day_leader.to_dict("records"):
            if _text(row.get("role")) != ROLE_SUPPLEMENT:
                continue
            theme_id = _text(row.get("theme_id"))
            if _theme_ended(active_ends, theme_id, date):
                continue
            catchup_by_theme.setdefault(theme_id, row)

        def _relation(theme_id: str) -> str:
            catchup = catchup_by_theme.get(theme_id, {})
            followers = [
                _text(row.get("code"))
                for row in role_by_theme.get((date, theme_id), [])
                if _text(row.get("role")) == ROLE_FOLLOWER
            ][:5]
            sector = sector_by_theme.get(theme_id, {})
            return json.dumps(
                {
                    "total": total_code,
                    "sector": _text(sector.get("code")),
                    "catchup": _text(catchup.get("code")),
                    "followers": followers,
                },
                ensure_ascii=False,
            )

        rows.append(
            _dragon_row(
                date=date,
                code=total_code,
                name=_text(total.get("name")),
                theme_id=total_theme,
                theme_name=theme_name,
                role=_text(total.get("role")),
                dragon_type=DRAGON_TOTAL,
                boards=_num(total.get("boards")),
                seal_amount=_num(total.get("seal_amount")),
                first_seal_time=_text(total.get("first_seal_time")),
                cycle_id=_text(total.get("cycle_id")),
                cycle_start_date=_text(total.get("cycle_start_date")),
                relation_json=_relation(total_theme),
                score=score,
                leader_state=leader_state,
                score_json=json.dumps(parts, ensure_ascii=False),
                appear_date=_text(total.get("appear_date")),
                appear_phase=_text(total.get("appear_phase")),
                cycle_peak_boards=int(_num(total.get("cycle_peak_boards"))),
                cycle_zt_count=int(_num(total.get("cycle_zt_count"))),
                cycle_dt_pre_reg=int(_num(total.get("cycle_dt_pre_reg"))),
                reg_state=_text(total.get("reg_state")),
                is_black_room=_truthy(total.get("is_black_room")),
                trade_forbidden=_truthy(total.get("trade_forbidden")),
            )
        )

        focus_codes = {total_code}
        for theme_id in sector_themes:
            item = sector_by_theme[theme_id]
            code = _text(item.get("code"))
            if code in focus_codes:
                continue
            focus_codes.add(code)
            rows.append(
                _dragon_row(
                    date=date,
                    code=code,
                    name=_text(item.get("name")),
                    theme_id=theme_id,
                    theme_name=_text(
                        strength_by_key.get((date, theme_id), {}).get("theme_name")
                    ) or theme_id,
                    role=_text(item.get("role")),
                    dragon_type=DRAGON_SECTOR,
                    boards=_num(item.get("boards")),
                    seal_amount=_num(item.get("seal_amount")),
                    first_seal_time=_text(item.get("first_seal_time")),
                    cycle_id=_text(item.get("cycle_id")),
                    cycle_start_date=_text(item.get("cycle_start_date")),
                    relation_json=_relation(theme_id),
                    appear_date=_text(item.get("appear_date")),
                    appear_phase=_text(item.get("appear_phase")),
                    cycle_peak_boards=int(_num(item.get("cycle_peak_boards"))),
                    cycle_zt_count=int(_num(item.get("cycle_zt_count"))),
                    cycle_dt_pre_reg=int(_num(item.get("cycle_dt_pre_reg"))),
                    reg_state=_text(item.get("reg_state")),
                    is_black_room=_truthy(item.get("is_black_room")),
                    trade_forbidden=_truthy(item.get("trade_forbidden")),
                )
            )

        for theme_id, row in catchup_by_theme.items():
            code = _text(row.get("code"))
            if code in focus_codes:
                continue
            focus_codes.add(code)
            feature = feat_by_key.get((date, code), {})
            rows.append(
                _dragon_row(
                    date=date,
                    code=code,
                    name=_text(row.get("name")) or _text(feature.get("name")),
                    theme_id=theme_id,
                    theme_name=_text(
                        strength_by_key.get((date, theme_id), {}).get("theme_name")
                    ) or theme_id,
                    role=ROLE_SUPPLEMENT,
                    dragon_type=DRAGON_CATCHUP,
                    boards=_num(feature.get("boards")),
                    seal_amount=_num(
                        reason_by_key.get((date, code), {}).get("seal_amount")
                    ),
                    first_seal_time=_text(
                        reason_by_key.get((date, code), {}).get("first_seal_time")
                    ),
                    cycle_id=_text(row.get("cycle_id")),
                    cycle_start_date=_text(row.get("cycle_start_date")),
                    relation_json=_relation(theme_id),
                    appear_date=_text(row.get("appear_date")),
                    appear_phase=_text(row.get("appear_phase")),
                    cycle_peak_boards=int(_num(row.get("cycle_peak_boards"))),
                    cycle_zt_count=int(_num(row.get("cycle_zt_count"))),
                    cycle_dt_pre_reg=int(_num(row.get("cycle_dt_pre_reg"))),
                    reg_state=_text(row.get("reg_state")),
                    is_black_room=_truthy(row.get("is_black_room")),
                    trade_forbidden=_truthy(row.get("trade_forbidden")),
                )
            )

    if not rows:
        return _empty(DRAGON_COLS)
    return pd.DataFrame(rows, columns=DRAGON_COLS).reset_index(drop=True)


def select_dragons(
    roles: pd.DataFrame | None,
    strength: pd.DataFrame | None,
    features: pd.DataFrame | None,
    mainline: pd.DataFrame | None,
    max_focus: int = 3,
    history: pd.DataFrame | None = None,
    reasons: pd.DataFrame | None = None,
    theme_ends: pd.DataFrame | None = None,
    leader_structure: pd.DataFrame | None = None,
    cycle_stats: pd.DataFrame | None = None,
    regulation: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """输出市场总龙 + 板块龙 + 补涨龙。

    新口径：总龙只能来自 ``leader_structure`` 的启动期龙头，或高度严格超过原龙头
    且当日封板的挑战者；总龙断板不摘帽，监管只加锚定标记，每日唯一。未传龙头
    结构/周期统计时退回旧四要素口径，保证历史调用兼容。
    """
    leader_df = _normalize_leaders(leader_structure)
    stats_df = _normalize_dragon_stats(cycle_stats)
    if leader_df.empty and stats_df.empty:
        return _select_dragons_legacy(
            roles,
            strength,
            features,
            mainline,
            max_focus=max_focus,
            history=history,
            reasons=reasons,
            theme_ends=theme_ends,
        )
    return _select_dragons_structured(
        roles,
        strength,
        features,
        mainline,
        max_focus,
        history,
        reasons,
        theme_ends,
        leader_df,
        stats_df,
        regulation,
    )


# ---------------------------------------------------------------------------
# DB 入口
# ---------------------------------------------------------------------------
def _load_start(db, start_iso: str, warmup_days: int) -> str:
    """向前多读 warmup 个交易日；日历不足时退回特征/强度表。"""
    if warmup_days <= 0:
        return start_iso
    for sql in (
        "SELECT DISTINCT date FROM trade_calendar WHERE date < ? ORDER BY date DESC LIMIT ?",
        "SELECT DISTINCT date FROM stock_daily_features WHERE date < ? ORDER BY date DESC LIMIT ?",
        "SELECT DISTINCT date FROM theme_strength_daily WHERE date < ? ORDER BY date DESC LIMIT ?",
    ):
        try:
            frame = db.query(sql, (start_iso, warmup_days))
            if frame is not None and not frame.empty:
                return min(str(value)[:10] for value in frame["date"].tolist())
        except Exception as exc:  # noqa: BLE001 - 辅助表缺失时退化
            log.warning("读取角色 warmup 日期失败: %s", exc)
    return start_iso


def _query(db, sql: str, params: tuple) -> pd.DataFrame:
    try:
        frame = db.query(sql, params)
        return pd.DataFrame() if frame is None else frame
    except Exception as exc:  # noqa: BLE001 - 空表/缺表时返回空结果
        log.warning("读取角色输入失败: %s", exc)
        return pd.DataFrame()


def _crop(frame: pd.DataFrame, start_iso: str, end_iso: str) -> pd.DataFrame:
    if frame is None or frame.empty or "date" not in frame.columns:
        return frame
    dates = frame["date"].astype(str).str[:10]
    return frame[(dates >= start_iso) & (dates <= end_iso)].reset_index(drop=True)


def _records(frame: pd.DataFrame | None) -> list[dict]:
    if frame is None or frame.empty:
        return []
    out: list[dict] = []
    for rec in frame.to_dict("records"):
        item: dict[str, Any] = {}
        for key, value in rec.items():
            if isinstance(value, (bool, np.bool_)):
                item[key] = bool(value)
            elif isinstance(value, (int, np.integer)):
                item[key] = int(value)
            elif isinstance(value, (float, np.floating)):
                item[key] = None if pd.isna(value) else float(value)
            else:
                item[key] = None if value is None else value
        out.append(item)
    return out


def _merge_cycle_stats(roles: pd.DataFrame, stats: pd.DataFrame | None) -> pd.DataFrame:
    """把周期统计并入角色行；stats 为空时整列走默认值。"""
    base = roles.drop(columns=[col for col in ROLE_CYCLE_COLS if col in roles.columns])
    if stats is not None and not stats.empty:
        base = base.merge(
            stats[["date", "theme_id", "code", *ROLE_CYCLE_COLS]],
            on=["date", "theme_id", "code"],
            how="left",
            sort=False,
        )
    return _finalize_cycle_cols(base)


def _seed_map_from_stats(stats: pd.DataFrame | None) -> dict[tuple[str, str], str]:
    """从基础角色算出的周期统计中提取每个周期「窗口冻结后」的 seed。

    启动窗口内 seed 可能逐日变化，必须取该周期最后一个交易日的 incumbent，
    不能用 setdefault 取到窗口首日的临时 seed（如机器人 10-16 的 000678）。
    """
    out: dict[tuple[str, str], str] = {}
    if stats is None or stats.empty:
        return out
    latest: dict[tuple[str, str], tuple[str, str]] = {}
    for row in stats.to_dict("records"):
        code = _text(row.get("incumbent_code"))
        theme_id = _text(row.get("theme_id"))
        start = _date_text(row.get("theme_launch_date"))
        date = _date_text(row.get("date"))
        if not (code and theme_id and start):
            continue
        key = (theme_id, start)
        if key not in latest or date >= latest[key][0]:
            latest[key] = (date, code)
    for key, (_, code) in latest.items():
        out[key] = code
    return out


def _leader_candidate_universe(
    roles_all: pd.DataFrame,
    membership: pd.DataFrame | None,
    features: pd.DataFrame | None,
    start_iso: str,
    end_iso: str,
) -> pd.DataFrame:
    """补出扩展成员的占位角色行，供周期统计覆盖容量核心（不写回角色表）。

    只补「当日涨停/≥2 板」或「周期内至少 2 次涨停」的成员：后者用于识别
    不涨停但走趋势的容量核心（如福莱新材）。写入角色表的仍只有最终龙头行。
    """
    if roles_all is None or roles_all.empty:
        return roles_all
    mem = _normalize_membership(membership)
    feat = _normalize_features(features)
    if mem.empty or feat.empty:
        return roles_all
    mem = mem[(mem["date"] >= start_iso) & (mem["date"] <= end_iso)]
    if mem.empty:
        return roles_all

    feat_by_key = {
        (str(row["date"]), str(row["code"])): row for row in feat.to_dict("records")
    }
    zt_dates: dict[str, list[str]] = {}
    for row in feat.to_dict("records"):
        if _truthy(row.get("is_zt")):
            zt_dates.setdefault(str(row["code"]), []).append(str(row["date"]))
    for dates in zt_dates.values():
        dates.sort()

    cycle_by_key: dict[tuple[str, str], str] = {}
    starts_by_theme: dict[str, set[str]] = {}
    base_keys: set[tuple[str, str, str]] = set()
    for row in roles_all.to_dict("records"):
        date = _date_text(row.get("date"))
        theme_id = _text(row.get("theme_id"))
        code = _norm_code(row.get("code"))
        cycle_start = _date_text(row.get("cycle_start_date"))
        base_keys.add((date, theme_id, code))
        if not theme_id:
            continue
        if cycle_start:
            cycle_by_key.setdefault((date, theme_id), cycle_start)
            starts_by_theme.setdefault(theme_id, set()).add(cycle_start)

    starts_sorted = {theme_id: sorted(values) for theme_id, values in starts_by_theme.items()}

    def _cycle_start(date: str, theme_id: str) -> str:
        start = cycle_by_key.get((date, theme_id))
        if start:
            return start
        starts = starts_sorted.get(theme_id, [])
        prior = [value for value in starts if value <= date]
        if prior:
            return prior[-1]
        return starts[-1] if starts else date

    rows: list[dict] = []
    for row in mem.to_dict("records"):
        date = _date_text(row.get("date"))
        theme_id = _text(row.get("theme_id"))
        code = _norm_code(row.get("code"))
        if not date or not theme_id or not code or (date, theme_id, code) in base_keys:
            continue
        start = _cycle_start(date, theme_id)
        feature = feat_by_key.get((date, code))
        hot = feature is not None and (
            _truthy(feature.get("is_zt")) or _num(feature.get("boards")) >= 2
        )
        if not hot:
            dates = zt_dates.get(code, [])
            zt_in_cycle = (
                bisect.bisect_right(dates, date) - bisect.bisect_left(dates, start)
            )
            if zt_in_cycle < 2:
                continue
        rows.append(
            {
                "date": date,
                "theme_id": theme_id,
                "code": code,
                "name": _text(feature.get("name")) if feature else "",
                "role": "",
                "role_rank": 99,
                "proxy": True,
                "metrics_json": "",
                "cycle_id": f"{theme_id}@{start}",
                "cycle_start_date": start,
                "role_event": "领导候选",
            }
        )
    if not rows:
        return roles_all
    proxy = pd.DataFrame(rows, columns=ROLE_BASE_COLS)
    return _finalize_cycle_cols(pd.concat([roles_all, proxy], ignore_index=True))


def _merge_leader_roles(
    roles: pd.DataFrame,
    leader: pd.DataFrame | None,
    stats: pd.DataFrame | None,
) -> pd.DataFrame:
    """把龙头结构行覆盖进角色表：同 date/theme/code 覆盖 role/role_rank/证据。"""
    if leader is None or leader.empty:
        return roles
    keys = leader[
        [
            "date", "theme_id", "code", "name", "role", "role_rank",
            "evidence_json", "cycle_id", "cycle_start_date",
        ]
    ].copy()
    keys = keys.rename(columns={"evidence_json": "metrics_json"})
    keys["proxy"] = False
    keys["role_event"] = "龙头结构"
    if stats is not None and not stats.empty:
        keys = keys.merge(
            stats[["date", "theme_id", "code", *ROLE_CYCLE_COLS]],
            on=["date", "theme_id", "code"],
            how="left",
            sort=False,
        )
    base = roles.copy()
    base["_key"] = (
        base["date"].astype(str) + "|" + base["theme_id"].astype(str) + "|"
        + base["code"].astype(str)
    )
    keys["_key"] = (
        keys["date"].astype(str) + "|" + keys["theme_id"].astype(str) + "|"
        + keys["code"].astype(str)
    )
    keep = base[~base["_key"].isin(set(keys["_key"]))].drop(columns="_key")
    new_rows = keys.drop(columns="_key")
    for col in ROLE_BASE_COLS:
        if col not in new_rows.columns:
            new_rows[col] = None
    combined = pd.concat([keep, new_rows], ignore_index=True)
    return _finalize_cycle_cols(combined)


def _update_strength_leaders(
    db,
    leader: pd.DataFrame | None,
    start_iso: str,
    end_iso: str,
) -> int:
    """把 leader_mode 与周期总龙写回 ``theme_strength_daily``。"""
    if leader is None or leader.empty:
        return 0
    leaders = leader.copy()
    leaders["date"] = leaders["date"].astype(str).str[:10]
    summary: list[dict] = []
    for (date, theme_id), group in leaders.groupby(["date", "theme_id"], sort=False):
        seed = group[group["role"].map(_text).isin(SEED_ROLES)]
        if seed.empty:
            continue
        seed = seed.sort_values("role_rank", kind="stable").iloc[0]
        mode = next((_text(value) for value in group["leader_mode"] if _text(value)), "")
        summary.append(
            {
                "date": str(date),
                "theme_id": str(theme_id),
                "leader_mode": mode or LEADER_MODE_NONE,
                "cycle_leader_code": _norm_code(seed.get("code")),
                "cycle_leader_name": _text(seed.get("name")),
                "cycle_leader_peak_boards": int(_num(seed.get("cycle_peak_boards"))),
                "leader_reg_state": _text(seed.get("reg_state")),
                "anchor_health": _text(seed.get("anchor_health")),
            }
        )
    if not summary:
        return 0
    rows = _query(
        db,
        "SELECT * FROM theme_strength_daily WHERE date BETWEEN ? AND ?",
        (start_iso, end_iso),
    )
    if rows.empty:
        return 0
    rows = rows.copy()
    rows["date"] = rows["date"].astype(str).str[:10]
    rows["theme_id"] = rows["theme_id"].astype(str)
    summary_df = pd.DataFrame(summary)
    for col in summary_df.columns:
        if col not in ("date", "theme_id") and col in rows.columns:
            rows = rows.drop(columns=col)
    updated = rows.merge(summary_df, on=["date", "theme_id"], how="inner")
    if updated.empty:
        return 0
    return db.upsert("theme_strength_daily", updated, list(updated.columns))


def rebuild_theme_roles(
    db,
    start: str,
    end: str,
    warmup_days: int = 10,
) -> dict[str, Any]:
    """读取 v2 题材与涨停原因，重建角色并幂等写入 ``theme_role_daily``。"""
    start_iso = to_date(start).isoformat()
    end_iso = to_date(end).isoformat()
    if start_iso > end_iso:
        start_iso, end_iso = end_iso, start_iso
    load_start = _load_start(db, start_iso, max(int(warmup_days), CYCLE_WARMUP_DAYS))

    features = _query(
        db,
        "SELECT date, code, name, close, open, high, low, amount, pct_chg, boards, "
        "is_zt, is_dt, is_broken, turnover "
        "FROM stock_daily_features WHERE date BETWEEN ? AND ?",
        (load_start, end_iso),
    )
    db.execute("DELETE FROM theme_role_daily WHERE date BETWEEN ? AND ?", (start_iso, end_iso))
    if features.empty:
        log.info("%s ~ %s 角色重建：特征表为空，跳过写入", start_iso, end_iso)
        return {"roles": 0, "dates": 0, "dragons": []}

    reasons = _query(
        db,
        "SELECT date, code, seal_amount, first_seal_time, open_count, float_market_cap "
        "FROM stock_limit_reason WHERE date BETWEEN ? AND ?",
        (load_start, end_iso),
    )
    membership = _query(
        db,
        "SELECT date, code, theme_id, theme_name, membership_type, confirmed "
        "FROM theme_membership_daily WHERE date BETWEEN ? AND ?",
        (load_start, end_iso),
    )
    strength = _query(
        db,
        "SELECT date, theme_id, theme_name, leader_code, leader_boards, zt_count, max_board, "
        "persistence, leader_seal, leader_broken, confidence "
        "FROM theme_strength_daily WHERE date BETWEEN ? AND ?",
        (load_start, end_iso),
    )
    mainline = _query(
        db,
        "SELECT date, theme_id, tier FROM theme_mainline_daily WHERE date BETWEEN ? AND ?",
        (load_start, end_iso),
    )
    theme_ends = _query(
        db,
        "SELECT date, theme_id, end_date, exit_only_until FROM theme_end_daily "
        "WHERE date BETWEEN ? AND ?",
        (load_start, end_iso),
    )
    # Task 1 新表；不存在或为空时退化为无监管状态
    regulation = _query(
        db,
        "SELECT date, code, reg_state, is_severe, is_black_room, trade_forbidden, "
        "black_room_until, anchor_health "
        "FROM stock_regulation_daily WHERE date BETWEEN ? AND ?",
        (load_start, end_iso),
    )

    roles_all = assign_roles(features, membership, reasons, strength, mainline)
    # 先用基础角色确定每个周期的 seed，再用扩展成员 universe 计算完整周期统计，
    # 避免扩展成员在启动窗口内抢 seed（如京城股份 vs 大业股份）。
    seed_stats = compute_cycle_stats(
        features,
        roles_all,
        strength=strength,
        regulation=regulation,
        theme_ends=theme_ends,
    )
    seed_map = _seed_map_from_stats(seed_stats)
    universe = _leader_candidate_universe(
        roles_all, membership, features, start_iso, end_iso
    )
    cycle_stats = compute_cycle_stats(
        features,
        universe,
        strength=strength,
        regulation=regulation,
        theme_ends=theme_ends,
        seed_map=seed_map,
    )
    roles_all = _merge_cycle_stats(roles_all, cycle_stats)
    leader = classify_leader_structure(
        roles_all,
        features,
        membership,
        strength,
        mainline,
        cycle_stats,
        reasons,
        regulation=regulation,
        theme_ends=theme_ends,
    )
    roles_all = _merge_leader_roles(roles_all, leader, cycle_stats)
    roles = _crop(roles_all, start_iso, end_iso)
    leader_crop = _crop(leader, start_iso, end_iso) if not leader.empty else leader
    dragons = select_dragons(
        roles,
        _crop(strength, start_iso, end_iso),
        _crop(features, start_iso, end_iso),
        _crop(mainline, start_iso, end_iso),
        history=features,
        reasons=reasons,
        theme_ends=theme_ends,
        leader_structure=leader_crop,
        cycle_stats=_crop(cycle_stats, start_iso, end_iso),
        regulation=regulation,
    )

    written = db.upsert("theme_role_daily", roles, ROLE_COLS) if not roles.empty else 0
    db.execute("DELETE FROM theme_dragon_daily WHERE date BETWEEN ? AND ?", (start_iso, end_iso))
    written_dragons = 0
    if not dragons.empty:
        written_dragons = db.upsert("theme_dragon_daily", dragons, DRAGON_COLS)
    # 龙头结构证据回写题材强度：leader_mode/周期总龙/监管状态/锚定健康度
    _update_strength_leaders(db, leader_crop, start_iso, end_iso)
    dates = int(roles["date"].nunique()) if not roles.empty else 0
    log.info(
        "%s ~ %s 角色重建：%d 行，%d 个交易日，总龙/板块龙/补涨龙 %d 只",
        start_iso, end_iso, written, dates, written_dragons,
    )
    return {"roles": written, "dates": dates, "dragons": _records(dragons)}
