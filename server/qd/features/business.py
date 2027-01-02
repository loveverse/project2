"""将板块与财报分项逐期对照。主题归属、关键词命中均不能作为收入分摊依据。"""

from __future__ import annotations

import re
import unicodedata
from itertools import groupby

# 仅收录等义写法。上下游、应用场景、上下位概念不能互换。
_SYNONYMS = (
    ("印制电路板", "印刷电路板", "pcb", "pcb板", "pcb(印制电路板)", "印制电路板(pcb)"),
    ("光伏", "太阳能光伏"),
    ("房地产业", "房地产行业", "房地产", "房地产板块"),
    ("铁路运输业", "铁路运输"),
    ("餐饮业", "餐饮服务"),
    ("人工智能", "ai", "人工智能(ai)"),
    ("网络安全", "信息网络安全", "网络安全行业"),
    ("电气机械和器材制造业", "电气机械及器材制造业"),
)

# 这些名称只能定位相关分项。例：核能设备收入无法说明公司全部核电收入。
_RELATED = {
    "核能核电": ("核电", "核能"),
    "农药兽药": ("农药", "兽药"),
    "减速器": ("减速机",),
    "电池技术": ("电池",),
    "锂电池": ("锂离子电池", "锂电", "lfp正极材料"),
    "乳业": ("乳制品", "常温奶", "低温奶"),
    "酿酒": ("啤酒", "白酒", "黄酒", "葡萄酒"),
    "油气设服": ("油气服务", "油气设备"),
    "宠物经济": ("宠物",),
    "两轮车": ("自行车", "摩托车"),
    "ai视频": ("ai影视",),
}


def _key(text: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).casefold()


def _terms(theme: str) -> set[str]:
    name = _key(theme).removesuffix("概念")
    return next((set(group) for group in _SYNONYMS if name in group), {name}) - {""}


def make_reports(items: list[dict], today: str) -> list[dict]:
    """按报告期保留最近四份有主营分项的披露；同一公司可能只在半年报和年报披露。"""
    eligible = [item for item in items if item["report_date"] <= today
                and (item["announced_at"] or "") <= today]
    eligible.sort(key=lambda row: row["report_date"], reverse=True)
    reports = []
    for period, rows in groupby(eligible, key=lambda row: row["report_date"]):
        rows = list(rows)
        if not any(row["revenue"] is not None for row in rows):
            continue  # 尚未披露金额的占位分项不能遮住最近的有效报告。
        reports.append({
            "report_date": period,
            "announced_at": rows[0]["announced_at"],
            "total_revenue": rows[0]["total_revenue"],
            "items": [{k: row[k] for k in ("name", "dimension", "revenue", "revenue_pct")} for row in rows],
        })
        if len(reports) == 4:
            break
    return reports


def match_revenue(theme: str, report: dict) -> dict:
    """单项占比；即使分行业、分产品同时命中，也绝不相加。"""
    terms = _terms(theme)
    clues = terms.union(*(_RELATED.get(term, ()) for term in terms))
    exact = []
    related = []
    for index, item in enumerate(report["items"]):
        name = _key(item["name"])
        if name in terms or name.removesuffix("业务") in terms:
            exact.append(index)
        elif any(len(term) >= 2 and term in name for term in clues):
            related.append(index)
    result = {"status": "unmatched", "index": None, "related": related, "revenue_pct": None}
    if not exact:
        return result
    values = {(report["items"][i]["revenue"], report["items"][i]["revenue_pct"]) for i in exact}
    if len(values) > 1:
        return {**result, "status": "conflict", "related": exact + related}
    index = exact[0]
    item = report["items"][index]
    return {**result, "index": index, "name": item["name"],
            "status": "matched" if item["revenue_pct"] is not None else "unverified",
            "revenue_pct": item["revenue_pct"]}


def summary_for(theme: str, company: dict) -> dict:
    reports = company["reports"]
    if not reports:
        return {"status": "empty", "revenue_pct": None, "report_date": None}
    report = reports[0]
    match = match_revenue(theme, report)
    return {"status": match["status"], "revenue_pct": match["revenue_pct"],
            "name": match.get("name"), "report_date": report["report_date"],
            "has_related": bool(match["related"])}
