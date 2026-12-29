"""v2 题材表 → 旧策略可读视图。

旧策略（擒龙/二波/高低切/补涨）只认识 ``theme_daily`` 的行业口径列。
本模块把 ``theme_strength_daily`` / ``theme_mainline_daily`` /
``theme_membership_daily`` 映射成同样命名的列，让策略在不改评分逻辑的前提下
直接消费 v2 题材；v2 为空时调用方继续使用旧 ``theme_daily``。

空输入一律返回空表，不抛异常。
"""

from __future__ import annotations

import json

import pandas as pd

STRENGTH_VIEW_COLS = [
    "date", "theme", "theme_code",
    "zt_count", "broken_count", "max_board",
    "zt_1", "zt_2", "zt_3", "zt_4plus", "zt_1_ratio", "zt_20cm",
    "theme_amount", "breadth_up", "breadth_down",
    "heat", "heat_pct", "rs_5d", "rs_10d", "rs_20d",
    "leader_code", "leader_boards", "leader_ref", "leader_seal", "leader_broken",
    "theme_days", "theme_state", "divergence_flag", "leader_state", "confidence",
    "prev_zt_count", "assist_count", "assist_avg_ret", "assist_score",
    "ladder_score", "persistence_score", "breadth_score",
]

MAINLINE_VIEW_COLS = ["date", "theme_id", "theme_name", "tier", "score", "confidence"]


def _text(value) -> str:
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    return str(value).strip()


def _empty(cols: list[str]) -> pd.DataFrame:
    return pd.DataFrame(columns=cols)


def _num_series(frame: pd.DataFrame, col: str, default: float = 0.0) -> pd.Series:
    if col in frame.columns:
        return pd.to_numeric(frame[col], errors="coerce").fillna(default)
    return pd.Series(default, index=frame.index, dtype="float64")


def _text_series(frame: pd.DataFrame, col: str, default: str = "") -> pd.Series:
    if col in frame.columns:
        return frame[col].map(_text)
    return pd.Series(default, index=frame.index, dtype="object")


def _heat_normalize(group: pd.Series) -> pd.Series:
    """同一交易日内把 heat 压到 0–100；全相同或缺失时给中性 50。"""
    values = pd.to_numeric(group, errors="coerce")
    low = values.min()
    high = values.max()
    if pd.isna(low) or pd.isna(high) or high <= low:
        return pd.Series(50.0, index=group.index, dtype="float64")
    return (values.fillna(low) - low) / (high - low) * 100.0


def _leader_state_map(
    strength: pd.DataFrame, lifecycle: pd.DataFrame | None
) -> pd.Series:
    out = pd.Series("", index=strength.index, dtype="object")
    if lifecycle is None or lifecycle.empty:
        return out
    if not {"theme_id", "code", "state"}.issubset(lifecycle.columns):
        return out
    life = lifecycle[["theme_id", "code", "state"]].copy()
    life["theme_id"] = life["theme_id"].map(_text)
    life["code"] = life["code"].map(_text)
    life["state"] = life["state"].map(_text)
    life = life.drop_duplicates(["theme_id", "code"], keep="last")
    probe = pd.DataFrame(
        {
            "theme_id": strength["theme_id"].map(_text),
            "code": strength["leader_code"].map(_text),
        },
        index=strength.index,
    )
    merged = probe.merge(life, on=["theme_id", "code"], how="left", sort=False)
    return pd.Series(merged["state"].fillna("").to_numpy(), index=strength.index, dtype="object")


def strength_view(
    strength: pd.DataFrame,
    lifecycle: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """把 v2 题材强度映射成旧策略列；``lifecycle`` 可选，用于回填 ``leader_state``。"""
    if strength is None or strength.empty:
        return _empty(STRENGTH_VIEW_COLS)

    df = strength.reset_index(drop=True).copy()
    if "date" not in df.columns:
        df["date"] = ""
    df["date"] = df["date"].map(_text)

    theme_id = _text_series(df, "theme_id")
    theme_name = _text_series(df, "theme_name")
    if "theme_name" not in df.columns:
        theme_name = _text_series(df, "theme")
    if "theme_id" not in df.columns:
        theme_id = _text_series(df, "theme_code")
    df["theme"] = [
        name if name else ident for name, ident in zip(theme_name, theme_id)
    ]
    df["theme_code"] = theme_id

    for col in (
        "zt_count", "broken_count", "max_board",
        "zt_1", "zt_2", "zt_3", "zt_4plus", "zt_1_ratio", "zt_20cm",
        "theme_amount", "breadth_up", "breadth_down",
        "heat", "heat_pct", "rs_5d", "rs_10d", "rs_20d",
        "leader_boards", "leader_seal", "persistence",
    ):
        df[col] = _num_series(df, col)

    df["leader_code"] = _text_series(df, "leader_code")
    df["leader_broken"] = (
        df["leader_broken"].map(lambda value: bool(value) if pd.notna(value) else False)
        if "leader_broken" in df.columns
        else False
    )
    df["divergence_flag"] = (
        df["divergence_flag"].map(lambda value: bool(value) if pd.notna(value) else False)
        if "divergence_flag" in df.columns
        else False
    )
    df["confidence"] = _text_series(df, "confidence")

    if "tier" in df.columns:
        df["theme_state"] = df["tier"].map(_text)
    elif "theme_state" in df.columns:
        df["theme_state"] = df["theme_state"].map(_text)
    else:
        df["theme_state"] = ""

    # v2 的「观察」与旧策略的「首板潮」是不同维度：低板、首板占比高、
    # 批量涨停的观察题材，映射回首板潮，供高低切/擒龙的首板卡位使用。
    observe = df["theme_state"].eq("观察")
    burst = (
        observe
        & (df["zt_count"] >= 3)
        & (df["max_board"] <= 2)
        & (df["zt_1_ratio"] >= 0.7)
    )
    df.loc[burst, "theme_state"] = "首板潮"

    df["theme_days"] = df["persistence"]
    # 旧策略里的 leader_ref 只用于展示参考，保持与 leader_boards 一致
    df["leader_ref"] = df["leader_boards"]
    df["leader_state"] = _leader_state_map(df, lifecycle)

    # 环比涨停家数：按 theme_id 的日期顺序取上一交易日，单日快照时为 0
    ordered = df.sort_values(["theme_code", "date"], kind="stable")
    prev = ordered.groupby("theme_code")["zt_count"].shift(1)
    df["prev_zt_count"] = prev.reindex(df.index).fillna(0.0)

    df["assist_count"] = (df["zt_count"] - 1).clip(lower=0)
    df["assist_avg_ret"] = 0.0
    df["assist_score"] = df.groupby("date")["heat"].transform(_heat_normalize)

    ladder_up = df["zt_2"] + 2.0 * df["zt_3"] + 3.0 * df["zt_4plus"]
    df["ladder_score"] = (ladder_up / df["zt_count"].clip(lower=1) * 100.0).clip(
        lower=0.0, upper=100.0
    )
    df["persistence_score"] = (df["persistence"] / 5.0).clip(lower=0.0, upper=1.0) * 100.0
    breadth_total = df["breadth_up"] + df["breadth_down"]
    df["breadth_score"] = (
        df["breadth_up"] / breadth_total.where(breadth_total > 0) * 100.0
    ).fillna(50.0)

    return df.reindex(columns=STRENGTH_VIEW_COLS).reset_index(drop=True)


def attach_primary_theme(
    features: pd.DataFrame,
    membership: pd.DataFrame,
) -> pd.DataFrame:
    """按 ``(date, code)`` 用 v2 core 归属覆盖 ``theme``，并补充 ``theme_v2_id``/``role``。"""
    if features is None or features.empty:
        return pd.DataFrame() if features is None else features.copy()

    out = features.copy()
    out["theme_v2_id"] = ""
    out["role"] = ""
    if "theme" not in out.columns:
        out["theme"] = ""
    if "date" not in out.columns or "code" not in out.columns:
        return out
    if membership is None or membership.empty:
        return out
    if not {"date", "code", "theme_id", "theme_name", "membership_type"}.issubset(
        membership.columns
    ):
        return out

    mem = membership.copy()
    mem["date"] = mem["date"].map(_text)
    mem["code"] = mem["code"].map(_text)
    mem["membership_type"] = mem["membership_type"].map(
        lambda value: _text(value).lower()
    )
    core = mem[mem["membership_type"] == "core"]
    if core.empty:
        return out

    core = core.copy()
    core["role"] = _text_series(core, "role")
    # 同一 (date, code) 多标签时优先题材龙头，其次按 theme_id 稳定排序
    core = core.sort_values(["date", "code", "role", "theme_id"], ascending=[True, True, False, True], kind="stable")
    core = core.drop_duplicates(["date", "code"], keep="first")[
        ["date", "code", "theme_id", "theme_name", "role"]
    ].rename(
        columns={
            "theme_id": "_v2_theme_id",
            "theme_name": "_v2_theme_name",
            "role": "_v2_role",
        }
    )

    out["date"] = out["date"].map(_text)
    out["code"] = out["code"].map(_text)
    merged = out.merge(core, on=["date", "code"], how="left", sort=False, copy=False)
    has_core = merged["_v2_theme_name"].map(_text).ne("")
    merged.loc[has_core, "theme"] = merged.loc[has_core, "_v2_theme_name"].map(_text)
    merged["theme_v2_id"] = merged["_v2_theme_id"].map(_text)
    merged["role"] = merged["_v2_role"].map(_text)
    return merged.drop(columns=["_v2_theme_id", "_v2_theme_name", "_v2_role"])


def attach_recent_theme(
    features: pd.DataFrame,
    reasons: pd.DataFrame,
    tolerance_days: int = 30,
) -> pd.DataFrame:
    """给当日没有 v2 归属的个股回填最近一次涨停主因题材。

    行业映射（``theme_source=map/industry``）只说明股票属于哪个行业，不代表当下在炒这个
    题材。用 ≤T 最近一次涨停主因题材写入 ``theme_recent/theme_recent_id``，供选强在
    当日无 core 归属时使用，避免行业映射股被误挂到主线。
    """
    if features is None or features.empty:
        return pd.DataFrame() if features is None else features.copy()
    out = features.copy()
    out["theme_recent"] = ""
    out["theme_recent_id"] = ""
    out["theme_recent_date"] = ""
    if (
        reasons is None
        or reasons.empty
        or not {"date", "code", "primary_theme_name"}.issubset(reasons.columns)
    ):
        return out

    left = out.copy()
    left["_asof_date"] = pd.to_datetime(
        left["date"].astype(str).str[:10], errors="coerce"
    )
    left["_asof_code"] = left["code"].astype(str).str.zfill(6)
    right = reasons.copy()
    right["_asof_date"] = pd.to_datetime(
        right["date"].astype(str).str[:10], errors="coerce"
    )
    right["_asof_code"] = right["code"].astype(str).str.zfill(6)
    right["_recent"] = right["primary_theme_name"].fillna("").astype(str).str.strip()
    right["_recent_id"] = (
        right["primary_theme_id"].fillna("").astype(str).str.strip()
        if "primary_theme_id" in right.columns
        else ""
    )
    right["_reason_date"] = right["_asof_date"].dt.strftime("%Y-%m-%d")
    right = right[right["_recent"].ne("") & right["_asof_date"].notna()]
    if right.empty:
        return out
    right = right.sort_values("_asof_date", kind="stable")[
        ["_asof_date", "_asof_code", "_recent", "_recent_id", "_reason_date"]
    ]
    merged = pd.merge_asof(
        left.sort_values("_asof_date", kind="stable"),
        right,
        on="_asof_date",
        by="_asof_code",
        direction="backward",
        tolerance=pd.Timedelta(days=int(tolerance_days)),
    )
    v2_id = (
        merged["theme_v2_id"].fillna("").astype(str)
        if "theme_v2_id" in merged.columns
        else pd.Series("", index=merged.index)
    )
    source = (
        merged["theme_source"].fillna("").astype(str).str.lower()
        if "theme_source" in merged.columns
        else pd.Series("", index=merged.index)
    )
    mask = (
        merged["_recent"].fillna("").astype(str).ne("")
        & v2_id.eq("")
        & source.isin(["", "map", "industry"])
    )
    merged.loc[mask, "theme_recent"] = merged.loc[mask, "_recent"]
    merged.loc[mask, "theme_recent_id"] = merged.loc[mask, "_recent_id"]
    merged.loc[mask, "theme_recent_date"] = (
        merged.loc[mask, "_reason_date"].fillna("").astype(str)
    )
    merged = merged.drop(
        columns=["_asof_date", "_asof_code", "_recent", "_recent_id", "_reason_date"]
    )
    return merged.sort_values(["date", "code"], kind="stable").reset_index(drop=True)


def view_mainline(mainline: pd.DataFrame) -> pd.DataFrame:
    """主线表裁剪到策略需要的列；空输入返回空表。"""
    if mainline is None or mainline.empty:
        return _empty(MAINLINE_VIEW_COLS)
    df = mainline.copy()
    for col in MAINLINE_VIEW_COLS:
        if col not in df.columns:
            df[col] = "" if col in ("date", "theme_id", "theme_name", "tier", "confidence") else 0.0
    return df[MAINLINE_VIEW_COLS].reset_index(drop=True)


def parse_json(value) -> dict:
    """容错解析 JSON 字符串；失败返回空字典。"""
    text = _text(value)
    if not text:
        return {}
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}
