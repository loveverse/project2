"""绕异动二波情绪闸门：高度突破、晋级率、赚钱效应、首板溢价与异动反馈。"""

from __future__ import annotations

import pandas as pd
import pytest

from qd.config import load_config
from qd.strategies.base import StrategyContext
from qd.strategies.emotion_gate import evaluate_emotion

DATE = "2024-03-01"
DATES = pd.bdate_range(end=DATE, periods=25).strftime("%Y-%m-%d").tolist()
PREV_DATE = DATES[-2]


def _market_rows(today: dict | None = None, *, days: int = 25) -> list[dict]:
    dates = DATES[-days:]
    rows = [
        {
            "date": day,
            "max_board": 2,
            "promotion_rate_all": 0.10,
            "prev_zt_avg_ret": 0.01,
            "first_board_premium": 0.005,
            "stage": "发酵",
        }
        for day in dates
    ]
    if today:
        rows[-1].update(today)
    return rows


def _ctx(
    rows: list[dict],
    *,
    regulation: list[dict] | None = None,
    history: dict[str, pd.DataFrame] | None = None,
    stage: str | None = None,
) -> StrategyContext:
    market_stage = stage or (rows[-1].get("stage") if rows else "发酵")
    return StrategyContext(
        date=DATE,
        market={"date": DATE, "stage": market_stage, "index_ret": 2.0},
        regime={},
        themes=pd.DataFrame(),
        features=pd.DataFrame(),
        history=history or {},
        anchor_codes=set(),
        config=load_config(),
        market_history=pd.DataFrame(rows),
        regulation_history=pd.DataFrame(regulation or []),
    )


def test_strong_emotion_allows_anomaly_second_wave():
    rows = _market_rows(
        {
            "max_board": 5,
            "promotion_rate_all": 0.30,
            "prev_zt_avg_ret": 0.02,
            "first_board_premium": 0.01,
        }
    )
    result = evaluate_emotion(_ctx(rows))

    assert result["allowed"] is True
    assert result["level"] == "strong"
    assert result["signals"]["height_break"] is True
    assert result["signals"]["promotion_break"] is True
    assert result["signals"]["money_effect"] is True
    assert result["signals"]["first_board_premium"] is True
    assert result["signals"]["anomaly_feedback"] is True
    assert result["score"] > 60


@pytest.mark.parametrize("stage", ["冰点", "退潮"])
def test_weak_stage_blocks_anomaly_second_wave(stage):
    rows = _market_rows({"max_board": 5, "promotion_rate_all": 0.30}, days=25)
    result = evaluate_emotion(_ctx(rows, stage=stage))

    assert result["allowed"] is False
    assert result["level"] == "weak"
    assert 0.0 <= result["score"] <= 30.0
    assert any(stage in reason for reason in result["reasons"])


def test_negative_money_effect_and_low_promotion_blocks():
    rows = _market_rows(
        {
            "max_board": 2,
            "promotion_rate_all": 0.05,
            "prev_zt_avg_ret": -0.03,
            "first_board_premium": 0.01,
        }
    )
    result = evaluate_emotion(_ctx(rows))

    assert result["allowed"] is False
    assert result["level"] == "weak"
    assert "昨日涨停平均收益" in " ".join(result["reasons"])


def test_negative_first_board_premium_without_height_break_blocks():
    rows = _market_rows(
        {
            "max_board": 2,
            "promotion_rate_all": 0.10,
            "prev_zt_avg_ret": 0.01,
            "first_board_premium": -0.01,
        }
    )
    result = evaluate_emotion(_ctx(rows))

    assert result["allowed"] is False
    assert result["signals"]["height_break"] is False
    assert any("首板溢价" in reason for reason in result["reasons"])


def _breakout_hist(code: str, t1_ret: float) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {"date": PREV_DATE, "code": code, "is_zt": True, "pct_chg": 10.0},
            {"date": DATE, "code": code, "is_zt": False, "pct_chg": t1_ret},
        ]
    )


def test_anomaly_feedback_negative_average_blocks():
    rows = _market_rows({"max_board": 5, "promotion_rate_all": 0.30})
    regulation = [{"date": PREV_DATE, "code": "600001", "dev30": 220.0}]
    history = {"600001": _breakout_hist("600001", -5.0)}

    result = evaluate_emotion(_ctx(rows, regulation=regulation, history=history))

    assert result["signals"]["anomaly_feedback"] is False
    assert result["allowed"] is False
    assert result["level"] == "weak"
    assert result["evidence"]["anomaly_feedback"]["avg_return"] == pytest.approx(-0.05)


def test_anomaly_feedback_limit_down_blocks_even_with_positive_average():
    rows = _market_rows({"max_board": 5, "promotion_rate_all": 0.30})
    regulation = [
        {"date": PREV_DATE, "code": "600001", "dev30": 220.0},
        {"date": PREV_DATE, "code": "600002", "dev30": 210.0},
        {"date": PREV_DATE, "code": "600003", "dev30": 205.0},
    ]
    history = {
        "600001": _breakout_hist("600001", -10.0),
        "600002": _breakout_hist("600002", 7.0),
        "600003": _breakout_hist("600003", 7.0),
    }

    result = evaluate_emotion(_ctx(rows, regulation=regulation, history=history))

    feedback = result["evidence"]["anomaly_feedback"]
    assert feedback["avg_return"] > -0.02
    assert feedback["limit_down"] == ["600001"]
    assert result["signals"]["anomaly_feedback"] is False
    assert result["allowed"] is False


def test_future_data_does_not_change_result():
    rows = _market_rows({"max_board": 5, "promotion_rate_all": 0.30})
    ctx = _ctx(rows)
    baseline = evaluate_emotion(ctx)

    future = pd.DataFrame(
        [
            {
                "date": "2024-03-04",
                "max_board": 20,
                "promotion_rate_all": 0.90,
                "prev_zt_avg_ret": 0.10,
                "first_board_premium": 0.10,
                "stage": "高潮",
            },
            {
                "date": "2024-03-05",
                "max_board": 30,
                "promotion_rate_all": 0.95,
                "prev_zt_avg_ret": 0.15,
                "first_board_premium": 0.15,
                "stage": "高潮",
            },
        ]
    )
    ctx.market_history = pd.concat(
        [pd.DataFrame(rows), future], ignore_index=True
    )
    after = evaluate_emotion(ctx)

    assert after == baseline


def test_disabled_gate_always_allows():
    rows = _market_rows({"max_board": 2, "prev_zt_avg_ret": -0.05})
    cfg = load_config()
    cfg["strategies"]["emotion_gate"]["enabled"] = False
    ctx = _ctx(rows, stage="冰点")
    ctx.config = cfg

    result = evaluate_emotion(ctx, cfg)

    assert result["allowed"] is True
    assert result["level"] == "neutral"
