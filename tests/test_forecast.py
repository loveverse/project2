"""次日情绪情景预测测试。"""

from __future__ import annotations

import pandas as pd
import pytest

from qd.predict.forecast import compute_forecast, direction, heat_bucket


def _market(n: int = 90) -> pd.DataFrame:
    stages = ["修复", "启动", "发酵", "高潮", "分歧", "退潮", "冰点", "修复"]
    rows = []
    for i in range(n):
        rows.append(
            {
                "date": f"2024-{(i // 28) + 1:02d}-{(i % 28) + 1:02d}",
                "stage": stages[i % len(stages)],
                "raw_stage": stages[i % len(stages)],
                "heat": 20 + (i % 5) * 15,
                "zt_count": 30 + i % 20,
                "prev_zt_median_ret": round(-1 + (i % 7) * 0.8, 2),
            }
        )
    return pd.DataFrame(rows)


def test_direction_and_bucket():
    assert direction("启动", "发酵") == "升温"
    assert direction("高潮", "分歧") == "降温"
    assert direction("分歧", "退潮") == "降温"
    assert direction("冰点", "冰点") == "延续"
    assert direction("冰点", "修复") == "升温"
    assert heat_bucket(5) == "0-20"
    assert heat_bucket(85) == "80-100"


def test_forecast_probabilities_and_intervals():
    market = _market()
    fc = compute_forecast(market, market.iloc[-1]["date"], min_samples=5)
    assert fc["samples"] > 0
    total = fc["stage_up_prob"] + fc["stage_flat_prob"] + fc["stage_down_prob"]
    assert total == pytest.approx(1.0, abs=0.02)
    assert fc["zt_p25"] <= fc["zt_p50"] <= fc["zt_p75"]
    assert fc["premium_p25"] <= fc["premium_p50"] <= fc["premium_p75"]
    assert fc["fallback"] in ("stage_bucket", "stage", "all")


def test_forecast_no_lookahead():
    market = _market(40)
    as_of = market.iloc[29]["date"]
    base = compute_forecast(market, as_of, min_samples=5)
    future = _market(20).assign(date=[f"2025-01-{i + 1:02d}" for i in range(20)])
    extended = pd.concat([market, future], ignore_index=True)
    again = compute_forecast(extended, as_of, min_samples=5)
    assert base == again
