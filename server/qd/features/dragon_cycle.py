"""在同一交易日历内识别龙头接力和断板后的回流。"""
from __future__ import annotations

from qd.features.leadership import leadership
from qd.features.ultra_cycle import prior_leaders
from qd.strategies.base import _flag, _num, _text
from qd.utils.symbols import board_of, is_st_name


def _member(ladders, day, theme, code):
    return next((m for m in ladders.get(day, {}).get(theme, []) if m["code"] == code), None)


def classify_continuation(ctx, row, theme, days, ladders, evidence):
    """完整连续板序列中的首次放量开板。缺失记录不能按未开板处理。"""
    height = row["boards"]
    if height < 3 or len(days) < 2:
        return
    previous = ladders.get(days[-2], {}).get(theme, [])
    old = _member(ladders, days[-2], theme, row["code"])
    if (old and old["boards"] == height - 1 == max(x["boards"] for x in previous)
            and _num(row, "session_no") - _num(old, "session_no") == 1):
        rivals = {x["code"] for x in previous if x["boards"] == height - 1 and x["code"] != row["code"]}
        if rivals:
            bars = ctx.features[ctx.features.code.isin(rivals)]
            # 对手换题材、缺失行情均不能视为断板。
            if set(bars.code) == rivals and bars.is_zt.eq(False).fillna(False).all():
                evidence.update(pattern="卡位晋级", failed_peers=sorted(rivals))
    if height > len(days) or evidence["opens"] == 0:
        return
    for n, date in enumerate(days[-height:-1], 1):
        old = _member(ladders, date, theme, row["code"])
        if (not old or old["boards"] != n or _num(old, "open_count", -1) != 0
                or _num(row, "session_no") - _num(old, "session_no") != height - n):
            return
    previous = _num(old, "amount")
    if _num(row, "amount") > previous > 0:
        evidence.update(first_divergence=True, amount_ratio=round(row["amount"] / previous, 2))
        if not evidence.get("failed_peers"):
            evidence["pattern"] = "首次分歧回封"


def _lead_day(days, ladders, theme, code, i, height):
    # 末板可能已经是尾盘分歧，在同一连续板段内向前验证真实领涨日。
    lead_day = ""
    for j in range(i, max(-1, i - height + 1), -1):
        earlier = _member(ladders, days[j], theme, code)
        if not earlier or earlier["boards"] != height - (i - j):
            break
        peers = ladders[days[j]][theme]
        if earlier["boards"] != max(m["boards"] for m in peers):
            continue
        _, rejected = leadership(earlier, peers, [], "主线连板")
        if not rejected:
            lead_day = days[j]
            break
    return lead_day


def cycle_wave(ctx, row, theme, days, ladders, peaks):
    """按实际断板区间验证二波首板，再确认当前是否已进入第二轮连板。"""
    code = row["code"]
    start = len(days) - row["boards"]
    previous = [p for p in peaks.get((theme, code), []) if p[0] < start - 1]
    if not previous:
        return {}, "无前波高度"
    i, height, price = previous[-1]
    gap = start - i - 1
    peak = _member(ladders, days[i], theme, code)
    if (not 1 <= gap <= 10 or price <= 0 or _num(peak, "session_no") <= 0
            or _num(row, "session_no") - _num(peak, "session_no") != len(days) - i - 1):
        return {}, "前波间隔超限或日历不连续"
    lead_day = _lead_day(days, ladders, theme, code, i, height)
    if not lead_day:
        return {}, "前波仅有高度，领涨未确认"
    history = ctx.hist(code)
    if history.empty:
        return {}, "缺少断板行情"
    middle = history[history.date.astype(str).isin(days[i + 1:start])]
    if len(middle) != gap or middle.is_zt.isna().any() or middle.is_zt.any():
        return {}, "断板区间不完整或中途另有涨停"
    if middle.close.isna().any() or not 0 < middle.close.min() < price:
        return {}, "前波后没有有效回调"
    for n, date in enumerate(days[start:], 1):
        member = _member(ladders, date, theme, code)
        if not member or member["boards"] != n:
            return {}, "二波板序或题材不连续"
    restart = _member(ladders, days[start], theme, code)
    close = _num(restart, "close")
    if close < price * .95 or close <= middle.close.max():
        return {}, "回流首板未收复整理区"
    if gap == 1:
        opening = _num(middle.iloc[0], "open")
        if opening <= 0 or close < max(price, opening):
            return {}, "断板次日未反包前高及断板实体"
    pattern = "二波接力" if row["boards"] > 1 else ("断板反包" if gap == 1 else "二波启动")
    return dict(pattern=pattern, lead_day=lead_day, peak_day=days[i], peak_height=height, gap=gap,
                peak_close=price, restart_day=days[start], pullback=round(middle.close.min() / price - 1, 4)), ""


def mark_rotations(timeline, ladders):
    """只比较连续的三次收盘。排名交换需新线扩张和旧线退坡同时印证。"""
    prior = []
    for cycle in timeline:
        lines = cycle["mainlines"]
        day = cycle["date"]
        groups = ladders.get(day, {})
        session = next((_num(m[0], "session_no") for m in groups.values() if m), 0)
        if not session or not lines or (prior and prior[-1][0] + 1 != session):
            prior.clear()
        new = lines[0]["theme"] if lines else ""
        old = prior[-1][1]["theme"] if prior else ""
        state = "主线延续" if old and old == new else ("等待确认" if new else "无主线")
        if old and old != new:
            state = "轮动观察"
            fading = groups.get(old, [])
            yesterday = prior[-1][1]
            if (len(prior) >= 2 and prior[-2][1]["theme"] == old
                    and len(fading) < yesterday["breadth"]
                    and max((r["boards"] for r in fading), default=0) < yesterday["height"]
                    and lines[0]["height"] >= 3 and lines[0]["relay"] >= 2
                    and lines[0]["breadth"] > lines[0]["previous"] >= 1):
                state = "切换确认"
        cycle["rotation"] = dict(state=state, old=old, new=new)
        if lines and session:
            prior.append((session, lines[0]))


def wave_watch(ctx, days, ladders, plan):
    """按上次同题材高点跟踪断板与回流。只用于收盘复盘，不生成订单。"""
    peaks = prior_leaders(days, ladders)
    if not peaks or ctx.features.empty:
        return []
    selected = {c["code"]: c["setup"] for c in plan["candidates"] if c["setup_family"] == "二波连板"}
    rejected = {c["code"] or c["theme"]: c["reason"] for c in plan["excluded"]}
    themes = {line["theme"] for line in plan["mainlines"]}
    peaks_by_code = {}
    for (theme, code), history in peaks.items():
        peaks_by_code.setdefault(code, []).extend((*point, theme) for point in history)
    result = []
    for bar in ctx.features[ctx.features.code.isin(peaks_by_code)].to_dict("records"):
        code, name = bar["code"], _text(bar["name"])
        if _flag(bar, "is_st") or is_st_name(name) or (not plan["include_gem_star"] and board_of(code) in ("cy", "kc")):
            continue
        close = _num(bar, "close")
        boards = int(_num(bar, "boards")) if _flag(bar, "is_zt") else 0
        start = len(days) - boards
        # 新一轮连板也可能在题材内居首，只从本轮开始前寻找旧高。
        peak = max((p for p in peaks_by_code[code] if p[0] < start - 1), default=None)
        if peak is None:
            continue
        i, height, price, theme = peak
        gap = start - i - 1
        if not 1 <= gap <= 10 or min(price, close) <= 0:
            continue
        if any(not _member(ladders, day, theme, code) for day in days[start:]):
            continue
        lead = _lead_day(days, ladders, theme, code, i, height)
        if not lead:
            continue
        bars = ctx.hist(code)
        if bars.empty:
            continue
        middle = bars[bars.date.astype(str).isin(days[i + 1:start])]
        if len(middle) != gap or middle.is_zt.isna().any() or middle.is_zt.any():
            continue
        state, reason = "断板观察", "尚未再次涨停"
        if code in selected:
            state, reason = "已入选", selected[code]
        elif boards:
            state = "回流未入选"
            reason = rejected.get(code) or rejected.get(theme) or (
                "原题材未进入主线" if theme not in themes else
                "回流不足前高的 95%" if close < price * .95 else
                plan["block_reason"] or "未通过二波初筛或风控")
        result.append(dict(code=code, name=name, theme=theme, peak_day=days[i], peak_height=height,
                           gap=gap, change=round(close / price - 1, 4), state=state, reason=reason))
    return sorted(result, key=lambda r: (r["state"] == "断板观察", r["gap"], -r["peak_height"], r["code"]))
