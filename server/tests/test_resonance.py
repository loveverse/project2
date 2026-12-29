"""T 日收盘后的共振闸门：指数、题材抱团、20cm、追高与波动降仓。"""

from __future__ import annotations

import pandas as pd

from qd.strategies import resonance
from qd.strategies.base import Candidate, StrategyContext

PARAMS = {
    "enabled": True,
    "index_ret_min": 0.8,
    "stage_index_ret_min": {"修复": 1.0},
    "min_theme_zt": 8,
    "require_20cm": False,
    "max_ret5": 0.40,
    "amplitude_10d_max": 0.09,
    "amplitude_size_mult": 0.5,
}


def _cand(code: str = "600000", theme: str = "算力", hint: float = 0.2) -> Candidate:
    return Candidate(
        code=code,
        name=code,
        strategy="dragon_capture",
        score=80.0,
        grade="核心",
        stage="发酵",
        theme=theme,
        anchor_relation="theme_leader",
        buy_condition="",
        ref_price=10.0,
        stop_price=9.5,
        target_price=11.0,
        max_hold=5,
        position_hint=hint,
    )


def _ctx(
    index_ret: float = 1.2,
    stage: str = "发酵",
    zt_count: int = 9,
    max_board: int = 3,
    codes: tuple[str, ...] = ("600000",),
    closes: list[float] | None = None,
    amplitude: float = 0.03,
) -> StrategyContext:
    features = pd.DataFrame(
        [{"theme": "算力", "code": code, "is_zt": True} for code in codes]
    )
    closes = closes or [10.0] * 10
    history = pd.DataFrame(
        [
            {
                "close": close,
                "preclose": close,
                "high": close * (1 + amplitude / 2),
                "low": close * (1 - amplitude / 2),
            }
            for close in closes
        ]
    )
    themes = pd.DataFrame([{"theme": "算力", "zt_count": zt_count, "max_board": max_board}])
    return StrategyContext(
        date="2024-03-01",
        market={"date": "2024-03-01", "stage": stage, "index_ret": index_ret},
        regime={},
        themes=themes,
        features=features,
        history={"600000": history},
        anchor_codes=set(),
        config={},
    )


def test_index_gate_blocks_when_index_not_resonant():
    ctx = _ctx(index_ret=0.5)
    assert resonance.apply(ctx, [_cand()], PARAMS) == []


def test_repair_stage_needs_stronger_index_move():
    params = {**PARAMS}
    ctx = _ctx(index_ret=0.9, stage="修复")
    assert resonance.apply(ctx, [_cand()], params) == []
    assert len(resonance.apply(_ctx(index_ret=1.2, stage="修复"), [_cand()], params)) == 1


def test_weak_theme_is_rejected():
    assert resonance.apply(_ctx(zt_count=5), [_cand()], PARAMS) == []
    assert len(resonance.apply(_ctx(zt_count=9), [_cand()], PARAMS)) == 1


def test_require_20cm_flag():
    params = {**PARAMS, "require_20cm": True}
    assert resonance.apply(_ctx(codes=("600000",)), [_cand()], params) == []
    passed = resonance.apply(_ctx(codes=("600000", "300001")), [_cand()], params)
    assert len(passed) == 1
    assert passed[0].meta["resonance"]["theme_20cm"] == 1


def test_chase_guard_rejects_prior_runner():
    closes = [10.0] * 6 + [16.0]
    assert resonance.apply(_ctx(closes=closes), [_cand()], PARAMS) == []


def test_volatile_candidate_halves_position():
    passed = resonance.apply(_ctx(amplitude=0.12), [_cand(hint=0.2)], PARAMS)
    assert len(passed) == 1
    assert passed[0].meta["size_mult"] == 0.5
    assert passed[0].position_hint == 0.1
    assert any("振幅" in risk for risk in passed[0].risks)


def test_disabled_returns_candidates_unchanged():
    cand = _cand()
    params = {**PARAMS, "enabled": False}
    assert resonance.apply(_ctx(index_ret=0.1), [cand], params) == [cand]
