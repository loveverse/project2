"""个股特征：一字板、题材映射、封板质量代理、与锚/题材龙头的关系。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from qd.features.ladder import first_seal_minutes, map_theme


def _official_quality(df: pd.DataFrame, boards: pd.Series, is_one_word: pd.Series) -> pd.Series:
    """官方封单额/首封时间可用时的封板质量；否则返回 NaN。"""
    amount = (
        pd.to_numeric(df["official_seal_amount"], errors="coerce")
        if "official_seal_amount" in df.columns
        else pd.Series(np.nan, index=df.index, dtype="float64")
    )
    minutes = (
        pd.to_numeric(df["official_first_seal"].map(first_seal_minutes), errors="coerce")
        if "official_first_seal" in df.columns
        else pd.Series(np.nan, index=df.index, dtype="float64")
    )
    available = amount.notna() | minutes.notna()
    if not bool(available.any()):
        return pd.Series(np.nan, index=df.index, dtype="float64")

    seal_pct = amount.groupby([df["date"], df["theme"]]).rank(pct=True).fillna(0.0)
    first_early = (1.0 - (minutes - 570.0).clip(lower=0.0, upper=330.0) / 330.0).fillna(0.0)
    quality = 0.45 * seal_pct + 0.30 * first_early + 0.15 * (boards / 5.0) + 0.10
    # 一字板无法买入，质量分上做适度惩罚（不改变其“封得最强”的客观事实）
    quality = quality.where(~is_one_word.astype(bool), quality * 0.90)
    return quality.clip(0, 1).where(available)


def add_stock_fields(features: pd.DataFrame, theme_map: dict[str, list[str]] | None = None) -> pd.DataFrame:
    """在涨跌停特征基础上补充 theme、is_one_word、seal_quality。

    seal_quality 优先使用官方封单额（题材内分位）、首封时间、连板高度与
    一字板惩罚；官方数据缺失时退回代理值（一字板 > 连板 > 首板，
    开盘抢筹越高越好）；炸板或未涨停为 0。
    """
    if features.empty:
        return features.copy()
    df = features.copy()
    df["date"] = df["date"].astype(str).str[:10]
    df["industry"] = df.get("industry", pd.Series("", index=df.index)).fillna("").astype(str)
    df["theme"] = df["industry"].map(lambda x: map_theme(x, theme_map or {}))
    df["theme_source"] = np.where(df["theme"].eq(df["industry"]), "industry", "map")

    for col in ("open", "high", "low", "close", "preclose"):
        df[col] = df[col].astype(float)
    df["is_one_word"] = (
        df["is_zt"].astype(bool)
        & ((df["high"] - df["low"]).abs() <= 0.005)
        & ((df["open"] - df["high"]).abs() <= 0.005)
        & (df["high"] > 0)
    )
    open_gap = df["open"] / df["preclose"].replace(0, np.nan) - 1
    boards = df["boards"].astype(float).clip(upper=5)
    proxy = (
        0.50
        + 0.20 * df["is_one_word"].astype(float)
        + 0.15 * (boards / 5.0)
        + 0.15 * open_gap.fillna(0).clip(0, 0.10) / 0.10
    ).clip(0, 1)
    official = _official_quality(df, boards, df["is_one_word"])
    quality = official.where(official.notna(), proxy)
    df["seal_quality"] = np.where(df["is_zt"].astype(bool), quality.clip(0, 1), 0.0)
    return df


def attach_anchor_relations(
    features: pd.DataFrame,
    theme_daily: pd.DataFrame,
    market_anchors: pd.DataFrame,
    anchor_history: pd.DataFrame,
) -> pd.DataFrame:
    """补充 anchor_relation / anchor_alignment / anchor_risk。

    - market_anchor：当日市场最高板锚
    - prev_anchor：仍在观察窗口的前周期龙头
    - theme_leader：题材最高板龙头
    - assist：同题材涨停小弟（题材涨停≥2）
    - follower：同题材非涨停跟风
    """
    if features.empty:
        return features.copy()
    df = features.copy()
    df["date"] = df["date"].astype(str).str[:10]

    anchor_map: dict[str, str] = {}
    if market_anchors is not None and not market_anchors.empty:
        anchor_map = dict(
            zip(
                market_anchors["date"].astype(str).str[:10],
                market_anchors["anchor_code"].fillna("").astype(str),
            )
        )
    prev_anchor_map: dict[str, str] = {}
    if anchor_history is not None and not anchor_history.empty:
        prev = anchor_history[anchor_history["role"] == "prev_anchor"]
        prev_anchor_map = dict(zip(prev["date"].astype(str).str[:10], prev["code"].astype(str)))

    df["market_anchor_code"] = df["date"].map(anchor_map).fillna("")
    df["prev_anchor_code"] = df["date"].map(prev_anchor_map).fillna("")

    if theme_daily is not None and not theme_daily.empty:
        leaders = theme_daily[["date", "theme", "leader_code", "zt_count"]].copy()
        leaders["date"] = leaders["date"].astype(str).str[:10]
        leaders["leader_code"] = leaders["leader_code"].fillna("").astype(str)
    else:
        leaders = pd.DataFrame(columns=["date", "theme", "leader_code", "zt_count"])

    leaders = leaders.rename(columns={"leader_code": "theme_leader_code", "zt_count": "theme_zt_count"})
    leader_state = df[["date", "code", "is_zt", "is_broken"]].rename(
        columns={"code": "theme_leader_code", "is_zt": "leader_zt", "is_broken": "leader_broken"}
    )
    leaders = leaders.merge(leader_state, on=["date", "theme_leader_code"], how="left")
    df = df.merge(leaders, on=["date", "theme"], how="left")
    df["theme_leader_code"] = df["theme_leader_code"].fillna("").astype(str)
    df["theme_zt_count"] = df["theme_zt_count"].fillna(0).astype(int)
    df["leader_zt"] = df["leader_zt"].astype("boolean").fillna(False).astype(bool)
    df["leader_broken"] = df["leader_broken"].astype("boolean").fillna(False).astype(bool)

    code = df["code"].astype(str)
    is_zt = df["is_zt"].astype(bool)
    is_one_word = df["is_one_word"].astype(bool)
    has_leader = df["theme_leader_code"].ne("")
    df["anchor_relation"] = np.select(
        [
            (df["market_anchor_code"].ne("")) & code.eq(df["market_anchor_code"]),
            (df["prev_anchor_code"].ne("")) & code.eq(df["prev_anchor_code"]),
            has_leader & code.eq(df["theme_leader_code"]),
            is_zt & df["theme_zt_count"].ge(2),
            df["theme_zt_count"].ge(2),
        ],
        ["market_anchor", "prev_anchor", "theme_leader", "assist", "follower"],
        default="none",
    )

    is_leader = has_leader & code.eq(df["theme_leader_code"])
    df["anchor_alignment"] = np.select(
        [
            is_leader & is_one_word,
            is_leader & is_zt,
            has_leader & df["leader_zt"],
            has_leader & df["leader_broken"],
            has_leader,
        ],
        ["leader_accel", "leader_zt", "leader_zt", "leader_broken", "leader_weak"],
        default="no_leader",
    )

    df["anchor_risk"] = np.select(
        [
            code.eq(df["market_anchor_code"]) & df["market_anchor_code"].ne("") & ~is_zt,
            df["leader_broken"],
            has_leader & ~df["leader_zt"],
        ],
        [0.9, 0.6, 0.3],
        default=0.0,
    )
    return df.drop(
        columns=["theme_leader_code", "theme_zt_count", "leader_zt", "leader_broken", "market_anchor_code", "prev_anchor_code"],
        errors="ignore",
    )
