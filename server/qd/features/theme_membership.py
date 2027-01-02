"""多标签题材归属、行业兜底与板块强度聚合。

口径说明：
- 概念题材来自 ``stock_theme_membership``（东财当前成分快照），一只股票可属于多个概念；
- 行业题材来自 ``theme_map.yaml`` 的行业映射，作为兜底；
- 同一股票在多题材聚合时会被重复计数（每个所属板块各算一次），这不是重复数据，
  而是多标签题材的口径：一个涨停股同时属于“机器人”和“人工智能”时，两个板块都统计该涨停。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from qd.features.ladder import map_theme
from qd.utils.numbers import safe_div

MEMBERSHIP_COLS = ["code", "theme_code", "theme_name", "source", "is_primary", "quality"]
STRENGTH_COLS = [
    "date", "theme", "theme_code", "theme_name",
    "zt_count", "broken_count", "max_board", "avg_board",
    "zt_1", "zt_2", "zt_3", "zt_4plus", "zt_1_ratio",
    "theme_amount", "breadth_up", "breadth_down",
]


def _text(value) -> str:
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    return str(value).strip()


def _norm_code(value) -> str:
    """股票代码统一为 6 位数字；非数字代码原样返回，空值返回空串。"""
    text = _text(value)
    if text.endswith(".0"):
        text = text[:-2]
    if text.isdigit() and text:
        return text.zfill(6)
    return text


def theme_key(theme_code, theme_name) -> str:
    """题材的稳定索引键。

    概念板块直接用 ``theme_code``（如 BK0490）；行业兜底没有板块代码，
    统一使用 ``IND_<题材名>`` 作为 ``theme_index_daily`` 的主键，避免空字符串
    在 ``(theme_code, date)`` 主键中互相冲突。
    """
    code = _text(theme_code)
    if code:
        return code
    name = _text(theme_name)
    return f"IND_{name}" if name else ""


def _empty_membership() -> pd.DataFrame:
    return pd.DataFrame(columns=MEMBERSHIP_COLS)


def _normalize_membership(membership: pd.DataFrame | None) -> pd.DataFrame:
    """统一 membership 列、代码与默认值，并按 (code, theme_code) 去重。"""
    if membership is None or membership.empty:
        return _empty_membership()
    df = membership.copy()
    for col, default in (
        ("theme_code", ""), ("theme_name", ""), ("source", ""),
        ("is_primary", False), ("quality", ""),
    ):
        if col not in df.columns:
            df[col] = default
    df["code"] = df["code"].map(_norm_code)
    for col in ("theme_code", "theme_name", "source", "quality"):
        df[col] = df[col].map(_text)
    df["is_primary"] = df["is_primary"].fillna(False).astype(bool)

    # 同一 (code, theme_code) 重复时优先保留主题材 / 东财 / 概念 / 行业
    priority = np.where(
        df["is_primary"].to_numpy() & df["theme_code"].ne("").to_numpy(), 0,
        np.where(
            df["source"].eq("eastmoney").to_numpy(), 1,
            np.where(df["source"].ne("industry").to_numpy(), 2, 3),
        ),
    )
    df["_priority"] = priority
    df = df[df["code"].ne("")]
    df = (
        df.sort_values(["code", "theme_code", "_priority"], kind="stable")
        .drop_duplicates(["code", "theme_code"], keep="first")
        .drop(columns=["_priority"])
        .reset_index(drop=True)
    )
    return df[MEMBERSHIP_COLS]


def industry_fallback(db, cfg: dict | None) -> pd.DataFrame:
    """用 stock_basic 行业 + theme_map.yaml 构造行业兜底题材归属。

    ``theme_code`` 为空、``source="industry"``、``is_primary=False``、
    ``quality="industry"``；未命中 theme_map 时沿用行业名（空行业归为“未分类”）。
    """
    themes = (cfg or {}).get("themes") or {}
    try:
        basic = db.query("SELECT code, industry FROM stock_basic")
    except Exception:  # noqa: BLE001 - 表缺失时返回空，交由上层处理
        basic = pd.DataFrame()
    if basic is None or basic.empty:
        return _empty_membership()

    df = basic.copy()
    df["code"] = df["code"].map(_norm_code)
    df["industry"] = df.get("industry", pd.Series("", index=df.index)).fillna("").astype(str)
    df["theme_name"] = df["industry"].map(lambda x: map_theme(x, themes))
    df["theme_code"] = ""
    df["source"] = "industry"
    df["is_primary"] = False
    df["quality"] = "industry"
    df = df[df["code"].ne("")].drop_duplicates("code").reset_index(drop=True)
    return df[MEMBERSHIP_COLS]


def load_membership(db, cfg: dict | None) -> pd.DataFrame:
    """读取股票-题材多标签关系；表为空时退回行业映射。"""
    try:
        raw = db.query(
            "SELECT code, theme_code, theme_name, source, is_primary, quality "
            "FROM active_theme_membership"
        )
    except Exception:  # noqa: BLE001 - 表缺失时走行业兜底
        raw = pd.DataFrame()
    if raw is None or raw.empty:
        return industry_fallback(db, cfg)
    return _normalize_membership(raw)


def primary_theme_map(membership: pd.DataFrame | None) -> dict[str, dict]:
    """为每只股票选一个主题材，供兼容旧策略的单字段 ``theme`` 读取。

    优先级：``is_primary=True`` → ``source=eastmoney`` 概念 → 其他概念
    （按 ``theme_name`` 稳定排序取第一个）→ 行业映射。
    """
    mem = _normalize_membership(membership)
    if mem.empty:
        return {}

    out: dict[str, dict] = {}
    for code, group in mem.groupby("code", sort=False):
        picked = None
        for bucket in (
            group[group["is_primary"]],
            group[(~group["is_primary"]) & group["source"].eq("eastmoney")],
            group[(~group["is_primary"]) & group["source"].ne("industry")],
            group[group["source"].eq("industry")],
        ):
            if not bucket.empty:
                picked = bucket.sort_values("theme_name", kind="stable").iloc[0]
                break
        if picked is None:
            picked = group.sort_values("theme_name", kind="stable").iloc[0]
        out[str(code)] = {
            "theme": _text(picked["theme_name"]),
            "theme_code": _text(picked["theme_code"]),
            "theme_source": _text(picked["source"]),
        }
    return out


def explode_features(features: pd.DataFrame, membership: pd.DataFrame | None) -> pd.DataFrame:
    """把单行个股特征按 membership 拆成“个股 × 题材”多行。

    - 输出保留原 features 的全部列，并覆盖 ``theme`` / ``theme_source``，
      追加 ``theme_code``、``is_primary``；
    - 没有 membership 的股票保留一行行业兜底（``theme`` 取原 theme/industry，
      ``theme_source="industry"``、``theme_code=""``）；
    - 最后按 ``(date, code, theme_code)`` 去重。
    """
    if features is None or features.empty:
        return pd.DataFrame()

    df = features.copy()
    if "date" in df.columns:
        df["date"] = df["date"].astype(str).str[:10]
    df["code"] = df["code"].map(_norm_code)
    if "industry" not in df.columns:
        df["industry"] = ""
    df["industry"] = df["industry"].fillna("").astype(str)

    base = df["theme"] if "theme" in df.columns else df["industry"]
    base = pd.Series(base, index=df.index).fillna("").astype(str)
    base = base.where(base.ne(""), df["industry"])
    base = base.where(base.ne(""), "未分类")
    df["_base_theme"] = base
    df["_row_id"] = np.arange(len(df))

    mem = _normalize_membership(membership)
    if mem.empty:
        df["theme"] = df["_base_theme"]
        df["theme_code"] = ""
        df["theme_source"] = "industry"
        df["is_primary"] = False
        out = df.drop(columns=["_base_theme", "_row_id"])
        return (
            out.sort_values(["date", "code", "theme"], kind="stable")
            .drop_duplicates(["date", "code", "theme_code"], keep="first")
            .reset_index(drop=True)
        )

    m = mem.rename(
        columns={
            "theme_name": "_m_theme",
            "theme_code": "_m_code",
            "source": "_m_source",
            "is_primary": "_m_primary",
        }
    )[["code", "_m_theme", "_m_code", "_m_source", "_m_primary"]]
    merged = df.merge(m, on="code", how="left")
    missing = merged["_m_theme"].isna()

    merged["theme"] = merged["_m_theme"].where(~missing, merged["_base_theme"])
    merged["theme_code"] = merged["_m_code"].where(~missing, "").fillna("").astype(str)
    merged["theme_source"] = merged["_m_source"].where(~missing, "industry").fillna("industry").astype(str)
    merged["is_primary"] = merged["_m_primary"].astype("boolean").fillna(False).astype(bool)
    merged = merged.drop(columns=["_m_theme", "_m_code", "_m_source", "_m_primary", "_base_theme", "_row_id"])

    return (
        merged.sort_values(["date", "code", "theme"], kind="stable")
        .drop_duplicates(["date", "code", "theme_code"], keep="first")
        .reset_index(drop=True)
    )


def aggregate_theme_strength(features: pd.DataFrame, membership: pd.DataFrame | None) -> pd.DataFrame:
    """按 ``date × theme_code × theme_name`` 聚合板块强度基础字段。

    输出 ``zt_count/broken_count/max_board/avg_board/zt_1..zt_4plus/zt_1_ratio``、
    ``theme_amount`` 与 ``breadth_up/breadth_down``；
    ``theme_state/leader/assist`` 等由梯队层继续计算，本函数不输出。
    同一股票属于多个题材时在各题材中重复计数（多标签口径）。
    """
    exploded = explode_features(features, membership)
    if exploded.empty:
        return pd.DataFrame(columns=STRENGTH_COLS)

    df = exploded.copy()
    if "theme_code" not in df.columns:
        df["theme_code"] = ""
    if "theme" not in df.columns:
        df["theme"] = ""
    df["theme_code"] = df["theme_code"].fillna("").astype(str)
    df["theme"] = df["theme"].fillna("").astype(str)
    df["theme_name"] = df["theme"]

    for col in ("is_zt", "is_broken"):
        if col in df.columns:
            df[col] = df[col].astype("boolean").fillna(False).astype(bool)
        else:
            df[col] = False
    df["boards"] = pd.to_numeric(df["boards"], errors="coerce").fillna(0.0) if "boards" in df.columns else 0.0
    df["amount"] = pd.to_numeric(df["amount"], errors="coerce").fillna(0.0) if "amount" in df.columns else 0.0
    df["pct_chg"] = (
        pd.to_numeric(df["pct_chg"], errors="coerce").fillna(0.0) if "pct_chg" in df.columns else 0.0
    )
    df["_up"] = (df["pct_chg"] > 0).astype(int)
    df["_down"] = (df["pct_chg"] < 0).astype(int)
    df["_zt"] = df["is_zt"].astype(int)
    df["_broken"] = df["is_broken"].astype(int)

    keys = ["date", "theme_code", "theme_name"]
    base = df.groupby(keys, as_index=False).agg(
        zt_count=("_zt", "sum"),
        broken_count=("_broken", "sum"),
        theme_amount=("amount", "sum"),
        breadth_up=("_up", "sum"),
        breadth_down=("_down", "sum"),
    )

    zt = df[df["is_zt"]].copy()
    if zt.empty:
        zagg = pd.DataFrame(columns=keys + ["max_board", "avg_board", "zt_1", "zt_2", "zt_3", "zt_4plus"])
    else:
        zt["_level"] = zt["boards"].clip(upper=4).astype(int)
        zagg = zt.groupby(keys, as_index=False).agg(
            max_board=("boards", "max"),
            avg_board=("boards", "mean"),
            zt_1=("_level", lambda s: int((s == 1).sum())),
            zt_2=("_level", lambda s: int((s == 2).sum())),
            zt_3=("_level", lambda s: int((s == 3).sum())),
            zt_4plus=("_level", lambda s: int((s >= 4).sum())),
        )

    out = base.merge(zagg, on=keys, how="left")
    for col in ("max_board", "zt_1", "zt_2", "zt_3", "zt_4plus"):
        out[col] = pd.to_numeric(out[col], errors="coerce").fillna(0).astype(int)
    out["avg_board"] = pd.to_numeric(out["avg_board"], errors="coerce").fillna(0.0)
    out["zt_count"] = pd.to_numeric(out["zt_count"], errors="coerce").fillna(0).astype(int)
    out["broken_count"] = pd.to_numeric(out["broken_count"], errors="coerce").fillna(0).astype(int)
    out["breadth_up"] = pd.to_numeric(out["breadth_up"], errors="coerce").fillna(0).astype(int)
    out["breadth_down"] = pd.to_numeric(out["breadth_down"], errors="coerce").fillna(0).astype(int)
    out["theme_amount"] = pd.to_numeric(out["theme_amount"], errors="coerce").fillna(0.0)
    out["zt_1_ratio"] = [
        round(safe_div(float(z1), float(ztotal)), 4)
        for z1, ztotal in zip(out["zt_1"], out["zt_count"])
    ]
    out["theme"] = out["theme_name"]
    return out[STRENGTH_COLS].sort_values(keys, kind="stable").reset_index(drop=True)
