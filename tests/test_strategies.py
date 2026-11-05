"""四策略识别、评分与候选融合测试。"""

from __future__ import annotations

import pandas as pd

from qd.config import load_config
from qd.strategies.base import StrategyContext
from qd.strategies.catch_up import CatchUp
from qd.strategies.dragon_capture import DragonCapture
from qd.strategies.high_low_switch import HighLowSwitch
from qd.strategies.registry import collect
from qd.strategies.scoring import fuse
from qd.strategies.second_wave import SecondWave


def _bar(
    code: str,
    date: str,
    close: float,
    *,
    name: str = "",
    boards: int = 0,
    zt: bool = False,
    one_word: bool = False,
    pct: float = 0.0,
    amount: float = 1e8,
    theme: str = "算力",
    seal: float = 0.9,
    anchor_risk: float = 0.0,
    relation: str = "none",
) -> dict:
    return {
        "date": date,
        "code": code,
        "name": name or code,
        "close": close,
        "open": close,
        "high": close,
        "low": close,
        "preclose": close,
        "pct_chg": pct,
        "amount": amount,
        "boards": boards,
        "is_zt": zt,
        "is_broken": False,
        "is_one_word": one_word,
        "seal_quality": seal if zt else 0.0,
        "theme": theme,
        "industry": theme,
        "anchor_relation": relation,
        "anchor_risk": anchor_risk,
    }


def _theme(theme: str, **kw) -> dict:
    base = {
        "theme": theme,
        "zt_count": 3,
        "max_board": 3,
        "leader_code": "600000",
        "leader_boards": 3,
        "ladder_score": 75,
        "assist_score": 80,
        "prev_zt_count": 2,
        "heat": 80,
    }
    base.update(kw)
    return base


def _ctx(stage: str, features: list[dict], themes: list[dict], history: dict | None = None, **market) -> StrategyContext:
    mkt = {
        "date": "2024-03-01",
        "stage": stage,
        "anchor_code": "600000",
        "anchor_state": "一致",
        "anchor_broken": False,
        "theme_leader_break_count": 0,
        "prev_anchor_state": "",
    }
    mkt.update(market)
    cfg = load_config()
    return StrategyContext(
        date="2024-03-01",
        market=mkt,
        regime={},
        themes=pd.DataFrame(themes),
        features=pd.DataFrame(features),
        history=history or {},
        anchor_codes={"600000"},
        config=cfg,
    )


def test_dragon_capture_picks_theme_leader():
    ctx = _ctx(
        "发酵",
        [_bar("600000", "2024-03-01", 20.0, boards=4, zt=True, seal=0.95)],
        [_theme("算力", leader_code="600000", leader_boards=4, max_board=4, assist_score=90)],
    )
    cands = DragonCapture(ctx.config["strategies"]["dragon_capture"], ctx.config).generate(ctx)
    assert len(cands) == 1
    cand = cands[0]
    assert cand.code == "600000"
    assert cand.score >= 60
    assert cand.grade in ("核心", "备选")
    assert cand.stop_price < cand.ref_price < cand.target_price
    assert any("助攻" in r for r in cand.reasons)


def test_second_wave_after_pullback():
    closes = [10.0] * 5 + [10.5, 11.5, 12.7, 14.0] + [12.8, 11.0, 10.6, 10.5] + [11.55]
    boards = [0] * 5 + [1, 2, 3, 4] + [0, 0, 0, 0] + [1]
    zt = [False] * 5 + [True, True, True, True] + [False, False, False, False] + [True]
    amounts = [1e8] * 9 + [5e7] * 4 + [6e7]
    hist = pd.DataFrame(
        [
            _bar(
                "600000",
                f"2024-02-{20 + i:02d}",
                close,
                boards=b,
                zt=z,
                amount=amt,
                pct=(close / closes[i - 1] - 1) * 100 if i else 0,
            )
            for i, (close, b, z, amt) in enumerate(zip(closes, boards, zt, amounts))
        ]
    )
    ctx = _ctx(
        "修复",
        [hist.iloc[-1].to_dict()],
        [_theme("算力", leader_code="600000", leader_boards=4, max_board=4, zt_count=2)],
        {"600000": hist},
    )
    cands = SecondWave(ctx.config["strategies"]["second_wave"], ctx.config).generate(ctx)
    assert len(cands) == 1
    assert cands[0].meta["peak_board"] == 4
    assert cands[0].meta["pullback_days"] == 4
    assert 0.15 <= cands[0].meta["drawdown"] <= 0.35
    assert cands[0].stop_price <= cands[0].ref_price


def test_high_low_switch_needs_high_anchor_break():
    ctx = _ctx(
        "分歧",
        [_bar("600001", "2024-03-01", 11.0, boards=2, zt=True, theme="机器人")],
        [_theme("机器人", leader_code="600001", leader_boards=2, max_board=3, zt_count=4, prev_zt_count=2, heat=70)],
        anchor_broken=True,
        anchor_state="断板",
    )
    cands = HighLowSwitch(ctx.config["strategies"]["high_low_switch"], ctx.config).generate(ctx)
    assert len(cands) == 1
    assert cands[0].theme == "机器人"
    assert cands[0].score >= 60

    ctx2 = _ctx(
        "分歧",
        [_bar("600001", "2024-03-01", 11.0, boards=1, zt=True, theme="机器人")],
        [_theme("机器人", leader_code="600001", leader_boards=1, max_board=1, heat=70)],
    )
    assert HighLowSwitch(ctx2.config["strategies"]["high_low_switch"], ctx2.config).generate(ctx2) == []


def test_catch_up_picks_lagging_member():
    leader_hist = pd.DataFrame(
        [
            _bar("600000", f"2024-02-{20 + i:02d}", c, boards=min(i + 1, 5), theme="算力")
            for i, c in enumerate([10.0, 11.0, 12.0, 13.0, 14.0, 14.2, 15.0, 16.0, 17.0, 18.0, 19.0, 20.0, 21.0, 22.0, 23.0])
        ]
    )
    member_hist = pd.DataFrame(
        [
            _bar("600002", f"2024-02-{20 + i:02d}", 10.0 + 0.07 * i, boards=0, theme="算力")
            for i in range(15)
        ]
    )
    ctx = _ctx(
        "发酵",
        [
            _bar("600000", "2024-03-01", 25.0, boards=6, zt=True, theme="算力", seal=0.95, relation="theme_leader"),
            _bar("600002", "2024-03-01", 11.5, boards=1, zt=False, pct=4.0, theme="算力"),
        ],
        [_theme("算力", leader_code="600000", leader_boards=6, max_board=6, zt_count=5, prev_zt_count=4, heat=95)],
        {"600000": leader_hist, "600002": member_hist},
    )
    cands = CatchUp(ctx.config["strategies"]["catch_up"], ctx.config).generate(ctx)
    assert len(cands) == 1
    assert cands[0].code == "600002"
    assert cands[0].meta["lag"] >= 0.15


def test_collect_forbidden_stage_and_fusion():
    ctx = _ctx(
        "发酵",
        [
            _bar("600000", "2024-03-01", 20.0, boards=4, zt=True, seal=0.95),
            _bar("600002", "2024-03-01", 11.0, boards=1, zt=True, pct=10.0, theme="算力"),
        ],
        [_theme("算力", leader_code="600000", leader_boards=4, max_board=4, zt_count=9, prev_zt_count=3)],
        index_ret=1.2,
    )
    merged = collect(ctx)
    codes = [c.code for c in merged]
    assert len(codes) == len(set(codes))
    assert [c.priority for c in merged] == list(range(1, len(merged) + 1))
    assert all(c.score >= 60 for c in merged)
    assert merged == sorted(merged, key=lambda c: c.score, reverse=True)

    assert collect(_ctx("冰点", [], [])) == []

    a = DragonCapture({}, {}).make_candidate(
        ctx, ctx.row("600000"), score=70, reasons=[], risks=[],
        stop_pct=-0.05, target_pct=0.10, max_hold=5, position_hint=0.2,
    )
    b = DragonCapture({}, {}).make_candidate(
        ctx, ctx.row("600000"), score=85, reasons=[], risks=[],
        stop_pct=-0.05, target_pct=0.10, max_hold=5, position_hint=0.2,
    )
    fused = fuse([a, b])
    assert len(fused) == 1
    assert fused[0].score == 85
