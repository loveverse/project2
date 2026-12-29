"""题材龙头结构：启动期定龙头，输出题材龙/情绪龙/趋势龙/补涨龙。

口径（对齐 ``fix-dragon-anchoring-and-regulation`` spec「题材龙头结构」）：
- 每个 ``date × theme`` 从 ``cycle_stats`` 的启动期 seed 出发确定题材龙；
- seed 满足小中盘、游资连板、首封早、监管前跌停少等条件时同时标记情绪龙；
- 启动窗口内（``appear_lag <= 2``）的容量核心满足均线多头/回撤小/大市值大成交额
  时标记趋势龙；情绪龙与趋势龙互斥，同一题材最多各一只；
- 龙头分歧后出现且高度未超过原龙头的成员标记补涨，补涨中高度最高者为补涨龙；
- 二者同时成立 → ``leader_mode=双龙头``，只有其一 → ``单龙头``，都没有 → ``无龙头``。

纯函数 ``classify_leader_structure`` 不读写库；``rebuild_theme_roles`` 负责读库调用。
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd

from qd.features.ladder import first_seal_minutes

ROLE_ANCHOR = "锚定/监管"
ROLE_THEME = "题材龙"
ROLE_EMOTION = "情绪龙"
ROLE_THEME_EMOTION = "题材龙/情绪龙"
ROLE_TREND = "趋势龙"
ROLE_SUPPLEMENT = "补涨龙"
ROLE_CATCHUP = "补涨"

LEADER_MODE_DOUBLE = "双龙头"
LEADER_MODE_SINGLE = "单龙头"
LEADER_MODE_NONE = "无龙头"

ROLE_RANK = {
    ROLE_ANCHOR: 0,
    ROLE_THEME: 1,
    ROLE_EMOTION: 1,
    ROLE_THEME_EMOTION: 1,
    ROLE_TREND: 2,
    ROLE_SUPPLEMENT: 3,
    ROLE_CATCHUP: 5,
}

LEADER_STRUCTURE_COLS = [
    "date", "theme_id", "theme_name", "code", "name", "role", "role_rank", "leader_mode",
    "evidence_json", "appear_date", "appear_phase", "cycle_peak_boards", "cycle_zt_count",
    "cycle_dt_pre_reg", "reg_state", "is_black_room", "trade_forbidden",
    "appear_lag", "is_launch_leader", "is_supplement", "height_exceeds_incumbent",
    "is_arbitrage", "cycle_dt_count", "cycle_max_drawdown", "incumbent_code",
    "incumbent_peak_boards", "cycle_start_date", "cycle_id", "anchor_health",
]

PHASE_LAUNCH = "启动期"
PHASE_DIVERGENCE = "分歧期"
PHASE_CONTINUE = "延续期"
PHASE_RETREAT = "退潮期"

TIER_MAINLINE = "主线"
TIER_ROTATION = "轮动"
STRONG_TIERS = (TIER_MAINLINE, TIER_ROTATION)

# 龙头阈值优先读取知识库；配置缺失或非法时回退内置默认值。
try:
    from qd.features.playbook import thresholds as _playbook_thresholds

    _THRESHOLDS = _playbook_thresholds()
except Exception:  # noqa: BLE001 - 知识库缺失不应阻断特征构建
    _THRESHOLDS = {}

# 情绪龙阈值
EMOTION_MAX_CAP = float(_THRESHOLDS.get("emotion_max_cap", 150e8))
EMOTION_MIN_TURNOVER = float(_THRESHOLDS.get("emotion_min_turnover", 8.0))
EMOTION_MAX_DT_PRE_REG = int(_THRESHOLDS.get("emotion_max_dt_pre_reg", 1))
EARLY_SEAL_MINUTES = 600.0  # 10:00

# 趋势龙阈值
TREND_MAX_DRAWDOWN = float(_THRESHOLDS.get("trend_max_drawdown", 0.18))
TREND_MIN_AMOUNT_5D = float(_THRESHOLDS.get("trend_min_amount_5d", 3e8))
TREND_MIN_CAP = float(_THRESHOLDS.get("trend_min_cap", 80e8))
TREND_MIN_TURNOVER = float(_THRESHOLDS.get("trend_min_turnover", 3.0))
TREND_MAX_TURNOVER = float(_THRESHOLDS.get("trend_max_turnover", 20.0))
TREND_ACCEL_GAIN = float(_THRESHOLDS.get("trend_accel_gain", 0.50))

# 强题材：当日或周期内曾达到 5 家涨停
STRONG_THEME_ZT = int(_THRESHOLDS.get("strong_theme_zt", 5))
SUPPLEMENT_LIMIT = 10

_STAT_COLS = [
    "date", "theme_id", "code", "theme_launch_date", "appear_date", "appear_lag",
    "appear_phase", "leader_divergence_date", "is_launch_leader", "is_supplement",
    "height_exceeds_incumbent", "cycle_peak_boards", "cycle_zt_count", "cycle_dt_count",
    "cycle_dt_pre_reg", "cycle_max_drawdown", "is_arbitrage", "incumbent_code",
    "incumbent_peak_boards",
]
_FEATURE_COLS = [
    "date", "code", "name", "close", "amount", "turnover", "boards", "is_zt", "pct_chg",
]
_REASON_COLS = ["date", "code", "seal_amount", "first_seal_time", "float_market_cap"]
_STRENGTH_COLS = ["date", "theme_id", "theme_name", "zt_count", "max_board"]
_MAINLINE_COLS = ["date", "theme_id", "tier"]
_REG_COLS = [
    "date", "code", "reg_state", "is_black_room", "trade_forbidden", "anchor_health",
]
_END_COLS = ["theme_id", "end_date", "exit_only_until"]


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


def _int(value) -> int:
    return int(_num(value))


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


def _empty() -> pd.DataFrame:
    return pd.DataFrame(columns=LEADER_STRUCTURE_COLS)


def _minutes(value) -> float | None:
    return first_seal_minutes(value)


# ---------------------------------------------------------------------------
# 输入标准化
# ---------------------------------------------------------------------------
def _normalize_stats(cycle_stats: pd.DataFrame | None) -> pd.DataFrame:
    if cycle_stats is None or cycle_stats.empty or not {
        "date", "theme_id", "code"
    }.issubset(cycle_stats.columns):
        return pd.DataFrame(columns=_STAT_COLS)
    df = cycle_stats.copy()
    for col, default in (
        ("theme_launch_date", ""), ("appear_date", ""), ("appear_lag", np.nan),
        ("appear_phase", ""), ("leader_divergence_date", ""), ("is_launch_leader", False),
        ("is_supplement", False), ("height_exceeds_incumbent", False),
        ("cycle_peak_boards", 0), ("cycle_zt_count", 0), ("cycle_dt_count", 0),
        ("cycle_dt_pre_reg", 0), ("cycle_max_drawdown", 0.0), ("is_arbitrage", False),
        ("incumbent_code", ""), ("incumbent_peak_boards", 0),
    ):
        if col not in df.columns:
            df[col] = default
    df["date"] = df["date"].map(_date_text)
    df["theme_id"] = df["theme_id"].map(_text)
    df["code"] = df["code"].map(_norm_code)
    for col in ("theme_launch_date", "appear_date", "leader_divergence_date", "incumbent_code"):
        df[col] = df[col].map(_date_text)
    df["appear_phase"] = df["appear_phase"].map(_text)
    for col in ("is_launch_leader", "is_supplement", "height_exceeds_incumbent", "is_arbitrage"):
        df[col] = df[col].map(_truthy)
    for col in (
        "cycle_peak_boards", "cycle_zt_count", "cycle_dt_count", "cycle_dt_pre_reg",
        "incumbent_peak_boards",
    ):
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0).astype(int)
    df["appear_lag"] = pd.to_numeric(df["appear_lag"], errors="coerce")
    df["cycle_max_drawdown"] = pd.to_numeric(
        df["cycle_max_drawdown"], errors="coerce"
    ).fillna(0.0)
    df = df[df["date"].ne("") & df["theme_id"].ne("") & df["code"].ne("")]
    return df.drop_duplicates(["date", "theme_id", "code"], keep="last").reset_index(drop=True)[
        _STAT_COLS
    ]


def _normalize_features(features: pd.DataFrame | None) -> pd.DataFrame:
    if features is None or features.empty or not {"date", "code"}.issubset(features.columns):
        return pd.DataFrame(columns=_FEATURE_COLS)
    df = features.copy()
    for col, default in (
        ("name", ""), ("close", np.nan), ("amount", 0.0), ("turnover", 0.0),
        ("boards", 0.0), ("is_zt", False), ("pct_chg", 0.0),
    ):
        if col not in df.columns:
            df[col] = default
    df["date"] = df["date"].map(_date_text)
    df["code"] = df["code"].map(_norm_code)
    df["name"] = df["name"].map(_text)
    for col in ("close", "amount", "turnover", "boards", "pct_chg"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df["is_zt"] = df["is_zt"].map(_truthy)
    df = df[df["date"].ne("") & df["code"].ne("")]
    return df.drop_duplicates(["date", "code"], keep="last").reset_index(drop=True)[_FEATURE_COLS]


def _normalize_reasons(reasons: pd.DataFrame | None) -> pd.DataFrame:
    if reasons is None or reasons.empty or not {"date", "code"}.issubset(reasons.columns):
        return pd.DataFrame(columns=_REASON_COLS)
    df = reasons.copy()
    for col, default in (
        ("seal_amount", 0.0), ("first_seal_time", ""), ("float_market_cap", 0.0),
    ):
        if col not in df.columns:
            df[col] = default
    df["date"] = df["date"].map(_date_text)
    df["code"] = df["code"].map(_norm_code)
    df["first_seal_time"] = df["first_seal_time"].map(_text)
    for col in ("seal_amount", "float_market_cap"):
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0.0)
    df = df[df["date"].ne("") & df["code"].ne("")]
    return df.drop_duplicates(["date", "code"], keep="last").reset_index(drop=True)[_REASON_COLS]


def _normalize_strength(strength: pd.DataFrame | None) -> pd.DataFrame:
    if strength is None or strength.empty or not {"date", "theme_id"}.issubset(strength.columns):
        return pd.DataFrame(columns=_STRENGTH_COLS)
    df = strength.copy()
    for col, default in (("theme_name", ""), ("zt_count", 0.0), ("max_board", 0.0)):
        if col not in df.columns:
            df[col] = default
    df["date"] = df["date"].map(_date_text)
    df["theme_id"] = df["theme_id"].map(_text)
    df["theme_name"] = df["theme_name"].map(_text)
    for col in ("zt_count", "max_board"):
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0.0)
    df = df[df["date"].ne("") & df["theme_id"].ne("")]
    return df.drop_duplicates(["date", "theme_id"], keep="last").reset_index(drop=True)[
        _STRENGTH_COLS
    ]


def _normalize_mainline(mainline: pd.DataFrame | None) -> pd.DataFrame:
    if mainline is None or mainline.empty or not {"date", "theme_id"}.issubset(mainline.columns):
        return pd.DataFrame(columns=_MAINLINE_COLS)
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


def _normalize_regulation(regulation: pd.DataFrame | None) -> pd.DataFrame:
    if regulation is None or regulation.empty or not {"date", "code"}.issubset(regulation.columns):
        return pd.DataFrame(columns=_REG_COLS)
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
    return df.drop_duplicates(["date", "code"], keep="last").reset_index(drop=True)[_REG_COLS]


def _normalize_theme_ends(theme_ends: pd.DataFrame | None) -> pd.DataFrame:
    if theme_ends is None or theme_ends.empty or not {"theme_id", "end_date"}.issubset(
        theme_ends.columns
    ):
        return pd.DataFrame(columns=_END_COLS)
    df = theme_ends.copy()
    if "exit_only_until" not in df.columns:
        df["exit_only_until"] = ""
    df["theme_id"] = df["theme_id"].map(_text)
    df["end_date"] = df["end_date"].map(_date_text)
    df["exit_only_until"] = df["exit_only_until"].map(_date_text)
    df = df[df["theme_id"].ne("") & df["end_date"].ne("")]
    return df.drop_duplicates(["theme_id", "end_date"], keep="last").reset_index(drop=True)[
        _END_COLS
    ]


def _theme_ended(ends: pd.DataFrame, theme_id: str, date: str) -> bool:
    if ends.empty:
        return False
    rows = ends[ends["theme_id"] == theme_id]
    for row in rows.to_dict("records"):
        end_date = _text(row.get("end_date"))
        exit_until = _text(row.get("exit_only_until"))
        if not end_date or date < end_date:
            continue
        if exit_until and date > exit_until:
            continue
        return True
    return False


# ---------------------------------------------------------------------------
# 指标工具
# ---------------------------------------------------------------------------
def _feature_index(features: pd.DataFrame) -> dict[str, dict[str, dict]]:
    out: dict[str, dict[str, dict]] = {}
    for row in features.to_dict("records"):
        out.setdefault(str(row["code"]), {})[str(row["date"])] = row
    return out


def _history_rows(
    by_code: dict[str, dict[str, dict]], code: str, date: str, limit: int
) -> list[dict]:
    series = by_code.get(code, {})
    dates = sorted(item for item in series if item <= date)
    return [series[item] for item in dates[-limit:]] if dates else []


def _mean_field(rows: list[dict], field: str) -> float:
    values = [_num(row.get(field), np.nan) for row in rows]
    values = [value for value in values if not np.isnan(value)]
    return float(np.mean(values)) if values else np.nan


def _latest_cap(
    code: str,
    date: str,
    reason_by_code: dict[str, dict[str, dict]],
    by_code: dict[str, dict[str, dict]],
) -> float:
    """取最近一次可用的流通市值；缺失时用当日成交额/换手估算。"""
    series = reason_by_code.get(code, {})
    for item in sorted((value for value in series if value <= date), reverse=True):
        cap = _num(series[item].get("float_market_cap"))
        if cap > 0:
            return cap
    feature = by_code.get(code, {}).get(date, {})
    amount = _num(feature.get("amount"))
    turnover = _num(feature.get("turnover"))
    if amount > 0 and turnover > 0:
        return amount / (turnover / 100.0)
    return 0.0


def _cycle_mean_turnover(
    by_code: dict[str, dict[str, dict]], code: str, start: str, date: str
) -> float:
    series = by_code.get(code, {})
    values = [
        _num(series[item].get("turnover"))
        for item in series
        if start <= item <= date and _num(series[item].get("turnover")) > 0
    ]
    return float(np.mean(values)) if values else 0.0


def _seal_early(
    code: str, appear_date: str, reason_by_key: dict[tuple[str, str], dict]
) -> bool:
    if not appear_date:
        return False
    rec = reason_by_key.get((appear_date, code))
    if rec is None:
        return False
    minutes = _minutes(rec.get("first_seal_time"))
    return minutes is not None and minutes <= EARLY_SEAL_MINUTES


def _ma_detail(
    by_code: dict[str, dict[str, dict]], code: str, date: str
) -> tuple[bool, dict]:
    """最近 5 日 close>MA5>MA10>MA20，或最近 10 日 80% 收盘在 MA10 上方。"""
    series = by_code.get(code, {})
    closes = [
        _num(series[item].get("close"), np.nan)
        for item in sorted(item for item in series if item <= date)
    ]
    closes = [value for value in closes if not np.isnan(value)]
    if len(closes) < 10:
        return False, {"reason": "收盘价不足 10 个交易日"}
    close_series = pd.Series(closes, dtype="float64")
    ma5 = close_series.rolling(5).mean().iloc[-1]
    ma10 = close_series.rolling(10).mean().iloc[-1]
    ma20 = close_series.rolling(20).mean().iloc[-1] if len(closes) >= 20 else np.nan
    last = float(close_series.iloc[-1])
    aligned = (
        not np.isnan(ma20) and last > ma5 > ma10 > ma20
    )
    above_ratio = float((close_series.tail(10) > close_series.rolling(10).mean().tail(10)).mean())
    detail = {
        "close": round(last, 3),
        "ma5": None if np.isnan(ma5) else round(float(ma5), 3),
        "ma10": None if np.isnan(ma10) else round(float(ma10), 3),
        "ma20": None if np.isnan(ma20) else round(float(ma20), 3),
        "above_ma10_ratio_10d": round(above_ratio, 3),
    }
    return bool(aligned or above_ratio >= 0.8), detail


def _cycle_gain(
    by_code: dict[str, dict[str, dict]], code: str, start: str, date: str
) -> float:
    series = by_code.get(code, {})
    current = _num(series.get(date, {}).get("close"), np.nan)
    if np.isnan(current) or current <= 0:
        return np.nan
    prior_dates = sorted(item for item in series if item < start)
    if prior_dates:
        base = _num(series[prior_dates[-1]].get("close"), np.nan)
    else:
        base_rows = sorted(item for item in series if item <= date)
        base = _num(series[base_rows[0]].get("close"), np.nan) if base_rows else np.nan
    if np.isnan(base) or base <= 0:
        return np.nan
    return float(current / base - 1.0)


def _theme_cycle_zt(strength: pd.DataFrame, theme_id: str, start: str, date: str) -> float:
    if strength.empty:
        return 0.0
    rows = strength[
        (strength["theme_id"] == theme_id)
        & (strength["date"] >= start)
        & (strength["date"] <= date)
    ]
    return float(rows["zt_count"].max()) if not rows.empty else 0.0


def _theme_strong(theme_zt: float, cycle_zt: float, tier: str) -> bool:
    return theme_zt >= STRONG_THEME_ZT or cycle_zt >= STRONG_THEME_ZT or tier in STRONG_TIERS


def _reg_of(
    reg_by_key: dict[tuple[str, str], dict], date: str, code: str
) -> dict:
    return reg_by_key.get((date, code), {})


# ---------------------------------------------------------------------------
# 主函数
# ---------------------------------------------------------------------------
def classify_leader_structure(
    roles: pd.DataFrame | None,
    features: pd.DataFrame | None,
    membership: pd.DataFrame | None,
    strength: pd.DataFrame | None,
    mainline: pd.DataFrame | None,
    cycle_stats: pd.DataFrame | None,
    reasons: pd.DataFrame | None,
    regulation: pd.DataFrame | None = None,
    theme_ends: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """输出 ``date × theme × code`` 的龙头结构行（题材龙/情绪龙/趋势龙/补涨）。"""
    del roles, membership  # 角色/归属已在 cycle_stats 的 seed 中体现，保持签名完整
    stats = _normalize_stats(cycle_stats)
    feat = _normalize_features(features)
    if stats.empty or feat.empty:
        return _empty()

    reason_df = _normalize_reasons(reasons)
    strength_df = _normalize_strength(strength)
    mainline_df = _normalize_mainline(mainline)
    reg_df = _normalize_regulation(regulation)
    ends = _normalize_theme_ends(theme_ends)

    by_code = _feature_index(feat)
    reason_by_key = {
        (str(row["date"]), str(row["code"])): row for row in reason_df.to_dict("records")
    }
    reason_by_code: dict[str, dict[str, dict]] = {}
    for row in reason_df.to_dict("records"):
        reason_by_code.setdefault(str(row["code"]), {})[str(row["date"])] = row
    reg_by_key = {
        (str(row["date"]), str(row["code"])): row for row in reg_df.to_dict("records")
    }
    strength_by_key = {
        (str(row["date"]), str(row["theme_id"])): row
        for row in strength_df.to_dict("records")
    }
    tier_by_key = {
        (str(row["date"]), str(row["theme_id"])): str(row["tier"])
        for row in mainline_df.to_dict("records")
    }

    records: list[dict] = []
    for (date, theme_id), group in stats.groupby(["date", "theme_id"], sort=True):
        date = str(date)
        theme_id = str(theme_id)
        if _theme_ended(ends, theme_id, date):
            continue

        rows = group.to_dict("records")
        cycle_start = next(
            (
                _date_text(row.get("theme_launch_date"))
                for row in rows
                if _date_text(row.get("theme_launch_date"))
            ),
            date,
        )
        theme_name = _text(
            strength_by_key.get((date, theme_id), {}).get("theme_name")
        ) or theme_id
        strength_row = strength_by_key.get((date, theme_id), {})
        theme_zt = _num(strength_row.get("zt_count"))
        tier = tier_by_key.get((date, theme_id), "")
        cycle_zt = _theme_cycle_zt(strength_df, theme_id, cycle_start, date)

        # 1) seed：启动期龙头；多只时周期峰值最高、出现最早
        seed_pool = [
            row
            for row in rows
            if _truthy(row.get("is_launch_leader")) and not _truthy(row.get("is_arbitrage"))
        ]
        if not seed_pool:
            incumbent = {
                _text(row.get("incumbent_code")) for row in rows if _text(row.get("incumbent_code"))
            }
            seed_pool = [
                row
                for row in rows
                if _text(row.get("code")) in incumbent and not _truthy(row.get("is_arbitrage"))
            ]
        if not seed_pool:
            continue
        seed = min(
            seed_pool,
            key=lambda row: (
                -_int(row.get("cycle_peak_boards")),
                _date_text(row.get("appear_date")) or "9999-12-31",
                _text(row.get("code")),
            ),
        )
        seed_code = _text(seed.get("code"))
        seed_cap = _latest_cap(seed_code, date, reason_by_code, by_code)
        seed_turnover = _cycle_mean_turnover(by_code, seed_code, cycle_start, date)
        seed_early = (
            _date_text(seed.get("appear_date")) == cycle_start
            or _seal_early(seed_code, _date_text(seed.get("appear_date")), reason_by_key)
        )
        seed_reg = _reg_of(reg_by_key, date, seed_code)
        seed_forbidden = _truthy(seed_reg.get("trade_forbidden"))
        emotion_ok = (
            _int(seed.get("cycle_peak_boards")) >= 3
            and (theme_zt >= 3 or tier in STRONG_TIERS)
            and seed_cap > 0
            and seed_cap <= EMOTION_MAX_CAP
            and seed_turnover >= EMOTION_MIN_TURNOVER
            and seed_early
            and _int(seed.get("cycle_dt_pre_reg")) <= EMOTION_MAX_DT_PRE_REG
            and not _truthy(seed.get("is_arbitrage"))
        )
        if seed_forbidden:
            seed_role = ROLE_ANCHOR
        elif emotion_ok:
            seed_role = ROLE_THEME_EMOTION
        else:
            seed_role = ROLE_THEME

        # 2) 趋势龙：启动窗口内容量核心，与情绪龙互斥（本实现天然排除 seed）
        trend_ok_theme = _theme_strong(theme_zt, cycle_zt, tier)
        trend_candidates: list[tuple[dict, dict]] = []
        for row in rows:
            code = _text(row.get("code"))
            if code == seed_code or _truthy(row.get("is_supplement")):
                continue
            if _truthy(row.get("is_arbitrage")):
                continue
            if _text(row.get("appear_phase")) != PHASE_LAUNCH:
                continue
            lag = _num(row.get("appear_lag"), np.nan)
            if np.isnan(lag) or lag > 2:
                continue
            if not trend_ok_theme:
                continue
            peak = _int(row.get("cycle_peak_boards"))
            gain = _cycle_gain(by_code, code, cycle_start, date)
            peak_ok = peak <= 2 or (
                peak <= 3 and not np.isnan(gain) and gain >= TREND_ACCEL_GAIN
            )
            if not peak_ok:
                continue
            if _int(row.get("cycle_zt_count")) < 2:
                continue
            ma_ok, ma_detail = _ma_detail(by_code, code, date)
            if not ma_ok:
                continue
            drawdown = _num(row.get("cycle_max_drawdown"))
            if drawdown > TREND_MAX_DRAWDOWN:
                continue
            last5 = _history_rows(by_code, code, date, 5)
            amount_5d = _mean_field(last5, "amount")
            if np.isnan(amount_5d) or amount_5d < TREND_MIN_AMOUNT_5D:
                continue
            cap = _latest_cap(code, date, reason_by_code, by_code)
            if cap < TREND_MIN_CAP:
                continue
            turnover_5d = _mean_field(last5, "turnover")
            if (
                np.isnan(turnover_5d)
                or turnover_5d < TREND_MIN_TURNOVER
                or turnover_5d > TREND_MAX_TURNOVER
            ):
                continue
            if _int(row.get("cycle_dt_pre_reg")) > 1:
                continue
            detail = {
                "code": code,
                "name": _text(by_code.get(code, {}).get(date, {}).get("name")),
                "peak_boards": peak,
                "zt_count": _int(row.get("cycle_zt_count")),
                "appear_date": _date_text(row.get("appear_date")),
                "appear_lag": int(lag),
                "cycle_gain": None if np.isnan(gain) else round(float(gain), 4),
                "avg_amount_5d": round(float(amount_5d), 2),
                "avg_turnover_5d": round(float(turnover_5d), 4),
                "float_market_cap": round(float(cap), 2),
                "max_drawdown": round(float(drawdown), 4),
                "ma": ma_detail,
                "trend_accelerating": bool(
                    peak <= 3
                    and not np.isnan(gain)
                    and gain >= 0.25
                    and _int(row.get("cycle_zt_count")) >= 2
                ),
                "reason": (
                    f"启动期 {int(lag)} 日、周期峰值 {peak} 板、5 日均额 "
                    f"{amount_5d / 1e8:.1f} 亿、回撤 {drawdown * 100:.1f}%"
                ),
            }
            trend_candidates.append((row, detail))
        trend_row: dict | None = None
        trend_detail: dict = {}
        if trend_candidates:
            # 同高度下优先涨停天数更多、成交额更大的容量核心（福莱 7 次 > 九阳 2 次）
            trend_row, trend_detail = min(
                trend_candidates,
                key=lambda item: (
                    -_int(item[0].get("cycle_zt_count")),
                    -_num(item[1].get("avg_amount_5d")),
                    -_num(item[1].get("float_market_cap")),
                    _text(item[1].get("code")),
                ),
            )

        # 3) 补涨：龙头首次分歧后出现且高度未超过原龙头；高度最高者为补涨龙
        # 出现在分歧之前（如襄阳轴承 10-22 < 大业分歧 10-26）的成员不是补涨。
        supplement_rows = [
            row
            for row in rows
            if _truthy(row.get("is_supplement"))
            and _text(row.get("appear_phase")) in (PHASE_DIVERGENCE, PHASE_CONTINUE)
            and _text(row.get("code")) != seed_code
            and (trend_row is None or _text(row.get("code")) != _text(trend_row.get("code")))
            and (
                not _date_text(row.get("leader_divergence_date"))
                or _date_text(row.get("appear_date"))
                >= _date_text(row.get("leader_divergence_date"))
            )
        ]
        supplement_rows.sort(
            key=lambda row: (
                -_int(row.get("cycle_peak_boards")),
                _date_text(row.get("appear_date")) or "9999-12-31",
                _text(row.get("code")),
            )
        )
        eligible_supplements = [
            row for row in supplement_rows if not _truthy(row.get("is_arbitrage"))
        ]
        supplement_leader = eligible_supplements[0] if eligible_supplements else None
        supplement_leader_code = (
            _text(supplement_leader.get("code")) if supplement_leader is not None else ""
        )

        leader_mode = LEADER_MODE_NONE
        if seed_code and trend_row is not None:
            leader_mode = LEADER_MODE_DOUBLE
        elif seed_code or trend_row is not None:
            leader_mode = LEADER_MODE_SINGLE

        evidence = {
            "leader_mode": leader_mode,
            "theme_zt_count": int(theme_zt),
            "theme_cycle_max_zt": int(cycle_zt),
            "tier": tier,
            "seed": {
                "code": seed_code,
                "role": seed_role,
                "peak_boards": _int(seed.get("cycle_peak_boards")),
                "zt_count": _int(seed.get("cycle_zt_count")),
                "appear_date": _date_text(seed.get("appear_date")),
                "appear_phase": _text(seed.get("appear_phase")),
                "appear_lag": None
                if pd.isna(_num(seed.get("appear_lag"), np.nan))
                else int(_num(seed.get("appear_lag"))),
                "dt_pre_reg": _int(seed.get("cycle_dt_pre_reg")),
                "reason": (
                    "启动期龙头"
                    + ("，进监管只锚定不交易" if seed_forbidden else "")
                ),
            },
            "emotion": {
                "qualified": bool(emotion_ok),
                "peak_boards": _int(seed.get("cycle_peak_boards")),
                "float_market_cap": round(float(seed_cap), 2),
                "avg_turnover": round(float(seed_turnover), 4),
                "first_seal_early": bool(seed_early),
                "dt_pre_reg": _int(seed.get("cycle_dt_pre_reg")),
            },
            "trend": (
                {"qualified": True, **trend_detail}
                if trend_row is not None
                else {"qualified": False, "reason": "无满足均线/回撤/成交额条件的启动期容量核心"}
            ),
            "supplement": {
                "leader": supplement_leader_code,
                "peak_boards": _int(supplement_leader.get("cycle_peak_boards"))
                if supplement_leader is not None
                else 0,
                "count": len(supplement_rows),
                "reason": "龙头分歧后出现且高度未超过原龙头，只能补涨",
            },
            "regulation": {
                "reg_state": _text(seed_reg.get("reg_state")),
                "is_black_room": _truthy(seed_reg.get("is_black_room")),
                "trade_forbidden": bool(seed_forbidden),
                "anchor_health": _text(seed_reg.get("anchor_health")),
            },
        }
        evidence_json = json.dumps(evidence, ensure_ascii=False)

        def _row(
            stat_row: dict, role: str, rank: int, name_override: str = ""
        ) -> dict:
            code = _text(stat_row.get("code"))
            reg = _reg_of(reg_by_key, date, code)
            return {
                "date": date,
                "theme_id": theme_id,
                "theme_name": theme_name,
                "code": code,
                "name": name_override
                or _text(by_code.get(code, {}).get(date, {}).get("name")),
                "role": role,
                "role_rank": rank,
                "leader_mode": leader_mode,
                "evidence_json": evidence_json,
                "appear_date": _date_text(stat_row.get("appear_date")),
                "appear_phase": _text(stat_row.get("appear_phase")),
                "cycle_peak_boards": _int(stat_row.get("cycle_peak_boards")),
                "cycle_zt_count": _int(stat_row.get("cycle_zt_count")),
                "cycle_dt_pre_reg": _int(stat_row.get("cycle_dt_pre_reg")),
                "reg_state": _text(reg.get("reg_state")),
                "is_black_room": _truthy(reg.get("is_black_room")),
                "trade_forbidden": _truthy(reg.get("trade_forbidden")),
                "appear_lag": _num(stat_row.get("appear_lag"), np.nan),
                "is_launch_leader": _truthy(stat_row.get("is_launch_leader")),
                "is_supplement": _truthy(stat_row.get("is_supplement")),
                "height_exceeds_incumbent": _truthy(
                    stat_row.get("height_exceeds_incumbent")
                ),
                "is_arbitrage": _truthy(stat_row.get("is_arbitrage")),
                "cycle_dt_count": _int(stat_row.get("cycle_dt_count")),
                "cycle_max_drawdown": round(_num(stat_row.get("cycle_max_drawdown")), 4),
                "incumbent_code": _text(stat_row.get("incumbent_code")),
                "incumbent_peak_boards": _int(stat_row.get("incumbent_peak_boards")),
                "cycle_start_date": cycle_start,
                "cycle_id": f"{theme_id}@{cycle_start}",
                "anchor_health": _text(reg.get("anchor_health")),
            }

        records.append(_row(seed, seed_role, ROLE_RANK[seed_role]))
        if trend_row is not None:
            records.append(_row(trend_row, ROLE_TREND, ROLE_RANK[ROLE_TREND]))
        if supplement_leader is not None:
            records.append(
                _row(supplement_leader, ROLE_SUPPLEMENT, ROLE_RANK[ROLE_SUPPLEMENT])
            )
        for row in supplement_rows[:SUPPLEMENT_LIMIT]:
            code = _text(row.get("code"))
            if code == supplement_leader_code:
                continue
            records.append(_row(row, ROLE_CATCHUP, ROLE_RANK[ROLE_CATCHUP]))

    if not records:
        return _empty()
    out = pd.DataFrame(records, columns=LEADER_STRUCTURE_COLS)
    out["appear_lag"] = pd.to_numeric(out["appear_lag"], errors="coerce")
    return out.sort_values(
        ["date", "theme_id", "role_rank", "code"], kind="stable"
    ).reset_index(drop=True)[LEADER_STRUCTURE_COLS]
