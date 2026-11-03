"""APScheduler 调度：收盘同步、竞价抓取/定稿、日报、周度校准。

设计约束：
- 盘后批处理为主，盘中只抓候选池竞价（≤30 只），不做全市场实时扫描；
- 所有任务先判断交易日，失败写 sync_state 不阻塞后续任务；
- 时区固定 Asia/Shanghai。
"""

from __future__ import annotations

import datetime as dt
import json
import os
from typing import Any, Callable

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from qd.config import load_config
from qd.logging import get_logger
from qd.store.db import Database, get_db

log = get_logger("scheduler")

_SCHEDULER: BackgroundScheduler | None = None


def scheduler_enabled() -> bool:
    return os.environ.get("QD_SCHEDULER", "").lower() in ("1", "true", "yes", "on")


def _now() -> dt.datetime:
    from qd.utils.calendar import now_cn

    return now_cn()


def is_trading_day(db: Database, date: str | None = None) -> bool:
    target = str(date or _now().date().isoformat())[:10]
    try:
        df = db.query("SELECT date FROM trade_calendar WHERE date = ?", (target,))
        if not df.empty:
            return True
        total = db.query("SELECT COUNT(*) AS n FROM trade_calendar")
        if not total.empty and int(total.iloc[0]["n"] or 0) > 0:
            return False
    except Exception:  # noqa: BLE001 - 无日历表时退回工作日判断
        pass
    return dt.date.fromisoformat(target).weekday() < 5


def _record(db: Database, name: str, ok: bool, detail: Any = None) -> None:
    payload = {
        "at": dt.datetime.now().isoformat(timespec="seconds"),
        "ok": ok,
        "detail": detail if isinstance(detail, (str, int, float, bool, dict, list, type(None))) else str(detail),
    }
    try:
        db.set_state(f"job_last_{name}", json.dumps(payload, ensure_ascii=False, default=str)[:4000],
                     payload["at"])
    except Exception as exc:  # noqa: BLE001 - 状态记录失败不影响任务
        log.warning("写入任务状态失败 %s: %s", name, exc)


def _guard(name: str, fn: Callable[[], Any], need_trading_day: bool = True) -> Callable[[], None]:
    def _job() -> None:
        cfg = load_config()
        db = get_db(cfg["app"]["db_path"])
        if need_trading_day and not is_trading_day(db):
            _record(db, name, True, "非交易日跳过")
            log.info("%s: 非交易日跳过", name)
            return
        try:
            result = fn(db, cfg)
            _record(db, name, True, _summarize(result))
            log.info("%s 完成", name)
        except Exception as exc:  # noqa: BLE001 - 单任务失败不阻塞调度
            _record(db, name, False, f"{type(exc).__name__}: {exc}")
            log.exception("%s 失败: %s", name, exc)

    return _job


def _summarize(result: Any) -> Any:
    if isinstance(result, dict):
        return {
            key: value
            for key, value in result.items()
            if isinstance(value, (str, int, float, bool, type(None)))
        }
    return result


def _close_sync(db: Database, cfg: dict) -> dict:
    from qd.predict.planner import make_plan
    from qd.sync.daily_sync import latest_trade_date, sync_daily
    from qd.sync.feature_build import build_features
    from qd.sync.history_sync import sync_adj_factors, sync_indices

    counts = sync_daily(db, None, with_pools=True)
    target = str(counts.get("date") or latest_trade_date())
    built = build_features(db, cfg, start=target, end=target)

    # 增强数据（指数/复权因子）失败不阻塞既有日线、特征与计划任务
    def _safe(fn):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001 - 新同步失败需落态
            log.warning("收盘增强同步失败: %s", exc)
            return {"error": f"{type(exc).__name__}: {exc}"}

    indices = _safe(lambda: sync_indices(db, start=target, end=target))
    adj_factors = _safe(lambda: sync_adj_factors(db, end=target, recent_days=15))
    plan = make_plan(db, cfg, target, write=True)
    return {
        "date": target,
        "built": built,
        "stage": plan.get("stage"),
        "candidates": plan.get("summary"),
        "indices": indices,
        "adj_factors": adj_factors,
    }


def _auction_tick(db: Database, cfg: dict) -> dict:
    from qd.sync.auction_capture import capture_auction

    return capture_auction(db, cfg, write=True)


def _auction_finalize(db: Database, cfg: dict) -> dict:
    from qd.sync.auction_capture import finalize_auction

    result = finalize_auction(db, cfg, write=True)
    return {"date": result["capture"]["date"], "summary": result["decisions"].get("summary")}


def _daily_stats(db: Database, cfg: dict) -> dict:
    from qd.learn.calibrate import auto_rollback
    from qd.portfolio.valuation import equity_curve

    latest = db.query("SELECT date FROM market_daily ORDER BY date DESC LIMIT 1")
    as_of = "" if latest.empty else str(latest.iloc[0]["date"])
    curve = equity_curve(db)
    result = auto_rollback(db, cfg, curve, as_of=as_of)
    return {"as_of": as_of, "rollback": result.get("reason")}


def _daily_report(db: Database, cfg: dict) -> dict:
    from qd.learn.report import build_learning_report

    latest = db.query("SELECT date FROM market_daily ORDER BY date DESC LIMIT 1")
    if latest.empty:
        return {"written": False, "reason": "market_daily 为空"}
    date = str(latest.iloc[0]["date"])
    result = build_learning_report(db, cfg, date, write=True)
    return {"date": date, "path": result.get("path")}


def _weekly_calibrate(db: Database, cfg: dict) -> dict:
    from qd.learn.calibrate import calibrate

    latest = db.query("SELECT date FROM market_daily ORDER BY date DESC LIMIT 1")
    if latest.empty:
        return {"applied": False, "reason": "market_daily 为空"}
    date = str(latest.iloc[0]["date"])
    result = calibrate(db, cfg, date, mode="weekly", apply=True, shadow_verify=True)
    return {"date": date, "applied": result.get("applied"), "reason": result.get("reason")}


def _at(value: str, default: tuple[int, int]) -> tuple[int, int]:
    try:
        hour, minute = str(value).split(":")[:2]
        return int(hour), int(minute)
    except (ValueError, AttributeError):
        return default


def build_scheduler(cfg: dict | None = None) -> BackgroundScheduler:
    """构建（不启动）调度器；重复调用返回同一实例。"""
    global _SCHEDULER
    if _SCHEDULER is not None:
        return _SCHEDULER
    cfg = cfg or load_config()
    schedule = cfg.get("schedule", {}) or {}
    tz = (cfg.get("app", {}) or {}).get("timezone", "Asia/Shanghai")
    scheduler = BackgroundScheduler(timezone=tz, job_defaults={"coalesce": True, "max_instances": 1})

    hour, minute = _at(schedule.get("close_sync", "15:10"), (15, 10))
    scheduler.add_job(
        _guard("close_sync", _close_sync),
        CronTrigger(day_of_week="mon-fri", hour=hour, minute=minute, timezone=tz),
        id="close_sync",
        name="收盘同步+特征+次日计划",
    )

    scheduler.add_job(
        _guard("auction_tick", _auction_tick),
        CronTrigger(day_of_week="mon-fri", hour=9, minute="15-25", timezone=tz),
        id="auction_tick",
        name="竞价抓取（候选池）",
    )

    hour, minute = _at(schedule.get("finalize_auction", "09:26"), (9, 26))
    scheduler.add_job(
        _guard("auction_finalize", _auction_finalize),
        CronTrigger(day_of_week="mon-fri", hour=hour, minute=minute, timezone=tz),
        id="auction_finalize",
        name="9:26 竞价定稿",
    )

    hour, minute = _at(schedule.get("daily_stats", "17:00"), (17, 0))
    scheduler.add_job(
        _guard("daily_stats", _daily_stats),
        CronTrigger(day_of_week="mon-fri", hour=hour, minute=minute, timezone=tz),
        id="daily_stats",
        name="每日风险统计与自动回滚",
    )

    hour, minute = _at(schedule.get("daily_report", "17:30"), (17, 30))
    scheduler.add_job(
        _guard("daily_report", _daily_report),
        CronTrigger(day_of_week="mon-fri", hour=hour, minute=minute, timezone=tz),
        id="daily_report",
        name="学习日报",
    )

    hour, minute = _at(schedule.get("weekly_calibrate", "17:30"), (17, 30))
    scheduler.add_job(
        _guard("weekly_calibrate", _weekly_calibrate),
        CronTrigger(day_of_week="fri", hour=hour, minute=minute, timezone=tz),
        id="weekly_calibrate",
        name="周五校准（影子验证）",
    )

    _SCHEDULER = scheduler
    return scheduler


def start_scheduler(cfg: dict | None = None) -> BackgroundScheduler:
    scheduler = build_scheduler(cfg)
    if not scheduler.running:
        scheduler.start()
        log.info("调度器已启动，任务 %d 个", len(scheduler.get_jobs()))
    return scheduler


def shutdown_scheduler() -> None:
    global _SCHEDULER
    if _SCHEDULER is not None and _SCHEDULER.running:
        _SCHEDULER.shutdown(wait=False)
        log.info("调度器已停止")
    _SCHEDULER = None


def scheduler_info() -> dict:
    cfg = load_config()
    scheduler = _SCHEDULER
    jobs_info = []
    if scheduler is not None:
        for job in scheduler.get_jobs():
            jobs_info.append(
                {
                    "id": job.id,
                    "name": job.name,
                    "next_run": job.next_run_time.isoformat() if job.next_run_time else "",
                }
            )
    return {
        "enabled": scheduler_enabled(),
        "running": bool(scheduler and scheduler.running),
        "jobs": jobs_info,
        "schedule": cfg.get("schedule", {}),
    }
