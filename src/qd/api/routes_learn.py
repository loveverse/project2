"""自适应学习：参数版本、校准日志、影子结果与手动校准/回滚/锁定。"""

from __future__ import annotations

from fastapi import APIRouter, Query

from qd.api.deps import get_config, get_database, latest_date, resolve_date
from qd.api.schemas import CalibrateRequest, LockRequest, RollbackRequest
from qd.api.serializers import loads, records, row_dict
from qd.learn.calibrate import calibrate, rollback
from qd.learn.guardrails import locked, set_lock
from qd.learn.params import active_params, active_version

router = APIRouter(prefix="/api/learn", tags=["learn"])


@router.get("/status")
def status(date: str | None = Query(default=None)) -> dict:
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
    return {
        "date": target,
        "available": bool(target),
        "active_version": version,
        "locked": locked(db),
        "params": params,
        "samples": int(trades.iloc[0]["n"] or 0) if not trades.empty else 0,
        "profile_stages": int(profile.iloc[0]["n"] or 0) if not profile.empty else 0,
        "last_calibration": {} if calib.empty else row_dict(calib.iloc[0]),
        "regime": {} if regime.empty else row_dict(regime.iloc[0]),
    }


@router.get("/profile")
def profile() -> dict:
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


@router.get("/params")
def params_history(limit: int = Query(default=20, le=200)) -> dict:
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


@router.get("/calibrations")
def calibrations(limit: int = Query(default=20, le=200)) -> dict:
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


@router.get("/shadows")
def shadows(limit: int = Query(default=10, le=100)) -> dict:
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


@router.post("/recalibrate")
def recalibrate(payload: CalibrateRequest) -> dict:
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


@router.post("/rollback")
def rollback_endpoint(payload: RollbackRequest) -> dict:
    return rollback(get_database(), get_config(), payload.to_version or None, reason=payload.reason)


@router.post("/lock")
def lock_endpoint(payload: LockRequest) -> dict:
    db = get_database()
    set_lock(db, payload.locked)
    return {"locked": payload.locked, "active_version": active_version(db)}


@router.get("/report")
def report(date: str | None = Query(default=None)) -> dict:
    db = get_database()
    cfg = get_config()
    target = str(date or "")[:10] or latest_date(db)
    if not target:
        return {"date": "", "available": False, "text": "market_daily 为空，请先 build-features"}
    from qd.learn.report import build_learning_report

    result = build_learning_report(db, cfg, target, write=False)
    return {"available": True, **result}
