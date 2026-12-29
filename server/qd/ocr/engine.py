"""OCR 引擎封装：RapidOCR 可选依赖，缺失时降级为手工录入。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class OcrLine:
    text: str
    score: float = 0.0


def available() -> bool:
    try:
        from rapidocr_onnxruntime import RapidOCR  # noqa: F401
    except Exception:  # noqa: BLE001
        return False
    return True


def ocr_image(path: str) -> tuple[list[OcrLine], str]:
    """返回 (文本行, 错误信息)；不可用时返回空列表与原因。"""
    try:
        from rapidocr_onnxruntime import RapidOCR
    except Exception as exc:  # noqa: BLE001
        return [], f"RapidOCR 未安装：{exc}"
    try:
        engine = RapidOCR()
        result, _ = engine(path)
    except Exception as exc:  # noqa: BLE001
        return [], f"OCR 识别失败：{exc}"
    lines = [OcrLine(text=str(item[1]), score=float(item[2])) for item in (result or [])]
    return lines, ""
