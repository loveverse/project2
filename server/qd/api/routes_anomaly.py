"""沪深 A 股上涨异动监控。"""

from __future__ import annotations

import threading
from typing import Literal

from fastapi import APIRouter, HTTPException, Query

from qd.api.deps import get_database
from qd.logging import get_logger
from qd.utils.calendar import now_cn

router = APIRouter(prefix="/api/anomaly", tags=["anomaly"])
log = get_logger("api.anomaly")
_repair_lock = threading.Lock()


@router.get("/monitor")
def monitor(
    mode: Literal["auto", "current", "next"] = "auto",
    index_pct: float | None = Query(None, ge=-10, le=10),
    q: str = Query("", max_length=40),
) -> dict:
    """默认仅列出涨停价内可达的股票。搜索股票时也返回超出涨停价的门槛。"""
    from qd.features.anomaly_monitor import scan_market

    return scan_market(get_database(), now_cn(), mode, index_pct, q.strip())


@router.post("/benchmarks")
def repair_benchmarks() -> dict:
    """只补监控窗口中缺少日线的分类指数，不触发股票及策略重算。"""
    from qd.features.anomaly_monitor import history_days, missing_indices
    from qd.sync.history_sync import sync_index

    if not _repair_lock.acquire(blocking=False):
        raise HTTPException(409, "基准指数正在同步，请稍后刷新")
    try:
        db = get_database()
        days = history_days(db, now_cn())
        if not days:
            raise HTTPException(400, "请先同步个股日线")
        updated = {}
        for code in missing_indices(db, days):
            try:
                updated[code] = sync_index(db, code, days[0], days[-1])
            except Exception:
                log.warning("异动基准同步失败 %s", code, exc_info=True)
        if not any(updated.values()) and missing_indices(db, days):
            raise HTTPException(502, "未能获取基准指数日线，请稍后重试")
        return {"updated": updated, "missing_indices": missing_indices(db, days)}
    finally:
        _repair_lock.release()
