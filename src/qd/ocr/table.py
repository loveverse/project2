"""截图表格还原：按 OCR 行的纵坐标聚合为表格文本，再交给持仓文本解析器。"""

from __future__ import annotations

from pathlib import Path

from qd.ocr.engine import ocr_image


def image_to_text(path: str | Path) -> tuple[str, float, str]:
    """返回 (制表符分隔文本, 平均置信度, 错误信息)。"""
    lines, error = ocr_image(str(path))
    if error:
        return "", 0.0, error
    if not lines:
        return "", 0.0, "未识别到文字"
    text = "\n".join(line.text for line in lines)
    confidence = sum(line.score for line in lines) / len(lines)
    return text, round(confidence, 4), ""


def image_to_snapshot(path: str | Path, trade_date: str):
    """OCR → 文本 → 持仓快照；成功时 source 标记为 image。"""
    from qd.portfolio.text_parser import parse_text

    text, confidence, error = image_to_text(path)
    if error:
        from qd.portfolio.models import Snapshot

        snapshot = Snapshot(trade_date=str(trade_date)[:10], holdings=[], source="image", confidence=0.0, errors=[error])
        snapshot.needs_confirm = True
        snapshot.ensure_id()
        return snapshot
    snapshot = parse_text(text, trade_date, source="image")
    snapshot.confidence = round(min(snapshot.confidence, confidence), 2)
    snapshot.needs_confirm = snapshot.needs_confirm or snapshot.confidence < 0.85
    snapshot.raw_path = str(path)
    return snapshot
