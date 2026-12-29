"""影子回测执行：同一窗口分别用旧/新参数跑 T+1 回测并落库 shadow_runs。"""

from __future__ import annotations

import json
from typing import Any

import pandas as pd

from qd.learn.params import apply_params
from qd.shadow.compare import compare_metrics

SHADOW_COLS = ["shadow_id", "version", "start_date", "end_date", "trades_json", "metrics_json", "passed"]


def shadow_window(db, end: str, window: int = 20) -> tuple[str, str]:
    df = db.query("SELECT date FROM trade_calendar WHERE date <= ? ORDER BY date DESC LIMIT ?", (str(end)[:10], int(window)))
    dates = sorted(df["date"].astype(str).tolist()) if not df.empty else []
    if not dates:
        return str(end)[:10], str(end)[:10]
    return dates[0], dates[-1]


def run_shadow(
    db,
    cfg: dict[str, Any],
    old_params: dict[str, Any],
    new_params: dict[str, Any],
    end: str,
    window: int = 20,
    version: str = "candidate",
    write: bool = True,
) -> dict[str, Any]:
    """返回 passed / old / new / comparison；异常一律视为不通过。"""
    from qd.backtest.data import MarketData
    from qd.backtest.engine import run_backtest

    start, stop = shadow_window(db, end, window)
    shadow_id = f"sh_{str(stop).replace('-', '')}_{int(window)}"
    try:
        # 旧/新参数共用同一份行情数据，省掉一次完整的数据准备
        md = MarketData.load(db, start, stop, cfg=cfg)
        old_res = run_backtest(
            db, apply_params(cfg, old_params), start, stop, write=False,
            run_id=f"{shadow_id}_old", adaptive=False, md=md,
        )
        new_res = run_backtest(
            db, apply_params(cfg, new_params), start, stop, write=False,
            run_id=f"{shadow_id}_new", adaptive=False, md=md,
        )
        comparison = compare_metrics(old_res.get("metrics", {}), new_res.get("metrics", {}), cfg)
        result = {
            "shadow_id": shadow_id,
            "version": version,
            "start": start,
            "end": stop,
            "passed": bool(comparison["passed"]),
            "comparison": comparison,
            "old": {"metrics": old_res.get("metrics", {}), "trades": old_res.get("trades", [])},
            "new": {"metrics": new_res.get("metrics", {}), "trades": new_res.get("trades", [])},
        }
    except Exception as exc:  # noqa: BLE001 - 影子失败不得阻断主流程，按不通过处理
        result = {
            "shadow_id": shadow_id,
            "version": version,
            "start": start,
            "end": stop,
            "passed": False,
            "comparison": {"passed": False, "reasons": [f"影子回测失败: {exc}"], "checks": {}, "delta": {}},
            "old": {"metrics": {}, "trades": []},
            "new": {"metrics": {}, "trades": []},
        }

    if write:
        row = {
            "shadow_id": shadow_id,
            "version": version,
            "start_date": start,
            "end_date": stop,
            "trades_json": json.dumps(
                {
                    "old": [t.get("code") for t in result["old"]["trades"]],
                    "new": [t.get("code") for t in result["new"]["trades"]],
                },
                ensure_ascii=False,
            ),
            "metrics_json": json.dumps(
                {"old": result["old"]["metrics"], "new": result["new"]["metrics"], "comparison": result["comparison"]},
                ensure_ascii=False,
                default=str,
            ),
            "passed": bool(result["passed"]),
        }
        db.upsert("shadow_runs", pd.DataFrame([row]), SHADOW_COLS)
    return result
