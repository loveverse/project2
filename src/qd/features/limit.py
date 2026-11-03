"""涨跌停、炸板、连板与涨停统计推导。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from qd.utils.symbols import board_of, is_st_name


def add_limit_fields(bars: pd.DataFrame, basic: pd.DataFrame | None = None) -> pd.DataFrame:
    """输入含 code/date/OHLC/preclose 的日线，输出附加字段。"""
    if bars.empty:
        return bars.copy()
    df = bars.copy()
    df["date"] = df["date"].astype(str).str[:10]
    df["code"] = df["code"].astype(str).str.zfill(6)
    if basic is not None and not basic.empty and "industry" in basic.columns:
        info = basic[["code", "name", "industry"]].drop_duplicates("code")
        df = df.merge(info, on="code", how="left", suffixes=("", "_basic"))
    if "name" not in df.columns:
        df["name"] = ""
    df["name"] = df["name"].fillna("").astype(str)

    st_flag = df["is_st"].fillna(False).astype(bool) if "is_st" in df.columns else df["name"].map(is_st_name)
    df["is_st"] = st_flag
    boards = df["code"].map(board_of)
    pct = np.where(st_flag, 0.05, np.where(boards.isin(["cy", "kc"]), 0.20, np.where(boards == "bj", 0.30, 0.10)))
    preclose = df["preclose"].astype(float).replace(0, np.nan).ffill().fillna(df["close"].astype(float))
    up = np.floor(preclose.to_numpy() * (1 + pct) * 100 + 0.5) / 100
    down = np.floor(preclose.to_numpy() * (1 - pct) * 100 + 0.5) / 100
    close = df["close"].astype(float).to_numpy()
    high = df["high"].astype(float).to_numpy()

    ok = df.get("trade_status", pd.Series("normal", index=df.index)).astype(str).ne("suspended").to_numpy()
    df["limit_up"] = up
    df["limit_down"] = np.maximum(down, 0)
    df["is_zt"] = ok & (np.abs(close - up) <= 0.005)
    df["is_dt"] = ok & (np.abs(close - down) <= 0.005)
    df["is_broken"] = ok & (np.abs(high - up) <= 0.005) & (close < up - 0.005)
    df["pct_chg"] = (close / preclose.to_numpy() - 1) * 100
    if "amount" not in df.columns:
        df["amount"] = 0.0

    df = df.sort_values(["code", "date"]).reset_index(drop=True)
    zt = df["is_zt"].astype(int)
    # 连板：组内连续为 1 的累计，遇到 0 归零
    board_values = pd.Series(0, index=df.index, dtype=int)
    for _, g in df.groupby("code", sort=False):
        streak = 0
        vals = []
        for flag in g["is_zt"]:
            streak = streak + 1 if flag else 0
            vals.append(streak)
        board_values.loc[g.index] = vals
    df["boards"] = board_values
    group = df.groupby("code", sort=False)
    df["zt_5d"] = group["is_zt"].transform(lambda s: s.astype(int).rolling(5, min_periods=1).sum()).astype(int)
    df["zt_10d"] = group["is_zt"].transform(lambda s: s.astype(int).rolling(10, min_periods=1).sum()).astype(int)
    return df


def limit_board_counts(df: pd.DataFrame) -> pd.DataFrame:
    """按日统计涨停/跌停/炸板与连板分布。"""
    rows = []
    for date, g in df.groupby("date", sort=True):
        zt = g[g["is_zt"]]
        counts = zt["boards"].clip(upper=4).value_counts()
        rows.append(
            {
                "date": date,
                "zt_count": int(len(zt)),
                "dt_count": int(g["is_dt"].sum()),
                "broken_count": int(g["is_broken"].sum()),
                "zt_1_count": int(counts.get(1, 0)),
                "zt_2_count": int(counts.get(2, 0)),
                "zt_3_count": int(counts.get(3, 0)),
                "zt_4plus_count": int(counts.get(4, 0)),
                "max_board": int(zt["boards"].max()) if len(zt) else 0,
                "avg_board": float(zt["boards"].mean()) if len(zt) else 0.0,
                "high_board_count": int((zt["boards"] >= 3).sum()),
            }
        )
    return pd.DataFrame(rows)
