"""大盘风格测试：科技主升、微盘抱团、混沌与阈值边界。"""

from __future__ import annotations

import pandas as pd

from qd.features.market_style import AMOUNT_THRESHOLD, classify_style, compute_style


def _classify(**overrides):
    base = dict(
        amount=2.2e12,
        amount_pct=0.9,
        zt_mv_median=12e9,
        small_ratio=0.25,
        first_ratio=0.4,
        growth_excess=3.0,
        growth_excess_1d=2.0,
        tech_breadth=0.3,
        max_board=5,
        data_complete=True,
    )
    base.update(overrides)
    return classify_style(**base)


def test_tech_main_up():
    result = _classify()
    assert result["style"] == "科技主升"
    assert result["volume_ok"] is True
    assert result["confidence"] == "high"
    assert "科技板块" in result["playbook"]


def test_micro_huddle():
    result = _classify(
        amount=1.3e12, amount_pct=0.3, zt_mv_median=4e9, small_ratio=0.7,
        first_ratio=0.8, growth_excess=-2.0, growth_excess_1d=-1.0,
        tech_breadth=0.15, max_board=3,
    )
    assert result["style"] == "微盘抱团"
    assert result["volume_ok"] is False
    assert "快进快出" in result["playbook"]


def test_chaos():
    result = _classify(
        amount=1.6e12, amount_pct=0.5, zt_mv_median=6e9, small_ratio=0.5,
        first_ratio=0.5, growth_excess=0.0, growth_excess_1d=0.0,
        tech_breadth=0.2, max_board=5,
    )
    assert result["style"] == "混沌"


def test_volume_threshold_boundary():
    below = _classify(amount=AMOUNT_THRESHOLD - 1, zt_mv_median=12e9, growth_excess=3.0, growth_excess_1d=2.0)
    at = _classify(amount=AMOUNT_THRESHOLD, zt_mv_median=12e9, growth_excess=3.0, growth_excess_1d=2.0)
    assert below["volume_ok"] is False
    assert at["volume_ok"] is True


def test_data_note_passthrough():
    result = _classify(data_note="流通市值数据不足")
    assert result["data_note"] == "流通市值数据不足"


FEATURE_COLS = ["date", "code", "amount", "industry", "boards", "is_zt"]
REASON_COLS = ["date", "code", "float_market_cap"]
INDEX_COLS = ["code", "date", "close"]


def _seed(db) -> None:
    dates = ["2026-11-02", "2026-11-03", "2026-11-04", "2026-11-05", "2026-11-06", "2026-11-09"]
    db.upsert(
        "market_daily",
        pd.DataFrame([{"date": day, "total_amount": 2.2e12} for day in dates]),
        ["date", "total_amount"],
    )
    features, reasons = [], []
    for index in range(10):
        code = f"60{index:04d}"
        features.append({
            "date": "2026-11-09", "code": code, "amount": 1e9,
            "industry": "C39计算机、通信和其他电子设备制造业", "boards": 1, "is_zt": True,
        })
        reasons.append({"date": "2026-11-09", "code": code, "float_market_cap": 12e9})
    db.upsert("stock_daily_features", pd.DataFrame(features), FEATURE_COLS)
    db.upsert("stock_limit_reason", pd.DataFrame(reasons), REASON_COLS)
    bars = []
    for index, day in enumerate(dates):
        for code, base in (("sh000001", 3000.0), ("sz399006", 2000.0), ("sh000688", 1000.0)):
            bars.append({"code": code, "date": day, "close": base * (1.0 + index * 0.01)})
    db.upsert("index_bars", pd.DataFrame(bars), INDEX_COLS)


def test_compute_style_with_db(tmp_db):
    _seed(tmp_db)
    result = compute_style(tmp_db, "2026-11-09")
    assert result["available"] is True
    assert result["total_zt"] == 10
    assert result["style"] in ("科技主升", "微盘抱团", "混沌")
    assert result["seesaw"]["note"]


def test_compute_style_empty(tmp_db):
    result = compute_style(tmp_db, "2026-11-09")
    assert result["available"] is False
    assert result["data_note"]
