"""相对分位主线引擎。

口径：
- 综合分使用题材自身 60 日滚动分位（含当日，``min_samples=20``）+ 结构项：
  唯一涨停家数、最高板高度、持续性、板块 RS、当日集中度、龙头封单强度；
- 新题材历史不足 20 日时，用当日横截面分位 + 绝对下限兜底，置信度降为 ``low``，
  且不判为 ``主线``；
- 状态按 ``退潮 → 一日游 → 主线 → 轮动 → 观察`` 顺序判定，只使用 T 日及以前信息；
- 结果写入 ``theme_mainline_daily``，并用 ``UPDATE`` 刷新 ``market_daily`` 的
  ``reason_mainline_theme / reason_regime / reason_confidence``，不覆盖其它列。

纯函数 ``classify_mainline`` / ``market_summary`` 不读写库；``rebuild_mainline``
负责读库、向前多读 warmup 交易日并按区间幂等写入。
"""

from __future__ import annotations

import json
from typing import Any

import numpy as np
import pandas as pd

from qd.features.theme_rebuild import STRENGTH_COLS
from qd.logging import get_logger
from qd.utils.calendar import to_date

log = get_logger("features.mainline")

MAINLINE_COLS = [
    "date", "theme_id", "theme_name", "tier", "score", "percentile",
    "one_day_flag", "zt_count", "max_board", "rs_5d", "confidence", "evidence_json",
]
SUMMARY_COLS = ["date", "reason_mainline_theme", "reason_regime", "reason_confidence"]

WINDOW_MIN_SAMPLES = 20
SCORE_WEIGHT_ZT = 0.30
SCORE_WEIGHT_HEIGHT = 0.15
SCORE_WEIGHT_PERSISTENCE = 0.15
SCORE_WEIGHT_RS = 0.20
SCORE_WEIGHT_CONCENTRATION = 0.10
SCORE_WEIGHT_SEAL = 0.10

TIER_MAINLINE = "主线"
TIER_STARTUP = "启动"
TIER_ROTATION = "轮动"
TIER_ONE_DAY = "一日游"
TIER_RETREAT = "退潮"
TIER_WATCH = "观察"
REGIME_CHAOS = "混沌"

CONFIDENCE_LOW = "low"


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


def _json_value(value):
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if isinstance(value, (int, np.integer)):
        return int(value)
    if isinstance(value, (float, np.floating)):
        return round(float(value), 4)
    return str(value)


def _empty(cols: list[str]) -> pd.DataFrame:
    return pd.DataFrame(columns=cols)


# ---------------------------------------------------------------------------
# 输入标准化
# ---------------------------------------------------------------------------
def _normalize_strength(strength: pd.DataFrame | None) -> pd.DataFrame:
    if strength is None or strength.empty or "date" not in strength.columns:
        return _empty(STRENGTH_COLS)
    df = strength.copy()
    for col, default in (
        ("theme_id", ""), ("theme_name", ""), ("zt_count", 0.0), ("max_board", 0.0),
        ("zt_1_ratio", 0.0), ("zt_20cm", 0.0), ("rs_5d", np.nan), ("leader_seal", np.nan),
        ("theme_amount", 0.0),
        ("leader_broken", False), ("persistence", 0.0), ("confidence", CONFIDENCE_LOW),
    ):
        if col not in df.columns:
            df[col] = default
    df["date"] = df["date"].map(_date_text)
    df["theme_id"] = df["theme_id"].map(_text)
    df["theme_name"] = df["theme_name"].map(_text)
    for col in ("zt_count", "max_board", "zt_1_ratio", "zt_20cm", "persistence"):
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0.0)
    for col in ("rs_5d", "leader_seal"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df["leader_broken"] = df["leader_broken"].map(_truthy)
    df["confidence"] = df["confidence"].map(lambda v: _text(v).lower() or CONFIDENCE_LOW)
    df = df[df["date"].ne("") & df["theme_id"].ne("")]
    # L1 只作为大方向背景，风格标签与行业兜底不参与主线排名；主线与轮动只比较 L2 炒作题材。
    if "theme_level" in df.columns:
        level = df["theme_level"].fillna("").astype(str).str.upper()
        df = df[~level.isin(["L1", "STYLE", "INDUSTRY"])]
    # 行业兜底题材（IND_ 前缀）没有唯一主因，不属于炒作题材，禁止进入主线排名
    df = df[~df["theme_id"].astype(str).str.upper().str.startswith("IND_")]
    return df.drop_duplicates(["date", "theme_id"], keep="last").reset_index(drop=True)


def _normalize_market(market: pd.DataFrame | None) -> pd.DataFrame:
    cols = ["date", "zt_count"]
    if market is None or market.empty or "date" not in market.columns:
        return _empty(cols)
    df = market.copy()
    if "zt_count" not in df.columns:
        df["zt_count"] = 0.0
    df["date"] = df["date"].map(_date_text)
    df["zt_count"] = pd.to_numeric(df["zt_count"], errors="coerce").fillna(0.0)
    df = df[df["date"].ne("")].drop_duplicates("date", keep="last")
    return df[cols].reset_index(drop=True)


# ---------------------------------------------------------------------------
# 滚动自身分位
# ---------------------------------------------------------------------------
def _pct_last(window_values: np.ndarray) -> float:
    """当前值在窗口内的分位（≤ 当前值占比）；样本不足或当前值缺失返回 NaN。"""
    current = window_values[-1]
    if np.isnan(current):
        return np.nan
    valid = window_values[~np.isnan(window_values)]
    if len(valid) < WINDOW_MIN_SAMPLES:
        return np.nan
    return float(np.mean(valid <= current))


def _rolling_pct(frame: pd.DataFrame, col: str, window: int) -> pd.Series:
    out = pd.Series(np.nan, index=frame.index, dtype="float64")
    if window <= 0 or col not in frame.columns:
        return out
    for _, group in frame.groupby("theme_id", sort=False):
        values = pd.to_numeric(group[col], errors="coerce")
        rolled = values.rolling(window=window, min_periods=WINDOW_MIN_SAMPLES).apply(
            _pct_last, raw=True
        )
        out.loc[group.index] = rolled.to_numpy(dtype=float)
    return out


# ---------------------------------------------------------------------------
# 纯计算入口
# ---------------------------------------------------------------------------
def classify_mainline(
    strength: pd.DataFrame,
    market: pd.DataFrame,
    window: int = 60,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """按相对分位与结构条件判定每个题材每日状态。

    返回 ``(theme_mainline_daily, market_updates)``。
    """
    df = _normalize_strength(strength)
    if df.empty:
        return _empty(MAINLINE_COLS), _empty(SUMMARY_COLS)

    mkt = _normalize_market(market)
    zt_total = (
        mkt.set_index("date")["zt_count"] if not mkt.empty else pd.Series(dtype="float64")
    )
    df["market_zt_count"] = df["date"].map(zt_total).fillna(0.0)

    df = df.sort_values(["theme_id", "date"], kind="stable").reset_index(drop=True)
    history_days = df.groupby("theme_id").cumcount() + 1
    prev_zt = df.groupby("theme_id")["zt_count"].shift(1)
    insufficient = history_days < WINDOW_MIN_SAMPLES

    zt_self = _rolling_pct(df, "zt_count", window)
    rs_self = _rolling_pct(df, "rs_5d", window)
    seal_self = _rolling_pct(df, "leader_seal", window)
    amount_self = _rolling_pct(df, "theme_amount", window)
    df["theme_amount"] = pd.to_numeric(df["theme_amount"], errors="coerce").fillna(0.0)

    zt_xsec = df.groupby("date")["zt_count"].rank(pct=True)
    rs_xsec = df.groupby("date")["rs_5d"].rank(pct=True)
    seal_xsec = df.groupby("date")["leader_seal"].rank(pct=True)

    zt_pct = zt_self.fillna(zt_xsec).fillna(0.0)
    rs_pct = rs_self.fillna(rs_xsec).fillna(0.5)
    seal_pct = seal_self.fillna(seal_xsec)
    # 龙头封单缺失时按中性 0.5
    seal_pct = seal_pct.where(df["leader_seal"].notna(), 0.5).fillna(0.5)

    denominator = df["market_zt_count"].where(df["market_zt_count"] > 0)
    concentration = (df["zt_count"] / denominator).fillna(0.0).clip(0.0, 1.0)
    height = (df["max_board"] / 5.0).clip(0.0, 1.0)
    persistence_score = (df["persistence"] / 5.0).clip(0.0, 1.0)

    score = 100.0 * (
        SCORE_WEIGHT_ZT * zt_pct
        + SCORE_WEIGHT_HEIGHT * height
        + SCORE_WEIGHT_PERSISTENCE * persistence_score
        + SCORE_WEIGHT_RS * rs_pct
        + SCORE_WEIGHT_CONCENTRATION * concentration
        + SCORE_WEIGHT_SEAL * seal_pct
    )
    percentile = score.groupby(df["date"]).rank(pct=True)
    df["score"] = score

    tier = pd.Series(TIER_WATCH, index=df.index, dtype="object")
    mainline_type = pd.Series("", index=df.index, dtype="object")

    # 1) 退潮：龙头断板 + 板块 RS 转负或涨停家数腰斩
    zt_dropped = prev_zt.notna() & (df["zt_count"] <= prev_zt * 0.5)
    retreat = df["leader_broken"] & (df["rs_5d"].lt(0) | zt_dropped)
    tier[retreat] = TIER_RETREAT

    # 2) 主线：高分位 + 连续 ≥3 日 + 高度 ≥3 + RS>0 + 龙头未断；新题材不再因历史不足被硬否决
    mainline_cond = (
        (score >= 70)
        & (df["persistence"] >= 3)
        & (df["max_board"] >= 3)
        & (df["rs_5d"] > 0)
        & (~df["leader_broken"])
        & (df["zt_count"] >= 3)
    )
    mainline_rows = (tier == TIER_WATCH) & mainline_cond
    tier[mainline_rows] = TIER_MAINLINE
    mainline_type[mainline_rows] = "normal"

    # 2b) 趋势主线：低板高、高成交、板块 RS 强的产业趋势（如光模块）
    amount_pct = amount_self.fillna(df.groupby("date")["theme_amount"].rank(pct=True)).fillna(0.5)
    trend_cond = (
        (score >= 50)
        & (df["persistence"] >= 2)
        & (df["zt_count"] >= 5)
        & (df["rs_5d"] >= 3)
        & (amount_pct >= 0.7)
        & (df["max_board"] < 3)
    )
    trend_rows = (tier == TIER_WATCH) & trend_cond
    tier[trend_rows] = TIER_MAINLINE
    mainline_type[trend_rows] = "trend"

    # 3) 启动：自适应爆发（≥5 家且 ≥ 前 5 日均值 2 倍，且有高度或 20cm），
    # 或小主线（≥3 家 + 20cm + ≥2 板）。启动日优先于一日游，后续不接力再转退潮。
    prev5 = (
        df.groupby("theme_id")["zt_count"]
        .transform(lambda series: series.shift(1).rolling(5, min_periods=1).mean())
        .fillna(0.0)
    )
    burst = (
        (df["zt_count"] >= 5)
        & (df["zt_count"] >= 2 * prev5.clip(lower=1.0))
        & ((df["max_board"] >= 2) | (df["zt_20cm"] >= 1))
    )
    small = (df["zt_count"] >= 3) & (df["zt_20cm"] >= 1) & (df["max_board"] >= 2)
    startup = (tier == TIER_WATCH) & (burst | small)
    tier[startup] = TIER_STARTUP
    mainline_type[startup] = "startup"

    # 4) 一日游：首板占比过高、无高度、无持续性（启动题材不再判一日游）
    one_day = (
        (df["zt_count"] >= 3)
        & (df["zt_1_ratio"] >= 0.7)
        & (df["max_board"] <= 2)
        & (df["persistence"] <= 1)
    )
    tier[(tier == TIER_WATCH) & one_day] = TIER_ONE_DAY

    # 4) 轮动：当日 ≥3 个题材 score>=60，且最高分题材涨停家数未明显领先
    rotation_dates: set[str] = set()
    eligible = df[df["score"] >= 60]
    for date, group in eligible.groupby("date", sort=True):
        if len(group) < 3:
            continue
        ranked = group.sort_values(["score", "zt_count"], ascending=[False, False], kind="stable")
        top_zt = float(ranked.iloc[0]["zt_count"])
        second_zt = float(ranked.iloc[1]["zt_count"])
        if second_zt <= 0:
            continue
        if top_zt / second_zt < 1.5:
            rotation_dates.add(str(date))

    rotation = (df["date"].isin(rotation_dates)) & (df["score"] >= 60) & (tier == TIER_WATCH)
    # 新题材需同时满足绝对下限才允许轮动
    rotation &= (~insufficient) | ((df["zt_count"] >= 3) & (df["max_board"] >= 2))
    tier[rotation] = TIER_ROTATION

    confidence = df["confidence"].where(~insufficient, CONFIDENCE_LOW)
    confidence = confidence.where(confidence.ne(""), CONFIDENCE_LOW)
    one_day_flag = tier == TIER_ONE_DAY

    evidence: list[str] = []
    zt_self_arr = zt_self.to_numpy(dtype=float)
    rs_self_arr = rs_self.to_numpy(dtype=float)
    seal_self_arr = seal_self.to_numpy(dtype=float)
    for i in range(len(df)):
        cross_sectional = bool(
            np.isnan(zt_self_arr[i]) or np.isnan(rs_self_arr[i]) or np.isnan(seal_self_arr[i])
        )
        evidence.append(
            json.dumps(
                {
                    "zt_pct": _json_value(zt_pct.iloc[i]),
                    "height_score": _json_value(height.iloc[i]),
                    "persistence_score": _json_value(persistence_score.iloc[i]),
                    "rs_pct": _json_value(rs_pct.iloc[i]),
                    "concentration": _json_value(concentration.iloc[i]),
                    "seal_pct": _json_value(seal_pct.iloc[i]),
                    "score": _json_value(score.iloc[i]),
                    "zt_count": _json_value(df["zt_count"].iloc[i]),
                    "persistence": _json_value(df["persistence"].iloc[i]),
                    "leader_broken": bool(df["leader_broken"].iloc[i]),
                    "mainline_type": str(mainline_type.iloc[i]),
                    "window": int(window),
                    "history_days": int(history_days.iloc[i]),
                    "insufficient_history": bool(insufficient.iloc[i]),
                    "cross_sectional_fallback": cross_sectional,
                    "prev_zt_count": _json_value(prev_zt.iloc[i]),
                    "market_zt_count": _json_value(df["market_zt_count"].iloc[i]),
                },
                ensure_ascii=False,
            )
        )

    out = pd.DataFrame(
        {
            "date": df["date"],
            "theme_id": df["theme_id"],
            "theme_name": df["theme_name"],
            "tier": tier,
            "score": score.round(2),
            "percentile": percentile.round(4),
            "one_day_flag": one_day_flag,
            "zt_count": df["zt_count"].astype(int),
            "max_board": df["max_board"].astype(int),
            "rs_5d": df["rs_5d"],
            "confidence": confidence,
            "evidence_json": evidence,
        }
    )[MAINLINE_COLS]
    out = out.sort_values(
        ["date", "score", "theme_id"], ascending=[True, False, True], kind="stable"
    ).reset_index(drop=True)
    return out, market_summary(out, market)


def market_summary(mainline: pd.DataFrame, market: pd.DataFrame) -> pd.DataFrame:
    """按交易日汇总主线状态，输出 ``market_daily`` 的 reason_* 三列。"""
    mkt = _normalize_market(market)
    dates = set(mkt["date"].tolist())
    if mainline is not None and not mainline.empty:
        dates |= {_date_text(v) for v in mainline["date"].tolist()}
    dates.discard("")
    if not dates:
        return _empty(SUMMARY_COLS)

    rows: list[dict] = []
    groups: dict[str, pd.DataFrame] = {}
    if mainline is not None and not mainline.empty:
        df = mainline.copy()
        df["date"] = df["date"].map(_date_text)
        for col, default in (("score", 0.0), ("zt_count", 0.0), ("theme_name", ""), ("confidence", "")):
            if col not in df.columns:
                df[col] = default
        df["score"] = pd.to_numeric(df["score"], errors="coerce").fillna(0.0)
        df["zt_count"] = pd.to_numeric(df["zt_count"], errors="coerce").fillna(0.0)
        df["tier"] = df.get("tier", pd.Series("", index=df.index)).astype(str)
        groups = {str(date): group for date, group in df.groupby("date", sort=False)}

    for date in sorted(dates):
        group = groups.get(date)
        if group is None or group.empty:
            rows.append(
                {
                    "date": date,
                    "reason_mainline_theme": "",
                    "reason_regime": REGIME_CHAOS,
                    "reason_confidence": CONFIDENCE_LOW,
                }
            )
            continue
        ranked = group.sort_values(
            ["score", "zt_count"], ascending=[False, False], kind="stable"
        )
        mains = ranked[ranked["tier"] == TIER_MAINLINE]
        startups = ranked[ranked["tier"] == TIER_STARTUP]
        rotations = ranked[ranked["tier"] == TIER_ROTATION]
        if not mains.empty:
            selected = mains.iloc[0]
            regime = TIER_MAINLINE
        elif not startups.empty:
            selected = startups.iloc[0]
            regime = TIER_STARTUP
        elif not rotations.empty:
            selected = rotations.iloc[0]
            regime = TIER_ROTATION
        else:
            selected = ranked.iloc[0]
            regime = TIER_ONE_DAY if str(selected["tier"]) == TIER_ONE_DAY else REGIME_CHAOS
        rows.append(
            {
                "date": date,
                "reason_mainline_theme": _text(selected["theme_name"]),
                "reason_regime": regime,
                "reason_confidence": _text(selected["confidence"]) or CONFIDENCE_LOW,
            }
        )
    return pd.DataFrame(rows, columns=SUMMARY_COLS)


# ---------------------------------------------------------------------------
# DB 入口
# ---------------------------------------------------------------------------
def _load_start(db, start_iso: str, warmup_days: int) -> str:
    """向前多读 warmup 个交易日；日历不足时取强度表更早日期。"""
    if warmup_days <= 0:
        return start_iso
    for sql in (
        "SELECT DISTINCT date FROM trade_calendar WHERE date < ? ORDER BY date DESC LIMIT ?",
        "SELECT DISTINCT date FROM theme_strength_daily WHERE date < ? ORDER BY date DESC LIMIT ?",
    ):
        try:
            frame = db.query(sql, (start_iso, warmup_days))
            if frame is not None and not frame.empty:
                return min(str(value)[:10] for value in frame["date"].tolist())
        except Exception as exc:  # noqa: BLE001 - 辅助表缺失时退化为起点
            log.warning("读取 warmup 日期失败: %s", exc)
    return start_iso


def _query(db, sql: str, params: tuple) -> pd.DataFrame:
    try:
        frame = db.query(sql, params)
        return pd.DataFrame() if frame is None else frame
    except Exception as exc:  # noqa: BLE001 - 空表/缺表时返回空结果
        log.warning("读取主线输入失败: %s", exc)
        return pd.DataFrame()


def _crop(frame: pd.DataFrame, start_iso: str, end_iso: str) -> pd.DataFrame:
    if frame is None or frame.empty:
        return frame
    dates = frame["date"].astype(str).str[:10]
    return frame[(dates >= start_iso) & (dates <= end_iso)].reset_index(drop=True)


def rebuild_mainline(
    db,
    start: str,
    end: str,
    warmup_days: int = 60,
) -> dict[str, Any]:
    """读取强度表，重建主线状态并幂等写入 ``theme_mainline_daily`` 与市场字段。"""
    start_iso = to_date(start).isoformat()
    end_iso = to_date(end).isoformat()
    if start_iso > end_iso:
        start_iso, end_iso = end_iso, start_iso
    load_start = _load_start(db, start_iso, warmup_days)

    strength = _query(
        db,
        f"SELECT {', '.join(STRENGTH_COLS)} FROM theme_strength_daily "
        "WHERE date BETWEEN ? AND ? ORDER BY date, theme_id",
        (load_start, end_iso),
    )
    market = _query(
        db,
        "SELECT date, zt_count FROM market_daily WHERE date BETWEEN ? AND ? ORDER BY date",
        (load_start, end_iso),
    )

    empty_result = {"themes": 0, "dates": 0, "mainline_days": 0}
    if strength.empty:
        log.info("%s ~ %s 主线重建：强度表为空，跳过写入", start_iso, end_iso)
        return empty_result

    mainline, updates = classify_mainline(strength, market)
    mainline = _crop(mainline, start_iso, end_iso)
    updates = _crop(updates, start_iso, end_iso)

    db.execute(
        "DELETE FROM theme_mainline_daily WHERE date BETWEEN ? AND ?", (start_iso, end_iso)
    )
    written = (
        db.upsert("theme_mainline_daily", mainline, MAINLINE_COLS)
        if not mainline.empty
        else 0
    )
    # 只更新三列，避免 upsert 整行覆盖清空 market_daily 的其它字段
    for row in updates.itertuples(index=False):
        db.execute(
            "UPDATE market_daily SET reason_mainline_theme = ?, reason_regime = ?, "
            "reason_confidence = ? WHERE date = ?",
            (
                row.reason_mainline_theme,
                row.reason_regime,
                row.reason_confidence,
                row.date,
            ),
        )

    themes = int(mainline["theme_id"].nunique()) if not mainline.empty else 0
    dates = int(mainline["date"].nunique()) if not mainline.empty else 0
    mainline_days = (
        int(mainline.loc[mainline["tier"] == TIER_MAINLINE, "date"].nunique())
        if not mainline.empty
        else 0
    )
    log.info(
        "%s ~ %s 主线重建：%d 行，%d 个交易日，主线 %d 日",
        start_iso, end_iso, written, dates, mainline_days,
    )
    return {"themes": themes, "dates": dates, "mainline_days": mainline_days}
