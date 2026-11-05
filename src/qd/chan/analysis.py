"""缠论全景结构：中枢、走势、MACD 背驰、买卖点候选与当日研判。

只依赖 pandas 与标准库，不新增第三方依赖。所有入口对空输入、缺列、NaN 与样本不足
均降级为空结果，绝不抛异常。
"""

from __future__ import annotations

import math
from typing import Any

import pandas as pd

from qd.chan.segments import (
    build_strokes,
    compute_segments,
    detect_fractals,
    merge_bars,
    prepare_bars,
)
from qd.logging import get_logger

log = get_logger("chan.analysis")

DISCLAIMER = "简化日线缠论研判，仅作结构参考，不构成投资建议。"
RECENT_BARS = 20
_DIRECTION_CN = {"up": "上涨", "down": "下跌"}
_SAFE_TREND = {
    "type": "range",
    "label": "盘整 / 尚未形成有效中枢",
    "position": "none",
    "zhongshu_index": None,
    "close": None,
    "reason": "尚无有效缠论结构",
}


def _round(value: Any, digits: int = 4) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return round(number, digits)


def _band(stroke: dict[str, Any]) -> tuple[float, float] | None:
    """笔的价格区间：高=max(起点,终点)，低=min(起点,终点)。"""
    start = _round(stroke.get("start_price"))
    end = _round(stroke.get("end_price"))
    if start is None or end is None:
        return None
    return max(start, end), min(start, end)


def _context_label(latest_context: Any) -> str:
    """日志上下文：优先使用接口传入的股票代码/名称，独立调用时为 unknown。"""
    if not isinstance(latest_context, dict):
        return "unknown"
    code = str(latest_context.get("code") or "").strip()
    name = str(latest_context.get("name") or "").strip()
    if code and name:
        return f"{code} {name}"
    return code or name or "unknown"


def _zone_brief(zone: dict[str, Any] | None) -> str:
    if not zone:
        return "无"
    return (
        f"中枢{zone.get('index')}[{zone.get('zd')},{zone.get('zg')}] "
        f"{zone.get('start_date')}~{zone.get('end_date')} "
        f"笔{zone.get('strokes')}{' 未完成' if zone.get('is_open') else ''}"
    )


def _divergence_brief(item: dict[str, Any] | None) -> str:
    if not item:
        return "无"
    return (
        f"{item.get('label')} 段{item.get('segment_index')} {item.get('date')} "
        f"价格{item.get('price')} 面积比{item.get('ratio')} "
        f"{'已确认' if item.get('confirmed') else '待确认'}"
    )


def _signal_brief(item: dict[str, Any] | None) -> str:
    if not item:
        return "无"
    return (
        f"{item.get('label')} {item.get('side')} {item.get('date')} "
        f"价格{item.get('price')} 段{item.get('segment_index')} "
        f"中枢{item.get('zhongshu_index')}"
    )


def _fractal_log_brief(fractal: dict[str, Any] | None) -> str:
    if not fractal:
        return "无"
    return f"{fractal.get('type')}@{fractal.get('date')}:{fractal.get('price')}"


def _stroke_log_brief(stroke: dict[str, Any] | None) -> str:
    if not stroke:
        return "无"
    return (
        f"{stroke.get('direction')} "
        f"{stroke.get('start_date')}@{stroke.get('start_price')}"
        f"→{stroke.get('end_date')}@{stroke.get('end_price')}"
    )


def _segment_log_brief(segment: dict[str, Any] | None) -> str:
    if not segment:
        return "无"
    return (
        f"{segment.get('label')} {segment.get('direction')} "
        f"{segment.get('start_date')}@{segment.get('start_price')}"
        f"→{segment.get('end_date')}@{segment.get('end_price')}"
        f" 幅{segment.get('change_pct')}%"
        f"{' 未完成' if segment.get('is_open') else ''}"
    )


def detect_zhongshu(strokes: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """识别中枢：连续至少 3 笔重叠形成，后续重叠延伸，完全离开后结束。"""
    if not strokes or len(strokes) < 3:
        log.debug("中枢识别：笔不足 3 根（实际 %d 根），返回空", len(strokes or []))
        return []

    result: list[dict[str, Any]] = []
    total = len(strokes)
    start = 0
    while start + 3 <= total:
        bands: list[tuple[float, float]] = []
        for stroke in strokes[start:start + 3]:
            band = _band(stroke)
            if band is None:
                break
            bands.append(band)
        if len(bands) != 3:
            log.debug("中枢识别：起笔 %d 的价格区间缺失，跳过", start)
            start += 1
            continue

        zg = min(high for high, _ in bands)
        zd = max(low for _, low in bands)
        if zg <= zd:
            log.debug(
                "中枢识别：起笔 %d 的 3 笔无重叠（zg=%.4f <= zd=%.4f），跳过",
                start,
                zg,
                zd,
            )
            start += 1
            continue

        gg = max(high for high, _ in bands)
        dd = min(low for _, low in bands)
        end = start + 2
        while end + 1 < total:
            band = _band(strokes[end + 1])
            if band is None:
                log.debug("中枢识别：第 %d 笔价格区间缺失，停止延伸", end + 1)
                break
            high, low = band
            if high >= zd and low <= zg:
                gg = max(gg, high)
                dd = min(dd, low)
                end += 1
                log.debug(
                    "中枢识别：中枢延伸加入第 %d 笔（high=%.4f low=%.4f），"
                    "当前 gg=%.4f dd=%.4f",
                    end,
                    high,
                    low,
                    gg,
                    dd,
                )
            else:
                log.debug(
                    "中枢识别：第 %d 笔完全离开 [zd=%.4f, zg=%.4f]（high=%.4f low=%.4f），"
                    "中枢结束",
                    end + 1,
                    zd,
                    zg,
                    high,
                    low,
                )
                break

        zg_r = _round(zg)
        zd_r = _round(zd)
        gg_r = _round(gg)
        dd_r = _round(dd)
        if zg_r is None or zd_r is None or gg_r is None or dd_r is None or zg_r <= zd_r:
            log.debug(
                "中枢识别：起笔 %d 的区间无效（zg=%s zd=%s gg=%s dd=%s），跳过",
                start,
                zg_r,
                zd_r,
                gg_r,
                dd_r,
            )
            start += 1
            continue

        zone = {
            "index": len(result) + 1,
            "zg": zg_r,
            "zd": zd_r,
            "gg": gg_r,
            "dd": dd_r,
            "start_date": str(strokes[start].get("start_date") or ""),
            "end_date": str(strokes[end].get("end_date") or ""),
            "strokes": int(end - start + 1),
            "is_open": bool(end == total - 1),
            "direction": "range",
        }
        result.append(zone)
        log.debug("中枢识别：形成 %s", _zone_brief(zone))

        if end == total - 1:
            break
        start = end + 1

    log.debug("中枢识别完成：笔 %d 根 → 中枢 %d 个", total, len(result))
    return result


def classify_trend(
    segments: list[dict[str, Any]] | None,
    zhongshu: list[dict[str, Any]] | None,
    close: float | None,
) -> dict[str, Any]:
    """按最新收盘价与最近中枢位置判定走势类型；无中枢时按最新段方向。"""
    close_r = _round(close)

    if zhongshu:
        latest = zhongshu[-1]
        index = int(latest.get("index") or 0)
        zg = float(latest["zg"])
        zd = float(latest["zd"])
        log.debug(
            "走势判断：最近中枢%d [%.4f, %.4f]，最新收盘=%s，段数=%d",
            index,
            zd,
            zg,
            close_r,
            len(segments or []),
        )
        if close_r is None:
            return {
                "type": "range",
                "label": "盘整 / 中枢震荡",
                "position": "none",
                "zhongshu_index": index,
                "close": None,
                "reason": f"最新收盘价缺失，无法判断与中枢{index} [{zd}, {zg}] 的相对位置",
            }
        if close_r > zg:
            log.debug("走势判断：收盘 %.4f 高于中枢%d上沿 %.4f → 向上离开中枢", close_r, index, zg)
            return {
                "type": "up",
                "label": "上涨 / 向上离开中枢",
                "position": "above",
                "zhongshu_index": index,
                "close": close_r,
                "reason": f"收盘 {close_r} 高于中枢{index}上沿 {zg}，向上离开中枢",
            }
        if close_r < zd:
            log.debug("走势判断：收盘 %.4f 低于中枢%d下沿 %.4f → 向下离开中枢", close_r, index, zd)
            return {
                "type": "down",
                "label": "下跌 / 向下离开中枢",
                "position": "below",
                "zhongshu_index": index,
                "close": close_r,
                "reason": f"收盘 {close_r} 低于中枢{index}下沿 {zd}，向下离开中枢",
            }
        log.debug("走势判断：收盘 %.4f 位于中枢%d [%.4f, %.4f] → 中枢震荡", close_r, index, zd, zg)
        return {
            "type": "range",
            "label": "盘整 / 中枢震荡",
            "position": "inside",
            "zhongshu_index": index,
            "close": close_r,
            "reason": f"收盘 {close_r} 位于中枢{index} [{zd}, {zg}] 内，中枢震荡",
        }

    direction = segments[-1].get("direction") if segments else None
    if direction == "up":
        trend_type, label, reason = "up", "上涨 / 尚未形成有效中枢", "尚未形成有效中枢，按最新段方向判断为上涨"
    elif direction == "down":
        trend_type, label, reason = "down", "下跌 / 尚未形成有效中枢", "尚未形成有效中枢，按最新段方向判断为下跌"
    else:
        trend_type, label, reason = "range", "盘整 / 尚未形成有效中枢", "尚未形成有效中枢，且暂无有效段方向"
    log.debug("走势判断：无中枢，最新段方向=%s → %s", direction, label)
    return {
        "type": trend_type,
        "label": label,
        "position": "none",
        "zhongshu_index": None,
        "close": close_r,
        "reason": reason,
    }


def _macd_pairs(frame: pd.DataFrame) -> list[tuple[str, float]]:
    """用收盘价计算 MACD(12,26,9)，返回 (date, HIST) 且过滤 NaN。"""
    if frame is None or frame.empty:
        return []
    if "close" not in frame.columns or "date" not in frame.columns:
        return []
    close = pd.to_numeric(frame["close"], errors="coerce")
    if close.dropna().empty:
        return []
    ema12 = close.ewm(span=12, adjust=False).mean()
    ema26 = close.ewm(span=26, adjust=False).mean()
    dif = ema12 - ema26
    dea = dif.ewm(span=9, adjust=False).mean()
    hist = (dif - dea) * 2
    dates = frame["date"].astype(str).str.slice(0, 10).tolist()
    pairs: list[tuple[str, float]] = []
    for day, value in zip(dates, hist.tolist()):
        number = _round(value, 6)
        if number is None:
            continue
        pairs.append((str(day)[:10], number))
    return pairs


def _segment_extreme(segment: dict[str, Any], kind: str) -> float | None:
    """段极值：优先使用段自身 high/low，缺失时回退到起止价。"""
    value = _round(segment.get(kind))
    if value is not None:
        return value
    start = _round(segment.get("start_price"))
    end = _round(segment.get("end_price"))
    if start is None or end is None:
        return None
    return max(start, end) if kind == "high" else min(start, end)


def _segment_area(pairs: list[tuple[str, float]], start: str, end: str, direction: str) -> float:
    total = 0.0
    for day, value in pairs:
        if start <= day <= end:
            if direction == "up" and value > 0:
                total += value
            elif direction == "down" and value < 0:
                total += -value
    return total


def detect_divergences(
    segments: list[dict[str, Any]] | None,
    frame: pd.DataFrame,
) -> list[dict[str, Any]]:
    """段级背驰：价格创新高/新低但 MACD 同向面积小于上一同向段。"""
    if not segments:
        log.debug("背驰识别：段为空，返回 0 个背驰")
        return []
    pairs = _macd_pairs(frame)
    if not pairs:
        log.warning("背驰识别：MACD 无有效序列（可能是收盘价缺失），返回 0 个背驰")
        return []

    previous: dict[str, dict[str, Any]] = {}
    result: list[dict[str, Any]] = []
    for segment in segments:
        direction = segment.get("direction")
        if direction not in ("up", "down"):
            continue
        start = str(segment.get("start_date") or "")
        end = str(segment.get("end_date") or "")
        area = _segment_area(pairs, start, end, direction)
        log.debug(
            "背驰识别：段%s direction=%s %s~%s MACD面积=%.6f",
            segment.get("index"),
            direction,
            start,
            end,
            area,
        )
        if area <= 0:
            log.debug(
                "背驰识别：段%s 同向 MACD 面积为 0，不作为背驰比较基准",
                segment.get("index"),
            )
            previous[direction] = {
                "area": area,
                "high": segment.get("high"),
                "low": segment.get("low"),
                "start_price": segment.get("start_price"),
                "end_price": segment.get("end_price"),
            }
            continue

        prev = previous.get(direction)
        if prev is not None and float(prev.get("area") or 0) > 0:
            current_extreme = _segment_extreme(segment, "high")
            prev_extreme = _segment_extreme(prev, "high")
            if direction == "up":
                new_extreme = (
                    current_extreme is not None
                    and prev_extreme is not None
                    and current_extreme > prev_extreme
                )
                div_type, label = "top", "顶背驰"
            else:
                current_extreme = _segment_extreme(segment, "low")
                prev_extreme = _segment_extreme(prev, "low")
                new_extreme = (
                    current_extreme is not None
                    and prev_extreme is not None
                    and current_extreme < prev_extreme
                )
                div_type, label = "bottom", "底背驰"

            if new_extreme and area < float(prev["area"]):
                price = _round(segment.get("end_price"))
                if price is not None:
                    item = {
                        "type": div_type,
                        "label": label,
                        "segment_index": int(segment.get("index") or 0),
                        "date": str(segment.get("end_date") or ""),
                        "price": price,
                        "area": _round(area),
                        "prev_area": _round(prev["area"]),
                        "ratio": _round(area / float(prev["area"])),
                        "confirmed": not bool(segment.get("is_open")),
                    }
                    result.append(item)
                    log.debug("背驰识别：命中 %s", _divergence_brief(item))
            else:
                log.debug(
                    "背驰识别：段%s 未背驰（创新极值=%s，面积 %.6f / 上一同向 %.6f）",
                    segment.get("index"),
                    new_extreme,
                    area,
                    float(prev["area"]),
                )
        elif prev is None:
            log.debug("背驰识别：段%s 无上一同向段可比较", segment.get("index"))

        previous[direction] = {
            "area": area,
            "high": segment.get("high"),
            "low": segment.get("low"),
            "start_price": segment.get("start_price"),
            "end_price": segment.get("end_price"),
        }

    log.debug("背驰识别完成：段 %d 个 → 背驰 %d 个", len(segments), len(result))
    return result


def _find_segment(segments: list[dict[str, Any]], index: Any) -> dict[str, Any] | None:
    try:
        target = int(index)
    except (TypeError, ValueError):
        return None
    for segment in segments:
        if int(segment.get("index") or 0) == target:
            return segment
    return None


def _segment_at(segments: list[dict[str, Any]], day: str) -> int | None:
    for segment in segments:
        start = str(segment.get("start_date") or "")
        end = str(segment.get("end_date") or "")
        if start <= day <= end:
            return int(segment.get("index") or 0) or None
    return None


def _zhongshu_index_at(zhongshu: list[dict[str, Any]], day: str) -> int | None:
    found: int | None = None
    for zone in zhongshu:
        if str(zone.get("start_date") or "") <= day:
            found = int(zone.get("index") or 0) or None
    return found


def _ratio_text(ratio: float | None) -> str:
    return "—" if ratio is None else f"{ratio:.4f}"


def detect_signals(
    strokes: list[dict[str, Any]] | None,
    segments: list[dict[str, Any]] | None,
    zhongshu: list[dict[str, Any]] | None,
    divergences: list[dict[str, Any]] | None,
    frame: pd.DataFrame,
) -> list[dict[str, Any]]:
    """一/二/三类买卖点候选，仅使用已完成笔段，按日期升序并去重。"""
    strokes = [stroke for stroke in (strokes or []) if _band(stroke) is not None]
    segments = segments or []
    zhongshu = zhongshu or []
    signals: list[dict[str, Any]] = []
    log.debug(
        "买卖点识别开始：笔 %d 根、段 %d 个、中枢 %d 个、背驰 %d 个",
        len(strokes),
        len(segments),
        len(zhongshu),
        len(divergences or []),
    )

    # 一类买卖点：已确认背驰 + 已完成段
    for divergence in divergences or []:
        if not divergence.get("confirmed"):
            log.debug(
                "买卖点：跳过未确认背驰 %s（段%s）",
                divergence.get("label"),
                divergence.get("segment_index"),
            )
            continue
        segment = _find_segment(segments, divergence.get("segment_index"))
        if segment is None or bool(segment.get("is_open")):
            log.debug(
                "买卖点：跳过段%s，segment=%s is_open=%s",
                divergence.get("segment_index"),
                segment is not None,
                bool(segment.get("is_open")) if segment else None,
            )
            continue
        day = str(divergence.get("date") or "")
        price = _round(divergence.get("price"))
        if price is None:
            continue
        index = int(segment.get("index") or 0) or None
        zone_index = _zhongshu_index_at(zhongshu, day)
        if divergence["type"] == "bottom" and segment.get("direction") == "down":
            signals.append({
                "type": "first_buy",
                "side": "buy",
                "label": "一买候选",
                "date": day,
                "price": price,
                "segment_index": index,
                "zhongshu_index": zone_index,
                "reason": (
                    f"已完成下跌段{segment.get('label', index)}创新低，MACD 同向面积"
                    f"仅为上一同向段的 {_ratio_text(divergence.get('ratio'))}，形成底背驰"
                ),
            })
            log.debug("买卖点：新增 %s", _signal_brief(signals[-1]))
        elif divergence["type"] == "top" and segment.get("direction") == "up":
            signals.append({
                "type": "first_sell",
                "side": "sell",
                "label": "一卖候选",
                "date": day,
                "price": price,
                "segment_index": index,
                "zhongshu_index": zone_index,
                "reason": (
                    f"已完成上涨段{segment.get('label', index)}创新高，MACD 同向面积"
                    f"仅为上一同向段的 {_ratio_text(divergence.get('ratio'))}，形成顶背驰"
                ),
            })
            log.debug("买卖点：新增 %s", _signal_brief(signals[-1]))

    # 二类买卖点：一买后回踩低点抬高且随后出现向上笔；一卖对称
    for first in [item for item in signals if item["type"] in ("first_buy", "first_sell")]:
        anchor_day = str(first.get("date") or "")
        anchor_price = float(first.get("price") or 0)
        for position, stroke in enumerate(strokes):
            if str(stroke.get("end_date") or "") <= anchor_day:
                continue
            following = strokes[position + 1] if position + 1 < len(strokes) else None
            if first["type"] == "first_buy":
                if stroke.get("direction") != "down" or following is None:
                    continue
                if following.get("direction") != "up":
                    continue
                low = _band(stroke)[1]
                if low is None or low <= anchor_price:
                    continue
                price = _round(stroke.get("end_price"))
                if price is None:
                    continue
                day = str(stroke.get("end_date") or "")
                signals.append({
                    "type": "second_buy",
                    "side": "buy",
                    "label": "二买候选",
                    "date": day,
                    "price": price,
                    "segment_index": _segment_at(segments, day),
                    "zhongshu_index": _zhongshu_index_at(zhongshu, day),
                    "reason": (
                        f"一买后回踩低点 {low} 高于一买价 {anchor_price}，"
                        "随后出现向上笔，形成二买候选"
                    ),
                })
                log.debug("买卖点：新增 %s", _signal_brief(signals[-1]))
                break
            if first["type"] == "first_sell":
                if stroke.get("direction") != "up" or following is None:
                    continue
                if following.get("direction") != "down":
                    continue
                high = _band(stroke)[0]
                if high is None or high >= anchor_price:
                    continue
                price = _round(stroke.get("end_price"))
                if price is None:
                    continue
                day = str(stroke.get("end_date") or "")
                signals.append({
                    "type": "second_sell",
                    "side": "sell",
                    "label": "二卖候选",
                    "date": day,
                    "price": price,
                    "segment_index": _segment_at(segments, day),
                    "zhongshu_index": _zhongshu_index_at(zhongshu, day),
                    "reason": (
                        f"一卖后反抽高点 {high} 低于一卖价 {anchor_price}，"
                        "随后出现向下笔，形成二卖候选"
                    ),
                })
                log.debug("买卖点：新增 %s", _signal_brief(signals[-1]))
                break

    # 三类买卖点：中枢结束后的离开笔 + 不破中枢的回踩/反抽笔
    for zone in zhongshu:
        if zone.get("is_open"):
            log.debug("买卖点：中枢%s 未完成，跳过三类买卖点", zone.get("index"))
            continue
        zg = _round(zone.get("zg"))
        zd = _round(zone.get("zd"))
        if zg is None or zd is None:
            continue
        zone_day = str(zone.get("end_date") or "")
        zone_index = int(zone.get("index") or 0) or None
        after = [
            stroke for stroke in strokes
            if str(stroke.get("end_date") or "") > zone_day
        ]
        for position, stroke in enumerate(after):
            following = after[position + 1] if position + 1 < len(after) else None
            if following is None:
                continue
            if stroke.get("direction") == "up":
                high = _band(stroke)[0]
                if high is None or high <= zg or following.get("direction") != "down":
                    continue
                low = _band(following)[1]
                if low is None or low <= zg:
                    continue
                price = _round(following.get("end_price"))
                if price is None:
                    continue
                day = str(following.get("end_date") or "")
                signals.append({
                    "type": "third_buy",
                    "side": "buy",
                    "label": "三买候选",
                    "date": day,
                    "price": price,
                    "segment_index": _segment_at(segments, day),
                    "zhongshu_index": zone_index,
                    "reason": (
                        f"向上离开中枢{zone_index}（上沿 {zg}），回踩低点 {low} 仍高于 "
                        "上沿，形成三买候选"
                    ),
                })
                log.debug("买卖点：新增 %s", _signal_brief(signals[-1]))
                break
            if stroke.get("direction") == "down":
                low = _band(stroke)[1]
                if low is None or low >= zd or following.get("direction") != "up":
                    continue
                high = _band(following)[0]
                if high is None or high >= zd:
                    continue
                price = _round(following.get("end_price"))
                if price is None:
                    continue
                day = str(following.get("end_date") or "")
                signals.append({
                    "type": "third_sell",
                    "side": "sell",
                    "label": "三卖候选",
                    "date": day,
                    "price": price,
                    "segment_index": _segment_at(segments, day),
                    "zhongshu_index": zone_index,
                    "reason": (
                        f"向下跌破中枢{zone_index}（下沿 {zd}），反抽高点 {high} 仍低于 "
                        "下沿，形成三卖候选"
                    ),
                })
                log.debug("买卖点：新增 %s", _signal_brief(signals[-1]))
                break

    unique: dict[tuple[str, str, float | None], dict[str, Any]] = {}
    for signal in signals:
        key = (signal["type"], str(signal["date"]), _round(signal.get("price")))
        unique.setdefault(key, signal)
    ordered = sorted(
        unique.values(),
        key=lambda item: (str(item.get("date") or ""), item.get("type") or "", float(item.get("price") or 0)),
    )
    log.debug(
        "买卖点识别完成：候选 %d 个 → 去重后 %d 个（买 %d / 卖 %d）",
        len(signals),
        len(ordered),
        len([item for item in ordered if item.get("side") == "buy"]),
        len([item for item in ordered if item.get("side") == "sell"]),
    )
    return ordered


def _data_risks(latest_context: Any) -> list[str]:
    if not isinstance(latest_context, dict):
        return []
    reasons: list[str] = []
    if latest_context.get("is_st") is True:
        reasons.append("数据风险：最新交易日该股为 ST 状态，波动与流动性风险偏高。")
    if str(latest_context.get("trade_status") or "") == "suspended":
        reasons.append("数据风险：最新交易日停牌，价格连续性与成交活跃度存疑。")
    missing = _round(latest_context.get("factor_missing"), 0)
    if missing is not None and missing > 0:
        reasons.append(f"数据风险：复权因子缺失 {int(missing)} 条，结构价格可能失真。")
    return reasons


def _date_window(frame: pd.DataFrame) -> tuple[list[str], str, float | None]:
    dates = frame["date"].astype(str).str.slice(0, 10).tolist()
    last = dates[-1] if dates else ""
    close = None
    if dates:
        row = frame.iloc[-1]
        close = _round(row.get("close"))
        if close is None:
            high = _round(row.get("high"))
            low = _round(row.get("low"))
            if high is not None and low is not None:
                close = _round((high + low) / 2)
    return dates, last, close


def build_summary(
    frame: pd.DataFrame,
    segments: list[dict[str, Any]] | None = None,
    zhongshu: list[dict[str, Any]] | None = None,
    trend: dict[str, Any] | None = None,
    divergences: list[dict[str, Any]] | None = None,
    signals: list[dict[str, Any]] | None = None,
    latest_context: Any = None,
    has_structure: bool | None = None,
) -> dict[str, Any] | None:
    """以最新交易日为锚，汇总机会/风险/中性研判。空 bars 返回 None。"""
    if frame is None or frame.empty:
        log.debug("当日研判：frame 为空，返回 None")
        return None

    segments = segments or []
    zhongshu = zhongshu or []
    divergences = divergences or []
    signals = signals or []
    trend = trend or dict(_SAFE_TREND)
    dates, last_date, close = _date_window(frame)
    window = dates[-RECENT_BARS:]
    window_start = window[0] if window else last_date

    if has_structure is None:
        has_structure = bool(segments)

    if not has_structure:
        log.debug("当日研判：无有效缠论结构，返回中性样本不足")
        reasons = ["样本不足，未形成有效缠论结构"]
        reasons.extend(_data_risks(latest_context))
        return {
            "date": last_date,
            "bias": "neutral",
            "label": "中性",
            "confidence": "low",
            "score": 0,
            "reasons": reasons,
            "signals": [],
            "trend_label": "样本不足",
            "zhongshu_label": "无有效中枢",
            "divergence_label": "无背驰",
            "disclaimer": DISCLAIMER,
        }

    active = [
        signal for signal in signals
        if window_start <= str(signal.get("date") or "") <= last_date
    ]
    active = sorted(
        active,
        key=lambda item: (str(item.get("date") or ""), item.get("type") or "", float(item.get("price") or 0)),
    )
    buys = [signal for signal in active if signal.get("side") == "buy"]
    sells = [signal for signal in active if signal.get("side") == "sell"]
    log.debug(
        "当日研判：最新交易日=%s，活跃窗口=%s~%s，活跃信号=买%d/卖%d",
        last_date,
        window_start,
        last_date,
        len(buys),
        len(sells),
    )

    bias = "neutral"
    conflict = False
    if buys and sells:
        latest_buy = str(buys[-1].get("date") or "")
        latest_sell = str(sells[-1].get("date") or "")
        if latest_buy > latest_sell:
            bias = "opportunity"
        elif latest_buy < latest_sell:
            bias = "risk"
        else:
            conflict = True
    elif buys:
        bias = "opportunity"
    elif sells:
        bias = "risk"
    label = {"opportunity": "机会", "risk": "风险", "neutral": "中性"}[bias]

    reasons: list[str] = []
    if segments:
        latest_segment = segments[-1]
        reasons.append(
            f"最新段{latest_segment.get('label', latest_segment.get('index'))}"
            f"方向为{_DIRECTION_CN.get(latest_segment.get('direction'), '未知')}"
            f"（{latest_segment.get('start_date')}→{latest_segment.get('end_date')}）"
        )
    else:
        reasons.append("暂无有效段方向")

    if zhongshu:
        zone = zhongshu[-1]
        index = int(zone.get("index") or 0)
        zg, zd = zone.get("zg"), zone.get("zd")
        position = trend.get("position")
        close_text = f"最新收盘价 {close} " if close is not None else "最新收盘价"
        if position == "above":
            reasons.append(f"{close_text}高于中枢{index} [{zd}, {zg}]")
        elif position == "below":
            reasons.append(f"{close_text}低于中枢{index} [{zd}, {zg}]")
        elif position == "inside":
            reasons.append(f"{close_text}位于中枢{index} [{zd}, {zg}]")
        else:
            reasons.append(f"最新中枢{index} [{zd}, {zg}] 位置未知")
    else:
        reasons.append("尚未形成有效中枢")

    recent_divergences = [
        divergence for divergence in divergences
        if window_start <= str(divergence.get("date") or "") <= last_date
    ]
    confirmed_divergences = [item for item in recent_divergences if item.get("confirmed")]
    if confirmed_divergences:
        detail = "、".join(
            f"{item.get('label')}（段{item.get('segment_index')}，{item.get('date')}）"
            for item in confirmed_divergences
        )
        reasons.append(f"最近 {RECENT_BARS} 个交易日出现{detail}")
    elif recent_divergences:
        detail = "、".join(
            f"{item.get('label')}（段{item.get('segment_index')}，待确认）"
            for item in recent_divergences
        )
        reasons.append(f"最近 {RECENT_BARS} 个交易日存在{detail}")
    else:
        reasons.append(f"最近 {RECENT_BARS} 个交易日无确认背驰")

    if active:
        detail = "、".join(
            f"{item.get('label')}（{item.get('date')}）" for item in active
        )
        reasons.append(f"触发信号：{detail}")
    else:
        reasons.append(f"最近 {RECENT_BARS} 个交易日无买卖点信号")

    if conflict:
        reasons.append(f"最近 {RECENT_BARS} 个交易日内买卖点信号同日出现，方向冲突，暂判中性")

    reasons.extend(_data_risks(latest_context))

    if bias == "neutral":
        confidence = "low"
        score = 0
    else:
        side_signals = buys if bias == "opportunity" else sells
        same_side_divergence = [
            item for item in confirmed_divergences
            if item.get("type") == ("bottom" if bias == "opportunity" else "top")
        ]
        expected_trend = ("up", "range") if bias == "opportunity" else ("down", "range")
        resonance = bool(same_side_divergence) and trend.get("type") in expected_trend
        confidence = "high" if len(side_signals) >= 2 or resonance else "medium"
        bottom_count = len([item for item in confirmed_divergences if item.get("type") == "bottom"])
        top_count = len([item for item in confirmed_divergences if item.get("type") == "top"])
        raw_score = (
            30 * len(buys) - 30 * len(sells)
            + 20 * bottom_count - 20 * top_count
            + (10 if trend.get("type") == "up" else -10 if trend.get("type") == "down" else 0)
        )
        score = int(max(-100, min(100, raw_score)))

    if zhongshu:
        zone = zhongshu[-1]
        zhongshu_label = f"中枢{int(zone.get('index') or 0)} [{zone.get('zd')}, {zone.get('zg')}]"
    else:
        zhongshu_label = "无有效中枢"

    if divergences:
        divergence_label = str(divergences[-1].get("label") or "无背驰")
        if not divergences[-1].get("confirmed"):
            divergence_label = f"{divergence_label}(待确认)"
    else:
        divergence_label = "无背驰"

    log.debug(
        "当日研判完成：%s bias=%s confidence=%s score=%s 原因=%s",
        last_date,
        bias,
        confidence,
        score,
        "；".join(reasons),
    )
    return {
        "date": last_date,
        "bias": bias,
        "label": label,
        "confidence": confidence,
        "score": score,
        "reasons": reasons,
        "signals": active,
        "trend_label": str(trend.get("label") or "盘整 / 尚未形成有效中枢"),
        "zhongshu_label": zhongshu_label,
        "divergence_label": divergence_label,
        "disclaimer": DISCLAIMER,
    }


def _fractal_payload(fractals: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for fractal in fractals:
        price = _round(fractal.get("price"))
        if price is None:
            continue
        result.append({
            "type": str(fractal.get("type") or ""),
            "date": str(fractal.get("date") or ""),
            "price": price,
        })
    return result


def _stroke_payload(strokes: list[dict[str, Any]], frame: pd.DataFrame) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for index, stroke in enumerate(strokes, start=1):
        start_date = str(stroke.get("start_date") or "")
        end_date = str(stroke.get("end_date") or "")
        start_price = _round(stroke.get("start_price"))
        end_price = _round(stroke.get("end_price"))
        if start_price is None or end_price is None:
            continue
        window = frame[(frame["date"] >= start_date) & (frame["date"] <= end_date)]
        if window.empty:
            high = max(start_price, end_price)
            low = min(start_price, end_price)
        else:
            high = _round(window["high"].max())
            low = _round(window["low"].min())
            if high is None:
                high = max(start_price, end_price)
            if low is None:
                low = min(start_price, end_price)
        direction = stroke.get("direction")
        if direction not in ("up", "down"):
            direction = "up" if end_price >= start_price else "down"
        change_pct = round((end_price / start_price - 1) * 100, 4) if start_price else 0.0
        result.append({
            "index": index,
            "direction": direction,
            "start_date": start_date,
            "start_price": start_price,
            "end_date": end_date,
            "end_price": end_price,
            "high": high,
            "low": low,
            "change_pct": change_pct,
            "bars": int(len(window)),
        })
    return result


def _empty_result(available: bool = False, bar_count: int = 0) -> dict[str, Any]:
    return {
        "available": bool(available),
        "bar_count": int(bar_count),
        "fractals": [],
        "strokes": [],
        "segments": [],
        "zhongshu": [],
        "trend": dict(_SAFE_TREND),
        "divergences": [],
        "signals": [],
        "summary": None,
    }


def analyze_chan(bars: pd.DataFrame, latest_context: Any = None) -> dict[str, Any]:
    """缠论全景分析入口：任何异常都降级为安全空结构。"""
    ctx = _context_label(latest_context)
    try:
        frame = prepare_bars(bars)
        bar_count = int(len(frame))
        if frame.empty:
            log.warning("[%s] 缠论分析：K 线为空，返回空结构", ctx)
            return _empty_result(available=False, bar_count=0)

        log.info(
            "[%s] 缠论分析开始：K线 %d 根，%s ~ %s",
            ctx,
            bar_count,
            frame["date"].iloc[0],
            frame["date"].iloc[-1],
        )

        _, _, close = _date_window(frame)
        if len(frame) < 10:
            log.warning("[%s] 缠论分析：K 线仅 %d 根（<10），样本不足，返回空结构", ctx, bar_count)
            trend = classify_trend([], [], close)
            trend["reason"] = "样本不足，未形成有效缠论结构"
            summary = build_summary(
                frame, [], [], trend, [], [], latest_context, has_structure=False
            )
            result = _empty_result(available=True, bar_count=bar_count)
            result["trend"] = trend
            result["summary"] = summary
            return result

        merged = merge_bars(frame)
        log.info("[%s] 包含处理：原始 K线 %d 根 → 合并 K线 %d 根", ctx, bar_count, len(merged))
        fractals = detect_fractals(merged) if merged else []
        log.info(
            "[%s] 分型：%d 个，首%s，末%s",
            ctx,
            len(fractals),
            _fractal_log_brief(fractals[0]) if fractals else "无",
            _fractal_log_brief(fractals[-1]) if fractals else "无",
        )
        strokes = build_strokes(fractals) if fractals else []
        log.info(
            "[%s] 笔：%d 根，首%s，末%s",
            ctx,
            len(strokes),
            _stroke_log_brief(strokes[0]) if strokes else "无",
            _stroke_log_brief(strokes[-1]) if strokes else "无",
        )
        segments = compute_segments(bars)
        log.info(
            "[%s] 段：%d 个，首%s，末%s",
            ctx,
            len(segments),
            _segment_log_brief(segments[0]) if segments else "无",
            _segment_log_brief(segments[-1]) if segments else "无",
        )
        if not segments:
            log.warning(
                "[%s] 未形成有效段（合并%d 分型%d 笔%d）",
                ctx,
                len(merged),
                len(fractals),
                len(strokes),
            )
        zhongshu = detect_zhongshu(strokes)
        log.info(
            "[%s] 中枢：%d 个%s",
            ctx,
            len(zhongshu),
            "；" + "；".join(_zone_brief(zone) for zone in zhongshu) if zhongshu else "",
        )
        trend = classify_trend(segments, zhongshu, close)
        log.info("[%s] 走势：%s（%s）", ctx, trend.get("label"), trend.get("reason"))
        divergences = detect_divergences(segments, frame)
        log.info(
            "[%s] 背驰：%d 个%s",
            ctx,
            len(divergences),
            "；" + "；".join(_divergence_brief(item) for item in divergences) if divergences else "",
        )
        signals = detect_signals(strokes, segments, zhongshu, divergences, frame)
        log.info(
            "[%s] 买卖点：%d 个%s",
            ctx,
            len(signals),
            "；" + "；".join(_signal_brief(item) for item in signals) if signals else "",
        )
        summary = build_summary(
            frame, segments, zhongshu, trend, divergences, signals, latest_context
        )
        if summary:
            log.info(
                "[%s] 当日研判：%s %s（置信度 %s）原因：%s",
                ctx,
                summary.get("date"),
                summary.get("label"),
                summary.get("confidence"),
                "；".join(summary.get("reasons") or []),
            )
        else:
            log.warning("[%s] 当日研判为空（summary=None）", ctx)

        return {
            "available": True,
            "bar_count": bar_count,
            "fractals": _fractal_payload(fractals),
            "strokes": _stroke_payload(strokes, frame),
            "segments": segments,
            "zhongshu": zhongshu,
            "trend": trend,
            "divergences": divergences,
            "signals": signals,
            "summary": summary,
        }
    except Exception:  # noqa: BLE001 - 算法接口约定：任何异常都降级为安全空结构
        log.warning("[%s] 缠论分析异常，降级为空结构", ctx, exc_info=True)
        try:
            count = int(len(bars)) if isinstance(bars, pd.DataFrame) else 0
        except Exception:  # noqa: BLE001
            count = 0
        return _empty_result(available=count > 0, bar_count=count)
