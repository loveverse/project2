"""回测创建、查询、取消与报告。"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from copy import deepcopy

import pandas as pd
from fastapi import APIRouter, HTTPException, Query

from qd.api import jobs
from qd.api.deps import get_config, get_database
from qd.api.schemas import BacktestRequest
from qd.api.serializers import loads, records, row_dict

router = APIRouter(prefix="/api/backtest", tags=["backtest"])


def _new_run_id() -> str:
    return "bt_" + dt.datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:4]


def _apply_overrides(cfg: dict, payload: BacktestRequest) -> dict:
    out = deepcopy(cfg)
    bt = out.setdefault("backtest", {})
    risk = out.setdefault("risk", {})
    if payload.capital is not None:
        bt["capital"] = float(payload.capital)
    if payload.auction_mode:
        bt["auction_mode"] = payload.auction_mode
    if payload.max_positions is not None:
        bt["max_positions"] = int(payload.max_positions)
        risk["max_positions"] = int(payload.max_positions)
    if payload.max_per_theme is not None:
        bt["max_per_theme"] = int(payload.max_per_theme)
    if payload.slippage_bps is not None:
        bt["slippage_bps"] = float(payload.slippage_bps)
    for name, enabled in (payload.strategies or {}).items():
        out.setdefault("strategies", {}).setdefault(name, {})["enabled"] = bool(enabled)
    if payload.allow_weak_trade is not None:
        out.setdefault("strategies", {}).setdefault("daily_selection", {})[
            "allow_weak_trade"
        ] = bool(payload.allow_weak_trade)
    if payload.include_gem_star is not None:
        out.setdefault("strategies", {}).setdefault("daily_selection", {})[
            "include_gem_star"
        ] = bool(payload.include_gem_star)
    for key, value in (payload.overrides or {}).items():
        if isinstance(value, dict) and isinstance(bt.get(key), dict):
            bt[key].update(value)
        else:
            bt[key] = value
    return out


@router.post("/runs")
def create_run(payload: BacktestRequest) -> dict:
    cfg = get_config()
    db = get_database()
    bt = cfg.get("backtest", {}) or {}
    start = str(payload.start or bt.get("start", "2023-01-01"))[:10]
    end = str(payload.end or bt.get("end", "latest"))[:10]
    run_id = _new_run_id()
    cfg_run = _apply_overrides(cfg, payload)
    adaptive = bool(bt.get("adaptive", False)) if payload.adaptive is None else bool(payload.adaptive)
    capital = float(payload.capital if payload.capital is not None else bt.get("capital", 100000))
    from qd.backtest.report import RUN_COLS as COLS

    db.upsert(
        "backtest_runs",
        pd.DataFrame(
            [
                {
                    "run_id": run_id,
                    "created_at": dt.datetime.now().isoformat(timespec="seconds"),
                    "start_date": start,
                    "end_date": end,
                    "capital": capital,
                    "adaptive": adaptive,
                    "params_json": json.dumps(cfg_run.get("strategies", {}), ensure_ascii=False),
                    "status": "running",
                    "metrics_json": "{}",
                    "param_versions_json": "{}",
                }
            ]
        ),
        COLS,
    )

    def _run() -> dict:
        from qd.backtest import run_backtest

        result = run_backtest(
            db, cfg_run, start, end, write=True, run_id=run_id, adaptive=adaptive
        )
        if jobs.get(run_id) and jobs.get(run_id).cancel_requested:
            db.execute("UPDATE backtest_runs SET status = 'cancelled' WHERE run_id = ?", (run_id,))
        return {
            "run_id": run_id,
            "start": result.get("start"),
            "end": result.get("end"),
            "adaptive": result.get("adaptive"),
            "metrics": result.get("metrics", {}),
        }

    state = jobs.submit(run_id, "backtest", _run)
    return {
        "run_id": run_id,
        "status": state.status,
        "start": start,
        "end": end,
        "adaptive": adaptive,
        "capital": capital,
    }


@router.get("/runs")
def list_runs(
    limit: int = Query(default=20, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict:
    db = get_database()
    total_rows = records(db.query("SELECT COUNT(*) AS total FROM backtest_runs"))
    total = int(total_rows[0].get("total") or 0) if total_rows else 0
    rows = db.query(
        "SELECT run_id, created_at, start_date, end_date, capital, adaptive, status, "
        "metrics_json, param_versions_json FROM backtest_runs "
        "ORDER BY created_at DESC LIMIT ? OFFSET ?",
        (int(limit), int(offset)),
    )
    out = []
    for row in records(rows):
        out.append(
            {
                **row,
                "metrics": loads(row.pop("metrics_json", None), {}),
                "param_versions": loads(row.pop("param_versions_json", None), {}),
                "job": _job_status(row.get("run_id")),
            }
        )
    return {"runs": out, "total": total}


def _job_status(run_id: str | None) -> dict:
    if not run_id:
        return {}
    state = jobs.get(str(run_id))
    if state is None:
        return {}
    return {
        "status": state.status,
        "cancel_requested": state.cancel_requested,
        "finished_at": state.finished_at,
        "error": state.error,
    }


def _run_row(db, run_id: str) -> dict:
    df = db.query("SELECT * FROM backtest_runs WHERE run_id = ?", (run_id,))
    if df.empty:
        raise HTTPException(status_code=404, detail=f"回测 {run_id} 不存在")
    return row_dict(df.iloc[0])


@router.get("/runs/{run_id}")
def get_run(run_id: str) -> dict:
    db = get_database()
    row = _run_row(db, run_id)
    return {
        "run_id": run_id,
        **row,
        "metrics": loads(row.get("metrics_json"), {}),
        "param_versions": loads(row.get("param_versions_json"), {}),
        "job": _job_status(run_id),
    }


@router.get("/runs/{run_id}/equity")
def get_equity(run_id: str) -> dict:
    db = get_database()
    df = db.query("SELECT * FROM backtest_equity WHERE run_id = ? ORDER BY date", (run_id,))
    return {"run_id": run_id, "rows": records(df)}


@router.get("/runs/{run_id}/trades")
def get_trades(run_id: str) -> dict:
    db = get_database()
    df = db.query("SELECT * FROM backtest_trades WHERE run_id = ? ORDER BY seq", (run_id,))
    return {"run_id": run_id, "trades": records(df)}


def _grouped(df: pd.DataFrame, by: str) -> list[dict]:
    if df.empty or by not in df.columns:
        return []
    out = []
    for key, group in df.groupby(by):
        rets = pd.to_numeric(group["ret"], errors="coerce").fillna(0.0)
        out.append(
            {
                "key": None if pd.isna(key) else str(key),
                "trades": int(len(group)),
                "win_rate": round(float((rets > 0).mean()), 4) if len(rets) else 0.0,
                "expectancy": round(float(rets.mean()), 4) if len(rets) else 0.0,
                "total_return": round(float(rets.sum()), 4),
            }
        )
    out.sort(key=lambda x: -x["trades"])
    return out


def _forecast_eval(db) -> dict:
    """预测评估：cycle_forecast 的方向概率对比次日实际方向。"""
    forecasts = db.query("SELECT * FROM cycle_forecast ORDER BY date")
    market = db.query("SELECT date, stage FROM market_daily ORDER BY date")
    if forecasts.empty or market.empty:
        return {"samples": 0, "accuracy": 0.0, "rows": []}
    from qd.predict.forecast import direction

    stage_by_date = {str(r["date"])[:10]: str(r["stage"]) for _, r in market.iterrows()}
    dates = sorted(stage_by_date)
    next_stage = {d: stage_by_date[dates[i + 1]] for i, d in enumerate(dates[:-1])}
    labels = {"stage_up_prob": "升温", "stage_flat_prob": "延续", "stage_down_prob": "降温"}
    rows = []
    hits = 0
    for _, row in forecasts.iterrows():
        date = str(row["date"])[:10]
        if date not in next_stage:
            continue
        pred = max(labels, key=lambda k: float(row.get(k) or 0.0))
        actual = direction(stage_by_date[date], next_stage[date])
        hit = labels[pred] == actual
        hits += 1 if hit else 0
        rows.append(
            {
                "date": date,
                "predicted": labels[pred],
                "actual": actual,
                "hit": hit,
                "samples": int(row.get("samples") or 0),
            }
        )
    return {
        "samples": len(rows),
        "accuracy": round(hits / len(rows), 4) if rows else 0.0,
        "rows": rows[-30:],
    }


@router.get("/runs/{run_id}/report")
def get_report(run_id: str) -> dict:
    db = get_database()
    row = _run_row(db, run_id)
    trades = db.query("SELECT * FROM backtest_trades WHERE run_id = ? ORDER BY seq", (run_id,))
    metrics = loads(row.get("metrics_json"), {})
    return {
        "run_id": run_id,
        "run": row,
        "metrics": metrics,
        "by_strategy": _grouped(trades, "strategy"),
        "by_stage": _grouped(trades, "stage"),
        "by_auction_quality": _grouped(trades, "auction_quality"),
        "trades": records(trades),
        "monthly_returns": metrics.get("monthly_returns", {}),
        "forecast_eval": _forecast_eval(db),
        "param_versions": loads(row.get("param_versions_json"), {}),
    }


@router.post("/runs/{run_id}/cancel")
def cancel_run(run_id: str) -> dict:
    db = get_database()
    requested = jobs.request_cancel(run_id)
    if requested:
        return {"run_id": run_id, "cancelled": True, "note": "已请求取消，回测将在当前步骤结束后停止并标记 cancelled"}
    df = db.query("SELECT status FROM backtest_runs WHERE run_id = ?", (run_id,))
    if df.empty:
        raise HTTPException(status_code=404, detail=f"回测 {run_id} 不存在")
    if str(df.iloc[0]["status"]) == "running":
        db.execute("UPDATE backtest_runs SET status = 'cancelled' WHERE run_id = ?", (run_id,))
        return {"run_id": run_id, "cancelled": True, "note": "进程内未找到任务，已标记 cancelled"}
    return {"run_id": run_id, "cancelled": False, "note": f"任务状态 {df.iloc[0]['status']}，无需取消"}
