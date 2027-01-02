"""数据同步、严格覆盖与数据质量状态。"""

from __future__ import annotations

import json
import uuid
from datetime import date, datetime, timedelta, timezone

import pandas as pd
from fastapi import APIRouter, HTTPException

from qd.api import jobs
from qd.api.deps import get_config, get_database, latest_date, resolve_date
from qd.api.schemas import DataSyncRequest
from qd.api.serializers import records
from qd.store.five_archive import archive_status
from qd.utils.calendar import now_cn
from qd.utils.symbols import is_st_name, limit_percent

router = APIRouter(prefix="/api/data", tags=["data"])

DEFAULT_HISTORY_START = "2023-01-01"
COVERAGE_THRESHOLD = 0.99

COUNT_TABLES = [
    "stock_basic", "trade_calendar", "daily_bars", "index_bars", "adj_factors",
    "market_daily", "theme_daily", "stock_daily_features", "anchor_history", "signals",
    "auction_daily", "auction_snapshots", "auction_decisions", "portfolio_snapshots",
    "positions", "portfolio_daily", "backtest_runs", "backtest_trades", "regime_daily",
    "model_params", "calibration_log", "shadow_runs", "risk_events",
    "intraday_snapshots", "intraday_quotes", "intraday_market", "intraday_theme",
    "stock_minute_bars", "stock_auction_bars",
]


@router.get("/status")
def status() -> dict:
    db = get_database()
    counts = {table: db.count(table) for table in COUNT_TABLES}
    calendar = db.query("SELECT MIN(date) AS start, MAX(date) AS end, COUNT(*) AS n FROM trade_calendar")
    market = db.query("SELECT MIN(date) AS start, MAX(date) AS end, MAX(date) AS latest FROM market_daily")
    bars = db.query("SELECT MIN(date) AS start, MAX(date) AS end FROM daily_bars")
    auction = db.query(
        "SELECT quality, COUNT(*) AS n FROM auction_daily GROUP BY quality"
    )
    auction_latest = latest_date(db, "auction_daily")
    partial = db.query("SELECT COUNT(*) AS n FROM portfolio_snapshots WHERE is_complete = FALSE")
    market_missing: list[str] = []
    if not market.empty and market.iloc[0]["latest"]:
        latest = str(market.iloc[0]["latest"])[:10]
        existing = db.query(
            "SELECT date FROM market_daily WHERE date >= ? ORDER BY date",
            (_recent_start(latest),),
        )
        have = set(existing["date"].astype(str).tolist()) if not existing.empty else set()
        cal = db.query(
            "SELECT date FROM trade_calendar WHERE date BETWEEN ? AND ? ORDER BY date",
            (_recent_start(latest), latest),
        )
        market_missing = [str(d)[:10] for d in cal["date"].tolist() if str(d)[:10] not in have]
    bars_missing = _bars_gaps(db)
    coverage_report = _coverage_report(db, include_days=False)
    quality_report = _quality_checks(db)
    ready = bool(
        counts.get("stock_basic") and counts.get("daily_bars") and counts.get("market_daily")
    )
    return {
        "ready": ready,
        "counts": counts,
        "coverage": {
            "calendar": {} if calendar.empty else records(calendar)[0],
            "market": {} if market.empty else records(market)[0],
            "daily_bars": {} if bars.empty else records(bars)[0],
            "universe": _universe_coverage(db),
            "daily": coverage_report["summary"],
            "five_minutes": archive_status(get_config()),
            "bad_days": coverage_report["bad_days"],
        },
        "quality": {
            "auction": records(auction),
            "auction_latest": auction_latest,
            "portfolio_partial": int(partial.iloc[0]["n"] or 0) if not partial.empty else 0,
            "limit_violations": _limit_violations(db),
            **quality_report,
        },
        "gaps": {
            "recent_missing_days": bars_missing,
            "market_missing_days": market_missing,
            "bad_trading_days": coverage_report["bad_days"],
            "count": len(bars_missing),
        },
        "startup_sync": _startup_state(db),
        "market_git": json.loads(db.get_state("market_git") or '{"status":"idle"}'),
    }


@router.get("/coverage")
def coverage(start: str | None = None, end: str | None = None) -> dict:
    """逐日严格覆盖与缺口清单；start 默认 2023-01-01，end 默认最新已收盘交易日。"""
    db = get_database()
    return _coverage_report(db, start=start, end=end, include_days=True)


def _default_range(db) -> tuple[str, str]:
    from qd.sync.history_sync import default_history_range

    return default_history_range(db)


def _coverage_days(db, start: str, end: str) -> list[str]:
    cal = db.query(
        "SELECT date FROM trade_calendar WHERE date BETWEEN ? AND ? ORDER BY date",
        (start, end),
    )
    if not cal.empty:
        return [str(d)[:10] for d in cal["date"].tolist()]
    got = db.query(
        "SELECT DISTINCT date FROM daily_bars WHERE date BETWEEN ? AND ? ORDER BY date",
        (start, end),
    )
    return [] if got.empty else [str(d)[:10] for d in got["date"].tolist()]


def _expected_counts(db, days: list[str]) -> dict[str, int]:
    """分母：当日在 stock_basic 中已上市且未退市的代码数。"""
    if not days:
        return {}
    basic = db.query("SELECT code, list_date, out_date FROM stock_basic")
    if basic.empty:
        return {day: 0 for day in days}
    listed = basic["list_date"].fillna("").astype(str).str[:10]
    delisted = basic["out_date"].fillna("").astype(str).str[:10]
    result: dict[str, int] = {}
    for day in days:
        active = ((listed == "") | (listed <= day)) & ((delisted == "") | (delisted > day))
        result[day] = int(active.sum())
    return result


def _coverage_report(
    db,
    start: str | None = None,
    end: str | None = None,
    include_days: bool = True,
    missing_limit: int = 200,
) -> dict:
    default_start, default_end = _default_range(db)
    start = str(start or default_start)[:10]
    end = str(end or default_end)[:10]
    days = _coverage_days(db, start, end)
    if not days:
        summary = {
            "start": start,
            "end": end,
            "days": 0,
            "bad_days": 0,
            "threshold": COVERAGE_THRESHOLD,
            "min_coverage": None,
            "avg_coverage": None,
        }
        return {"start": start, "end": end, "summary": summary, "days": [], "bad_days": []}

    expected = _expected_counts(db, days)
    covered_rows = db.query(
        "SELECT date, COUNT(DISTINCT code) AS covered FROM daily_bars "
        "WHERE date BETWEEN ? AND ? GROUP BY date",
        (start, end),
    )
    covered = {str(r["date"])[:10]: int(r["covered"] or 0) for _, r in covered_rows.iterrows()}
    rows = []
    for day in days:
        total = int(expected.get(day, 0))
        got = int(covered.get(day, 0))
        ratio = 1.0 if total <= 0 else got / total
        rows.append(
            {
                "date": day,
                "expected": total,
                "covered": got,
                "coverage": round(float(ratio), 6),
                "is_bad": total > 0 and ratio < COVERAGE_THRESHOLD,
            }
        )

    bad = [row for row in rows if row["is_bad"]]
    missing_map: dict[str, list[str]] = {}
    if bad:
        bad_dates = [row["date"] for row in bad]
        placeholders = ", ".join(["?"] * len(bad_dates))
        try:
            missing_rows = db.query(
                f"""
                SELECT s.code AS code, d.date AS date
                FROM (SELECT date FROM trade_calendar WHERE date IN ({placeholders})) d
                JOIN stock_basic s
                  ON (s.list_date IS NULL OR TRIM(s.list_date) = '' OR s.list_date <= d.date)
                 AND (s.out_date IS NULL OR TRIM(s.out_date) = '' OR s.out_date > d.date)
                WHERE NOT EXISTS (
                    SELECT 1 FROM daily_bars b WHERE b.code = s.code AND b.date = d.date
                )
                ORDER BY d.date, s.code
                """,
                tuple(bad_dates),
            )
        except Exception:  # noqa: BLE001 - 缺口明细失败不阻塞覆盖率摘要
            missing_rows = pd.DataFrame()
        if not missing_rows.empty:
            for day, group in missing_rows.groupby("date"):
                missing_map[str(day)[:10]] = [str(c).zfill(6) for c in group["code"].tolist()]
    for row in bad:
        codes = missing_map.get(row["date"], [])
        row["missing_count"] = max(0, row["expected"] - row["covered"]) if not codes else len(codes)
        row["missing_codes"] = codes[:missing_limit]
        row["reason"] = "当日应覆盖股票缺失"

    ratios = [row["coverage"] for row in rows if row["expected"] > 0]
    summary = {
        "start": start,
        "end": end,
        "days": len(rows),
        "bad_days": len(bad),
        "threshold": COVERAGE_THRESHOLD,
        "min_coverage": round(min(ratios), 6) if ratios else None,
        "avg_coverage": round(sum(ratios) / len(ratios), 6) if ratios else None,
    }
    return {
        "start": start,
        "end": end,
        "summary": summary,
        "days": rows if include_days else [],
        "bad_days": bad,
    }


def _quality_checks(db, start: str | None = None, end: str | None = None) -> dict:
    default_start, default_end = _default_range(db)
    start = str(start or default_start)[:10]
    end = str(end or default_end)[:10]

    def _count(sql: str) -> int:
        df = db.query(sql, (start, end))
        return 0 if df.empty else int(df.iloc[0]["n"] or 0)

    adj_missing = _count(
        "SELECT COUNT(*) AS n FROM daily_bars b "
        "LEFT JOIN adj_factors f ON b.code = f.code AND b.date = f.date "
        "WHERE b.date BETWEEN ? AND ? AND (f.code IS NULL OR f.factor IS NULL OR f.quality = 'failed')"
    )
    ohlc_invalid = _count(
        "SELECT COUNT(*) AS n FROM daily_bars WHERE date BETWEEN ? AND ? AND "
        "(close <= 0 OR high < low OR high < open OR high < close OR low > open OR low > close)"
    )
    pct_mismatch = _count(
        "SELECT COUNT(*) AS n FROM daily_bars WHERE date BETWEEN ? AND ? AND preclose > 0 "
        "AND pct_chg IS NOT NULL AND ABS(pct_chg - (close / preclose - 1) * 100) > 1.0"
    )
    duplicates = {}
    for table in ("daily_bars", "adj_factors"):
        df = db.query(
            f"SELECT code, date, COUNT(*) AS n FROM {table} WHERE date BETWEEN ? AND ? "
            "GROUP BY code, date HAVING COUNT(*) > 1 LIMIT 10",
            (start, end),
        )
        duplicates[table] = {
            "count": 0 if df.empty else len(df),
            "samples": records(df),
        }
    pool_quality = {}
    for table in ("zt_pool", "zb_pool", "dt_pool", "prev_zt_pool", "strong_pool"):
        try:
            df = db.query(
                f"SELECT quality, COUNT(*) AS n FROM {table} WHERE date BETWEEN ? AND ? "
                "GROUP BY quality ORDER BY quality",
                (start, end),
            )
            pool_quality[table] = records(df)
        except Exception:  # noqa: BLE001 - 旧表缺列时返回空分布
            pool_quality[table] = []
    index_quality = {}
    for code in (
        "sh000001", "sz399001", "sz399006", "sh000688",
        "sh000002", "sz399107", "sz399102", "bj899050",
    ):
        index_quality[code] = db.get_state(f"index_quality:{code}") or "unknown"
    return {
        "window": {"start": start, "end": end},
        "adj_factors_missing": adj_missing,
        "ohlc_invalid": ohlc_invalid,
        "pct_chg_mismatch": pct_mismatch,
        "duplicate_keys": duplicates,
        "pool_quality": pool_quality,
        "index_quality": index_quality,
    }


def _recent_start(latest: str, days: int = 120) -> str:
    try:
        year, month, day = (int(x) for x in latest[:10].split("-"))
        return (date(year, month, day) - timedelta(days=days)).isoformat()
    except (TypeError, ValueError):
        return "1900-01-01"


def _universe_coverage(db) -> dict:
    """区间内 A 股覆盖：distinct code、日均覆盖与最近 5 日覆盖。"""
    rng = db.query("SELECT MIN(date) AS start, MAX(date) AS end FROM daily_bars")
    if rng.empty or not rng.iloc[0]["start"]:
        return {}
    start, end = str(rng.iloc[0]["start"])[:10], str(rng.iloc[0]["end"])[:10]
    distinct = db.query(
        "SELECT COUNT(DISTINCT code) AS n FROM daily_bars WHERE date BETWEEN ? AND ?",
        (start, end),
    )
    daily = db.query(
        "SELECT date, COUNT(DISTINCT code) AS codes FROM daily_bars "
        "WHERE date BETWEEN ? AND ? GROUP BY date ORDER BY date",
        (start, end),
    )
    if daily.empty:
        return {}
    recent = daily.tail(5)
    return {
        "start": start,
        "end": end,
        "distinct_codes": int(distinct.iloc[0]["n"] or 0) if not distinct.empty else 0,
        "avg_daily_codes": round(float(daily["codes"].mean()), 2),
        "recent_5d": records(recent),
        "recent_5d_avg": round(float(recent["codes"].mean()), 2),
    }


def _limit_violations(db, window_days: int = 120) -> dict:
    """最近窗口内 pct_chg 超过板块涨跌停 +0.5% 的样本数（排除 ST/新股）。"""
    latest_df = db.query("SELECT MAX(date) AS latest FROM daily_bars")
    latest = "" if latest_df.empty or not latest_df.iloc[0]["latest"] else str(latest_df.iloc[0]["latest"])[:10]
    if not latest:
        return {"count": 0, "window_days": window_days, "start": "", "end": ""}
    start = _recent_start(latest, window_days)
    df = db.query(
        """
        SELECT b.code, b.date, b.pct_chg, b.is_st, b.trade_status, s.name, s.list_date
        FROM daily_bars b
        LEFT JOIN stock_basic s ON b.code = s.code
        WHERE b.date BETWEEN ? AND ?
        """,
        (start, latest),
    )
    if df.empty:
        return {"count": 0, "window_days": window_days, "start": start, "end": latest}
    df["code"] = df["code"].astype(str).str.zfill(6)
    df["name"] = df["name"].fillna("").astype(str)
    df["is_st"] = df["is_st"].fillna(False).astype(bool) | df["name"].map(is_st_name)
    df["trade_status"] = df["trade_status"].fillna("normal").astype(str)
    df = df[~df["is_st"] & df["trade_status"].ne("suspended")]

    # 新股上市初期无涨跌停限制，剔除上市 10 个自然日内的记录
    bar_day = pd.to_datetime(df["date"].astype(str).str[:10], errors="coerce")
    list_day = pd.to_datetime(df["list_date"].astype(str).str[:10], errors="coerce")
    new_stock = (bar_day - list_day).dt.days <= 10
    df = df[~new_stock.fillna(False)]

    limit_map = {code: limit_percent(code, False) * 100 for code in df["code"].unique()}
    allowed = df["code"].map(limit_map).astype(float) + 0.5
    pct = pd.to_numeric(df["pct_chg"], errors="coerce")
    violation = (pct > allowed) | (pct < -allowed)
    return {
        "count": int(violation.fillna(False).sum()),
        "window_days": window_days,
        "start": start,
        "end": latest,
    }


def _bars_gaps(db) -> list[str]:
    """基于交易日历与 daily_bars 的最近 120 天真实缺失日。"""
    cal = db.query("SELECT MAX(date) AS latest FROM trade_calendar")
    if cal.empty or not cal.iloc[0]["latest"]:
        return []
    latest = str(cal.iloc[0]["latest"])[:10]
    cap = min(latest, now_cn().date().isoformat())
    start = _recent_start(cap)
    days_df = db.query(
        "SELECT date FROM trade_calendar WHERE date BETWEEN ? AND ? ORDER BY date",
        (start, cap),
    )
    if days_df.empty:
        return []
    have_df = db.query(
        "SELECT DISTINCT date FROM daily_bars WHERE date BETWEEN ? AND ?",
        (start, cap),
    )
    have = set(have_df["date"].astype(str).tolist()) if not have_df.empty else set()
    return [str(d)[:10] for d in days_df["date"].tolist() if str(d)[:10] not in have]



def _now() -> str:
    return datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S")


def _startup_state(db) -> dict:
    """启动自检状态：统一走 startup_sync_state，无记录时为 idle。"""
    from qd.sync.startup_sync import startup_sync_state

    return startup_sync_state(db)


def _startup_cancelled() -> bool:
    """启动自检的取消判定：停止接口与 lifespan 提交的任务共用同一标记。"""
    state = jobs.get("startup_sync")
    return bool(state is not None and state.cancel_requested)


def _safe_sync(fn):
    """新数据同步失败不阻塞既有日线/特征任务。"""
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001 - 增强任务失败需落态
        return {"error": f"{type(exc).__name__}: {exc}"}


def _job_progress_callback(db, job_id: str, progress_key: str):
    def _cb(progress: dict) -> None:
        payload = dict(progress or {})
        jobs.update_progress(job_id, payload)
        db.set_state(
            progress_key,
            json.dumps(payload, ensure_ascii=False, default=str),
            _now(),
        )
    return _cb


def _job_payload(state) -> dict:
    return {
        "job_id": state.job_id,
        "kind": state.kind,
        "status": state.status,
        "started_at": state.started_at,
        "finished_at": state.finished_at,
        "error": state.error,
        "progress": state.progress,
        "result": state.result,
    }


def _start_data_job(db, scope: str, runner, job_id: str | None = None) -> dict:
    job_id = job_id or f"data_{scope}_{uuid.uuid4().hex[:8]}"
    progress_key = f"job_sync:{job_id}"
    db.set_state(
        progress_key,
        json.dumps({"stage": "queued", "scope": scope, "status": "running"}, ensure_ascii=False),
        _now(),
    )
    state = jobs.submit(job_id, f"data_{scope}", runner)
    return {
        "job_id": job_id,
        "scope": scope,
        "job": _job_payload(state),
        "progress_key": progress_key,
        "notes": ["后台任务已启动，请轮询 /api/data/sync/jobs/{job_id}"],
    }


@router.get("/sync/jobs/{job_id}")
def sync_job(job_id: str) -> dict:
    db = get_database()
    state = jobs.get(job_id)
    if state is not None:
        return _job_payload(state)
    raw = db.get_state(f"job_sync:{job_id}")
    if not raw:
        raise HTTPException(status_code=404, detail=f"同步任务 {job_id} 不存在")
    try:
        progress = json.loads(raw)
    except (TypeError, ValueError):
        progress = {}
    return {
        "job_id": job_id,
        "kind": "data",
        "status": progress.get("status") or progress.get("stage") or "unknown",
        "started_at": "",
        "finished_at": "",
        "error": progress.get("error", ""),
        "progress": progress,
        "result": progress.get("result", {}),
    }


@router.get("/startup-sync")
def startup_sync() -> dict:
    """启动自检状态；进程内有同名任务时附带 job_status 供抽屉区分在跑与残留。"""
    db = get_database()
    body = _startup_state(db)
    state = jobs.get("startup_sync")
    if state is not None:
        body["job_status"] = state.status
    return body


@router.post("/startup-sync/stop")
def startup_sync_stop() -> dict:
    """请求停止启动自检：置进程内取消标记、落库 ``cancel_requested`` 并改文案。"""
    db = get_database()
    from qd.sync.startup_sync import STATE_KEY

    if not jobs.request_cancel("startup_sync"):
        raise HTTPException(status_code=409, detail="启动自检未在运行")
    current = _startup_state(db)
    current["message"] = "已请求停止"
    # 保留其余字段，只补取消标记：重启后前端仍能看到“已请求停止”
    current["cancel_requested"] = True
    db.set_state(STATE_KEY, json.dumps(current, ensure_ascii=False), _now())
    return {"accepted": True}


@router.post("/sync")
def sync(payload: DataSyncRequest) -> dict:
    db = get_database()
    cfg = get_config()
    scope = (payload.scope or "daily").lower()
    notes: list[str] = []
    result: dict = {"scope": scope}

    if scope == "basic":
        from qd.sync.history_sync import sync_basic

        result["stock_basic"] = sync_basic(db)
    elif scope == "calendar":
        from qd.sync.history_sync import sync_calendar

        start = payload.start or "2020-01-01"
        end = payload.end or "2026-12-31"
        result["calendar"] = sync_calendar(db, start, end)
    elif scope == "history":
        from qd.sync.history_sync import default_history_range, sync_history

        default_start, default_end = default_history_range(db)
        start = str(payload.start or default_start)[:10]
        end = str(payload.end or default_end)[:10]
        job_id = f"data_history_{uuid.uuid4().hex[:8]}"
        progress_key = f"job_sync:{job_id}"
        callback = _job_progress_callback(db, job_id, progress_key)

        def _run() -> dict:
            written = sync_history(
                db, start, end, limit=payload.limit, provider=payload.provider,
                progress=callback, progress_key=progress_key,
            )
            return {"scope": "history", "start": start, "end": end, "daily_bars": written}

        return _start_data_job(db, "history", _run, job_id)
    elif scope == "pools_range":
        from qd.sync.history_sync import default_history_range, sync_pools_range

        default_start, default_end = default_history_range(db)
        start = str(payload.start or default_start)[:10]
        end = str(payload.end or default_end)[:10]
        job_id = f"data_pools_range_{uuid.uuid4().hex[:8]}"
        progress_key = f"job_sync:{job_id}"
        callback = _job_progress_callback(db, job_id, progress_key)

        def _run() -> dict:
            return {"scope": "pools_range", "pools": sync_pools_range(db, start, end, progress=callback)}

        return _start_data_job(db, "pools_range", _run, job_id)
    elif scope == "adj_factors":
        from qd.sync.history_sync import default_history_range, sync_adj_factors

        default_start, default_end = default_history_range(db)
        start = str(payload.start or default_start)[:10]
        end = str(payload.end or default_end)[:10]
        job_id = f"data_adj_factors_{uuid.uuid4().hex[:8]}"
        progress_key = f"job_sync:{job_id}"
        callback = _job_progress_callback(db, job_id, progress_key)

        def _run() -> dict:
            return {
                "scope": "adj_factors",
                "adj_factors": sync_adj_factors(
                    db, start, end, recent_days=payload.recent_days,
                    progress=callback, progress_key=progress_key,
                ),
            }

        return _start_data_job(db, "adj_factors", _run, job_id)
    elif scope == "pools":
        from qd.sync.daily_sync import sync_pools

        target = str(payload.date or "")[:10] or latest_date(db)
        result["pools"] = sync_pools(db, target)
        result["date"] = target
    elif scope == "daily":
        from qd.sync.daily_sync import sync_daily
        from qd.sync.feature_build import build_features
        from qd.sync.history_sync import sync_indices

        target = str(payload.date or "")[:10] or None
        counts = sync_daily(db, target, with_pools=payload.with_pools)
        built = build_features(db, cfg, start=str(counts["date"])[:10], end=str(counts["date"])[:10])
        indices = _safe_sync(lambda: sync_indices(db, start=counts["date"], end=counts["date"]))
        result.update({"sync": counts, "features": built, "indices": indices, "date": counts["date"]})
    elif scope == "features":
        from qd.sync.feature_build import build_features

        start = payload.start or "2023-01-01"
        end = payload.end or latest_date(db) or "2999-12-31"
        result["features"] = build_features(db, cfg, start=start, end=end)
    elif scope == "auction":
        from qd.sync.auction_capture import capture_auction, finalize_auction

        target = str(payload.date or "")[:10] or None
        plan = latest_date(db, "signals") or None
        runner = finalize_auction if payload.finalize else capture_auction
        result["auction"] = runner(db, cfg, target, plan, write=payload.write)
    elif scope == "plan":
        from qd.predict.planner import make_plan

        target = str(payload.date or "")[:10] or None
        plan = make_plan(db, cfg, target, write=True, include_gem_star=payload.include_gem_star)
        result.update({
            "date": plan["date"], "stage": plan["stage"], "summary": plan["summary"],
            "include_gem_star": bool(plan.get("include_gem_star")),
        })
    elif scope == "minute_archive":
        from qd.sync.minute_archive import archive_minute_day

        target = str(payload.date or "")[:10] or None
        job_id = f"data_minute_archive_{uuid.uuid4().hex[:8]}"
        progress_key = f"job_sync:{job_id}"
        callback = _job_progress_callback(db, job_id, progress_key)
        interval = (cfg.get("schedule", {}) or {}).get("minute_archive_interval", 0.2)

        def _run() -> dict:
            return {
                "scope": "minute_archive",
                "result": archive_minute_day(
                    db, cfg, target, limit=payload.limit, interval=interval, progress=callback,
                ),
            }

        return _start_data_job(db, "minute_archive", _run, job_id)
    elif scope == "market_git":
        from qd.sync.market_sync import automatic

        if not cfg.get("market_git", {}).get("enabled"):
            raise HTTPException(status_code=400, detail="尚未启用行情仓同步")
        running = jobs.get("market_git")
        if running and running.status == "running":
            raise HTTPException(status_code=409, detail="行情仓同步已在运行")
        return _start_data_job(db, "market_git", lambda: automatic(db, cfg), "market_git")
    elif scope == "startup":
        from qd.sync.startup_sync import (
            claim_startup_lock,
            release_startup_lock,
            run_startup_sync,
        )

        # 单飞占位：与 lifespan 自动启动共用同一把锁，本进程已有同名活任务才 409
        if not claim_startup_lock(db, live_job=jobs.get("startup_sync") is not None):
            raise HTTPException(
                status_code=409,
                detail={"message": "启动自检已在运行", "startup_sync": _startup_state(db)},
            )

        def _run() -> dict:
            return run_startup_sync(db, cfg, should_stop=_startup_cancelled)

        try:
            return _start_data_job(db, "startup", _run, "startup_sync")
        except Exception:  # noqa: BLE001 - 提交失败回滚占位，避免 DB 永久卡在 running
            release_startup_lock(db)
            raise
    else:
        raise HTTPException(status_code=400, detail=f"未知同步范围: {scope}")
    if not notes:
        notes.append("同步完成")
    result["notes"] = notes
    return result
