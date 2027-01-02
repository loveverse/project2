"""FastAPI 应用：路由注册、静态前端托管与可选调度器生命周期。"""

from __future__ import annotations

import json
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from qd.api.deps import get_config, get_database, latest_date
from qd.api.routes_anomaly import router as anomaly_router
from qd.api.routes_auction import router as auction_router
from qd.api.routes_backtest import router as backtest_router
from qd.api.routes_content import router as content_router
from qd.api.routes_data import router as data_router
from qd.api.routes_intraday import router as intraday_router
from qd.api.routes_leaders import router as leaders_router
from qd.api.routes_lhb import router as lhb_router
from qd.api.routes_market import router as market_router
from qd.api.routes_plan import router as plan_router
from qd.api.routes_portfolio import router as portfolio_router
from qd.api.routes_research import router as research_router
from qd.api.routes_stocks import router as stocks_router
from qd.api.routes_trading import router as trading_router
from qd.api.routes_workbench import router as workbench_router
from qd.logging import get_logger

log = get_logger("api")


def _startup_sync_enabled(cfg: dict) -> bool:
    """启动自检开关：配置项默认开启，环境变量 ``QD_STARTUP_SYNC=0/false/off`` 强制关闭。"""
    if os.environ.get("QD_STARTUP_SYNC", "").strip().lower() in ("0", "false", "off"):
        return False
    return bool((cfg.get("startup_sync") or {}).get("enabled", True))


def _start_startup_sync() -> None:
    """后台提交启动自检：占位成功才起任务，任何异常只记日志，绝不阻断 API 启动。"""
    try:
        cfg = get_config()
        if not _startup_sync_enabled(cfg):
            log.info("启动自检已在配置或环境变量中关闭，跳过")
            return
        from qd.api import jobs
        from qd.api.routes_data import _startup_cancelled
        from qd.sync.startup_sync import (
            claim_startup_lock,
            release_startup_lock,
            run_startup_sync,
        )

        db = get_database()
        # 本进程此时还没有同名活任务：DB 里的 running 一定是上次中断的残留，重新占位
        if not claim_startup_lock(db, live_job=jobs.get("startup_sync") is not None):
            log.info("已有启动自检在运行，跳过")
            return

        def runner() -> dict:
            try:
                return run_startup_sync(db, get_config(), progress=None, should_stop=_startup_cancelled)
            except Exception:  # noqa: BLE001 - 自检失败只落日志，不影响 API
                log.warning("启动自检执行失败", exc_info=True)
                return {"status": "failed"}

        try:
            jobs.submit("startup_sync", "startup_sync", runner)
        except Exception:  # noqa: BLE001 - 提交失败必须回滚占位，避免 DB 永久卡在 running
            log.warning("启动自检提交失败，回滚占位", exc_info=True)
            release_startup_lock(db)
            return
        log.info("启动自检已提交后台执行")
    except Exception:  # noqa: BLE001 - 自检提交失败不阻塞启动
        log.warning("启动自检提交失败", exc_info=True)


@asynccontextmanager
async def lifespan(app: FastAPI):
    from qd.scheduler import scheduler_enabled, shutdown_scheduler, start_scheduler

    # 回测任务只存在于当前进程内存：重启后遗留的 running 记录已不可能继续执行，
    # 这里统一标记为 failed，避免前端一直显示“运行中”且持续轮询。
    try:
        get_database().execute("UPDATE backtest_runs SET status = 'failed' WHERE status = 'running'")
    except Exception:  # noqa: BLE001 - 清理失败不阻塞启动
        log.warning("清理遗留回测状态失败", exc_info=True)

    if scheduler_enabled():
        start_scheduler(get_config())
    _start_startup_sync()
    yield
    shutdown_scheduler()


def create_app() -> FastAPI:
    app = FastAPI(
        title="短线情绪周期选股系统",
        version="0.1.0",
        description="盘后批处理生成次日计划，9:15–9:26 只分析候选池竞价并微调。",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    # stocks_router 必须先于 market_router 注册：market_router 的 /api/stocks/{code}
    # 会按声明顺序吞掉 /api/stocks/search。
    for router in (
        stocks_router, market_router, intraday_router, anomaly_router, plan_router, auction_router,
        portfolio_router, trading_router, data_router, backtest_router,
        research_router, workbench_router, content_router, lhb_router, leaders_router,
    ):
        app.include_router(router)

    @app.get("/api/health", tags=["health"])
    def health() -> dict:
        db = get_database()
        cfg = get_config()
        latest = {
            "market": latest_date(db),
            "daily": latest_date(db, "daily_bars"),
            "signals": latest_date(db, "signals"),
            "auction": latest_date(db, "auction_daily"),
            "portfolio": latest_date(db, "portfolio_snapshots"),
            "backtest": latest_date(db, "backtest_runs"),
            "intraday": latest_date(db, "intraday_market"),
            "lhb": latest_date(db, "lhb_board"),
        }
        last_jobs = {}
        for key in (
            "calendar_refresh", "close_sync", "auction_tick", "auction_finalize", "daily_stats",
            "daily_report", "weekly_calibrate",
            "intraday_tick", "intraday_close", "close_verify", "lhb_sync",
        ):
            try:
                raw = db.get_state(f"job_last_{key}")
                last_jobs[key] = json.loads(raw) if raw else None
            except Exception:  # noqa: BLE001 - 状态读取失败不影响健康检查
                last_jobs[key] = None
        ready = bool(latest["market"])
        from qd.scheduler import scheduler_info
        from qd.sync.intraday_sync import latest_intraday, market_status
        from qd.sync.startup_sync import startup_sync_state

        intraday_row = latest_intraday(db)
        intraday = {
            "date": intraday_row.get("date", "") or "",
            "ts": intraday_row.get("ts", "") or "",
            "market_status": market_status(db),
            "zt_count": intraday_row.get("zt_count"),
            "dt_count": intraday_row.get("dt_count"),
            "broken_count": intraday_row.get("broken_count"),
            "total_amount": intraday_row.get("total_amount"),
        }

        return {
            "ok": True,
            "version": "0.1.0",
            "timezone": cfg["app"]["timezone"],
            "db_path": cfg["app"]["db_path"],
            "ready": ready,
            "latest": latest,
            "intraday": intraday,
            "scheduler": scheduler_info(),
            "startup_sync": startup_sync_state(db),
            "last_jobs": last_jobs,
        }

    dist = Path(get_config()["app"]["root"]) / "admin" / "dist"
    if dist.exists():
        app.mount("/", StaticFiles(directory=str(dist), html=True), name="admin")
    else:
        @app.get("/", include_in_schema=False)
        def root() -> dict:
            return {
                "name": "短线情绪周期选股系统",
                "api": "/docs",
                "admin": "前端未构建：pnpm --filter @qd/admin build",
            }

    log.info("API 已创建，前端目录存在=%s", dist.exists())
    return app


app = create_app()
