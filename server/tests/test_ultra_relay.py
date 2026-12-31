"""超短研究的公开接口回归。"""
import pandas as pd

from qd.config import load_config
from qd.predict.daily_selection import select_daily_top
from qd.strategies.profiles import apply_strategy_profile
from qd.features.reason_infer import infer_reason_rows
from qd.features.theme_taxonomy import load_taxonomy, select_primary


def test_reason_filters_attributes_industry_and_future_memberships():
    codes = ["600001", "600002"]
    day = "2026-01-06"
    rows = pd.DataFrame([
        dict(date=day, code=c, is_zt=True, industry="C39计算机", theme="昨日高振幅")
        for c in codes
    ])
    membership = pd.DataFrame([
        dict(code=c, theme_name=theme, as_of=as_of)
        for c in codes for theme, as_of in [
            ("连续亏损", day), ("光模块", "2026-01-07"), ("机器人", day)
        ]
    ])
    result = infer_reason_rows(rows, membership, load_taxonomy())
    assert result.primary_theme_name.tolist() == ["机器人", "机器人"]
    assert result.reason_raw.tolist() == ["C39计算机+机器人"] * 2
    assert result.confidence.eq("low").all()
    raw = rows.assign(reason_tags="昨日高振幅+连续亏损+机器人")
    assert select_primary(raw).primary_theme_name.eq("机器人").all()


def _seed_relay(db):
    days = [f"2026-01-{i:02d}" for i in range(5, 10)]
    market = pd.DataFrame([
        dict(date=d, stage="发酵", total_amount=v, max_board=h, promotion_rate_all=.24,
             prev_zt_avg_ret=feedback, prev_zt_big_loss_ratio=.05, seal_rate=.8, zt_count=7)
        for d, v, h, feedback in zip(days, [1e12, 1e12, .99e12, 1.3e12, 1.4e12],
                                     [3, 3, 4, 5, 2], [2, 2, 2, 2, -2])
    ])
    db.upsert("market_daily", market, list(market))
    db.upsert("trade_calendar", market[["date"]], ["date"])
    bars, reasons = [], []
    for i, d in enumerate(days):
        for n, height in enumerate([[1,3,1,1,1,1,1], [2,0,1,1,1,1,1],
                                    [4,1,2,1,1,6,7], [5,2,3,1,1,6,7], [2,1,1,1,1,1,1]][i]):
            code = f"60000{n}"
            bars.append(dict(date=d, code=code, name=code, is_zt=height>0, is_st=False,
                             close=10., boards=height, amount=4e8, seal_quality=.9, is_one_word=False))
            if height:
                label = "昨日高振幅+半导体" if n != 5 else "机器人"
                reasons.append(dict(date=d, code=code, reason_tags=label, primary_theme_name="昨日高振幅",
                                    confidence="exact" if n != 6 else "low", first_seal_time=f"09:3{n}:00",
                                    open_count=0, boards=9))
    for table, rows in [("stock_daily_features", bars), ("stock_limit_reason", reasons)]:
        db.upsert(table, pd.DataFrame(rows), list(rows[0]))
    return days


def test_relay_uses_same_theme_ladder_and_closed_day_only(tmp_db):
    days = _seed_relay(tmp_db)
    cfg = apply_strategy_profile(load_config(), "ultra_relay")
    low, trend, retreat = [select_daily_top(tmp_db, cfg, day) for day in days[-3:]]
    assert low["cycle"]["mode"] == "缩量超短"
    assert low["mainlines"][0]["theme"] == "半导体"
    assert low["mainlines"][0]["height"] == 4
    assert [c["code"] for c in low["candidates"]] == ["600000", "600001", "600003"]
    assert [c["setup"] for c in low["candidates"]] == ["主线连板", "二波连板", "主线补涨"]
    assert trend["cycle"]["mode"] == "趋势共振"
    assert trend["candidates"][0]["boards"] == 5
    assert retreat["cycle"]["phase"] == "退潮" and not retreat["candidates"]
    cfg["strategies"]["second_wave"]["enabled"] = False
    assert "600001" not in [c["code"] for c in select_daily_top(tmp_db, cfg, days[2])["candidates"]]


def test_research_plan_live_gate_never_changes_historical_plan(tmp_db, monkeypatch):
    from datetime import datetime
    from qd.api import routes_plan

    day = _seed_relay(tmp_db)[-2]
    monkeypatch.setattr(routes_plan, "get_database", lambda: tmp_db)
    monkeypatch.setattr(routes_plan, "now_cn", lambda: datetime(2026, 1, 12, 11, 30))
    live = pd.DataFrame([dict(date="2026-01-12", ts="2026-01-12 11:30:00",
                              total_amount=4e11, max_board=2, stage_est="分歧", seal_rate=.6)])
    tmp_db.upsert("intraday_market", live, list(live))
    assert routes_plan.relay_plan(day, False)["live"] is None
    preview = routes_plan.relay_plan(None, False)
    assert preview["live"]["projected_amount"] == 8e11
    assert preview["live"]["action"] == "暂停接力"
    assert preview["cycle"]["date"] == "2026-01-09"
    monkeypatch.setattr(routes_plan, "now_cn", lambda: datetime(2026, 1, 12, 14, 30))
    assert routes_plan.relay_plan(None, False)["live"] is None


def test_second_wave_trigger_accepts_moderate_reopen(tmp_db):
    from qd.predict.auction_adjust import proxy_decision
    days = _seed_relay(tmp_db)
    cfg = apply_strategy_profile(load_config(), "ultra_relay")
    picks = select_daily_top(tmp_db, cfg, days[2])["candidates"]
    wave = next(c for c in picks if c["setup"] == "二波连板")
    assert wave["trigger_low"] <= 10.1 <= wave["trigger_high"]
    assert proxy_decision(10.1, 10., cfg, wave["code"], entry_mode=wave["entry_mode"])["action"] == "direct_buy"
    assert picks[0]["trigger_low"] >= 10.3


def test_relay_replay_reports_skips_and_no_inferred_signals(tmp_db):
    from qd.backtest.engine import run_backtest
    days = _seed_relay(tmp_db)
    tmp_db.execute("UPDATE stock_limit_reason SET confidence='low' WHERE date=?", (days[0],))
    cfg = apply_strategy_profile(load_config(), "ultra_relay")
    metrics = run_backtest(tmp_db, cfg, days[0], days[-1], write=False)["metrics"]
    assert metrics["relay_days"]["no_attribution"] == 1
    assert sum(metrics["relay_days"].values()) == len(days)
    assert metrics["relay_signals"]["主线连板"] > 0
    assert metrics["relay_signals"]["二波连板"] == 0


def test_live_turnover_downgrade_drops_trend_points_and_laggards(tmp_db, monkeypatch):
    from datetime import datetime
    from qd.api import routes_plan
    days = _seed_relay(tmp_db)
    tmp_db.execute("DELETE FROM market_daily WHERE date=?", (days[-1],))
    monkeypatch.setattr(routes_plan, "get_database", lambda: tmp_db)
    monkeypatch.setattr(routes_plan, "now_cn", lambda: datetime(2026, 1, 9, 11, 30))
    quote = dict(date=days[-1], ts=days[-1] + " 11:30:00")
    live = pd.DataFrame([dict(**quote, total_amount=4e11, max_board=5, stage_est="升温", seal_rate=.7)])
    themes = pd.DataFrame([dict(**quote, theme_code="test", theme_name="半导体", zt_count=6, max_board=5)])
    tmp_db.upsert("intraday_market", live, list(live))
    tmp_db.upsert("intraday_theme", themes, list(themes))
    plan = routes_plan.relay_plan()
    assert plan["live"]["action"] == "仅看超短"
    assert plan["live"]["watch"][0]["score"] == plan["candidates"][0]["score"] - 5
    assert {w["code"] for w in plan["live"]["watch"]} == {"600000", "600001"}
    tmp_db.execute("UPDATE intraday_market SET max_board=2")
    assert routes_plan.relay_plan()["live"]["watch"] == []


def test_leader_elects_one_early_core_at_same_height(tmp_db):
    day = _seed_relay(tmp_db)[2]
    tmp_db.execute("UPDATE stock_daily_features SET boards=4 WHERE date=? AND code='600002'", (day,))
    tmp_db.execute("UPDATE stock_limit_reason SET first_seal_time='14:00:00' WHERE date=? AND code='600002'", (day,))
    cfg = apply_strategy_profile(load_config(), "dragon_leader")
    plan = select_daily_top(tmp_db, cfg, day)
    assert [c["code"] for c in plan["candidates"]] == ["600000"]
    leader = plan["candidates"][0]["leadership"]
    assert leader["later_seals"] == 4 and leader["tied"] == 2
    assert leader["pattern"] == "同身位胜出"
    assert any(x["code"] == "600002" and "同身位" in x["reason"] for x in plan["excluded"])
    assert len(select_daily_top(tmp_db, apply_strategy_profile(cfg, "ultra_relay"), day)["candidates"]) == 3


def test_leader_requires_a_clean_breakout_or_confirmed_reversal(tmp_db):
    days = _seed_relay(tmp_db)
    cfg = apply_strategy_profile(load_config(), "dragon_leader")
    day, previous = days[3], days[2]
    tmp_db.execute("UPDATE stock_limit_reason SET open_count=4, last_seal_time='14:35:00' WHERE date=? AND code='600000'", (previous,))
    pick = select_daily_top(tmp_db, cfg, day)["candidates"][0]
    assert pick["leadership"]["pattern"] == "弱转强"
    tmp_db.execute("UPDATE stock_limit_reason SET open_count=5, last_seal_time='14:55:00' WHERE date=? AND code='600000'", (day,))
    plan = select_daily_top(tmp_db, cfg, day)
    assert "600000" not in [x["code"] for x in plan["candidates"]]
    assert any("尾盘" in x["reason"] for x in plan["excluded"])
    tmp_db.execute("UPDATE stock_limit_reason SET open_count=2, last_seal_time='10:15:00' WHERE date=? AND code='600000'", (day,))
    assert select_daily_top(tmp_db, cfg, day)["candidates"][0]["leadership"]["pattern"] == "分歧回封"


def test_two_board_leader_needs_early_clean_seal_and_support(tmp_db):
    day = _seed_relay(tmp_db)[1]
    cfg = apply_strategy_profile(load_config(), "dragon_leader")
    first = select_daily_top(tmp_db, cfg, day)["candidates"][0]
    assert first["setup"] == "二板领涨"
    tmp_db.execute("UPDATE stock_limit_reason SET open_count=2, last_seal_time='10:20:00' WHERE date=? AND code='600000'", (day,))
    assert not select_daily_top(tmp_db, cfg, day)["candidates"]
    tmp_db.execute("UPDATE stock_limit_reason SET open_count=0, first_seal_time='09:32:55' WHERE date=? AND code='600000'", (day,))
    assert not select_daily_top(tmp_db, cfg, day)["candidates"]


def test_leader_wave_requires_actual_break_and_previous_front(tmp_db):
    days = _seed_relay(tmp_db)
    cfg = apply_strategy_profile(load_config(), "dragon_leader")
    cfg["strategies"]["dragon_capture"]["enabled"] = False
    plan = select_daily_top(tmp_db, cfg, days[2])
    assert plan["candidates"][0]["setup"] == "龙头二波"
    tmp_db.execute("UPDATE stock_daily_features SET is_zt=true, boards=4 WHERE date=? AND code='600001'", (days[1],))
    assert not any(c["setup_family"] == "二波连板" for c in select_daily_top(tmp_db, cfg, days[2])["candidates"])
    tmp_db.execute("UPDATE stock_daily_features SET is_zt=false, boards=0 WHERE date=? AND code='600001'", (days[1],))
    tmp_db.execute("UPDATE stock_limit_reason SET first_seal_time='14:30:00' WHERE date=? AND code='600001'", (days[0],))
    plan = select_daily_top(tmp_db, cfg, days[2])
    assert not any(c["setup_family"] == "二波连板" for c in plan["candidates"])


def test_failed_old_leader_blocks_successors_and_chasing(tmp_db):
    days = _seed_relay(tmp_db)
    cfg = apply_strategy_profile(load_config(), "dragon_leader")
    day = days[1]
    tmp_db.execute("UPDATE stock_daily_features SET pct_chg=-9.99, is_dt=true WHERE code='600001' AND date=?", (day,))
    plan = select_daily_top(tmp_db, cfg, day)
    assert not plan["candidates"]
    assert "昨日高标" in plan["excluded"][0]["reason"]
    tmp_db.execute("UPDATE stock_daily_features SET pct_chg=1.0, is_dt=false WHERE code='600001' AND date=?", (day,))
    assert select_daily_top(tmp_db, cfg, day)["candidates"][0]["code"] == "600000"


def test_leader_score_reflects_liquidity_and_catchup_requires_anchor(tmp_db):
    days = _seed_relay(tmp_db)
    day = days[2]
    cfg = apply_strategy_profile(load_config(), "dragon_leader")
    tmp_db.execute("UPDATE stock_daily_features SET amount=8e8 WHERE date=? AND code='600000'", (day,))
    core = select_daily_top(tmp_db, cfg, day)["candidates"][0]
    assert core["score_breakdown"]["题材成交额排名"] == 5
    assert core["score_breakdown"]["后续首封占比"] == 5
    assert sum(core["score_breakdown"].values()) == core["score"]
    cfg["strategies"]["dragon_capture"]["enabled"] = False
    cfg["strategies"]["second_wave"]["enabled"] = False
    assert not select_daily_top(tmp_db, cfg, day)["candidates"]
    tmp_db.execute("UPDATE stock_daily_features SET is_one_word=true WHERE date=? AND code='600000'", (day,))
    catchup = select_daily_top(tmp_db, cfg, day)["candidates"][0]
    assert catchup["setup_family"] == "主线补涨" and catchup["code"] == "600003"


def test_research_route_switches_leader_without_changing_default_or_history(tmp_db, monkeypatch):
    from qd.api import routes_plan
    days = _seed_relay(tmp_db)
    monkeypatch.setattr(routes_plan, "get_database", lambda: tmp_db)
    baseline = routes_plan.relay_plan(days[2])
    assert len(baseline["candidates"]) == 3
    plan = routes_plan.relay_plan(days[2], profile="dragon_leader")
    assert len(plan["candidates"]) == 1
    assert plan["profile"] == "dragon_leader"
    tmp_db.execute("UPDATE stock_limit_reason SET last_seal_time='14:58:00' WHERE date>?", (days[2],))
    again = routes_plan.relay_plan(days[2], profile="dragon_leader")
    assert plan == again
    assert routes_plan.relay_plan(days[2]) == baseline


def test_leader_backtest_keeps_pattern_and_family_at_next_open(tmp_db):
    from qd.backtest.engine import run_backtest
    days = _seed_relay(tmp_db)
    tmp_db.execute("UPDATE stock_daily_features SET preclose=10, open=10, high=10.5, low=9.9")
    tmp_db.execute("UPDATE stock_daily_features SET open=10.4 WHERE date=? AND code='600000'", (days[2],))
    result = run_backtest(tmp_db, load_config(), days[0], days[-1], strategy_profile="dragon_leader",
                          write=False, adaptive=False)
    trade, = result["trades"]
    assert trade["buy_date"] == days[2] and trade["sell_date"] > days[2]
    assert trade["setup"] == "二板领涨" and trade["setup_family"] == "主线连板"
    assert result["metrics"]["setup_split"]["二板领涨"]["trades"] == 1
    assert result["metrics"]["relay_signals"]["主线连板"] >= 1
    assert result["metrics"]["leader_exclusions"]["补涨缺少先封的一字高标"] > 0


def test_backfilled_reason_is_disclosed_without_changing_the_pick(tmp_db):
    from qd.backtest.engine import run_backtest
    days = _seed_relay(tmp_db)
    cfg = apply_strategy_profile(load_config(), "dragon_leader")
    day = days[1]
    tmp_db.execute("UPDATE stock_limit_reason SET fetched_at=date || ' 16:30:00'")
    tmp_db.execute("UPDATE stock_limit_reason SET fetched_at='2026-01-12 08:00:00' WHERE date=? AND code='600000'", (day,))
    plan = select_daily_top(tmp_db, cfg, day)
    assert plan["cycle"]["backfilled"] == 1
    assert plan["candidates"][0]["reason_timing"] == "次日或更晚入库"
    result = run_backtest(tmp_db, cfg, days[0], days[-1], write=False)
    assert result["metrics"]["relay_backfill_days"] == 1


def test_cycle_first_disagreement_needs_complete_unopened_run_and_volume(tmp_db):
    days = _seed_relay(tmp_db)
    cfg = apply_strategy_profile(load_config(), "dragon_cycle")
    tmp_db.execute("UPDATE stock_daily_features SET boards=3, amount=6e8 WHERE code='600000' AND date=?", (days[2],))
    tmp_db.execute("UPDATE stock_limit_reason SET open_count=2,last_seal_time='10:03:01' WHERE code='600000' AND date=?", (days[2],))
    pick = select_daily_top(tmp_db, cfg, days[2])["candidates"][0]
    assert pick["setup"] == "首次分歧回封"
    assert pick["leadership"]["amount_ratio"] == 1.5
    tmp_db.execute("UPDATE stock_limit_reason SET open_count=1 WHERE code='600000' AND date=?", (days[1],))
    assert select_daily_top(tmp_db, cfg, days[2])["candidates"][0]["setup"] == "分歧回封"


def test_cycle_promotion_requires_proven_failure_of_previous_peer(tmp_db):
    days = _seed_relay(tmp_db)
    cfg = apply_strategy_profile(load_config(), "dragon_cycle")
    tmp_db.execute("UPDATE stock_daily_features SET boards=4 WHERE code='600002' AND date=?", (days[2],))
    tmp_db.execute("UPDATE stock_daily_features SET is_zt=false,boards=0 WHERE code='600002' AND date=?", (days[3],))
    pick = select_daily_top(tmp_db, cfg, days[3])["candidates"][0]
    assert pick["setup"] == "卡位晋级"
    assert pick["leadership"]["failed_peers"] == ["600002"]
    tmp_db.execute("UPDATE stock_daily_features SET is_zt=true,boards=5 WHERE code='600002' AND date=?", (days[3],))
    tmp_db.execute("UPDATE stock_limit_reason SET reason_tags='机器人' WHERE code='600002' AND date=?", (days[3],))
    assert select_daily_top(tmp_db, cfg, days[3])["candidates"][0]["setup"] != "卡位晋级"


def test_cycle_distinguishes_reclaim_start_and_second_leg(tmp_db):
    days = _seed_relay(tmp_db)
    cfg = apply_strategy_profile(load_config(), "dragon_cycle")
    cfg["strategies"]["dragon_capture"]["enabled"] = False
    tmp_db.execute("UPDATE stock_daily_features SET open=9.8, close=9.4 WHERE code='600001' AND date=?", (days[1],))
    wave = select_daily_top(tmp_db, cfg, days[2])["candidates"][0]
    assert wave["setup"] == "断板反包" and wave["entry_mode"] == "open"
    leg = select_daily_top(tmp_db, cfg, days[3])["candidates"][0]
    assert leg["setup"] == "二波接力" and leg["entry_mode"] == "auction"
    assert leg["trigger_low"] == 10.3 and leg["trigger_high"] == 10.7
    tmp_db.execute("UPDATE stock_daily_features SET open=10.3 WHERE code='600001' AND date=?", (days[1],))
    assert not select_daily_top(tmp_db, cfg, days[2])["candidates"]
    tmp_db.execute("UPDATE stock_daily_features SET boards=0,is_zt=false,close=9.3 WHERE code='600001' AND date=?", (days[2],))
    tmp_db.execute("UPDATE stock_daily_features SET boards=1 WHERE code='600001' AND date=?", (days[3],))
    assert select_daily_top(tmp_db, cfg, days[3])["candidates"][0]["setup"] == "二波启动"
    tmp_db.execute("DELETE FROM market_daily WHERE date=?", (days[2],))
    assert not select_daily_top(tmp_db, cfg, days[3])["candidates"]


def test_cycle_wave_checks_earlier_lead_in_same_run_not_just_last_board(tmp_db):
    days = _seed_relay(tmp_db)
    cfg = apply_strategy_profile(load_config(), "dragon_cycle")
    cfg["strategies"]["dragon_capture"]["enabled"] = False
    for d, b in zip(days, [2, 3, 0, 1, 2]):
        tmp_db.execute("UPDATE stock_daily_features SET boards=?,is_zt=? WHERE code='600001' AND date=?", (b, b>0, d))
    tmp_db.execute("UPDATE stock_limit_reason SET first_seal_time='09:32:30' WHERE date=? AND code='600000'", (days[0],))
    tmp_db.execute("INSERT INTO stock_limit_reason (date,code,reason_tags,confidence,first_seal_time,open_count) VALUES (?, '600001','半导体','exact','14:40:00',0)", (days[1],))
    tmp_db.execute("UPDATE stock_daily_features SET open=9.8,close=9.6 WHERE code='600001' AND date=?", (days[2],))
    wave = select_daily_top(tmp_db, cfg, days[3])["candidates"][0]
    assert wave["leadership"]["lead_day"] == days[0]
    assert wave["leadership"]["peak_day"] == days[1]
    tmp_db.execute("UPDATE stock_limit_reason SET reason_tags='机器人' WHERE date=? AND code='600001'", (days[0],))
    assert not select_daily_top(tmp_db, cfg, days[3])["candidates"]


def test_cycle_rotation_requires_old_leader_contraction_and_new_ladder(tmp_db):
    days = _seed_relay(tmp_db)
    cfg = apply_strategy_profile(load_config(), "dragon_cycle")
    for i, day in enumerate(days[:3]):
        for n, h in enumerate([[1,1,0,0,0],[2,1,0,0,0],[3,2,1,1,1]][i]):
            if not h:
                continue
            code = f"60100{n}"
            tmp_db.execute("INSERT INTO stock_daily_features (date,code,name,is_zt,boards,close,amount,seal_quality) VALUES (?,?,?,true,?,10,4e8,.9)", (day,code,code,h))
            tmp_db.execute("INSERT INTO stock_limit_reason (date,code,reason_tags,confidence,first_seal_time,open_count) VALUES (?,?, '光模块','exact',?,0)", (day,code,f"09:3{n}:00"))
    tmp_db.execute("UPDATE stock_daily_features SET boards=3 WHERE date=? AND code='600000'", (days[1],))
    tmp_db.execute("UPDATE stock_daily_features SET is_zt=false WHERE date=? AND code IN ('600003','600004')", (days[2],))
    tmp_db.execute("UPDATE stock_daily_features SET boards=2 WHERE date=? AND code='600000'", (days[2],))
    plan = select_daily_top(tmp_db,cfg,days[2])
    assert plan["cycle"]["rotation"] == {"state":"切换确认","old":"半导体","new":"光模块"}
    assert {x["theme"] for x in plan["candidates"]} == {"光模块"}
    assert any(x["reason"] == "旧主线高度与宽度同步收缩" for x in plan["excluded"])
    tmp_db.execute("UPDATE stock_daily_features SET boards=2 WHERE date=? AND code='600000'", (days[1],))
    assert select_daily_top(tmp_db,cfg,days[2])["cycle"]["rotation"]["state"] == "轮动观察"


def test_relay_execution_reconciles_every_candidate_and_cycle_stats(tmp_db):
    from qd.backtest.engine import run_backtest
    days = _seed_relay(tmp_db)
    tmp_db.execute("UPDATE stock_daily_features SET open=10, preclose=10, high=10.6, low=9.9")
    tmp_db.execute("UPDATE stock_daily_features SET open=10.4 WHERE date=? AND code='600000'", (days[3],))
    metrics = run_backtest(tmp_db, load_config(), days[0], days[-1], strategy_profile="dragon_cycle",
                           write=False, adaptive=False)["metrics"]
    results = metrics["relay_execution"]
    assert results["主线连板"]["低于触发区间"] == 2  # 前两天各有一只，次日均平开
    assert results["主线连板"]["成交"] == 1
    assert results["主线连板"]["期末不再开仓"] == 1
    assert metrics["relay_rotation_split"]["主线延续"]["trades"] == 1
    assert {k:sum(v.values()) for k,v in results.items()} == metrics["relay_signals"]


def test_cycle_watch_tracks_break_without_creating_a_trade(tmp_db):
    days = _seed_relay(tmp_db)
    cfg = apply_strategy_profile(load_config(), "dragon_cycle")
    tmp_db.execute("UPDATE stock_daily_features SET open=9.8,close=9.4 WHERE code='600001' AND date=?", (days[1],))
    plan = select_daily_top(tmp_db, cfg, days[1])
    watch, = plan["wave_watch"]
    assert watch["state"] == "断板观察" and watch["gap"] == 1
    assert watch["change"] == -.06 and watch["peak_day"] == days[0]
    assert watch["code"] == "600001" and all(c["code"] != watch["code"] for c in plan["candidates"])
    returned, = select_daily_top(tmp_db, cfg, days[2])["wave_watch"]
    assert returned["state"] == "回流未入选" and returned["reason"] == "同题材已有更优先的核心"
    tmp_db.execute("UPDATE stock_limit_reason SET reason_tags='机器人' WHERE code='600001' AND date=?", (days[2],))
    assert select_daily_top(tmp_db, cfg, days[1])["wave_watch"] == [watch]
    assert not select_daily_top(tmp_db, cfg, days[2])["wave_watch"]


def test_rotation_on_first_visible_day_matches_historical_plan(tmp_db):
    days = _seed_relay(tmp_db)
    cfg = apply_strategy_profile(load_config(), "dragon_cycle")
    expected = select_daily_top(tmp_db, cfg, days[1])["cycle"]["rotation"]
    assert expected["state"] == "主线延续"
    for n in range(12, 18):
        day = f"2026-01-{n}"
        tmp_db.execute("INSERT INTO trade_calendar (date) VALUES (?)", (day,))
        tmp_db.execute("INSERT INTO market_daily (date, stage, total_amount) VALUES (?, '发酵', 1e12)", (day,))
    timeline = select_daily_top(tmp_db, cfg, day)["timeline"]
    assert len(timeline) == 10 and timeline[0]["date"] == days[1]
    assert timeline[0]["rotation"] == expected


def test_wave_watch_retains_original_peak_after_second_leg_reaches_four_boards(tmp_db):
    days = _seed_relay(tmp_db)
    cfg = apply_strategy_profile(load_config(), "dragon_cycle")
    tmp_db.execute("UPDATE stock_daily_features SET open=9.8,close=9.4 WHERE code='600001' AND date=?", (days[1],))
    tmp_db.execute("UPDATE stock_daily_features SET boards=3 WHERE code='600001' AND date=?", (days[4],))
    day = "2026-01-12"
    tmp_db.execute("INSERT INTO trade_calendar (date) VALUES (?)", (day,))
    tmp_db.execute("INSERT INTO market_daily (date,stage,total_amount) VALUES (?, '发酵',1e12)", (day,))
    tmp_db.execute("INSERT INTO stock_daily_features SELECT * REPLACE (? AS date, 4 AS boards) FROM stock_daily_features WHERE date=? AND code='600001'", (day,days[4]))
    tmp_db.execute("INSERT INTO stock_limit_reason SELECT * REPLACE (? AS date) FROM stock_limit_reason WHERE date=? AND code='600001'", (day,days[4]))
    watch, = select_daily_top(tmp_db, cfg, day)["wave_watch"]
    assert watch["peak_day"] == days[0] and watch["gap"] == 1
    assert watch["reason"] == "原题材未进入主线"


def test_anchor_relay_uses_previous_peers_and_keeps_self_out_of_confirmation(tmp_db):
    days = _seed_relay(tmp_db)
    cfg = apply_strategy_profile(load_config(), "anchor_relay")
    tmp_db.execute("UPDATE stock_daily_features SET pct_chg=4, preclose=9.6 WHERE date=?", (days[2],))
    tmp_db.execute("UPDATE stock_daily_features SET amount=9e8 WHERE date=? AND code='600003'", (days[1],))
    pick = select_daily_top(tmp_db, cfg, days[2])["candidates"][0]
    assert pick["code"] == "600000"
    assert pick["anchor"]["state"] == "板块共振"
    assert pick["anchor"]["capacity"] == "600003" and pick["anchor"]["sample"] == 3
    assert pick["trigger_low"] == 10 and pick["trigger_high"] == 10.7
    tmp_db.execute("UPDATE stock_daily_features SET pct_chg=-2 WHERE code<>'600000' AND date=?", (days[2],))
    isolated = select_daily_top(tmp_db, cfg, days[2])["candidates"][0]
    assert isolated["anchor"]["state"] == "独强" and isolated["trigger_low"] == 10.3
    tmp_db.execute("DELETE FROM stock_daily_features WHERE code='600003' AND date=?", (days[2],))
    assert select_daily_top(tmp_db, cfg, days[2])["candidates"][0]["anchor"]["state"] == "样本不足"


def test_anchor_confirmed_uses_plan_range_at_next_open_only(tmp_db):
    from qd.backtest.engine import run_backtest
    days = _seed_relay(tmp_db)
    tmp_db.execute("UPDATE stock_daily_features SET open=10,preclose=10,low=9.9,high=10.5,pct_chg=4")
    tmp_db.execute("UPDATE stock_daily_features SET open=10.1 WHERE date=? AND code='600000'", (days[3],))
    result = run_backtest(tmp_db, load_config(), days[0], days[-1], strategy_profile="anchor_relay", write=False)
    trade, = result["trades"]
    assert trade["buy_date"] == days[3] and trade["sell_date"] == days[4]
    assert result["metrics"]["relay_anchor_split"]["板块共振"]["trades"] == 1
    assert trade["buy_price"] > 10.1
    tmp_db.execute("UPDATE stock_daily_features SET pct_chg=-3 WHERE date=? AND code<>'600000'", (days[2],))
    assert not run_backtest(tmp_db, load_config(), days[0], days[-1], strategy_profile="anchor_relay", write=False)["trades"]


def test_anchor_panel_freezes_prior_close_and_aligns_minute_and_quotes(tmp_db, monkeypatch):
    from qd.api import routes_plan
    days = _seed_relay(tmp_db)
    monkeypatch.setattr(routes_plan, "get_database", lambda: tmp_db)
    tmp_db.execute("UPDATE stock_daily_features SET preclose=10 WHERE date=?", (days[2],))
    tmp_db.execute("UPDATE stock_daily_features SET amount=8e8 WHERE code='600002' AND date=?", (days[1],))
    tmp_db.execute("INSERT INTO stock_minute_bars (code,ts,period,close) VALUES ('600000',?,1,10.5),('600000',?,1,10.8)", (days[2]+" 09:31:00",days[3]+" 09:31:00"))
    tmp_db.execute("INSERT INTO intraday_quotes (date,ts,code,price,pct_chg) VALUES (?,?, '600002',10.2,2)", (days[2], days[2]+" 09:31:00"))
    panel = routes_plan.anchor_panel(days[2])
    assert panel["reference"] == days[1]
    line = panel["groups"][0]
    assert line["theme"] == "半导体"
    members = {x["code"]: x for x in line["members"]}
    assert set(members) == {"600000","600002","600003","600004"}
    assert members["600000"]["points"] == {"09:31": 5.0}
    assert members["600002"]["points"] == {"09:31": 2.0}
    assert members["600003"]["points"] == {}
    assert "高度" in members["600000"]["roles"] and "成交额" in members["600002"]["roles"]
    tmp_db.execute("DELETE FROM stock_limit_reason WHERE date>=?", (days[2],))
    assert routes_plan.anchor_panel(days[2]) == panel


def test_anchor_divergence_caps_consensus_chasing_without_changing_other_profiles(tmp_db):
    days = _seed_relay(tmp_db)
    tmp_db.execute("UPDATE stock_daily_features SET pct_chg=4, preclose=9.6 WHERE date=?", (days[2],))
    cfg = apply_strategy_profile(load_config(), "anchor_divergence")
    pick = select_daily_top(tmp_db, cfg, days[2])["candidates"][0]
    assert pick["trigger_low"] == 10 and pick["trigger_high"] == 10.3
    assert "限制追高" in pick["buy_condition"]
    baseline = apply_strategy_profile(load_config(), "anchor_relay")
    assert select_daily_top(tmp_db, baseline, days[2])["candidates"][0]["trigger_high"] == 10.7
    tmp_db.execute("UPDATE stock_daily_features SET pct_chg=-2 WHERE code<>'600000' AND date=?", (days[2],))
    pick = select_daily_top(tmp_db, cfg, days[2])["candidates"][0]
    assert pick["trigger_low"] == 10.3 and pick["trigger_high"] == 10.7


def test_relay_report_records_simulation_risk_and_lot_constraints(tmp_db):
    from qd.backtest.engine import run_backtest
    days = _seed_relay(tmp_db)
    cfg = apply_strategy_profile(load_config(), "anchor_relay")
    cfg["backtest"]["risk_override"]["risk_per_trade"] = .01
    metrics = run_backtest(tmp_db, cfg, days[0], days[-1], write=False)["metrics"]
    assert metrics["risk_per_trade"] == .01
    assert metrics["slippage_bps"] == 10
    assert load_config()["backtest"]["risk_override"]["risk_per_trade"] == .005


def test_mainline_attack_keeps_intact_theme_and_refuses_rotation_fallback(tmp_db):
    days = _seed_relay(tmp_db)
    cfg = apply_strategy_profile(load_config(), "mainline_attack")
    for n,h in enumerate([6,5,3,2,1,1,1,1]):
        code = f"60100{n}"
        tmp_db.execute("INSERT INTO stock_daily_features (date,code,name,is_zt,boards,close,amount,seal_quality) VALUES (?,?,?,true,?,10,4e8,.9)", (days[2],code,code,h))
        tmp_db.execute("INSERT INTO stock_limit_reason (date,code,reason_tags,confidence,first_seal_time,open_count) VALUES (?,?,'光模块','exact',?,0)", (days[2],code,f"09:3{n}:00"))
    plan = select_daily_top(tmp_db,cfg,days[2])
    assert plan["cycle"]["focus"]["leader"] == "光模块"
    assert plan["cycle"]["focus"]["state"] == "主线延续"
    assert [line["theme"] for line in plan["mainlines"]] == ["半导体"]
    assert {c["theme"] for c in plan["candidates"]} == {"半导体"}
    tmp_db.execute("UPDATE stock_daily_features SET is_one_word=true WHERE date=? AND code LIKE '6000%'", (days[2],))
    assert not select_daily_top(tmp_db,cfg,days[2])["candidates"]


def test_attack_orders_core_then_same_line_reserve_and_fills_once(tmp_db):
    from qd.backtest.engine import run_backtest
    days = _seed_relay(tmp_db)
    cfg = apply_strategy_profile(load_config(), "mainline_attack")
    tmp_db.execute("UPDATE stock_daily_features SET preclose=10, open=9.6, high=10.5, low=9.5")
    tmp_db.execute("UPDATE stock_daily_features SET open=10.2 WHERE date=? AND code IN ('600000','600002')", (days[3],))
    tmp_db.execute("UPDATE stock_daily_features SET close=9 WHERE date=? AND code='600001'", (days[2],))
    plan = select_daily_top(tmp_db, cfg, days[2])
    assert [p["code"] for p in plan["candidates"]][:2] == ["600000","600002"]
    assert plan["candidates"][0]["trigger_low"] == 10
    assert plan["candidates"][1]["setup"] == "同线换手前排"
    assert plan["candidates"][1]["meta"]["mainline_locked"]
    def replay():
        return run_backtest(tmp_db, cfg, days[0], days[-1], write=False)
    initial = replay()
    assert initial["trades"], initial["metrics"]["relay_execution"]
    first, = initial["trades"]
    assert first["code"] == "600000"
    tmp_db.execute("UPDATE stock_daily_features SET open=11 WHERE date=? AND code='600000'", (days[3],))
    reserve = replay()
    trade, = reserve["trades"]
    assert trade["code"] == "600002" and trade["buy_date"] == days[3]
    assert trade["sell_date"] > trade["buy_date"]
    assert reserve["metrics"]["relay_execution"]["主线连板"]["高于触发区间"] >= 1


def test_attack_counts_position_changes_not_price_fluctuations(tmp_db):
    from qd.backtest.engine import run_backtest
    days = _seed_relay(tmp_db)
    tmp_db.execute("UPDATE stock_daily_features SET preclose=10,open=9.6,low=9.5,high=10.5")
    tmp_db.execute("UPDATE stock_daily_features SET open=10.4 WHERE code='600000' AND date=?", (days[3],))
    result = run_backtest(tmp_db, load_config(), days[0], days[-1], strategy_profile="mainline_attack",write=False)
    stats = result["metrics"]["activity"]
    assert stats["holding_days"] == 1 and stats["flat_days"] == 4
    assert stats["changed_days"] == 2 and stats["rotation_days"] == 0
    assert stats["buy_days"] == stats["sell_days"] == 1
    assert sum(stats["flat_reasons"].values()) == 4
    assert stats["eligible_days"] == 3 and stats["active_eligible_days"] == 1


def test_one_day_rotation_cannot_displace_a_continuing_mainline_next_day(tmp_db):
    days = _seed_relay(tmp_db)
    cfg = apply_strategy_profile(load_config(), "mainline_attack")
    for day, heights in [(days[2], [6,5,3,2,1,1,1,1]), (days[3], [4,2,1,1,1,1,1,1]), (days[4], [3,2,1,1,1,1,1,1])]:
        for n, h in enumerate(heights):
            code = f"60101{n}"
            tmp_db.execute("INSERT INTO stock_daily_features (date,code,name,is_zt,boards,close,amount,seal_quality) VALUES (?,?,?,true,?,10,4e8,.9)", (day,code,code,h))
            tmp_db.execute("INSERT INTO stock_limit_reason (date,code,reason_tags,confidence,first_seal_time,open_count) VALUES (?,?,'光模块','exact',?,0)", (day,code,f"09:3{n}:00"))
    tmp_db.execute("UPDATE stock_daily_features SET boards=6 WHERE date=? AND code='600000'", (days[4],))
    later = select_daily_top(tmp_db, cfg, days[4])["cycle"]["focus"]
    assert later["theme"] == "半导体"
    focus = select_daily_top(tmp_db, cfg, days[3])["cycle"]["focus"]
    assert focus["previous"] == focus["theme"] == "半导体"
    tmp_db.execute("UPDATE stock_daily_features SET is_zt=false WHERE date=? AND code LIKE '6000%'",(days[3],))
    switched = select_daily_top(tmp_db, cfg, days[3])["cycle"]["focus"]
    assert switched["theme"] == "光模块" and switched["state"] == "主线切换"


def test_focus_checks_other_front_at_open_and_never_uses_its_close(tmp_db):
    from qd.backtest.engine import run_backtest
    days = _seed_relay(tmp_db)
    cfg = apply_strategy_profile(load_config(), "mainline_focus")
    tmp_db.execute("UPDATE stock_daily_features SET preclose=10,open=9.6,low=9.5,high=11")
    tmp_db.execute("UPDATE stock_daily_features SET open=10.2 WHERE code='600000' AND date=?", (days[3],))
    plan = select_daily_top(tmp_db, cfg, days[2])
    assert plan["cycle"]["focus"]["theme"] == "半导体"
    pick = plan["candidates"][0]
    assert pick["code"] == "600000" and pick["meta"]["opening_anchor"] == "600002"
    assert all(p["setup"] != "同线换手前排" for p in plan["candidates"])
    def replay():
        return run_backtest(tmp_db, cfg, days[0], days[-1], write=False)
    blocked = replay()
    assert not blocked["trades"]
    assert blocked["metrics"]["relay_execution"]["主线连板"]["同题材锚无开盘溢价"] >= 1
    tmp_db.execute("UPDATE stock_daily_features SET open=10.1,close=9.6 WHERE code='600002' AND date=?", (days[3],))
    trade, = replay()["trades"]
    assert trade["code"] == "600000" and trade["buy_date"] == days[3]
    tmp_db.execute("UPDATE stock_daily_features SET open=NULL WHERE code='600002' AND date=?", (days[3],))
    assert not replay()["trades"]


def test_focus_panel_and_watch_require_independent_opening_premium(tmp_db, monkeypatch):
    from datetime import datetime
    from qd.api import routes_plan
    days = _seed_relay(tmp_db)
    day = days[3]
    tmp_db.execute("DELETE FROM market_daily WHERE date>=?", (day,))
    monkeypatch.setattr(routes_plan, "get_database", lambda: tmp_db)
    monkeypatch.setattr(routes_plan, "now_cn", lambda: datetime(2026, 1, 8, 11, 30))
    panel = routes_plan.anchor_panel(day, profile="mainline_focus")
    assert len(panel["groups"]) == 1
    rows = {r["code"]: r for r in panel["groups"][0]["members"]}
    assert rows["600000"]["opening_anchor"] == "600002"
    assert "竞价锚" in rows["600002"]["roles"]
    quote = dict(date=day, ts=day + " 11:30:00")
    live = pd.DataFrame([dict(**quote, total_amount=6e11, max_board=5, stage_est="升温", seal_rate=.7)])
    themes = pd.DataFrame([dict(**quote, theme_code=n, theme_name=n, zt_count=6, max_board=h)
                           for n, h in [("半导体", 4), ("光模块", 6)]])
    tmp_db.upsert("intraday_market", live, list(live))
    tmp_db.upsert("intraday_theme", themes, list(themes))
    def watch():
        return routes_plan.relay_plan(profile="mainline_focus")["live"]
    assert watch()["theme"] == "半导体"
    assert not watch()["watch"]
    tmp_db.execute("INSERT INTO auction_daily (date,code,auction_pct,quality) VALUES (?,'600002',2,'real')", (day,))
    assert [p["code"] for p in watch()["watch"]] == ["600000"]
    tmp_db.execute("UPDATE auction_daily SET auction_pct=0")
    assert not watch()["watch"]


def test_scheduled_capture_collects_focus_anchor_without_promoting_it_to_signal(tmp_db):
    from qd.sync.auction_capture import capture_auction
    days = _seed_relay(tmp_db)
    seen = []
    def fetch(code, start, end):
        seen.append(code)
        return pd.DataFrame()
    capture_auction(tmp_db, load_config(), days[3], provider=fetch, write=False)
    assert seen.count("600002") == 1
    assert tmp_db.query("SELECT * FROM signals").empty
    seen.clear()
    capture_auction(tmp_db, load_config(), days[3], codes=["600000"], provider=fetch, write=False)
    assert seen == ["600000"]


def test_mainline_only_keeps_original_auction_threshold_and_one_core(tmp_db):
    days = _seed_relay(tmp_db)
    strict = apply_strategy_profile(load_config(), "mainline_only")
    plan = select_daily_top(tmp_db, strict, days[2])
    assert plan["cycle"]["focus"]["theme"] == "半导体"
    core, = plan["candidates"]
    assert core["trigger_low"] == 10.3 and "opening_anchor" not in core["meta"]
    tmp_db.execute("UPDATE stock_daily_features SET pct_chg=4,preclose=9.6 WHERE date=?", (days[2],))
    assert select_daily_top(tmp_db, strict, days[2])["candidates"][0]["trigger_low"] == 10


def test_handover_requires_two_days_of_strength_and_old_leader_stalling(tmp_db):
    days = _seed_relay(tmp_db)
    cfg = apply_strategy_profile(load_config(), "mainline_handover")
    def plan(i):
        return select_daily_top(tmp_db, cfg, days[i])
    for day, heights in [(days[2], [6,5,3,2,1,1,1,1]), (days[3], [7,6,4,3,2,1,1,1])]:
        for n, height in enumerate(heights):
            code = f"60102{n}"
            tmp_db.execute("INSERT INTO stock_daily_features (date,code,name,is_zt,boards,close,amount,seal_quality) VALUES (?,?,?,true,?,10,4e8,.9)", (day,code,code,height))
            tmp_db.execute("INSERT INTO stock_limit_reason (date,code,reason_tags,confidence,first_seal_time,open_count) VALUES (?,?,'光模块','exact',?,0)", (day,code,f"09:3{n}:00"))
    first = plan(2)
    assert first["cycle"]["focus"]["theme"] == "半导体"
    assert plan(3)["cycle"]["focus"]["theme"] == "半导体"  # 旧线高度仍从四板扩到五板
    tmp_db.execute("UPDATE stock_daily_features SET boards=4 WHERE date=? AND code='600000'", (days[3],))
    switched = plan(3)
    assert switched["cycle"]["focus"]["state"] == "连续领强切换"
    assert switched["cycle"]["focus"]["previous"] == "半导体"
    assert switched["cycle"]["focus"]["theme"] == "光模块"
    assert switched["top_n"] == 1
    assert {p["theme"] for p in switched["candidates"]} == {"光模块"}
    assert plan(2)["cycle"] == first["cycle"]
    baseline = apply_strategy_profile(load_config(), "mainline_only")
    assert select_daily_top(tmp_db, baseline, days[3])["cycle"]["focus"]["theme"] == "半导体"
    tmp_db.execute("UPDATE stock_daily_features SET boards=1 WHERE date=? AND code LIKE '60102%' AND code<>'601020'", (days[3],))
    assert plan(3)["cycle"]["focus"]["theme"] == "半导体"


def test_specific_quantum_tags_are_not_lost_to_generic_industry_or_robotics():
    tax = load_taxonomy()
    day = "2026-12-21"
    rows = pd.DataFrame([
        dict(date=day,code=f"60000{i}",reason_tags=tags)
        for i,tags in enumerate(["量子科技+机器人", "量子通信+数据安全", "抗量子密码",
                                 "后量子密码", "量子安全", "量子计算", "机器人", "网络安全", "数据安全"])
    ])
    names = select_primary(rows, tax).primary_theme_name.tolist()
    assert names[:6] == ["量子科技"] * 6
    assert names[6:] == ["机器人", "网络安全", "数据安全"]
    assert tax.resolve("科技")["level"] == "L1"
    assert tax.resolve("通信")["level"] == "L1"


def test_name_speculation_and_corporate_events_cannot_form_sector_leadership():
    rows = pd.DataFrame([
        dict(date="2026-11-11", code=f"60000{i}", reason_tags=tag+"+机器人")
        for i, tag in enumerate(["“东方系”","“东方”","控制权变更","三季报扭亏","一季报大增"] * 2)
    ])
    assert set(select_primary(rows, load_taxonomy()).primary_theme_name) == {"机器人"}
    assert load_taxonomy().resolve("东方电气")["theme_name"] != "名称炒作"


def test_handover_report_distinguishes_theme_decisions_from_fills(tmp_db):
    from qd.backtest.engine import run_backtest
    days = _seed_relay(tmp_db)
    cfg = apply_strategy_profile(load_config(), "mainline_handover")
    m = run_backtest(tmp_db, cfg, days[0], days[-1], write=False)["metrics"]
    assert m["taxonomy_version"] == load_taxonomy().version
    assert sum(m["focus_days"].values()) == len(days)
    assert m["focus_days"]["主线延续"] > 0
