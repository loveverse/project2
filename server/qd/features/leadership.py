"""日线龙头研究。首封先后仅描述时序，不能证明跟涨的因果关系。"""
from __future__ import annotations

import re

from qd.strategies.base import _flag, _num, _text


def _clock(value) -> str:
    digits = _text(value).replace(":", "").zfill(6)
    if not re.fullmatch(r"\d{2}[0-5]\d[0-5]\d", digits):
        return ""
    if "092500" <= digits <= "113000" or "130000" <= digits <= "150000":
        return f"{digits[:2]}:{digits[2:4]}:{digits[4:]}"
    return ""


def opening_anchor(members, code):
    """排除自身，按板高、首封先后、成交额选出独立竞价参照。"""
    peers = [m for m in members if m["code"] != code and _clock(m["first_seal_time"])]
    if not peers:
        return ""
    return min(peers, key=lambda m: (-m["boards"], _clock(m["first_seal_time"]),
                                     -_num(m, "amount"), m["code"]))["code"]


def damaged_front(features, previous: list[dict]) -> str:
    """昨日同题材三板以上的高度股出现跌停或大幅负反馈时，暂停本题材。"""
    height = max((m["boards"] for m in previous), default=0)
    if height < 3 or features.empty:
        return ""
    codes = {m["code"] for m in previous if m["boards"] == height}
    for bar in features[features.code.isin(codes)].to_dict("records"):
        if _flag(bar, "is_dt") or _num(bar, "pct_chg") <= -7:
            return f"昨日高标 {bar['code']} 大幅负反馈"
    return ""


def wave_confirmation(ctx, row, theme, days, ladders, peaks) -> tuple[dict, str]:
    """旧高度之后到本轮首板之前必须有连续的非涨停交易记录。"""
    start = len(days) - row["boards"]
    for i, height, price in reversed(peaks.get((theme, row["code"]), [])):
        gap = start - i - 1
        if gap < 1:
            continue
        if gap > 10 or price <= 0 or _num(row, "close") < .95 * price:
            break
        old = ladders[days[i]][theme]
        peak = next(m for m in old if m["code"] == row["code"])
        _, rejected = leadership(peak, old, [], "主线连板")
        if rejected:
            return {}, "前波仅有高度，领涨未确认"
        history = ctx.hist(row["code"])
        if history.empty or "is_zt" not in history:
            break
        between = history[history["date"].astype(str).isin(days[i + 1:start])]
        if len(between) != gap or between.is_zt.isna().any() or between.is_zt.any():
            break
        return dict(peak_day=days[i], peak_height=height, gap=gap), ""
    return {}, "缺少完整断板或前波高度记录"


def leader_points(row: dict, members: list[dict], evidence: dict) -> dict:
    """同题材内按成交额排序，并列取中间名次。缺少时间的个股不提供印证。"""
    peers = [_num(m, "amount") for m in members if m["code"] != row["code"]]
    amount = _num(row, "amount")
    rank = sum(1 if x < amount else .5 if x == amount else 0 for x in peers)
    return {"题材成交额排名": round(5 * rank / len(peers), 1),
            "后续首封占比": round(5 * evidence["later_seals"] / len(peers), 1)}


def leadership(row: dict, members: list[dict], previous: list[dict], setup: str, *, focused: bool = False) -> tuple[dict, str]:
    first = _clock(row["first_seal_time"])
    peers = [m for m in members if m["boards"] == row["boards"]]
    clocks = [_clock(m["first_seal_time"]) for m in members]
    later = sum(t > first for t in clocks) if first else 0
    pattern = {"主线连板": "空间龙接力", "二波连板": "龙头二波", "主线补涨": "前排补涨"}[setup]
    evidence = dict(first=first, later_seals=later, timed=sum(bool(t) for t in clocks),
                    tied=len(peers), pattern=pattern)
    if not first:
        return evidence, "缺少有效首封时间"
    if setup == "主线连板" and len(peers) > 1:
        times = [_clock(m["first_seal_time"]) for m in peers]
        if not all(times) or first != min(times) or times.count(first) > 1:
            return evidence, "同身位未确认领先"
        evidence["pattern"] = "同身位胜出"
    if setup == "主线补涨":
        height = max(m["boards"] for m in members)
        if not focused and not any(_flag(m, "is_one_word") and m["boards"] == height
                   and _clock(m["first_seal_time"]) and _clock(m["first_seal_time"]) < first for m in members):
            return evidence, "补涨缺少先封的一字高标"
    if not later:
        return evidence, "首封后无同题材封板印证"
    opens = int(_num(row, "open_count", -1))
    final = _clock(row.get("last_seal_time")) or (first if opens == 0 else "")
    if opens < 0 or not final or final < first:
        return evidence, "开板或回封记录不完整"
    if final >= "14:30:00":
        return evidence, "尾盘才封稳"
    evidence.update(last=final, opens=opens)
    if setup == "主线连板":
        if row["boards"] == 2:
            if focused:
                if opens > 1 or final > "10:30:00" or later < 1:
                    return evidence, "主线二板未在早盘封稳"
            elif opens > 1 or final > "10:30:00" or later < 2 or any(t and t < first for t in clocks):
                return evidence, "二板须题材首批、早盘封稳且后续至少两只首封"
            evidence["pattern"] = "二板领涨"
        yesterday = next((p for p in previous if p["code"] == row["code"]
                          and p["boards"] + 1 == row["boards"]), None)
        if opens:
            evidence["pattern"] = "分歧回封"
        if yesterday:
            old_opens = int(_num(yesterday, "open_count", -1))
            old_final = _clock(yesterday.get("last_seal_time")) or _clock(yesterday["first_seal_time"])
            evidence.update(previous_opens=old_opens, previous_last=old_final)
            if ((old_opens >= 2 or old_final >= "13:00:00") and opens <= 1
                    and old_opens >= opens and final <= "10:30:00" and old_final > final):
                evidence["pattern"] = "弱转强"
    return evidence, ""
