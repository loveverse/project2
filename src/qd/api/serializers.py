"""DataFrame / dict → 可 JSON 化结构，统一处理 NaN、numpy 与日期类型。"""

from __future__ import annotations

import json
from typing import Any

import pandas as pd


def records(df: pd.DataFrame | None) -> list[dict[str, Any]]:
    if df is None or df.empty:
        return []
    return json.loads(df.to_json(orient="records", force_ascii=False, date_format="iso"))


def row_dict(row: Any) -> dict[str, Any]:
    """把 Series / dict 转为干净 dict。"""
    if row is None:
        return {}
    if isinstance(row, dict):
        series = pd.Series(row)
    else:
        series = row
    return json.loads(series.to_json(force_ascii=False, date_format="iso"))


def loads(value: Any, default: Any = None) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        parsed = json.loads(str(value))
    except (TypeError, ValueError):
        return default
    return parsed if isinstance(parsed, (dict, list)) else default


def pct(value: Any) -> float | None:
    try:
        return None if value is None or pd.isna(value) else round(float(value), 4)
    except (TypeError, ValueError):
        return None
