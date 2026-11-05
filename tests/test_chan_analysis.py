"""缠论全景算法单元测试：中枢、走势、背驰、买卖点、研判与入口降级。

全部使用 pandas 合成数据，不依赖真实数据库。
"""

from __future__ import annotations

import math
from datetime import date, timedelta

import pandas as pd
import pytest

from qd.chan import analysis
from qd.chan.analysis import (
    analyze_chan,
    build_summary,
    classify_trend,
    detect_divergences,
    detect_signals,
    detect_zhongshu,
)

_BASE = date(2024, 1, 1)
_RESULT_KEYS = {
    "available", "bar_count", "fractals", "strokes", "segments",
    "zhongshu", "trend", "divergences", "signals", "summary",
}


def _day(offset: int) -> str:
    return (_BASE + timedelta(days=offset)).isoformat()


def _stroke(
    direction: str,
    start_price: float,
    end_price: float,
    start_offset: int,
    end_offset: int,
) -> dict:
    return {
        "direction": direction,
        "start_date": _day(start_offset),
        "start_price": start_price,
        "end_date": _day(end_offset),
        "end_price": end_price,
    }


def _segment(
    index: int,
    direction: str,
    start_offset: int,
    end_offset: int,
    *,
    is_open: bool = False,
    label: str | None = None,
) -> dict:
    return {
        "index": index,
        "label": label or f"段{index}",
        "direction": direction,
        "start_date": _day(start_offset),
        "end_date": _day(end_offset),
        "start_price": 0.0,
        "end_price": 0.0,
        "high": 0.0,
        "low": 0.0,
        "is_open": is_open,
    }


def _chan_frame(
    count: int,
    trend: float = 0.6,
    amplitude: float = 6.0,
    period: float = 16.0,
) -> pd.DataFrame:
    rows = []
    prev = 100.0
    for i in range(count):
        close = 100.0 + trend * i + amplitude * math.sin(2 * math.pi * i / period)
        high = max(prev, close) + 0.4
        low = min(prev, close) - 0.4
        rows.append({
            "date": _day(i),
            "open": prev,
            "high": high,
            "low": low,
            "close": close,
        })
        prev = close
    return pd.DataFrame(rows)


def _summary_frame(count: int = 30) -> pd.DataFrame:
    return pd.DataFrame([
        {
            "date": _day(i),
            "open": 100.0 + i,
            "high": 101.0 + i,
            "low": 99.0 + i,
            "close": 100.0 + i,
        }
        for i in range(count)
    ])


def _summary_segments(count: int = 30) -> list[dict]:
    return [_segment(1, "up", 0, count - 1, label="段一")]


# ------------------------------------------------------------------ 中枢
def test_detect_zhongshu_three_overlapping_strokes():
    strokes = [
        _stroke("up", 10.0, 20.0, 0, 1),
        _stroke("down", 18.0, 12.0, 1, 2),
        _stroke("up", 11.0, 19.0, 2, 3),
    ]
    zones = detect_zhongshu(strokes)
    assert len(zones) == 1
    zone = zones[0]
    # zg 取三笔高点的最小值，zd 取三笔低点的最大值
    assert zone["zg"] == 18.0
    assert zone["zd"] == 12.0
    assert zone["zg"] > zone["zd"]
    assert zone["gg"] == 20.0
    assert zone["dd"] == 10.0
    assert zone["strokes"] == 3
    assert zone["start_date"] == _day(0)
    assert zone["end_date"] == _day(3)
    assert zone["is_open"] is True


def test_detect_zhongshu_extends_and_updates_extremes():
    strokes = [
        _stroke("up", 10.0, 20.0, 0, 1),
        _stroke("down", 18.0, 12.0, 1, 2),
        _stroke("up", 11.0, 19.0, 2, 3),
        _stroke("down", 25.0, 14.0, 3, 4),
        _stroke("up", 5.0, 30.0, 4, 5),
    ]
    zones = detect_zhongshu(strokes)
    assert len(zones) == 1
    zone = zones[0]
    assert zone["zg"] == 18.0
    assert zone["zd"] == 12.0
    assert zone["gg"] == 30.0
    assert zone["dd"] == 5.0
    assert zone["strokes"] == 5
    assert zone["end_date"] == _day(5)
    assert zone["is_open"] is True


def test_detect_zhongshu_ended_when_completely_leaves():
    strokes = [
        _stroke("up", 10.0, 20.0, 0, 1),
        _stroke("down", 18.0, 12.0, 1, 2),
        _stroke("up", 11.0, 19.0, 2, 3),
        # 整笔位于中枢上方，完全离开
        _stroke("up", 22.0, 30.0, 3, 4),
    ]
    zones = detect_zhongshu(strokes)
    assert len(zones) == 1
    zone = zones[0]
    assert zone["strokes"] == 3
    assert zone["end_date"] == _day(3)
    assert zone["is_open"] is False


def test_detect_zhongshu_requires_at_least_three_strokes():
    assert detect_zhongshu(None) == []
    assert detect_zhongshu([]) == []
    assert detect_zhongshu([
        _stroke("up", 10.0, 20.0, 0, 1),
        _stroke("down", 18.0, 12.0, 1, 2),
    ]) == []


def test_detect_zhongshu_without_overlap_returns_empty():
    strokes = [
        _stroke("up", 10.0, 20.0, 0, 1),
        _stroke("up", 21.0, 30.0, 1, 2),
        _stroke("up", 31.0, 40.0, 2, 3),
    ]
    assert detect_zhongshu(strokes) == []


# ------------------------------------------------------------------ 走势
@pytest.mark.parametrize(
    "close, expected_type, expected_position",
    [
        (25.0, "up", "above"),
        (5.0, "down", "below"),
        (15.0, "range", "inside"),
        (20.0, "range", "inside"),
        (10.0, "range", "inside"),
    ],
)
def test_classify_trend_by_zhongshu_position(close, expected_type, expected_position):
    trend = classify_trend([], [{"index": 1, "zg": 20.0, "zd": 10.0}], close)
    assert trend["type"] == expected_type
    assert trend["position"] == expected_position
    assert trend["zhongshu_index"] == 1


def test_classify_trend_without_zhongshu_uses_latest_segment():
    up = classify_trend([_segment(1, "up", 0, 9)], [], 120.0)
    down = classify_trend([_segment(1, "down", 0, 9)], [], 90.0)
    assert up["type"] == "up"
    assert up["position"] == "none"
    assert down["type"] == "down"
    assert down["position"] == "none"


def test_classify_trend_without_segments_returns_range():
    trend = classify_trend([], [], 12.0)
    assert trend["type"] == "range"
    assert trend["position"] == "none"
    assert trend["zhongshu_index"] is None


# ------------------------------------------------------------------ 背驰
def test_detect_divergences_top(monkeypatch):
    pairs = [
        ("2024-01-01", 1.0), ("2024-01-02", 1.0), ("2024-01-03", 1.0),
        ("2024-01-04", 0.5), ("2024-01-05", 0.5), ("2024-01-06", 0.5),
    ]
    monkeypatch.setattr(analysis, "_macd_pairs", lambda frame: pairs)
    segments = [
        {**_segment(1, "up", 0, 2), "high": 10.0, "low": 5.0,
         "start_price": 5.0, "end_price": 10.0},
        {**_segment(2, "up", 3, 5), "high": 12.0, "low": 8.0,
         "start_price": 8.0, "end_price": 12.0},
    ]
    result = detect_divergences(segments, pd.DataFrame())
    assert len(result) == 1
    item = result[0]
    assert item["type"] == "top"
    assert item["label"] == "顶背驰"
    assert item["confirmed"] is True
    assert item["date"] == _day(5)
    assert item["price"] == 12.0
    assert item["area"] == 1.5
    assert item["prev_area"] == 3.0
    assert item["ratio"] == 0.5


def test_detect_divergences_bottom(monkeypatch):
    pairs = [
        ("2024-02-01", -1.0), ("2024-02-02", -1.0), ("2024-02-03", -1.0),
        ("2024-02-04", -0.5), ("2024-02-05", -0.5), ("2024-02-06", -0.5),
    ]
    monkeypatch.setattr(analysis, "_macd_pairs", lambda frame: pairs)
    segments = [
        {**_segment(1, "down", 31, 33), "high": 10.0, "low": 10.0,
         "start_price": 15.0, "end_price": 10.0},
        {**_segment(2, "down", 34, 36), "high": 8.0, "low": 8.0,
         "start_price": 13.0, "end_price": 8.0},
    ]
    result = detect_divergences(segments, pd.DataFrame())
    assert len(result) == 1
    item = result[0]
    assert item["type"] == "bottom"
    assert item["label"] == "底背驰"
    assert item["confirmed"] is True
    assert item["price"] == 8.0
    assert item["area"] == 1.5
    assert item["prev_area"] == 3.0


def test_detect_divergences_unfinished_segment_not_confirmed(monkeypatch):
    pairs = [
        ("2024-01-01", 1.0), ("2024-01-02", 1.0), ("2024-01-03", 1.0),
        ("2024-01-04", 0.5), ("2024-01-05", 0.5), ("2024-01-06", 0.5),
    ]
    monkeypatch.setattr(analysis, "_macd_pairs", lambda frame: pairs)
    segments = [
        {**_segment(1, "up", 0, 2), "high": 10.0, "low": 5.0,
         "start_price": 5.0, "end_price": 10.0},
        {**_segment(2, "up", 3, 5, is_open=True), "high": 12.0, "low": 8.0,
         "start_price": 8.0, "end_price": 12.0},
    ]
    result = detect_divergences(segments, pd.DataFrame())
    assert len(result) == 1
    assert result[0]["confirmed"] is False


def test_detect_divergences_insufficient_area(monkeypatch):
    # 第二段 MACD 面积不足（甚至为负），不应形成背驰
    pairs = [
        ("2024-01-01", 1.0), ("2024-01-02", 1.0), ("2024-01-03", 1.0),
        ("2024-01-04", -0.5), ("2024-01-05", -0.5), ("2024-01-06", -0.5),
    ]
    monkeypatch.setattr(analysis, "_macd_pairs", lambda frame: pairs)
    segments = [
        {**_segment(1, "up", 0, 2), "high": 10.0, "low": 5.0,
         "start_price": 5.0, "end_price": 10.0},
        {**_segment(2, "up", 3, 5), "high": 12.0, "low": 8.0,
         "start_price": 8.0, "end_price": 12.0},
    ]
    assert detect_divergences(segments, pd.DataFrame()) == []


def test_detect_divergences_without_previous_same_direction(monkeypatch):
    pairs = [("2024-01-01", 1.0), ("2024-01-02", 1.0)]
    monkeypatch.setattr(analysis, "_macd_pairs", lambda frame: pairs)
    segments = [
        {**_segment(1, "up", 0, 1), "high": 10.0, "low": 5.0,
         "start_price": 5.0, "end_price": 10.0},
    ]
    assert detect_divergences(segments, pd.DataFrame()) == []


# ------------------------------------------------------------------ 买卖点
def _ended_zhongshu(index: int, zg: float, zd: float, end_offset: int) -> dict:
    return {
        "index": index,
        "zg": zg,
        "zd": zd,
        "gg": zg + 5.0,
        "dd": zd - 5.0,
        "start_date": _day(0),
        "end_date": _day(end_offset),
        "strokes": 3,
        "is_open": False,
        "direction": "range",
    }


def test_detect_signals_third_buy():
    zhongshu = [_ended_zhongshu(1, 20.0, 10.0, 9)]
    strokes = [
        _stroke("up", 15.0, 25.0, 10, 19),
        _stroke("down", 25.0, 22.0, 19, 24),
    ]
    signals = detect_signals(strokes, [], zhongshu, [], pd.DataFrame())
    assert [item["type"] for item in signals] == ["third_buy"]
    item = signals[0]
    assert item["side"] == "buy"
    assert item["date"] == _day(24)
    assert item["price"] == 22.0
    assert item["zhongshu_index"] == 1


def test_detect_signals_third_sell():
    zhongshu = [_ended_zhongshu(1, 20.0, 10.0, 59)]
    strokes = [
        _stroke("down", 18.0, 5.0, 60, 69),
        _stroke("up", 5.0, 8.0, 69, 74),
    ]
    signals = detect_signals(strokes, [], zhongshu, [], pd.DataFrame())
    assert [item["type"] for item in signals] == ["third_sell"]
    item = signals[0]
    assert item["side"] == "sell"
    assert item["date"] == _day(74)
    assert item["price"] == 8.0


def test_detect_signals_first_buy_from_confirmed_bottom_divergence():
    segments = [_segment(1, "down", 0, 9, label="段一")]
    divergences = [{
        "type": "bottom",
        "label": "底背驰",
        "segment_index": 1,
        "date": _day(9),
        "price": 8.0,
        "ratio": 0.5,
        "confirmed": True,
    }]
    signals = detect_signals([], segments, [], divergences, pd.DataFrame())
    assert [item["type"] for item in signals] == ["first_buy"]
    item = signals[0]
    assert item["side"] == "buy"
    assert item["date"] == _day(9)
    assert item["price"] == 8.0


def test_detect_signals_unconfirmed_divergence_has_no_first_buy():
    segments = [_segment(1, "down", 0, 9)]
    divergences = [{
        "type": "bottom",
        "label": "底背驰",
        "segment_index": 1,
        "date": _day(9),
        "price": 8.0,
        "ratio": 0.5,
        "confirmed": False,
    }]
    assert detect_signals([], segments, [], divergences, pd.DataFrame()) == []


def test_detect_signals_second_buy():
    segments = [_segment(1, "down", 0, 9)]
    divergences = [{
        "type": "bottom",
        "segment_index": 1,
        "date": _day(9),
        "price": 8.0,
        "ratio": 0.5,
        "confirmed": True,
    }]
    strokes = [
        _stroke("down", 10.0, 9.0, 10, 20),
        _stroke("up", 9.0, 12.0, 20, 25),
    ]
    signals = detect_signals(strokes, segments, [], divergences, pd.DataFrame())
    types = [item["type"] for item in signals]
    assert "first_buy" in types
    assert "second_buy" in types
    second = next(item for item in signals if item["type"] == "second_buy")
    assert second["side"] == "buy"
    assert second["date"] == _day(20)
    assert second["price"] == 9.0


def test_detect_signals_second_sell():
    segments = [_segment(1, "up", 0, 9)]
    divergences = [{
        "type": "top",
        "segment_index": 1,
        "date": _day(9),
        "price": 30.0,
        "ratio": 0.5,
        "confirmed": True,
    }]
    strokes = [
        _stroke("up", 20.0, 28.0, 10, 20),
        _stroke("down", 28.0, 20.0, 20, 25),
    ]
    signals = detect_signals(strokes, segments, [], divergences, pd.DataFrame())
    types = [item["type"] for item in signals]
    assert "first_sell" in types
    assert "second_sell" in types
    second = next(item for item in signals if item["type"] == "second_sell")
    assert second["side"] == "sell"
    assert second["date"] == _day(20)
    assert second["price"] == 28.0


def test_detect_signals_sorted_and_deduplicated():
    segments = [_segment(1, "down", 0, 9)]
    zhongshu = [_ended_zhongshu(1, 20.0, 10.0, 9)]
    divergence = {
        "type": "bottom",
        "segment_index": 1,
        "date": _day(9),
        "price": 8.0,
        "ratio": 0.5,
        "confirmed": True,
    }
    strokes = [
        _stroke("up", 15.0, 25.0, 10, 19),
        _stroke("down", 25.0, 22.0, 19, 24),
    ]
    signals = detect_signals(
        strokes, segments, zhongshu, [divergence, dict(divergence)], pd.DataFrame()
    )
    keys = [(item["type"], item["date"], item["price"]) for item in signals]
    assert len(keys) == len(set(keys))
    assert [item["type"] for item in signals] == ["first_buy", "third_buy"]
    dates = [item["date"] for item in signals]
    assert dates == sorted(dates)


# ------------------------------------------------------------------ 研判
def test_build_summary_buy_only_is_opportunity():
    frame = _summary_frame()
    signals = [{
        "type": "first_buy", "side": "buy", "label": "一买候选",
        "date": _day(25), "price": 125.0,
    }]
    summary = build_summary(
        frame, segments=_summary_segments(), signals=signals,
    )
    assert summary["bias"] == "opportunity"
    assert summary["label"] == "机会"


def test_build_summary_sell_only_is_risk():
    frame = _summary_frame()
    signals = [{
        "type": "first_sell", "side": "sell", "label": "一卖候选",
        "date": _day(25), "price": 125.0,
    }]
    summary = build_summary(
        frame, segments=_summary_segments(), signals=signals,
    )
    assert summary["bias"] == "risk"
    assert summary["label"] == "风险"


def test_build_summary_same_day_conflict_is_neutral():
    frame = _summary_frame()
    signals = [
        {"type": "first_buy", "side": "buy", "label": "一买候选",
         "date": _day(25), "price": 125.0},
        {"type": "first_sell", "side": "sell", "label": "一卖候选",
         "date": _day(25), "price": 126.0},
    ]
    summary = build_summary(
        frame, segments=_summary_segments(), signals=signals,
    )
    assert summary["bias"] == "neutral"
    reasons = "".join(summary["reasons"])
    assert "冲突" in reasons


def test_build_summary_without_signals_is_neutral():
    summary = build_summary(_summary_frame(), segments=_summary_segments())
    assert summary["bias"] == "neutral"
    assert summary["score"] == 0
    assert summary["confidence"] == "low"


def test_build_summary_data_risks_from_latest_context():
    frame = _summary_frame()
    context = {"is_st": True, "trade_status": "suspended", "factor_missing": 2}
    summary = build_summary(
        frame,
        segments=_summary_segments(),
        signals=[{"type": "first_buy", "side": "buy", "date": _day(25), "price": 125.0}],
        latest_context=context,
    )
    reasons = "".join(summary["reasons"])
    assert "ST" in reasons
    assert "停牌" in reasons
    assert "复权因子缺失" in reasons


def test_build_summary_empty_frame_returns_none():
    assert build_summary(pd.DataFrame()) is None


def test_build_summary_insufficient_sample():
    frame = _summary_frame(5)
    summary = build_summary(frame, segments=[])
    assert summary["bias"] == "neutral"
    reasons = "".join(summary["reasons"])
    assert "样本不足" in reasons


# ------------------------------------------------------------------ 入口
def test_analyze_chan_empty_frame():
    result = analyze_chan(pd.DataFrame())
    assert set(result) == _RESULT_KEYS
    assert result["available"] is False
    assert result["bar_count"] == 0
    assert result["summary"] is None


def test_analyze_chan_missing_columns():
    frame = pd.DataFrame({"date": [_day(i) for i in range(20)]})
    result = analyze_chan(frame)
    assert set(result) == _RESULT_KEYS
    assert result["available"] is False
    assert result["bar_count"] == 0


def test_analyze_chan_nan_values_do_not_raise():
    frame = _chan_frame(40)
    frame.loc[3, "high"] = float("nan")
    frame.loc[7, "low"] = float("nan")
    result = analyze_chan(frame)
    assert set(result) == _RESULT_KEYS
    assert result["available"] is True


def test_analyze_chan_short_bars_falls_back_to_neutral():
    frame = _chan_frame(9)
    result = analyze_chan(frame)
    assert set(result) == _RESULT_KEYS
    assert result["available"] is True
    assert result["bar_count"] == 9
    assert result["segments"] == []
    assert result["zhongshu"] == []
    assert result["summary"]["bias"] == "neutral"
    assert "样本不足" in "".join(result["summary"]["reasons"])


def _assert_dates_ordered(items: list[dict], start_key: str, end_key: str) -> None:
    prev_end = ""
    for item in items:
        assert item[start_key] <= item[end_key]
        assert item[start_key] >= prev_end
        prev_end = item[end_key]


@pytest.mark.parametrize("count", [80, 140])
def test_analyze_chan_synthetic_structure(count):
    frame = _chan_frame(count)
    result = analyze_chan(frame)
    assert set(result) == _RESULT_KEYS
    assert result["available"] is True
    assert result["bar_count"] == count
    for key in ("fractals", "strokes", "segments", "zhongshu", "divergences", "signals"):
        assert isinstance(result[key], list), key
    assert isinstance(result["trend"], dict)
    assert isinstance(result["summary"], dict)
    assert result["segments"], "合成震荡行情应识别出段"

    fractal_dates = [item["date"] for item in result["fractals"]]
    assert fractal_dates == sorted(fractal_dates)
    _assert_dates_ordered(result["strokes"], "start_date", "end_date")
    _assert_dates_ordered(result["segments"], "start_date", "end_date")
    _assert_dates_ordered(result["zhongshu"], "start_date", "end_date")
    for zone in result["zhongshu"]:
        assert zone["zg"] > zone["zd"]
