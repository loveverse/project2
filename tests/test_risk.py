"""仓位计算、回撤刹车与卖出规则测试。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from qd.config import load_config
from qd.risk.budget import evaluate_brakes, pause_days_for, risk_multiplier
from qd.risk.exits import evaluate_exit, update_trailing
from qd.risk.sizing import liquidity_cap, size_shares, stage_budget, theme_budget


def _cfg():
    return load_config()["risk"]


def test_brakes_and_consecutive_rules():
    cfg = _cfg()
    assert evaluate_brakes(0.05, cfg).exposure_mult == 1.0
    b = evaluate_brakes(0.12, cfg)
    assert b.exposure_mult == pytest.approx(0.80)
    assert b.score_min == 75
    b = evaluate_brakes(0.22, cfg)
    assert b.exposure_mult == pytest.approx(0.25)
    assert b.reduce_only is True
    assert evaluate_brakes(0.26, cfg).pause_new is True
    assert risk_multiplier(2, cfg) == 1.0
    assert risk_multiplier(3, cfg) == 0.5
    assert pause_days_for(4, cfg) == 0
    assert pause_days_for(5, cfg) == 2


def test_size_shares_respects_all_caps():
    # 风险预算 2000 元、每股风险 0.5 元 -> 4000 股；单票 30% -> 3000 股
    shares, risk_amt = size_shares(
        equity=100000,
        cash=100000,
        price=10.0,
        stop=9.5,
        stage_budget=95000,
        single_cap=30000,
        theme_budget=50000,
        liquidity_cap=40000,
        risk_per_trade=0.02,
    )
    assert shares == 3000
    assert risk_amt == 2000

    shares, _ = size_shares(
        equity=100000, cash=100000, price=10.0, stop=9.5,
        stage_budget=95000, single_cap=30000, theme_budget=50000, liquidity_cap=12000,
    )
    assert shares == 1200
    assert size_shares(
        equity=100000, cash=100000, price=10.0, stop=9.5,
        stage_budget=0, single_cap=30000, theme_budget=50000, liquidity_cap=12000,
    ) == (0, 0.0)
    assert liquidity_cap(1e8, 0.05) == pytest.approx(5e6)
    assert stage_budget(100000, 20000, 0.5, 0.8) == pytest.approx(20000)
    assert theme_budget(100000, 30000, 0.5) == pytest.approx(20000)


def _pos(**kw) -> SimpleNamespace:
    base = dict(
        shares=1000,
        cost_price=10.0,
        stop_price=9.5,
        tp1_price=10.6,
        target_price=10.8,
        max_hold=5,
        tp1_done=False,
        peak_close=10.0,
        take_profit_mode="",
        volume_half_done=False,
        broken_half_done=False,
        ma10_break_days=0,
        theme_ended=False,
    )
    base.update(kw)
    return SimpleNamespace(**base)


def test_exit_stop_priority_and_take_profit():
    cfg = load_config()
    pos = _pos()
    d = evaluate_exit(pos, {"open": 9.4, "high": 9.8, "low": 9.3, "close": 9.6}, 1, cfg)
    assert d.close_all and d.shares == 1000 and d.price == 9.4 and "跳空" in d.reason

    d = evaluate_exit(pos, {"open": 9.9, "high": 10.1, "low": 9.4, "close": 9.8}, 1, cfg)
    assert d.shares == 1000 and d.price == 9.5

    d = evaluate_exit(pos, {"open": 10.0, "high": 10.7, "low": 9.9, "close": 10.5}, 1, cfg)
    assert d.shares == 500 and d.price == 10.6 and d.mark_tp1

    pos = _pos(tp1_done=True)
    d = evaluate_exit(pos, {"open": 10.0, "high": 10.9, "low": 9.9, "close": 10.7}, 1, cfg)
    assert d.close_all and d.shares == 1000 and "止盈" in d.reason

    d = evaluate_exit(_pos(), {"open": 10.1, "high": 10.2, "low": 10.0, "close": 10.1}, 6, cfg)
    assert d.close_all and "上限" in d.reason


def test_trailing_stop_ladder():
    cfg = load_config()
    pos = _pos()
    update_trailing(pos, 10.6, cfg)
    assert pos.stop_price == pytest.approx(10.0)
    update_trailing(pos, 11.1, cfg)
    assert pos.stop_price == pytest.approx(10.4)
    update_trailing(pos, 12.0, cfg)
    assert pos.stop_price >= 11.4 - 1e-9


def test_trailing_mode_tracks_peak_earlier():
    cfg = load_config()
    pos = _pos(take_profit_mode="trailing")
    update_trailing(pos, 11.0, cfg)  # +10%：普通票仅锁 +4%，强势票提前跟踪峰值
    assert pos.stop_price >= 10.45 - 1e-9


def test_volume_spike_clears_position():
    cfg = load_config()
    bar = {
        "open": 10.0, "high": 10.5, "low": 9.9, "close": 10.4,
        "amount": 2.8e8, "avg_amount_5": 1e8, "max_amount_20": 2e8, "turnover": 22.0,
    }
    d = evaluate_exit(_pos(), bar, 1, cfg)
    assert d.close_all and d.shares == 1000
    assert d.stage == "一致爆量清仓" and "爆天量" in d.reason


def test_volume_spike_halves_when_clear_disabled():
    cfg = load_config()
    cfg["risk"]["exits"]["volume_climax_clear"] = False
    bar = {
        "open": 10.0, "high": 10.5, "low": 9.9, "close": 10.4,
        "amount": 2.8e8, "avg_amount_5": 1e8, "max_amount_20": 2e8, "turnover": 22.0,
    }
    d = evaluate_exit(_pos(), bar, 1, cfg)
    assert d.shares == 500 and d.mark_volume_half and not d.close_all
    assert d.stage == "爆天量减半" and "爆天量" in d.reason


def test_accel_lifecycle_halves_once():
    cfg = load_config()
    bar = {"open": 10.0, "high": 10.5, "low": 9.9, "close": 10.4, "lifecycle_state": "加速"}
    d = evaluate_exit(_pos(), bar, 1, cfg)
    assert d.shares == 500 and d.mark_accel_half and d.stage == "一致加速减半"

    d = evaluate_exit(_pos(accel_half_done=True), bar, 2, cfg)
    assert d.shares == 0


def test_market_climax_clears_position():
    cfg = load_config()
    bar = {"open": 10.0, "high": 10.8, "low": 9.9, "close": 10.6, "market_stage": "高潮"}
    d = evaluate_exit(_pos(), bar, 1, cfg)
    assert d.close_all and d.shares == 1000 and d.stage == "一致高潮清仓"


def test_broken_board_after_volume_half_halves_again():
    cfg = load_config()
    bar = {"open": 10.0, "high": 10.5, "low": 10.0, "close": 10.4, "is_zt": False}
    d = evaluate_exit(_pos(volume_half_done=True), bar, 2, cfg)
    assert d.shares == 500 and d.mark_broken_half and not d.close_all
    assert d.stage == "断板再减半"


def test_broken_board_below_ma5_halves_without_volume():
    cfg = load_config()
    bar = {"open": 10.2, "high": 10.3, "low": 10.0, "close": 10.1, "is_zt": False, "ma5": 10.4}
    d = evaluate_exit(_pos(), bar, 1, cfg)
    assert d.shares == 500 and d.mark_broken_half and d.stage == "断板减半"


def test_trailing_mode_ignores_target_price():
    cfg = load_config()
    bar = {"open": 10.6, "high": 11.2, "low": 10.5, "close": 11.0, "ma5": 10.4, "ma10": 10.2}
    d = evaluate_exit(_pos(take_profit_mode="trailing"), bar, 1, cfg)
    assert d.shares == 0


def test_theme_end_or_headroom_zero_closes_all():
    cfg = load_config()
    d = evaluate_exit(_pos(), {"open": 10.1, "high": 10.2, "low": 10.0, "close": 10.1,
                               "theme_ended": True}, 1, cfg)
    assert d.close_all and d.shares == 1000 and d.stage == "异动受限清仓"

    d = evaluate_exit(_pos(), {"open": 10.1, "high": 10.2, "low": 10.0, "close": 10.1,
                               "headroom": 0.0}, 1, cfg)
    assert d.close_all and d.shares == 1000 and d.stage == "异动受限清仓"


def test_ma10_break_two_days_closes_all():
    cfg = load_config()
    pos = _pos()
    bar = {"open": 10.1, "high": 10.2, "low": 10.0, "close": 10.1, "ma5": 10.0, "ma10": 10.3}
    d = evaluate_exit(pos, bar, 1, cfg)
    assert d.shares == 0 and pos.ma10_break_days == 1
    d = evaluate_exit(pos, bar, 2, cfg)
    assert d.close_all and d.shares == 1000 and d.stage == "破位清仓"


def test_limit_down_with_heavy_seal_closes_all():
    cfg = load_config()
    bar = {
        "open": 10.0, "high": 10.0, "low": 9.0, "close": 9.0,
        "is_dt": True, "official_seal_amount": 5e8, "float_market_cap": 1e10,
    }
    pos = _pos(stop_price=8.5)
    # 跌停当天无法成交，只标记；次日竞价清仓
    assert evaluate_exit(pos, bar, 1, cfg).shares == 0
    assert pos.dt_exit_pending is True
    next_bar = {"open": 8.1, "high": 8.3, "low": 7.9, "close": 8.0}
    d = evaluate_exit(pos, next_bar, 2, cfg)
    assert d.close_all and d.shares == 1000 and d.stage == "跌停清仓"
    assert d.price == 8.1
