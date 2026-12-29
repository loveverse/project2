"""主线强度 Top N：弱市降仓、买点保留、一字不可买与触发区间。"""

from __future__ import annotations

import pandas as pd
import pytest

from qd.config import load_config
from qd.predict import daily_selection, plan_rules
from qd.predict.daily_selection import select_daily_top
from qd.strategies.base import Candidate

DATE = "2024-01-02"
DATES = ["2024-01-02", "2024-01-03"]
FEATURE_COLS = [
    "date", "code", "name", "close", "open", "high", "low", "preclose", "pct_chg",
    "amount", "turnover", "boards", "is_zt", "is_dt", "is_broken", "is_one_word",
    "theme", "industry", "is_st",
]
MARKET_COLS = ["date", "stage", "index_ret", "zt_count", "dt_count", "max_board", "heat"]


def _seed(
    db,
    codes: tuple[str, ...] = ("600000",),
    theme: str = "半导体",
    stage: str = "发酵",
    index_ret: float = 2.0,
    one_word: bool = False,
    mainline: bool = False,
    role: str = "",
) -> None:
    db.upsert("trade_calendar", pd.DataFrame({"date": DATES}), ["date"])
    bars = []
    for code in codes:
        bars.append(
            {
                "date": DATE, "code": code, "name": "测试股",
                "close": 10.0, "open": 10.0, "high": 10.5, "low": 9.8, "preclose": 10.0,
                "pct_chg": 5.0, "amount": 1e9, "turnover": 20.0, "boards": 3,
                "is_zt": True, "is_dt": False, "is_broken": False, "is_one_word": one_word,
                "theme": theme, "industry": theme, "is_st": False,
            }
        )
    db.upsert("stock_daily_features", pd.DataFrame(bars), FEATURE_COLS)
    db.upsert(
        "market_daily",
        pd.DataFrame(
            [{
                "date": DATE, "stage": stage, "index_ret": index_ret, "zt_count": 60,
                "dt_count": 2, "max_board": 5, "heat": 60.0,
            }]
        ),
        MARKET_COLS,
    )
    if mainline:
        db.upsert(
            "theme_mainline_daily",
            pd.DataFrame([{
                "date": DATE, "theme_id": theme, "theme_name": theme,
                "tier": "主线", "score": 80.0,
            }]),
            ["date", "theme_id", "theme_name", "tier", "score"],
        )
    if role:
        db.upsert(
            "theme_role_daily",
            pd.DataFrame([{
                "date": DATE, "theme_id": theme, "code": codes[0], "name": "测试股",
                "role": role, "role_rank": 1, "cycle_peak_boards": 0,
            }]),
            ["date", "theme_id", "code", "name", "role", "role_rank", "cycle_peak_boards"],
        )


def _cand(code: str, entry_mode: str = "", score: float = 80.0, grade: str = "核心") -> Candidate:
    return Candidate(
        code=code, name="测试股", strategy="dragon_capture", score=score, grade=grade,
        stage="发酵", theme="半导体", anchor_relation="none", buy_condition="",
        ref_price=10.0, stop_price=9.5, target_price=10.8, max_hold=5,
        priority=1, entry_mode=entry_mode,
    )


def _run(db, monkeypatch, cands: list[Candidate], include_gem_star: bool | None = None, **seed_kw):
    _seed(db, **seed_kw)
    monkeypatch.setattr(daily_selection, "collect", lambda ctx, cfg=None: cands)
    cfg = load_config()
    # 买在分歧的结构过滤由 tests/test_divergence.py 覆盖；这里单独验证选强机制
    cfg["strategies"]["daily_selection"]["buy_on_divergence"] = False
    return select_daily_top(db, cfg, DATE, include_gem_star=include_gem_star)


def test_weak_market_keeps_top3_with_caps(tmp_db, monkeypatch):
    cands = [_cand(f"60000{i}") for i in range(5)]
    result = _run(tmp_db, monkeypatch, cands, stage="冰点")

    assert result["weak_market"] is True
    assert result["top_n"] == 3
    assert result["position_cap"] == pytest.approx(0.10)
    assert result["single_cap"] == pytest.approx(0.05)
    buyable = [c for c in result["candidates"] if c["entry_mode"] != "none"]
    assert len(buyable) == 5
    assert [c["priority"] for c in result["candidates"][:3]] == [1, 2, 3]
    assert result["summary"]["buyable"] == 3


def test_normal_market_keeps_all_candidates(tmp_db, monkeypatch):
    cands = [_cand(f"60000{i}") for i in range(5)]
    result = _run(tmp_db, monkeypatch, cands, stage="发酵", index_ret=2.0)

    assert result["weak_market"] is False
    assert result["top_n"] == 10
    assert result["summary"]["buyable"] == 5
    assert {c["code"] for c in result["candidates"]} == {f"60000{i}" for i in range(5)}


def test_limit_seal_entry_is_preserved(tmp_db, monkeypatch):
    result = _run(tmp_db, monkeypatch, [_cand("600000", entry_mode="limit_seal")])

    assert result["candidates"][0]["entry_mode"] == "limit_seal"


def test_one_word_stock_is_unbuyable(tmp_db, monkeypatch):
    result = _run(
        tmp_db, monkeypatch, [], theme="T1", one_word=True, mainline=True, role="板块龙",
    )

    item = next(c for c in result["candidates"] if c["code"] == "600000")
    assert item["entry_mode"] == "none"
    assert item["position_hint"] == 0.0
    assert result["summary"]["buyable"] == 0


def test_gem_star_excluded_by_default(tmp_db, monkeypatch):
    result = _run(
        tmp_db, monkeypatch, [], codes=("600000", "300001"), theme="T1",
        mainline=True, role="板块龙",
    )

    assert [c["code"] for c in result["candidates"]] == ["600000"]
    assert result["include_gem_star"] is False


def test_gem_star_included_when_enabled(tmp_db, monkeypatch):
    result = _run(
        tmp_db, monkeypatch, [], include_gem_star=True, codes=("600000", "300001"),
        theme="T1", mainline=True, role="板块龙",
    )

    assert {c["code"] for c in result["candidates"]} == {"600000", "300001"}
    assert result["include_gem_star"] is True


def test_legacy_view_filters_gem_star(tmp_db, monkeypatch):
    cands = [_cand("600000"), _cand("300001")]
    result = _run(tmp_db, monkeypatch, cands)

    assert [c["code"] for c in result["candidates"]] == ["600000"]


def _reflux_setup(**overrides) -> dict:
    """龙头二波检测器的固定返回，避免选强测试重复搭行情。"""
    setup = {
        "mode": "龙头二波·分歧回流",
        "quality": "A",
        "size_mult": 0.85,
        "peak_board": 3,
        "pullback_days": 2,
        "drawdown": 0.12,
        "shrink": 0.60,
        "pullback_low": 9.4,
        "support": 60.0,
        "incumbent_code": "600111",
        "incumbent_regulated": False,
        "height_exceeds_incumbent": False,
        "is_relay": False,
        "is_low_high_switch": False,
        "resilience": 0.02,
        "peer_degraded": False,
        "theme_health": {"score": 70.0, "negative_feedback": False, "reason": "中军健康"},
        "take_profit_mode": "trailing",
        "reasons": ["题材启动：周期内6家涨停，最高4板", "首波3板后回调2日，回撤12%、缩量至60%"],
    }
    setup.update(overrides)
    return setup


def _run_reflux(db, monkeypatch, setup: dict | None, **seed_kw):
    """buy_on_divergence=true 路径：检测器结果由 monkeypatch 固定。"""
    _seed(db, mainline=True, role="先于", **seed_kw)
    monkeypatch.setattr(daily_selection, "collect", lambda ctx, cfg=None: [])
    monkeypatch.setattr(daily_selection, "detect_dragon_reflux", lambda *args, **kwargs: setup)
    cfg = load_config()
    cfg["strategies"]["daily_selection"]["buy_on_divergence"] = True
    return select_daily_top(db, cfg, DATE)


def test_dragon_reflux_candidate_is_selected(tmp_db, monkeypatch):
    setup = _reflux_setup()
    result = _run_reflux(tmp_db, monkeypatch, setup)

    assert result["summary"]["buyable"] == 1
    item = result["candidates"][0]
    assert item["code"] == "600000"
    assert item["setup"] == "龙头二波·分歧回流"
    assert item["entry_mode"] == "open"
    assert item["take_profit_mode"] == "trailing"
    # 买点区间 -2%~+3%（10% 板涨停价 11，不触发 0.99 上限）
    assert item["trigger_low"] == pytest.approx(9.8)
    assert item["trigger_high"] == pytest.approx(10.3)
    assert item["stop_price"] == pytest.approx(9.5)
    assert item["target_price"] == pytest.approx(11.2)
    assert item["max_hold"] == 8

    meta = item["meta"]
    assert meta["dragon_reflux_quality"] == "A"
    assert meta["size_mult"] == pytest.approx(0.85)
    assert meta["incumbent_code"] == "600111"
    assert meta["incumbent_regulated"] is False
    assert meta["height_exceeds_incumbent"] is False
    assert meta["is_relay"] is False
    assert meta["resilience"] == pytest.approx(0.02)
    assert meta["peer_degraded"] is False
    assert meta["theme_health"]["score"] == pytest.approx(70.0)
    assert meta["setup"] == "龙头二波·分歧回流"
    assert meta["divergence_setup"] == setup

    raw_weak = min(0.05, 0.02 + item["score"] / 100 * 0.03)
    raw_normal = max(0.10, min(0.25, 0.10 + (item["score"] - 50) / 50 * 0.15))
    assert item["weak_hint"] == pytest.approx(round(raw_weak * 0.85, 4), abs=1e-4)
    assert item["normal_hint"] == pytest.approx(round(raw_normal * 0.85, 4), abs=1e-4)
    assert item["position_hint"] == pytest.approx(item["normal_hint"])

    assert any("分歧日收盘选入，T+1 低吸，不追涨停一致" in r for r in item["reasons"])
    assert any("二波不启动或跌破回调低点即止损" in r for r in item["risks"])


def test_dragon_reflux_none_is_filtered(tmp_db, monkeypatch):
    result = _run_reflux(tmp_db, monkeypatch, None)

    assert result["candidates"] == []
    assert result["summary"]["buyable"] == 0
    assert result["block_reason"]


def test_buy_on_divergence_false_keeps_legacy_path(tmp_db, monkeypatch):
    def _unexpected(*args, **kwargs):
        raise AssertionError("buy_on_divergence=false 不应调用龙头二波检测")

    monkeypatch.setattr(daily_selection, "detect_dragon_reflux", _unexpected)
    result = _run(tmp_db, monkeypatch, [_cand("600000")], mainline=True, role="板块龙")

    item = result["candidates"][0]
    assert item["meta"]["divergence"] is False
    assert item["setup"] != "龙头二波·分歧回流"
    assert item["entry_mode"] in ("auction", "limit_seal")


def test_score_one_accepts_real_dragon_reflux():
    """真实检测器接入：龙头让位二波经 _score_one 输出统一低吸与仓位系数。"""
    from tests import test_dragon_reflux as reflux

    history = reflux._base_history()
    history[reflux.INC] = reflux._incumbent_hist(
        [10.0, 10.0, 10.0, 10.0, 10.0, 10.5, 11.0, 11.6, 12.2, 13.0, 14.2, 15.2, 16.0, 13.9]
    )
    ctx = reflux._ctx(
        history,
        roles=pd.DataFrame([reflux._role()]),
        identity=reflux._identity(),
        regulation=reflux._regulation(),
        strength=reflux._strength(),
    )
    row = ctx.features[ctx.features["code"] == reflux.CODE].iloc[0].to_dict()
    settings = dict(load_config()["strategies"]["daily_selection"])
    settings["buy_on_divergence"] = True

    item = daily_selection._score_one(
        ctx, row, reflux.THEME, "主线", 80.0, None,
        reflux._identity().iloc[0].to_dict(), reflux._role(), {}, settings,
    )

    assert item is not None
    assert item["setup"] == "龙头让位二波"
    assert item["entry_mode"] == "open"
    assert item["take_profit_mode"] == "trailing"
    assert item["max_hold"] == 8
    assert item["meta"]["dragon_reflux_quality"] in ("S", "A")
    assert item["meta"]["is_relay"] is True
    assert item["meta"]["incumbent_code"] == reflux.INC
    assert item["meta"]["size_mult"] >= 0.85


def test_trigger_range_for_dragon_reflux_setup():
    low, high = plan_rules.trigger_range(10.0, "龙头二波·分歧回流", 0.10)
    assert low == pytest.approx(9.8)
    assert high == pytest.approx(10.3)

    # 20cm 板同样限制在 +3%，不追高
    low, high = plan_rules.trigger_range(10.0, "龙头让位二波", 0.20)
    assert low == pytest.approx(9.8)
    assert high == pytest.approx(10.3)

    low, high = plan_rules.trigger_range(10.0, "二波真龙", 0.10)
    assert low == pytest.approx(9.8)
    assert high == pytest.approx(10.3)


def test_trigger_range_by_setup_and_board_limit():
    low, high = plan_rules.trigger_range(10.0, "低位1进2", 0.10)
    assert low == pytest.approx(10.2)
    assert high == pytest.approx(10.7)

    low, high = plan_rules.trigger_range(10.0, "趋势低吸", 0.10)
    assert low == pytest.approx(9.9)
    assert high == pytest.approx(10.7)

    low, high = plan_rules.trigger_range(10.0, "前排打板", 0.20)
    assert low == pytest.approx(9.9)
    assert high == pytest.approx(11.2)
