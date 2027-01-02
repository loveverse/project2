"""按股票复用不同概念的同份财报。网络读取和落盘均不占用行情库的锁。"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from tempfile import NamedTemporaryFile

from qd.features.business import make_reports
from qd.logging import get_logger
from qd.providers.business import fetch_business
from qd.utils.calendar import now_cn

log = get_logger("sync.business")
_LOCKS = [threading.Lock() for _ in range(64)]


def read_company(folder: Path, code: str) -> dict | None:
    try:
        data = json.loads((folder / f"{code}.json").read_text(encoding="utf-8"))
        if data.get("code") != code or not isinstance(data.get("fetched_at"), str):
            return None
        if not isinstance(data["reports"], list):
            return None
        for report in data["reports"]:
            if not report["report_date"] or not isinstance(report["items"], list):
                return None
            for item in report["items"]:
                if not isinstance(item["name"], str) or not {"revenue", "revenue_pct", "dimension"} <= item.keys():
                    return None
        return data
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        pass
    return None


def _save(folder: Path, data: dict) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", dir=folder, encoding="utf-8", delete=False) as tmp:
        json.dump(data, tmp, ensure_ascii=False, allow_nan=False)
    try:
        Path(tmp.name).replace(folder / f"{data['code']}.json")
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def load_company(folder: Path, code: str, *, request_interval: float = 0) -> dict:
    """当日成功结果复用。失败不缓存为空，旧结果明确标记过期。"""
    with _LOCKS[int(code) % len(_LOCKS)]:
        now = now_cn()
        today = now.date().isoformat()
        cached = read_company(folder, code)
        if cached and cached["fetched_at"].startswith(today):
            return cached
        if request_interval:
            time.sleep(request_interval)
        try:
            reports = make_reports(fetch_business(code), today)
        except Exception:
            log.warning("主营构成获取失败 %s", code, exc_info=True)
            if cached:
                return {**cached, "stale": True}
            raise
        if not reports and cached and cached["reports"]:
            return {**cached, "stale": True}
        data = {"code": code, "fetched_at": now.strftime("%Y-%m-%d %H:%M:%S"), "reports": reports}
        _save(folder, data)
        return data


def sync_leader_reports(folder: Path, boards: list[dict], progress, should_stop) -> dict:
    """优先抓各组第一名，再补其余名次；同一股票只查一次。"""
    codes = list(dict.fromkeys(board["leaders"][rank]["code"] for rank in range(3)
                               for board in boards if len(board["leaders"]) > rank))
    state = {"total": len(codes), "done": 0, "failed": 0, "empty": 0}
    progress(state)
    for code in codes:
        if should_stop():
            break
        try:
            data = load_company(folder, code, request_interval=0.1)
            if data.get("stale"):
                state["failed"] += 1
            elif not data["reports"]:
                state["empty"] += 1
        except Exception:
            state["failed"] += 1
        state["done"] += 1
        progress(state)
    return state
