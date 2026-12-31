"""主线进攻以连续收盘的题材梯队为准，日榜换位不自动换题材。"""
from __future__ import annotations

import re

from qd.features.theme_taxonomy import resolve
from qd.features.ultra_cycle import rank_themes
from qd.strategies.base import _num


def _industry_theme(theme):
    tag = resolve(theme)
    return (not tag["is_event"] and not tag["is_style"] and tag["level"] == "L2"
            and not re.search(r"扭亏|预增|预盈|业绩|分红|回购|增持|摘帽|股权转让|实控人变更", theme))


def focus_cycle(cycle, markets, ladders, *, handover=False):
    """昨日仍有梯队的近期首位题材优先。缺失交易日时不沿用之前的强度。"""
    history = []
    session = None
    for idx in range(len(markets) - 1, max(-1, len(markets) - 12), -1):
        groups = ladders.get(markets[idx]["date"], {})
        number = next((_num(rows[0], "session_no") for rows in groups.values() if rows), 0)
        if not number or (session is not None and number + 1 != session):
            break
        session = number
        history.append((groups, int(_num(markets[idx], "max_board"))))
    ranks = []
    for i, (groups, height) in enumerate(history):
        prev = history[i + 1][0] if i + 1 < len(history) else {}
        lines = rank_themes(groups, prev, height, top_n=None)
        ranks.append([line for line in lines if _industry_theme(line["theme"])])
    # 沿交易日正序重放，传递实际确认的主线，避免把某日榜首当成已持有主线。
    yesterday, incumbent = {}, ""
    today, leader, state, chosen = {}, "", "等待主线", ""
    for lines in reversed(ranks):
        yesterday, incumbent = today, chosen
        today = {line["theme"]: line for line in lines}
        leader = next(iter(today), "")
        chosen, state = _choose(today, yesterday, incumbent, leader)
        if handover and incumbent and chosen == incumbent and leader != incumbent:
            if _overtakes(today, yesterday, incumbent, leader):
                chosen, state = leader, "连续领强切换"
    cycle["mainlines"] = [today[chosen]] if chosen else []
    cycle["focus"] = dict(theme=chosen, state=state, leader=leader, previous=incumbent)
    cycle["trend"] = [name for name in cycle["trend"] if name == chosen]
    if not cycle["trend"] and cycle["mode"] == "趋势共振":
        cycle["mode"] = "连板接力"


def _overtakes(today, yesterday, incumbent, leader):
    """连续两日最强且有连板支撑，旧线高度及宽度都未扩张才提前交接。"""
    if not leader or leader != next(iter(yesterday), ""):
        return False
    old, prior = today[incumbent], yesterday[incumbent]
    if old["height"] > prior["height"] or old["breadth"] > prior["breadth"]:
        return False
    # 强度同分时排序依赖名称和高度，不视为明确超越。
    return (today[leader]["relay"] >= 2 and today[leader]["height"] >= yesterday[leader]["height"]
            and today[leader]["strength"] > old["strength"]
            and yesterday[leader]["strength"] > prior["strength"])


def _choose(today, yesterday, incumbent, leader):
    chosen, state = "", "等待主线"
    if incumbent and incumbent in today:
        old, current = yesterday[incumbent], today[incumbent]
        fading = current["height"] < old["height"] and current["breadth"] < old["breadth"]
        if not fading or leader == incumbent:
            chosen, state = incumbent, "主线延续"
    if not chosen:
        for name, line in today.items():
            if name == incumbent:
                continue
            repeated = line["previous"] >= 2 and (line["relay"] >= 2 or name in yesterday)
            launch = line["height"] >= 3 and line["relay"] >= 2 and line["breadth"] >= 5
            if repeated or (not incumbent and launch):
                chosen, state = name, "主线切换" if incumbent else "主线确立"
                break
    return chosen, state
