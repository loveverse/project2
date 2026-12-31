"""主线超短研究档案。收盘生成计划，次日竞价过滤。"""
from __future__ import annotations

from qd.features.anchor_relay import anchor_feedback
from qd.features.mainline_attack import focus_cycle
from qd.features.dragon_cycle import classify_continuation, cycle_wave, mark_rotations, wave_watch
from qd.strategies.profiles import ANCHOR_PROFILES, FOCUS_PROFILES, LEADER_PROFILES, SINGLE_CORE_PROFILES
from qd.features.leadership import damaged_front, leader_points, leadership, opening_anchor, wave_confirmation
from qd.features.ultra_cycle import cycle_at, load_ladders, prior_leaders
from qd.predict.auction_adjust import strong_range
from qd.predict.plan_rules import trigger_range
from qd.strategies.base import FORBIDDEN_STAGES, _flag, _num, _text, grade_of
from qd.utils.symbols import board_of, limit_percent

SETUPS = {
    "主线连板": ("dragon_capture", "高度核心", 1),
    "二波连板": ("second_wave", "回流核心", 2),
    "主线补涨": ("catch_up", "补涨前排", 3),
}


def _classify(row, line, peaks, day_idx, cycle, *, allow_reserve=False):
    boards, theme = row["boards"], line["theme"]
    # 当前连续板的第一天与旧高度之间至少隔一个交易日。连续冲高不算二波。
    for i, height, price in reversed(peaks.get((theme, row["code"]), [])):
        gap = day_idx - boards - i
        if 1 <= gap <= 10 and price > 0 and _num(row, "close") >= .95 * price:
            return "二波连板", f"同题材前高 {height} 板，间隔 {gap} 日后重新封板"
    if boards >= 2 and boards == line["height"]:
        return "主线连板", f"题材最高 {boards} 连板"
    seal = _text(row.get("first_seal_time"))
    if (allow_reserve and boards >= 2 and line["relay"] >= 2
            and "09:25" <= seal <= "10:30:00" and _num(row, "open_count", 99) <= 1):
        return "主线连板", f"主线内 {boards} 板换手前排，题材高度 {line['height']} 板"
    if (boards == 1 and line["height"] >= 3 and line["breadth"] >= 5 and line["relay"] >= 2
            and line["breadth"] >= line["previous"] and "09:25" <= seal <= "10:30:00"
            and _num(row, "open_count", 99) <= 1 and cycle["phase"] == "发酵"):
        return "主线补涨", f"高标带动，{seal} 首封"
    return "", ""


def _rank(ctx, cfg, settings, cycle, days, ladders, include_gem, cap, single):
    cycle_mode = cfg.get("strategy_profile") == "dragon_cycle"
    leader_mode = cfg.get("strategy_profile") in LEADER_PROFILES
    anchor_mode = cfg.get("strategy_profile") in ANCHOR_PROFILES
    focused = "focus" in cycle
    substitutes = focused and cfg.get("strategy_profile") not in SINGLE_CORE_PROFILES
    allow_reserve = cfg.get("strategy_profile") == "mainline_attack"
    excluded = []
    peaks = prior_leaders(days, ladders)
    result = []
    for line in cycle["mainlines"]:
        theme = line["theme"]
        if ctx.is_exit_only(theme):
            continue
        rotation = cycle.get("rotation", {})
        if rotation.get("state") == "切换确认" and theme == rotation["old"]:
            excluded.append(dict(code="", name=theme, theme=theme, reason="旧主线高度与宽度同步收缩"))
            continue
        members = ladders[ctx.date][theme]
        previous = ladders.get(days[-2], {}).get(theme, []) if len(days) >= 2 else []
        if anchor_mode:
            codes = {p["code"] for p in previous}
            quotes = {q["code"]: q for q in ctx.features[ctx.features.code.isin(codes)].to_dict("records")}
        damage = damaged_front(ctx.features, previous) if leader_mode else ""
        for row in members:
            code, ref = row["code"], _num(row, "close")
            if (ref <= 0 or _flag(row, "is_one_word") or _num(row, "amount") < settings["min_amount"]
                    or (not include_gem and board_of(code) in ("cy", "kc"))
                    or ctx.is_trade_forbidden(code, theme)):
                continue
            setup, detail = _classify(row, line, peaks, len(days) - 1, cycle, allow_reserve=allow_reserve)
            if not setup:
                continue
            strategy, role, priority = SETUPS[setup]
            if not cfg["strategies"][strategy]["enabled"]:
                continue
            evidence = {}
            if leader_mode:
                evidence, rejection = leadership(row, members, previous, setup, focused=allow_reserve)
                rejection = damage or rejection
                if not rejection and setup == "二波连板":
                    verify = cycle_wave if cycle_mode else wave_confirmation
                    prior, rejection = verify(ctx, row, theme, days, ladders, peaks)
                    evidence.update(prior)
                if rejection:
                    excluded.append(dict(code=code, name=_text(row["name"]), theme=theme, reason=rejection))
                    continue
            if cycle_mode and setup == "主线连板":
                classify_continuation(ctx, row, theme, days, ladders, evidence)
            reserve = focused and setup == "主线连板" and row["boards"] < line["height"]
            if reserve:
                evidence["pattern"] = "同线换手前排"
            anchor = anchor_feedback(row, previous, quotes) if anchor_mode else None
            seal = _text(row.get("first_seal_time"))
            breakdown = {
                "板块梯队": min(30, line["strength"]),
                "核心地位": [0, 30, 28, 16][priority],
                "封板质量": round(15 * _num(row, "seal_quality"), 1),
                "首封时间": 8 if "09:25" <= seal <= "10:30:00" else 0,
                "开板次数": max(0, 7 - 2 * int(_num(row, "open_count", 4))),
                "赚钱效应": 5 if cycle["feedback"] > 1 and cycle["loss_rate"] < .15 else 0,
                "趋势共振": 5 if theme in cycle["trend"] and priority < 3 else 0,
            }
            if leader_mode:
                # 从固定身份分划出十分给可观察的领涨证据，保持百分制。
                breakdown["核心地位"] -= 10
                breakdown.update(leader_points(row, members, evidence))
            score = round(sum(breakdown.values()), 1)
            if score < settings["min_score"]:
                if leader_mode:
                    excluded.append(dict(code=code, name=_text(row["name"]), theme=theme, reason="综合分数不足"))
                continue
            # 已进入二波连板时采用接力区间，回流首板仍沿用低开至小幅高开区间。
            relay_leg = evidence.get("pattern") == "二波接力"
            low, high = trigger_range(ref, "主线连板" if relay_leg else setup, limit_percent(code, False))
            # 二波按回流开盘区间，避免 -2%~3% 与强竞价 >=3% 只剩单点交集。
            mode = "open" if strategy == "second_wave" and not relay_leg else "auction"
            lower, upper, _ = strong_range(cfg, code)
            if mode == "open":
                lower = float(cfg.get("auction", {}).get("open_pct_min", -.01))
            confirmed = (anchor and anchor["state"] == "板块共振" and setup == "主线连板"
                         and line["relay"] >= 2 and line["breadth"] >= line["previous"]
                         and cycle["phase"] in ("发酵", "修复"))
            capped = (cfg.get("strategy_profile") == "anchor_divergence" and setup == "主线连板"
                      and anchor["state"] == "板块共振")
            attack = substitutes and setup == "主线连板"
            if confirmed or capped or attack:
                lower = 0.
            if capped:
                upper = min(upper, .03)
            low = max(low, round(ref * (1 + lower), 2))
            high = min(high, round(ref * (1 + upper), 2))
            if low > high:
                continue
            condition = "次日开盘回流" if mode == "open" else "次日强竞价确认"
            if attack:
                condition = "主线接力，竞价不低于昨收"
            elif capped:
                condition = "板块共振，限制追高"
            elif confirmed:
                condition = "板块共振，次日竞价不低于昨收"
            reasons = [f"{theme} {line['breadth']} 家涨停，{line['relay']} 家连板", detail,
                       f"{cycle['phase']} · {cycle['mode']}，昨涨停反馈 {cycle['feedback']:+.2f}%"]
            if evidence:
                role = evidence["pattern"]
                reasons.insert(0, f"{role} · {evidence['first']} 首封，之后同题材 {evidence['later_seals']} 股首封")
            pattern = evidence.get("pattern", setup)
            meta = dict(role=role, theme_tier="主线", theme_confidence="exact", setup=pattern,
                        setup_family=setup, identities=[role], boards=row["boards"], executable=True,
                        mainline_locked=focused or ctx.is_theme_in_mainline(theme),
                        size_mult=.5 if priority == 3 else 1.)
            if anchor:
                reasons.append(f"锚定{anchor['state']}，昨日同题材其余涨停股今日上涨 {anchor['rising']}/{anchor['sample']}")
            if confirmed or capped or attack:
                meta["auction_min"] = lower
            if cfg.get("strategy_profile") == "mainline_focus":
                peer = opening_anchor(members, code)
                if not peer:
                    excluded.append(dict(code=code, name=_text(row["name"]), theme=theme, reason="缺少独立竞价锚"))
                    continue
                meta["opening_anchor"] = peer
                condition += f"，锚 {peer} 须高开"
            result.append(dict(
                code=code, name=_text(row["name"]), theme=theme, role=role, primary_identity=role,
                setup=pattern, setup_family=setup, strategy=strategy, stage=ctx.stage, boards=row["boards"],
                theme_tier="主线", identity_labels=[role], anchor_relation="none", meta=meta,
                reason_timing=row["reason_timing"],
                amount=_num(row, "amount"), reason_tags=_text(row["reason_tags"]), source=_text(row["source"]),
                score=score, score_breakdown=breakdown, grade=grade_of(score), priority=priority,
                entry_mode=mode, ref_price=ref, trigger_low=low, trigger_high=high,
                stop_price=round(ref * .94, 2), target_price=round(ref * 1.12, 2), max_hold=3,
                position_cap=cap, single_cap=single, position_hint=min(single, cap) * meta["size_mult"],
                executable=True, reasons=reasons, risks=["竞价不通过或开盘超区间则放弃"],
                buy_condition=f"{condition}，开盘 {low:.2f}–{high:.2f} 元",
                first_seal_time=seal, leadership=evidence, anchor=anchor,
            ))
    result.sort(key=lambda c: (c["priority"], -c["score"], c["first_seal_time"] or "99", c["code"]))
    if substitutes:
        def order(item):
            if item["setup"] == "同线换手前排":
                return 3
            return 4 if item["strategy"] == "catch_up" else item["priority"]
        result.sort(key=lambda c: (order(c), -c["boards"], -c["score"], c["first_seal_time"], c["code"]))
        for index, item in enumerate(result, 1):
            item["priority"] = index
            item["buy_condition"] = ("首选" if index == 1 else f"递补 {index - 1}") + " · " + item["buy_condition"]
    elif leader_mode:
        chosen = {}
        for item in result:
            if item["theme"] in chosen:
                excluded.append(dict(code=item["code"], name=item["name"], theme=item["theme"],
                                     reason="同题材已有更优先的核心"))
            else:
                chosen[item["theme"]] = item
        result = list(chosen.values())
    # 补涨最多保留一只。
    return [c for c in result if c["strategy"] != "catch_up"] + [
        c for c in result if c["strategy"] == "catch_up"
    ][:1], excluded


def select_relay(db, ctx, cfg, settings, include_gem, top_n=None, weak=None):
    history = ctx.market_history
    markets = history[history.date < ctx.date].sort_values("date").tail(20).to_dict("records") if not history.empty else []
    markets.append({**ctx.market, "date": ctx.date})
    days = [m["date"] for m in markets]
    ladders = ctx.relay_ladders
    if ladders is None:
        ladders = load_ladders(db, days[0], ctx.date)
    floor = settings["turnover_floor"]
    cycle_mode = cfg.get("strategy_profile") == "dragon_cycle"
    # 十日窗口首日也需要前两次收盘，以保证点击回看时切换状态一致。
    window = 12 if cycle_mode else 10
    timeline = [cycle_at(markets[:i], ladders, floor) for i in range(max(1, len(days) - window + 1), len(days) + 1)]
    if cfg.get("strategy_profile") in FOCUS_PROFILES:
        for i, item in enumerate(timeline, len(markets) - len(timeline) + 1):
            focus_cycle(item, markets[:i], ladders, handover=cfg.get("strategy_profile") == "mainline_handover")
    if cycle_mode:
        mark_rotations(timeline, ladders)
        timeline = timeline[-10:]
    cycle = timeline[-1]
    cautious = bool(weak) or cycle["phase"] in ("分歧", "高潮", "试错", "修复")
    risk = cfg.get("risk", {})
    cap = min(risk.get("stage_position_cap", {}).get(ctx.stage, .2),
              settings["weak_position_cap"] if cautious else settings["position_cap"])
    single = min(cap, risk.get("max_single_position", .3), settings["single_cap"])
    limit = int(settings["weak_top_n"] if cautious else settings["top_n"])
    if "focus" in cycle:
        limit = 1 if cfg.get("strategy_profile") in SINGLE_CORE_PROFILES else int(settings["top_n"])
    if top_n is not None:
        limit = min(limit, max(0, int(top_n)))
    reason = ""
    if not cycle["attributed"]:
        reason = "缺少可用的来源涨停归因，跳过推断标签"
    elif cycle["phase"] in FORBIDDEN_STAGES or single <= 0 or cycle["amount"] <= 0:
        reason = f"{cycle['phase']} · {cycle['mode']}，暂停开仓"
    elif not cycle["mainlines"]:
        reason = "主线未确认，暂不参与轮动" if "focus" in cycle else "无至少 3 家涨停且有连板的题材"
    candidates, excluded = [], []
    if not reason:
        ranked, excluded = _rank(ctx, cfg, settings, cycle, days, ladders, include_gem, cap, single)
        candidates = ranked[:limit]
        if cfg.get("strategy_profile") in LEADER_PROFILES:
            excluded.extend(dict(code=c["code"], name=c["name"], theme=c["theme"], reason="候选名额受限")
                            for c in ranked[limit:])
    if not candidates and not reason:
        reason = "主线内无通过形态、评分和风控的候选"
    plan = dict(date=ctx.date, stage=ctx.stage, weak_market=cautious, top_n=limit,
                mainlines=cycle["mainlines"], cycle=cycle, timeline=timeline,
                position_cap=cap if candidates else 0., single_cap=single, include_gem_star=include_gem,
                block_reason=reason, excluded=excluded, candidates=candidates, summary=dict(count=len(candidates),
                buyable=len(candidates), unbuyable=0))
    if cycle_mode and ctx.relay_ladders is None:
        sessions = db.query("SELECT date FROM trade_calendar WHERE date BETWEEN ? AND ? ORDER BY date",
                            (days[0], days[-1]))
        plan["wave_watch"] = wave_watch(ctx, sessions.date.astype(str).tolist(), ladders, plan)
    return plan


def intraday_watch(db, now, plan: dict, settings: dict) -> dict | None:
    """在有效的次日计划中按快照重筛。收盘得分、历史成交不受影响。"""
    from qd.features.ultra_cycle import live_gate
    from qd.predict.plan_rules import next_trade_date

    live = live_gate(db, now, plan["cycle"], settings["turnover_floor"])
    if not live:
        return None
    live["watch"] = []
    if next_trade_date(db, plan["date"]) != now.date().isoformat():
        live["action"] = "无对应的前日计划"
        return live
    if live["action"] in ("暂停接力", "等待量能确认") or not live["theme"]:
        return live
    peers = {c["meta"]["opening_anchor"] for c in plan["candidates"] if c["meta"].get("opening_anchor")}
    premium = {}
    if peers:
        frame = db.query("SELECT code,auction_pct FROM auction_daily WHERE date=? AND quality='real' "
                         "AND code IN (SELECT unnest(?))", (now.date().isoformat(), sorted(peers)))
        premium = {q["code"]: _num(q, "auction_pct", None) for q in frame.to_dict("records")}
        live["opening_anchors"] = {code: premium.get(code) for code in sorted(peers)}
    for item in plan["candidates"]:
        anchor = item["meta"].get("opening_anchor")
        if anchor and (premium.get(anchor) or 0.) <= 0:
            continue
        if item["theme"] != live["theme"]:
            continue
        if item["strategy"] == "catch_up" and (live["action"] == "仅看超短" or live["stage"] == "分歧"):
            continue
        score = item["score"]
        if live["action"] != "趋势共振延续":
            score -= item["score_breakdown"]["趋势共振"]
        if score >= settings["min_score"]:
            live["watch"].append(dict(code=item["code"], name=item["name"], score=round(score, 1)))
    return live
