"""次日计划可执行字段、资金口径、旧库迁移与 API 合并测试。"""

from __future__ import annotations

import duckdb
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from qd.api.app import create_app
from qd.api.routes_plan import _group_signals
from qd.config import load_config
from qd.predict import daily_selection, planner
from qd.predict.planner import SIGNAL_COLS, make_plan
from qd.store.db import Database
from qd.strategies.base import Candidate

NEW_COLS = [
    "entry_mode", "trigger_low", "trigger_high", "shares", "risk_amount",
    "invalidation_json", "capital_source", "position_hint",
    "boards", "theme_state", "fallback_json",
    "setup", "identities", "primary_identity", "dragon_state", "exit_hint", "take_profit_mode",
    "reg_state", "is_black_room", "anchor_warning", "anchor_health", "score_json",
]


def _candidate(code: str, name: str, score: float, theme: str = "算力") -> Candidate:
    return Candidate(
        code=code,
        name=name,
        strategy="dragon_capture",
        score=score,
        grade="核心" if score >= 75 else ("备选" if score >= 60 else "观察"),
        stage="发酵",
        theme=theme,
        anchor_relation="none",
        buy_condition="T+1 开盘",
        ref_price=10.0,
        stop_price=9.5,
        target_price=11.0,
        max_hold=5,
        priority=1,
        reasons=["测试理由"],
        risks=["测试风险"],
        position_hint=0.2,
    )


def _seed_plan_inputs(db: Database) -> None:
    db.upsert(
        "market_daily",
        pd.DataFrame([{
            "date": "2024-03-01", "stage": "发酵", "raw_stage": "发酵", "heat": 60.0,
            "zt_count": 20, "dt_count": 2, "prev_zt_median_ret": 0.01,
        }]),
    )
    features = pd.DataFrame([
        {
            "date": "2024-03-01", "code": "600000", "name": "核心股", "close": 10.0,
            "open": 9.5, "high": 10.0, "low": 9.4, "preclose": 9.09, "pct_chg": 10.0,
            "amount": 1e8, "boards": 4, "is_zt": True, "is_one_word": False, "is_st": False,
            "theme": "算力", "industry": "算力",
        },
        {
            "date": "2024-03-01", "code": "600001", "name": "观察股", "close": 8.0,
            "open": 8.0, "high": 8.1, "low": 7.9, "preclose": 7.9, "pct_chg": 1.0,
            "amount": 1e8, "boards": 0, "is_zt": False, "is_one_word": False, "is_st": False,
            "theme": "医药", "industry": "医药",
        },
        {
            "date": "2024-03-01", "code": "600002", "name": "*ST退市", "close": 5.0,
            "open": 5.0, "high": 5.0, "low": 5.0, "preclose": 5.0, "pct_chg": 0.0,
            "amount": 1e8, "boards": 0, "is_zt": False, "is_one_word": False, "is_st": True,
            "theme": "算力", "industry": "算力",
        },
    ])
    db.upsert("stock_daily_features", features, list(features.columns))

    dates = pd.bdate_range("2024-01-31", periods=20).strftime("%Y-%m-%d").tolist()
    bars = pd.DataFrame(
        [
            {"code": code, "date": day, "amount": 1e8}
            for code in ("600000", "600001", "600002")
            for day in dates
        ]
    )
    db.upsert("daily_bars", bars, ["code", "date", "amount"])


def _fake_collect(ctx, cfg=None):
    return [
        _candidate("600000", "核心股", 80.0),
        _candidate("600001", "观察股", 55.0, theme="医药"),
        _candidate("600002", "*ST退市", 78.0),
    ]


def _run_plan(tmp_db, monkeypatch, cfg):
    monkeypatch.setattr(daily_selection, "collect", _fake_collect)
    _seed_plan_inputs(tmp_db)
    return make_plan(tmp_db, cfg, "2024-03-01", write=True)


def test_reference_capital_source(tmp_db, monkeypatch):
    cfg = load_config()
    cfg["backtest"]["capital"] = 100000
    plan = _run_plan(tmp_db, monkeypatch, cfg)
    assert plan["capital_source"] == "reference"
    assert plan["capital"] == pytest.approx(100000)
    assert plan["equity"] == pytest.approx(100000)
    assert plan["max_positions"] == 4
    assert plan["risk_state"]["state"] == "normal"
    assert all(c["capital_source"] == "reference" for c in plan["candidates"])


def test_portfolio_capital_source_uses_snapshot(tmp_db, monkeypatch):
    cfg = load_config()
    _seed_plan_inputs(tmp_db)
    tmp_db.upsert(
        "portfolio_snapshots",
        pd.DataFrame([{
            "snapshot_id": "snap-1", "trade_date": "2024-03-01", "source": "text",
            "confidence": 0.9, "cash": 40000.0, "total_equity": 100000.0, "is_complete": True,
        }]),
    )
    tmp_db.upsert(
        "positions",
        pd.DataFrame([{
            "snapshot_id": "snap-1", "code": "600003", "name": "旧持仓", "shares": 2000,
            "market_value": 20000.0, "current_price": 10.0, "theme": "医药",
        }]),
    )
    monkeypatch.setattr(daily_selection, "collect", _fake_collect)
    plan = make_plan(tmp_db, cfg, "2024-03-01", write=True)
    assert plan["capital_source"] == "portfolio"
    assert plan["capital"] == pytest.approx(40000)
    assert plan["equity"] == pytest.approx(100000)
    assert all(c["capital_source"] == "portfolio" for c in plan["candidates"])


def test_executable_fields_and_lot_size(tmp_db, monkeypatch):
    cfg = load_config()
    plan = _run_plan(tmp_db, monkeypatch, cfg)
    stored = tmp_db.query("SELECT * FROM signals WHERE date = '2024-03-01' ORDER BY score DESC")
    assert len(stored) == 3
    assert set(NEW_COLS).issubset(set(stored.columns))

    core = next(c for c in plan["candidates"] if c["code"] == "600000")
    assert core["entry_mode"] == "auction"
    assert core["trigger_low"] == pytest.approx(9.9)
    # 10% 板：min(10*1.07, 涨停价 11*0.99) = 10.7
    assert core["trigger_high"] == pytest.approx(10.7)
    assert core["shares"] % 100 == 0 and core["shares"] > 0
    assert core["risk_amount"] == pytest.approx(2000.0)
    assert len(core["invalidation"]) >= 4
    text = " ".join(core["invalidation"])
    assert "低开超过 1%" in text
    assert "涨幅超过" in text
    assert "锚定股断板或炸板" in text
    assert "可用资金/仓位不足" in text

    watch = next(c for c in plan["candidates"] if c["code"] == "600001")
    assert watch["grade"] == "观察"
    assert watch["entry_mode"] == "none"
    assert watch["shares"] == 0

    st = next(c for c in plan["candidates"] if c["code"] == "600002")
    assert st["shares"] == 0
    assert st["entry_mode"] == "none"
    assert any("ST" in item for item in st["invalidation"])

    row = stored[stored["code"] == "600000"].iloc[0]
    assert row["entry_mode"] == "auction"
    assert int(row["shares"]) == core["shares"]
    assert str(row["invalidation_json"]).startswith("[")
    assert int(plan["executable_count"]) == 1


def test_event_bonus_merges_into_candidate_score():
    cand = _candidate("600000", "核心股", 72.0).to_dict()
    planner._apply_event_bonus([cand], {"600000": 8})
    assert cand["score"] == pytest.approx(80.0)
    assert cand["grade"] == "核心"
    assert cand["meta"]["event_bonus"] == 8
    assert any("事件催化 +8" in item for item in cand["reasons"])

    # 加分后封顶 100
    high = _candidate("600001", "乙", 95.0).to_dict()
    planner._apply_event_bonus([high], {"600001": 10})
    assert high["score"] == pytest.approx(100.0)


def test_old_database_migration_adds_signal_columns(tmp_path):
    path = str(tmp_path / "old.duckdb")
    conn = duckdb.connect(path)
    conn.execute(
        "CREATE TABLE signals ("
        "date VARCHAR, strategy VARCHAR, code VARCHAR, name VARCHAR, score DOUBLE, grade VARCHAR,"
        "buy_condition VARCHAR, ref_price DOUBLE, stop_price DOUBLE, target_price DOUBLE,"
        "max_hold INTEGER, priority INTEGER, reasons_json VARCHAR, risks_json VARCHAR,"
        "theme VARCHAR, anchor_relation VARCHAR, auction_state VARCHAR,"
        "PRIMARY KEY (date, strategy, code))"
    )
    conn.close()

    db = Database(path)
    db.init_schema()
    cols = set(
        db.query("SELECT column_name FROM duckdb_columns() WHERE table_name = 'signals'")["column_name"].astype(str)
    )
    assert set(NEW_COLS).issubset(cols)

    db.upsert(
        "signals",
        pd.DataFrame([{
            "date": "2024-03-01", "strategy": "dragon_capture", "code": "600000", "name": "核心股",
            "score": 80.0, "grade": "核心", "buy_condition": "T+1", "ref_price": 10.0,
            "stop_price": 9.5, "target_price": 11.0, "max_hold": 5, "priority": 1,
            "reasons_json": "[]", "risks_json": "[]", "theme": "算力", "anchor_relation": "none",
            "auction_state": "pending", "entry_mode": "auction", "trigger_low": 9.8,
            "trigger_high": 10.7, "shares": 3000, "risk_amount": 2000.0,
            "invalidation_json": '["竞价低开超过 2%"]', "capital_source": "reference",
            "position_hint": 0.2, "boards": 2, "theme_state": "小主线", "fallback_json": "[]",
            "setup": "启动最强", "identities": '["总龙", "先于"]', "primary_identity": "总龙",
            "dragon_state": "确认", "exit_hint": "", "take_profit_mode": "trailing",
            "reg_state": "", "is_black_room": False, "anchor_warning": "",
            "anchor_health": "", "score_json": "{}",
        }]),
        SIGNAL_COLS,
    )
    assert db.count("signals") == 1


def test_group_signals_keeps_highest_score_executable_fields():
    frame = pd.DataFrame([
        {
            "strategy": "catch_up", "code": "600000", "name": "核心股", "score": 65.0,
            "grade": "备选", "priority": 2, "reasons_json": '["A"]', "risks_json": '["RA"]',
            "entry_mode": "open", "trigger_low": 9.8, "trigger_high": 10.7, "shares": 1000,
            "risk_amount": 2000.0, "invalidation_json": '["低分策略"]',
            "capital_source": "reference", "position_hint": 0.1,
        },
        {
            "strategy": "dragon_capture", "code": "600000", "name": "核心股", "score": 80.0,
            "grade": "核心", "priority": 1, "reasons_json": '["B"]', "risks_json": '["RB"]',
            "entry_mode": "auction", "trigger_low": 9.8, "trigger_high": 10.7, "shares": 3000,
            "risk_amount": 2000.0, "invalidation_json": '["高分策略"]',
            "capital_source": "reference", "position_hint": 0.2,
        },
    ])
    grouped = _group_signals(frame)
    assert len(grouped) == 1
    item = grouped[0]
    assert item["strategies"] == ["catch_up", "dragon_capture"]
    assert item["score"] == 80.0
    assert item["entry_mode"] == "auction"
    assert item["shares"] == 3000
    assert item["trigger_low"] == pytest.approx(9.8)
    assert item["trigger_high"] == pytest.approx(10.7)
    assert item["invalidation"] == ["高分策略"]
    assert item["reasons"] == ["A", "B"]
    assert "invalidation_json" not in item


def _setup_collect(ctx, cfg=None):
    cand = _candidate("600000", "核心股", 80.0, theme="算力")
    cand.setup = "低位1进2"
    cand.identity_labels = ["先于", "总龙", "绕异动"]
    cand.take_profit_mode = "trailing"
    return [cand]


def test_plan_writes_setup_identity_exit_fields(tmp_db, monkeypatch):
    cfg = load_config()
    monkeypatch.setattr(daily_selection, "collect", _setup_collect)
    _seed_plan_inputs(tmp_db)
    tmp_db.upsert(
        "stock_identity_daily",
        pd.DataFrame([{
            "date": "2024-03-01", "theme_id": "BK0001", "theme_name": "算力",
            "code": "600000", "name": "核心股",
            "identities": '["总龙", "先于", "绕异动"]', "primary_identity": "总龙",
            "is_early": True, "is_cross": False, "is_anomaly_ok": True,
            "leader_state": "确认",
        }]),
        ["date", "theme_id", "theme_name", "code", "name", "identities",
         "primary_identity", "is_early", "is_cross", "is_anomaly_ok", "leader_state"],
    )
    tmp_db.upsert(
        "theme_end_daily",
        pd.DataFrame([{
            "date": "2024-03-01", "theme_id": "BK0001", "theme_name": "算力",
            "end_date": "2024-03-01", "end_reason": "龙头双跌停",
            "exit_only_until": "2024-03-15",
        }]),
        ["date", "theme_id", "theme_name", "end_date", "end_reason", "exit_only_until"],
    )

    plan = make_plan(tmp_db, cfg, "2024-03-01", write=True)
    cand = next(c for c in plan["candidates"] if c["code"] == "600000")
    assert cand["setup"] == "低位1进2"
    assert cand["identities"] == ["先于", "总龙", "绕异动"]
    assert cand["primary_identity"] == "总龙"
    assert cand["dragon_state"] == "确认"
    assert cand["exit_hint"] == "题材已终结，反抽即离场"
    assert cand["take_profit_mode"] == "trailing"
    # 1进2 触发区间：+2% ~ +7%
    assert cand["trigger_low"] == pytest.approx(10.2)
    assert cand["trigger_high"] == pytest.approx(10.7)

    stored = tmp_db.query("SELECT * FROM signals WHERE date = '2024-03-01'")
    row = stored[stored["code"] == "600000"].iloc[0]
    assert row["setup"] == "低位1进2"
    assert str(row["identities"]).startswith("[")
    assert row["primary_identity"] == "总龙"
    assert row["dragon_state"] == "确认"
    assert row["take_profit_mode"] == "trailing"

    monkeypatch.setattr("qd.api.routes_plan.get_database", lambda: tmp_db)
    monkeypatch.setattr("qd.api.deps.get_database", lambda: tmp_db)
    client = TestClient(create_app())
    body = client.get("/api/plan", params={"date": "2024-03-01"}).json()
    api_cand = next(c for c in body["candidates"] if c["code"] == "600000")
    assert api_cand["setup"] == "低位1进2"
    assert api_cand["identities"] == ["先于", "总龙", "绕异动"]
    assert api_cand["primary_identity"] == "总龙"
    assert api_cand["dragon_state"] == "确认"
    assert api_cand["exit_hint"] == "题材已终结，反抽即离场"
    assert api_cand["take_profit_mode"] == "trailing"
