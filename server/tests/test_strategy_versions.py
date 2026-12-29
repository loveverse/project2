"""策略版本：保存、锁定、启用、回滚与指定版本回测测试。"""

from __future__ import annotations

import json

import pandas as pd

from qd.backtest import engine
from qd.config import load_config
from qd.learn.calibrate import calibrate
from qd.learn.params import params_from_config
from qd.learn.versions import (
    active_strategy_version,
    activate_version,
    get_version,
    list_versions,
    load_version_params,
    next_version,
    save_from_run,
    save_version,
    set_pinned,
)
from qd.predict import daily_selection

PROFILE = "short_term_limitup"
LABEL = "短线连板"

MARKET_COLS = [
    "date", "stage", "heat", "zt_count", "max_board", "prev_zt_median_ret",
    "promotion_rate_all", "broken_rate", "assist_score", "dt_count", "seal_rate",
    "prev_zt_big_loss_ratio",
]


def _market(days: int = 26) -> pd.DataFrame:
    """满足 learn.yaml 中 min_days=20 的行情样本。"""
    dates = pd.bdate_range("2024-01-02", periods=days).strftime("%Y-%m-%d")
    return pd.DataFrame(
        [
            {
                "date": date, "stage": "发酵", "heat": 62.0, "zt_count": 80.0,
                "max_board": 7.0, "prev_zt_median_ret": 2.5, "promotion_rate_all": 0.4,
                "broken_rate": 0.2, "assist_score": 65.0, "dt_count": 5.0,
                "seal_rate": 0.7, "prev_zt_big_loss_ratio": 0.08,
            }
            for date in dates
        ]
    )


def _trades(n: int = 12, ret: float = 0.05) -> list[dict]:
    """满足 learn.yaml 中 min_trades=10 的成交样本。"""
    dates = pd.bdate_range("2024-01-02", periods=n).strftime("%Y-%m-%d")
    return [
        {"code": "600000", "strategy": "dragon_capture", "stage": "发酵", "ret": ret, "sell_date": date}
        for date in dates
    ]


def _params(score_min: float = 61.0) -> dict:
    params = params_from_config(load_config())
    params["strategies"]["dragon_capture"]["score_min"] = score_min
    return params


def _save(db, version: str = "sv_20240102", params: dict | None = None, **kwargs) -> int:
    return save_version(
        db,
        version,
        PROFILE,
        LABEL,
        params or _params(),
        kwargs.pop("metrics", {"trades": 10, "win_rate": 0.6}),
        **kwargs,
    )


def test_save_list_pin_activate_rollback(tmp_db):
    assert _save(tmp_db, "sv_a") == 1
    assert _save(tmp_db, "sv_b") == 1
    rows = list_versions(tmp_db)
    assert {row["version"] for row in rows} == {"sv_a", "sv_b"}
    assert rows[0]["params"]["strategies"]["dragon_capture"]["score_min"] == 61.0

    assert set_pinned(tmp_db, "sv_a", True)["pinned"] is True
    result = activate_version(tmp_db, "sv_a")
    assert result["activated"] is True
    assert active_strategy_version(tmp_db) == "sv_a"
    assert get_version(tmp_db, "sv_a")["status"] == "active"

    result = activate_version(tmp_db, "sv_b", action="回滚")
    assert result["activated"] is True
    assert active_strategy_version(tmp_db) == "sv_b"
    assert get_version(tmp_db, "sv_a")["status"] == "archived"
    # 归档不改变锁定标记
    assert get_version(tmp_db, "sv_a")["pinned"] is True
    log = tmp_db.query("SELECT mode, basis FROM calibration_log")
    assert "version_activate" in set(log["mode"].astype(str))
    assert "回滚策略版本 sv_b" in " ".join(log["basis"].astype(str))


def test_pinned_active_version_blocks_calibration(tmp_db, monkeypatch):
    """生效策略版本被用户锁定时，自动校准直接跳过且不改变该版本。"""
    tmp_db.upsert("market_daily", _market(26), MARKET_COLS)
    assert _save(
        tmp_db, "sv_pinned_live", status="active", pinned=True,
        metrics={"trades": 12, "win_rate": 0.75, "expectancy": 0.05},
    ) == 1

    from qd.shadow import runner as shadow_runner

    monkeypatch.setattr(
        shadow_runner,
        "run_shadow",
        lambda *a, **k: {"passed": True, "comparison": {"reasons": [], "checks": {}}},
    )
    result = calibrate(tmp_db, load_config(), "2024-02-05", trades=_trades(12))

    assert result["applied"] is False
    assert "锁定" in result["reason"]
    assert result["strategy_version"] == "sv_pinned_live"
    row = get_version(tmp_db, "sv_pinned_live")
    assert row["pinned"] is True
    assert row["status"] == "active"
    assert active_strategy_version(tmp_db) == "sv_pinned_live"


def test_pinned_version_not_overwritten(tmp_db):
    _save(tmp_db, "sv_pin", params=_params(61.0), pinned=True, note="原始版本")
    assert _save(tmp_db, "sv_pin", params=_params(99.0), note="覆盖尝试") == 0
    row = get_version(tmp_db, "sv_pin")
    assert row["note"] == "原始版本"
    assert row["params"]["strategies"]["dragon_capture"]["score_min"] == 61.0


def test_load_version_params_roundtrip(tmp_db):
    _save(tmp_db, "sv_param", status="active")
    params = load_version_params(tmp_db, "sv_param")
    assert params is not None
    assert params["strategies"]["second_wave"]["enabled"] is True
    assert load_version_params(tmp_db, "sv_missing") is None


def test_next_version_same_day_suffix(tmp_db):
    assert next_version(tmp_db, "2024-01-02") == "sv_20240102"
    _save(tmp_db, "sv_20240102")
    assert next_version(tmp_db, "2024-01-02") == "sv_20240102_1"


def test_save_from_run_merges_run_params(tmp_db):
    run_params = {"dragon_capture": {"enabled": True, "score_min": 73.0}}
    row = {
        "run_id": "bt_version_test",
        "created_at": "2024-01-05T10:00:00",
        "params_json": json.dumps(run_params),
        "metrics_json": json.dumps({"trades": 6, "win_rate": 0.5}),
        "strategy_profile": PROFILE,
    }
    tmp_db.upsert("backtest_runs", pd.DataFrame([row]), list(row.keys()))

    result = save_from_run(tmp_db, "bt_version_test", load_config(), note="来自回测")
    assert result["saved"] is True
    assert result["version"] == "sv_20240105"
    saved = get_version(tmp_db, result["version"])
    assert saved["source"] == "manual"
    assert saved["status"] == "candidate"
    assert saved["metrics"]["trades"] == 6
    assert saved["params"]["strategies"]["dragon_capture"]["score_min"] == 73.0
    assert saved["params"]["strategies"]["second_wave"]["enabled"] is True


def _seed_backtest(db) -> None:
    dates = ["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05", "2024-01-08",
             "2024-01-09", "2024-01-10", "2024-01-11", "2024-01-12", "2024-01-15"]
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
        [{"date": d, "zt_count": 20, "dt_count": 0, "max_board": 3, "heat": 55.0,
          "stage": "启动", "raw_stage": "启动"} for d in dates]
    )
    db.upsert("market_daily", market, ["date", "zt_count", "dt_count", "max_board",
                                       "heat", "stage", "raw_stage"])


def _candidate(code: str) -> dict:
    return {
        "code": code, "name": "测试股", "strategy": "dragon_capture",
        "score": 80.0, "grade": "核心", "stage": "启动", "theme": "半导体",
        "anchor_relation": "none", "buy_condition": "", "ref_price": 10.0,
        "stop_price": 9.5, "target_price": 10.8, "max_hold": 5,
        "priority": 1, "reasons": [], "risks": [], "position_hint": 0.2, "meta": {},
        "entry_mode": "open",
    }


def test_run_backtest_uses_strategy_version(tmp_db, monkeypatch):
    _seed_backtest(tmp_db)
    params = _params(77.0)
    assert save_version(tmp_db, "sv_live", PROFILE, LABEL, params, {"trades": 1}, status="active") == 1
    seen: list[float] = []

    def fake_collect(ctx, cfg=None):
        from qd.strategies.base import Candidate

        seen.append(float(((cfg or {}).get("strategies", {}).get("dragon_capture") or {})["score_min"]))
        return [Candidate(**_candidate("600000"))]

    monkeypatch.setattr(daily_selection, "collect", fake_collect)
    result = engine.run_backtest(
        tmp_db, load_config(), start="2024-01-02", end="2024-01-15",
        write=False, strategy_version="sv_live",
    )

    assert result["strategy_version"] == "sv_live"
    assert seen and all(abs(value - 77.0) < 1e-9 for value in seen)
    assert result["param_version"] == "sv_live"
    assert result["param_versions"]["sv_live"] == "指定策略版本"
    assert result["final_params"]["strategies"]["dragon_capture"]["score_min"] == 77.0
