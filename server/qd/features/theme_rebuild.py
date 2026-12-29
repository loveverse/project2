"""逐日重建 v2 题材归属与强度。

口径（与旧 ``theme_daily`` 隔离）：
- ``core``：当日涨停且唯一主因归属该题材的股票，是强度计数的唯一来源；
  同一股票每日只进入一个题材，多标签不会重复累加；
- 没有原因时退回 ``IND_<行业名>`` / 行业名，置信度标记 ``industry``；
- ``extended``：当前概念成分快照经 taxonomy 归并到同一 ``theme_id`` 的股票，
  扣除 core 后标记 ``confirmed=false``，只作为补涨候选池，不参与强度计数；
- 指数优先使用 taxonomy L2 的 ``index_code``，其次用 canonical 名称/别名匹配
  ``theme_registry``，都不可用时用当日 core 成员等权收益累乘构造（无未来成分）；
- ``rs_5d/10d/20d`` 为题材指数收益减大盘收益。

纯计算函数 ``build_theme_v2`` 不联网、不写库；``rebuild_theme_v2`` 负责读库、
向后多读 warmup 交易日并幂等写入 v2 表。
"""

from __future__ import annotations

import json
from typing import Any

import numpy as np
import pandas as pd

from qd.features.ladder import first_seal_minutes
from qd.features.theme_taxonomy import (
    THEME_ROW_COLS,
    Taxonomy,
    load_taxonomy,
    theme_rows,
)
from qd.logging import get_logger
from qd.utils.calendar import to_date

log = get_logger("features.theme_rebuild")

STRENGTH_COLS = [
    "date", "theme_id", "theme_name", "theme_level",
    "zt_count", "broken_count", "max_board",
    "zt_1", "zt_2", "zt_3", "zt_4plus", "zt_1_ratio", "zt_20cm",
    "theme_amount", "breadth_up", "breadth_down",
    "index_close", "index_pct", "rs_5d", "rs_10d", "rs_20d",
    "heat", "heat_pct",
    "leader_code", "leader_boards", "leader_seal", "leader_broken",
    "divergence_flag", "persistence", "confidence", "evidence_json",
]
MEMBERSHIP_COLS = [
    "date", "code", "theme_id", "theme_name", "membership_type",
    "confirmed", "role", "confidence",
]

HEAT_WINDOW = 60
HEAT_MIN_SAMPLES = 20
RS_WINDOWS = (5, 10, 20)
UNCLASSIFIED = "未归类"
INDUSTRY_PREFIX = "IND_"

_FEATURE_COLS = [
    "date", "code", "name", "is_zt", "is_broken", "boards",
    "amount", "pct_chg", "turnover", "industry",
]
_REASON_COLS = [
    "date", "code", "primary_theme_id", "primary_theme_name", "primary_level",
    "confidence", "seal_amount", "first_seal_time", "open_count", "float_market_cap",
]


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


def _empty(cols: list[str]) -> pd.DataFrame:
    return pd.DataFrame(columns=cols)


# ---------------------------------------------------------------------------
# 输入标准化
# ---------------------------------------------------------------------------
def _normalize_features(features: pd.DataFrame | None) -> pd.DataFrame:
    if features is None or features.empty or "date" not in features.columns:
        return _empty(_FEATURE_COLS)
    df = features.copy()
    for col, default in (
        ("name", ""), ("industry", ""), ("boards", 0.0), ("amount", 0.0),
        ("pct_chg", 0.0), ("turnover", 0.0), ("is_zt", False), ("is_broken", False),
    ):
        if col not in df.columns:
            df[col] = default
    df["date"] = df["date"].map(_date_text)
    df["code"] = df["code"].map(_norm_code)
    df["name"] = df["name"].map(_text)
    df["industry"] = df["industry"].map(_text)
    for col in ("boards", "amount", "pct_chg", "turnover"):
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0.0)
    for col in ("is_zt", "is_broken"):
        df[col] = df[col].map(_truthy)
    df = df[df["date"].ne("") & df["code"].ne("")]
    return df.drop_duplicates(["date", "code"], keep="last").reset_index(drop=True)


def _normalize_reasons(reasons: pd.DataFrame | None) -> pd.DataFrame:
    if reasons is None or reasons.empty or not {"date", "code"}.issubset(reasons.columns):
        return _empty(_REASON_COLS)
    df = reasons.copy()
    for col, default in (
        ("primary_theme_id", ""), ("primary_theme_name", ""), ("primary_level", ""),
        ("confidence", ""), ("seal_amount", 0.0), ("first_seal_time", ""),
        ("open_count", 0), ("float_market_cap", 0.0),
    ):
        if col not in df.columns:
            df[col] = default
    df["date"] = df["date"].map(_date_text)
    df["code"] = df["code"].map(_norm_code)
    df["primary_theme_id"] = df["primary_theme_id"].map(_text)
    df["primary_theme_name"] = df["primary_theme_name"].map(_text)
    df["primary_level"] = df["primary_level"].map(_text)
    df["confidence"] = df["confidence"].map(lambda v: _text(v).lower())
    df["first_seal_time"] = df["first_seal_time"].map(_text)
    df["seal_amount"] = pd.to_numeric(df["seal_amount"], errors="coerce").fillna(0.0)
    df["float_market_cap"] = pd.to_numeric(df["float_market_cap"], errors="coerce").fillna(0.0)
    df["open_count"] = pd.to_numeric(df["open_count"], errors="coerce").fillna(0.0)
    df = df[df["date"].ne("") & df["code"].ne("")]
    return df.drop_duplicates(["date", "code"], keep="last").reset_index(drop=True)[_REASON_COLS]


def _normalize_membership(membership: pd.DataFrame | None) -> pd.DataFrame:
    cols = ["code", "theme_code", "theme_name", "source", "is_primary"]
    if membership is None or membership.empty or "code" not in membership.columns:
        return pd.DataFrame(columns=cols)
    df = membership.copy()
    for col in ("theme_code", "theme_name", "source"):
        if col not in df.columns:
            df[col] = ""
        df[col] = df[col].map(_text)
    if "is_primary" not in df.columns:
        df["is_primary"] = False
    df["is_primary"] = df["is_primary"].map(_truthy)
    df["code"] = df["code"].map(_norm_code)
    df = df[df["code"].ne("")]
    return df.drop_duplicates(["code", "theme_code"], keep="first").reset_index(drop=True)[cols]


def _normalize_registry(registry: pd.DataFrame | None) -> pd.DataFrame:
    cols = ["theme_code", "theme_name", "is_active"]
    if registry is None or registry.empty or "theme_code" not in registry.columns:
        return pd.DataFrame(columns=cols)
    df = registry.copy()
    for col in ("theme_name", "is_active"):
        if col not in df.columns:
            df[col] = ""
    df["theme_code"] = df["theme_code"].map(_text)
    df["theme_name"] = df["theme_name"].map(_text)
    df["is_active"] = df["is_active"].map(_truthy)
    return df.drop_duplicates("theme_code", keep="last").reset_index(drop=True)[cols]


def _normalize_theme_index(index: pd.DataFrame | None) -> pd.DataFrame:
    cols = ["theme_code", "date", "close", "pct_chg"]
    if index is None or index.empty or "theme_code" not in index.columns:
        return pd.DataFrame(columns=cols)
    df = index.copy()
    for col in ("close", "pct_chg"):
        if col not in df.columns:
            df[col] = np.nan
    df["theme_code"] = df["theme_code"].map(_text)
    df["date"] = df["date"].map(_date_text)
    df["close"] = pd.to_numeric(df["close"], errors="coerce")
    df["pct_chg"] = pd.to_numeric(df["pct_chg"], errors="coerce")
    df = df[df["theme_code"].ne("") & df["date"].ne("")]
    return df.drop_duplicates(["theme_code", "date"], keep="last").reset_index(drop=True)[cols]


def _normalize_market(index: pd.DataFrame | None) -> pd.DataFrame:
    cols = ["date", "close", "pct_chg"]
    if index is None or index.empty or "date" not in index.columns:
        return pd.DataFrame(columns=cols)
    df = index.copy()
    for col in ("close", "pct_chg"):
        if col not in df.columns:
            df[col] = np.nan
    df["date"] = df["date"].map(_date_text)
    df["close"] = pd.to_numeric(df["close"], errors="coerce")
    df["pct_chg"] = pd.to_numeric(df["pct_chg"], errors="coerce")
    df = df[df["date"].ne("")]
    return df.drop_duplicates("date", keep="last").reset_index(drop=True)[cols]


# ---------------------------------------------------------------------------
# core：唯一主因涨停股
# ---------------------------------------------------------------------------
def _core_frame(features: pd.DataFrame, reasons: pd.DataFrame, tax: Taxonomy) -> pd.DataFrame:
    """当日涨停股 + 唯一主因；无原因时用行业兜底，每只股票每日只保留一行。"""
    zt = features[features["is_zt"]].copy()
    if zt.empty:
        return pd.DataFrame(columns=_FEATURE_COLS + [
            "primary_theme_id", "primary_theme_name", "primary_level", "confidence",
            "seal_amount", "first_seal_time", "open_count", "float_market_cap",
            "theme_id", "theme_name", "theme_level",
        ])
    if not reasons.empty:
        zt = zt.merge(reasons, on=["date", "code"], how="left", suffixes=("", "_reason"))
    for col, default in (
        ("primary_theme_id", ""), ("primary_theme_name", ""), ("primary_level", "L2"),
        ("confidence", ""), ("seal_amount", 0.0), ("first_seal_time", ""),
        ("open_count", 0.0), ("float_market_cap", 0.0),
    ):
        if col not in zt.columns:
            zt[col] = default

    zt["primary_theme_id"] = zt["primary_theme_id"].map(_text)
    zt["primary_theme_name"] = zt["primary_theme_name"].map(_text)
    zt["primary_level"] = zt["primary_level"].map(_text)
    zt["seal_amount"] = pd.to_numeric(zt["seal_amount"], errors="coerce").fillna(0.0)
    zt["float_market_cap"] = pd.to_numeric(zt["float_market_cap"], errors="coerce").fillna(0.0)
    zt["first_seal_time"] = zt["first_seal_time"].map(_text)

    has_reason = zt["primary_theme_id"].ne("")
    industry = zt["industry"].map(lambda v: _text(v) or UNCLASSIFIED)
    fallback_id = industry.map(lambda name: INDUSTRY_PREFIX + name)

    zt["theme_id"] = np.where(has_reason, zt["primary_theme_id"], fallback_id)
    zt["theme_name"] = np.where(
        has_reason,
        zt["primary_theme_name"].where(zt["primary_theme_name"].ne(""), industry),
        industry,
    )
    # stock_limit_reason 没有 primary_level 列时按 taxonomy 规范名称回填层级
    resolved_levels = zt["primary_theme_name"].map(
        lambda name: str(tax.resolve(name).get("level") or "L2") if _text(name) else "L2"
    )
    zt["theme_level"] = np.where(
        has_reason,
        zt["primary_level"].where(zt["primary_level"].ne(""), resolved_levels),
        "L2",
    )

    reason_conf = zt["confidence"].map(lambda v: _text(v).lower())
    zt["row_confidence"] = np.where(
        ~has_reason,
        "industry",
        np.where(reason_conf.eq("exact"), "exact", "low"),
    )
    return zt.drop_duplicates(["date", "code"], keep="last").reset_index(drop=True)


def _theme_confidence(values) -> str:
    confidences = {_text(v).lower() for v in values}
    if "industry" in confidences:
        return "industry"
    if confidences - {"exact"}:
        return "low"
    return "exact"


# ---------------------------------------------------------------------------
# 指数与 RS
# ---------------------------------------------------------------------------
def _choose_index_code(
    theme_id: str,
    theme_name: str,
    tax: Taxonomy,
    registry: pd.DataFrame,
    index_codes: set[str],
) -> str:
    """taxonomy index_code 优先，其次 canonical 名称/别名匹配 registry，且必须有指数数据。"""
    candidates: list[str] = []
    rule = tax.by_name.get(_text(theme_name))
    if rule is not None and rule.index_code:
        candidates.append(rule.index_code)
    target_id = tax.theme_id_for(theme_name) if theme_name else theme_id
    if not registry.empty:
        for code, name in zip(registry["theme_code"], registry["theme_name"]):
            if not code or code in candidates:
                continue
            if tax.theme_id_for(name) == target_id:
                candidates.append(code)
    for code in candidates:
        if code in index_codes:
            return code
    return ""


def _index_series(
    theme_id: str,
    theme_name: str,
    core: pd.DataFrame,
    tax: Taxonomy,
    registry: pd.DataFrame,
    theme_index: pd.DataFrame,
    dates: list[str],
) -> dict[str, Any]:
    """返回 ``pct``/``close`` 与质量标记；优先官方板块指数，缺失时用 core 等权。"""
    index_codes = set(theme_index["theme_code"].tolist()) if not theme_index.empty else set()
    code = _choose_index_code(theme_id, theme_name, tax, registry, index_codes)
    if code:
        rows = theme_index[theme_index["theme_code"] == code].set_index("date")
        pct = rows["pct_chg"].reindex(dates)
        close = rows["close"].reindex(dates).ffill()
        return {
            "pct": pct.fillna(0.0).to_numpy(dtype=float),
            "pct_raw": pct.to_numpy(dtype=float),
            "close": close.to_numpy(dtype=float),
            "code": code,
            "quality": "theme_index",
        }

    # core 成员当日等权收益累乘：只用当日可见成分，避免未来成分进入历史
    mean_pct = (
        core[core["theme_id"] == theme_id]
        .groupby("date")["pct_chg"]
        .mean()
        .reindex(dates)
        .fillna(0.0)
    )
    values = mean_pct.to_numpy(dtype=float)
    close = 100.0 * np.cumprod(1.0 + values / 100.0)
    return {
        "pct": values,
        "pct_raw": mean_pct.to_numpy(dtype=float),
        "close": close,
        "code": "",
        "quality": "core_equal_weight",
    }


def _window_return(values: np.ndarray, index: int, window: int) -> float:
    if index < 0 or index >= len(values) or window <= 0:
        return np.nan
    if index + 1 < window:
        return np.nan
    segment = values[index - window + 1: index + 1]
    return float(np.prod(1.0 + segment / 100.0) - 1.0) * 100.0


def _heat_percentile(values: list[float]) -> float:
    """自身 60 日滚动分位（含当日）；样本 <20 返回 NaN。"""
    if len(values) < HEAT_MIN_SAMPLES:
        return np.nan
    window = np.asarray(values[-HEAT_WINDOW:], dtype=float)
    return float((window <= window[-1]).mean())


# ---------------------------------------------------------------------------
# 纯计算入口
# ---------------------------------------------------------------------------
def _pick_leader(group: pd.DataFrame) -> tuple[pd.Series, float]:
    df = group.copy()
    df["_boards"] = pd.to_numeric(df["boards"], errors="coerce").fillna(0.0)
    df["_seal"] = pd.to_numeric(df["seal_amount"], errors="coerce").fillna(0.0)
    cap = pd.to_numeric(df["float_market_cap"], errors="coerce").fillna(0.0)
    df["_seal_ratio"] = np.where(cap > 0, df["_seal"] / cap.where(cap > 0, 1.0), 0.0)
    df["_first"] = df["first_seal_time"].map(first_seal_minutes)
    df["_amount"] = pd.to_numeric(df["amount"], errors="coerce").fillna(0.0)
    df["code"] = df["code"].astype(str)
    ranked = df.sort_values(
        ["_boards", "_seal_ratio", "_first", "_amount", "code"],
        ascending=[False, False, True, False, True],
        na_position="last",
        kind="stable",
    )
    leader = ranked.iloc[0]
    return leader, float(leader["_seal"])


def build_theme_v2(
    features: pd.DataFrame | None,
    reasons: pd.DataFrame | None,
    membership: pd.DataFrame | None,
    theme_registry: pd.DataFrame | None,
    theme_index: pd.DataFrame | None,
    market_index: pd.DataFrame | None,
    tax: Taxonomy,
    start: str | None = None,
    end: str | None = None,
) -> dict[str, pd.DataFrame]:
    """逐日重建题材强度与归属，返回 ``{"strength": ..., "membership": ...}``。"""
    features_df = _normalize_features(features)
    if features_df.empty:
        return {"strength": _empty(STRENGTH_COLS), "membership": _empty(MEMBERSHIP_COLS)}

    reasons_df = _normalize_reasons(reasons)
    membership_df = _normalize_membership(membership)
    registry = _normalize_registry(theme_registry)
    tindex = _normalize_theme_index(theme_index)
    mindex = _normalize_market(market_index)

    # 交易日历：特征日 + 指数日（RS 需要指数历史，但不参与输出）
    dates = sorted(
        {d for d in features_df["date"].tolist() if d}
        | {d for d in tindex["date"].tolist() if d}
        | {d for d in mindex["date"].tolist() if d}
    )
    position = {d: i for i, d in enumerate(dates)}

    core = _core_frame(features_df, reasons_df, tax)
    if core.empty:
        return {"strength": _empty(STRENGTH_COLS), "membership": _empty(MEMBERSHIP_COLS)}

    # theme_id → 规范名称 / 层级
    theme_names: dict[str, str] = {}
    theme_levels: dict[str, str] = {}
    for tid, name, level in sorted(
        zip(core["theme_id"], core["theme_name"], core["theme_level"]),
        key=lambda item: (item[0], item[1]),
    ):
        if name and tid not in theme_names:
            theme_names[tid] = name
        if level and tid not in theme_levels:
            theme_levels[tid] = level

    # 当前成分快照 → theme_id（经 taxonomy 归并）；theme_code 也作为直接键兜底
    membership_map: dict[str, set[str]] = {}
    if not membership_df.empty:
        for code, theme_code, theme_name in zip(
            membership_df["code"], membership_df["theme_code"], membership_df["theme_name"]
        ):
            keys: list[str] = []
            if theme_code:
                keys.append(theme_code)
            if theme_name:
                resolved = tax.resolve(theme_name)
                if resolved.get("theme_id"):
                    keys.append(str(resolved["theme_id"]))
            for key in keys:
                membership_map.setdefault(key, set()).add(code)

    series = {
        tid: _index_series(tid, theme_names.get(tid, ""), core, tax, registry, tindex, dates)
        for tid in sorted(theme_names)
    }
    if mindex.empty or mindex["pct_chg"].notna().sum() == 0:
        market_pct = None
    else:
        market_pct = mindex.set_index("date")["pct_chg"].reindex(dates).fillna(0.0).to_numpy(dtype=float)

    dates_with_features = sorted(set(features_df["date"].tolist()))
    present_codes = {
        d: set(features_df.loc[features_df["date"] == d, "code"].tolist())
        for d in dates_with_features
    }
    broken_codes = {
        d: set(features_df.loc[
            (features_df["date"] == d) & (features_df["is_broken"]), "code"
        ].tolist())
        for d in dates_with_features
    }
    core_groups: dict[str, dict[str, pd.DataFrame]] = {}
    for (d, tid), group in core.groupby(["date", "theme_id"], sort=True):
        core_groups.setdefault(d, {})[tid] = group

    strength_rows: list[dict] = []
    membership_rows: list[dict] = []
    prev_date: str | None = None
    prev_leaders: dict[str, str] = {}
    prev_zt: dict[str, int] = {}
    streaks: dict[str, int] = {}
    last_zt_date: dict[str, str] = {}
    heat_history: dict[str, list[float]] = {}

    # 逐交易日推进（指数日只提供 RS 历史，不改变跨日状态）
    for date in dates_with_features:
        day_core = core_groups.get(date, {})
        day_present = present_codes.get(date, set())
        day_broken = broken_codes.get(date, set())
        leaders: dict[str, str] = {}
        zt_counts: dict[str, int] = {}

        for tid in sorted(day_core):
            group = day_core[tid]
            theme_name = theme_names.get(tid, tid)
            theme_level = theme_levels.get(tid, "L2")
            core_codes = set(group["code"].tolist())

            # 扩散成员：当前成分快照中同题材、当日有行情、且不是 core
            extended = sorted((membership_map.get(tid, set()) & day_present) - core_codes)

            zt_count = int(len(group))
            broken_count = int(len((core_codes | set(extended)) & day_broken))
            boards = pd.to_numeric(group["boards"], errors="coerce").fillna(0.0)
            max_board = int(boards.max()) if zt_count else 0
            levels = boards.clip(upper=4).astype(int).value_counts() if zt_count else pd.Series(dtype="int64")
            twenty_cm = (
                int(group["code"].astype(str).str[:3].isin(("300", "301", "688", "689")).sum())
                if zt_count and "code" in group.columns else 0
            )
            avg_pct = float(pd.to_numeric(group["pct_chg"], errors="coerce").fillna(0.0).mean())
            theme_amount = float(pd.to_numeric(group["amount"], errors="coerce").fillna(0.0).sum())
            breadth_up = int((pd.to_numeric(group["pct_chg"], errors="coerce").fillna(0.0) > 0).sum())
            breadth_down = int((pd.to_numeric(group["pct_chg"], errors="coerce").fillna(0.0) < 0).sum())

            leader, leader_seal = _pick_leader(group)
            leader_code = str(leader["code"])
            leader_boards = int(leader["boards"]) if pd.notna(leader["boards"]) else 0
            leader_broken = bool(
                prev_date is not None
                and prev_leaders.get(tid)
                and prev_leaders[tid] not in core_codes
            )

            # 连续有涨停天数：只有前一个交易日也涨停才延续
            streaks[tid] = streaks.get(tid, 0) + 1 if last_zt_date.get(tid) == prev_date else 1
            last_zt_date[tid] = date
            prior_zt = prev_zt.get(tid)
            divergence = bool(
                broken_count >= max(2, zt_count * 0.5)
                or (prior_zt is not None and zt_count < prior_zt * 0.8)
            )

            heat = zt_count * 10.0 + max_board * 0.3 + avg_pct * 2.0
            heat_history.setdefault(tid, []).append(heat)
            heat_pct = _heat_percentile(heat_history[tid])

            confidence = _theme_confidence(group["row_confidence"])
            theme_series = series.get(tid)
            index_close = np.nan
            index_pct = np.nan
            rs_5d = rs_10d = rs_20d = np.nan
            index_quality = "core_equal_weight"
            index_code = ""
            if theme_series is not None:
                idx = position.get(date, -1)
                index_quality = theme_series["quality"]
                index_code = theme_series["code"]
                if idx >= 0:
                    index_close = float(theme_series["close"][idx]) if not np.isnan(theme_series["close"][idx]) else np.nan
                    raw = theme_series["pct_raw"][idx]
                    index_pct = float(raw) if not np.isnan(raw) else np.nan
                    if market_pct is not None:
                        rs_5d = _window_return(theme_series["pct"], idx, 5) - _window_return(market_pct, idx, 5)
                        rs_10d = _window_return(theme_series["pct"], idx, 10) - _window_return(market_pct, idx, 10)
                        rs_20d = _window_return(theme_series["pct"], idx, 20) - _window_return(market_pct, idx, 20)

            evidence = {
                "index_quality": index_quality,
                "index_code": index_code,
                "zt_count": zt_count,
                "prev_zt_count": int(prior_zt) if prior_zt is not None else 0,
                "extended_count": len(extended),
            }
            strength_rows.append(
                {
                    "date": date,
                    "theme_id": tid,
                    "theme_name": theme_name,
                    "theme_level": theme_level,
                    "zt_count": zt_count,
                    "broken_count": broken_count,
                    "max_board": max_board,
                    "zt_1": int(levels.get(1, 0)),
                    "zt_2": int(levels.get(2, 0)),
                    "zt_3": int(levels.get(3, 0)),
                    "zt_4plus": int(levels.get(4, 0)),
                    "zt_1_ratio": round(float(levels.get(1, 0)) / zt_count, 4) if zt_count else 0.0,
                    "zt_20cm": twenty_cm,
                    "theme_amount": theme_amount,
                    "breadth_up": breadth_up,
                    "breadth_down": breadth_down,
                    "index_close": index_close,
                    "index_pct": index_pct,
                    "rs_5d": rs_5d,
                    "rs_10d": rs_10d,
                    "rs_20d": rs_20d,
                    "heat": round(heat, 4),
                    "heat_pct": heat_pct,
                    "leader_code": leader_code,
                    "leader_boards": leader_boards,
                    "leader_seal": leader_seal,
                    "leader_broken": leader_broken,
                    "divergence_flag": divergence,
                    "persistence": int(streaks[tid]),
                    "confidence": confidence,
                    "evidence_json": json.dumps(evidence, ensure_ascii=False),
                }
            )

            for _, row in group.sort_values("code", kind="stable").iterrows():
                membership_rows.append(
                    {
                        "date": date,
                        "code": str(row["code"]),
                        "theme_id": tid,
                        "theme_name": theme_name,
                        "membership_type": "core",
                        "confirmed": True,
                        "role": "leader" if str(row["code"]) == leader_code else "",
                        "confidence": _text(row["row_confidence"]) or "low",
                    }
                )
            for code in extended:
                membership_rows.append(
                    {
                        "date": date,
                        "code": code,
                        "theme_id": tid,
                        "theme_name": theme_name,
                        "membership_type": "extended",
                        "confirmed": False,
                        "role": "",
                        "confidence": "snapshot",
                    }
                )

            leaders[tid] = leader_code
            zt_counts[tid] = zt_count

        prev_date = date
        prev_leaders = leaders
        prev_zt = zt_counts

    strength = pd.DataFrame(strength_rows, columns=STRENGTH_COLS)
    membership_out = pd.DataFrame(membership_rows, columns=MEMBERSHIP_COLS)

    start_iso = to_date(start).isoformat() if start else None
    end_iso = to_date(end).isoformat() if end else None
    if start_iso:
        strength = strength[strength["date"] >= start_iso]
        membership_out = membership_out[membership_out["date"] >= start_iso]
    if end_iso:
        strength = strength[strength["date"] <= end_iso]
        membership_out = membership_out[membership_out["date"] <= end_iso]

    strength = strength.sort_values(
        ["date", "theme_id"], kind="stable"
    ).reset_index(drop=True)
    membership_out = membership_out.sort_values(
        ["date", "theme_id", "membership_type", "code"], kind="stable"
    ).reset_index(drop=True)
    return {"strength": strength, "membership": membership_out}


# ---------------------------------------------------------------------------
# DB 入口
# ---------------------------------------------------------------------------
def _load_start(db, start_iso: str, warmup_days: int) -> str:
    """向前多读 warmup_days 个交易日；日历不足时取已有更早日期。"""
    if warmup_days <= 0:
        return start_iso
    try:
        frame = db.query(
            "SELECT DISTINCT date FROM trade_calendar WHERE date < ? ORDER BY date DESC LIMIT ?",
            (start_iso, warmup_days),
        )
        if frame is not None and not frame.empty:
            return min(str(value)[:10] for value in frame["date"].tolist())
    except Exception as exc:  # noqa: BLE001 - 日历缺失时退回特征表日期
        log.warning("读取交易日历失败，改用特征表日期做 warmup: %s", exc)
    try:
        frame = db.query(
            "SELECT DISTINCT date FROM stock_daily_features WHERE date < ? "
            "ORDER BY date DESC LIMIT ?",
            (start_iso, warmup_days),
        )
        if frame is not None and not frame.empty:
            return min(str(value)[:10] for value in frame["date"].tolist())
    except Exception as exc:  # noqa: BLE001 - 特征表缺失时不做 warmup
        log.warning("读取特征日期失败，warmup 退化为起点: %s", exc)
    return start_iso


def _crop(frame: pd.DataFrame, start_iso: str, end_iso: str) -> pd.DataFrame:
    if frame is None or frame.empty:
        return frame
    dates = frame["date"].astype(str).str[:10]
    return frame[(dates >= start_iso) & (dates <= end_iso)].reset_index(drop=True)


def _write_range(db, table: str, frame: pd.DataFrame, cols: list[str], start_iso: str, end_iso: str) -> int:
    """先删区间旧行再写入，保证重跑幂等且旧值不残留。"""
    db.execute(f"DELETE FROM {table} WHERE date BETWEEN ? AND ?", (start_iso, end_iso))
    if frame is None or frame.empty:
        return 0
    out = pd.DataFrame(index=frame.index)
    for col in cols:
        out[col] = frame[col] if col in frame.columns else None
    return db.upsert(table, out, cols)


def _query(db, sql: str, params: tuple) -> pd.DataFrame:
    try:
        frame = db.query(sql, params)
        return pd.DataFrame() if frame is None else frame
    except Exception as exc:  # noqa: BLE001 - 辅助表缺失时降级为空
        log.warning("读取 v2 题材输入失败: %s", exc)
        return pd.DataFrame()


def rebuild_theme_v2(
    db,
    cfg: dict[str, Any] | None,
    start: str,
    end: str,
    warmup_days: int = 60,
) -> dict:
    """读取特征/原因/成分/指数，重建并幂等写入 ``theme_strength_daily`` 等表。"""
    start_iso = to_date(start).isoformat()
    end_iso = to_date(end).isoformat()
    if start_iso > end_iso:
        start_iso, end_iso = end_iso, start_iso
    load_start = _load_start(db, start_iso, warmup_days)

    features = _query(
        db,
        "SELECT date, code, name, is_zt, is_broken, boards, amount, pct_chg, turnover, industry "
        "FROM stock_daily_features WHERE date BETWEEN ? AND ?",
        (load_start, end_iso),
    )
    # stock_limit_reason 无 primary_level 列，层级由 taxonomy 规范名称推导
    reasons = _query(
        db,
        "SELECT date, code, primary_theme_id, primary_theme_name, confidence, "
        "seal_amount, first_seal_time, open_count, float_market_cap "
        "FROM stock_limit_reason WHERE date BETWEEN ? AND ?",
        (load_start, end_iso),
    )
    membership = _query(
        db,
        "SELECT code, theme_code, theme_name, source, is_primary FROM stock_theme_membership",
        (),
    )
    registry = _query(
        db,
        "SELECT theme_code, theme_name, is_active FROM theme_registry",
        (),
    )
    theme_index = _query(
        db,
        "SELECT theme_code, date, close, pct_chg FROM theme_index_daily "
        "WHERE date BETWEEN ? AND ?",
        (load_start, end_iso),
    )
    market_index = _query(
        db,
        "SELECT date, close, pct_chg FROM index_bars WHERE code = ? AND date BETWEEN ? AND ?",
        ("sh000001", load_start, end_iso),
    )

    tax = load_taxonomy()
    built = build_theme_v2(
        features,
        reasons,
        membership,
        registry,
        theme_index,
        market_index,
        tax,
        start=start_iso,
        end=end_iso,
    )
    strength = _crop(built["strength"], start_iso, end_iso)
    memories = _crop(built["membership"], start_iso, end_iso)

    taxonomy_rows = theme_rows(tax)
    n_taxonomy = db.upsert("theme_taxonomy", taxonomy_rows, THEME_ROW_COLS)
    n_strength = _write_range(
        db, "theme_strength_daily", strength, STRENGTH_COLS, start_iso, end_iso
    )
    n_membership = _write_range(
        db, "theme_membership_daily", memories, MEMBERSHIP_COLS, start_iso, end_iso
    )
    covered = int(strength["date"].nunique()) if not strength.empty else 0
    log.info(
        "%s ~ %s 题材 v2 重建：强度 %d 行，归属 %d 行，覆盖 %d 个交易日",
        start_iso, end_iso, n_strength, n_membership, covered,
    )
    return {
        "theme_taxonomy": n_taxonomy,
        "theme_strength_daily": n_strength,
        "theme_membership_daily": n_membership,
        "dates": covered,
        "start": start_iso,
        "end": end_iso,
    }
