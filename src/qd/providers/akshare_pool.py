"""东财近期涨停/炸板/跌停/昨涨停/强势股池（约近 15 个交易日）。"""

from __future__ import annotations

import pandas as pd

from qd.logging import get_logger
from qd.providers.base import retry, to_float, to_int
from qd.utils.symbols import board_of

log = get_logger("providers.akshare_pool")


def _ak():
    import akshare as ak

    return ak


def _col(df: pd.DataFrame, *keys: str) -> str | None:
    for key in keys:
        for col in df.columns:
            if key in str(col):
                return str(col)
    return None


def _base(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    out = pd.DataFrame(index=df.index)
    out["code"] = df[_col(df, "代码")].astype(str).str.zfill(6) if _col(df, "代码") else ""
    out["name"] = df[_col(df, "名称")].astype(str) if _col(df, "名称") else ""
    pct = _col(df, "涨跌幅")
    out["pct_chg"] = df[pct].map(to_float) if pct else 0.0
    industry = _col(df, "行业", "板块")
    out["industry"] = df[industry].astype(str) if industry else ""
    out["board"] = out["code"].map(board_of)
    return out


@retry(times=3, delay=1.0)
def zt_pool(date: str) -> pd.DataFrame:
    ak = _ak()
    df = ak.stock_zt_pool_em(date=date.replace("-", ""))
    if df is None or df.empty:
        return pd.DataFrame()
    out = _base(df)
    out["boards"] = df[_col(df, "连板数")].map(to_int) if _col(df, "连板数") else 1
    out["seal_amount"] = df[_col(df, "封板资金")].map(to_float) if _col(df, "封板资金") else 0.0
    out["first_seal_time"] = df[_col(df, "首次封板时间")].astype(str) if _col(df, "首次封板时间") else ""
    out["last_seal_time"] = df[_col(df, "最后封板时间")].astype(str) if _col(df, "最后封板时间") else ""
    out["broken_times"] = df[_col(df, "炸板次数")].map(to_int) if _col(df, "炸板次数") else 0
    out["zt_stat"] = df[_col(df, "涨停统计")].astype(str) if _col(df, "涨停统计") else ""
    out["date"] = date
    out["quality"] = "official"
    return out[["date", "code", "name", "boards", "seal_amount", "first_seal_time", "last_seal_time", "broken_times", "zt_stat", "industry", "quality"]]


@retry(times=3, delay=1.0)
def zb_pool(date: str) -> pd.DataFrame:
    df = _ak().stock_zt_pool_zbgc_em(date=date.replace("-", ""))
    if df is None or df.empty:
        return pd.DataFrame()
    out = _base(df)
    out["date"] = date
    out["quality"] = "official"
    return out[["date", "code", "name", "industry", "quality"]]


@retry(times=3, delay=1.0)
def dt_pool(date: str) -> pd.DataFrame:
    df = _ak().stock_zt_pool_dtgc_em(date=date.replace("-", ""))
    if df is None or df.empty:
        return pd.DataFrame()
    out = _base(df)
    out["date"] = date
    out["quality"] = "official"
    return out[["date", "code", "name", "industry", "quality"]]


@retry(times=3, delay=1.0)
def prev_zt_pool(date: str) -> pd.DataFrame:
    df = _ak().stock_zt_pool_previous_em(date=date.replace("-", ""))
    if df is None or df.empty:
        return pd.DataFrame()
    out = _base(df)
    out["date"] = date
    out["quality"] = "official"
    return out[["date", "code", "name", "pct_chg", "industry", "quality"]]


@retry(times=3, delay=1.0)
def strong_pool(date: str) -> pd.DataFrame:
    df = _ak().stock_zt_pool_strong_em(date=date.replace("-", ""))
    if df is None or df.empty:
        return pd.DataFrame()
    out = _base(df)
    out["date"] = date
    out["quality"] = "official"
    return out[["date", "code", "name", "pct_chg", "industry", "quality"]]


def index_daily(symbol: str = "sh000001") -> pd.DataFrame:
    """指数日线：东财优先（收盘后当日即可取到），新浪兜底。

    新浪 ``stock_zh_index_daily`` 在收盘后仍可能停留在前一日，
    导致收盘同步写入 0 行并留下永久缺口。
    """
    df = pd.DataFrame()
    try:
        df = _ak().stock_zh_index_daily_em(symbol=symbol)
    except Exception as exc:  # noqa: BLE001 - 东财失败时回退新浪
        log.warning("东财指数日线拉取失败 %s: %s", symbol, exc)
        df = pd.DataFrame()
    if df is None or df.empty:
        df = _ak().stock_zh_index_daily(symbol=symbol)
    if df is None or df.empty:
        return pd.DataFrame()
    df = df.rename(columns={"date": "date"})
    df["code"] = symbol
    for col in ("open", "high", "low", "close"):
        if col in df.columns:
            df[col] = df[col].map(to_float)
    if "amount" not in df.columns:
        df["amount"] = 0.0
    df = df.copy()
    df["preclose"] = df["close"].shift(1).fillna(df["open"])
    df["pct_chg"] = (df["close"] / df["preclose"] - 1) * 100
    return df[["code", "date", "open", "high", "low", "close", "preclose", "amount", "pct_chg"]]
