"""龙头生命周期状态机。

口径：
- 每日聚焦龙头 = 市场总龙 + 主线题材板块龙（复用 ``select_dragons``，最多 2 只）；
- 状态按个股时间顺序推进：``启动 → 确认 → 加速 → 分歧/首阴 → 分歧 → 二波启动 → 退潮``；
- 首日涨停为启动；未涨停按炸板/收阴区分分歧与首阴；涨停且板高/双轴分达标为加速，
  否则有跟风涨停为确认；分歧后重新涨停且仍有绕异动空间为二波启动；
- 龙头断板、题材涨停家数较前日腰斩且 RS 为负时判退潮；
- 高位龙头分歧/退潮当日，若存在持续性 ≤2 日的新主线题材，给新题材板块龙打
  ``高低切候选``（额外写一行，状态为启动）；
- 主线题材龙头未退潮时标记 ``catch_up_allowed=True``，补涨候选由策略层读角色表；
- 所有判定只使用 T 日及以前数据。

纯函数 ``build_lifecycle`` / ``lifecycle_snapshot`` 不读写库；
``rebuild_leader_lifecycle`` 读取 v2 表、生成异动与双轴输入并幂等写入
``leader_lifecycle_daily``。
"""

from __future__ import annotations

import json
from typing import Any

import numpy as np
import pandas as pd

from qd.features.anomaly import compute_anomaly, load_rules
from qd.features.dual_axis import compute_money_scores, compute_sector_scores, quadrant
from qd.features.mainline import TIER_MAINLINE
from qd.features.theme_roles import (
    _active_theme_ends,
    _normalize_theme_ends,
    _theme_ended,
    ROLE_PRIORITY,
    select_dragons,
)
from qd.logging import get_logger
from qd.utils.calendar import to_date

log = get_logger("features.leader_lifecycle")

LIFECYCLE_COLS = [
    "date", "code", "name", "theme_id", "theme_name", "role", "state",
    "stage_days", "money_score", "sector_score", "quadrant",
    "anomaly_headroom", "anomaly_state", "evidence_json",
    "identities", "dragon_state", "theme_ended", "exit_hint",
]

STATE_START = "启动"
STATE_CONFIRM = "确认"
STATE_ACCEL = "加速"
STATE_DIVERGENCE_FIRST = "分歧/首阴"
STATE_DIVERGENCE = "分歧"
STATE_SECOND_WAVE = "二波启动"
STATE_RETREAT = "退潮"
STATE_DIVERGENCE_CONTINUE = "分歧延续"
STATE_DEMOTE = "降级"
STATE_END = "结束"

ACTION_LEADER = "龙头确认/持股"
ACTION_DIP_BUY = "首阴低吸/反包候选"
ACTION_SECOND_WAVE = "二波候选"
ACTION_EXIT = "退出"
ACTION_WATCH = "观察"
ACTION_ROTATE = "高低切候选"

ACCEL_MIN_BOARDS = 3
CONFIRM_MIN_BOARDS = 2
STRONG_SCORE = 60.0
SECTOR_SUPPORT_SCORE = 50.0
NEW_THEME_MAX_PERSISTENCE = 2

_FEATURE_COLS = [
    "date", "code", "name", "close", "amount", "pct_chg", "boards",
    "is_zt", "is_broken", "turnover",
]
_REASON_COLS = ["date", "code", "open_count"]
_ROLE_COLS = ["date", "theme_id", "code", "name", "role", "role_rank", "metrics_json"]
_STRENGTH_COLS = [
    "date", "theme_id", "theme_name", "zt_count", "zt_1", "max_board", "persistence",
    "leader_code", "leader_broken", "rs_5d",
]
_MAINLINE_COLS = ["date", "theme_id", "tier"]
_DUAL_COLS = ["date", "code", "theme_id", "money_score", "sector_score", "quadrant"]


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


def _num_or_nan(value) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return np.nan
    return np.nan if np.isnan(number) else number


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
    number = _num_or_nan(value)
    return None if np.isnan(number) else round(float(number), 4)


def _empty(cols: list[str]) -> pd.DataFrame:
    return pd.DataFrame(columns=cols)


def _parse_json(value) -> dict:
    text = _text(value)
    if not text:
        return {}
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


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
    if "open_count" not in df.columns:
        df["open_count"] = 0.0
    df["date"] = df["date"].map(_date_text)
    df["code"] = df["code"].map(_norm_code)
    df["open_count"] = pd.to_numeric(df["open_count"], errors="coerce").fillna(0.0)
    df = df[df["date"].ne("") & df["code"].ne("")]
    return df.drop_duplicates(["date", "code"], keep="last").reset_index(drop=True)[_REASON_COLS]


def _normalize_roles(roles: pd.DataFrame | None) -> pd.DataFrame:
    if roles is None or roles.empty or not {"date", "code", "theme_id"}.issubset(roles.columns):
        return _empty(_ROLE_COLS)
    df = roles.copy()
    for col, default in (
        ("name", ""), ("role", ""), ("role_rank", 1), ("metrics_json", ""),
    ):
        if col not in df.columns:
            df[col] = default
    df["date"] = df["date"].map(_date_text)
    df["theme_id"] = df["theme_id"].map(_text)
    df["code"] = df["code"].map(_norm_code)
    df["name"] = df["name"].map(_text)
    df["role"] = df["role"].map(_text)
    df["role_rank"] = pd.to_numeric(df["role_rank"], errors="coerce").fillna(1.0).astype(int)
    df["metrics_json"] = df["metrics_json"].map(_text)
    df = df[df["date"].ne("") & df["code"].ne("") & df["theme_id"].ne("")]
    return df.drop_duplicates(["date", "theme_id", "code"], keep="last").reset_index(drop=True)[
        _ROLE_COLS
    ]


def _normalize_strength(strength: pd.DataFrame | None) -> pd.DataFrame:
    if strength is None or strength.empty or not {"date", "theme_id"}.issubset(strength.columns):
        return _empty(_STRENGTH_COLS)
    df = strength.copy()
    for col, default in (
        ("theme_name", ""), ("zt_count", 0.0), ("zt_1", 0.0), ("max_board", 0.0),
        ("persistence", 0.0), ("leader_code", ""), ("leader_broken", False),
        ("rs_5d", np.nan),
    ):
        if col not in df.columns:
            df[col] = default
    df["date"] = df["date"].map(_date_text)
    df["theme_id"] = df["theme_id"].map(_text)
    df["theme_name"] = df["theme_name"].map(_text)
    df["leader_code"] = df["leader_code"].map(_norm_code)
    for col in ("zt_count", "zt_1", "max_board", "persistence"):
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0.0)
    df["rs_5d"] = pd.to_numeric(df["rs_5d"], errors="coerce")
    df["leader_broken"] = df["leader_broken"].map(_truthy)
    df = df[df["date"].ne("") & df["theme_id"].ne("")]
    return df.drop_duplicates(["date", "theme_id"], keep="last").reset_index(drop=True)[
        _STRENGTH_COLS
    ]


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
    return df.drop_duplicates(["date", "theme_id"], keep="last").reset_index(drop=True)[
        _MAINLINE_COLS
    ]


def _normalize_dual(dual: pd.DataFrame | None) -> pd.DataFrame:
    if dual is None or dual.empty or not {"date", "code"}.issubset(dual.columns):
        return _empty(_DUAL_COLS)
    df = dual.copy()
    for col, default in (
        ("theme_id", ""), ("money_score", np.nan), ("sector_score", np.nan),
        ("quadrant", ""),
    ):
        if col not in df.columns:
            df[col] = default
    df["date"] = df["date"].map(_date_text)
    df["code"] = df["code"].map(_norm_code)
    df["theme_id"] = df["theme_id"].map(_text)
    df["money_score"] = pd.to_numeric(df["money_score"], errors="coerce")
    df["sector_score"] = pd.to_numeric(df["sector_score"], errors="coerce")
    df["quadrant"] = df["quadrant"].map(_text)
    df = df[df["date"].ne("") & df["code"].ne("")]
    return df.drop_duplicates(["date", "code", "theme_id"], keep="last").reset_index(drop=True)[
        _DUAL_COLS
    ]


def _crop(frame: pd.DataFrame, start, end) -> pd.DataFrame:
    if frame is None or frame.empty or "date" not in frame.columns:
        return frame
    dates = frame["date"].astype(str).str[:10]
    if start is not None:
        frame = frame[dates >= str(to_date(start))]
    if end is not None:
        frame = frame[frame["date"].astype(str).str[:10] <= str(to_date(end))]
    return frame.reset_index(drop=True)


# ---------------------------------------------------------------------------
# 状态机
# ---------------------------------------------------------------------------
def _role_order(rec: dict) -> tuple[int, int, str]:
    return (
        ROLE_PRIORITY.get(_text(rec.get("role")), 99),
        int(_num(rec.get("role_rank"), 1)),
        _text(rec.get("code")),
    )


def _is_halved(today, previous) -> bool:
    prev = _num(previous)
    return prev > 0.0 and _num(today) <= prev * 0.5


def _is_retreat(strength_row: dict, previous_row: dict) -> bool:
    if not _truthy(strength_row.get("leader_broken")):
        return False
    if not _is_halved(strength_row.get("zt_count"), previous_row.get("zt_count")):
        return False
    rs = _num_or_nan(strength_row.get("rs_5d"))
    return bool(pd.notna(rs) and rs < 0)


def _next_state(
    previous: str | None,
    *,
    boards: float,
    money: float,
    sector: float,
    has_follower: bool,
    headroom: float,
) -> str:
    if previous is None:
        return STATE_START
    if previous in (
        STATE_DIVERGENCE_FIRST, STATE_DIVERGENCE, STATE_DIVERGENCE_CONTINUE,
    ) and headroom > 0:
        return STATE_SECOND_WAVE
    if (
        boards >= ACCEL_MIN_BOARDS
        and money >= STRONG_SCORE
        and sector >= STRONG_SCORE
    ):
        return STATE_ACCEL
    if boards >= CONFIRM_MIN_BOARDS and sector >= STRONG_SCORE and has_follower:
        return STATE_CONFIRM
    return previous


def _broken_state(is_broken: bool, pct_chg: float) -> str:
    if is_broken or pct_chg < 0:
        return STATE_DIVERGENCE_FIRST
    return STATE_DIVERGENCE


def _action_for(state: str, money: float, sector: float) -> str:
    if state in (STATE_CONFIRM, STATE_ACCEL):
        return ACTION_LEADER
    if state == STATE_SECOND_WAVE:
        return ACTION_SECOND_WAVE
    if state in (STATE_RETREAT, STATE_DEMOTE, STATE_END):
        return ACTION_EXIT
    if (
        state == STATE_DIVERGENCE_FIRST
        and money >= STRONG_SCORE
        and sector >= SECTOR_SUPPORT_SCORE
    ):
        return ACTION_DIP_BUY
    return ACTION_WATCH


def _stage_for(previous_state: str | None, previous_stage: int, state: str) -> int:
    if previous_state is not None and previous_state == state:
        return max(1, int(previous_stage)) + 1
    return 1


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def _focus_dragons_by_date(
    role_df: pd.DataFrame,
    strength_df: pd.DataFrame,
    feat: pd.DataFrame,
    mainline_df: pd.DataFrame,
    reason_df: pd.DataFrame | None = None,
    theme_ends: pd.DataFrame | None = None,
) -> dict[str, list[dict]]:
    dragons = select_dragons(
        role_df,
        strength_df,
        feat,
        mainline_df,
        max_focus=2,
        reasons=reason_df,
        theme_ends=theme_ends,
    )
    if dragons.empty:
        return {}
    out: dict[str, list[dict]] = {}
    for row in dragons.to_dict("records"):
        out.setdefault(str(row["date"]), []).append(row)
    return out


def build_lifecycle(
    features: pd.DataFrame | None,
    roles: pd.DataFrame | None,
    strength: pd.DataFrame | None,
    mainline: pd.DataFrame | None,
    reasons: pd.DataFrame | None,
    dual: pd.DataFrame | None,
    anomaly_map: dict | None,
    start=None,
    end=None,
    theme_ends: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """按日构建龙头生命周期，输出列与 ``leader_lifecycle_daily`` 对齐。"""
    feat = _normalize_features(features)
    if feat.empty:
        return _empty(LIFECYCLE_COLS)
    role_df = _normalize_roles(roles)
    strength_df = _normalize_strength(strength)
    mainline_df = _normalize_mainline(mainline)
    reason_df = _normalize_reasons(reasons)
    dual_df = _normalize_dual(dual)
    ends_df = _normalize_theme_ends(theme_ends)
    anomaly = anomaly_map or {}

    feat = _crop(feat, start, end)
    role_df = _crop(role_df, start, end)
    strength_df = _crop(strength_df, start, end)
    mainline_df = _crop(mainline_df, start, end)
    reason_df = _crop(reason_df, start, end)
    dual_df = _crop(dual_df, start, end)
    if feat.empty:
        return _empty(LIFECYCLE_COLS)

    focus_by_date = _focus_dragons_by_date(
        role_df, strength_df, feat, mainline_df, reason_df, ends_df
    )
    if not focus_by_date:
        return _empty(LIFECYCLE_COLS)

    active_ends = _active_theme_ends(ends_df)

    feat_by_key = {
        (str(row["date"]), str(row["code"])): row for row in feat.to_dict("records")
    }
    reason_by_key = {
        (str(row["date"]), str(row["code"])): row for row in reason_df.to_dict("records")
    }
    strength_by_key = {
        (str(row["date"]), str(row["theme_id"])): row
        for row in strength_df.to_dict("records")
    }
    tier_by_key = {
        (str(row["date"]), str(row["theme_id"])): row["tier"]
        for row in mainline_df.to_dict("records")
    }
    mainline_by_date: dict[str, list[str]] = {}
    for row in mainline_df.to_dict("records"):
        if row["tier"] == TIER_MAINLINE:
            mainline_by_date.setdefault(str(row["date"]), []).append(str(row["theme_id"]))
    role_by_theme: dict[tuple[str, str], list[dict]] = {}
    for row in role_df.to_dict("records"):
        role_by_theme.setdefault((str(row["date"]), str(row["theme_id"])), []).append(row)
    dual_by_key = {
        (str(row["date"]), str(row["code"]), str(row["theme_id"])): row
        for row in dual_df.to_dict("records")
    }
    dual_by_code = {
        (str(row["date"]), str(row["code"])): row for row in dual_df.to_dict("records")
    }

    trade_dates = sorted(
        set(feat["date"].astype(str))
        | set(strength_df["date"].astype(str))
        | set(mainline_df["date"].astype(str))
    )
    position = {date: index for index, date in enumerate(trade_dates)}

    ma5_by_key: dict[tuple[str, str], float] = {}
    broken_streak_by_key: dict[tuple[str, str], int] = {}
    for code, group in feat.sort_values(["code", "date"], kind="stable").groupby("code", sort=False):
        closes = pd.to_numeric(group["close"], errors="coerce")
        ma5 = closes.rolling(5, min_periods=1).mean()
        streak = 0
        for row_date, ma_value, zt_value in zip(group["date"], ma5, group["is_zt"]):
            row_date = str(row_date)
            ma5_by_key[(row_date, str(code))] = _num_or_nan(ma_value)
            streak = 0 if _truthy(zt_value) else streak + 1
            broken_streak_by_key[(row_date, str(code))] = streak

    state_map: dict[str, str] = {}
    stage_map: dict[str, int] = {}
    max_boards_map: dict[str, int] = {}
    high_map: dict[str, bool] = {}
    demote_base: dict[str, str] = {}
    rows: list[dict] = []

    def _dual_lookup(date: str, code: str, theme_id: str) -> tuple[float, float, str]:
        rec = dual_by_key.get((date, code, theme_id))
        if rec is None:
            rec = dual_by_code.get((date, code))
        if rec is None:
            return np.nan, np.nan, ""
        money = _num_or_nan(rec.get("money_score"))
        sector = _num_or_nan(rec.get("sector_score"))
        label = _text(rec.get("quadrant"))
        if not label and not np.isnan(money) and not np.isnan(sector):
            label = quadrant(money, sector)
        return money, sector, label

    def _has_follower(date: str, theme_id: str, code: str) -> bool:
        if not theme_id:
            return False
        for rec in role_by_theme.get((date, theme_id), []):
            other = str(rec["code"])
            if other == code:
                continue
            feat_row = feat_by_key.get((date, other), {})
            if _truthy(feat_row.get("is_zt")):
                return True
        strength_row = strength_by_key.get((date, theme_id), {})
        return _num(strength_row.get("zt_count")) >= 2.0

    def _new_first_boards(date: str, theme_id: str) -> float:
        strength_row = strength_by_key.get((date, theme_id), {})
        from_strength = _num(strength_row.get("zt_1"))
        from_roles = 0.0
        for rec in role_by_theme.get((date, theme_id), []):
            metrics = _parse_json(rec.get("metrics_json"))
            if _num(metrics.get("boards")) == 1.0:
                from_roles += 1.0
        return max(from_strength, from_roles)

    def _new_row(
        *,
        date: str,
        code: str,
        theme_id: str,
        theme_name: str,
        role: str,
        dragon_type: str,
        state: str,
        stage: int,
        prev_state: str | None,
        boards: float,
        is_zt: bool,
        broken: bool,
        has_follower: bool,
        action: str,
        money: float,
        sector: float,
        label: str,
        headroom: float,
        anomaly_state: str,
        headroom_10d: float,
        strength_row: dict,
        previous_row: dict,
        high: bool,
        ended: bool = False,
    ) -> dict:
        evidence = {
            "action": action,
            "dragon_type": dragon_type,
            "boards": int(boards),
            "is_zt": bool(is_zt),
            "is_broken": bool(broken),
            "previous_state": prev_state or "",
            "has_follower_zt": bool(has_follower),
            "high_position": bool(high),
            "theme_tier": _text(tier_by_key.get((date, theme_id))),
            "zt_count": int(_num(strength_row.get("zt_count"))),
            "previous_zt_count": int(_num(previous_row.get("zt_count"))),
            "rs_5d": _json_number(strength_row.get("rs_5d")),
            "headroom_10d": _json_number(headroom_10d),
            "money_score": _json_number(money),
            "sector_score": _json_number(sector),
            "catch_up_allowed": False,
            "theme_ended": bool(ended),
        }
        return {
            "date": date,
            "code": code,
            "name": _text(feat_by_key.get((date, code), {}).get("name"))
            or _text(role_by_theme.get((date, theme_id), [{}])[0].get("name")),
            "theme_id": theme_id,
            "theme_name": theme_name,
            "role": role,
            "state": state,
            "stage_days": int(stage),
            "money_score": None if np.isnan(money) else round(float(money), 4),
            "sector_score": None if np.isnan(sector) else round(float(sector), 4),
            "quadrant": label,
            "anomaly_headroom": None if np.isnan(headroom) else round(float(headroom), 4),
            "anomaly_state": anomaly_state,
            "evidence_json": evidence,
            "identities": "",
            "dragon_state": state,
            "theme_ended": bool(ended),
            "exit_hint": "题材已终结，反抽即离场" if ended else "",
        }

    for date in sorted(focus_by_date):
        focus = focus_by_date[date]
        previous_date = (
            trade_dates[position[date] - 1] if position.get(date, 0) > 0 else ""
        )
        day_rows: list[dict] = []

        for dragon in focus:
            code = _text(dragon.get("code"))
            theme_id = _text(dragon.get("theme_id"))
            feat_row = feat_by_key.get((date, code), {})
            reason_row = reason_by_key.get((date, code), {})
            is_zt = _truthy(feat_row.get("is_zt"))
            boards = _num(feat_row.get("boards"), _num(dragon.get("boards")))
            pct_chg = _num(feat_row.get("pct_chg"))
            broken = _truthy(feat_row.get("is_broken")) or _num(reason_row.get("open_count")) > 0
            money, sector, label = _dual_lookup(date, code, theme_id)
            anomaly_row = anomaly.get((date, code), {}) or {}
            headroom = _num_or_nan(anomaly_row.get("headroom_pct"))
            anomaly_state = _text(anomaly_row.get("state"))
            strength_row = strength_by_key.get((date, theme_id), {})
            previous_strength = strength_by_key.get((previous_date, theme_id), {})
            has_follower = _has_follower(date, theme_id, code)
            retreat = _is_retreat(strength_row, previous_strength)
            previous_state = state_map.get(code)
            ended = _theme_ended(active_ends, theme_id, date)
            new_first_boards = _new_first_boards(date, theme_id)
            broken_streak = broken_streak_by_key.get((date, code), 0)
            ma5 = ma5_by_key.get((date, code), np.nan)
            close = _num_or_nan(feat_row.get("close"))
            above_ma5 = bool(
                not np.isnan(ma5) and not np.isnan(close) and close >= ma5
            )
            strong_states = (STATE_CONFIRM, STATE_ACCEL, STATE_SECOND_WAVE)
            if ended:
                state = STATE_END
            elif is_zt:
                state = _next_state(
                    previous_state,
                    boards=boards,
                    money=0.0 if np.isnan(money) else money,
                    sector=0.0 if np.isnan(sector) else sector,
                    has_follower=has_follower,
                    headroom=0.0 if np.isnan(headroom) else headroom,
                )
                demote_base.pop(code, None)
            elif new_first_boards >= 2.0:
                state = STATE_DIVERGENCE_CONTINUE
            elif retreat:
                state = STATE_RETREAT
            else:
                if broken_streak == 1 and previous_state in strong_states:
                    demote_base[code] = previous_state
                if (
                    broken_streak >= 2
                    and demote_base.get(code) in strong_states
                    and not above_ma5
                ):
                    state = STATE_DEMOTE
                else:
                    state = _broken_state(broken, pct_chg)
            stage = _stage_for(previous_state, stage_map.get(code, 0), state)
            high = (
                max(max_boards_map.get(code, 0), int(boards)) >= 2
                or previous_state in (STATE_ACCEL, STATE_CONFIRM)
            )
            action = _action_for(
                state,
                0.0 if np.isnan(money) else money,
                0.0 if np.isnan(sector) else sector,
            )
            row = _new_row(
                date=date,
                code=code,
                theme_id=theme_id,
                theme_name=_text(strength_row.get("theme_name")) or _text(dragon.get("theme_name")),
                role=_text(dragon.get("role")),
                dragon_type=_text(dragon.get("dragon_type")),
                state=state,
                stage=stage,
                prev_state=previous_state,
                boards=boards,
                is_zt=is_zt,
                broken=broken,
                has_follower=has_follower,
                action=action,
                money=money,
                sector=sector,
                label=label,
                headroom=headroom,
                anomaly_state=anomaly_state,
                headroom_10d=_num_or_nan(anomaly_row.get("headroom_10d")),
                strength_row=strength_row,
                previous_row=previous_strength,
                high=high,
                ended=ended,
            )
            day_rows.append(row)
            max_boards_map[code] = max(max_boards_map.get(code, 0), int(boards))
            high_map[code] = high_map.get(code, False) or high

        # 高低切：高位龙头分歧/退潮 → 持续性 ≤2 日的新主线题材板块龙
        high_diverged = [
            row for row in day_rows
            if row["state"] in (STATE_DIVERGENCE_FIRST, STATE_DIVERGENCE, STATE_RETREAT)
            and high_map.get(row["code"], False)
        ]
        if high_diverged:
            high_themes = {row["theme_id"] for row in high_diverged}
            new_themes = [
                theme_id
                for theme_id in mainline_by_date.get(date, [])
                if theme_id not in high_themes
                and _num(strength_by_key.get((date, theme_id), {}).get("persistence"))
                <= NEW_THEME_MAX_PERSISTENCE
            ]
            for theme_id in sorted(new_themes):
                theme_roles = role_by_theme.get((date, theme_id), [])
                if not theme_roles:
                    continue
                best = min(theme_roles, key=_role_order)
                code = _text(best.get("code"))
                existing = next(
                    (row for row in day_rows if row["code"] == code), None
                )
                if existing is not None:
                    previous_state = state_map.get(code)
                    stage = _stage_for(
                        previous_state, stage_map.get(code, 0), STATE_START
                    )
                    existing["state"] = STATE_START
                    existing["stage_days"] = int(stage)
                    existing["evidence_json"]["action"] = ACTION_ROTATE
                    existing["evidence_json"]["previous_state"] = previous_state or ""
                    existing["evidence_json"]["high_position"] = False
                    high_map[code] = False
                    continue

                feat_row = feat_by_key.get((date, code), {})
                best_metrics = _parse_json(best.get("metrics_json"))
                boards = _num(feat_row.get("boards"), _num(best_metrics.get("boards")))
                money, sector, label = _dual_lookup(date, code, theme_id)
                anomaly_row = anomaly.get((date, code), {}) or {}
                headroom = _num_or_nan(anomaly_row.get("headroom_pct"))
                strength_row = strength_by_key.get((date, theme_id), {})
                previous_state = state_map.get(code)
                stage = _stage_for(previous_state, stage_map.get(code, 0), STATE_START)
                row = _new_row(
                    date=date,
                    code=code,
                    theme_id=theme_id,
                    theme_name=_text(strength_row.get("theme_name")) or theme_id,
                    role=_text(best.get("role")),
                    dragon_type="板块龙",
                    state=STATE_START,
                    stage=stage,
                    prev_state=previous_state,
                    boards=boards,
                    is_zt=_truthy(feat_row.get("is_zt")),
                    broken=_truthy(feat_row.get("is_broken")),
                    has_follower=_has_follower(date, theme_id, code),
                    action=ACTION_ROTATE,
                    money=money,
                    sector=sector,
                    label=label,
                    headroom=headroom,
                    anomaly_state=_text(anomaly_row.get("state")),
                    headroom_10d=_num_or_nan(anomaly_row.get("headroom_10d")),
                    strength_row=strength_row,
                    previous_row=strength_by_key.get((previous_date, theme_id), {}),
                    high=False,
                    ended=_theme_ended(active_ends, theme_id, date),
                )
                day_rows.append(row)
                high_map[code] = False

        # 补涨许可：主线题材龙头未退潮
        theme_leader_state: dict[str, str | None] = {}
        for row in day_rows:
            theme_id = row["theme_id"]
            if not theme_id or theme_id in theme_leader_state:
                continue
            leader_code = _text(strength_by_key.get((date, theme_id), {}).get("leader_code"))
            leader_row = next(
                (
                    item
                    for item in day_rows
                    if item["code"] == leader_code and item["theme_id"] == theme_id
                ),
                None,
            )
            if leader_row is not None:
                theme_leader_state[theme_id] = leader_row["state"]
            elif leader_code and leader_code in state_map:
                theme_leader_state[theme_id] = state_map[leader_code]
            else:
                theme_leader_state[theme_id] = row["state"]
        for row in day_rows:
            tier = _text(tier_by_key.get((date, row["theme_id"])))
            leader_state = theme_leader_state.get(row["theme_id"])
            catch_up = bool(tier == TIER_MAINLINE and leader_state != STATE_RETREAT)
            row["evidence_json"]["catch_up_allowed"] = catch_up

        for row in day_rows:
            code = row["code"]
            state_map[code] = row["state"]
            stage_map[code] = int(row["stage_days"])
            rows.append(row)

    if not rows:
        return _empty(LIFECYCLE_COLS)
    out = pd.DataFrame(rows)
    out["evidence_json"] = out["evidence_json"].map(
        lambda value: json.dumps(value, ensure_ascii=False)
    )
    out = out[LIFECYCLE_COLS].sort_values(
        ["date", "code"], kind="stable"
    ).reset_index(drop=True)
    return out


def lifecycle_snapshot(df: pd.DataFrame, date=None) -> dict[str, Any]:
    """返回当日聚焦龙头列表，供 API/驾驶舱使用。"""
    if df is None or df.empty:
        return {"date": str(date)[:10] if date is not None else "", "dragons": []}
    target = str(date)[:10] if date is not None else str(df["date"].max())[:10]
    day = df[df["date"].astype(str).str[:10] == target]
    if day.empty:
        return {"date": target, "dragons": []}
    dragons = []
    for rec in day.to_dict("records"):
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
        dragons.append(item)
    return {"date": target, "dragons": dragons}


# ---------------------------------------------------------------------------
# DB 入口
# ---------------------------------------------------------------------------
def _query(db, sql: str, params: tuple) -> pd.DataFrame:
    try:
        frame = db.query(sql, params)
        return pd.DataFrame() if frame is None else frame
    except Exception as exc:  # noqa: BLE001 - 空表/缺表时返回空结果
        log.warning("读取龙头生命周期输入失败: %s", exc)
        return pd.DataFrame()


def _load_start(db, start_iso: str, warmup_days: int) -> str:
    if warmup_days <= 0:
        return start_iso
    for sql in (
        "SELECT DISTINCT date FROM trade_calendar WHERE date < ? ORDER BY date DESC LIMIT ?",
        "SELECT DISTINCT date FROM stock_daily_features WHERE date < ? ORDER BY date DESC LIMIT ?",
        "SELECT DISTINCT date FROM daily_bars WHERE date < ? ORDER BY date DESC LIMIT ?",
    ):
        try:
            frame = db.query(sql, (start_iso, warmup_days))
            if frame is not None and not frame.empty:
                return min(str(value)[:10] for value in frame["date"].tolist())
        except Exception as exc:  # noqa: BLE001 - 辅助表缺失时退化
            log.warning("读取龙头生命周期 warmup 日期失败: %s", exc)
    return start_iso


def _candidate_codes(
    roles: pd.DataFrame,
    strength: pd.DataFrame,
    features: pd.DataFrame,
    mainline: pd.DataFrame,
) -> set[str]:
    codes: set[str] = set()
    dragons = select_dragons(roles, strength, features, mainline)
    if not dragons.empty:
        codes.update(str(code) for code in dragons["code"].tolist())
    mainline_keys = {
        (_text(row["date"]), _text(row["theme_id"]))
        for row in mainline[mainline["tier"].map(_text) == TIER_MAINLINE].to_dict("records")
    }
    for (date, theme_id), group in roles.groupby(["date", "theme_id"], sort=False):
        if (_text(date), _text(theme_id)) not in mainline_keys:
            continue
        best = min(group.to_dict("records"), key=_role_order)
        codes.add(str(best["code"]))
    for row in strength.to_dict("records"):
        code = _norm_code(row.get("leader_code"))
        if code:
            codes.add(code)
    return codes


def _anomaly_map(
    db,
    codes: set[str],
    features: pd.DataFrame,
    load_start: str,
    end_iso: str,
) -> dict[tuple[str, str], dict]:
    bars = _query(
        db,
        "SELECT date, code, close, pct_chg FROM daily_bars WHERE date BETWEEN ? AND ?",
        (load_start, end_iso),
    )
    index = _query(
        db,
        "SELECT date, code, pct_chg FROM index_bars WHERE date BETWEEN ? AND ?",
        (load_start, end_iso),
    )
    if not index.empty:
        codes_index = index["code"].astype(str)
        preferred = index[codes_index.eq("sh000001")]
        index = (preferred if not preferred.empty else index[codes_index.eq(codes_index.iloc[0])])
    rules = load_rules()
    name_map = {}
    if not features.empty and "code" in features.columns and "name" in features.columns:
        names = features[["code", "name"]].drop_duplicates("code")
        name_map = {
            _norm_code(row["code"]): _text(row["name"])
            for row in names.to_dict("records")
        }

    bars_by_code: dict[str, pd.DataFrame] = {}
    if not bars.empty:
        frame = bars.copy()
        frame["code"] = frame["code"].astype(str).map(_norm_code)
        bars_by_code = {
            str(code): group[["date", "code", "close", "pct_chg"]]
            for code, group in frame.groupby("code", sort=False)
        }

    out: dict[tuple[str, str], dict] = {}
    for code in sorted(codes):
        sub = bars_by_code.get(code)
        if sub is None or sub.empty:
            sub = features[
                features["code"].astype(str).map(_norm_code).eq(code)
            ][["date", "code", "close", "pct_chg"]]
        if sub.empty:
            continue
        frame = compute_anomaly(sub, index, rules, code, name_map.get(code, ""))
        for row in frame.to_dict("records"):
            out[(str(row["date"])[:10], code)] = row
    return out


def _dual_frame(
    roles: pd.DataFrame,
    features: pd.DataFrame,
    reasons: pd.DataFrame,
    strength: pd.DataFrame,
    market: pd.DataFrame,
    load_start: str,
    end_iso: str,
) -> pd.DataFrame:
    parsed: list[dict] = []
    missing: list[dict] = []
    for row in roles.to_dict("records"):
        metrics = _parse_json(row.get("metrics_json"))
        money = _num_or_nan(metrics.get("money_score"))
        sector = _num_or_nan(metrics.get("sector_score"))
        item = {
            "date": str(row["date"])[:10],
            "code": _norm_code(row["code"]),
            "theme_id": _text(row["theme_id"]),
            "money_score": money,
            "sector_score": sector,
            "quadrant": _text(metrics.get("quadrant")),
        }
        parsed.append(item)
        if np.isnan(money) or np.isnan(sector):
            missing.append(item)
    if not missing:
        return pd.DataFrame(parsed, columns=_DUAL_COLS)

    money_df = compute_money_scores(features, reasons, load_start, end_iso)
    sector_df = compute_sector_scores(strength, market, reasons, load_start, end_iso)
    money_map = {
        (str(row["date"])[:10], _norm_code(row["code"])): _num_or_nan(row["money_score"])
        for row in money_df.to_dict("records")
    }
    sector_map = {
        (str(row["date"])[:10], _text(row["theme_id"])): _num_or_nan(row["sector_score"])
        for row in sector_df.to_dict("records")
    }
    for item in missing:
        key = (item["date"], item["code"])
        theme_key = (item["date"], item["theme_id"])
        if np.isnan(item["money_score"]):
            item["money_score"] = money_map.get(key, np.nan)
        if np.isnan(item["sector_score"]):
            item["sector_score"] = sector_map.get(theme_key, np.nan)
        if (
            not item["quadrant"]
            and not np.isnan(item["money_score"])
            and not np.isnan(item["sector_score"])
        ):
            item["quadrant"] = quadrant(item["money_score"], item["sector_score"])
    return pd.DataFrame(parsed, columns=_DUAL_COLS)


def rebuild_leader_lifecycle(
    db,
    start: str,
    end: str,
    warmup_days: int = 40,
) -> dict[str, Any]:
    """读取 v2 表重算龙头生命周期并幂等写入 ``leader_lifecycle_daily``。"""
    start_iso = to_date(start).isoformat()
    end_iso = to_date(end).isoformat()
    if start_iso > end_iso:
        start_iso, end_iso = end_iso, start_iso
    load_start = _load_start(db, start_iso, warmup_days)

    features = _query(
        db,
        "SELECT date, code, name, close, open, high, low, amount, pct_chg, boards, is_zt, "
        "is_broken, turnover, auction_pct, auction_amount_ratio "
        "FROM stock_daily_features WHERE date BETWEEN ? AND ?",
        (load_start, end_iso),
    )
    roles = _query(
        db,
        "SELECT date, theme_id, code, name, role, role_rank, metrics_json "
        "FROM theme_role_daily WHERE date BETWEEN ? AND ?",
        (load_start, end_iso),
    )
    strength = _query(
        db,
        "SELECT date, theme_id, theme_name, zt_count, broken_count, zt_1, zt_2, zt_3, "
        "zt_4plus, rs_5d, theme_amount, max_board, persistence, leader_code, "
        "leader_broken FROM theme_strength_daily WHERE date BETWEEN ? AND ?",
        (load_start, end_iso),
    )
    mainline = _query(
        db,
        "SELECT date, theme_id, tier FROM theme_mainline_daily WHERE date BETWEEN ? AND ?",
        (load_start, end_iso),
    )
    reasons = _query(
        db,
        "SELECT date, code, seal_amount, first_seal_time, open_count, float_market_cap, "
        "limit_type, boards_desc, primary_theme_id "
        "FROM stock_limit_reason WHERE date BETWEEN ? AND ?",
        (load_start, end_iso),
    )
    market = _query(
        db,
        "SELECT date, total_amount FROM market_daily WHERE date BETWEEN ? AND ?",
        (load_start, end_iso),
    )
    identities = _query(
        db,
        "SELECT date, theme_id, code, identities, leader_state FROM stock_identity_daily "
        "WHERE date BETWEEN ? AND ?",
        (load_start, end_iso),
    )
    theme_ends = _query(
        db,
        "SELECT date, theme_id, end_date, exit_only_until FROM theme_end_daily "
        "WHERE date BETWEEN ? AND ?",
        (load_start, end_iso),
    )

    db.execute(
        "DELETE FROM leader_lifecycle_daily WHERE date BETWEEN ? AND ?",
        (start_iso, end_iso),
    )
    if roles.empty or features.empty:
        log.info("%s ~ %s 龙头生命周期重建：输入为空，跳过写入", start_iso, end_iso)
        return {"rows": 0, "dates": 0, "dragons": []}

    role_input = _normalize_roles(roles)
    strength_input = _normalize_strength(strength)
    mainline_input = _normalize_mainline(mainline)
    feature_input = _normalize_features(features)

    codes = _candidate_codes(role_input, strength_input, feature_input, mainline_input)
    anomaly_map = _anomaly_map(db, codes, feature_input, load_start, end_iso)
    dual = _dual_frame(
        role_input, features, reasons, strength, market, load_start, end_iso
    )

    out = build_lifecycle(
        features,
        roles,
        strength,
        mainline,
        reasons,
        dual,
        anomaly_map,
        start_iso,
        end_iso,
        theme_ends=theme_ends,
    )
    if out.empty:
        return {"rows": 0, "dates": 0, "dragons": []}

    # 合并多标签定位与题材终结信息
    active_ends = _active_theme_ends(theme_ends)
    identity_by_key = {
        (str(row["date"])[:10], _norm_code(row["code"]), _text(row["theme_id"])): row
        for row in identities.to_dict("records")
    }
    records: list[dict] = []
    for row in out.to_dict("records"):
        date = str(row["date"])[:10]
        code = _norm_code(row["code"])
        theme_id = _text(row["theme_id"])
        identity = identity_by_key.get((date, code, theme_id))
        if identity is not None:
            row["identities"] = _text(identity.get("identities")) or row.get("identities", "")
            leader_state = _text(identity.get("leader_state"))
            if leader_state:
                row["dragon_state"] = leader_state
        if not _text(row.get("dragon_state")):
            row["dragon_state"] = _text(row.get("state"))
        ended = _theme_ended(active_ends, theme_id, date)
        row["theme_ended"] = bool(ended)
        row["exit_hint"] = "题材已终结，反抽即离场" if ended else ""
        records.append(row)
    out = pd.DataFrame(records, columns=LIFECYCLE_COLS)

    written = db.upsert("leader_lifecycle_daily", out, LIFECYCLE_COLS)
    dates = int(out["date"].nunique())
    snapshot = lifecycle_snapshot(out, end_iso)
    log.info(
        "%s ~ %s 龙头生命周期重建：%d 行，%d 个交易日",
        start_iso, end_iso, written, dates,
    )
    return {"rows": written, "dates": dates, "dragons": snapshot["dragons"]}
