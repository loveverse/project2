"""东财经营分析的主营构成与同期合并利润表，金额为人民币元，占比为百分数。"""

from __future__ import annotations

import datetime as dt
import math
import re

import httpx

from qd.utils.symbols import board_of

_BUSINESS = "https://emweb.securities.eastmoney.com/PC_HSF10/BusinessAnalysis"
_INCOME = "https://datacenter-web.eastmoney.com/api/data/v1/get"
_DIMENSIONS = {"1": "industry", "2": "product"}


def _symbol(code: str) -> str:
    if not re.fullmatch(r"[0-9]{6}", code):
        raise ValueError("股票代码须为六位数字")
    market = board_of(code)
    return {"sh": "SH", "kc": "SH", "bj": "BJ", "sz": "SZ", "cy": "SZ"}[market] + code


def business_url(code: str) -> str:
    return f"{_BUSINESS}/Index?type=web&code={_symbol(code)}"


def _number(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _period(row: dict, code: str) -> str:
    if not isinstance(row, dict) or row.get("SECURITY_CODE") != code:
        raise ValueError(f"{code} 东财财报股票代码不符")
    return dt.datetime.fromisoformat(str(row.get("REPORT_DATE"))).date().isoformat()


def _statements(client: httpx.Client, code: str) -> dict[str, dict]:
    # 合并利润表按报告期累计。部分公司的营业总收入还含利息等，与营业收入有别。
    response = client.get(
        _INCOME,
        params={
            "reportName": "RPT_F10_FINANCE_GINCOME",
            "columns": "SECURITY_CODE,REPORT_DATE,NOTICE_DATE,CURRENCY,OPERATE_INCOME",
            "filter": f'(SECURITY_CODE="{code}")',
            "sortColumns": "REPORT_DATE",
            "sortTypes": "-1",
            "pageSize": 200,
            "source": "WEB",
            "client": "WEB",
        },
    )
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict) or not data.get("success") or not isinstance(data.get("result"), dict):
        raise ValueError(f"{code} 东财合并利润表查询失败")
    rows = data["result"].get("data")
    if not isinstance(rows, list) or not rows:
        raise ValueError(f"{code} 东财合并利润表格式异常")
    statements = {}
    for row in rows:
        period = _period(row, code)
        if period in statements:
            raise ValueError(f"{code} 东财合并利润表报告期重复 {period}")
        statements[period] = row
    return statements


def _percentage(revenue: float | None, total: float | None, recorded: float | None) -> float | None:
    if revenue is None or total is None or total <= 0 or not 0 <= revenue <= total:
        return None
    ratio = revenue / total
    # MBI_RATIO 为小数，通常保留六位。历史报表重述可能使两表口径不一致。
    if recorded is not None and not math.isclose(recorded, ratio, abs_tol=1e-6):
        return None
    return round(ratio * 100, 6)


def fetch_business(code: str) -> list[dict]:
    """取沪深京个股各期分产品、分行业明细。公告日来自合并利润表，不保证为初始版本。

    不叠加行业、产品或抵销前的分项。仅在有同期人民币营业收入时计算占比。
    HTTP 及上游异常直接抛出，便于调用方区分请求失败和没有分项。
    """
    source_url = business_url(code)
    with httpx.Client(timeout=4.0) as client:
        response = client.get(f"{_BUSINESS}/PageAjax", params={"code": _symbol(code)})
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict) or data.get("status") == -1 or not isinstance(data.get("zygcfx"), list):
            raise ValueError(f"{code} 东财主营构成返回异常")
        if not data["zygcfx"]:
            return []
        statements = _statements(client, code)

    items = []
    for row in data["zygcfx"]:
        period = _period(row, code)
        dimension = _DIMENSIONS.get(str(row.get("MAINOP_TYPE")))
        name = str(row.get("ITEM_NAME") or "").strip()
        if not dimension or not name:
            continue
        statement = statements.get(period, {})
        notice = statement.get("NOTICE_DATE")
        announced_at = dt.datetime.fromisoformat(notice).date().isoformat() if notice else None
        cny = statement.get("CURRENCY") == "CNY"
        total = _number(statement.get("OPERATE_INCOME")) if cny else None
        revenue = _number(row.get("MAIN_BUSINESS_INCOME")) if cny else None
        items.append(
            {
                "report_date": period,
                "announced_at": announced_at,
                "dimension": dimension,
                "name": name,
                "revenue": revenue,
                "total_revenue": total,
                "revenue_pct": _percentage(revenue, total, _number(row.get("MBI_RATIO"))),
                "source_url": source_url,
            }
        )
    return sorted(items, key=lambda item: item["report_date"], reverse=True)
