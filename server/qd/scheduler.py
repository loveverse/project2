"""APScheduler 调度：盘中实时快照、收盘同步、竞价抓取/定稿、日报、周度校准。

设计约束：
- 交易时段按配置间隔抓取全 A 实时快照，收盘定稿并校验当日数据完整性；
- 所有任务先判断交易日，盘中任务再判断连续竞价时段，失败写 sync_state 不阻塞后续任务；
- 时区固定 Asia/Shanghai。
"""

from __future__ import annotations

import datetime as dt
import json
import os
from collections.abc import Callable
from typing import Any

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.combining import OrTrigger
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
    except Exception as exc:  # noqa: BLE001 - 无日历表时退回工作日判断
        log.debug("交易日历查询失败，按工作日判断: %s", exc)
    return dt.date.fromisoformat(target).weekday() < 5


def _expired_calendar_end(db: Database, today: dt.date) -> str:
    """返回已过期日历的末日。空库留给启动自检，日历覆盖范围内的休市日不补。"""
    dates = db.query("SELECT date FROM trade_calendar ORDER BY date DESC LIMIT 1")
    last = "" if dates.empty else str(dates.iloc[0]["date"])[:10]
    return last if last < today.isoformat() else ""


def _refresh_calendar(db: Database, cfg: dict) -> dict:
    """只追加日历尾部。避免与启动自检共用 Baostock 连接，也不按工作日猜交易日。"""
    from qd.sync.history_sync import _ak_trade_dates

    today = _now().date()
    last = _expired_calendar_end(db, today)
    if not last:
        return {"skipped": True}
    start = (dt.date.fromisoformat(last) + dt.timedelta(days=1)).isoformat()
    dates = _ak_trade_dates(start, f"{today.year}-12-31")
    if dates.empty or dates["date"].max() < today.isoformat():
        return {"error": "新浪交易日历尚未覆盖今日", "through": last}
    written = db.upsert("trade_calendar", dates, ["date"])
    if _SCHEDULER is not None:
        _prime_intraday(_SCHEDULER, cfg)
    return {"written": written, "through": dates["date"].max()}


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


def _guard(
    name: str, fn: Callable[[Database, dict], Any], need_trading_day: bool = True
) -> Callable[[], None]:
    def _job() -> None:
        cfg = load_config()
        db = get_db(cfg["app"]["db_path"])
        try:
            if need_trading_day and not is_trading_day(db):
                covered = not _expired_calendar_end(db, _now().date())
                detail = "非交易日跳过" if covered else "交易日历未覆盖今日，暂停抓取"
                _record(db, name, covered, detail)
                log.info("%s: %s", name, detail)
                return
            result = fn(db, cfg)
            if isinstance(result, dict) and (result.get("error") or result.get("ok") is False):
                _record(db, name, False, _summarize(result))
                log.warning("%s 失败: %s", name, result.get("error") or "校验未通过")
                return
            _record(db, name, True, _summarize(result))
            log.info("%s 完成", name)
        except Exception as exc:  # 单任务失败不阻塞调度
            _record(db, name, False, f"{type(exc).__name__}: {exc}")
            log.exception("%s 失败", name)

    return _job


def _summarize(result: Any) -> Any:
    if isinstance(result, dict):
        return {
            key: value
            for key, value in result.items()
            if isinstance(value, (str, int, float, bool, type(None)))
        }
    return result


def _theme_v2_chain(
    db: Database, cfg: dict, start: str, end: str | None = None, with_reason: bool = True
) -> dict:
    """收盘后按依赖顺序重建 v2 题材链路；单步失败只记录，不阻断后续步骤。

    支持区间重建：``end`` 缺省等于 ``start``，即逐日调用保持原单日语义。
    ``with_reason=False`` 时不拉涨停原因，供启动自检用自己的独立步骤拉取一次，
    避免同区间重复请求 THS。单日沿用 ``date=`` 形态：区间形态会按 ``trade_calendar``
    过滤，单日不在日历里时会静默返回空。
    """
    start = str(start)[:10]
    end = str(end or start)[:10]
    from qd.features.catchup_pool import rebuild_catchup_pool
    from qd.features.dual_axis import rebuild_dual_axis
    from qd.features.leader_lifecycle import rebuild_leader_lifecycle
    from qd.features.mainline import rebuild_mainline
    from qd.features.regulation import rebuild_stock_regulation
    from qd.features.stock_identity import rebuild_stock_identity
    from qd.features.theme_end import rebuild_theme_end
    from qd.features.theme_rebuild import rebuild_theme_v2
    from qd.features.theme_roles import rebuild_theme_roles
    from qd.sync.reason_sync import sync_limit_reason

    def _limit_reason() -> Any:
        if start == end:
            return sync_limit_reason(db, cfg, date=start, force=True)
        return sync_limit_reason(db, cfg, start=start, end=end, force=True)

    steps: list[tuple[str, Callable[[], Any]]] = [
        # 先落涨停原因，v2 强度依赖唯一主因；force 覆盖盘中 ths_intraday 行为最终收盘口径
        ("limit_reason", _limit_reason),
        ("theme_v2", lambda: rebuild_theme_v2(db, cfg, start, end)),
        ("regulation", lambda: rebuild_stock_regulation(db, start, end)),
        ("mainline", lambda: rebuild_mainline(db, start, end)),
        ("theme_roles", lambda: rebuild_theme_roles(db, start, end)),
        ("dual_axis", lambda: rebuild_dual_axis(db, start, end)),
        ("leader_lifecycle", lambda: rebuild_leader_lifecycle(db, start, end)),
        ("stock_identity", lambda: rebuild_stock_identity(db, start, end)),
        ("catchup", lambda: rebuild_catchup_pool(db, start, end)),
        ("theme_end", lambda: rebuild_theme_end(db, start, end)),
    ]
    if not with_reason:
        steps = [entry for entry in steps if entry[0] != "limit_reason"]
    result: dict[str, Any] = {}
    for name, step in steps:
        try:
            result[name] = step()
        except Exception as exc:  # noqa: BLE001 - 单步失败不阻断后续题材步骤
            log.warning("题材链路 %s 失败: %s", name, exc)
            result[name] = {"error": f"{type(exc).__name__}: {exc}"}
    return result


def _close_sync(db: Database, cfg: dict) -> dict:
    from qd.predict.planner import make_plan
    from qd.sync.daily_sync import latest_trade_date, repair_day_gaps, sync_daily
    from qd.sync.feature_build import build_features
    from qd.sync.history_sync import sync_adj_factors, sync_indices
    from qd.sync.market_sync import automatic

    automatic(db, cfg, pull_only=True)
    counts = sync_daily(db, None, with_pools=True)
    target = str(counts.get("date") or latest_trade_date())
    # 当日日线来自实时快照，个别有行情的股票可能漏采；收盘后按缺口精确补一次
    repaired = {"missing": 0, "written": 0, "empty": 0}
    try:
        repaired = repair_day_gaps(db, target)
    except Exception as exc:  # noqa: BLE001 - 回补失败不影响其余收盘任务
        log.warning("收盘缺口回补失败: %s", exc)
        repaired = {"error": f"{type(exc).__name__}: {exc}"}
    built = build_features(db, cfg, start=target, end=target)

    # 增强数据（指数/复权因子）失败不阻塞既有日线、特征与计划任务
    def _safe(fn):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001 - 新同步失败需落态
            log.warning("收盘增强同步失败: %s", exc)
            return {"error": f"{type(exc).__name__}: {exc}"}

    # 指数源偶有一日延迟，按“上一交易日 → 当日”回写，顺带修复前一日缺口
    prev = db.query(
        "SELECT date FROM trade_calendar WHERE date < ? ORDER BY date DESC LIMIT 1", (target,)
    )
    index_start = "" if prev.empty or not prev.iloc[0]["date"] else str(prev.iloc[0]["date"])[:10]
    indices = _safe(lambda: sync_indices(db, start=index_start or target, end=target))
    adj_factors = _safe(lambda: sync_adj_factors(db, end=target, recent_days=15))
    automatic(db, cfg)
    # 题材 v2 链路：涨停原因 → 强度/归属 → 主线 → 角色 → 双轴 → 龙头生命周期 → 定位 → 补涨 → 终结
    theme_chain = _safe(lambda: _theme_v2_chain(db, cfg, target))
    plan = make_plan(db, cfg, target, write=True)
    from qd.sync.intraday_sync import verify_close_complete

    close_verify = _safe(lambda: verify_close_complete(db, date=target, retry=False, cfg=cfg))
    return {
        "date": target,
        "built": built,
        "repaired": repaired,
        "gap_missing": repaired.get("missing", 0),
        "gap_written": repaired.get("written", 0),
        "stage": plan.get("stage"),
        "candidates": plan.get("summary"),
        "indices": indices,
        "adj_factors": adj_factors,
        "theme_chain": theme_chain,
        "close_verify": close_verify,
    }


def _intraday_tick(db: Database, cfg: dict) -> dict:
    from qd.sync.intraday_sync import sync_intraday_snapshot

    # _guard 已检查交易日。11:30 定时任务即使晚几秒执行也要保留上午收盘价。
    now = _now()
    return sync_intraday_snapshot(db, cfg, force=(now.hour, now.minute) == (11, 30))


def _intraday_close(db: Database, cfg: dict) -> dict:
    from qd.sync.intraday_sync import sync_intraday_snapshot

    return sync_intraday_snapshot(db, cfg, force=True, full=True)


def _close_verify(db: Database, cfg: dict) -> dict:
    from qd.sync.intraday_sync import verify_close_complete

    return verify_close_complete(db, retry=True, cfg=cfg)


def _minute_archive(db: Database, cfg: dict) -> dict:
    """收盘后把当天全部沪深个股的 1 分钟分时与开盘竞价归档，供回看与回测。"""
    from qd.sync.minute_archive import archive_minute_day

    return archive_minute_day(db, cfg)


def _auction_tick(db: Database, cfg: dict) -> dict:
    from qd.sync.auction_capture import capture_auction

    return capture_auction(db, cfg, write=True)


def _auction_finalize(db: Database, cfg: dict) -> dict:
    from qd.sync.auction_capture import finalize_auction

    result = finalize_auction(db, cfg, write=True)
    return {"date": result["capture"]["date"], "summary": result["decisions"].get("summary")}


def _lhb_sync(db: Database, cfg: dict) -> dict:
    """当日盘后刷新，顺带补齐最近四个交易日缺口。"""
    from qd.sync.lhb_sync import sync_lhb, trade_days

    today = _now().date()
    days = trade_days(db, (today - dt.timedelta(days=30)).isoformat(), today.isoformat())
    if not days:
        return {"skipped": True}
    result = sync_lhb(db, days[-5:][0], today.isoformat(), refresh_end=True)
    if result["failed"]:
        first = result["errors"][0]
        raise RuntimeError(f"龙虎榜同步失败 {result['failed']}/{result['total']} 天，"
                           f"{first['date']}：{first['error']}")
    return result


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


def intraday_interval(cfg: dict) -> int:
    try:
        return max(1, min(int((cfg.get("schedule") or {}).get("intraday_interval_minutes", 3)), 60))
    except (TypeError, ValueError):
        return 3


def intraday_minutes(interval: int) -> list[int]:
    """按自午夜起的分钟数列出采样时间，含上午收盘。15:00 另由定稿任务处理。"""
    return [
        *range(9 * 60 + 30, 11 * 60 + 30, interval),
        11 * 60 + 30,
        *range(13 * 60, 15 * 60, interval),
    ]


def _intraday_trigger(interval: int, tz: str) -> OrTrigger:
    minutes: dict[int, list[str]] = {}
    for total in intraday_minutes(interval):
        hour, minute = divmod(total, 60)
        minutes.setdefault(hour, []).append(str(minute))
    return OrTrigger([
        CronTrigger(day_of_week="mon-fri", hour=hour, minute=",".join(values), timezone=tz)
        for hour, values in minutes.items()
    ])


def build_scheduler(cfg: dict | None = None) -> BackgroundScheduler:
    """构建（不启动）调度器；重复调用返回同一实例。"""
    global _SCHEDULER
    if _SCHEDULER is not None:
        return _SCHEDULER
    cfg = cfg or load_config()
    schedule = cfg.get("schedule", {}) or {}
    tz = (cfg.get("app", {}) or {}).get("timezone", "Asia/Shanghai")
    scheduler = BackgroundScheduler(timezone=tz, job_defaults={"coalesce": True, "max_instances": 1})

    # 早盘前检查，若上游暂不可用则午休再试。日历已覆盖时只查本地。
    scheduler.add_job(
        _guard("calendar_refresh", _refresh_calendar, need_trading_day=False),
        CronTrigger(day_of_week="mon-fri", hour="9,12", minute=0, timezone=tz),
        misfire_grace_time=3 * 3600,
        id="calendar_refresh",
        name="交易日历到期补查",
    )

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

    scheduler.add_job(
        _guard("intraday_tick", _intraday_tick),
        _intraday_trigger(intraday_interval(cfg), tz),
        misfire_grace_time=59,
        id="intraday_tick",
        name="盘中实时快照",
    )

    hour, minute = _at(schedule.get("intraday_close", "15:00"), (15, 0))
    scheduler.add_job(
        _guard("intraday_close", _intraday_close),
        CronTrigger(day_of_week="mon-fri", hour=hour, minute=minute, timezone=tz),
        misfire_grace_time=300,
        id="intraday_close",
        name="15:00 收盘定稿快照",
    )

    hour, minute = _at(schedule.get("close_verify", "15:40"), (15, 40))
    scheduler.add_job(
        _guard("close_verify", _close_verify),
        CronTrigger(day_of_week="mon-fri", hour=hour, minute=minute, timezone=tz),
        id="close_verify",
        name="收盘完整性校验",
    )

    # 全市场分时归档依赖当日行情已落库，放在收盘校验之后；耗时较长但只跑一次
    hour, minute = _at(schedule.get("minute_archive", "15:50"), (15, 50))
    scheduler.add_job(
        _guard("minute_archive", _minute_archive),
        CronTrigger(day_of_week="mon-fri", hour=hour, minute=minute, timezone=tz),
        id="minute_archive",
        name="收盘全市场分时+竞价归档",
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
        name="回测日报",
    )

    hour, minute = _at(schedule.get("lhb_sync", "18:30"), (18, 30))
    scheduler.add_job(
        _guard("lhb_sync", _lhb_sync),
        CronTrigger(day_of_week="mon-fri", hour=hour, minute=minute, timezone=tz),
        id="lhb_sync",
        name="盘后龙虎榜及席位同步",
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


def _prime_intraday(scheduler: BackgroundScheduler, cfg: dict) -> None:
    """盘中启动且当前快照缺失或过期时，沿用同一个任务立即抓取，不回放历史。"""
    from qd.sync.intraday_sync import is_intraday_session

    now = _now()
    db = get_db(cfg["app"]["db_path"])
    if now.weekday() < 5 and now.hour >= 9 and _expired_calendar_end(db, now.date()):
        # 网络请求交给调度线程，补到今日后再判断是否需要盘中快照。
        scheduler.get_job("calendar_refresh").modify(next_run_time=now)
        return
    if not is_intraday_session(db, now=now) or now.hour == 15:
        return
    job = scheduler.get_job("intraday_tick")
    upcoming = job.trigger.get_next_fire_time(None, now)
    if upcoming and 0 < (upcoming - now).total_seconds() < 30:
        return
    cutoff = now - dt.timedelta(minutes=intraday_interval(cfg))
    recent = db.query(
        "SELECT 1 FROM intraday_market WHERE date = ? AND ts > ? LIMIT 1",
        (now.date().isoformat(), cutoff.strftime("%Y-%m-%d %H:%M:%S")),
    )
    if recent.empty:
        job.modify(next_run_time=now)


def start_scheduler(cfg: dict | None = None) -> BackgroundScheduler:
    cfg = cfg or load_config()
    scheduler = build_scheduler(cfg)
    if not scheduler.running:
        try:
            _prime_intraday(scheduler, cfg)
        except Exception as exc:  # noqa: BLE001 - 未建表等情况不能阻止后续定时任务
            log.warning("检查启动快照失败: %s", exc)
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
