"""情绪校准快照、策略校准护栏与不使用未来数据。"""

from __future__ import annotations

import pandas as pd

from qd.config import load_config
from qd.learn.calibrate import propose_params
from qd.learn.params import params_from_config
from qd.learn.sentiment_calibration import build_snapshot, latest_snapshot, persist_snapshot

DATES = list(pd.bdate_range("2024-01-02", periods=21).strftime("%Y-%m-%d"))
MARKET_COLS = ["date", "max_board", "promotion_rate_all", "stage", "index_ret"]


def _seed_market(db) -> None:
    """前 20 日最高 5 板、晋级率 0.30；最后一日 7 板、晋级率 0.50。"""
    rows = []
    for date in DATES[:-1]:
        rows.append(
            {
                "date": date, "max_board": 5, "promotion_rate_all": 0.30,
                "stage": "发酵", "index_ret": 0.005,
            }
        )
    rows.append(
        {
            "date": DATES[-1], "max_board": 7, "promotion_rate_all": 0.50,
            "stage": "高潮", "index_ret": 0.012,
        }
    )
    db.upsert("market_daily", pd.DataFrame(rows), MARKET_COLS)


def test_height_break_when_exceed_prior_20_days(tmp_db):
    _seed_market(tmp_db)
    snapshot = build_snapshot(tmp_db, load_config(), DATES[-1])

    assert snapshot["max_board"] == 7
    assert snapshot["height_ceiling_20"] == 5
    assert snapshot["height_break"] is True
    assert snapshot["date"] == DATES[-1]


def test_promotion_break_when_height_break_and_rate_above_median(tmp_db):
    _seed_market(tmp_db)
    snapshot = build_snapshot(tmp_db, load_config(), DATES[-1])

    assert snapshot["height_break"] is True
    assert snapshot["promotion_rate"] == 0.50
    assert snapshot["promotion_median_5"] == 0.30
    assert snapshot["promotion_break"] is True
    assert "晋级率抬升" in snapshot["evidence_json"]


def test_propose_params_aggression_and_guardrail(tmp_db):
    cfg = load_config()
    base = params_from_config(cfg)

    hot = propose_params(
        base, {"strategies": {}}, {}, {}, cfg,
        sentiment={"height_break": True},
    )
    assert hot["stage_position_cap"]["发酵"] > base["stage_position_cap"]["发酵"]
    assert hot["strategies"]["dragon_capture"]["score_min"] < base["strategies"]["dragon_capture"]["score_min"]
    assert hot["meta"]["sentiment"]["height_break"] is True
    assert hot["meta"]["sentiment"]["aggression"] == 1.10

    weak = propose_params(
        base, {"strategies": {}}, {}, {}, cfg,
        sentiment={
            "micro_weak": True,
            "promotion_rate": 0.20,
            "promotion_median_5": 0.40,
        },
    )
    assert weak["stage_position_cap"]["发酵"] < base["stage_position_cap"]["发酵"]
    assert weak["strategies"]["dragon_capture"]["score_min"] > base["strategies"]["dragon_capture"]["score_min"]
    assert weak["meta"]["sentiment"]["micro_weak"] is True
    assert weak["meta"]["sentiment"]["aggression"] == 0.90

    # 所有数值变动不超过 ±10% 护栏
    for params in (hot, weak):
        for stage, value in params["stage_position_cap"].items():
            old = float(base["stage_position_cap"][stage])
            assert abs(float(value) - old) <= abs(old) * 0.10 + 1e-6
        old_score = float(base["strategies"]["dragon_capture"]["score_min"])
        new_score = float(params["strategies"]["dragon_capture"]["score_min"])
        assert abs(new_score - old_score) <= abs(old_score) * 0.10 + 1e-6


def test_snapshot_ignores_future_rows(tmp_db):
    _seed_market(tmp_db)

    # 第 20 个交易日：最后一日（7 板、晋级率 0.50）属于未来数据，不得渗入
    part = build_snapshot(tmp_db, load_config(), DATES[19])
    assert part["max_board"] == 5
    assert part["height_break"] is False
    assert part["promotion_break"] is False

    full = build_snapshot(tmp_db, load_config(), DATES[20])
    assert full["height_break"] is True

    persist_snapshot(tmp_db, full)
    latest = latest_snapshot(tmp_db, DATES[19])
    assert latest == {}
    latest_full = latest_snapshot(tmp_db, DATES[20])
    assert latest_full["date"] == DATES[20]
    assert latest_full["height_break"] is True
    assert latest_full["evidence"]["height"]
