"""东方财富每日龙虎榜与买卖前五，按交易日批量抓取，金额单位元。

https://data.eastmoney.com/stock/tradedetail.html
"""

from __future__ import annotations

import datetime as dt
import math
import re
import time
from collections import Counter, defaultdict, deque

import httpx
import pandas as pd

_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
_BOARD = "RPT_DAILYBILLBOARD_DETAILSNEW"
_BUY = "RPT_BILLBOARD_DAILYDETAILSBUY"
_SELL = "RPT_BILLBOARD_DAILYDETAILSSELL"
_COMMON = "TRADE_DATE,TRADE_ID,SECURITY_CODE,"
_BOARD_FIELDS = (
    _COMMON + "SECURITY_NAME_ABBR,SECURITY_TYPE_CODE,EXPLANATION,CLOSE_PRICE,CHANGE_RATE,"
    "BILLBOARD_BUY_AMT,BILLBOARD_SELL_AMT,BILLBOARD_NET_AMT"
)
_SEAT_FIELDS = _COMMON + "OPERATEDEPT_CODE,OPERATEDEPT_NAME,BUY,SELL"
_BOARD_COLUMNS = ["date", "code", "name", "period", "reason", "close", "pct_chg", "buy", "sell", "net"]
_SEAT_COLUMNS = ["date", "code", "period", "seat", "buy_rank", "sell_rank", "buy", "sell", "net"]


def _request(client: httpx.Client, params: dict) -> dict:
    try:
        response = client.get(_URL, params=params)
    except httpx.TransportError:
        response = None
    if response is None or response.is_server_error:
        time.sleep(0.5)
        response = client.get(_URL, params=params)
    response.raise_for_status()
    return response.json()


def _report(client: httpx.Client, date: str, report: str) -> list[dict]:
    # 东财单页上限 500。按披露 ID 和明细字段排序，避免同一股票跨页时乱序。
    sort = "TRADE_ID" if report == _BOARD else "TRADE_ID,BUY,SELL,OPERATEDEPT_CODE"
    params = {
        "reportName": report,
        "columns": _BOARD_FIELDS if report == _BOARD else _SEAT_FIELDS,
        "source": "WEB",
        "client": "WEB",
        "filter": f"(TRADE_DATE='{date}')",
        "sortColumns": sort,
        "sortTypes": ",".join(["1"] * len(sort.split(","))),
        "pageSize": 500,
    }
    rows = []
    page = pages = 1
    count = 0
    while page <= pages:
        data = _request(client, {**params, "pageNumber": page})
        if page == 1 and data.get("code") == 9201 and data.get("message") == "返回数据为空":
            return []
        if not data.get("success") or not data.get("result"):
            raise ValueError(f"{date} 龙虎榜源返回错误 {report} {data.get('message')}")
        result = data["result"]
        if page == 1:
            pages, count = result["pages"], result["count"]
        if (pages, count) != (result["pages"], result["count"]) or not result["data"]:
            raise ValueError(f"{date} 龙虎榜分页数据有变动 {report}")
        for row in result["data"]:
            if row["TRADE_DATE"][:10] != date:
                raise ValueError(f"{date} 龙虎榜结果日期不符")
        rows.extend(result["data"])
        page += 1
    if len(rows) != count:
        raise ValueError(f"{date} 龙虎榜数据不完整 {report} {len(rows)}/{count}")
    return rows


def _period(row: dict) -> str | None:
    # “严重异常”及 10/30 日榜为投资者分类汇总，融资/融券榜只列单侧券商。
    reason = row["EXPLANATION"]
    if row["SECURITY_TYPE_CODE"] != "058001001":
        return None
    if re.search(r"融资|融券|严重异常|(?:10|30|十|三十)个交易日", reason):
        return None
    if not reason.strip():
        raise ValueError("龙虎榜上榜原因缺失")
    return "multi" if re.search(r"连续|累计|最近[三3]个", reason) else "daily"


def _group(rows: list[dict]) -> dict:
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["SECURITY_CODE"], str(row["TRADE_ID"])].append(row)
    return grouped


def _seats(buys: list[dict], sells: list[dict]) -> list[dict]:
    """深/京按双边金额配对，沪市仅在明确同一个具名席位时合并单边披露。"""
    records = []
    unmatched = defaultdict(deque)
    occurrences = [Counter(r["OPERATEDEPT_NAME"].strip() for r in side) for side in (buys, sells)]
    for side, rows in (("BUY", buys), ("SELL", sells)):
        rank_key = side.lower() + "_rank"
        for rank, row in enumerate(sorted(rows, key=lambda x: -x[side]), start=1):
            name = row["OPERATEDEPT_NAME"].strip()
            if not name or rank > 5:
                raise ValueError("龙虎榜席位名称或排名异常")
            buy, sell, dept = row["BUY"], row["SELL"], row["OPERATEDEPT_CODE"]
            # 同名机构专用或股通可以有多行。双边金额相同也只能一对一配对。
            key = (name, dept, buy, sell)
            if (
                (buy is None or sell is None)
                and dept not in (None, "", "0", 0)
                and "机构专用" not in name
                and all(c[name] == 1 for c in occurrences)
            ):
                key = (name, dept)
            if side == "SELL" and unmatched[key]:
                unmatched[key].popleft().update(sell=sell, sell_rank=rank)
                continue
            record = {"seat": name, "buy": buy, "sell": sell, "buy_rank": None, "sell_rank": None}
            record[rank_key] = rank
            records.append(record)
            if side == "BUY":
                unmatched[key].append(record)
    for row in records:
        # 单侧未披露的金额不计入榜单买卖额，不代表真实交易为零。
        row["buy"] = row["buy"] or 0
        row["sell"] = row["sell"] or 0
        row["net"] = round(row["buy"] - row["sell"], 2)
    return records


def fetch_lhb(date: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """沪深京 A 股单日与多日席位榜，同股票同口径多原因仅计一次。"""
    date = dt.date.fromisoformat(date).isoformat()
    with httpx.Client(timeout=10) as client:
        raw = _report(client, date, _BOARD)
        if not raw:
            return pd.DataFrame(columns=_BOARD_COLUMNS), pd.DataFrame(columns=_SEAT_COLUMNS)
        buys = _group(_report(client, date, _BUY))
        sells = _group(_report(client, date, _SELL))

    boards, seats = {}, []
    for row in raw:
        period = _period(row)
        if not period:
            continue
        code = row["SECURITY_CODE"]
        key = code, str(row["TRADE_ID"])
        if not re.fullmatch(r"[0-9]{6}", code) or key not in buys or key not in sells:
            raise ValueError(f"{date} {code} 龙虎榜席位缺失")
        amounts = {
            "buy": row["BILLBOARD_BUY_AMT"],
            "sell": row["BILLBOARD_SELL_AMT"],
            "net": round(row["BILLBOARD_NET_AMT"], 2),
        }
        details = _seats(buys[key], sells[key])
        for field, value in amounts.items():
            if not math.isclose(sum(r[field] for r in details), value, rel_tol=0, abs_tol=0.05):
                raise ValueError(f"{date} {code} 龙虎榜席位与榜单金额不符 {field}")
        existing = boards.get((code, period))
        if existing:
            if any(existing[k] != v for k, v in amounts.items()):
                raise ValueError(f"{date} {code} 同口径龙虎榜金额冲突")
            if row["EXPLANATION"] not in existing["reason"].split("；"):
                existing["reason"] += "；" + row["EXPLANATION"]
            continue
        identity = {"date": date, "code": code, "period": period}
        boards[code, period] = {
            **identity,
            "name": row["SECURITY_NAME_ABBR"],
            "reason": row["EXPLANATION"],
            "close": row["CLOSE_PRICE"],
            "pct_chg": row["CHANGE_RATE"],
            **amounts,
        }
        seats.extend({**identity, **r} for r in details)
    return pd.DataFrame(boards.values(), columns=_BOARD_COLUMNS), pd.DataFrame(seats, columns=_SEAT_COLUMNS)
