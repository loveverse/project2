"""东财分钟 K 与盘前竞价路径抓取。"""

from __future__ import annotations

import pandas as pd

from qd.logging import get_logger
from qd.utils.symbols import normalize_code

log = get_logger("providers.minute")

MINUTE_COLS = [
    "ts", "open", "high", "low", "close", "volume", "amount", "avg_price",
]
AUCTION_COLS = ["ts", "price", "volume", "amount"]

# 东财成交量单位为“手”（1 手 = 100 股），统一换算为股数
_VOLUME_LOT_SIZE = 100


def _ak():
    import akshare as ak

    return ak


def _col(df: pd.DataFrame, *keys: str) -> str | None:
    for key in keys:
        for col in df.columns:
            if key in str(col):
                return str(col)
    return None


def _num(df: pd.DataFrame, name: str | None, default: float = 0.0) -> pd.Series:
    if name is None:
        return pd.Series(default, index=df.index, dtype="float64")
    return pd.to_numeric(df[name], errors="coerce").fillna(default)


def minute_bars(code: str, start_dt: str, end_dt: str, period: int) -> pd.DataFrame:
    """拉取分钟 K；返回 ts/open/high/low/close/volume/amount/avg_price。

    ``open<=0``（东财分钟行常见）时用同一 DataFrame 的上一根收盘价兜底，
    首根缺失时使用自身收盘价。
    """
    try:
        raw = _ak().stock_zh_a_hist_min_em(
            symbol=normalize_code(code),
            start_date=start_dt,
            end_date=end_dt,
            period=str(period),
            adjust="",
        )
    except Exception as exc:  # noqa: BLE001 - 数据源失败返回空表
        log.warning("东财分钟线拉取失败 %s: %s", code, exc)
        return pd.DataFrame(columns=MINUTE_COLS)
    if raw is None or raw.empty:
        return pd.DataFrame(columns=MINUTE_COLS)

    out = pd.DataFrame()
    ts_col = _col(raw, "时间")
    out["ts"] = raw[ts_col].astype(str) if ts_col else raw.index.astype(str)
    out["open"] = _num(raw, _col(raw, "开盘"))
    out["high"] = _num(raw, _col(raw, "最高"))
    out["low"] = _num(raw, _col(raw, "最低"))
    out["close"] = _num(raw, _col(raw, "收盘"))
    out["volume"] = _num(raw, _col(raw, "成交量")) * _VOLUME_LOT_SIZE
    out["amount"] = _num(raw, _col(raw, "成交额"))
    avg_col = _col(raw, "均价")
    out["avg_price"] = _num(raw, avg_col) if avg_col else out["close"]

    out = out[(out["close"] > 0) & (out["ts"].str.len() >= 16)].copy()
    out = out.reset_index(drop=True)
    out["open"] = out["open"].where(out["open"] > 0)
    out["open"] = out["open"].fillna(out["close"].shift(1)).fillna(out["close"])
    return out[MINUTE_COLS].reset_index(drop=True)


def premarket_path(
    code: str, start_time: str = "09:15:00", end_time: str = "09:25:00"
) -> pd.DataFrame:
    """盘前竞价逐 tick 路径；该接口竞价开始前及历史日期通常无数据。"""
    try:
        raw = _ak().stock_zh_a_hist_pre_min_em(
            symbol=normalize_code(code), start_time=start_time, end_time=end_time
        )
    except Exception as exc:  # noqa: BLE001 - 竞价未开始/无历史数据均返回空表
        log.warning("盘前竞价拉取失败 %s: %s", code, exc)
        return pd.DataFrame(columns=AUCTION_COLS)
    if raw is None or raw.empty:
        return pd.DataFrame(columns=AUCTION_COLS)

    out = pd.DataFrame()
    ts_col = _col(raw, "时间")
    out["ts"] = raw[ts_col].astype(str) if ts_col else raw.index.astype(str)
    price_col = _col(raw, "收盘", "最新")
    out["price"] = _num(raw, price_col) if price_col else 0.0
    out["volume"] = _num(raw, _col(raw, "成交量")) * _VOLUME_LOT_SIZE
    out["amount"] = _num(raw, _col(raw, "成交额"))
    out = out[out["price"] > 0].copy()
    return out[AUCTION_COLS].reset_index(drop=True)
