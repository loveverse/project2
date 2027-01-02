"""同花顺龙虎榜。每次显式查询一个日期、一种榜单，独立于东财入库流程。"""

from __future__ import annotations

import os
from typing import Literal

import httpx
from pydantic import BaseModel, Field, FiniteFloat

from qd.utils.calendar import now_cn

BoardType = Literal["all", "org", "hot_money"]
_URL = "https://fuyao.aicubes.cn/api/a-share/special-data/dragon-tiger-list"


class BoardError(Exception):
    """只向前端传递本地定义的错误，不透传凭据、原始响应或网络异常。"""


class _Stock(BaseModel):
    ticker: str = Field(pattern=r"^[0-9]{6}$")
    thscode: str | None = None
    name: str
    range_days: int
    net_value: FiniteFloat | None = None
    net_rate: FiniteFloat | None = None
    hot_rank: int | None = None
    limit_reason: str | None = None
    org_net_value: FiniteFloat | None = None
    org_buy_num: int | None = None
    org_sell_num: int | None = None
    hot_money_item_net_value: FiniteFloat | None = None


class _Group(BaseModel):
    name: str = Field(min_length=1)
    rows: list[_Stock]


class _Data(BaseModel):
    trade_date: str
    board_type: BoardType
    stock_items: list[_Stock]
    hot_money_items: list[_Group]


def configured() -> bool:
    return bool(os.getenv("HITHINK_FINANCE_API_KEY", "").strip())


def _parse(data: _Data, day: str, kind: BoardType) -> dict:
    if data.trade_date != day or data.board_type != kind:
        raise BoardError("同花顺返回的日期或榜单类型不符，请稍后重试")
    if (kind == "hot_money" and data.stock_items) or (kind != "hot_money" and data.hot_money_items):
        raise BoardError("同花顺返回的榜单结构不符")
    groups = [(g.name, g.rows) for g in data.hot_money_items] if kind == "hot_money" else [("", data.stock_items)]
    result = []
    skipped = 0
    for trader, rows in groups:
        for row in rows:
            # 多日对照仅限明确的三日榜。不把游资在个股的净额替换为全股或跨股汇总。
            if row.range_days not in (1, 3) or (row.thscode and row.thscode.split(".")[0] != row.ticker):
                skipped += 1
                continue
            net = {"all": row.net_value, "org": row.org_net_value,
                   "hot_money": row.hot_money_item_net_value}[kind]
            result.append({
                "code": row.ticker, "name": row.name, "period": "daily" if row.range_days == 1 else "multi",
                "net": net, "trader": trader, "net_rate": row.net_rate, "rank": row.hot_rank,
                "limit_reason": row.limit_reason, "org_buy": row.org_buy_num, "org_sell": row.org_sell_num,
            })
    return {"date": day, "kind": kind, "rows": result, "skipped": skipped,
            "fetched_at": now_cn().isoformat(timespec="seconds")}


def fetch_board(day: str, kind: BoardType, *, transport: httpx.BaseTransport | None = None) -> dict:
    key = os.getenv("HITHINK_FINANCE_API_KEY", "").strip()
    if not key:
        raise BoardError("后端未配置 HITHINK_FINANCE_API_KEY")
    try:
        with httpx.Client(timeout=10, transport=transport) as client:
            response = client.get(_URL, params={"date": day, "board_type": kind}, headers={"X-api-key": key})
        payload = response.json()
        if not isinstance(payload, dict):
            raise BoardError("同花顺响应格式异常")
        code = payload.get("code")
        if response.status_code == 429 or code == 4001:
            if payload.get("message") == "daily_limited":
                raise BoardError("同花顺今日额度已用完，请明日再查")
            raise BoardError("同花顺请求过于频繁，请稍后再查")
        if response.status_code in (401, 403) or code in (2001, 2003, 2004):
            raise BoardError("请检查后端同花顺密钥及龙虎榜权限")
        if code == 3002:
            raise BoardError("同花顺榜单尚未就绪")
        if code in (1002, 1003):
            raise BoardError("请在同花顺支持的一年范围内选择交易日")
        if response.status_code != 200 or code != 0:
            raise BoardError("同花顺查询失败，请稍后重试")
        return _parse(_Data.model_validate(payload.get("data")), day, kind)
    except httpx.HTTPError:
        raise BoardError("同花顺连接失败，请检查网络后重试") from None
    except ValueError:
        raise BoardError("同花顺返回的龙虎榜数据格式异常") from None
