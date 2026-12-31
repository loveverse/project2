"""Baostock 历史日线、股票列表、交易日历。"""

from __future__ import annotations

import pandas as pd

from qd.logging import get_logger
from qd.providers.base import retry, to_float, to_int
from qd.utils.symbols import board_of, is_st_name

log = get_logger("providers.baostock")

_FIELDS = "date,code,open,high,low,close,preclose,volume,amount,turn,pctChg,isST,tradestatus"
_FACTOR_FIELDS = "date,code,close"
ADJ_COLS = ["code", "date", "factor", "source", "quality"]
# baostock 客户端 socket 默认无超时，服务端卡住会永久阻塞（例如启动自检卡在股票列表）
SOCKET_TIMEOUT = 120


def _bs():
    import baostock as bs

    return bs


def login() -> bool:
    bs = _bs()
    result = bs.login()
    if result.error_code != "0":
        log.warning("baostock 登录失败: %s %s", result.error_code, result.error_msg)
        return False
    try:
        from baostock.common import context as bs_context

        sock = getattr(bs_context, "default_socket", None)
        if sock is not None:
            sock.settimeout(SOCKET_TIMEOUT)
    except Exception:  # noqa: BLE001 - 超时设置失败不影响正常调用
        log.warning("baostock socket 超时设置失败，沿用默认无超时")
    return True


def logout() -> None:
    try:
        _bs().logout()
    except Exception:  # noqa: BLE001
        pass


@retry(times=2, delay=1.0)
def stock_basic() -> pd.DataFrame:
    bs = _bs()
    if not login():
        return pd.DataFrame()
    rows = []
    rs = bs.query_stock_basic()
    while rs.next():
        rows.append(rs.get_row_data())
    industry_rows = []
    try:
        rs_ind = bs.query_stock_industry()
        while rs_ind.next():
            industry_rows.append(rs_ind.get_row_data())
        industry_df = pd.DataFrame(industry_rows, columns=rs_ind.fields)
    except Exception:  # noqa: BLE001 - 行业为增强信息
        industry_df = pd.DataFrame()
    logout()
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows, columns=rs.fields)
    df["code"] = df["code"].str.replace("sh.", "", regex=False).str.replace("sz.", "", regex=False)
    if "type" in df.columns:
        # type: 1=股票, 2=指数, 3=其它, 4=可转债, 5=ETF
        df = df[df["type"].astype(str) == "1"]
    df["name"] = df["code_name"]
    df["board"] = df["code"].map(board_of)
    if not industry_df.empty and "industry" in industry_df.columns:
        industry_df = industry_df.copy()
        industry_df["code"] = industry_df["code"].astype(str).str.split(".").str[-1]
        industry_df = industry_df[["code", "industry"]].drop_duplicates("code")
        df = df.merge(industry_df, on="code", how="left")
        df["industry"] = df["industry"].fillna("").astype(str)
    else:
        df["industry"] = ""
    df["list_date"] = df["ipoDate"]
    df["out_date"] = df["outDate"]
    df["is_st"] = df["name"].map(is_st_name)
    df["source"] = "baostock"
    return df[["code", "name", "board", "industry", "list_date", "out_date", "is_st", "source"]]


@retry(times=2, delay=1.0)
def trade_dates(start: str, end: str) -> pd.DataFrame:
    bs = _bs()
    if not login():
        return pd.DataFrame()
    rs = bs.query_trade_dates(start_date=start, end_date=end)
    rows = []
    while rs.next():
        rows.append(rs.get_row_data())
    logout()
    df = pd.DataFrame(rows, columns=rs.fields)
    if df.empty:
        return df
    df = df[df["is_trading_day"] == "1"][["calendar_date"]].rename(columns={"calendar_date": "date"})
    return df


@retry(times=3, delay=1.0)
def daily(code: str, start: str, end: str) -> pd.DataFrame:
    """单只股票不复权日线。code 支持 600000 或 sh.600000。"""
    bs = _bs()
    if not login():
        return pd.DataFrame()
    symbol = code if "." in code else ("sh." if board_of(code) in ("sh", "kc") else "sz.") + code
    rs = bs.query_history_k_data_plus(
        symbol, _FIELDS, start_date=start, end_date=end, frequency="d", adjustflag="3"
    )
    rows = []
    while rs.next():
        rows.append(rs.get_row_data())
    if not rows:
        return pd.DataFrame()
    return _normalize(pd.DataFrame(rows, columns=rs.fields))


def daily_many(
    codes: list[str],
    start: str,
    end: str,
    on_progress=None,
    should_stop=None,
) -> pd.DataFrame:
    """批量拉取（单次登录）。用于首次历史回补，避免每只股票反复登录。"""
    bs = _bs()
    if not login():
        return pd.DataFrame()
    frames = []
    try:
        total = len(codes)
        for i, code in enumerate(codes):
            if should_stop is not None and should_stop():
                break
            symbol = code if "." in code else ("sh." if board_of(code) in ("sh", "kc") else "sz.") + code
            rs = bs.query_history_k_data_plus(
                symbol, _FIELDS, start_date=start, end_date=end, frequency="d", adjustflag="3"
            )
            rows = []
            while rs.next():
                rows.append(rs.get_row_data())
            if rows:
                frames.append(_normalize(pd.DataFrame(rows, columns=rs.fields)))
            if on_progress is not None:
                on_progress(i + 1, total, code)
    finally:
        logout()
    if not frames:
        return pd.DataFrame()
    return pd.concat(frames, ignore_index=True)


def _normalize(df: pd.DataFrame) -> pd.DataFrame:
    df["code"] = df["code"].str.split(".").str[-1]
    for col in ("open", "high", "low", "close", "preclose", "volume", "amount", "turn", "pctChg"):
        df[col] = df[col].map(to_float)
    df["is_st"] = df["isST"].map(lambda x: str(x) == "1")
    df["trade_status"] = df["tradestatus"].map(lambda x: "normal" if str(x) == "1" else "suspended")
    df["source"] = "baostock"
    out = df.rename(columns={"pctChg": "pct_chg", "turn": "turnover"})
    return out[["code", "date", "open", "high", "low", "close", "preclose", "volume", "amount", "turnover", "pct_chg", "is_st", "trade_status", "source"]]


def _symbol(code: str) -> str:
    return code if "." in code else ("sh." if board_of(code) in ("sh", "kc") else "sz.") + code


def _close_series(bs, code: str, start: str, end: str, adjustflag: str) -> pd.DataFrame:
    rs = bs.query_history_k_data_plus(
        _symbol(code), _FACTOR_FIELDS, start_date=start, end_date=end,
        frequency="d", adjustflag=adjustflag,
    )
    rows = []
    while rs.next():
        rows.append(rs.get_row_data())
    if not rows:
        return pd.DataFrame(columns=["date", "close"])
    df = pd.DataFrame(rows, columns=rs.fields)
    df["date"] = df["date"].astype(str).str[:10]
    df["close"] = df["close"].map(to_float)
    return df[["date", "close"]]


def adj_factors(
    codes: list[str],
    start: str,
    end: str,
    on_progress=None,
    should_stop=None,
) -> pd.DataFrame:
    """沪深复权因子：Baostock 后复权(adjustflag=1)/不复权(adjustflag=3) close 比值。"""
    codes = [str(c).strip() for c in codes if str(c).strip()]
    if not codes:
        return pd.DataFrame(columns=ADJ_COLS)
    bs = _bs()
    if not login():
        return pd.DataFrame(columns=ADJ_COLS)
    frames: list[pd.DataFrame] = []
    total = len(codes)
    try:
        for i, code in enumerate(codes):
            if should_stop is not None and should_stop():
                break
            try:
                raw = _close_series(bs, code, start, end, "3")
                hfq = _close_series(bs, code, start, end, "1")
            except Exception as exc:  # noqa: BLE001 - 单只失败不阻塞批量
                log.warning("baostock 复权因子拉取失败 %s: %s", code, exc)
                raw, hfq = pd.DataFrame(), pd.DataFrame()
            if not raw.empty and not hfq.empty:
                merged = raw.rename(columns={"close": "raw_close"}).merge(
                    hfq.rename(columns={"close": "hfq_close"}), on="date", how="inner"
                )
                merged = merged[(merged["raw_close"] > 0) & (merged["hfq_close"] > 0)]
                if not merged.empty:
                    merged["code"] = code
                    merged["factor"] = merged["hfq_close"] / merged["raw_close"]
                    merged["source"] = "baostock"
                    merged["quality"] = "official"
                    frames.append(merged[ADJ_COLS])
            if on_progress is not None:
                on_progress(i + 1, total, code)
    finally:
        logout()
    if not frames:
        return pd.DataFrame(columns=ADJ_COLS)
    return pd.concat(frames, ignore_index=True)[ADJ_COLS].reset_index(drop=True)
