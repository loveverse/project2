"""后台任务：回测异步执行、状态查询与取消请求。"""

from __future__ import annotations

import datetime as dt
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable

from qd.logging import get_logger

log = get_logger("api.jobs")

_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="qd-job")
_LOCK = threading.Lock()
_JOBS: dict[str, "JobState"] = {}


@dataclass
class JobState:
    job_id: str
    kind: str = "backtest"
    status: str = "running"
    started_at: str = field(default_factory=lambda: dt.datetime.now().isoformat(timespec="seconds"))
    finished_at: str = ""
    error: str = ""
    cancel_requested: bool = False
    result: dict = field(default_factory=dict)
    progress: dict = field(default_factory=dict)


def submit(job_id: str, kind: str, fn: Callable[[], dict]) -> JobState:
    state = JobState(job_id=job_id, kind=kind)
    with _LOCK:
        _JOBS[job_id] = state

    def _runner() -> None:
        try:
            result = fn()
            state.result = result or {}
            state.status = "done"
        except Exception as exc:  # noqa: BLE001 - 后台任务错误需落状态而非抛出
            state.status = "failed"
            state.error = f"{exc}"
            log.error("后台任务 %s 失败: %s\n%s", job_id, exc, traceback.format_exc())
        finally:
            state.finished_at = dt.datetime.now().isoformat(timespec="seconds")
            if state.cancel_requested and state.status == "done":
                state.status = "cancelled"

    _EXECUTOR.submit(_runner)
    return state


def get(job_id: str) -> JobState | None:
    with _LOCK:
        return _JOBS.get(job_id)


def update_progress(job_id: str, progress: dict) -> None:
    """更新长任务进度；不改变回测 job 的既有语义。"""
    with _LOCK:
        state = _JOBS.get(job_id)
        if state is not None:
            state.progress = dict(progress or {})


def request_cancel(job_id: str) -> bool:
    with _LOCK:
        state = _JOBS.get(job_id)
        if state is None or state.status != "running":
            return False
        state.cancel_requested = True
        return True
