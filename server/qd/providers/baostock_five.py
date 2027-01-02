"""BaoStock 5 分钟不复权行情。单一会话串行读取，区分正常结束和满页后断线。"""

from __future__ import annotations

import time
from contextlib import contextmanager

import pandas as pd

from qd.providers import baostock_daily

FIELDS = "date,time,code,open,high,low,close,volume,amount,adjustflag"
PRICES = ["open", "high", "low", "close"]
MEASURES = [*PRICES, "volume", "amount"]


class SourceError(RuntimeError):
    """读取未完成。上层必须丢弃本次不完整的结果并保留断点。"""


@contextmanager
def session():
    if not baostock_daily.login():
        raise SourceError("BaoStock 登录失败")
    try:
        yield baostock_daily._bs()
    finally:
        baostock_daily.logout()


def fetch(bs, code: str, start: str, end: str, *, on_page=None) -> tuple[pd.DataFrame, dict]:
    """on_page 在每次真正发起查询前执行，便于对后续页一并计数。"""
    from baostock.common.contants import BAOSTOCK_PER_PAGE_COUNT

    t0 = time.monotonic()
    if on_page:
        on_page()
    rs = bs.query_history_k_data_plus(
        baostock_daily._symbol(code), FIELDS, start_date=start, end_date=end, frequency="5", adjustflag="3"
    )
    rows = []
    pages = 1
    while True:
        if rs.error_code != "0":
            raise SourceError(f"{code} 第 {pages} 页 {rs.error_code} {rs.error_msg}")
        if int(rs.cur_page_num) != pages or list(rs.fields) != FIELDS.split(","):
            raise SourceError(f"{code} 第 {pages} 页页码或字段异常")
        size = len(rs.data)
        # 用 SDK 逐行消费当前页。next() 在满页后才会向服务器发起下一次请求。
        for _ in range(size):
            rows.append(rs.get_row_data())
        if size != BAOSTOCK_PER_PAGE_COUNT:
            break
        if on_page:
            on_page()
        pages += 1
        more = rs.next()
        if not more:
            # SDK 对空响应也返回 False，此时仍持有上一页，不能据此判定翻页成功。
            if rs.error_code != "0" or rs.data or int(rs.cur_page_num) != pages:
                raise SourceError(f"{code} 第 {pages} 页中断 {rs.error_code} {rs.error_msg}")
            break
    return pd.DataFrame(rows, columns=FIELDS.split(",")), {
        "pages": pages,
        "seconds": round(time.monotonic() - t0, 3),
        "terminal": "end",
    }


def normalize(raw: pd.DataFrame, code: str, start: str, end: str) -> pd.DataFrame:
    """只转换类型。保留重复、零量和异常时段，交给对账层逐项报告。"""
    sym = baostock_daily._symbol(code)
    if not raw["code"].eq(sym).all() or not raw["adjustflag"].eq("3").all():
        raise SourceError(f"{code} 返回标的或复权类型不符")
    stamp = raw["time"].astype(str)
    if not stamp.str.fullmatch(r"[0-9]{12}00000").all():
        raise SourceError(f"{code} 分钟时间格式异常")
    ts = pd.to_datetime(stamp.str[:12], format="%Y%m%d%H%M", errors="raise")
    if not ts.dt.strftime("%Y-%m-%d").eq(raw["date"]).all() or not raw["date"].between(start, end).all():
        raise SourceError(f"{code} 交易日与时间不符或越界")
    frame = raw[["date", *MEASURES]].copy()
    for field in MEASURES:
        frame[field] = pd.to_numeric(frame[field], errors="raise").astype("float64")
    frame["code"] = code
    frame["ts"] = ts
    return frame[["code", "date", "ts", *MEASURES]].sort_values("ts", kind="stable").reset_index(drop=True)
