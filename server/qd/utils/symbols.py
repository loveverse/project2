"""A 股代码、板块与涨跌幅规则。"""

from __future__ import annotations

import re

_ST_PREFIXES = ("ST", "*ST", "SST", "S*ST")


def normalize_code(code: str) -> str:
    """返回 6 位纯数字代码；支持 sh600000 / 600000.SH / 1.600000 等。"""
    digits = re.sub(r"\D", "", str(code))
    if len(digits) >= 6:
        return digits[-6:]
    return digits.zfill(6) if digits else ""


def board_of(code: str) -> str:
    code = normalize_code(code)
    if code.startswith(("688", "689")):
        return "kc"
    if code.startswith(("300", "301", "302")):
        return "cy"
    if code.startswith(("8", "4", "92")):
        return "bj"
    if code.startswith(("600", "601", "603", "605")):
        return "sh"
    return "sz"


def board_symbol(code: str) -> str:
    code = normalize_code(code)
    return ("sh." if board_of(code) in ("sh", "kc") else "sz.") + code


def is_st_name(name: str) -> bool:
    """名称去掉空格后，以 ST/*ST/SST/S*ST 开头或以“退”结尾即视为 ST/退市股。"""
    text = str(name or "").replace(" ", "").replace("\u3000", "").upper()
    if not text:
        return False
    return text.startswith(_ST_PREFIXES) or text.endswith("退")


def limit_percent(code: str, is_st: bool = False) -> float:
    """涨跌停幅度（小数）。"""
    if is_st:
        return 0.05
    board = board_of(code)
    if board in ("cy", "kc"):
        return 0.20
    if board == "bj":
        return 0.30
    return 0.10
