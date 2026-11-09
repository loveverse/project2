"""持仓对账、T+1 可卖推断、收益曲线与每日建议。"""

from __future__ import annotations

import pandas as pd
import pytest

from qd.config import load_config
from qd.portfolio.advice import build_advice
from qd.portfolio.models import Holding, Snapshot
from qd.portfolio.reconcile import compare_with_plan, infer_trades, reconcile
from qd.portfolio.valuation import enrich, load_snapshot, persist_snapshot

FEATURE_COLS = [
    "date", "code", "name", "close", "open", "high", "low", "preclose", "pct_chg",
    "amount", "boards", "theme", "industry", "is_st",
]


def _seed(db, date: str, rows: list[tuple[str, str, float, str]], stage: str = "发酵") -> None:
    feats = []
    for code, name, close, theme in rows:
        feats.append({
            "date": date, "code": code, "name": name, "close": close, "open": close,
            "high": close, "low": close, "preclose": close, "pct_chg": 0.0, "amount": 1e8,
            "boards": 1, "theme": theme, "industry": theme, "is_st": False,
        })
    db.upsert("stock_daily_features", pd.DataFrame(feats), FEATURE_COLS)
    db.upsert(
        "market_daily",
        pd.DataFrame([{"date": date, "zt_count": 10, "dt_count": 0, "max_board": 3, "heat": 60.0,
                       "stage": stage, "raw_stage": stage, "position_suggestion": 0.5}]),
        ["date", "zt_count", "dt_count", "max_board", "heat", "stage", "raw_stage", "position_suggestion"],
    )
    db.upsert("trade_calendar", pd.DataFrame({"date": [date]}), ["date"])


def _snapshot(date: str, holdings: list[Holding], cash: float, total: float) -> Snapshot:
    return Snapshot(trade_date=date, holdings=holdings, cash=cash, total_equity=total)


def test_reconcile_infers_buy_sell_and_t1_available(tmp_db):
    _seed(tmp_db, "2024-01-04", [("600000", "浦发银行", 11.0, "算力")])
    day1 = _snapshot("2024-01-04", [Holding("600000", "浦发银行", 1000, cost_price=10.0)], 39000.0, 50000.0)
    persist_snapshot(tmp_db, day1, force=True)

    _seed(tmp_db, "2024-01-05", [("600000", "浦发银行", 12.0, "算力"), ("600001", "华夏银行", 8.0, "医药")])
    day2 = _snapshot(
        "2024-01-05",
        [
            Holding("600000", "浦发银行", 1200, cost_price=10.0),
            Holding("600001", "华夏银行", 500, cost_price=8.0),
        ],
        30000.0,
        50000.0,
    )
    enrich(tmp_db, day2)
    # 今日新增买入 T+1 不可卖：老票可卖 1000，新票可卖 0
    assert day2.holding("600000").available_shares == 1000
    assert day2.holding("600001").available_shares == 0

    result = reconcile(tmp_db, day2, load_config())
    trades = {(t["code"], t["side"]): t["shares"] for t in result["trades"]}
    assert trades[("600000", "buy")] == 200
    assert trades[("600001", "buy")] == 500
    assert all(t["amount_estimated"] is True for t in result["trades"])


def test_partial_equity_when_cash_missing(tmp_db):
    _seed(tmp_db, "2024-01-05", [("600000", "浦发银行", 11.0, "算力")])
    snap = Snapshot(trade_date="2024-01-05", holdings=[Holding("600000", "浦发银行", 1000, cost_price=10.0)])
    enrich(tmp_db, snap)
    assert snap.is_complete is False
    assert snap.total_equity is None
    assert snap.market_value == pytest.approx(11000.0)
    assert any("partial" in w for w in snap.warnings)


def test_compare_with_plan_marks_execution(tmp_db):
    _seed(tmp_db, "2024-01-04", [("600000", "浦发银行", 11.0, "算力")], stage="启动")
    tmp_db.upsert(
        "signals",
        pd.DataFrame([{
            "date": "2024-01-04", "strategy": "dragon_capture", "code": "600000", "name": "浦发银行",
            "score": 80.0, "grade": "核心", "buy_condition": "T+1 开盘", "ref_price": 11.0,
            "stop_price": 10.45, "target_price": 12.1, "max_hold": 5, "priority": 1,
            "reasons_json": "[]", "risks_json": "[]", "theme": "算力", "anchor_relation": "none",
            "auction_state": "",
        }]),
        ["date", "strategy", "code", "name", "score", "grade", "buy_condition", "ref_price",
         "stop_price", "target_price", "max_hold", "priority", "reasons_json", "risks_json",
         "theme", "anchor_relation", "auction_state"],
    )
    day2 = _snapshot("2024-01-05", [Holding("600000", "浦发银行", 500, cost_price=11.0)], 44500.0, 50000.0)
    _seed(tmp_db, "2024-01-05", [("600000", "浦发银行", 11.0, "算力")], stage="启动")
    persist_snapshot(tmp_db, day2, force=True)
    outcomes = compare_with_plan(tmp_db, day2, "2024-01-04", load_config())
    row = next(o for o in outcomes if o["code"] == "600000")
    assert row["executed"] is True
    assert row["actual_shares"] == 500
    assert row["violated_cap"] is False


def test_advice_stop_reduce_add(tmp_db):
    plan_date = "2024-01-04"
    _seed(tmp_db, plan_date, [("600000", "浦发银行", 10.5, "算力")], stage="发酵")
    _seed(tmp_db, "2024-01-05",
          [("600000", "浦发银行", 11.0, "算力"),
           ("600001", "华夏银行", 7.0, "医药"),
           ("600002", "宁德时代", 20.0, "半导体")], stage="发酵")
    tmp_db.upsert(
        "signals",
        pd.DataFrame([{
            "date": plan_date, "strategy": "dragon_capture", "code": "600000", "name": "浦发银行",
            "score": 80.0, "grade": "核心", "buy_condition": "", "ref_price": 10.5,
            "stop_price": 10.0, "target_price": 11.6, "max_hold": 5, "priority": 1,
            "reasons_json": "[]", "risks_json": "[]", "theme": "算力", "anchor_relation": "none",
            "auction_state": "",
        }]),
        ["date", "strategy", "code", "name", "score", "grade", "buy_condition", "ref_price",
         "stop_price", "target_price", "max_hold", "priority", "reasons_json", "risks_json",
         "theme", "anchor_relation", "auction_state"],
    )
    snap = _snapshot(
        "2024-01-05",
        [
            Holding("600000", "浦发银行", 1000, cost_price=10.0, stop_price=10.45, theme="算力"),
            Holding("600001", "华夏银行", 1000, cost_price=8.0, stop_price=8.0, theme="医药"),
            Holding("600002", "宁德时代", 2000, cost_price=19.0, stop_price=18.0, theme="半导体"),
        ],
        cash=42000.0,
        total=100000.0,
    )
    enrich(tmp_db, snap)
    result = build_advice(tmp_db, load_config(), snap, plan_date)
    actions = {a["code"]: a for a in result["advice"]}

    assert actions["600001"]["action"] == "STOP"
    assert actions["600001"]["target_shares"] == 0
    assert actions["600002"]["action"] == "REDUCE"
    assert actions["600002"]["target_shares"] < 2000
    assert actions["600000"]["action"] == "ADD"
    assert actions["600000"]["target_shares"] > 1000
    assert result["summary"]["STOP"] == 1


def test_advice_regulated_holding_exits(tmp_db):
    plan_date = "2024-01-04"
    _seed(tmp_db, plan_date, [("600003", "监管候选", 9.0, "算力")], stage="发酵")
    _seed(tmp_db, "2024-01-05", [("600000", "浦发银行", 11.0, "算力")], stage="发酵")
    tmp_db.upsert(
        "signals",
        pd.DataFrame([{
            "date": plan_date, "strategy": "dragon_capture", "code": "600003", "name": "监管候选",
            "score": 80.0, "grade": "核心", "buy_condition": "", "ref_price": 9.0,
            "stop_price": 8.5, "target_price": 10.0, "max_hold": 5, "priority": 1,
            "reasons_json": "[]", "risks_json": "[]", "theme": "算力", "anchor_relation": "none",
            "auction_state": "",
        }]),
        ["date", "strategy", "code", "name", "score", "grade", "buy_condition", "ref_price",
         "stop_price", "target_price", "max_hold", "priority", "reasons_json", "risks_json",
         "theme", "anchor_relation", "auction_state"],
    )
    tmp_db.upsert(
        "stock_regulation_daily",
        pd.DataFrame([
            {
                "date": "2024-01-05", "code": "600000", "reg_state": "严重异常",
                "is_black_room": True, "trade_forbidden": True,
            },
            {
                "date": plan_date, "code": "600003", "reg_state": "重点监控",
                "is_black_room": True, "trade_forbidden": True,
            },
        ]),
        ["date", "code", "reg_state", "is_black_room", "trade_forbidden"],
    )
    snap = _snapshot(
        "2024-01-05",
        [Holding("600000", "浦发银行", 1000, cost_price=10.0, stop_price=10.45, theme="算力")],
        cash=89000.0,
        total=100000.0,
    )
    enrich(tmp_db, snap)
    result = build_advice(tmp_db, load_config(), snap, plan_date)
    row = next(a for a in result["advice"] if a["code"] == "600000")
    assert row["action"] == "EXIT"
    assert row["target_shares"] == 0
    assert "监管/重点监控" in row["reason"]
    # 监管股不得作为新开仓候选
    assert all(item["code"] != "600003" for item in result["openings"])


def test_load_snapshot_roundtrip(tmp_db):
    _seed(tmp_db, "2024-01-05", [("600000", "浦发银行", 11.0, "算力")])
    snap = _snapshot("2024-01-05", [Holding("600000", "浦发银行", 1000, cost_price=10.0)], 89000.0, 100000.0)
    persist_snapshot(tmp_db, snap, force=True)
    loaded = load_snapshot(tmp_db, "2024-01-05")
    assert loaded is not None
    assert loaded.holdings[0].code == "600000"
    assert loaded.holdings[0].shares == 1000
    assert loaded.total_equity == pytest.approx(100000.0)
