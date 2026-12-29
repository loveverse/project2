"""多标签个股定位引擎。

口径（对齐 ``align-taoguba-dragon-identity`` spec）：
- 每个 ``date × theme × code`` 可以同时拥有多个定位标签，``primary_identity``
  按优先级取最高者用于排序；
- 全部判定只使用 T 日及以前数据：卡位在 D+1 确认，标签只写在 D+1 那天，
  D 行不写；穿越龙的旧题材退潮/终结窗口截止到当日；
- 先于、卡位、穿越龙、伴生、跟风补充都依赖交易日均线定位，未传 ``calendar``
  时用所有输入日期去重升序兜底。

纯函数 ``assign_identities`` 不读写库；``rebuild_stock_identity`` 负责向前多读
warmup 交易日并幂等写入 ``stock_identity_daily``。
"""

from __future__ import annotations

import json
from typing import Any

import numpy as np
import pandas as pd

from qd.features.ladder import first_seal_minutes
from qd.features.mainline import TIER_RETREAT
from qd.features.theme_roles import (
    ROLE_ANCHOR,
    ROLE_CATCHUP,
    ROLE_EMOTION,
    ROLE_FOLLOWER,
    ROLE_FRONT,
    ROLE_MID,
    ROLE_PIONEER,
    ROLE_SUPPLEMENT,
    ROLE_THEME,
    ROLE_THEME_EMOTION,
    ROLE_TREND,
    _date_text,
    _empty,
    _norm_code,
    _normalize_mainline,
    _normalize_roles,
    _normalize_strength,
    _num,
    _parse_metrics,
    _text,
    _truthy,
)
from qd.logging import get_logger
from qd.utils.calendar import to_date

log = get_logger("features.stock_identity")

IDENTITY_TOTAL = "总龙"
IDENTITY_THEME = "题材龙"
IDENTITY_SECTOR = "板块龙"
IDENTITY_EMOTION = "情绪龙"
IDENTITY_TREND = "趋势龙"
IDENTITY_SUPPLEMENT = "补涨龙"
IDENTITY_CROSS = "穿越龙"
IDENTITY_EARLY = "先于"
IDENTITY_CARD = "卡位"
IDENTITY_PIONEER = "情绪先锋"
IDENTITY_FRONT = "前排"
IDENTITY_MID = "中军"
IDENTITY_CATCHUP = "补涨"
IDENTITY_FOLLOWER = "跟风"
IDENTITY_COMPANION = "伴生"
IDENTITY_ANOMALY = "绕异动"

IDENTITY_PRIORITY = {
    IDENTITY_TOTAL: 1,
    IDENTITY_THEME: 2,
    IDENTITY_SECTOR: 3,
    IDENTITY_EMOTION: 4,
    IDENTITY_TREND: 5,
    IDENTITY_SUPPLEMENT: 6,
    IDENTITY_CROSS: 7,
    IDENTITY_EARLY: 8,
    IDENTITY_CARD: 9,
    IDENTITY_PIONEER: 10,
    IDENTITY_FRONT: 11,
    IDENTITY_MID: 12,
    IDENTITY_CATCHUP: 13,
    IDENTITY_FOLLOWER: 14,
    IDENTITY_COMPANION: 15,
    IDENTITY_ANOMALY: 16,
}

# 角色 → 定位：题材龙/情绪龙复合角色同时给两个标签；锚定/监管不占主定位
ROLE_IDENTITY_MAP = {
    ROLE_THEME: (IDENTITY_THEME,),
    ROLE_EMOTION: (IDENTITY_EMOTION,),
    ROLE_THEME_EMOTION: (IDENTITY_THEME, IDENTITY_EMOTION),
    ROLE_TREND: (IDENTITY_TREND,),
    ROLE_SUPPLEMENT: (IDENTITY_SUPPLEMENT,),
    ROLE_PIONEER: (IDENTITY_PIONEER,),
    ROLE_FRONT: (IDENTITY_FRONT,),
    ROLE_MID: (IDENTITY_MID,),
    ROLE_CATCHUP: (IDENTITY_CATCHUP,),
    ROLE_FOLLOWER: (IDENTITY_FOLLOWER,),
}

IDENTITY_COLS = [
    "date", "theme_id", "theme_name", "code", "name",
    "identities", "primary_identity",
    "is_early", "is_cross", "is_anomaly_ok",
    "leader_state", "confidence", "evidence_json",
    "cycle_peak_boards", "cycle_zt_count", "cycle_dt_count", "cycle_dt_pre_reg",
    "is_arbitrage", "appear_date", "appear_phase", "is_supplement",
    "is_launch_leader", "leader_divergence_date",
    "reg_state", "is_black_room", "black_room_until", "trade_forbidden", "anchor_health",
    "next_zt_severe", "next_zt_reason",
]

_ROLE_BASE_COLS = [
    "date", "theme_id", "code", "name", "role", "role_rank", "proxy", "metrics_json",
    "cycle_id", "cycle_start_date", "role_event",
]
_ROLE_CYCLE_COLS = [
    "theme_launch_date", "appear_date", "appear_lag", "appear_phase",
    "leader_divergence_date", "is_launch_leader", "is_supplement",
    "height_exceeds_incumbent", "cycle_peak_boards", "cycle_zt_count",
    "cycle_dt_count", "cycle_dt_pre_reg", "cycle_first_zt_date",
    "cycle_max_drawdown", "is_arbitrage", "incumbent_code", "incumbent_peak_boards",
]
_REGULATION_COLS = [
    "date", "code", "reg_state", "is_black_room", "black_room_until",
    "trade_forbidden", "anchor_health", "next_zt_severe", "next_zt_reason",
]
_REGULATION_LEGACY_COLS = [
    "date", "code", "reg_state", "is_black_room", "black_room_until",
    "trade_forbidden", "anchor_health",
]

EARLY_MAX_LEAD = 3
EARLY_MIN_HISTORY = 60
EARLY_MIN_PCT = 5.0
CARD_MAX_MINUTES = 600.0  # 10:00
CROSS_MIN_ZT = 3
CROSS_WINDOW = 2
DRAGON_LEADER_ROLES = (IDENTITY_TOTAL, IDENTITY_SECTOR)

_FEATURE_COLS = [
    "date", "code", "name", "close", "high", "low", "pct_chg", "amount",
    "boards", "is_zt", "is_broken", "is_one_word", "turnover",
]
_DRAGON_COLS = [
    "date", "theme_id", "theme_name", "dragon_type", "code", "name", "role",
    "boards", "first_seal_time", "leader_state",
]
_LIFECYCLE_COLS = ["date", "code", "theme_id", "state", "anomaly_headroom"]
_END_COLS = ["date", "theme_id", "theme_name", "end_date", "end_reason", "exit_only_until"]


# ---------------------------------------------------------------------------
# 字段清洗
# ---------------------------------------------------------------------------
def _num_or_nan(value) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return np.nan
    return np.nan if np.isnan(number) else number


def _is_st(name: str) -> bool:
    text = (name or "").upper()
    return "ST" in text


def _minutes(value) -> float | None:
    return first_seal_minutes(value)


def _minutes_key(rec: dict) -> float:
    value = _minutes(rec.get("first_seal"))
    return np.inf if value is None else value


# ---------------------------------------------------------------------------
# 输入标准化
# ---------------------------------------------------------------------------
def _normalize_features(features: pd.DataFrame | None) -> pd.DataFrame:
    if features is None or features.empty or not {"date", "code"}.issubset(features.columns):
        return _empty(_FEATURE_COLS)
    df = features.copy()
    for col, default in (
        ("name", ""), ("close", np.nan), ("high", np.nan), ("low", np.nan),
        ("pct_chg", 0.0), ("amount", 0.0), ("boards", 0.0), ("turnover", 0.0),
        ("is_zt", False), ("is_broken", False), ("is_one_word", False),
    ):
        if col not in df.columns:
            df[col] = default
    df["date"] = df["date"].map(_date_text)
    df["code"] = df["code"].map(_norm_code)
    df["name"] = df["name"].map(_text)
    for col in ("close", "high", "low", "pct_chg", "amount", "boards", "turnover"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    for col in ("is_zt", "is_broken", "is_one_word"):
        df[col] = df[col].map(_truthy)
    df = df[df["date"].ne("") & df["code"].ne("")]
    return df.drop_duplicates(["date", "code"], keep="last").reset_index(drop=True)[_FEATURE_COLS]


def _normalize_dragons(dragons: pd.DataFrame | None) -> pd.DataFrame:
    if dragons is None or dragons.empty or not {"date", "theme_id", "code"}.issubset(dragons.columns):
        return _empty(_DRAGON_COLS)
    df = dragons.copy()
    for col, default in (
        ("theme_name", ""), ("dragon_type", ""), ("name", ""), ("role", ""),
        ("boards", 0.0), ("first_seal_time", ""), ("leader_state", ""),
    ):
        if col not in df.columns:
            df[col] = default
    df["date"] = df["date"].map(_date_text)
    df["theme_id"] = df["theme_id"].map(_text)
    df["theme_name"] = df["theme_name"].map(_text)
    df["dragon_type"] = df["dragon_type"].map(_text)
    df["code"] = df["code"].map(_norm_code)
    df["name"] = df["name"].map(_text)
    df["role"] = df["role"].map(_text)
    df["first_seal_time"] = df["first_seal_time"].map(_text)
    df["leader_state"] = df["leader_state"].map(_text)
    df["boards"] = pd.to_numeric(df["boards"], errors="coerce").fillna(0.0)
    df = df[df["date"].ne("") & df["theme_id"].ne("") & df["code"].ne("")]
    return df.drop_duplicates(
        ["date", "theme_id", "dragon_type", "code"], keep="last"
    ).reset_index(drop=True)[_DRAGON_COLS]


def _normalize_lifecycle(lifecycle: pd.DataFrame | None) -> pd.DataFrame:
    if lifecycle is None or lifecycle.empty or not {"date", "code"}.issubset(lifecycle.columns):
        return _empty(_LIFECYCLE_COLS)
    df = lifecycle.copy()
    for col, default in (("theme_id", ""), ("state", ""), ("anomaly_headroom", np.nan)):
        if col not in df.columns:
            df[col] = default
    df["date"] = df["date"].map(_date_text)
    df["code"] = df["code"].map(_norm_code)
    df["theme_id"] = df["theme_id"].map(_text)
    df["state"] = df["state"].map(_text)
    df["anomaly_headroom"] = pd.to_numeric(df["anomaly_headroom"], errors="coerce")
    df = df[df["date"].ne("") & df["code"].ne("")]
    return df.drop_duplicates(["date", "code", "theme_id"], keep="last").reset_index(drop=True)[
        _LIFECYCLE_COLS
    ]


def _normalize_ends(ends: pd.DataFrame | None) -> pd.DataFrame:
    if ends is None or ends.empty or "theme_id" not in ends.columns:
        return _empty(_END_COLS)
    df = ends.copy()
    for col, default in (
        ("date", ""), ("theme_name", ""), ("end_date", ""), ("end_reason", ""),
        ("exit_only_until", ""),
    ):
        if col not in df.columns:
            df[col] = default
    df["date"] = df["date"].map(_date_text)
    df["theme_id"] = df["theme_id"].map(_text)
    df["theme_name"] = df["theme_name"].map(_text)
    df["end_date"] = df["end_date"].map(_date_text)
    df["end_reason"] = df["end_reason"].map(_text)
    df["exit_only_until"] = df["exit_only_until"].map(_date_text)
    df["end_date"] = df.apply(
        lambda row: row["end_date"] or row["date"] or "", axis=1
    )
    df = df[df["theme_id"].ne("")]
    return df.drop_duplicates(["theme_id", "end_date"], keep="last").reset_index(drop=True)[
        _END_COLS
    ]


def _calendar_list(calendar, frames: list[pd.DataFrame]) -> list[str]:
    if calendar is not None and len(calendar) > 0:
        dates = {_date_text(item) for item in calendar}
        return sorted(date for date in dates if date)
    dates: set[str] = set()
    for frame in frames:
        if frame is not None and not frame.empty and "date" in frame.columns:
            dates.update(_date_text(value) for value in frame["date"].tolist())
    dates.discard("")
    return sorted(dates)


def _cycle_key(rec: dict, theme_start: str) -> tuple[str, str, str]:
    cycle = rec.get("cycle_id") or (
        f"{rec['theme_id']}@{theme_start}" if theme_start else rec["theme_id"]
    )
    return (rec["theme_id"], rec["code"], cycle)


def _is_leader_role(role: str) -> bool:
    text = role or ""
    return any(key in text for key in DRAGON_LEADER_ROLES) or IDENTITY_FRONT in text


def _seal_ratio(rec: dict) -> float:
    cap = _num(rec.get("float_market_cap"))
    if cap <= 0:
        return 0.0
    return _num(rec.get("seal_amount")) / cap


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def assign_identities(
    features: pd.DataFrame | None,
    roles: pd.DataFrame | None,
    strength: pd.DataFrame | None,
    mainline: pd.DataFrame | None,
    dragons: pd.DataFrame | None,
    lifecycle: pd.DataFrame | None,
    ends: pd.DataFrame | None = None,
    calendar=None,
) -> pd.DataFrame:
    """按 ``date × theme × code`` 输出可并存的多定位标签集合。"""
    feat = _normalize_features(features)
    role_df = _normalize_roles(roles)
    if feat.empty or role_df.empty:
        return _empty(IDENTITY_COLS)

    strength_df = _normalize_strength(strength)
    mainline_df = _normalize_mainline(mainline)
    dragon_df = _normalize_dragons(dragons)
    life_df = _normalize_lifecycle(lifecycle)
    end_df = _normalize_ends(ends)

    dates = _calendar_list(
        calendar, [feat, role_df, strength_df, mainline_df, dragon_df, life_df, end_df]
    )
    if not dates:
        return _empty(IDENTITY_COLS)
    position = {date: index for index, date in enumerate(dates)}

    feat_by_key = {
        (row["date"], row["code"]): row for row in feat.to_dict("records")
    }
    strength_by_key = {
        (row["date"], row["theme_id"]): row for row in strength_df.to_dict("records")
    }
    life_by_key: dict[tuple[str, str, str], dict] = {}
    life_by_code: dict[tuple[str, str], dict] = {}
    for row in life_df.to_dict("records"):
        life_by_key[(row["date"], row["code"], row["theme_id"])] = row
        life_by_code.setdefault((row["date"], row["code"]), row)
    end_by_theme: dict[str, list[dict]] = {}
    for row in end_df.to_dict("records"):
        end_by_theme.setdefault(row["theme_id"], []).append(row)
    tier_by_key = {
        (row["date"], row["theme_id"]): row["tier"]
        for row in mainline_df.to_dict("records")
    }

    # 角色行 + 特征行组成 universe；无特征的跳过
    universe: list[dict] = []
    seen: set[tuple[str, str, str]] = set()
    for row in role_df.to_dict("records"):
        key = (row["date"], row["theme_id"], row["code"])
        if key in seen:
            continue
        feature = feat_by_key.get((row["date"], row["code"]))
        if feature is None:
            continue
        seen.add(key)
        metrics = _parse_metrics(row.get("metrics_json"))
        boards = _num(feature.get("boards"), _num(metrics.get("boards")))
        universe.append(
            {
                "date": row["date"],
                "theme_id": row["theme_id"],
                "code": row["code"],
                "name": _text(row.get("name")) or _text(feature.get("name")),
                "role": _text(row.get("role")),
                "cycle_id": _text(row.get("cycle_id")),
                "boards": boards,
                "is_zt": bool(feature.get("is_zt")),
                "is_one_word": bool(feature.get("is_one_word")),
                "pct_chg": _num(feature.get("pct_chg")),
                "close": _num_or_nan(feature.get("close")),
                "high": _num_or_nan(feature.get("high")),
                "low": _num_or_nan(feature.get("low")),
                "seal_amount": _num(metrics.get("seal_amount")),
                "float_market_cap": _num(metrics.get("float_market_cap")),
                "first_seal": _text(metrics.get("first_seal_time")),
                # Task 2：周期、出现时间与监管字段（角色行未提供时取默认值）
                "cycle_peak_boards": int(_num(row.get("cycle_peak_boards"))),
                "cycle_zt_count": int(_num(row.get("cycle_zt_count"))),
                "cycle_dt_count": int(_num(row.get("cycle_dt_count"))),
                "cycle_dt_pre_reg": int(_num(row.get("cycle_dt_pre_reg"))),
                "is_arbitrage": _truthy(row.get("is_arbitrage")),
                "appear_date": _date_text(row.get("appear_date")),
                "appear_phase": _text(row.get("appear_phase")),
                "is_supplement": _truthy(row.get("is_supplement")),
                "is_launch_leader": _truthy(row.get("is_launch_leader")),
                "leader_divergence_date": _date_text(row.get("leader_divergence_date")),
                "reg_state": _text(row.get("reg_state")),
                "is_black_room": _truthy(row.get("is_black_room")),
                "black_room_until": _date_text(row.get("black_room_until")),
                "trade_forbidden": _truthy(row.get("trade_forbidden")),
                "anchor_health": _text(row.get("anchor_health")),
                "next_zt_severe": _truthy(row.get("next_zt_severe")),
                "next_zt_reason": _text(row.get("next_zt_reason")),
            }
        )
    if not universe:
        return _empty(IDENTITY_COLS)
    universe_keys = {(rec["date"], rec["theme_id"], rec["code"]) for rec in universe}

    # 题材涨停家数：强度表优先，缺失时用角色行的涨停成员数
    zt_by_key: dict[tuple[str, str], float] = {}
    max_board_by_key: dict[tuple[str, str], float] = {}
    for rec in universe:
        if not rec["is_zt"]:
            continue
        key = (rec["date"], rec["theme_id"])
        zt_by_key[key] = zt_by_key.get(key, 0.0) + 1.0
        max_board_by_key[key] = max(max_board_by_key.get(key, 0.0), rec["boards"])
    for key, row in strength_by_key.items():
        zt_by_key[key] = _num(row.get("zt_count"))
        boards = _num(row.get("max_board"))
        if boards > 0:
            max_board_by_key[key] = boards

    themes = sorted({theme for _, theme in zt_by_key} | {rec["theme_id"] for rec in universe})

    # 每只股票连续 boards>=1 的起点
    boards_by_code: dict[str, dict[str, float]] = {}
    for row in feat.to_dict("records"):
        boards_by_code.setdefault(row["code"], {})[row["date"]] = _num(row.get("boards"))
    board_start_map: dict[tuple[str, str], str] = {}
    for code, by_date in boards_by_code.items():
        start = None
        for date in dates:
            value = by_date.get(date)
            if value is None or value <= 0:
                start = None
                continue
            if start is None:
                start = date
            board_start_map[(code, date)] = start

    # 每个题材 zt_count>0 连续段的起点
    theme_start_map: dict[tuple[str, str], str] = {}
    for theme in themes:
        start = None
        for date in dates:
            if _num(zt_by_key.get((date, theme), 0.0)) > 0:
                if start is None:
                    start = date
                theme_start_map[(date, theme)] = start
            else:
                start = None

    # 个股历史行数（含当日）
    history_count: dict[tuple[str, str], int] = {}
    for code, group in feat.groupby("code", sort=False):
        ordered = group.sort_values("date", kind="stable")
        for index, date in enumerate(ordered["date"].tolist()):
            history_count[(code, str(date))] = index + 1

    identities: dict[tuple[str, str, str], dict[str, Any]] = {}

    def _add(key: tuple[str, str, str], identity: str, evidence: dict) -> None:
        bucket = identities.setdefault(key, {})
        if identity not in bucket:
            bucket[identity] = evidence

    # 1) 先于：建立后在本题材周期内保留
    early_first: dict[tuple[str, str, str], tuple[str, int, str, str]] = {}
    for rec in universe:
        theme_start = theme_start_map.get((rec["date"], rec["theme_id"]))
        # 先于只能在题材启动当日确认：启动日必须仍强，后续日期只做标签延续
        if not theme_start or theme_start != rec["date"]:
            continue
        start_pos = position.get(theme_start)
        if start_pos is None:
            continue
        board_start = board_start_map.get((rec["code"], rec["date"]))
        if not board_start or position.get(board_start, 10**9) >= start_pos:
            continue
        lead_days = start_pos - position.get(board_start, start_pos)
        if lead_days < 1 or lead_days > EARLY_MAX_LEAD:
            continue
        if rec["is_one_word"] or _is_st(rec["name"]):
            continue
        if history_count.get((rec["code"], rec["date"]), 0) < EARLY_MIN_HISTORY:
            continue
        strong_enough = rec["is_zt"] or (
            rec["pct_chg"] >= EARLY_MIN_PCT
            and not np.isnan(rec["close"])
            and not np.isnan(rec["high"])
            and not np.isnan(rec["low"])
            and rec["close"] >= (rec["high"] + rec["low"]) / 2.0
        )
        if not strong_enough:
            continue
        lead_days = start_pos - position.get(board_start, start_pos)
        cycle = _cycle_key(rec, theme_start)
        current = early_first.get(cycle)
        if current is None or rec["date"] < current[0]:
            early_first[cycle] = (rec["date"], lead_days, theme_start, board_start)

    for rec in universe:
        theme_start = theme_start_map.get((rec["date"], rec["theme_id"]))
        found = early_first.get(_cycle_key(rec, theme_start))
        if not found or rec["date"] < found[0]:
            continue
        _add(
            (rec["date"], rec["theme_id"], rec["code"]),
            IDENTITY_EARLY,
            {
                "reason": f"首板 {found[3]} 早于题材启动 {found[2]} 共 {found[1]} 个交易日",
                "lead_days": found[1],
                "board_start": found[3],
                "theme_start": found[2],
            },
        )

    # 2) 总龙 / 板块龙 / 补涨龙：直接取双轨结果（补涨龙不得当成总龙）
    dragon_identity_map = {
        "总龙": IDENTITY_TOTAL,
        "板块龙": IDENTITY_SECTOR,
        "补涨龙": IDENTITY_SUPPLEMENT,
    }
    for row in dragon_df.to_dict("records"):
        dragon_type = row["dragon_type"]
        identity = dragon_identity_map.get(dragon_type)
        if identity is None:
            continue
        key = (row["date"], row["theme_id"], row["code"])
        if key not in universe_keys:
            continue
        bucket = identities.setdefault(key, {})
        if identity in bucket:
            continue
        bucket[identity] = {
            "reason": f"{row['date']} 选为{dragon_type}（{int(_num(row.get('boards')))} 板）",
            "boards": int(_num(row.get("boards"))),
            "leader_state": _text(row.get("leader_state")),
        }

    # 3) 穿越龙：旧题材退潮/终结窗口内 2 板，并在新题材成为最高板或首封最早
    sealed_time: dict[tuple[str, str], float] = {}
    for rec in universe:
        minutes = _minutes(rec["first_seal"])
        if minutes is None or not rec["is_zt"]:
            continue
        key = (rec["date"], rec["theme_id"])
        sealed_time[key] = min(sealed_time.get(key, np.inf), minutes)

    def _old_theme_retreat(theme_id: str, date: str) -> bool:
        day_pos = position.get(date)
        if day_pos is None:
            return False
        window = dates[max(0, day_pos - CROSS_WINDOW) : day_pos + 1]
        for other in window:
            if _text(tier_by_key.get((other, theme_id))) == TIER_RETREAT:
                return True
        for row in end_by_theme.get(theme_id, []):
            end_date = row["end_date"]
            if end_date in window:
                return True
            if end_date and end_date <= date <= (row["exit_only_until"] or end_date):
                return True
        return False

    for rec in universe:
        if rec["boards"] < 2 or rec["is_one_word"]:
            continue
        # 补涨/补涨龙/锚定监管只做跟随或锚定，不得额外产生穿越龙
        role = _text(rec.get("role"))
        if _truthy(rec.get("is_supplement")) or "补涨" in role or role == ROLE_ANCHOR:
            continue
        key = (rec["date"], rec["theme_id"])
        if _num(zt_by_key.get(key, 0.0)) < CROSS_MIN_ZT:
            continue
        max_board = _num(max_board_by_key.get(key, 0.0))
        earliest = sealed_time.get(key)
        minutes = _minutes(rec["first_seal"])
        is_top = rec["boards"] >= max_board
        is_earliest = earliest is not None and minutes is not None and minutes <= earliest
        if not (is_top or is_earliest):
            continue
        old_theme = next(
            (
                theme
                for theme in themes
                if theme != rec["theme_id"] and _old_theme_retreat(theme, rec["date"])
            ),
            "",
        )
        if not old_theme:
            continue
        _add(
            (rec["date"], rec["theme_id"], rec["code"]),
            IDENTITY_CROSS,
            {
                "reason": f"{old_theme} 退潮/终结后切入 {rec['theme_id']}，连续 {int(rec['boards'])} 板",
                "from_theme": old_theme,
                "to_theme": rec["theme_id"],
                "boards": int(rec["boards"]),
            },
        )

    # 4) 卡位：D 日原龙头断板 + D 日首封最早 + D+1 继续涨停，仅写 D+1
    role_by_date_theme: dict[tuple[str, str], list[dict]] = {}
    for rec in universe:
        role_by_date_theme.setdefault((rec["date"], rec["theme_id"]), []).append(rec)
    for (date, theme_id), rows in sorted(role_by_date_theme.items()):
        zt_rows = [rec for rec in rows if rec["is_zt"]]
        if len(zt_rows) < 2:
            continue
        leaders = [rec for rec in rows if _is_leader_role(rec["role"])]
        if not leaders:
            continue
        leader = sorted(
            leaders, key=lambda rec: (-rec["boards"], _minutes_key(rec), rec["code"])
        )[0]
        if leader["is_zt"]:
            continue
        timed = [
            (minutes, rec)
            for rec in zt_rows
            if rec["code"] != leader["code"]
            and (minutes := _minutes(rec["first_seal"])) is not None
            and minutes <= CARD_MAX_MINUTES
        ]
        if not timed:
            continue
        candidate = min(
            timed, key=lambda item: (item[0], -_seal_ratio(item[1]), item[1]["code"])
        )[1]
        day_pos = position.get(date)
        if day_pos is None or day_pos + 1 >= len(dates):
            continue
        next_date = dates[day_pos + 1]
        next_feat = feat_by_key.get((next_date, candidate["code"]))
        if next_feat is None or not next_feat["is_zt"]:
            continue
        if (next_date, theme_id, candidate["code"]) not in universe_keys:
            continue
        _add(
            (next_date, theme_id, candidate["code"]),
            IDENTITY_CARD,
            {
                "reason": (
                    f"龙头 {leader['code']} {date} 断板，本股 {date} "
                    f"{candidate['first_seal']} 首封最早且 {next_date} 再涨停"
                ),
                "D": date,
                "D1": next_date,
            },
        )

    # 5) 角色直接映射：题材龙/情绪龙/趋势龙/补涨龙 + 原有前排/中军等
    legacy_role_identity = (
        (ROLE_PIONEER, IDENTITY_PIONEER),
        (ROLE_FRONT, IDENTITY_FRONT),
        (ROLE_MID, IDENTITY_MID),
        (ROLE_FOLLOWER, IDENTITY_FOLLOWER),
    )
    for rec in universe:
        role = _text(rec["role"])
        if not role:
            continue
        if role == ROLE_ANCHOR:
            # 锚定/监管不占主定位（总龙由 theme_dragon_daily 提供），但仍保留
            # 启动期题材龙/情绪龙属性，避免监管把龙头降级成只有“总龙”。
            if _truthy(rec.get("is_launch_leader")):
                _add(
                    (rec["date"], rec["theme_id"], rec["code"]),
                    IDENTITY_THEME,
                    {"reason": f"启动期龙头角色为 {role}"},
                )
                if (
                    int(_num(rec.get("cycle_peak_boards"))) >= 3
                    and int(_num(rec.get("cycle_dt_pre_reg"))) <= 1
                    and not _truthy(rec.get("is_arbitrage"))
                ):
                    _add(
                        (rec["date"], rec["theme_id"], rec["code"]),
                        IDENTITY_EMOTION,
                        {
                            "reason": (
                                f"启动期龙头 {int(_num(rec.get('cycle_peak_boards')))} 板、"
                                f"监管前跌停 {int(_num(rec.get('cycle_dt_pre_reg')))} 次"
                            )
                        },
                    )
            continue
        mapped = ROLE_IDENTITY_MAP.get(role)
        if mapped:
            for identity in mapped:
                _add(
                    (rec["date"], rec["theme_id"], rec["code"]),
                    identity,
                    {"reason": f"角色为 {role}"},
                )
            continue
        for token, identity in legacy_role_identity:
            if token in role:
                _add(
                    (rec["date"], rec["theme_id"], rec["code"]),
                    identity,
                    {"reason": f"角色为 {role}"},
                )

    # 6) 伴生 / 跟风补充：与同题材同周期最高板（龙头）比较
    def _same_direction(code: str, leader_code: str, date: str) -> int:
        day_pos = position.get(date)
        if day_pos is None:
            return 0
        window = dates[max(0, day_pos - 4) : day_pos + 1]
        same = 0
        for other in window:
            first = feat_by_key.get((other, code))
            second = feat_by_key.get((other, leader_code))
            if first is None or second is None:
                continue
            left, right = _num(first.get("pct_chg")), _num(second.get("pct_chg"))
            if (left > 0 and right > 0) or (left < 0 and right < 0):
                same += 1
        return same

    groups: dict[tuple[str, str, str], list[dict]] = {}
    for rec in universe:
        theme_start = theme_start_map.get((rec["date"], rec["theme_id"]))
        cycle = rec["cycle_id"] or (
            f"{rec['theme_id']}@{theme_start}" if theme_start else rec["theme_id"]
        )
        groups.setdefault((rec["theme_id"], cycle, rec["date"]), []).append(rec)
    for (_, _, date), rows in groups.items():
        if len(rows) < 2:
            continue
        leader = sorted(
            rows, key=lambda rec: (-rec["boards"], _minutes_key(rec), rec["code"])
        )[0]
        leader_start = board_start_map.get((leader["code"], date))
        leader_ratio = _seal_ratio(leader)
        if not leader_start:
            continue
        leader_pos = position.get(leader_start)
        for rec in rows:
            if rec["code"] == leader["code"]:
                continue
            start = board_start_map.get((rec["code"], date))
            if not start or leader_pos is None or start not in position:
                continue
            lag = position[start] - leader_pos
            board_gap = leader["boards"] - rec["boards"]
            ratio = _seal_ratio(rec)
            key = (rec["date"], rec["theme_id"], rec["code"])
            if (
                abs(lag) <= 1
                and 1 <= board_gap <= 2
                and _same_direction(rec["code"], leader["code"], date) >= 4
                and (leader_ratio <= 0 or ratio >= leader_ratio * 0.3)
            ):
                _add(
                    key,
                    IDENTITY_COMPANION,
                    {
                        "reason": (
                            f"与龙头 {leader['code']} 启动相差 {lag} 个交易日、"
                            f"板高落后 {int(board_gap)} 板且近 5 日同向"
                        ),
                        "leader": leader["code"],
                        "board_gap": int(board_gap),
                    },
                )
            if (
                IDENTITY_FOLLOWER not in identities.get(key, {})
                and lag >= 2
                and board_gap >= 2
                and leader_ratio > 0
                and ratio < leader_ratio * 0.5
            ):
                _add(
                    key,
                    IDENTITY_FOLLOWER,
                    {
                        "reason": (
                            f"启动落后龙头 {leader['code']} {lag} 个交易日、"
                            f"板高落后 {int(board_gap)} 板且封单不足龙头一半"
                        ),
                        "leader": leader["code"],
                    },
                )

    # 7) 绕异动：生命周期仍有异动空间且板高 ≥2
    for rec in universe:
        if rec["boards"] < 2:
            continue
        life = life_by_key.get((rec["date"], rec["code"], rec["theme_id"])) or life_by_code.get(
            (rec["date"], rec["code"])
        )
        if life is None:
            continue
        headroom = _num_or_nan(life.get("anomaly_headroom"))
        ended = any(
            row["end_date"] and row["end_date"] <= rec["date"]
            for row in end_by_theme.get(rec["theme_id"], [])
        )
        if (not np.isnan(headroom) and headroom > 0) or (np.isnan(headroom) and not ended):
            _add(
                (rec["date"], rec["theme_id"], rec["code"]),
                IDENTITY_ANOMALY,
                {
                    "reason": (
                        f"异动剩余空间 {headroom:.1f}pp"
                        if not np.isnan(headroom)
                        else "题材未终结，异动空间未受限"
                    ),
                    "headroom": None if np.isnan(headroom) else round(float(headroom), 4),
                },
            )

    # -----------------------------------------------------------------------
    # 输出
    # -----------------------------------------------------------------------
    rows: list[dict] = []
    for rec in universe:
        key = (rec["date"], rec["theme_id"], rec["code"])
        bucket = identities.get(key, {})
        labels = [name for name in IDENTITY_PRIORITY if name in bucket]
        strength_row = strength_by_key.get((rec["date"], rec["theme_id"]), {})
        life = life_by_key.get(key) or life_by_code.get((rec["date"], rec["code"]))
        # 总龙状态优先取 theme_dragon_daily 的 leader_state；其余退回生命周期状态
        dragon_bucket = bucket.get(IDENTITY_TOTAL, {})
        leader_state = _text(dragon_bucket.get("leader_state")) or (
            _text(life.get("state")) if life else ""
        )
        if not leader_state and IDENTITY_TOTAL in bucket:
            leader_state = "候选"
        confidence = (
            "low"
            if not rec["first_seal"] or _text(strength_row.get("confidence")) == "low"
            else "normal"
        )
        theme_name = (
            _text(strength_row.get("theme_name"))
            or next(
                (
                    row["theme_name"]
                    for row in dragon_df.to_dict("records")
                    if row["date"] == rec["date"] and row["theme_id"] == rec["theme_id"]
                ),
                "",
            )
            or rec["theme_id"]
        )
        rows.append(
            {
                "date": rec["date"],
                "theme_id": rec["theme_id"],
                "theme_name": theme_name,
                "code": rec["code"],
                "name": rec["name"],
                "identities": json.dumps(labels, ensure_ascii=False),
                "primary_identity": labels[0] if labels else "",
                "is_early": IDENTITY_EARLY in bucket,
                "is_cross": IDENTITY_CROSS in bucket,
                "is_anomaly_ok": IDENTITY_ANOMALY in bucket,
                "leader_state": leader_state,
                "confidence": confidence,
                "evidence_json": json.dumps(bucket, ensure_ascii=False) if bucket else "{}",
                "cycle_peak_boards": rec["cycle_peak_boards"],
                "cycle_zt_count": rec["cycle_zt_count"],
                "cycle_dt_count": rec["cycle_dt_count"],
                "cycle_dt_pre_reg": rec["cycle_dt_pre_reg"],
                "is_arbitrage": rec["is_arbitrage"],
                "appear_date": rec["appear_date"],
                "appear_phase": rec["appear_phase"],
                "is_supplement": rec["is_supplement"],
                "is_launch_leader": rec["is_launch_leader"],
                "leader_divergence_date": rec["leader_divergence_date"],
                "reg_state": rec["reg_state"],
                "is_black_room": rec["is_black_room"],
                "black_room_until": rec["black_room_until"],
                "trade_forbidden": rec["trade_forbidden"],
                "anchor_health": rec["anchor_health"],
                "next_zt_severe": rec["next_zt_severe"],
                "next_zt_reason": rec["next_zt_reason"],
            }
        )

    out = pd.DataFrame(rows, columns=IDENTITY_COLS)
    return out.sort_values(["date", "theme_id", "code"], kind="stable").reset_index(drop=True)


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
            log.warning("读取个股定位 warmup 日期失败: %s", exc)
    return start_iso


def _query(db, sql: str, params: tuple) -> pd.DataFrame:
    try:
        frame = db.query(sql, params)
        return pd.DataFrame() if frame is None else frame
    except Exception as exc:  # noqa: BLE001 - 空表/缺表时返回空结果
        log.warning("读取个股定位输入失败: %s", exc)
        return pd.DataFrame()


def _crop(frame: pd.DataFrame, start_iso: str, end_iso: str) -> pd.DataFrame:
    if frame is None or frame.empty or "date" not in frame.columns:
        return frame
    dates = frame["date"].astype(str).str[:10]
    return frame[(dates >= start_iso) & (dates <= end_iso)].reset_index(drop=True)


def _query_regulation(db, load_start: str, end_iso: str) -> pd.DataFrame:
    """读取监管日表；旧库缺 next_zt 列时退回基础列（缺失字段走默认值）。"""
    for cols in (_REGULATION_COLS, _REGULATION_LEGACY_COLS):
        try:
            frame = db.query(
                f"SELECT {', '.join(cols)} FROM stock_regulation_daily "
                "WHERE date BETWEEN ? AND ?",
                (load_start, end_iso),
            )
            return pd.DataFrame() if frame is None else frame
        except Exception as exc:  # noqa: BLE001 - 旧库缺列时退回基础列
            log.warning("读取监管日表失败，尝试降级: %s", exc)
    return pd.DataFrame()


def _query_roles(db, load_start: str, end_iso: str) -> pd.DataFrame:
    """读取角色表；旧库缺新增周期字段时退回基础列（缺失字段走默认值）。"""
    full = [*_ROLE_BASE_COLS, *_ROLE_CYCLE_COLS]
    try:
        frame = db.query(
            f"SELECT {', '.join(full)} FROM theme_role_daily WHERE date BETWEEN ? AND ?",
            (load_start, end_iso),
        )
        return pd.DataFrame() if frame is None else frame
    except Exception as exc:  # noqa: BLE001 - 旧库缺列时退回基础列
        log.warning("读取角色表周期字段失败，退回基础列: %s", exc)
    try:
        frame = db.query(
            f"SELECT {', '.join(_ROLE_BASE_COLS)} FROM theme_role_daily "
            "WHERE date BETWEEN ? AND ?",
            (load_start, end_iso),
        )
        return pd.DataFrame() if frame is None else frame
    except Exception as exc:  # noqa: BLE001 - 缺表时返回空
        log.warning("读取角色表失败: %s", exc)
        return pd.DataFrame()


def _attach_regulation(roles: pd.DataFrame, regulation: pd.DataFrame) -> pd.DataFrame:
    """把监管日表按 (date, code) 映射到角色行，供 universe 携带。"""
    if roles is None or roles.empty:
        return roles
    out = roles.copy()
    out["date"] = out["date"].astype(str).str[:10]
    if regulation is None or regulation.empty:
        for col, default in (
            ("reg_state", ""), ("is_black_room", False), ("black_room_until", ""),
            ("trade_forbidden", False), ("anchor_health", ""),
            ("next_zt_severe", False), ("next_zt_reason", ""),
        ):
            if col not in out.columns:
                out[col] = default
        return out
    reg = regulation.copy()
    reg["date"] = reg["date"].astype(str).str[:10]
    reg = reg.drop_duplicates(["date", "code"], keep="last")
    return out.merge(reg, on=["date", "code"], how="left", suffixes=("", "_reg"))


def rebuild_stock_identity(
    db,
    start: str,
    end: str,
    warmup_days: int = 30,
) -> dict[str, Any]:
    """读取 v2 表重算多标签定位并幂等写入 ``stock_identity_daily``。"""
    start_iso = to_date(start).isoformat()
    end_iso = to_date(end).isoformat()
    if start_iso > end_iso:
        start_iso, end_iso = end_iso, start_iso
    load_start = _load_start(db, start_iso, warmup_days)

    features = _query(
        db,
        "SELECT date, code, name, close, high, low, pct_chg, amount, boards, is_zt, "
        "is_broken, is_one_word, turnover FROM stock_daily_features "
        "WHERE date BETWEEN ? AND ?",
        (load_start, end_iso),
    )
    roles = _query_roles(db, load_start, end_iso)
    strength = _query(
        db,
        "SELECT date, theme_id, theme_name, zt_count, max_board, confidence, leader_code "
        "FROM theme_strength_daily WHERE date BETWEEN ? AND ?",
        (load_start, end_iso),
    )
    mainline = _query(
        db,
        "SELECT date, theme_id, tier FROM theme_mainline_daily WHERE date BETWEEN ? AND ?",
        (load_start, end_iso),
    )
    dragons = _query(
        db,
        "SELECT date, theme_id, theme_name, dragon_type, code, name, role, boards, "
        "first_seal_time, leader_state FROM theme_dragon_daily WHERE date BETWEEN ? AND ?",
        (load_start, end_iso),
    )
    lifecycle = _query(
        db,
        "SELECT date, code, theme_id, state, anomaly_headroom "
        "FROM leader_lifecycle_daily WHERE date BETWEEN ? AND ?",
        (load_start, end_iso),
    )
    ends = _query(
        db,
        "SELECT date, theme_id, theme_name, end_date, end_reason, exit_only_until "
        "FROM theme_end_daily WHERE date BETWEEN ? AND ?",
        (load_start, end_iso),
    )
    # Task 1 监管日表；缺表时 _query 返回空，角色行监管字段走默认值
    regulation = _query_regulation(db, load_start, end_iso)
    roles = _attach_regulation(roles, regulation)
    calendar = _query(
        db,
        "SELECT date FROM trade_calendar WHERE date BETWEEN ? AND ? ORDER BY date",
        (load_start, end_iso),
    )

    db.execute("DELETE FROM stock_identity_daily WHERE date BETWEEN ? AND ?", (start_iso, end_iso))
    if features.empty or roles.empty:
        log.info("%s ~ %s 个股定位重建：输入为空，跳过写入", start_iso, end_iso)
        return {"rows": 0, "dates": 0}

    calendar_list = [] if calendar.empty else [str(value)[:10] for value in calendar["date"].tolist()]
    out = assign_identities(
        features, roles, strength, mainline, dragons, lifecycle, ends, calendar_list
    )
    out = _crop(out, start_iso, end_iso)
    if out.empty:
        log.info("%s ~ %s 个股定位重建：无输出", start_iso, end_iso)
        return {"rows": 0, "dates": 0}

    written = db.upsert("stock_identity_daily", out, IDENTITY_COLS)
    dates = int(out["date"].nunique())
    log.info("%s ~ %s 个股定位重建：%d 行，%d 个交易日", start_iso, end_iso, written, dates)
    return {"rows": written, "dates": dates}
