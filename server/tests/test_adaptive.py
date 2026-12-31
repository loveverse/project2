"""M8 自适应校准、影子验证、回滚与自适应回测测试。"""

from __future__ import annotations

import pandas as pd
import pytest

from qd.backtest import engine
from qd.config import load_config
from qd.predict import daily_selection
from qd.features.cycle import classify
from qd.learn import calibrate as calib_mod
from qd.learn.calibrate import calibrate, propose_params, rollback, strategy_performance
from qd.learn.params import active_version, params_from_config, save_version
from qd.learn.profile import build_stage_profile

DATES = [f"2024-01-{d:02d}" for d in range(2, 32)]
DATES += [f"2024-02-{d:02d}" for d in range(1, 20)]

MARKET_COLS = [
    "date", "stage", "heat", "zt_count", "max_board", "prev_zt_median_ret",
    "promotion_rate_all", "broken_rate", "assist_score", "dt_count", "seal_rate",
    "prev_zt_big_loss_ratio",
]


def _market(days: int = 26, stage: str = "发酵") -> pd.DataFrame:
    dates = pd.bdate_range("2024-01-02", periods=days).strftime("%Y-%m-%d")
    rows = []
    for i, date in enumerate(dates):
        rows.append(
            {
                "date": date, "stage": stage, "heat": 62.0, "zt_count": 80.0,
                "max_board": 7.0, "prev_zt_median_ret": 2.5, "promotion_rate_all": 0.4,
                "broken_rate": 0.2, "assist_score": 65.0, "dt_count": 5.0,
                "seal_rate": 0.7, "prev_zt_big_loss_ratio": 0.08,
            }
        )
    return pd.DataFrame(rows)


def _trades(n: int = 12, ret: float = 0.05, strategy: str = "dragon_capture") -> list[dict]:
    return [
        {"code": "600000", "strategy": strategy, "stage": "发酵", "ret": ret, "sell_date": DATES[i]}
        for i in range(n)
    ]


def test_stage_semantics_unchanged_when_height_drifts():
    base = {
        "heat": 62.0, "zt_count": 80.0, "dt_count": 5.0, "broken_rate": 0.2,
        "seal_rate": 0.7, "promotion_rate_all": 0.4, "assist_score": 65.0,
        "prev_zt_median_ret": 2.5, "max_board": 7.0, "anchor_broken": False,
        "max_board_drop": 0, "theme_leader_break_count": 0,
    }
    high_regime = {"zt_center_20": 80, "height_center_20": 7, "premium_center_20": 2.5, "dt_center_60": 12, "broken_center_60": 0.25}
    scaled = dict(base, zt_count=60.0, max_board=6.0, prev_zt_median_ret=1.5)
    low_regime = {"zt_center_20": 60, "height_center_20": 6, "premium_center_20": 1.5, "dt_center_60": 12, "broken_center_60": 0.25}

    stage_high, _, _ = classify(base, high_regime, 80.0, 2.5)
    stage_low, _, _ = classify(scaled, low_regime, 60.0, 1.5)
    assert stage_high == stage_low
    assert stage_high not in ("退潮", "冰点")


def test_stage_profile_reads_only_before_as_of():
    market = _market(30)
    market.loc[15:, "zt_count"] = 20.0
    part_as_of = str(market["date"].iloc[14])
    part = build_stage_profile(market, part_as_of)
    full = build_stage_profile(market, str(market["date"].iloc[-1]))
    assert part["stages"]["发酵"]["samples"] < full["stages"]["发酵"]["samples"]
    assert part["max_date"] <= part_as_of


def test_calibrate_requires_samples(tmp_db):
    market = _market(25)
    tmp_db.upsert("market_daily", market, MARKET_COLS)
    result = calibrate(tmp_db, load_config(), "2024-02-05", trades=_trades(3))
    assert result["applied"] is False
    assert "样本不足" in result["reason"]
    assert tmp_db.count("model_params") == 0
    assert tmp_db.count("calibration_log") == 0


def test_shadow_reject_keeps_previous_active(tmp_db, monkeypatch):
    market = _market(26)
    tmp_db.upsert("market_daily", market, MARKET_COLS)
    cfg = load_config()
    save_version(tmp_db, "v_old", params_from_config(cfg), status="active", created_at="2024-01-01T00:00:00")
    from qd.shadow import runner as shadow_runner

    monkeypatch.setattr(
        shadow_runner,
        "run_shadow",
        lambda *a, **k: {"passed": False, "comparison": {"reasons": ["影子更差"], "checks": {}}},
    )
    result = calibrate(tmp_db, cfg, "2024-02-05", trades=_trades(12))
    assert result["applied"] is False
    assert "影子验证不通过" in result["reason"]
    assert active_version(tmp_db) == "v_old"
    assert result["changes"]
    assert tmp_db.count("model_params") == 1
    log = tmp_db.query("SELECT mode FROM calibration_log")
    assert set(log["mode"].astype(str)) == {"shadow_rejected"}


def test_calibrate_applies_after_shadow_pass(tmp_db, monkeypatch):
    market = _market(26)
    tmp_db.upsert("market_daily", market, MARKET_COLS)
    cfg = load_config()
    save_version(tmp_db, "v_old", params_from_config(cfg), status="active", created_at="2024-01-01T00:00:00")
    from qd.shadow import runner as shadow_runner

    monkeypatch.setattr(
        shadow_runner,
        "run_shadow",
        lambda *a, **k: {"passed": True, "comparison": {"reasons": [], "checks": {}}},
    )
    result = calibrate(tmp_db, cfg, "2024-02-05", trades=_trades(12))
    assert result["applied"] is True
    assert result["version"] == "v20240205"
    assert active_version(tmp_db) == "v20240205"
    assert tmp_db.count("model_params") == 2
    assert tmp_db.count("stage_profile") >= 8
    log = tmp_db.query("SELECT mode FROM calibration_log")
    assert "weekly" in set(log["mode"].astype(str))


def test_rollback_restores_previous_version(tmp_db):
    cfg = load_config()
    p1 = params_from_config(cfg)
    p2 = params_from_config(cfg)
    p2["strategies"]["dragon_capture"]["score_min"] = 66.0
    save_version(tmp_db, "v1", p1, status="active", created_at="2024-01-01T00:00:00")
    save_version(tmp_db, "v2", p2, status="active", created_at="2024-01-02T00:00:00")
    assert active_version(tmp_db) == "v2"

    result = rollback(tmp_db, cfg, reason="测试回滚")
    assert result["applied"] is True
    assert result["version"] == "v1"
    assert active_version(tmp_db) == "v1"
    row = tmp_db.query("SELECT status FROM model_params WHERE version = 'v2'")
    assert str(row.iloc[0]["status"]) == "rolled_back"
    log = tmp_db.query("SELECT mode FROM calibration_log")
    assert "rollback" in set(log["mode"].astype(str))


def test_auto_disable_losing_strategy(tmp_db):
    cfg = load_config()
    base = params_from_config(cfg)
    perf = strategy_performance(_trades(20, ret=-0.05))
    proposed = propose_params(base, perf, {}, {}, cfg)
    assert proposed["strategies"]["dragon_capture"]["enabled"] is False


def _seed_backtest(db) -> None:
    dates = ["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05", "2024-01-08",
             "2024-01-09", "2024-01-10", "2024-01-11", "2024-01-12", "2024-01-15", "2024-01-16"]
    db.upsert("trade_calendar", pd.DataFrame({"date": dates}), ["date"])
    feature_cols = [
        "date", "code", "name", "close", "open", "high", "low", "preclose", "pct_chg",
        "amount", "turnover", "boards", "is_zt", "is_dt", "is_broken", "is_one_word",
        "seal_quality", "theme", "industry", "anchor_relation", "anchor_risk", "is_st",
    ]
    bars = []
    for date in dates:
        for code in ("600000", "600001"):
            bars.append(
                {
                    "date": date, "code": code, "name": "测试股",
                    "close": 10.0, "open": 10.0, "high": 10.2, "low": 9.8, "preclose": 10.0,
                    "pct_chg": 0.0, "amount": 1e8, "turnover": 1.0, "boards": 0,
                    "is_zt": False, "is_dt": False, "is_broken": False, "is_one_word": False,
                    "seal_quality": 0.0, "theme": "半导体", "industry": "半导体",
                    "anchor_relation": "none", "anchor_risk": 0.0, "is_st": False,
                }
            )
    db.upsert("stock_daily_features", pd.DataFrame(bars), feature_cols)
    market = pd.DataFrame(
        [{"date": d, "zt_count": 20, "dt_count": 0, "max_board": 3, "heat": 55.0, "stage": "启动", "raw_stage": "启动"}
         for d in dates]
    )
    db.upsert("market_daily", market, ["date", "zt_count", "dt_count", "max_board", "heat", "stage", "raw_stage"])


def _candidate(code: str) -> dict:
    return {
        "code": code, "name": "测试股", "strategy": "dragon_capture",
        "score": 80.0, "grade": "核心", "stage": "启动", "theme": "半导体",
        "anchor_relation": "none", "buy_condition": "", "ref_price": 10.0,
        "stop_price": 9.5, "target_price": 10.8, "max_hold": 5,
        "priority": 1, "reasons": [], "risks": [], "position_hint": 0.2, "meta": {},
        "entry_mode": "open",
    }


def test_adaptive_backtest_param_versions_and_no_future(tmp_db, monkeypatch):
    _seed_backtest(tmp_db)
    cfg = load_config()
    calls: list[str] = []

    def fake_collect(ctx, cfg=None):
        from qd.strategies.base import Candidate

        code = "600001" if ctx.date >= "2024-01-12" else "600000"
        return [Candidate(**_candidate(code))]

    def fake_calibrate(db, cfg, as_of=None, base_params=None, trades=None, **kwargs):
        assert as_of is not None
        assert all(str(t.get("sell_date"))[:10] <= as_of for t in (trades or []))
        calls.append(as_of)
        return {
            "applied": True,
            "version": "v" + as_of.replace("-", ""),
            "params": base_params,
            "reason": "测试校准",
            "changes": [],
            "shadow": {"passed": True},
        }

    monkeypatch.setattr(daily_selection, "collect", fake_collect)
    result = engine.run_backtest(
        tmp_db, cfg, start="2024-01-02", end="2024-01-16", write=False,  # 15 日按新版本买入，16 日才可平仓
        adaptive=True, calibrate_fn=fake_calibrate,
    )

    assert result["adaptive"] is True
    assert calls == ["2024-01-05", "2024-01-12"]
    versions = {t["param_version"] for t in result["trades"]}
    assert "default" in versions
    assert "v20240112" in versions
    assert result["param_version"] == "v20240112"
    assert result["param_versions"]["v20240112"] == "测试校准"
