"""只使用截至观察日的收盘反馈和可追溯的涨停原因。"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from statistics import median

from qd.features.theme_taxonomy import UNCLASSIFIED, resolve, select_primary
from qd.strategies.base import FORBIDDEN_STAGES, _num, _text
from qd.utils.symbols import board_of, is_st_name


def load_ladders(db, start: str, end: str) -> dict[str, dict[str, list[dict]]]:
    """按日重新解析原始标签，避免沿用旧库伪主因。连板只用连续封板数。"""
    frame = db.query(
        "WITH sessions AS (SELECT date, row_number() OVER (ORDER BY date) AS session_no "
        "FROM trade_calendar) "
        "SELECT f.date, f.code, f.name, f.industry, f.boards, f.close, f.amount, s.session_no, "
        "f.seal_quality, f.is_one_word, r.reason_tags, r.reason_raw, r.source, "
        "r.fetched_at, r.first_seal_time, r.last_seal_time, r.open_count FROM stock_daily_features f "
        "JOIN stock_limit_reason r USING(date,code) LEFT JOIN sessions s ON s.date=f.date "
        "WHERE f.date BETWEEN ? AND ? AND f.is_zt AND NOT coalesce(f.is_st,false) "
        "AND r.confidence='exact' ORDER BY f.date, f.code", (start, end),
    )
    if frame.empty:
        return {}
    frame["date"] = frame.date.astype(str).str[:10]
    frame["reason_tags"] = frame.reason_tags.fillna("").where(
        ~frame.reason_tags.fillna("").isin(["", "[]"]), frame.reason_raw
    )
    frame = frame[~frame.name.map(is_st_name) & (frame.code.map(board_of) != "bj")]
    primary = select_primary(frame)[["date", "code", "primary_theme_name"]]
    days = {}
    for row in frame.merge(primary, on=["date", "code"]).to_dict("records"):
        name = row["primary_theme_name"]
        if name in ("", UNCLASSIFIED, "其他概念", _text(row["industry"])):
            continue
        fetched = _text(row["fetched_at"])[:10]
        if fetched > row["date"]:
            row["reason_timing"] = "次日或更晚入库"
        elif fetched == row["date"]:
            row["reason_timing"] = "当日入库"
        else:
            row["reason_timing"] = "入库时间待核实"
        row["boards"] = int(_num(row, "boards"))
        if row["boards"] > 0:
            days.setdefault(row["date"], {}).setdefault(name, []).append(row)
    return days


def rank_themes(today: dict, yesterday: dict, market_height: int, top_n: int | None = 2) -> list[dict]:
    lines = []
    for theme, members in today.items():
        boards = [r["boards"] for r in members]
        height, breadth = max(boards), len(boards)
        if breadth < 3 or height < 2:
            continue
        relay = sum(h >= 2 for h in boards)
        previous = len(yesterday.get(theme, []))
        # 单只独立高标不能代替板块梯队，宽度封顶防止泛题材占优。
        strength = (4 * min(height, 6) + 3 * min(relay, 4) + min(breadth, 8)
                    + 2 * len(set(boards)) + 4 * (previous >= 2) + 4 * (height >= market_height))
        lines.append(dict(theme=theme, height=height, breadth=breadth, relay=relay,
                          previous=previous, strength=strength, levels=sorted(set(boards), reverse=True)))
    return sorted(lines, key=lambda x: (-x["strength"], -x["height"], x["theme"]))[:top_n]


def cycle_at(markets: list[dict], ladders: dict, floor: float) -> dict:
    current, prior = markets[-1], markets[-6:-1]
    day = current["date"]
    height = int(_num(current, "max_board"))
    delta = height - int(_num(prior[-1], "max_board", height)) if prior else 0
    amount = _num(current, "total_amount")
    amounts = [_num(m, "total_amount") for m in prior if _num(m, "total_amount") > 0]
    ratio = amount / median(amounts) if amounts else 0.
    promotion = _num(current, "promotion_rate_all")
    baseline = median([_num(m, "promotion_rate_all") for m in prior]) if prior else .2
    feedback = _num(current, "prev_zt_avg_ret")
    loss = _num(current, "prev_zt_big_loss_ratio")
    seal = _num(current, "seal_rate")
    stage = _text(current.get("stage"))
    if stage in FORBIDDEN_STAGES:
        phase = stage
    elif loss >= .30 or (feedback < 0 and (delta <= -2 or promotion < .12 or seal < .55)):
        phase = "退潮"
    elif feedback <= 0 or loss >= .20 or delta <= -2 or seal < .55:
        phase = "分歧"
    elif stage == "高潮" or (height >= 6 and promotion >= .3 and seal >= .75):
        phase = "高潮"
    elif prior and _num(prior[-1], "prev_zt_avg_ret") <= 0 and promotion >= baseline:
        phase = "修复"
    elif height >= 3 and promotion >= max(.15, baseline * .9) and delta >= 0:
        phase = "发酵"
    else:
        phase = "试错"
    today = ladders.get(day, {})
    yesterday = ladders.get(prior[-1]["date"], {}) if prior else {}
    lines = rank_themes(today, yesterday, height)
    # 趋势共振仍须连板，低量只关闭趋势加分，不排除科技连板。
    trend = [x["theme"] for x in lines if x["breadth"] >= 5 and x["relay"] >= 2
             and x["height"] >= 3 and x["previous"] >= 2 and ratio >= 1.05
             and amount >= floor and phase == "发酵"]
    mode = ("量能缺失" if amount <= 0 else "缩量超短" if amount < floor
            else "趋势共振" if trend else "连板接力")
    return dict(date=day, phase=phase, mode=mode, amount=amount, volume_ratio=round(ratio, 3),
                height=height, height_change=delta, promotion=round(promotion, 4),
                feedback=round(feedback, 2), loss_rate=round(loss, 4), seal_rate=round(seal, 4),
                attributed=sum(map(len, today.values())), trend=trend, mainlines=lines,
                backfilled=sum(r["reason_timing"] == "次日或更晚入库" for group in today.values() for r in group))


def prior_leaders(dates: list[str], ladders: dict) -> dict:
    """同一题材曾居首的三板以上个股，记录最近一次高度及对应收盘。"""
    peaks = defaultdict(list)
    for i, day in enumerate(dates[:-1]):
        for theme, members in ladders.get(day, {}).items():
            height = max(r["boards"] for r in members)
            if height < 3 or len(members) < 2:
                continue
            for row in members:
                if row["boards"] == height:
                    peaks[(theme, row["code"])].append((i, height, _num(row, "close")))
    return peaks


def live_gate(db, now: datetime, cycle: dict, floor: float) -> dict | None:
    """仅用于盘中观察。线性折算成交额，午休不计入交易分钟。"""
    today = now.date().isoformat()
    frame = db.query(
        "SELECT * FROM intraday_market WHERE date=? AND ts<=? ORDER BY ts DESC LIMIT 1",
        (today, now.strftime("%Y-%m-%d %H:%M:%S")),
    )
    if frame.empty:
        return None
    row = frame.iloc[0]
    ts = datetime.fromisoformat(row["ts"])
    age = (now.replace(tzinfo=None) - ts).total_seconds()
    if not 0 <= age <= 600 or ts.date() != now.date():
        return None
    minute = ts.hour * 60 + ts.minute
    elapsed = min(120, max(0, minute - 570)) + min(120, max(0, minute - 780))
    amount = _num(row, "total_amount")
    estimate = round(amount * 240 / elapsed) if elapsed >= 30 and amount > 0 else None
    height = int(_num(row, "max_board"))
    themes = db.query(
        "SELECT theme_name,zt_count,max_board FROM intraday_theme "
        "WHERE date=? AND ts=? AND zt_count>=3 AND max_board>=2 "
        "ORDER BY max_board DESC,zt_count DESC,theme_name", (today, row["ts"]),
    )
    leader = ""
    locked = cycle.get("focus")
    for name in themes.theme_name:
        tag = resolve(name)
        if locked and tag["theme_name"] != locked["theme"]:
            continue
        if tag["known"] and not tag["is_event"] and tag["level"] == "L2":
            leader = tag["theme_name"]
            break
    stage = _text(row.get("stage_est"))
    if (stage in FORBIDDEN_STAGES or cycle["phase"] in FORBIDDEN_STAGES
            or (elapsed >= 30 and (height <= cycle["height"] - 2 or _num(row, "seal_rate") < .45))):
        action = "暂停接力"
    elif estimate is None:
        action = "等待量能确认"
    elif estimate < floor:
        action = "仅看超短"
    elif leader and leader in cycle["trend"] and height >= cycle["height"]:
        action = "趋势共振延续"
    else:
        action = "观察连板"
    return dict(ts=row["ts"], projected_amount=estimate, height=height, theme=leader,
                stage=stage, action=action)
