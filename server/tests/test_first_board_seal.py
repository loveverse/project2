"""首板打板检测测试（合成行情，不依赖 DB）。"""

from __future__ import annotations

import json

import pandas as pd
import pytest

from qd.config import load_config
from qd.strategies.base import StrategyContext
from qd.strategies.first_board_seal import detect_first_board_seal

DATE = "2024-03-15"
THEME = "机器人"
THEME_ID = "T_ROBOT"
CODE = "600123"
PARENT = "高端制造"
DATES = pd.bdate_range(end=DATE, periods=14).strftime("%Y-%m-%d").tolist()


def _bar(**overrides) -> dict:
    row = {
        "date": DATE,
        "code": CODE,
        "name": "核心股",
        "close": 10.3,
        "open": 10.0,
        "high": 10.4,
        "low": 9.9,
        "preclose": 10.0,
        "pct_chg": 3.0,
        "amount": 1e8,
        "boards": 0,
        "is_zt": False,
        "is_dt": False,
        "is_broken": False,
        "is_one_word": False,
        "is_st": False,
        "theme": THEME,
        "industry": THEME,
        "anchor_relation": "none",
        "anchor_risk": 0.0,
        "official_seal_amount": 0.0,
        "official_first_seal": "09:40:00",
        "official_broken_times": 0,
    }
    row.update(overrides)
    return row


def _history(closes: list[float] | None = None) -> pd.DataFrame:
    values = closes or [10.0] * len(DATES)
    days = DATES[-len(values):]
    return pd.DataFrame(
        [
            {
                "date": day,
                "code": CODE,
                "close": close,
                "high": close * 1.01,
                "low": close * 0.99,
                "amount": 1e8,
                "boards": 0,
                "is_zt": False,
                "is_dt": False,
            }
            for day, close in zip(days, values)
        ]
    )


def _role(
    *,
    role: str = "题材龙",
    rank: int = 1,
    cycle_peak_boards: int = 3,
) -> dict:
    return {
        "date": DATE,
        "theme_id": THEME_ID,
        "theme_name": THEME,
        "code": CODE,
        "role": role,
        "role_rank": rank,
        "cycle_peak_boards": cycle_peak_boards,
        "is_launch_leader": False,
        "incumbent_peak_boards": 3,
    }


def _identity(labels: tuple[str, ...]) -> pd.DataFrame:
    return pd.DataFrame(
        [{
            "date": DATE,
            "code": CODE,
            "theme_name": THEME,
            "theme_id": THEME_ID,
            "identities": json.dumps(list(labels), ensure_ascii=False),
            "trade_forbidden": False,
            "reg_state": "",
        }]
    )


def _cycle(
    locked: tuple[str, ...] = (PARENT,),
    eligible: tuple[str, ...] = (THEME,),
) -> dict:
    return {
        "date": DATE,
        "locked_parents": json.dumps(list(locked), ensure_ascii=False),
        "eligible_themes_json": json.dumps(list(eligible), ensure_ascii=False),
        "theme_parent_json": json.dumps(
            {THEME: PARENT, THEME_ID: PARENT}, ensure_ascii=False
        ),
    }


def _ctx(
    row: dict | None = None,
    *,
    role: dict | None = None,
    identity: pd.DataFrame | None = None,
    cycle: dict | None = None,
    tier: str = "主线",
) -> StrategyContext:
    row = row or _bar()
    themes = pd.DataFrame(
        [{
            "date": DATE,
            "theme": THEME,
            "theme_id": THEME_ID,
            "theme_name": THEME,
            "zt_count": 5,
            "max_board": 3,
            "heat": 70.0,
            "theme_state": tier,
        }]
    )
    mainline = pd.DataFrame(
        [{"date": DATE, "theme_id": THEME_ID, "theme_name": THEME, "tier": tier, "score": 80.0}]
    )
    return StrategyContext(
        date=DATE,
        market={"date": DATE, "stage": "发酵", "anchor_code": ""},
        regime={},
        themes=themes,
        features=pd.DataFrame([row]),
        history={CODE: _history()},
        anchor_codes=set(),
        config=load_config(),
        theme_v2=themes,
        theme_roles=pd.DataFrame([role or _role()]),
        mainline=mainline,
        identity=identity if identity is not None else pd.DataFrame(),
        theme_strength_history=pd.DataFrame(),
        mainline_cycle=_cycle() if cycle is None else cycle,
    )


def test_first_board_seal_accepts_mainline_dragon_core():
    ctx = _ctx()

    setup = detect_first_board_seal(ctx, pd.Series(_bar()))

    assert setup is not None
    assert setup["mode"] == "首板打板"
    assert setup["setup_family"] == "首板打板"
    assert setup["ma10"] == pytest.approx(10.0)
    assert setup["ret5"] == pytest.approx(0.0)
    assert setup["support"] >= 50
    assert setup["amount"] == pytest.approx(1e8)
    assert setup["reasons"] and setup["risks"]


def test_first_board_seal_rejects_follow_only_identity():
    ctx = _ctx(
        role=_role(role="跟风", rank=9, cycle_peak_boards=0),
        identity=_identity(("跟风",)),
    )

    assert detect_first_board_seal(ctx, pd.Series(_bar())) is None


@pytest.mark.parametrize(
    "overrides",
    [
        {"is_zt": True, "boards": 1},
        {"is_one_word": True},
        {"is_broken": True},
        {"is_dt": True},
    ],
)
def test_first_board_seal_rejects_zt_one_word_broken_and_dt(overrides):
    row = _bar(**overrides)
    ctx = _ctx(row)

    assert detect_first_board_seal(ctx, pd.Series(row)) is None


def test_first_board_seal_rejects_theme_outside_mainline():
    ctx = _ctx(cycle=_cycle(locked=("医药",), eligible=("创新药",)))

    assert detect_first_board_seal(ctx, pd.Series(_bar())) is None
