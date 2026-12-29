"""低位 1 进 2 策略测试（不联网、不依赖 DB）。"""

from __future__ import annotations

import json

import pandas as pd

from qd.config import load_config
from qd.strategies.base import StrategyContext
from qd.strategies.first_board_to_second import (
    FirstBoardToSecond,
    detect_first_board_to_second,
)

DATE = "2024-03-01"
THEME = "算力"
THEME_ID = "T_算力"


def _bar(
    code: str = "600000",
    *,
    boards: int = 1,
    zt: bool = True,
    one_word: bool = False,
    first_seal: str = "09:40:00",
    seal: float = 4.8e7,
    theme: str = THEME,
    amount: float = 2e8,
    pct: float = 10.0,
) -> dict:
    return {
        "date": DATE,
        "code": code,
        "name": code,
        "close": 11.0,
        "open": 10.4,
        "high": 11.0,
        "low": 10.2,
        "preclose": 10.0,
        "pct_chg": pct,
        "amount": amount,
        "boards": boards,
        "is_zt": zt,
        "is_broken": False,
        "is_one_word": one_word,
        "is_st": False,
        "theme": theme,
        "industry": theme,
        "anchor_relation": "none",
        "anchor_risk": 0.0,
        "official_seal_amount": seal,
        "official_first_seal": first_seal,
        "official_broken_times": 0,
    }


def _role(
    code: str = "600000",
    *,
    cap: float = 60e8,
    seal: float = 4.8e7,
    first_seal: str = "09:40:00",
) -> dict:
    metrics = {
        "float_market_cap": cap,
        "seal_amount": seal,
        "first_seal_time": first_seal,
    }
    return {
        "date": DATE,
        "theme_id": THEME_ID,
        "theme_name": THEME,
        "code": code,
        "name": code,
        "role": "前排/空间龙",
        "role_rank": 1,
        "metrics_json": json.dumps(metrics, ensure_ascii=False),
    }


def _ctx(
    member: dict | None = None,
    *,
    tier: str = "启动",
    roles: list[dict] | None = None,
    identity: list[dict] | None = None,
    theme_end: list[dict] | None = None,
    cycle: dict | None = None,
) -> StrategyContext:
    member = member or _bar()
    themes = pd.DataFrame(
        [
            {
                "date": DATE,
                "theme": THEME,
                "theme_id": THEME_ID,
                "theme_name": THEME,
                "zt_count": 5,
                "max_board": 1,
                "heat": 70.0,
                "leader_code": member["code"],
                "theme_state": tier,
            }
        ]
    )
    mainline = pd.DataFrame(
        [{"date": DATE, "theme_id": THEME_ID, "theme_name": THEME, "tier": tier}]
    )
    return StrategyContext(
        date=DATE,
        market={"date": DATE, "stage": "启动", "anchor_code": ""},
        regime={},
        themes=themes,
        features=pd.DataFrame([member]),
        history={},
        anchor_codes=set(),
        config=load_config(),
        theme_v2=themes,
        theme_roles=pd.DataFrame(roles if roles is not None else [_role()]),
        mainline=mainline,
        identity=pd.DataFrame(identity or []),
        theme_end=pd.DataFrame(theme_end or []),
        mainline_cycle=cycle or {},
    )


def _run(ctx: StrategyContext) -> list:
    cfg = ctx.config
    return FirstBoardToSecond(cfg["strategies"].get("first_board_to_second", {}), cfg).generate(ctx)


def test_first_board_to_second_generates_low_position_candidate():
    cands = _run(_ctx())
    assert len(cands) == 1
    cand = cands[0]
    assert cand.code == "600000"
    assert cand.setup == "低位1进2"
    assert cand.meta["gap_low"] == 0.02
    assert cand.meta["gap_high"] == 0.07
    assert cand.meta["float_market_cap"] == 60e8
    assert cand.buy_condition.startswith("T+1 高开 2%~7%")
    assert cand.take_profit_mode == "trailing"  # 日线承接分 100
    assert cand.stop_price >= 10.2  # 今日最低价与 -6% 取更高者


def test_first_board_to_second_rejects_one_word():
    assert _run(_ctx(_bar(one_word=True))) == []


def test_first_board_to_second_rejects_three_boards():
    assert _run(_ctx(_bar(boards=3))) == []


def test_first_board_to_second_rejects_late_seal():
    assert _run(_ctx(_bar(first_seal="14:00:00"), roles=[_role(first_seal="14:00:00")])) == []


def test_first_board_to_second_rejects_big_cap_and_small_seal_ratio():
    big_cap = _ctx(roles=[_role(cap=200e8)])
    assert _run(big_cap) == []

    thin_seal = _ctx(_bar(seal=2e6), roles=[_role(seal=2e6)])
    assert _run(thin_seal) == []


def test_first_board_to_second_requires_started_theme_or_early_identity():
    assert _run(_ctx(tier="退潮")) == []

    early = _ctx(
        tier="退潮",
        identity=[
            {
                "date": DATE,
                "theme_id": THEME_ID,
                "theme_name": THEME,
                "code": "600000",
                "identities": json.dumps(["先于"], ensure_ascii=False),
            }
        ],
    )
    assert len(_run(early)) == 1


def test_first_board_to_second_skips_exit_only_theme():
    ended = _ctx(
        theme_end=[
            {
                "date": DATE,
                "theme_id": THEME_ID,
                "theme_name": THEME,
                "end_date": DATE,
                "exit_only_until": "2024-03-15",
            }
        ]
    )
    assert _run(ended) == []


def _cycle(locked: tuple[str, ...] = ("高端制造",), eligible: tuple[str, ...] = (THEME,)) -> dict:
    return {
        "date": DATE,
        "locked_parents": json.dumps(list(locked), ensure_ascii=False),
        "eligible_themes_json": json.dumps(list(eligible), ensure_ascii=False),
        "theme_parent_json": json.dumps(
            {THEME: "高端制造", THEME_ID: "高端制造"}, ensure_ascii=False
        ),
    }


def test_detector_returns_one_to_two_in_mainline_with_core():
    member = _bar()
    ctx = _ctx(member, tier="主线", cycle=_cycle())

    setup = detect_first_board_to_second(
        ctx, pd.Series(member), require_mainline=True
    )

    assert setup is not None
    assert setup["mode"] == "低位1进2"
    assert setup["setup_family"] == "一进二"
    assert setup["first_seal"] == "09:40"
    assert setup["seal_ratio"] == 4.8e7 / 60e8
    assert setup["float_market_cap"] == 60e8
    assert setup["gap_low"] == 0.02
    assert setup["gap_high"] == 0.07


def test_detector_rejects_theme_outside_mainline():
    member = _bar()
    ctx = _ctx(
        member,
        tier="主线",
        cycle=_cycle(locked=("医药",), eligible=("创新药",)),
    )

    assert detect_first_board_to_second(
        ctx, pd.Series(member), require_mainline=True
    ) is None
