"""前排打板策略与日线近似撮合。"""

from __future__ import annotations

import json

import pandas as pd

from qd.backtest.engine import _limit_seal_entry
from qd.config import load_config
from qd.strategies.base import StrategyContext
from qd.strategies.front_row import FrontRowLimitUp

DATE = "2024-03-01"


def _bar(code: str = "600000", *, boards: int = 2, theme: str = "算力", broken: int = 0) -> dict:
    return {
        "date": DATE,
        "code": code,
        "name": code,
        "close": 11.0,
        "open": 10.2,
        "high": 11.0,
        "low": 10.0,
        "preclose": 10.0,
        "pct_chg": 10.0,
        "amount": 2e8,
        "turnover": 5.0,
        "boards": boards,
        "is_zt": True,
        "is_dt": False,
        "is_broken": False,
        "is_one_word": False,
        "seal_quality": 0.9,
        "theme": theme,
        "industry": theme,
        "anchor_relation": "none",
        "anchor_risk": 0.0,
        "is_st": False,
        "official_seal_amount": 3e8,
        "official_first_seal": "09:35:00",
        "official_boards": boards,
        "official_broken_times": broken,
        "pool_quality": "official",
    }


def _ctx(
    stage: str = "发酵",
    tier: str = "主线",
    identity: list[dict] | None = None,
    theme_end: list[dict] | None = None,
    **bar_kwargs,
) -> StrategyContext:
    member = _bar(**bar_kwargs)
    themes = pd.DataFrame(
        [
            {
                "date": DATE,
                "theme": "算力",
                "theme_id": "T_算力",
                "zt_count": 6,
                "max_board": 4,
                "heat": 80.0,
                "leader_code": "600000",
                "theme_state": tier,
                "tier": tier,
                "assist_score": 70.0,
            }
        ]
    )
    mainline = pd.DataFrame(
        [{"date": DATE, "theme_id": "T_算力", "theme_name": "算力", "tier": tier}]
    )
    hist = pd.DataFrame(
        [{"date": f"2024-02-{d:02d}", "amount": 1.2e8, "close": 10.0} for d in range(1, 21)]
    )
    return StrategyContext(
        date=DATE,
        market={"date": DATE, "stage": stage, "anchor_code": "600000"},
        regime={},
        themes=themes,
        features=pd.DataFrame([member]),
        history={"600000": hist},
        anchor_codes={"600000"},
        config=load_config(),
        theme_v2=themes,
        mainline=mainline,
        identity=pd.DataFrame(identity or []),
        theme_end=pd.DataFrame(theme_end or []),
    )


def test_front_row_generates_limit_seal_candidate():
    strategy = FrontRowLimitUp({"score_min": 60}, load_config())
    cands = strategy.generate(_ctx())

    assert len(cands) == 1
    cand = cands[0]
    assert cand.code == "600000"
    assert cand.entry_mode == "limit_seal"
    assert cand.score >= 60
    assert cand.meta["stop_pct"] < 0
    assert cand.meta["target_pct"] > 0


def test_front_row_requires_mainline_tier():
    strategy = FrontRowLimitUp({"require_mainline": True}, load_config())
    assert strategy.generate(_ctx(tier="轮动")) == []


def test_front_row_skips_repeated_broken_boards():
    strategy = FrontRowLimitUp({"require_mainline": True}, load_config())
    assert strategy.generate(_ctx(broken=2)) == []


def _identity(labels: list[str]) -> dict:
    return {
        "date": DATE,
        "theme_id": "T_算力",
        "theme_name": "算力",
        "code": "600000",
        "identities": json.dumps(labels, ensure_ascii=False),
        "primary_identity": labels[0] if labels else "",
    }


def test_front_row_labels_early_setup():
    strategy = FrontRowLimitUp({"require_mainline": True}, load_config())
    cands = strategy.generate(_ctx(identity=[_identity(["先于"])]))
    assert len(cands) == 1
    assert cands[0].setup == "先于"
    assert cands[0].identity_labels == ["先于"]


def test_front_row_labels_strongest_startup_setup():
    strategy = FrontRowLimitUp({"require_mainline": True}, load_config())
    cands = strategy.generate(_ctx(boards=4))
    assert len(cands) == 1
    assert cands[0].setup == "启动最强"


def test_front_row_skips_exit_only_theme():
    strategy = FrontRowLimitUp({"require_mainline": True}, load_config())
    ended = _ctx(
        theme_end=[
            {
                "date": DATE,
                "theme_id": "T_算力",
                "theme_name": "算力",
                "end_date": DATE,
                "exit_only_until": "2024-03-15",
            }
        ]
    )
    assert strategy.generate(ended) == []


def _bar_for_entry(open_: float, high: float, close: float) -> dict:
    return {
        "code": "600000",
        "preclose": 10.0,
        "open": open_,
        "high": high,
        "low": min(open_, close),
        "close": close,
        "is_st": False,
    }


def test_limit_seal_entry_skips_one_word_and_no_touch():
    cfg = load_config()
    # 一字板：开盘即涨停，买不到
    one_word = _limit_seal_entry(_bar_for_entry(11.0, 11.0, 11.0), cfg)
    assert one_word["action"] == "skip"
    # 全天未触板
    no_touch = _limit_seal_entry(_bar_for_entry(10.1, 10.8, 10.7), cfg)
    assert no_touch["action"] == "skip"


def test_limit_seal_entry_fills_at_limit_price():
    cfg = load_config()
    filled = _limit_seal_entry(_bar_for_entry(10.2, 11.0, 11.0), cfg)
    assert filled["action"] == "direct_buy"
    assert filled["quality"] == "limit"
    assert filled["price"] == 11.0

    broken = _limit_seal_entry(_bar_for_entry(10.2, 11.0, 10.5), cfg)
    assert broken["action"] == "direct_buy"
    assert "炸板" in broken["reason"]
