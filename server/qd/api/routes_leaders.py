"""找龙头：已收盘行情排名与公司披露分开读取，榜单查询不依赖外部请求。"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Path as PathParam, Query

from qd.api import jobs
from qd.api.deps import get_config, get_database
from qd.features.board_leaders import board_leaders
from qd.features.business import match_revenue, summary_for
from qd.providers.business import business_url
from qd.sync.business_sync import load_company, read_company, sync_leader_reports
from qd.sync.history_sync import default_history_range
from qd.sync.theme_sync import sync_theme_members, sync_theme_registry
from qd.utils.calendar import now_cn

router = APIRouter(prefix="/api/leaders", tags=["leaders"])
Mode = Literal["ladder", "change"]
_JOB = "board_leaders_sync"
_SUBMIT_LOCK = threading.Lock()


def _folder() -> Path:
    return Path(get_config()["app"]["cache_dir"]) / "business"


def _boards(mode: Mode) -> dict:
    db = get_database()
    _, closed = default_history_range(db)
    dates = db.query("SELECT max(date) AS day FROM daily_bars WHERE date <= ?", [closed])
    date = dates.iloc[0]["day"] or ""
    min_days = int(get_config()["universe"]["min_list_days"])
    boards = board_leaders(db, date, mode, min_list_days=min_days) if date else []
    return {"date": date, "closed": closed, "mode": mode, "min_list_days": min_days, "boards": boards}


@router.get("")
def leaders(mode: Mode = "ladder") -> dict:
    result = _boards(mode)
    folder = _folder()
    today = now_cn().date().isoformat()
    companies = {}
    for board in result["boards"]:
        for stock in board["leaders"]:
            code = stock["code"]
            if code not in companies:
                companies[code] = read_company(folder, code)
            company = companies[code]
            stock["business"] = None
            if company:
                stock["business"] = {**summary_for(board["theme_name"], company),
                                     "stale": not company["fetched_at"].startswith(today)}
    return {**result, "sync": sync_status()}


@router.get("/business/{code}")
def business(code: str = PathParam(pattern=r"^[0-9]{6}$"),
             theme: str = Query(min_length=1, max_length=100)) -> dict:
    try:
        company = load_company(_folder(), code)
    except Exception as exc:
        raise HTTPException(502, "主营构成或合并利润表获取失败，请稍后重试") from exc
    return {
        **company, "source_url": business_url(code), "theme": theme,
        "summary": {**summary_for(theme, company), "stale": company.get("stale", False)},
        "reports": [{**report, "match": match_revenue(theme, report)} for report in company["reports"]],
    }


@router.get("/sync")
def sync_status() -> dict:
    job = jobs.get(_JOB)
    if not job:
        return {"status": "idle"}
    return {"scope": job.kind, "status": job.status, "error": job.error,
            "stopping": job.cancel_requested, **(job.result or job.progress)}


@router.post("/sync")
def sync(scope: Literal["concepts", "reports"], mode: Mode = "ladder") -> dict:
    def progress(state: dict) -> None:
        jobs.update_progress(_JOB, state)

    def run() -> dict:
        if scope == "reports":
            boards = _boards(mode)["boards"]
            if not boards:
                raise ValueError("没有可用榜单，请先同步日线与成分")
            return sync_leader_reports(_folder(), boards, progress,
                                       lambda: bool((job := jobs.get(_JOB)) and job.cancel_requested))
        db, cfg = get_database(), get_config()
        if not sync_theme_registry(db, cfg):
            raise ValueError("未取得概念列表，请检查数据源与概念配置")
        count = sync_theme_members(db, cfg, include_inactive=True, progress=progress)
        if not count:
            raise ValueError("未取得概念成分，已保留原有成分")
        return {}

    with _SUBMIT_LOCK:
        current = jobs.get(_JOB)
        if current and current.status == "running":
            raise HTTPException(409, "找龙头正在更新，请等待当前任务完成")
        jobs.submit(_JOB, scope, run)
    return sync_status()


@router.delete("/sync")
def stop_reports() -> dict:
    job = jobs.get(_JOB)
    if job and job.kind == "reports":
        jobs.request_cancel(_JOB)
    return sync_status()
