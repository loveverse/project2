"""分歧买点识别测试：买在分歧（缩量回调、不追涨停）。"""

from __future__ import annotations

import pandas as pd

from qd.config import load_config
from qd.strategies.base import StrategyContext
from qd.strategies.divergence import detect_divergence_second_wave

CODE = "600000"
THEME = "机器人"
DATE = "2024-03-15"


def _row(day: str, close: float, amount: float, boards: int, zt: bool, pct: float | None = None) -> dict:
    if pct is None:
        pct = 10.0 if zt else 0.0
    return {
        "date": day,
        "code": CODE,
        "name": CODE,
        "close": close,
        "open": close * 0.98,
        "high": close * 1.02,
        "low": close * 0.96,
        "preclose": close / (1 + pct / 100.0),
        "pct_chg": pct,
        "amount": amount,
        "boards": boards,
        "is_zt": zt,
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


def _history(today: dict) -> pd.DataFrame:
    rows = [_row(f"2024-02-{index + 1:02d}", 10.0, 1e8, 0, False) for index in range(9)]
    for offset, (close, board) in enumerate(zip([11.0, 12.1, 13.31, 14.64], [1, 2, 3, 4])):
        rows.append(_row(f"2024-03-{offset + 1:02d}", close, 1e8, board, True))
    rows.append(_row("2024-03-13", 13.6, 4e7, 0, False, -7.1))
    rows.append(today)
    return pd.DataFrame(rows)


def _ctx(today: dict) -> StrategyContext:
    themes = pd.DataFrame(
        [{"date": DATE, "theme": THEME, "theme_id": "T_机器人", "zt_count": 6,
          "max_board": 4, "heat": 80.0, "prev_zt_count": 5, "zt_2": 2, "zt_3": 1, "zt_4plus": 1}]
    )
    return StrategyContext(
        date=DATE,
        market={"date": DATE, "stage": "启动", "anchor_code": ""},
        regime={},
        themes=themes,
        features=pd.DataFrame([today]),
        history={CODE: _history(today)},
        anchor_codes=set(),
        config=load_config(),
        theme_v2=themes,
        theme_roles=pd.DataFrame(),
        mainline=pd.DataFrame(),
        lifecycle=pd.DataFrame(),
        identity=pd.DataFrame(),
        theme_end=pd.DataFrame(),
    )


def _today(zt: bool = False) -> dict:
    return _row(DATE, 13.0, 4e7, 0, zt, 10.0 if zt else -4.4)


def test_detect_divergence_on_pullback_day():
    ctx = _ctx(_today())
    setup = detect_divergence_second_wave(ctx, ctx.features.iloc[0], CODE, THEME)
    assert setup is not None
    assert setup["mode"] == "分歧低吸"
    assert setup["peak_board"] == 4
    assert setup["pullback_days"] == 1
    assert setup["trigger_zt"] is False


def test_detect_rejects_limit_up_day():
    ctx = _ctx(_today(zt=True))
    assert detect_divergence_second_wave(ctx, ctx.features.iloc[0], CODE, THEME) is None
