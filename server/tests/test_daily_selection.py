"""主线强度 Top N：弱市降仓、买点保留、一字不可买与触发区间。"""

from __future__ import annotations

import json

import pandas as pd
import pytest

from qd.config import load_config
from qd.predict import daily_selection, plan_rules
from qd.predict.daily_selection import select_daily_top
from qd.strategies.base import Candidate, StrategyContext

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


def test_anomaly_second_wave_rejected_in_weak_emotion(tmp_db, monkeypatch):
    setup = _reflux_setup(is_anomaly_second_wave=True)
    result = _run_reflux(tmp_db, monkeypatch, setup, stage="冰点")

    assert result["candidates"] == []
    assert result["summary"]["buyable"] == 0


def test_normal_dragon_reflux_kept_in_weak_emotion(tmp_db, monkeypatch):
    result = _run_reflux(tmp_db, monkeypatch, _reflux_setup(), stage="冰点")

    item = result["candidates"][0]
    assert item["setup"] == "龙头二波·分歧回流"
    assert item["meta"]["emotion_gate"] == {}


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


STRICT_DATE = "2024-01-31"
STRICT_DATES = pd.bdate_range(end=STRICT_DATE, periods=16).strftime("%Y-%m-%d").tolist()
STRICT_THEME = "创新药"
STRICT_THEME_ID = "T_INNO"


def _strict_strength() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "date": day,
                "theme_id": STRICT_THEME_ID,
                "theme_name": STRICT_THEME,
                "level": "L2",
                "zt_count": 5,
                "max_board": 3,
                "zt_20cm": 0,
                "persistence": 2,
                "cycle_leader_code": "600111",
                "cycle_leader_peak_boards": 3,
                "leader_reg_state": "",
                "zt_2": 0,
                "zt_3": 0,
                "zt_4plus": 0,
                "leader_code": "600111",
            }
            for day in STRICT_DATES
        ]
    )


def _cycle(locked: tuple[str, ...] = ("医药",), eligible: tuple[str, ...] = (STRICT_THEME,)) -> dict:
    return {
        "date": STRICT_DATE,
        "primary_parent": locked[0] if locked else "",
        "locked_parents": json.dumps(list(locked), ensure_ascii=False),
        "eligible_themes_json": json.dumps(list(eligible), ensure_ascii=False),
        "theme_parent_json": json.dumps(
            {STRICT_THEME: "医药", STRICT_THEME_ID: "医药", "半导体": "科技"},
            ensure_ascii=False,
        ),
    }


def _strict_feature(code: str, theme: str, **overrides) -> dict:
    row = {
        "date": STRICT_DATE, "code": code, "name": "测试股",
        "close": 10.0, "open": 10.0, "high": 10.5, "low": 9.8, "preclose": 10.0,
        "pct_chg": 5.0, "amount": 1e9, "turnover": 20.0, "boards": 2,
        "is_zt": True, "is_dt": False, "is_broken": False, "is_one_word": False,
        "theme": theme, "industry": theme, "is_st": False,
        "theme_v2_id": "", "theme_recent": "", "theme_recent_date": "",
    }
    row.update(overrides)
    return row


def _strict_ctx(features: list[dict], cycle: dict, roles: pd.DataFrame | None = None) -> StrategyContext:
    return StrategyContext(
        date=STRICT_DATE,
        market={"date": STRICT_DATE, "stage": "发酵", "index_ret": 2.0},
        regime={},
        themes=pd.DataFrame(),
        features=pd.DataFrame(features),
        history={},
        anchor_codes=set(),
        config=load_config(),
        mainline=pd.DataFrame(
            [{
                "date": STRICT_DATE, "theme_id": STRICT_THEME_ID,
                "theme_name": STRICT_THEME, "tier": "主线", "score": 80.0,
            }]
        ),
        theme_roles=pd.DataFrame() if roles is None else roles,
        theme_strength_history=_strict_strength(),
        mainline_cycle=cycle,
    )


def _strict_cfg() -> dict:
    cfg = load_config()
    cfg["strategies"]["daily_selection"]["strict_mainline"] = True
    cfg["strategies"]["daily_selection"]["buy_on_divergence"] = False
    return cfg


def _role_row(code: str, role: str = "题材龙", rank: int = 1) -> pd.DataFrame:
    return pd.DataFrame(
        [{
            "date": STRICT_DATE, "theme_id": STRICT_THEME_ID, "theme_name": STRICT_THEME,
            "code": code, "role": role, "role_rank": rank, "cycle_peak_boards": 3,
        }]
    )


def test_strict_mainline_without_cycle_returns_empty(monkeypatch):
    monkeypatch.setattr(daily_selection, "collect", lambda ctx, cfg=None: [])
    ctx = _strict_ctx([_strict_feature("600000", STRICT_THEME)], {})

    result = select_daily_top(None, _strict_cfg(), STRICT_DATE, ctx=ctx)

    assert result["candidates"] == []
    assert result["block_reason"] == "无主升周期锁定题材"


def test_strict_mainline_without_locked_parent_returns_empty(monkeypatch):
    monkeypatch.setattr(daily_selection, "collect", lambda ctx, cfg=None: [])
    ctx = _strict_ctx(
        [_strict_feature("600000", STRICT_THEME)], _cycle(locked=(), eligible=())
    )

    result = select_daily_top(None, _strict_cfg(), STRICT_DATE, ctx=ctx)

    assert result["candidates"] == []
    assert result["block_reason"] == "无主升周期锁定题材"


def test_strict_mainline_theme_recent_outside_mainline_or_too_old_is_excluded(monkeypatch):
    monkeypatch.setattr(daily_selection, "collect", lambda ctx, cfg=None: [])
    features = [
        _strict_feature(
            "600001", "C39电气机械和器材制造业",
            theme_recent="半导体", theme_recent_date=STRICT_DATES[-2],
        ),
        _strict_feature(
            "600002", "C39电气机械和器材制造业",
            theme_recent=STRICT_THEME, theme_recent_date=STRICT_DATES[-12],
        ),
        _strict_feature(
            "600003", "C39电气机械和器材制造业",
            theme_recent=STRICT_THEME, theme_recent_date=STRICT_DATES[-1],
        ),
    ]
    ctx = _strict_ctx(features, _cycle(), roles=_role_row("600003"))

    result = select_daily_top(None, _strict_cfg(), STRICT_DATE, ctx=ctx)

    assert [item["code"] for item in result["candidates"]] == ["600003"]
    assert result["candidates"][0]["theme"] == STRICT_THEME


def test_strict_mainline_core_in_locked_parent_enters_candidates(monkeypatch):
    monkeypatch.setattr(daily_selection, "collect", lambda ctx, cfg=None: [])
    ctx = _strict_ctx(
        [_strict_feature("600000", STRICT_THEME)],
        _cycle(),
        roles=_role_row("600000"),
    )

    result = select_daily_top(None, _strict_cfg(), STRICT_DATE, ctx=ctx)

    assert [item["code"] for item in result["candidates"]] == ["600000"]
    assert result["summary"]["buyable"] == 1
    assert result["block_reason"] == ""


def test_strict_mainline_excludes_industry_fallback_theme(monkeypatch):
    monkeypatch.setattr(daily_selection, "collect", lambda ctx, cfg=None: [])
    ctx = _strict_ctx(
        [_strict_feature("600000", "C39电气机械和器材制造业")],
        _cycle(),
        roles=_role_row("600000"),
    )

    result = select_daily_top(None, _strict_cfg(), STRICT_DATE, ctx=ctx)

    assert result["candidates"] == []
    assert result["block_reason"] == "主升周期内无可交易题材"


def _strict_setups_cfg() -> dict:
    cfg = load_config()
    cfg["strategies"]["daily_selection"]["strict_setups"] = True
    cfg["strategies"]["daily_selection"]["buy_on_divergence"] = True
    return cfg


def _run_strict_setups(monkeypatch, ctx, *, dragon=None, seal=None, one_to_two=None) -> dict:
    monkeypatch.setattr(daily_selection, "collect", lambda ctx, cfg=None: [])
    monkeypatch.setattr(
        daily_selection, "detect_dragon_reflux", dragon or (lambda *args, **kwargs: None)
    )
    monkeypatch.setattr(
        daily_selection, "detect_first_board_seal", seal or (lambda *args, **kwargs: None)
    )
    monkeypatch.setattr(
        daily_selection,
        "detect_first_board_to_second",
        one_to_two or (lambda *args, **kwargs: None),
    )
    return select_daily_top(None, _strict_setups_cfg(), STRICT_DATE, ctx=ctx)


def _strict_ctx_for_setups(boards: int = 2) -> StrategyContext:
    return _strict_ctx(
        [_strict_feature("600000", STRICT_THEME, boards=boards)],
        _cycle(),
        roles=_role_row("600000"),
    )


def test_strict_setups_dragon_reflux_is_family(monkeypatch):
    result = _run_strict_setups(
        monkeypatch,
        _strict_ctx_for_setups(),
        dragon=lambda *args, **kwargs: _reflux_setup(),
    )

    item = result["candidates"][0]
    assert item["setup"] == "龙头二波·分歧回流"
    assert item["setup_family"] == "龙头二波"
    assert item["entry_mode"] == "open"
    assert item["take_profit_mode"] == "trailing"
    assert item["trigger_low"] == pytest.approx(9.8)
    assert item["trigger_high"] == pytest.approx(10.3)


def test_strict_setups_first_board_seal_fields(monkeypatch):
    result = _run_strict_setups(
        monkeypatch,
        _strict_ctx_for_setups(boards=0),
        seal=lambda *args, **kwargs: {
            "mode": "首板打板",
            "reasons": ["主升核心未涨停"],
            "risks": ["未封板不成交"],
        },
    )

    item = result["candidates"][0]
    assert item["setup"] == "首板打板"
    assert item["setup_family"] == "首板打板"
    assert item["entry_mode"] == "limit_seal"
    assert item["max_hold"] == 3
    assert item["position_hint"] == pytest.approx(0.15)
    assert item["stop_price"] == pytest.approx(9.4)
    assert item["target_price"] == pytest.approx(11.0)
    assert item["meta"]["first_board_only"] is True
    assert item["meta"]["stop_pct"] == pytest.approx(-0.06)
    assert item["meta"]["target_pct"] == pytest.approx(0.10)
    assert item["meta"]["setup_family"] == "首板打板"


def test_strict_setups_one_to_two_fields(monkeypatch):
    result = _run_strict_setups(
        monkeypatch,
        _strict_ctx_for_setups(boards=1),
        one_to_two=lambda *args, **kwargs: {
            "mode": "低位1进2",
            "reasons": ["主升核心首板"],
            "risks": ["断板即走"],
        },
    )

    item = result["candidates"][0]
    assert item["setup"] == "低位1进2"
    assert item["setup_family"] == "一进二"
    assert item["entry_mode"] == "auction"
    assert item["trigger_low"] == pytest.approx(10.2)
    assert item["trigger_high"] == pytest.approx(10.7)
    assert item["stop_price"] == pytest.approx(9.5)
    assert item["target_price"] == pytest.approx(11.0)
    assert item["max_hold"] == 3
    assert item["position_hint"] == pytest.approx(0.15)


def test_strict_setups_rejects_legacy_setup_only(monkeypatch):
    result = _run_strict_setups(monkeypatch, _strict_ctx_for_setups(boards=3))

    assert result["candidates"] == []
    assert result["summary"]["buyable"] == 0
    assert result["block_reason"]
