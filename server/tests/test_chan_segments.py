"""简化缠论段（包含 → 分型 → 笔 → 段）单元测试。"""

from __future__ import annotations

import math
from datetime import date, timedelta

import pandas as pd

from qd.chan.segments import _merge_contained, compute_segments


def _frame(rows: list[tuple[float, float]]) -> pd.DataFrame:
    base = date(2024, 1, 1)
    data = [
        {
            "date": (base + timedelta(days=i)).isoformat(),
            "open": (high + low) / 2,
            "high": high,
            "low": low,
            "close": (high + low) / 2,
        }
        for i, (high, low) in enumerate(rows)
    ]
    return pd.DataFrame(data)


def _zigzag_frame(count: int, trend: float, amplitude: float = 6.0, period: float = 16.0) -> pd.DataFrame:
    """用正弦 + 线性趋势合成明显的上涨/下跌/震荡行情。"""
    base = date(2024, 1, 1)
    data = []
    prev = 100.0
    for i in range(count):
        close = 100.0 + trend * i + amplitude * math.sin(2 * math.pi * i / period)
        high = max(prev, close) + 0.4
        low = min(prev, close) - 0.4
        data.append({
            "date": (base + timedelta(days=i)).isoformat(),
            "open": prev,
            "high": high,
            "low": low,
            "close": close,
            "preclose": prev,
        })
        prev = close
    return pd.DataFrame(data)


def test_inclusion_merge_up_direction():
    frame = _frame([(10.0, 8.0), (11.0, 9.0), (10.5, 9.5)])
    merged = _merge_contained(frame)
    assert len(merged) == 2
    last = merged[-1]
    assert last["direction"] == "up"
    # 向上包含：高点取高、低点取高
    assert last["high"] == 11.0
    assert last["low"] == 9.5
    assert last["high_date"] == "2024-01-02"
    assert last["low_date"] == "2024-01-03"


def test_inclusion_merge_down_direction():
    frame = _frame([(10.0, 8.0), (9.0, 7.0), (8.8, 7.2)])
    merged = _merge_contained(frame)
    assert len(merged) == 2
    last = merged[-1]
    assert last["direction"] == "down"
    # 向下包含：高点取低、低点取低
    assert last["high"] == 8.8
    assert last["low"] == 7.0
    assert last["high_date"] == "2024-01-03"
    assert last["low_date"] == "2024-01-02"


def test_inclusion_current_contains_last():
    frame = _frame([(10.0, 8.0), (9.0, 7.0), (9.5, 6.5)])
    merged = _merge_contained(frame)
    assert len(merged) == 2
    last = merged[-1]
    assert last["direction"] == "down"
    assert last["high"] == 9.0
    assert last["low"] == 6.5
    assert last["low_date"] == "2024-01-03"


def _assert_segments(segments: list[dict], frame: pd.DataFrame) -> None:
    first_day = frame["date"].min()
    last_day = frame["date"].max()
    assert segments, "应至少识别出一个段"
    assert [seg["index"] for seg in segments] == list(range(1, len(segments) + 1))
    assert [seg["label"] for seg in segments][0] == "段一"
    for idx, seg in enumerate(segments, start=1):
        assert seg["direction"] in ("up", "down")
        assert first_day <= seg["start_date"] <= seg["end_date"] <= last_day
        assert seg["high"] >= seg["low"]
        assert isinstance(seg["change_pct"], float)
        assert isinstance(seg["is_open"], bool)
        assert seg["strokes"] >= 1
        if not seg["is_open"]:
            assert seg["strokes"] >= 3
        if idx > 1:
            assert seg["direction"] != segments[idx - 2]["direction"]
    open_segments = [seg for seg in segments if seg["is_open"]]
    assert len(open_segments) <= 1
    if open_segments:
        assert segments[-1]["is_open"] is True
    else:
        assert all(not seg["is_open"] for seg in segments)


def test_segments_uptrend():
    frame = _zigzag_frame(80, trend=0.6)
    segments = compute_segments(frame)
    _assert_segments(segments, frame)


def test_segments_downtrend():
    frame = _zigzag_frame(80, trend=-0.6)
    segments = compute_segments(frame)
    _assert_segments(segments, frame)


def test_segments_oscillation():
    frame = _zigzag_frame(80, trend=0.0)
    segments = compute_segments(frame)
    _assert_segments(segments, frame)


def test_less_than_ten_bars_returns_empty():
    frame = _zigzag_frame(9, trend=0.5)
    assert compute_segments(frame) == []


def test_empty_and_nan_bars_return_empty():
    assert compute_segments(pd.DataFrame()) == []
    assert compute_segments(pd.DataFrame(columns=["date"])) == []
    frame = _zigzag_frame(20, trend=0.5)
    frame.loc[3, "high"] = float("nan")
    frame.loc[7, "low"] = float("nan")
    # 剩余 18 根仍可计算，且绝不抛异常
    result = compute_segments(frame)
    assert isinstance(result, list)
