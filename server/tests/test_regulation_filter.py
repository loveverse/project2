"""监管锚定与交易约束：策略过滤、题材终结闸门与计划接口。"""

from __future__ import annotations

import json

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from qd.api.app import create_app
from qd.config import load_config
from qd.features.theme_end import detect_theme_ends
from qd.predict.planner import SIGNAL_COLS
from qd.store.db import Database
from qd.strategies import registry
from qd.strategies.base import ANCHOR_WARNING, Candidate, StrategyContext

DATE = "2024-03-01"
THEME_ID = "BK1"
THEME_NAME = "机器人"
LEADER = "600001"


def _candidate(code: str, name: str, score: float = 80.0, theme: str = "算力") -> Candidate:
    return Candidate(
        code=code,
        name=name,
        strategy="fake",
        score=score,
        grade="核心",
        stage="发酵",
        theme=theme,
        anchor_relation="none",
        buy_condition="T+1 开盘",
        ref_price=10.0,
        stop_price=9.5,
        target_price=11.0,
        max_hold=5,
        reasons=["测试"],
        risks=[],
        position_hint=0.2,
    )


def _ctx(
    *,
    identity: list[dict] | None = None,
    regulation: list[dict] | None = None,
    theme_v2: list[dict] | None = None,
    features: list[dict] | None = None,
) -> StrategyContext:
    return StrategyContext(
        date=DATE,
        market={"stage": "发酵"},
        regime={},
        themes=pd.DataFrame(),
        features=pd.DataFrame(features or []),
        history={},
        anchor_codes=set(),
        config=load_config(),
        theme_v2=pd.DataFrame(theme_v2 or []),
        identity=pd.DataFrame(identity or []),
        regulation=pd.DataFrame(regulation or []),
    )


# ---------------------------------------------------------------------------
# StrategyContext
# ---------------------------------------------------------------------------
def test_is_trade_forbidden_from_identity():
    ctx = _ctx(
        identity=[
            {
                "date": DATE, "theme_id": THEME_ID, "theme_name": THEME_NAME,
                "code": "600000", "trade_forbidden": True, "is_black_room": False,
                "reg_state": "严重异常",
            },
            {
                "date": DATE, "theme_id": THEME_ID, "theme_name": THEME_NAME,
                "code": "600001", "trade_forbidden": False, "is_black_room": True,
                "reg_state": "",
            },
            {
                "date": DATE, "theme_id": THEME_ID, "theme_name": THEME_NAME,
                "code": "600002", "trade_forbidden": False, "is_black_room": False,
                "reg_state": "重点监控",
            },
            {
                "date": DATE, "theme_id": THEME_ID, "theme_name": THEME_NAME,
                "code": "600003", "trade_forbidden": False, "is_black_room": False,
                "reg_state": "正常",
            },
        ]
    )
    assert ctx.is_trade_forbidden("600000", THEME_NAME) is True
    assert ctx.is_trade_forbidden("600001", THEME_NAME) is True
    assert ctx.is_trade_forbidden("600002", THEME_NAME) is True
    assert ctx.is_trade_forbidden("600003", THEME_NAME) is False
    assert ctx.anchor_warning("600000", THEME_NAME) == ANCHOR_WARNING
    assert ctx.anchor_warning("600003", THEME_NAME) == ""


def test_is_trade_forbidden_from_regulation_table():
    ctx = _ctx(
        regulation=[
            {
                "date": DATE, "code": "600010", "reg_state": "严重异常",
                "is_black_room": True, "trade_forbidden": True,
                "anchor_health": "强负反馈",
            },
            {
                "date": DATE, "code": "600011", "reg_state": "",
                "is_black_room": True, "trade_forbidden": False,
                "anchor_health": "监管观察",
            },
            {
                "date": DATE, "code": "600012", "reg_state": "正常",
                "is_black_room": False, "trade_forbidden": False,
                "anchor_health": "健康",
            },
        ]
    )
    assert ctx.is_trade_forbidden("600010") is True
    assert ctx.is_trade_forbidden("600011") is True
    assert ctx.is_trade_forbidden("600012") is False

    theme_ctx = _ctx(
        theme_v2=[
            {
                "date": DATE, "theme_id": THEME_ID, "theme_name": THEME_NAME,
                "anchor_health": "监管观察",
            }
        ]
    )
    assert theme_ctx.anchor_health(THEME_NAME) == "监管观察"
    assert theme_ctx.anchor_health(THEME_ID) == "监管观察"
    assert theme_ctx.anchor_health("不存在") == ""


# ---------------------------------------------------------------------------
# registry.collect 统一过滤
# ---------------------------------------------------------------------------
class _FakeStrategy:
    name = "fake"
    stages: tuple[str, ...] = ()

    def __init__(self, params=None, cfg=None):
        pass

    def eligible(self, ctx: StrategyContext) -> bool:
        return True

    def generate(self, ctx: StrategyContext) -> list[Candidate]:
        return [_candidate("600000", "监管股"), _candidate("600001", "正常股")]


def test_collect_filters_regulated_candidates(monkeypatch):
    cfg = load_config()
    cfg["strategies"].setdefault("resonance", {})["enabled"] = False
    monkeypatch.setattr(registry, "build_registry", lambda _cfg: [_FakeStrategy()])

    ctx = _ctx(
        regulation=[
            {
                "date": DATE, "code": "600000", "reg_state": "重点监控",
                "is_black_room": True, "trade_forbidden": True,
            }
        ]
    )
    ctx.config = cfg
    merged = registry.collect(ctx, cfg)
    assert [c.code for c in merged] == ["600001"]


# ---------------------------------------------------------------------------
# 题材终结：anchor_health 闸门
# ---------------------------------------------------------------------------
DATES = pd.bdate_range(end="2024-06-28", periods=20).strftime("%Y-%m-%d").tolist()


def _end_inputs(dt_days: tuple[int, ...], zt_count: int = 1):
    features = []
    for index, date in enumerate(DATES):
        features.append(
            {
                "date": date, "code": LEADER, "name": "龙", "close": 10.0,
                "pct_chg": -10.0 if index in dt_days else 0.0,
                "amount": 1e8, "boards": 3, "is_zt": False,
                "is_dt": index in dt_days, "is_broken": True,
            }
        )
        features.append(
            {
                "date": date, "code": "600002", "name": "弟", "close": 10.0,
                "pct_chg": 10.0, "amount": 1e8, "boards": 1, "is_zt": True,
                "is_dt": False, "is_broken": False,
            }
        )
    reasons = pd.DataFrame(
        [
            {
                "date": DATES[index], "code": LEADER, "seal_amount": 1e7,
                "float_market_cap": 1e9, "open_count": 0.0,
            }
            for index in dt_days
        ]
    )
    roles = pd.DataFrame(
        [
            {
                "date": date, "theme_id": THEME_ID, "code": LEADER, "name": "龙",
                "role": "前排/空间龙",
                "metrics_json": json.dumps(
                    {"boards": 3, "seal_amount": 1e7, "float_market_cap": 1e9},
                    ensure_ascii=False,
                ),
            }
            for date in DATES
        ]
    )
    strength = pd.DataFrame(
        [
            {
                "date": date, "theme_id": THEME_ID, "theme_name": THEME_NAME,
                "zt_count": zt_count, "zt_1": 0, "max_board": 3, "leader_code": LEADER,
            }
            for date in DATES
        ]
    )
    return pd.DataFrame(features), strength, reasons, roles


def _detect(anchor_health: dict[str, str] | None = None) -> pd.DataFrame:
    features, strength, reasons, roles = _end_inputs((5, 6))
    return detect_theme_ends(
        features, strength, reasons, roles, pd.DataFrame(), DATES,
        prior_ends=None, anchor_health=anchor_health,
    )


def test_theme_end_skipped_when_anchor_watch():
    assert _detect({"BK1": "监管观察"}).empty
    assert _detect({"机器人": "健康"}).empty


def test_theme_end_allowed_when_strong_negative():
    result = _detect({"BK1": "强负反馈"})
    assert len(result) == 1
    assert result.iloc[0]["end_date"] == DATES[6]
    evidence = json.loads(result.iloc[0]["evidence_json"])
    assert evidence["anchor_health"] == "强负反馈"


def test_theme_end_legacy_when_anchor_health_missing():
    result = _detect()
    assert len(result) == 1
    evidence = json.loads(result.iloc[0]["evidence_json"])
    assert evidence["anchor_health"] == ""


# ---------------------------------------------------------------------------
# /api/plan：监管候选进入 anchor 列表
# ---------------------------------------------------------------------------
def _signal_row(code: str, name: str, score: float, grade: str) -> dict:
    row = {col: None for col in SIGNAL_COLS}
    row.update(
        {
            "date": DATE, "strategy": "fake", "code": code, "name": name,
            "score": score, "grade": grade, "buy_condition": "T+1 开盘",
            "ref_price": 10.0, "stop_price": 9.5, "target_price": 11.0,
            "max_hold": 5, "priority": 1, "reasons_json": "[]", "risks_json": "[]",
            "theme": "算力", "anchor_relation": "none", "auction_state": "pending",
            "entry_mode": "open", "trigger_low": 9.9, "trigger_high": 10.7,
            "shares": 1000, "risk_amount": 2000.0, "invalidation_json": "[]",
            "capital_source": "reference", "position_hint": 0.2, "boards": 2,
            "theme_state": "", "fallback_json": "[]", "setup": "启动最强",
            "identities": "[]", "primary_identity": "", "dragon_state": "",
            "exit_hint": "", "take_profit_mode": "",
            "reg_state": "", "is_black_room": False, "anchor_warning": "",
            "anchor_health": "",
        }
    )
    return row


def test_api_plan_moves_regulated_candidates_to_anchor(tmp_path, monkeypatch):
    db = Database(str(tmp_path / "plan.duckdb"))
    db.init_schema()
    db.upsert(
        "market_daily",
        pd.DataFrame([{"date": DATE, "stage": "发酵", "raw_stage": "发酵", "heat": 60.0}]),
    )
    db.upsert(
        "signals",
        pd.DataFrame(
            [
                _signal_row("600000", "监管股", 90.0, "核心"),
                _signal_row("600001", "正常股", 80.0, "核心"),
            ]
        ),
        SIGNAL_COLS,
    )
    db.upsert(
        "stock_regulation_daily",
        pd.DataFrame(
            [
                {
                    "date": DATE, "code": "600000", "reg_state": "严重异常",
                    "is_black_room": True, "trade_forbidden": True,
                    "anchor_health": "强负反馈",
                }
            ]
        ),
        ["date", "code", "reg_state", "is_black_room", "trade_forbidden", "anchor_health"],
    )
    monkeypatch.setattr("qd.api.routes_plan.get_database", lambda: db)
    monkeypatch.setattr("qd.api.deps.get_database", lambda: db)

    body = TestClient(create_app()).get("/api/plan", params={"date": DATE}).json()
    assert [item["code"] for item in body["anchor"]] == ["600000"]
    assert body["anchor"][0]["anchor_warning"] == ANCHOR_WARNING
    assert body["summary"]["anchor"] == 1
    for group in ("core", "alt", "watch", "candidates"):
        assert all(item["code"] != "600000" for item in body[group])
    assert any(item["code"] == "600001" for item in body["core"])
