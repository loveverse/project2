"""券商持仓文本解析：表头别名、列对齐、行级校验与合计校验。

支持 Tab / 逗号 / 分号 / 多空格分隔的常见券商与同花顺导出格式；
解析结果只做预览，是否入库由调用方根据 confidence / needs_confirm 决定。
"""

from __future__ import annotations

import re
from pathlib import Path

from qd.portfolio.models import Holding, Snapshot
from qd.utils.symbols import normalize_code

# 列别名：按从左到右匹配表头单元格（完全匹配优先）
ALIASES: dict[str, tuple[str, ...]] = {
    "code": ("证券代码", "股票代码", "代码", "stockcode", "code"),
    "name": ("证券名称", "股票名称", "名称", "股票", "name"),
    "shares": (
        "股票余额", "持仓数量", "持仓股数", "持股数量", "持有数量", "股份余额", "持仓", "数量", "余额",
    ),
    "available": ("可用余额", "可用数量", "可卖数量", "可卖股数", "可用股数", "可卖", "可用"),
    "cost_price": ("成本价", "持仓成本", "买入均价", "成本单价", "参考成本", "成本"),
    "current_price": ("当前价", "最新价", "最新价格", "现价", "市价"),
    "market_value": ("持仓市值", "参考市值", "最新市值", "市值金额", "市值"),
    "pnl": ("浮动盈亏", "盈亏金额", "参考盈亏", "盈亏", "盈利"),
    "pnl_ratio": ("盈亏比例", "盈亏率", "收益率", "盈亏(%)"),
    "buy_date": ("买入日期", "建仓日期", "成交日期"),
}

_SUMMARY_LABELS = {
    "total_equity": ("总资产", "资产总计", "总权益", "账户总资产"),
    "cash": ("可用资金", "资金余额", "可用余额", "现金", "可用金额"),
    "stated_market_value": ("总市值", "证券市值", "持仓市值合计", "参考市值合计"),
    "stated_pnl": ("总盈亏", "浮动盈亏合计", "累计盈亏", "盈亏合计"),
}
_NUM_RE = re.compile(r"[-+]?\d{1,3}(?:,\d{3})+(?:\.\d+)?|[-+]?\d+(?:\.\d+)?")
_CODE_RE = re.compile(r"\d{6}")


def _clean(value: str) -> str:
    return (value or "").strip().replace("　", " ")


def _split(line: str) -> list[str]:
    raw = _clean(line)
    if not raw:
        return []
    for sep in ("\t", ",", "，", ";", "；", "|"):
        if sep in raw:
            return [_clean(x) for x in raw.split(sep)]
    parts = re.split(r"\s{2,}", raw)
    if len(parts) >= 3:
        return [_clean(p) for p in parts]
    return raw.split()


def _to_num(text: str) -> float | None:
    if not text:
        return None
    text = _clean(text).replace("￥", "").replace("¥", "").replace("元", "").replace("%", "")
    if text in ("", "-", "--", "—", "N/A", "nan", "None"):
        return None
    match = _NUM_RE.search(text.replace(" ", ""))
    if not match:
        return None
    try:
        return float(match.group(0).replace(",", ""))
    except ValueError:
        return None


def _alias_of(cell: str) -> str | None:
    value = _clean(cell).lower()
    value = re.sub(r"[（(].*?[)）]", "", value).strip()
    for field, names in ALIASES.items():
        if value in {n.lower() for n in names}:
            return field
    return None


def _header_index(cells: list[str]) -> dict[str, int] | None:
    mapping: dict[str, int] = {}
    for i, cell in enumerate(cells):
        field = _alias_of(cell)
        if field and field not in mapping:
            mapping[field] = i
    if "code" not in mapping and "name" not in mapping:
        return None
    if "shares" not in mapping and "market_value" not in mapping:
        return None
    return mapping


def _parse_summaries(lines: list[str]) -> dict[str, float]:
    found: dict[str, float] = {}
    for line in lines:
        for field, labels in _SUMMARY_LABELS.items():
            if field in found:
                continue
            for label in labels:
                if label not in line:
                    continue
                tail = line.split(label, 1)[1]
                value = _to_num(tail)
                if value is not None:
                    found[field] = value
                    break
    return found


def score_confidence(
    *,
    header_ok: bool,
    rows: int,
    bad_codes: int,
    missing_cost: int,
    duplicates: int,
    diff_ratio: float | None,
) -> float:
    score = 1.0
    if not header_ok:
        score -= 0.15
    if rows <= 0:
        return 0.0
    score -= min(0.5, bad_codes * 0.10)
    score -= min(0.2, missing_cost * 0.05)
    score -= min(0.2, duplicates * 0.10)
    if diff_ratio is not None:
        if diff_ratio > 0.01:
            score -= 0.35
        if diff_ratio > 0.05:
            score -= 0.20
    return round(max(0.0, min(1.0, score)), 2)


def parse_text(text: str, trade_date: str, source: str = "text") -> Snapshot:
    """解析券商持仓文本，返回带 confidence / errors / warnings 的快照预览。"""
    lines = [ln for ln in (text or "").splitlines() if ln.strip()]
    mapping: dict[str, int] = {}
    rows: list[Holding] = []
    errors: list[str] = []
    warnings: list[str] = []
    header_ok = False

    for lineno, line in enumerate(lines, start=1):
        cells = _split(line)
        if not cells or len(cells) > 20:
            continue
        detected = _header_index(cells)
        if detected and not _CODE_RE.search(line):
            mapping = detected
            header_ok = True
            continue
        # 合计行（总资产/可用资金等）不当作持仓行；其金额可能恰好是 6 位数字
        summary_labels = {label for labels in _SUMMARY_LABELS.values() for label in labels}
        if any(label in line for label in summary_labels):
            continue
        if not mapping:
            # 无表头时按常见顺序兜底：代码 名称 数量 可用 成本 现价 市值 盈亏
            if not _CODE_RE.search(line):
                continue
            mapping = {
                "code": 0, "name": 1, "shares": 2, "available": 3,
                "cost_price": 4, "current_price": 5, "market_value": 6, "pnl": 7,
            }

        def cell(field: str) -> str:
            idx = mapping.get(field)
            return cells[idx] if idx is not None and idx < len(cells) else ""

        code_raw = cell("code")
        code_match = _CODE_RE.search(code_raw)
        if not code_match:
            # 代码列可能是 sh600000 等格式，直接扫描整行
            inline = _CODE_RE.search(line)
            if not inline:
                continue
            code = inline.group(0)
        else:
            code = normalize_code(code_match.group(0))

        name = cell("name")
        if not name or _CODE_RE.search(name):
            # 名称缺失时从代码列之后的第一个中文片段补
            name = next((c for c in cells if re.search(r"[^\x00-\x7f]", c) and not _CODE_RE.search(c) and _to_num(c) is None), "")

        shares_value = cell("shares")
        shares_num = _to_num(shares_value)
        if shares_num is None:
            # 有些格式数量列缺失，用市值/现价反推
            mv = _to_num(cell("market_value"))
            price = _to_num(cell("current_price"))
            if mv and price:
                shares_num = mv / price
        shares = int(abs(shares_num)) if shares_num else 0
        if shares <= 0:
            errors.append(f"第 {lineno} 行 {code} 持仓股数为 0 或无法解析")
            continue

        available_num = _to_num(cell("available"))
        holding = Holding(
            code=code,
            name=name,
            shares=shares,
            available_shares=int(abs(available_num)) if available_num is not None else None,
            cost_price=_to_num(cell("cost_price")),
            current_price=_to_num(cell("current_price")),
            market_value=_to_num(cell("market_value")),
            pnl=_to_num(cell("pnl")),
            buy_date=cell("buy_date")[:10],
        )
        if holding.cost_price is None:
            holding.warnings.append("成本价缺失，盈亏标记 unknown")
        rows.append(holding)

    summaries = _parse_summaries(lines)
    snapshot = Snapshot(
        trade_date=str(trade_date)[:10],
        holdings=rows,
        cash=summaries.get("cash"),
        total_equity=summaries.get("total_equity"),
        stated_market_value=summaries.get("stated_market_value"),
        stated_pnl=summaries.get("stated_pnl"),
        source=source,
        confidence=0.0,
        warnings=warnings,
        errors=errors,
    )

    seen: dict[str, int] = {}
    duplicates = 0
    for row in rows:
        if row.code in seen:
            duplicates += 1
            row.warnings.append("重复代码")
        seen[row.code] = seen.get(row.code, 0) + 1
    bad_codes = sum(1 for r in rows if len(r.code) != 6)
    missing_cost = sum(1 for r in rows if r.cost_price is None)

    computed_mv = sum(float(h.market_value) for h in rows if h.market_value is not None)
    diff_ratio = None
    if snapshot.stated_market_value and computed_mv:
        diff_ratio = abs(snapshot.stated_market_value - computed_mv) / max(1.0, snapshot.stated_market_value)
        if diff_ratio > 0.01:
            warnings.append(f"合计校验差异 {diff_ratio * 100:.1f}%：表内市值 {snapshot.stated_market_value:.2f}，明细合计 {computed_mv:.2f}")

    snapshot.confidence = score_confidence(
        header_ok=header_ok or not rows,
        rows=len(rows),
        bad_codes=bad_codes,
        missing_cost=missing_cost,
        duplicates=duplicates,
        diff_ratio=diff_ratio,
    )
    snapshot.needs_confirm = bool(errors) or snapshot.confidence < 0.85 or (diff_ratio is not None and diff_ratio > 0.01)
    if not rows:
        snapshot.errors.append("未识别到任何持仓行，请检查表头与列分隔符")
        snapshot.confidence = 0.0
        snapshot.needs_confirm = True
    snapshot.ensure_id(text[:64])
    return snapshot


def parse_file(path: str | Path, trade_date: str, source: str = "text") -> Snapshot:
    p = Path(path)
    raw = p.read_bytes()
    for encoding in ("utf-8-sig", "utf-8", "gbk"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = raw.decode("utf-8", errors="ignore")
    snapshot = parse_text(text, trade_date, source)
    snapshot.raw_path = str(p)
    return snapshot
