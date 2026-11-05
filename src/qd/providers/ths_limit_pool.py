"""同花顺涨停池（含涨停原因）免费接口。"""

from __future__ import annotations

import datetime as dt
import json
import re
import urllib.parse
import urllib.request
from typing import Any

import pandas as pd

from qd.logging import get_logger
from qd.providers.base import retry, to_float, to_int

log = get_logger("providers.ths_limit_pool")

_URL = "https://data.10jqka.com.cn/dataapi/limit_up/limit_up_pool"
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Referer": "https://data.10jqka.com.cn/market/ztgc/",
}
_FILTER = "HS,GEM2STAR"
# 不传 field 时接口只返回精简字段；该列表才会带出涨停原因/封单/时间等列
_FIELDS = "199112,10,9001,330323,330324,330325,9002,330329,133971,133970,1968584,3475914,9003,9004"
_MAX_PAGES = 20
_TZ = dt.timezone(dt.timedelta(hours=8))
_HIGH_DAYS_RE = re.compile(r"(\d+)\s*天\s*(\d+)\s*板")

COLUMNS = [
    "code", "name", "reason_raw", "first_seal_time", "last_seal_time",
    "seal_amount", "open_count", "boards", "boards_desc", "limit_type",
    "seal_success_rate", "float_market_cap", "turnover_rate", "close", "pct_chg",
]


def _date_str(date: str) -> str:
    """统一为 YYYYMMDD，兼容 YYYY-MM-DD 与 YYYYMMDD。"""
    text = str(date).strip()
    if "-" in text:
        return dt.date.fromisoformat(text[:10]).strftime("%Y%m%d")
    return text[:8]


def _status_code(payload: dict) -> int:
    return to_int((payload or {}).get("status_code"), 0)


@retry(times=3, delay=1.0)
def _request_json(url: str) -> dict:
    req = urllib.request.Request(url, headers=_HEADERS)
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8", "ignore"))


def fetch_page(date: str, page: int = 1, limit: int = 200) -> dict:
    """请求单页原始 JSON；网络/解析失败由 retry 重试后抛出。"""
    params = {
        "page": int(page),
        "limit": int(limit),
        "field": _FIELDS,
        "filter": _FILTER,
        "order_field": "330329",
        "order_type": 0,
        "date": _date_str(date),
        "_": 1,
    }
    return _request_json(_URL + "?" + urllib.parse.urlencode(params))


def _fmt_time(hour: int, minute: int, second: int) -> str:
    if not (0 <= hour <= 23 and 0 <= minute <= 59 and 0 <= second <= 59):
        return ""
    return f"{hour:02d}:{minute:02d}:{second:02d}"


def _to_time(value: Any) -> str:
    """epoch 秒、毫秒、HHMMSS（如 092500）或 HH:MM:SS 统一转为 HH:MM:SS。"""
    if value is None or value == "" or value == "-":
        return ""
    text = str(value).strip()
    if not text or text.lower() == "nan":
        return ""
    if ":" in text:
        parts = text.split(":")
        try:
            nums = [int(float(p)) for p in parts]
        except ValueError:
            return ""
        if len(nums) == 3:
            return _fmt_time(nums[0], nums[1], nums[2])
        if len(nums) == 2:
            return _fmt_time(nums[0], nums[1], 0)
        return ""
    try:
        number = float(text)
    except ValueError:
        return ""
    if number >= 1e12:
        number /= 1000.0
    if number >= 1e8:
        try:
            return dt.datetime.fromtimestamp(number, tz=_TZ).strftime("%H:%M:%S")
        except (OSError, OverflowError, ValueError):
            return ""
    digits = text.split(".")[0].zfill(6)
    if len(digits) != 6 or not digits.isdigit():
        return ""
    return _fmt_time(int(digits[0:2]), int(digits[2:4]), int(digits[4:6]))


def _boards(desc: str) -> int:
    match = _HIGH_DAYS_RE.search(str(desc or ""))
    if not match:
        return 1
    return max(1, int(match.group(2)))


def _normalize(rows: list[dict]) -> pd.DataFrame:
    records: list[dict] = []
    for row in rows:
        code = str(row.get("code") or "").strip()
        if not code:
            continue
        boards_desc = str(row.get("high_days") or "").strip()
        records.append(
            {
                "code": code.zfill(6),
                "name": str(row.get("name") or "").strip(),
                "reason_raw": str(row.get("reason_type") or row.get("lu_desc") or "").strip(),
                "first_seal_time": _to_time(row.get("first_limit_up_time")),
                "last_seal_time": _to_time(row.get("last_limit_up_time")),
                "seal_amount": to_float(row.get("order_amount")),
                "open_count": to_int(row.get("open_num")),
                "boards": _boards(boards_desc),
                "boards_desc": boards_desc,
                "limit_type": str(row.get("limit_up_type") or "").strip(),
                "seal_success_rate": to_float(row.get("limit_up_suc_rate")),
                "float_market_cap": to_float(row.get("currency_value")),
                "turnover_rate": to_float(row.get("turnover_rate")),
                "close": to_float(row.get("close") or row.get("latest")),
                "pct_chg": to_float(row.get("pct_chg") or row.get("change_rate")),
            }
        )
    return pd.DataFrame(records, columns=COLUMNS)


def pool(date: str, limit: int = 200) -> pd.DataFrame:
    """拉取某日全部涨停池（自动翻页，最多 20 页）；接口异常时抛出。"""
    day = _date_str(date)
    rows: list[dict] = []
    page = 1
    while page <= _MAX_PAGES:
        payload = fetch_page(day, page, limit)
        if _status_code(payload) != 0:
            log.warning("同花顺涨停池返回异常状态: %s (date=%s page=%s)", payload.get("status_code"), day, page)
            return pd.DataFrame(columns=COLUMNS)
        data = payload.get("data") or {}
        info = data.get("info") or []
        if not info:
            break
        rows.extend(info)
        page_info = data.get("page") or {}
        total = to_int(page_info.get("total"), 0)
        pages = to_int(page_info.get("count"), 0)
        if total and len(rows) >= total:
            break
        if pages and page >= pages:
            break
        page += 1
    if not rows:
        return pd.DataFrame(columns=COLUMNS)
    df = _normalize(rows)
    log.info("同花顺涨停池 %s: %d 行", day, len(df))
    return df
