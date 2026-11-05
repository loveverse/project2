"""简化缠论：包含处理 → 分型 → 笔 → 段。

只依赖 pandas（标准库可用），不抛异常：数据不足或无有效结构时返回空列表。
"""

from __future__ import annotations

from typing import Any

import pandas as pd

from qd.logging import get_logger

log = get_logger("chan.segments")

_CN_NUM = ("一", "二", "三", "四", "五", "六", "七", "八", "九", "十")


def _num(value) -> float | None:
    try:
        if value is None or pd.isna(value):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _fractal_brief(fractal: dict[str, Any] | None) -> str:
    if not fractal:
        return "无"
    return f"{fractal.get('type')}@{fractal.get('date')}:{fractal.get('price')}"


def prepare_bars(bars: pd.DataFrame) -> pd.DataFrame:
    """标准化输入：date 转 ISO 字符串，high/low 转数值，过滤空值并按日期升序。"""
    if bars is None or not isinstance(bars, pd.DataFrame):
        log.warning("K 线标准化：输入不是 DataFrame，返回空 K 线")
        return pd.DataFrame(columns=["date", "high", "low", "open", "close"])
    if any(col not in bars.columns for col in ("date", "high", "low")):
        log.warning(
            "K 线标准化：缺少必要列 date/high/low，实际列=%s",
            list(bars.columns),
        )
        return pd.DataFrame(columns=["date", "high", "low", "open", "close"])

    source_rows = len(bars)
    frame = bars.copy()
    frame["date"] = frame["date"].astype(str).str.slice(0, 10)
    for col in ("high", "low", "open", "close"):
        if col in frame.columns:
            frame[col] = pd.to_numeric(frame[col], errors="coerce")
    frame = frame[frame["date"].str.len() == 10]
    frame = frame.dropna(subset=["high", "low"])
    frame = frame[frame["high"] >= frame["low"]]
    if frame.empty:
        log.warning("K 线标准化：输入 %d 行，过滤后为空", source_rows)
        return pd.DataFrame(columns=["date", "high", "low", "open", "close"])
    frame = frame.sort_values("date", kind="stable").reset_index(drop=True)
    log.debug(
        "K 线标准化：输入 %d 行 → 有效 %d 行，%s ~ %s",
        source_rows,
        len(frame),
        frame["date"].iloc[0],
        frame["date"].iloc[-1],
    )
    return frame


def _default_direction(row: pd.Series) -> str:
    """只有一根合并 K 线时的默认方向：优先收盘相对开盘，其次收盘相对中值。"""
    close = _num(row.get("close"))
    open_ = _num(row.get("open"))
    if close is not None and open_ is not None:
        return "up" if close >= open_ else "down"
    high = _num(row.get("high")) or 0.0
    low = _num(row.get("low")) or 0.0
    if close is not None:
        return "up" if close >= (high + low) / 2 else "down"
    return "up" if high > low else "down"


def merge_bars(frame: pd.DataFrame) -> list[dict[str, Any]]:
    """包含关系合并。合并 K 线记录极端价格对应的真实日期。"""
    if frame is None or not isinstance(frame, pd.DataFrame) or frame.empty:
        log.debug("包含处理：输入为空，返回 0 根合并 K 线")
        return []
    if any(col not in frame.columns for col in ("date", "high", "low")):
        log.warning("包含处理：缺少 date/high/low 列，返回 0 根合并 K 线")
        return []
    merged: list[dict[str, Any]] = []
    for idx in range(len(frame)):
        row = frame.iloc[idx]
        high = float(row["high"])
        low = float(row["low"])
        day = str(row["date"])

        if not merged:
            merged.append({
                "high": high, "low": low,
                "high_date": day, "low_date": day,
                "direction": _default_direction(row),
                "start_idx": idx, "end_idx": idx,
            })
            continue

        last = merged[-1]
        included = (high >= last["high"] and low <= last["low"]) or (
            high <= last["high"] and low >= last["low"]
        )

        if not included:
            if high > last["high"] and low > last["low"]:
                direction = "up"
            elif high < last["high"] and low < last["low"]:
                direction = "down"
            else:
                direction = last["direction"]
            merged.append({
                "high": high, "low": low,
                "high_date": day, "low_date": day,
                "direction": direction,
                "start_idx": idx, "end_idx": idx,
            })
            continue

        if len(merged) >= 2:
            prev = merged[-2]
            trend = "up" if (last["high"] > prev["high"] or last["low"] > prev["low"]) else "down"
        else:
            trend = last["direction"]

        if trend == "up":
            # 向上包含：高点取高、低点取高
            if high > last["high"]:
                new_high, high_date = high, day
            else:
                new_high, high_date = last["high"], last["high_date"]
            if low > last["low"]:
                new_low, low_date = low, day
            else:
                new_low, low_date = last["low"], last["low_date"]
        else:
            # 向下包含：高点取低、低点取低
            if high < last["high"]:
                new_high, high_date = high, day
            else:
                new_high, high_date = last["high"], last["high_date"]
            if low < last["low"]:
                new_low, low_date = low, day
            else:
                new_low, low_date = last["low"], last["low_date"]

        last.update({
            "high": new_high, "low": new_low,
            "high_date": high_date, "low_date": low_date,
            "direction": trend, "end_idx": idx,
        })
    log.debug(
        "包含处理：原始 K 线 %d 根 → 合并 K 线 %d 根，%s ~ %s",
        len(frame),
        len(merged),
        merged[0]["high_date"] if merged else "",
        merged[-1]["high_date"] if merged else "",
    )
    return merged


def _merge_contained(bars: pd.DataFrame) -> list[dict[str, Any]]:
    """测试用入口：对原始 bars 做标准化并返回包含处理后的合并 K 线。"""
    frame = prepare_bars(bars)
    return merge_bars(frame)


def detect_fractals(merged: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """三根合并 K 线识别顶/底分型，并压缩为顶底交替序列。"""
    if not merged or len(merged) < 3:
        log.debug("分型识别：合并 K 线不足 3 根（实际 %d 根），返回空", len(merged or []))
        return []
    raw: list[dict[str, Any]] = []
    for idx in range(1, len(merged) - 1):
        left, mid, right = merged[idx - 1], merged[idx], merged[idx + 1]
        if mid["high"] > left["high"] and mid["high"] > right["high"]:
            raw.append({
                "type": "top", "idx": idx, "price": mid["high"],
                "date": mid["high_date"], "merged": mid,
            })
        elif mid["low"] < left["low"] and mid["low"] < right["low"]:
            raw.append({
                "type": "bottom", "idx": idx, "price": mid["low"],
                "date": mid["low_date"], "merged": mid,
            })

    compressed: list[dict[str, Any]] = []
    for fractal in raw:
        if not compressed:
            compressed.append(fractal)
            continue
        last = compressed[-1]
        if fractal["type"] == last["type"]:
            if (fractal["type"] == "top" and fractal["price"] > last["price"]) or (
                fractal["type"] == "bottom" and fractal["price"] < last["price"]
            ):
                compressed[-1] = fractal
            continue
        compressed.append(fractal)
    log.debug(
        "分型识别：合并 K 线 %d 根 → 原始分型 %d 个 → 顶底交替 %d 个，首%s 末%s",
        len(merged),
        len(raw),
        len(compressed),
        _fractal_brief(compressed[0]) if compressed else "无",
        _fractal_brief(compressed[-1]) if compressed else "无",
    )
    for index, fractal in enumerate(compressed, start=1):
        log.debug("分型%d：%s", index, _fractal_brief(fractal))
    return compressed


def _more_extreme(candidate: dict[str, Any], current: dict[str, Any]) -> bool:
    if current["type"] == "top":
        return candidate["price"] > current["price"]
    return candidate["price"] < current["price"]


def build_strokes(
    fractals: list[dict[str, Any]], min_stroke_gap: int = 4
) -> list[dict[str, Any]]:
    """分型连笔：同类型取更极端，异类型需满足最小间隔与价格方向。"""
    if not fractals:
        log.debug("笔构建：分型为空，返回 0 根笔")
        return []
    gap = max(1, int(min_stroke_gap))
    strokes: list[dict[str, Any]] = []
    current = fractals[0]

    for fractal in fractals[1:]:
        if fractal["type"] == current["type"]:
            if _more_extreme(fractal, current):
                if strokes:
                    strokes[-1]["end_price"] = fractal["price"]
                    strokes[-1]["end_date"] = fractal["date"]
                current = fractal
            continue

        if abs(fractal["idx"] - current["idx"]) < gap:
            continue

        if current["type"] == "top":
            if fractal["price"] >= current["price"]:
                continue
            direction = "down"
        else:
            if fractal["price"] <= current["price"]:
                continue
            direction = "up"

        strokes.append({
            "direction": direction,
            "start_date": current["date"],
            "start_price": current["price"],
            "end_date": fractal["date"],
            "end_price": fractal["price"],
        })
        current = fractal
    log.debug(
        "笔构建：分型 %d 个 → 笔 %d 根（最小间隔 %d），首%s 末%s",
        len(fractals),
        len(strokes),
        gap,
        _stroke_brief(strokes[0]) if strokes else "无",
        _stroke_brief(strokes[-1]) if strokes else "无",
    )
    for index, stroke in enumerate(strokes, start=1):
        log.debug("笔%d：%s", index, _stroke_brief(stroke))
    return strokes


def _stroke_brief(stroke: dict[str, Any] | None) -> str:
    if not stroke:
        return "无"
    return (
        f"{stroke.get('direction')} "
        f"{stroke.get('start_date')}@{stroke.get('start_price')}"
        f"→{stroke.get('end_date')}@{stroke.get('end_price')}"
    )


def _group_direction(group: list[dict[str, Any]]) -> str:
    start_price = group[0]["start_price"]
    end_price = group[-1]["end_price"]
    if end_price > start_price:
        return "up"
    if end_price < start_price:
        return "down"
    return group[-1]["direction"]


def _label(index: int) -> str:
    if 1 <= index <= len(_CN_NUM):
        return f"段{_CN_NUM[index - 1]}"
    return f"段{index}"


def _finalize(
    segments: list[dict[str, Any]], frame: pd.DataFrame
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for index, seg in enumerate(segments, start=1):
        start_date = seg["start_date"]
        end_date = seg["end_date"]
        window = frame[(frame["date"] >= start_date) & (frame["date"] <= end_date)]
        start_price = float(seg["start_price"])
        end_price = float(seg["end_price"])
        if window.empty:
            high = max(start_price, end_price)
            low = min(start_price, end_price)
        else:
            high = float(window["high"].max())
            low = float(window["low"].min())
        change_pct = round((end_price / start_price - 1) * 100, 4) if start_price else 0.0
        result.append({
            "index": index,
            "label": _label(index),
            "direction": seg["direction"],
            "start_date": start_date,
            "start_price": round(start_price, 4),
            "end_date": end_date,
            "end_price": round(end_price, 4),
            "high": round(high, 4),
            "low": round(low, 4),
            "change_pct": change_pct,
            "strokes": int(seg["strokes"]),
            "bars": int(len(window)),
            "is_open": bool(seg["is_open"]),
        })
    return result


def build_segments(
    strokes: list[dict[str, Any]],
    frame: pd.DataFrame,
    min_segment_strokes: int = 3,
) -> list[dict[str, Any]]:
    if frame is None or not isinstance(frame, pd.DataFrame) or "date" not in frame.columns:
        log.warning("段构建：frame 缺少 date 列，按空 frame 处理")
        frame = pd.DataFrame(columns=["date", "high", "low"])
    if not strokes:
        log.debug("段构建：笔为空，返回 0 个段")
        return []
    size = max(1, int(min_segment_strokes))
    parsed: list[dict[str, Any]] = []
    total = len(strokes)

    for start in range(0, total - size + 1, size):
        group = strokes[start:start + size]
        direction = _group_direction(group)
        end_stroke = group[-1]
        if parsed and parsed[-1]["direction"] == direction:
            last = parsed[-1]
            last["end_date"] = end_stroke["end_date"]
            last["end_price"] = end_stroke["end_price"]
            last["strokes"] += len(group)
            last["is_open"] = False
        else:
            parsed.append({
                "direction": direction,
                "start_date": group[0]["start_date"],
                "start_price": group[0]["start_price"],
                "end_date": end_stroke["end_date"],
                "end_price": end_stroke["end_price"],
                "strokes": len(group),
                "is_open": False,
            })

    remainder = strokes[total - (total % size):] if total % size else []
    if remainder:
        direction = _group_direction(remainder)
        end_stroke = remainder[-1]
        if parsed and parsed[-1]["direction"] == direction:
            last = parsed[-1]
            last["end_date"] = end_stroke["end_date"]
            last["end_price"] = end_stroke["end_price"]
            last["strokes"] += len(remainder)
            last["is_open"] = True
        else:
            parsed.append({
                "direction": direction,
                "start_date": remainder[0]["start_date"],
                "start_price": remainder[0]["start_price"],
                "end_date": end_stroke["end_date"],
                "end_price": end_stroke["end_price"],
                "strokes": len(remainder),
                "is_open": True,
            })
    elif parsed:
        parsed[-1]["is_open"] = False

    result = _finalize(parsed, frame)
    log.debug(
        "段构建：笔 %d 根 → 段 %d 个（最小 %d 笔），首%s 末%s",
        total,
        len(result),
        size,
        _segment_brief(result[0]) if result else "无",
        _segment_brief(result[-1]) if result else "无",
    )
    for segment in result:
        log.debug("段%d：%s", segment["index"], _segment_brief(segment))
    return result


def _segment_brief(segment: dict[str, Any] | None) -> str:
    if not segment:
        return "无"
    return (
        f"{segment.get('label')} {segment.get('direction')} "
        f"{segment.get('start_date')}@{segment.get('start_price')}"
        f"→{segment.get('end_date')}@{segment.get('end_price')}"
        f" 幅{segment.get('change_pct')}% 笔{segment.get('strokes')}"
        f"{' 未完成' if segment.get('is_open') else ''}"
    )


def compute_segments(
    bars: pd.DataFrame,
    min_stroke_gap: int = 4,
    min_segment_strokes: int = 3,
) -> list[dict]:
    """简化缠论段识别；数据不足或无有效结构时返回空列表，不抛异常。"""
    try:
        frame = prepare_bars(bars)
        if frame.empty or len(frame) < 10:
            log.debug("段计算：K 线 %d 根，少于最小样本 10 根，返回空", len(frame))
            return []
        merged = merge_bars(frame)
        if len(merged) < 3:
            log.debug("段计算：合并 K 线仅 %d 根，少于 3 根，返回空", len(merged))
            return []
        fractals = detect_fractals(merged)
        if not fractals:
            log.debug("段计算：未识别到有效分型，返回空")
            return []
        strokes = build_strokes(fractals, min_stroke_gap)
        if not strokes:
            log.debug("段计算：未形成有效笔，返回空")
            return []
        result = build_segments(strokes, frame, min_segment_strokes)
        log.debug(
            "段计算完成：K线%d → 合并%d → 分型%d → 笔%d → 段%d",
            len(frame),
            len(merged),
            len(fractals),
            len(strokes),
            len(result),
        )
        return result
    except Exception:  # noqa: BLE001 - 算法接口约定：任何异常都降级为空结果
        log.warning("段计算异常，降级为空结果", exc_info=True)
        return []


# 兼容既有私有入口（测试与历史调用）
_prepare = prepare_bars
_merge_prepared = merge_bars
_fractals = detect_fractals
_strokes = build_strokes
_build_segments = build_segments
