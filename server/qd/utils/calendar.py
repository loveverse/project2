"""交易日历：优先使用已入库的 trade_calendar，退化到工作日。"""

from __future__ import annotations

import datetime as dt
from typing import Iterable

import pandas as pd


def to_date(value) -> dt.date:
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    if isinstance(value, pd.Timestamp):
        return value.date()
    return dt.date.fromisoformat(str(value)[:10])


def trading_days(start, end, calendar: Iterable | None = None) -> list[dt.date]:
    start, end = to_date(start), to_date(end)
    if calendar is not None:
        days = sorted({to_date(d) for d in calendar if start <= to_date(d) <= end})
        if days:
            return days
    days = []
    cur = start
    while cur <= end:
        if cur.weekday() < 5:
            days.append(cur)
        cur += dt.timedelta(days=1)
    return days


def previous_trading_day(date, calendar: Iterable) -> dt.date | None:
    target = to_date(date)
    earlier = [to_date(d) for d in calendar if to_date(d) < target]
    return max(earlier) if earlier else None


def next_trading_day(date, calendar: Iterable) -> dt.date | None:
    target = to_date(date)
    later = [to_date(d) for d in calendar if to_date(d) > target]
    return min(later) if later else None


def is_trading_day(date, calendar: Iterable) -> bool:
    target = to_date(date)
    return target in {to_date(d) for d in calendar}


def now_cn() -> dt.datetime:
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=8)))
