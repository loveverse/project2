"""策略上下文数据底座测试：is_dt、题材启动、成员回撤与中军负反馈。"""

from __future__ import annotations

import pandas as pd
import pytest

from qd.config import load_config
from qd.strategies.base import StrategyContext

DATE = "2024-03-15"
THEME = "机器人"
THEME_ID = "T_ROBOT"
CODE = "600000"
PEER = "600001"
TREND = "600002"

TRADE_DATES = [
    "2024-03-07",
    "2024-03-08",
    "2024-03-11",
    "2024-03-12",
    "2024-03-13",
    "2024-03-14",
    DATE,
]


def _bar(
    date: str,
    code: str,
    close: float,
    *,
    is_dt: bool = False,
    is_zt: bool = False,
    theme: str = THEME,
) -> dict:
    return {
        "date": date,
        "code": code,
        "name": code,
        "close": close,
        "open": close,
        "high": close,
        "low": close,
        "preclose": close,
        "pct_chg": 0.0,
        "amount": 1e8,
        "boards": 0,
        "is_zt": is_zt,
        "is_dt": is_dt,
        "is_broken": False,
        "is_one_word": False,
        "theme": theme,
    }


def _hist(
    closes: list[float],
    *,
    code: str = CODE,
    dt_indexes: set[int] | None = None,
    last_zt: bool = False,
) -> pd.DataFrame:
    dt_indexes = dt_indexes or set()
    dates = TRADE_DATES[-len(closes):]
    last = len(closes) - 1
    return pd.DataFrame(
        [
            _bar(
                day,
                code,
                close,
                is_dt=index in dt_indexes,
                is_zt=last_zt and index == last,
            )
            for index, (day, close) in enumerate(zip(dates, closes))
        ]
    )


def _features(codes: list[str]) -> pd.DataFrame:
    return pd.DataFrame(
        [{"date": DATE, "code": code, "name": code, "theme": THEME} for code in codes]
    )


def _strength(
    zt_counts: list[int],
    *,
    zt_20cm: list[int] | None = None,
    persistence: list[int] | None = None,
    max_board: list[int] | None = None,
) -> pd.DataFrame:
    size = len(zt_counts)
    zt_20cm = zt_20cm or [0] * size
    persistence = persistence or [1] * size
    max_board = max_board or [1] * size
    return pd.DataFrame(
        [
            {
                "date": day,
                "theme_id": THEME_ID,
                "theme_name": THEME,
                "zt_count": zt,
                "max_board": board,
                "zt_20cm": twenty,
                "persistence": persist,
                "cycle_leader_code": TREND,
                "cycle_leader_peak_boards": board,
                "leader_reg_state": "",
                "zt_2": 0,
                "zt_3": 0,
                "zt_4plus": 0,
                "leader_code": TREND,
            }
            for day, zt, twenty, persist, board in zip(
                TRADE_DATES[-size:], zt_counts, zt_20cm, persistence, max_board
            )
        ]
    )


def _ctx(
    history: dict[str, pd.DataFrame],
    features: pd.DataFrame,
    *,
    strength: pd.DataFrame | None = None,
    roles: pd.DataFrame | None = None,
) -> StrategyContext:
    kwargs = {} if strength is None else {"theme_strength_history": strength}
    return StrategyContext(
        date=DATE,
        market={"date": DATE, "stage": "启动"},
        regime={},
        themes=pd.DataFrame(),
        features=features,
        history=history,
        anchor_codes=set(),
        config=load_config(),
        theme_roles=pd.DataFrame() if roles is None else roles,
        **kwargs,
    )


def test_load_includes_is_dt_and_theme_strength_history(tmp_db):
    db = tmp_db
    db.upsert(
        "trade_calendar",
        pd.DataFrame({"date": ["2024-03-13", "2024-03-14", DATE]}),
    )
    db.upsert("market_daily", pd.DataFrame([{"date": DATE, "stage": "启动"}]))
    db.upsert(
        "stock_daily_features",
        pd.DataFrame(
            [
                {
                    **_bar(day, CODE, 10.0, theme=THEME),
                    "is_dt": offset == 2,
                }
                for offset, day in enumerate(["2024-03-13", "2024-03-14", DATE])
            ]
        ),
    )
    db.upsert("theme_strength_daily", _strength([2, 5, 6], max_board=[1, 3, 4]))

    ctx = StrategyContext.load(db, load_config(), DATE, lookback=5)

    hist = ctx.hist(CODE)
    assert "is_dt" in hist.columns
    assert bool(hist.iloc[-1]["is_dt"]) is True
    assert len(ctx.theme_strength_history) == 3
    row = ctx.theme_strength_row(THEME)
    assert row["zt_count"] == 6
    assert row["max_board"] == 4


def test_theme_launch_info_detects_batch_launch():
    strength = _strength(
        [2, 7, 5, 4, 6],
        zt_20cm=[0, 1, 0, 0, 1],
        persistence=[1, 2, 3, 3, 4],
        max_board=[1, 3, 4, 3, 4],
    )
    ctx = _ctx({}, _features([]), strength=strength)

    info = ctx.theme_launch_info(THEME)

    assert info["ok"] is True
    assert info["launch_zt"] == 7
    assert info["launch_date"] == TRADE_DATES[-4]
    assert info["max_zt"] == 7
    assert info["has_20cm"] is True
    assert info["persistence"] == 4
    assert info["zt_count"] == 6
    assert info["max_board"] == 4


def test_theme_launch_info_without_history_returns_empty():
    ctx = _ctx({}, _features([]))

    assert ctx.theme_launch_info(THEME) == {
        "ok": False,
        "launch_date": "",
        "launch_zt": 0,
        "max_zt": 0,
        "persistence": 0,
        "has_20cm": False,
        "zt_count": 0,
        "max_board": 0,
    }


def test_theme_launch_info_limits_to_cycle_start():
    strength = _strength([9, 8, 3, 4, 5, 4, 3])
    roles = pd.DataFrame(
        [
            {
                "date": DATE,
                "theme_id": THEME_ID,
                "theme_name": THEME,
                "code": TREND,
                "role": "趋势龙",
                "role_rank": 1,
                "cycle_start_date": TRADE_DATES[2],
                "theme_launch_date": TRADE_DATES[2],
            }
        ]
    )
    ctx = _ctx({}, _features([TREND]), strength=strength, roles=roles)

    info = ctx.theme_launch_info(THEME, min_launch_zt=5)

    assert info["launch_zt"] == 5
    assert info["launch_date"] == TRADE_DATES[4]
    assert info["max_zt"] == 9
    assert info["ok"] is False


def test_theme_pullback_stats_median_and_members():
    history = {
        CODE: _hist(
            [10.0, 10.5, 11.0, 12.0, 11.5, 11.0, 10.8],
            dt_indexes={6},
            last_zt=True,
        ),
        PEER: _hist([10.0, 10.2, 10.4, 10.6, 10.0, 9.5, 9.0], code=PEER),
        TREND: _hist([10.0, 10.0, 10.0, 10.0], code=TREND),
    }
    ctx = _ctx(history, _features([CODE, PEER, TREND]))

    stats = ctx.theme_pullback_stats(THEME)

    assert stats["members"] == 2
    assert stats["median_drawdown"] == pytest.approx(0.1255, abs=1e-3)
    assert stats["mean_drawdown"] == stats["median_drawdown"]
    assert stats["dt_count"] == 1
    assert stats["zt_count"] == 1


def test_theme_pullback_stats_members_insufficient():
    history = {TREND: _hist([10.0, 10.0, 10.0, 10.0], code=TREND)}
    ctx = _ctx(history, _features([TREND]))

    stats = ctx.theme_pullback_stats(THEME)

    assert stats == {
        "members": 0,
        "median_drawdown": 0.0,
        "mean_drawdown": 0.0,
        "dt_count": 0,
        "zt_count": 0,
    }


def test_theme_health_negative_feedback_from_trend_dt():
    history = {
        TREND: _hist(
            [12.0, 11.0, 10.5, 10.0, 9.5, 9.5, 9.0],
            code=TREND,
            dt_indexes={4, 5},
        )
    }
    roles = pd.DataFrame(
        [
            {
                "date": DATE,
                "theme_id": THEME_ID,
                "theme_name": THEME,
                "code": TREND,
                "role": "趋势龙",
                "role_rank": 1,
            }
        ]
    )
    ctx = _ctx(history, _features([TREND]), roles=roles)

    health = ctx.theme_health(THEME)

    assert health["trend_code"] == TREND
    assert health["trend_dt"] == 2
    assert health["negative_feedback"] is True
    assert 0.0 <= health["score"] <= 100.0
    assert "跌停" in health["reason"]


def test_missing_theme_strength_history_degrades():
    history = {CODE: _hist([10.0] * 7)}
    ctx = _ctx(history, _features([CODE]))

    assert ctx.theme_strength_row(THEME) == {}
    assert ctx.theme_launch_info(THEME)["ok"] is False
    health = ctx.theme_health(THEME)
    assert health["trend_code"] == ""
    assert health["trend_drawdown"] == 0.0
    assert health["negative_feedback"] is False
    assert 0.0 <= health["score"] <= 100.0
