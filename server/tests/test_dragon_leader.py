"""龙头战法增强：官方封单/首封排序、一字板观察、阶段与流动性约束。"""

from __future__ import annotations

import pandas as pd

from qd.config import load_config
from qd.features.ladder import compute_theme_daily, first_seal_minutes
from qd.strategies.base import StrategyContext
from qd.strategies.dragon_capture import DragonCapture


def _feature(
    date: str,
    code: str,
    *,
    boards: int = 2,
    amount: float = 1e8,
    seal_amount: float | None = None,
    first_seal: str | None = None,
    one_word: bool = False,
    zt: bool = True,
    theme: str = "算力",
    pct: float = 10.0,
    name: str = "",
    is_st: bool = False,
    seal_quality: float | None = None,
) -> dict:
    return {
        "date": date,
        "code": code,
        "name": name or code,
        "industry": theme,
        "theme": theme,
        "close": 10.0,
        "open": 10.0,
        "high": 10.0,
        "low": 10.0,
        "preclose": 10.0,
        "pct_chg": pct if zt else 0.0,
        "amount": amount,
        "boards": boards,
        "is_zt": zt,
        "is_broken": False,
        "is_one_word": one_word,
        "seal_quality": seal_quality if seal_quality is not None else (0.8 if zt else 0.0),
        "official_seal_amount": seal_amount,
        "official_first_seal": first_seal,
        "anchor_relation": "none",
        "anchor_risk": 0.0,
        "is_st": is_st,
    }


def _theme(theme: str = "算力", leader: str = "600000", **kw) -> dict:
    base = {
        "theme": theme,
        "zt_count": 3,
        "max_board": 4,
        "leader_code": leader,
        "leader_boards": 4,
        "assist_count": 2,
        "assist_avg_ret": 6.0,
        "ladder_score": 75,
        "assist_score": 80,
        "prev_zt_count": 2,
        "heat": 80,
    }
    base.update(kw)
    return base


def _ctx(
    stage: str,
    features: list[dict],
    themes: list[dict],
    *,
    history: dict | None = None,
    anchor: str = "600000",
) -> StrategyContext:
    market = {
        "date": features[0]["date"] if features else "2024-03-01",
        "stage": stage,
        "anchor_code": anchor,
        "anchor_state": "一致",
        "anchor_broken": False,
        "theme_leader_break_count": 0,
        "prev_anchor_state": "",
    }
    return StrategyContext(
        date="2024-03-01",
        market=market,
        regime={},
        themes=pd.DataFrame(themes),
        features=pd.DataFrame(features),
        history=history or {},
        anchor_codes={anchor},
        config=load_config(),
    )


def _generate(ctx: StrategyContext) -> list:
    strategy = DragonCapture(ctx.config["strategies"]["dragon_capture"], ctx.config)
    return strategy.generate(ctx)


# ---------------------------------------------------------------------------
# 龙头排序：官方封单额与首封时间
# ---------------------------------------------------------------------------


def test_leader_rank_uses_official_seal_amount_and_first_seal():
    theme_map = {"算力": ["算力"]}
    base = [
        _feature("2024-03-01", "600000", boards=2, amount=1e8, seal_amount=1.0e8, first_seal="093000"),
        _feature("2024-03-01", "600001", boards=2, amount=1e8, seal_amount=2.0e7, first_seal="093000"),
    ]
    td = compute_theme_daily(pd.DataFrame(base), theme_map).iloc[0]
    assert td["leader_code"] == "600000"

    # 交换封单额后，龙头应改为封单更大的一只
    swapped = [
        _feature("2024-03-01", "600000", boards=2, amount=1e8, seal_amount=2.0e7, first_seal="093000"),
        _feature("2024-03-01", "600001", boards=2, amount=1e8, seal_amount=1.0e8, first_seal="093000"),
    ]
    td2 = compute_theme_daily(pd.DataFrame(swapped), theme_map).iloc[0]
    assert td2["leader_code"] == "600001"

    # 封单额相同，首封更早者优先
    same_seal = [
        _feature("2024-03-01", "600000", boards=2, amount=1e8, seal_amount=5e7, first_seal="092600"),
        _feature("2024-03-01", "600001", boards=2, amount=1e8, seal_amount=5e7, first_seal="100000"),
    ]
    td3 = compute_theme_daily(pd.DataFrame(same_seal), theme_map).iloc[0]
    assert td3["leader_code"] == "600000"


def test_leader_rank_keeps_board_height_first():
    theme_map = {"算力": ["算力"]}
    rows = [
        _feature("2024-03-01", "600000", boards=3, amount=1e8, seal_amount=1e6, first_seal="140000"),
        _feature("2024-03-01", "600001", boards=2, amount=5e8, seal_amount=5e8, first_seal="092500"),
    ]
    td = compute_theme_daily(pd.DataFrame(rows), theme_map).iloc[0]
    # 连板高度优先：3 板即使封单和首封都更差也仍是龙头
    assert td["leader_code"] == "600000"


# ---------------------------------------------------------------------------
# 不可买标的与观察
# ---------------------------------------------------------------------------


def test_one_word_is_observation_not_executable():
    feats = [
        _feature("2024-03-01", "600000", boards=4, one_word=True, seal_amount=2e8, first_seal="092500"),
        _feature("2024-03-01", "600001", boards=1, amount=1e8),
    ]
    ctx = _ctx("发酵", feats, [_theme("算力", leader="600000", max_board=4)])
    cands = _generate(ctx)
    assert len(cands) == 1
    cand = cands[0]
    assert cand.code == "600000"
    assert cand.meta["is_one_word"] is True
    assert cand.meta["executable"] is False
    assert cand.meta["boards"] == 4
    assert cand.meta["liquidity_ok"] is True
    assert cand.position_hint == 0.0
    assert any("一字板" in r for r in cand.risks)


def test_st_and_low_liquidity_give_no_candidate():
    st_ctx = _ctx(
        "发酵",
        [_feature("2024-03-01", "600000", boards=4, name="*ST算力", is_st=True)],
        [_theme("算力", leader="600000", max_board=4)],
    )
    assert _generate(st_ctx) == []

    low_liq_ctx = _ctx(
        "发酵",
        [_feature("2024-03-01", "600000", boards=4, amount=1e7)],
        [_theme("算力", leader="600000", max_board=4)],
    )
    assert _generate(low_liq_ctx) == []


def test_open_at_limit_is_not_executable():
    row = _feature("2024-03-01", "600000", boards=4, amount=1e8)
    row["open"] = 11.0
    row["preclose"] = 10.0  # 开盘即涨停（10% 板）
    ctx = _ctx("发酵", [row], [_theme("算力", leader="600000", max_board=4)])
    assert _generate(ctx) == []


# ---------------------------------------------------------------------------
# 阶段约束与空结果
# ---------------------------------------------------------------------------


def test_stage_restrictions():
    feats = [_feature("2024-03-01", "600000", boards=4, seal_amount=2e8, first_seal="092500")]
    themes = [_theme("算力", leader="600000", max_board=4)]
    for stage in ("高潮", "分歧", "冰点", "退潮"):
        assert _generate(_ctx(stage, feats, themes)) == []


def test_no_qualified_leader_returns_empty():
    feats = [
        _feature("2024-03-01", "600000", boards=1, seal_amount=2e8, first_seal="092500"),
        _feature("2024-03-01", "600001", boards=1, amount=1e8),
    ]
    ctx = _ctx("发酵", feats, [_theme("算力", leader="600000", max_board=1)], anchor="600000")
    assert _generate(ctx) == []


def test_reasons_cover_official_fields_and_roles():
    feats = [_feature("2024-03-01", "600000", boards=4, seal_amount=2e8, first_seal="092500")]
    ctx = _ctx("发酵", feats, [_theme("算力", leader="600000", max_board=4)])
    cand = _generate(ctx)[0]
    text = " ".join(cand.reasons)
    for token in ("市场锚", "题材锚", "4 板", "封单额", "首封时间", "助攻", "梯队位置"):
        assert token in text


def test_first_seal_minutes_parser():
    assert first_seal_minutes("092500") == 565.0
    assert first_seal_minutes("09:25:00") == 565.0
    assert first_seal_minutes(92500) == 565.0
    assert first_seal_minutes(None) is None
