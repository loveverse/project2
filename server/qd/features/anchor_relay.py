"""主线锚定。用前一个收盘日选取独立参照，观察当日收盘反馈。"""
from __future__ import annotations

from statistics import median

from qd.strategies.base import _num


def anchor_feedback(row, previous, quotes):
    peers = [p for p in previous if p["code"] != row["code"]
             and _num(p, "session_no") > 0 and _num(row, "session_no") == _num(p, "session_no") + 1]
    capacity = max(peers, key=lambda p: (_num(p, "amount"), p["code"]), default=None)
    capacity_code = capacity["code"] if capacity and _num(capacity, "amount") > 0 else ""
    height = max((p["boards"] for p in peers), default=0)
    leaders = [p["code"] for p in peers if p["boards"] == height and height >= 2]
    changes = {}
    for p in peers:
        code = p["code"]
        pct = _num(quotes.get(code), "pct_chg", None)
        if pct is not None:
            changes[code] = pct
    result = dict(state="样本不足", sample=len(changes), total=len(peers), capacity=capacity_code,
                  capacity_pct=changes.get(capacity_code), leaders=leaders,
                  rising=sum(v > 0 for v in changes.values()),
                  median=round(median(changes.values()), 2) if changes else None)
    if len(changes) < 2 or len(changes) != len(peers) or capacity_code not in changes:
        return result
    front = min((changes[c] for c in leaders), default=0.)
    if result["median"] > 0 and changes[capacity_code] > 0 and front >= 0 and result["rising"] * 2 > len(peers):
        result["state"] = "板块共振"
    elif result["median"] < 0 and changes[capacity_code] < 0:
        result["state"] = "独强"
    else:
        result["state"] = "分化"
    return result


def intraday_groups(db, day, plan):
    """以观察日前一交易日的主线涨停股为固定样本，只读观察日分时。"""
    from qd.features.ultra_cycle import load_ladders
    from qd.strategies.base import _text

    ref = plan["date"]
    ladders = load_ladders(db, ref, ref).get(ref, {})
    groups, lookup = [], {}
    picks = {item["code"]: item["meta"].get("opening_anchor") for item in plan["candidates"]}
    anchors = set(picks.values())
    for line in plan["mainlines"]:
        members = sorted(ladders[line["theme"]], key=lambda m: (-m["boards"], -_num(m, "amount"), m["code"]))
        capacity = max(members, key=lambda m: _num(m, "amount"))
        group = {**line, "members": []}
        for m in members:
            code = m["code"]
            roles = []
            if code in picks:
                roles.append("候选")
            if code in anchors:
                roles.append("竞价锚")
            if m["boards"] == line["height"]:
                roles.append("高度")
            if m is capacity and _num(m, "amount") > 0:
                roles.append("成交额")
            item = dict(code=code, name=_text(m["name"]), roles=roles, opening_anchor=picks.get(code), boards=m["boards"],
                        amount=_num(m, "amount"), base=_num(m, "close"), points={}, snapshots=[])
            group["members"].append(item)
            lookup[code] = item
        groups.append(group)
    if not lookup:
        return []
    codes = list(lookup)
    bars = db.query(
        "SELECT b.code,b.ts,b.close,f.preclose FROM stock_minute_bars b "
        "LEFT JOIN stock_daily_features f ON f.code=b.code AND f.date=? "
        "WHERE b.period=1 AND b.ts BETWEEN ? AND ? AND b.code IN (SELECT unnest(?)) ORDER BY b.ts",
        (day, day + " 09:30", day + " 15:00:59", codes))
    for b in bars.to_dict("records"):
        item = lookup[b["code"]]
        base = _num(b, "preclose") or item["base"]
        price = _num(b, "close")
        if price > 0 and base > 0:
            item["points"][b["ts"][11:16]] = round((price / base - 1) * 100, 3)
    quotes = db.query("SELECT code,ts,pct_chg FROM intraday_quotes WHERE date=? "
                      "AND code IN (SELECT unnest(?)) AND pct_chg IS NOT NULL ORDER BY ts", (day, codes))
    for q in quotes.to_dict("records"):
        item = lookup[q["code"]]
        minute = q["ts"][11:16]
        if minute not in item["points"] and q["ts"][:10] == day:
            item["points"][minute] = round(float(q["pct_chg"]), 3)
            item["snapshots"].append(minute)
    return groups
