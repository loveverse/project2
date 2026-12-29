"""当日 9:15–9:26 竞价路径抓取。"""

from __future__ import annotations

import pandas as pd

from qd.logging import get_logger
from qd.providers.base import retry, to_float
from qd.utils.symbols import normalize_code

log = get_logger("providers.auction")


def _ak():
    import akshare as ak

    return ak


def _col(df: pd.DataFrame, *keys: str) -> str | None:
    for key in keys:
        for col in df.columns:
            if key in str(col):
                return str(col)
    return None


@retry(times=3, delay=1.0)
def auction_path(code: str, start: str = "09:15:00", end: str = "09:30:00") -> pd.DataFrame:
    """返回竞价分钟路径：ts/price/volume/amount。"""
    df = _ak().stock_zh_a_hist_pre_min_em(symbol=normalize_code(code), start_time=start, end_time=end)
    if df is None or df.empty:
        return pd.DataFrame()
    out = pd.DataFrame()
    out["ts"] = df[_col(df, "时间")].astype(str) if _col(df, "时间") else df.index.astype(str)
    out["price"] = df[_col(df, "收盘", "最新")].map(to_float) if _col(df, "收盘", "最新") else 0.0
    out["volume"] = df[_col(df, "成交量")].map(to_float) if _col(df, "成交量") else 0.0
    out["amount"] = df[_col(df, "成交额")].map(to_float) if _col(df, "成交额") else 0.0
    out = out[out["price"] > 0].copy()
    return out


def summarize(path: pd.DataFrame, preclose: float, prev_amount: float) -> dict:
    """从竞价路径计算汇总指标。"""
    if path is None or path.empty or preclose <= 0:
        return {}
    prices = path["price"].tolist()
    pct = (prices[-1] / preclose - 1) * 100
    path_dd = 0.0
    peak = prices[0]
    for px in prices:
        peak = max(peak, px)
        path_dd = max(path_dd, (peak - px) / peak * 100)
    slope = 0.0
    if len(prices) >= 2:
        slope = (prices[-1] - prices[0]) / preclose * 100
    amount = float(path["amount"].iloc[-1]) if "amount" in path else 0.0
    return {
        "auction_price": prices[-1],
        "auction_pct": pct,
        "auction_amount": amount,
        "prev_amount_ratio": (amount / prev_amount) if prev_amount > 0 else 0.0,
        "path_slope": slope,
        "path_drawdown": path_dd,
    }
