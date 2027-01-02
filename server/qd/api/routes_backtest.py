"""回测创建、查询、取消与报告。"""

from __future__ import annotations

import datetime as dt
import json
import uuid

import pandas as pd
from fastapi import APIRouter, HTTPException, Query

from qd.api import jobs
from qd.api.deps import get_config, get_database, latest_date, resolve_date
from qd.api.schemas import (
    BacktestRequest,
    CalibrateRequest,
    LockRequest,
    PinVersionRequest,
    RollbackRequest,
    SaveVersionRequest,
)
from qd.api.serializers import loads, records, row_dict
from qd.learn import versions as strategy_versions
from qd.learn.calibrate import calibrate, rollback
from qd.learn.guardrails import locked, set_lock
from qd.learn.params import active_params, active_version
from qd.strategies.profiles import (
    DEFAULT_PROFILE,
    apply_strategy_profile,
    list_profiles,
    resolve_strategy_profile,
)

router = APIRouter(prefix="/api/backtest", tags=["backtest"])


def _new_run_id() -> str:
    return "bt_" + dt.datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:4]


def _apply_overrides(cfg: dict, payload: BacktestRequest) -> dict:
    # 先按策略注册表应用策略档案，再用请求字段覆盖
    out = apply_strategy_profile(cfg, payload.strategy_profile or DEFAULT_PROFILE)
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


@router.get("/data-status")
def data_status(start: dt.date, end: dt.date) -> dict:
    """检查区间内各输入表的日期覆盖，避免将只有行情的环境当作完整回测环境。"""
    from qd.backtest.data import input_coverage
    from qd.store.five_archive import archive_status

    if start > end:
        raise HTTPException(status_code=400, detail="起始日期晚于结束日期")
    tables = input_coverage(get_database(), start.isoformat(), end.isoformat())
    return {"inputs": tables, "five_minutes": archive_status(get_config())}


@router.post("/runs")
def create_run(payload: BacktestRequest) -> dict:
    cfg = get_config()
    db = get_database()
    bt = cfg.get("backtest", {}) or {}
    start = str(payload.start or bt.get("start", "2023-01-01"))[:10]
    end = str(payload.end or bt.get("end", "latest"))[:10]
    run_id = _new_run_id()
    cfg_run = _apply_overrides(cfg, payload)
    profile_name = str(cfg_run.get("strategy_profile") or DEFAULT_PROFILE)
    profile_label = str(cfg_run.get("strategy_profile_label") or profile_name)
    strategy_version = str(payload.strategy_version or "").strip()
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
                    "strategy_profile": profile_name,
                    "strategy_version": strategy_version,
                }
            ]
        ),
        COLS,
    )

    def _run() -> dict:
        from qd.backtest import run_backtest

        result = run_backtest(
            db, cfg_run, start, end, write=True, run_id=run_id, adaptive=adaptive,
            strategy_version=strategy_version or None,
        )
        if jobs.get(run_id) and jobs.get(run_id).cancel_requested:
            db.execute("UPDATE backtest_runs SET status = 'cancelled' WHERE run_id = ?", (run_id,))
        return {
            "run_id": run_id,
            "start": result.get("start"),
            "end": result.get("end"),
            "adaptive": result.get("adaptive"),
            "strategy_profile": result.get("strategy_profile") or profile_name,
            "strategy_label": result.get("strategy_label") or profile_label,
            "strategy_version": result.get("strategy_version") or strategy_version,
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
        "strategy_profile": profile_name,
        "strategy_label": profile_label,
        "strategy_version": strategy_version,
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
        "metrics_json, param_versions_json, strategy_profile, strategy_version FROM backtest_runs "
        "ORDER BY created_at DESC LIMIT ? OFFSET ?",
        (int(limit), int(offset)),
    )
    out = []
    cfg = get_config()
    for row in records(rows):
        profile = str(row.get("strategy_profile") or "")
        _, profile_dict = resolve_strategy_profile(cfg, profile or DEFAULT_PROFILE)
        out.append(
            {
                **row,
                "metrics": loads(row.pop("metrics_json", None), {}),
                "param_versions": loads(row.pop("param_versions_json", None), {}),
                "strategy_label": str(profile_dict.get("label") or profile),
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
    profile = str(row.get("strategy_profile") or "")
    _, profile_dict = resolve_strategy_profile(get_config(), profile or DEFAULT_PROFILE)
    return {
        "run_id": run_id,
        **row,
        "metrics": loads(row.get("metrics_json"), {}),
        "param_versions": loads(row.get("param_versions_json"), {}),
        "strategy_label": str(profile_dict.get("label") or profile),
        "job": _job_status(run_id),
    }


@router.get("/runs/{run_id}/equity")
def get_equity(run_id: str) -> dict:
    db = get_database()
    df = db.query("SELECT * FROM backtest_equity WHERE run_id = ? ORDER BY date", (run_id,))
    return {"run_id": run_id, "rows": records(df)}


def _num(value, default: float = 0.0) -> float:
    try:
        if value is None or pd.isna(value):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _synth_fill(row: dict) -> dict:
    """旧回测没有 fills_json：用聚合字段合成一条卖出明细。"""
    shares = _num(row.get("shares"))
    buy_price = _num(row.get("buy_price"))
    sell_price = _num(row.get("sell_price"))
    ret = _num(row.get("ret"))
    cost_basis = buy_price * shares
    return {
        "batch": 1,
        "code": row.get("code"),
        "name": row.get("name"),
        "strategy": row.get("strategy"),
        "stage": row.get("stage"),
        "setup": row.get("setup"),
        "buy_date": row.get("buy_date"),
        "buy_price": buy_price,
        "buy_shares": shares,
        "buy_amount": cost_basis,
        "buy_reason": row.get("buy_reason") or "",
        "sell_date": row.get("sell_date"),
        "sell_price": sell_price,
        "shares": shares,
        "sell_amount": sell_price * shares,
        "sell_fee": 0.0,
        "cost_basis": cost_basis,
        "pnl": cost_basis * ret,
        "ret": ret,
        "hold_days": int(_num(row.get("hold_days"))),
        "reason": row.get("reason"),
    }


def _round_fill(fill: dict) -> None:
    """API 层统一收敛明细小数位，噪声精度不外泄。"""
    for key in ("buy_price", "buy_amount", "sell_price", "sell_amount", "sell_fee", "cost_basis", "pnl"):
        if fill.get(key) is not None:
            fill[key] = round(_num(fill.get(key)), 2)
    if fill.get("ret") is not None:
        fill["ret"] = round(_num(fill.get("ret")), 4)
    fill["batch"] = int(_num(fill.get("batch"), 1))
    fill["shares"] = int(_num(fill.get("shares")))
    fill["buy_shares"] = int(_num(fill.get("buy_shares")))
    fill["hold_days"] = int(_num(fill.get("hold_days")))


def _trade_rows_with_fills(df: pd.DataFrame) -> list[dict]:
    """把 backtest_trades 每行的 fills_json 解析为 fills，空则合成一条。"""
    rows = records(df)
    for row in rows:
        fills = loads(row.pop("fills_json", None), []) or []
        if not fills:
            fills = [_synth_fill(row)]
        for i, fill in enumerate(fills, start=1):
            fill.setdefault("code", row.get("code"))
            fill.setdefault("name", row.get("name"))    
            fill.setdefault("batch", i)
            # 旧版 fills 没有买入原因时，回填到交易级别的字段
            fill.setdefault("buy_reason", row.get("buy_reason") or "")
            _round_fill(fill)
        row["fills"] = fills
    return rows


def _monthly_pnl(fills: list[dict]) -> list[dict]:
    """按卖出月份（YYYY-MM）汇总盈亏，月份升序。"""
    buckets: dict[str, dict] = {}
    for fill in fills:
        month = str(fill.get("sell_date") or "")[:7]
        if len(month) != 7:
            continue
        bucket = buckets.setdefault(
            month, {"pnl": 0.0, "cost_basis": 0.0, "trades": 0, "wins": 0}
        )
        pnl = _num(fill.get("pnl"))
        bucket["pnl"] += pnl
        bucket["cost_basis"] += _num(fill.get("cost_basis"))
        bucket["trades"] += 1
        if pnl > 0:
            bucket["wins"] += 1
    out = []
    for month in sorted(buckets):
        bucket = buckets[month]
        trades = bucket["trades"]
        out.append(
            {
                "month": month,
                "pnl": round(bucket["pnl"], 2),
                "cost_basis": round(bucket["cost_basis"], 2),
                "return": round(bucket["pnl"] / bucket["cost_basis"], 4)
                if bucket["cost_basis"]
                else 0.0,
                "trades": trades,
                "wins": bucket["wins"],
                "win_rate": round(bucket["wins"] / trades, 4) if trades else 0.0,
            }
        )
    return out


@router.get("/runs/{run_id}/trades")
def get_trades(run_id: str) -> dict:
    db = get_database()
    df = db.query("SELECT * FROM backtest_trades WHERE run_id = ? ORDER BY seq", (run_id,))
    trades = _trade_rows_with_fills(df)
    fills = [fill for row in trades for fill in row.get("fills", [])]
    return {"run_id": run_id, "trades": trades, "fills": fills}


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
    trade_rows = _trade_rows_with_fills(trades)
    # 全部卖出明细按卖出日期降序，同一天保持交易顺序（稳定排序）
    fills = sorted(
        [fill for row in trade_rows for fill in row.get("fills", [])],
        key=lambda fill: str(fill.get("sell_date") or ""),
        reverse=True,
    )
    metrics = loads(row.get("metrics_json"), {})
    return {
        "run_id": run_id,
        "run": row,
        "metrics": metrics,
        "by_strategy": _grouped(trades, "strategy"),
        "by_stage": _grouped(trades, "stage"),
        "by_auction_quality": _grouped(trades, "auction_quality"),
        "trades": trade_rows,
        "monthly_returns": metrics.get("monthly_returns", {}),
        "forecast_eval": _forecast_eval(db),
        "param_versions": loads(row.get("param_versions_json"), {}),
        "fills": fills,
        "monthly_pnl": _monthly_pnl(fills),
        "trade_count": len(trade_rows),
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


# ---------------------------------------------------------------------------
# 策略校准：原 /api/learn/* 统一并入回测工作区
# ---------------------------------------------------------------------------
@router.get("/strategy/status")
def strategy_status(date: str | None = Query(default=None)) -> dict:
    db = get_database()
    cfg = get_config()
    target = resolve_date(db, date)
    version, params = active_params(db, cfg)
    calib = db.query(
        "SELECT version, mode, created_at, basis FROM calibration_log ORDER BY created_at DESC LIMIT 1"
    )
    regime = db.query("SELECT * FROM regime_daily WHERE date <= ? ORDER BY date DESC LIMIT 1", (target,)) \
        if target else db.query("SELECT * FROM regime_daily ORDER BY date DESC LIMIT 1")
    trades = db.query("SELECT COUNT(*) AS n FROM backtest_trades WHERE sell_date <= ?", (target,)) \
        if target else db.query("SELECT COUNT(*) AS n FROM backtest_trades")
    profile = db.query("SELECT COUNT(*) AS n, MAX(effective_date) AS last_date FROM stage_profile WHERE version = ?", (version,))
    active_sv = strategy_versions.active_strategy_version(db)
    current_profile = str(cfg.get("strategy_profile") or DEFAULT_PROFILE)
    if active_sv:
        sv = strategy_versions.get_version(db, active_sv)
        current_profile = str(sv.get("profile") or current_profile)
    return {
        "date": target,
        "available": bool(target),
        "active_version": version,
        "active_strategy_version": active_sv,
        "profiles": list_profiles(cfg),
        "strategy_profile": current_profile,
        "locked": locked(db),
        "params": params,
        "samples": int(trades.iloc[0]["n"] or 0) if not trades.empty else 0,
        "profile_stages": int(profile.iloc[0]["n"] or 0) if not profile.empty else 0,
        "last_calibration": {} if calib.empty else row_dict(calib.iloc[0]),
        "regime": {} if regime.empty else row_dict(regime.iloc[0]),
    }


@router.get("/strategy/sentiment")
def strategy_sentiment(date: str | None = Query(default=None)) -> dict:
    """最新情绪校准快照：高度突破、晋级率、微盘情绪与绕异动。"""
    db = get_database()
    cfg = get_config()
    target = resolve_date(db, date)
    if not target:
        return {"date": "", "available": False, "sentiment": {}}
    from qd.learn.sentiment_calibration import build_snapshot, latest_snapshot

    snapshot = latest_snapshot(db, target)
    if not snapshot:
        snapshot = build_snapshot(db, cfg, target)
    return {"date": str(snapshot.get("date") or target), "available": True, "sentiment": snapshot}


@router.get("/strategy/profile")
def strategy_profile() -> dict:
    db = get_database()
    version = active_version(db)
    rows = db.query(
        "SELECT * FROM stage_profile WHERE version = ? ORDER BY stage", (version,)
    )
    if rows.empty:
        latest = db.query(
            "SELECT version FROM stage_profile ORDER BY effective_date DESC LIMIT 1"
        )
        if not latest.empty:
            version = str(latest.iloc[0]["version"])
            rows = db.query("SELECT * FROM stage_profile WHERE version = ? ORDER BY stage", (version,))
    out = []
    for row in records(rows):
        out.append(
            {
                **row,
                "metrics": loads(row.pop("metrics_json", None), {}),
                "weights": loads(row.pop("weights_json", None), {}),
            }
        )
    return {"version": version, "stages": out}


@router.get("/strategy/params")
def strategy_params(limit: int = Query(default=20, le=200)) -> dict:
    db = get_database()
    rows = db.query(
        "SELECT version, scope, status, created_at, params_json FROM model_params "
        "ORDER BY created_at DESC, version DESC LIMIT ?",
        (int(limit),),
    )
    out = []
    for row in records(rows):
        out.append({**row, "params": loads(row.pop("params_json", None), {})})
    return {"versions": out}


@router.get("/strategy/profiles")
def strategy_profiles() -> dict:
    """可选策略档案：内置默认 + strategies.yaml 注册表。"""
    return {"profiles": list_profiles(get_config())}


@router.get("/strategy/versions")
def strategy_version_list(limit: int = Query(default=50, ge=1, le=200)) -> dict:
    return {"versions": strategy_versions.list_versions(get_database(), int(limit))}


@router.post("/strategy/versions")
def strategy_version_save(payload: SaveVersionRequest) -> dict:
    """保存策略版本：优先从回测运行快照，否则保存当前生效参数。"""
    db = get_database()
    cfg = get_config()
    if payload.run_id:
        try:
            result = strategy_versions.save_from_run(
                db, payload.run_id, cfg, note=payload.note, version=payload.version
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"saved": bool(result.get("saved")), "version": str(result.get("version") or "")}
    _, params = active_params(db, cfg)
    profile_name, profile = resolve_strategy_profile(cfg, cfg.get("strategy_profile") or DEFAULT_PROFILE)
    version = str(payload.version or "").strip() or strategy_versions.next_version(
        db, dt.date.today().isoformat()
    )
    saved = strategy_versions.save_version(
        db, version, profile_name, str(profile.get("label") or profile_name),
        params, {}, source="manual", note=payload.note, status="candidate",
    )
    return {"saved": bool(saved), "version": version}


@router.post("/strategy/versions/{version}/activate")
def strategy_version_activate(version: str) -> dict:
    result = strategy_versions.activate_version(get_database(), version)
    if not result.get("activated"):
        raise HTTPException(status_code=404, detail=f"策略版本 {version} 不存在")
    return {"activated": True, "version": result.get("version") or version}


@router.post("/strategy/versions/{version}/rollback")
def strategy_version_rollback(version: str) -> dict:
    result = strategy_versions.activate_version(get_database(), version, action="回滚")
    if not result.get("activated"):
        raise HTTPException(status_code=404, detail=f"策略版本 {version} 不存在")
    return {"activated": True, "version": result.get("version") or version, "rollback": True}


@router.post("/strategy/versions/{version}/pin")
def strategy_version_pin(version: str, payload: PinVersionRequest) -> dict:
    result = strategy_versions.set_pinned(get_database(), version, payload.pinned)
    if not result.get("updated"):
        raise HTTPException(status_code=404, detail=f"策略版本 {version} 不存在")
    return {"version": result["version"], "pinned": result["pinned"]}


@router.get("/strategy/calibrations")
def strategy_calibrations(limit: int = Query(default=20, le=200)) -> dict:
    db = get_database()
    rows = db.query(
        "SELECT * FROM calibration_log ORDER BY created_at DESC LIMIT ?", (int(limit),)
    )
    out = []
    for row in records(rows):
        out.append(
            {
                **row,
                "old": loads(row.pop("old_json", None), {}),
                "new": loads(row.pop("new_json", None), {}),
                "shadow": loads(row.pop("shadow_json", None), {}),
            }
        )
    return {"calibrations": out}


@router.get("/strategy/shadows")
def strategy_shadows(limit: int = Query(default=10, le=100)) -> dict:
    db = get_database()
    rows = db.query("SELECT * FROM shadow_runs ORDER BY end_date DESC LIMIT ?", (int(limit),))
    out = []
    for row in records(rows):
        out.append(
            {
                **row,
                "metrics": loads(row.pop("metrics_json", None), {}),
                "trades": loads(row.pop("trades_json", None), []),
            }
        )
    return {"shadows": out}


@router.post("/strategy/recalibrate")
def strategy_recalibrate(payload: CalibrateRequest) -> dict:
    db = get_database()
    cfg = get_config()
    target = str(payload.date or "")[:10] or latest_date(db)
    result = calibrate(
        db, cfg, target,
        mode=payload.mode,
        apply=payload.apply,
        shadow_verify=payload.shadow,
        force=payload.force,
    )
    return {"date": target, **result}


@router.post("/strategy/rollback")
def strategy_rollback(payload: RollbackRequest) -> dict:
    return rollback(get_database(), get_config(), payload.to_version or None, reason=payload.reason)


@router.post("/strategy/lock")
def strategy_lock(payload: LockRequest) -> dict:
    db = get_database()
    set_lock(db, payload.locked)
    return {"locked": payload.locked, "active_version": active_version(db)}


@router.get("/strategy/report")
def strategy_report(date: str | None = Query(default=None)) -> dict:
    db = get_database()
    cfg = get_config()
    target = str(date or "")[:10] or latest_date(db)
    if not target:
        return {"date": "", "available": False, "text": "market_daily 为空，请先 build-features"}
    from qd.learn.report import build_learning_report

    result = build_learning_report(db, cfg, target, write=False)
    return {"available": True, **result}
