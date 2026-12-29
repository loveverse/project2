"""竞价评分、动作、组合约束、抓取归档与回测竞价质量。"""

from __future__ import annotations

import pandas as pd
import pytest

from qd.backtest import engine
from qd.predict import daily_selection
from qd.config import load_config
from qd.predict.auction_adjust import apply_constraints, decide_action, proxy_decision
from qd.risk.budget import evaluate_brakes
from qd.sync.auction_capture import capture_auction, finalize_auction

CFG = load_config()

DATES = ["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05", "2024-01-08"]
FEATURE_COLS = [
    "date", "code", "name", "close", "open", "high", "low", "preclose", "pct_chg",
    "amount", "turnover", "boards", "is_zt", "is_dt", "is_broken", "is_one_word",
    "theme", "industry", "is_st",
]
MARKET_COLS = ["date", "zt_count", "dt_count", "max_board", "heat", "stage", "raw_stage"]


def _path(prices: tuple[float, ...] = (10.3, 10.35, 10.4, 10.45)) -> pd.DataFrame:
    n = len(prices)
    times = [f"09:{15 + i:02d}:00" for i in range(n)]
    return pd.DataFrame({
        "ts": times,
        "price": list(prices),
        "volume": [1_000_000] * n,
        "amount": [1e6, 2e6, 3e6, 5e6][:n],
    })


def _seed_capture(db, stage: str = "启动") -> None:
    db.upsert("trade_calendar", pd.DataFrame({"date": ["2024-01-02", "2024-01-03"]}), ["date"])
    db.upsert(
        "stock_daily_features",
        pd.DataFrame([{
            "date": "2024-01-02", "code": "600000", "name": "测试股", "close": 10.0,
            "open": 10.0, "high": 10.0, "low": 10.0, "preclose": 10.0, "pct_chg": 0.0,
            "amount": 1e8, "turnover": 1.0, "boards": 0, "is_zt": False, "is_dt": False,
            "is_broken": False, "is_one_word": False, "theme": "半导体", "industry": "半导体",
            "is_st": False,
        }]),
        FEATURE_COLS,
    )
    db.upsert(
        "signals",
        pd.DataFrame([{
            "date": "2024-01-02", "strategy": "dragon_capture", "code": "600000",
            "name": "测试股", "theme": "半导体", "score": 80.0, "priority": 1,
        }]),
    )
    db.upsert(
        "theme_daily",
        pd.DataFrame([{"date": "2024-01-02", "theme": "半导体", "assist_score": 60.0}]),
    )
    db.upsert(
        "market_daily",
        pd.DataFrame([{
            "date": "2024-01-02", "zt_count": 10, "dt_count": 0, "max_board": 3,
            "heat": 50.0, "stage": stage, "raw_stage": stage,
        }]),
        MARKET_COLS,
    )


def test_auction_decision_strong_wait_cancel():
    metrics = {"auction_pct": 4.0, "prev_amount_ratio": 0.05, "path_slope": 1.0, "path_drawdown": 0.5}
    strong = decide_action(metrics, CFG, "600000", theme_strength=60.0)
    assert strong["action"] == "direct_buy"
    assert strong["score"] > 60

    weak_gap = decide_action({**metrics, "auction_pct": 1.5}, CFG, "600000", theme_strength=60.0)
    assert weak_gap["action"] == "wait"

    low_open = decide_action({**metrics, "auction_pct": -2.0}, CFG, "600000", theme_strength=60.0)
    assert low_open["action"] == "cancel"

    near_limit = decide_action({**metrics, "auction_pct": 9.8}, CFG, "600000", theme_strength=60.0)
    assert near_limit["action"] == "cancel"

    weak_amount = decide_action({**metrics, "prev_amount_ratio": 0.01}, CFG, "600000", theme_strength=60.0)
    assert weak_amount["action"] == "wait"

    weak_theme = decide_action(metrics, CFG, "600000", theme_strength=20.0)
    assert weak_theme["action"] == "wait"


def test_proxy_decision_uses_open_gap_only():
    assert proxy_decision(10.3, 10.0, CFG, "600000")["action"] == "direct_buy"
    assert proxy_decision(10.0, 10.0, CFG, "600000", entry_mode="open")["action"] == "direct_buy"
    assert proxy_decision(10.2, 10.0, CFG, "600000")["action"] == "wait"
    assert proxy_decision(9.8, 10.0, CFG, "600000")["action"] == "cancel"
    assert proxy_decision(10.8, 10.0, CFG, "600000")["action"] == "wait"
    assert proxy_decision(10.4, 10.0, CFG, "300001")["action"] == "direct_buy"


def test_proxy_matches_real_decision_thresholds():
    """竞价缺失时用开盘价代理，但动作口径必须与真实竞价一致。"""
    for open_price, preclose in ((10.3, 10.0), (10.2, 10.0), (9.8, 10.0), (10.8, 10.0), (10.98, 10.0)):
        pct = (open_price / preclose - 1) * 100
        real = decide_action({"auction_price": open_price, "auction_pct": pct}, CFG, "600000")
        proxy = proxy_decision(open_price, preclose, CFG, "600000")
        assert real["action"] == proxy["action"]
        assert proxy["quality"] == "proxy"


def test_portfolio_constraints_downgrade():
    decision = decide_action(
        {"auction_pct": 4.0, "prev_amount_ratio": 0.05, "path_slope": 1.0, "path_drawdown": 0.5},
        CFG, "600000", theme_strength=60.0,
    )
    capped = apply_constraints(decision, CFG, theme="半导体", theme_exposure=0.60, gross_exposure=0.10)
    assert capped["action"] == "cancel"
    assert capped["downgraded"] is True

    full = apply_constraints(decision, CFG, theme="半导体", theme_exposure=0.10, gross_exposure=0.96)
    assert full["action"] == "wait"

    brake = evaluate_brakes(0.22, CFG["risk"])
    braked = apply_constraints(decision, CFG, brake=brake)
    assert braked["action"] == "cancel"

    forbidden = apply_constraints(decision, CFG, stage_allowed=False)
    assert forbidden["action"] == "cancel"


def test_capture_and_finalize_archive_real(tmp_db):
    _seed_capture(tmp_db)

    def fake_path(code, start, end):
        assert code == "600000"
        return _path()

    captured = capture_auction(tmp_db, CFG, "2024-01-03", plan_date="2024-01-02", provider=fake_path)
    assert captured["captured"] == 1
    daily = tmp_db.query("SELECT * FROM auction_daily WHERE date = '2024-01-03' AND code = '600000'").iloc[0]
    assert daily["quality"] == "real"
    assert daily["auction_pct"] == pytest.approx(4.5, abs=0.05)
    assert daily["prev_amount_ratio"] == pytest.approx(0.05, abs=0.01)
    snapshots = tmp_db.query("SELECT * FROM auction_snapshots WHERE date = '2024-01-03'")
    assert len(snapshots) == 4

    result = finalize_auction(
        tmp_db, CFG, "2024-01-03", plan_date="2024-01-02",
        provider=lambda code, start, end: _path(),
    )
    assert result["decisions"]["summary"]["direct_buy"] == 1
    saved = tmp_db.query("SELECT action FROM auction_decisions WHERE date = '2024-01-03'").iloc[0]
    assert saved["action"] == "direct_buy"
    state = tmp_db.query("SELECT auction_state FROM signals WHERE date = '2024-01-02'").iloc[0]
    assert state["auction_state"] == "direct_buy"


def _seed_backtest(db, opens: list[float], closes: list[float], stage: str = "启动") -> None:
    db.upsert("trade_calendar", pd.DataFrame({"date": DATES}), ["date"])
    rows = []
    for i, date in enumerate(DATES):
        preclose = closes[i - 1] if i > 0 else closes[0]
        rows.append({
            "date": date, "code": "600000", "name": "测试股",
            "close": closes[i], "open": opens[i],
            "high": max(opens[i], closes[i]) + 0.2,
            "low": min(opens[i], closes[i]) - 0.2,
            "preclose": preclose,
            "pct_chg": round((closes[i] / preclose - 1) * 100, 4),
            "amount": 1e8, "turnover": 1.0, "boards": 0,
            "is_zt": False, "is_dt": False, "is_broken": False, "is_one_word": False,
            "theme": "半导体", "industry": "半导体", "is_st": False,
        })
    db.upsert("stock_daily_features", pd.DataFrame(rows), FEATURE_COLS)
    db.upsert(
        "market_daily",
        pd.DataFrame([{
            "date": d, "zt_count": 10, "dt_count": 0, "max_board": 3,
            "heat": 50.0, "stage": stage, "raw_stage": stage,
        } for d in DATES]),
        MARKET_COLS,
    )


def _run_backtest(db, monkeypatch, auction_mode: str = "archive_first", entry_mode: str = "open"):
    candidate = {
        "code": "600000", "name": "测试股", "strategy": "dragon_capture",
        "score": 80.0, "grade": "核心", "stage": "启动", "theme": "半导体",
        "anchor_relation": "none", "buy_condition": "", "ref_price": 10.0,
        "stop_price": 9.5, "target_price": 10.9, "max_hold": 5,
        "priority": 1, "reasons": [], "risks": [], "position_hint": 0.2, "meta": {},
        "entry_mode": entry_mode,
    }
    calls = {"n": 0}

    def fake_collect(ctx, cfg=None):
        calls["n"] += 1
        if calls["n"] > 1:
            return []
        from qd.strategies.base import Candidate

        return [Candidate(**candidate)]

    monkeypatch.setattr(daily_selection, "collect", fake_collect)
    cfg = load_config()
    cfg["backtest"]["auction_mode"] = auction_mode
    return engine.run_backtest(db, cfg, start=DATES[0], end=DATES[-1], write=False)


def test_backtest_proxy_quality_and_gap_filter(tmp_db, monkeypatch):
    _seed_backtest(tmp_db, opens=[10.0, 10.3, 10.3, 10.3, 10.3], closes=[10.0, 10.3, 10.3, 10.3, 10.3])
    result = _run_backtest(tmp_db, monkeypatch)
    assert len(result["trades"]) == 1
    trade = result["trades"][0]
    assert trade["auction_quality"] == "proxy"
    assert trade["buy_price"] == pytest.approx(10.3 * (1 + 0.001), abs=1e-6)
    assert result["metrics"]["auction_quality"]["proxy"]["trades"] == 1


def test_backtest_proxy_rejects_negative_open(tmp_db, monkeypatch):
    _seed_backtest(tmp_db, opens=[10.0, 9.7, 9.7, 9.7, 9.7], closes=[10.0, 9.8, 9.8, 9.8, 9.8])
    result = _run_backtest(tmp_db, monkeypatch)
    assert result["trades"] == []
    assert result["equity"]["equity"].iloc[-1] == pytest.approx(100000.0, abs=0.01)


def test_backtest_archive_first_uses_real_auction(tmp_db, monkeypatch):
    _seed_backtest(tmp_db, opens=[10.0, 10.2, 10.2, 10.2, 10.2], closes=[10.0, 10.2, 10.2, 10.2, 10.2])
    tmp_db.upsert(
        "auction_daily",
        pd.DataFrame([{
            "date": DATES[1], "code": "600000", "auction_price": 10.4, "auction_pct": 4.0,
            "auction_amount": 5e6, "prev_amount_ratio": 0.05, "path_slope": 1.0,
            "path_drawdown": 0.5, "theme_strength": 60.0, "quality": "real",
        }]),
    )
    result = _run_backtest(tmp_db, monkeypatch, auction_mode="archive_first", entry_mode="auction")
    assert len(result["trades"]) == 1
    trade = result["trades"][0]
    assert trade["auction_quality"] == "real"
    assert trade["buy_price"] == pytest.approx(10.4 * (1 + 0.001), abs=1e-6)
    assert result["metrics"]["auction_quality"]["real"]["trades"] == 1


def test_open_proxy_ignores_archive(tmp_db, monkeypatch):
    _seed_backtest(tmp_db, opens=[10.0, 10.3, 10.3, 10.3, 10.3], closes=[10.0, 10.3, 10.3, 10.3, 10.3])
    tmp_db.upsert(
        "auction_daily",
        pd.DataFrame([{
            "date": DATES[1], "code": "600000", "auction_price": 10.9, "auction_pct": 9.0,
            "auction_amount": 5e6, "prev_amount_ratio": 0.05, "path_slope": 1.0,
            "path_drawdown": 0.5, "theme_strength": 60.0, "quality": "real",
        }]),
    )
    result = _run_backtest(tmp_db, monkeypatch, auction_mode="open_proxy")
    assert len(result["trades"]) == 1
    assert result["trades"][0]["auction_quality"] == "proxy"
    assert result["trades"][0]["buy_price"] == pytest.approx(10.3 * (1 + 0.001), abs=1e-6)
