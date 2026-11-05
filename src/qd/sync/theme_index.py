"""板块指数构建：官方概念板块日线优先，缺失时用成分股等权收益回补。

行业兜底题材没有 ``theme_code``，为满足 ``theme_index_daily`` 的
``(theme_code, date)`` 主键约束，统一使用 ``IND_<题材名>`` 作为稳定代码
（与 ``qd.features.theme_membership.theme_key`` 保持一致）。
"""

from __future__ import annotations

import pandas as pd

from qd.features.theme_membership import explode_features, load_membership, theme_key
from qd.utils.calendar import to_date

INDEX_COLS = [
    "theme_code", "theme_name", "date", "open", "high", "low", "close",
    "pct_chg", "amount", "turnover", "source", "quality",
]
WRITE_COLS = [
    "theme_code", "date", "open", "high", "low", "close",
    "pct_chg", "amount", "turnover", "source", "quality",
]


def _empty_index() -> pd.DataFrame:
    return pd.DataFrame(columns=INDEX_COLS)


def _load_price_frame(db, start_iso: str, end_iso: str) -> pd.DataFrame:
    """优先用个股特征表，缺失时退回原始日线。"""
    features = db.query(
        "SELECT date, code, pct_chg, amount, industry "
        "FROM stock_daily_features WHERE date BETWEEN ? AND ?",
        (start_iso, end_iso),
    )
    if features is not None and not features.empty:
        return features
    return db.query(
        "SELECT date, code, pct_chg, amount FROM daily_bars WHERE date BETWEEN ? AND ?",
        (start_iso, end_iso),
    )


def fill_equal_weight_index(
    db,
    cfg: dict | None,
    start: str,
    end: str,
    membership: pd.DataFrame | None = None,
    features: pd.DataFrame | None = None,
) -> int:
    """用成分股等权收益回补缺失的板块指数。

    - 按 ``date × theme_key`` 计算成分等权平均收益，从区间起点开始累计：
      ``close = 100 * cumprod(1 + mean_pct/100)``；
      ``open/high/low`` 简化为 ``close``，``amount`` 为成分成交额合计；
    - 只填补 ``theme_index_daily`` 中缺失的 ``(theme_code, date)``，不覆盖已有行
      （含 ``source=eastmoney`` 的官方数据）；重复执行不会重复改写；
    - 行业题材的 ``theme_code`` 使用 ``IND_<题材名>``；
    - ``features`` 可选传入已计算好的个股特征（含 date/code/pct_chg/amount/theme），
      避免特征流水线尚未写库时产生读库顺序依赖。
    """
    start_iso, end_iso = to_date(start).isoformat(), to_date(end).isoformat()
    if membership is None:
        membership = load_membership(db, cfg)

    if features is None:
        features = _load_price_frame(db, start_iso, end_iso)
    if features is None or features.empty:
        return 0

    # 按日期分块 explode：全历史 4.5M 行 × 多标签直接 explode 会占用数 GB 内存，
    # 分块后每块只保留 20 个交易日的个股 × 题材行，内存可控。
    frame = features.copy()
    frame["date"] = frame["date"].astype(str).str[:10]
    all_dates = sorted(frame["date"].unique().tolist())
    chunk_size = 20
    parts: list[pd.DataFrame] = []
    for offset in range(0, len(all_dates), chunk_size):
        chunk_dates = all_dates[offset: offset + chunk_size]
        subset = frame[frame["date"].isin(chunk_dates)]
        exploded = explode_features(subset, membership)
        if exploded.empty:
            continue
        df = exploded.copy()
        df["date"] = df["date"].astype(str).str[:10]
        df["theme"] = df.get("theme", "").fillna("").astype(str)
        df["theme_code"] = df.get("theme_code", "").fillna("").astype(str)
        df["_key"] = [theme_key(code, name) for code, name in zip(df["theme_code"], df["theme"])]
        df = df[df["_key"].ne("")]
        df["pct_chg"] = pd.to_numeric(df["pct_chg"], errors="coerce")
        df["amount"] = (
            pd.to_numeric(df["amount"], errors="coerce").fillna(0.0)
            if "amount" in df.columns else 0.0
        )
        df = df.dropna(subset=["pct_chg"])
        if df.empty:
            continue
        parts.append(
            df.groupby(["_key", "date"], as_index=False)
            .agg(pct_chg=("pct_chg", "mean"), amount=("amount", "sum"))
        )

    if not parts:
        return 0

    daily = pd.concat(parts, ignore_index=True).sort_values(["_key", "date"], kind="stable")
    daily["close"] = daily.groupby("_key")["pct_chg"].transform(
        lambda s: 100.0 * (1.0 + s / 100.0).cumprod()
    )
    daily["open"] = daily["close"]
    daily["high"] = daily["close"]
    daily["low"] = daily["close"]
    daily["turnover"] = 0.0
    daily["source"] = "equal_weight"
    daily["quality"] = "derived"
    daily = daily.rename(columns={"_key": "theme_code"})

    # 已存在的 (theme_code, date) 一律跳过，只补缺口
    existing = db.query(
        "SELECT theme_code, date FROM theme_index_daily WHERE date BETWEEN ? AND ?",
        (start_iso, end_iso),
    )
    if existing is not None and not existing.empty:
        existing = existing.copy()
        existing["date"] = existing["date"].astype(str).str[:10]
        existing["theme_code"] = existing["theme_code"].fillna("").astype(str)
        existing["_exists"] = True
        merged = daily.merge(existing, on=["theme_code", "date"], how="left")
        daily = merged[merged["_exists"].isna()].drop(columns=["_exists"])

    if daily.empty:
        return 0
    return db.upsert("theme_index_daily", daily[WRITE_COLS], WRITE_COLS)


def load_theme_index(db, start: str, end: str) -> pd.DataFrame:
    """读取区间内的板块指数，统一列并补充 ``theme_name``。

    ``theme_code`` 为空的行按名称关联时不可靠；主流数据已使用
    ``IND_<题材名>`` / ``BKxxxx`` 稳定键，函数会尽量从 ``theme_registry``
    或 ``IND_`` 前缀恢复名称。
    """
    try:
        raw = db.query(
            "SELECT theme_code, date, open, high, low, close, pct_chg, amount, turnover, source, quality "
            "FROM theme_index_daily WHERE date BETWEEN ? AND ? ORDER BY theme_code, date",
            (to_date(start).isoformat(), to_date(end).isoformat()),
        )
    except Exception:  # noqa: BLE001 - 表缺失时返回空
        return _empty_index()
    if raw is None or raw.empty:
        return _empty_index()

    df = raw.copy()
    df["date"] = df["date"].astype(str).str[:10]
    df["theme_code"] = df["theme_code"].fillna("").astype(str)

    try:
        registry = db.query("SELECT theme_code, theme_name FROM theme_registry")
    except Exception:  # noqa: BLE001 - 注册表缺失不影响读取
        registry = pd.DataFrame()
    if registry is not None and not registry.empty:
        registry = registry.copy()
        registry["theme_code"] = registry["theme_code"].astype(str)
        df = df.merge(registry, on="theme_code", how="left")
    else:
        df["theme_name"] = ""
    df["theme_name"] = df["theme_name"].fillna("").astype(str)
    industry = df["theme_code"].str.startswith("IND_")
    df.loc[industry & df["theme_name"].eq(""), "theme_name"] = df.loc[industry, "theme_code"].str[4:]
    return df[INDEX_COLS].reset_index(drop=True)
