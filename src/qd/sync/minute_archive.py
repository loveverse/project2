"""收盘后全市场 1 分钟分时与竞价归档。

此前的分钟线只在用户点开个股时按需缓存，没被点开的股票（例如最近才进入主线分组的
个股）没有历史分时。本模块在收盘后遍历全部沪深个股，把当天的 1 分钟线与开盘竞价
写入 ``stock_minute_bars`` / ``stock_auction_bars``，供分时回看与回测使用。

数据源为腾讯分钟线：一次返回最近约 1.3 个交易日（320 根），因此只能归档当天；
历史缺口需要从归档启用之日起逐日积累。北交所不在腾讯分钟线覆盖范围内，整段跳过。
"""

from __future__ import annotations

import time
from typing import Callable, Iterable

import pandas as pd

from qd.logging import get_logger
from qd.providers import tencent_minute
from qd.store.db import Database
from qd.sync.minute_cache import AUCTION_DB_COLS, MINUTE_DB_COLS
from qd.utils.calendar import now_cn
from qd.utils.symbols import normalize_code

log = get_logger("sync.minute_archive")

ARCHIVE_SOURCE = "tencent"
ARCHIVE_PERIOD = 1
# 完整交易日约 241 根；低于该值视为未归档完整，下次继续补
COMPLETE_BARS = 200
# 合并提交，避免每只股票一次事务导致全市场归档过慢
BATCH_SIZE = 50


def _resolve_date(db: Database, date: str | None) -> str:
    text = str(date or "").strip()[:10]
    if text:
        return text
    return now_cn().date().isoformat()


def candidate_codes(db: Database) -> list[str]:
    """全部在市沪深个股；北交所、退市股不参与腾讯分钟线归档。"""
    frame = db.query(
        "SELECT code FROM stock_basic "
        "WHERE COALESCE(out_date, '') = '' "
        "AND (code LIKE '0%' OR code LIKE '3%' OR code LIKE '6%') "
        "ORDER BY code"
    )
    return [normalize_code(code) for code in frame["code"].tolist()] if not frame.empty else []


def archived_codes(db: Database, date: str) -> set[str]:
    """当天已由归档任务写完整的代码，用于断点续跑。

    只看 ``source='tencent'`` 的行：用户点开个股时写的是 akshare 缓存，可能没有竞价，
    这类股票仍需重新归档一次。
    """
    frame = db.query(
        "SELECT code, COUNT(*) AS n FROM stock_minute_bars "
        "WHERE period = ? AND substr(ts, 1, 10) = ? AND source = ? GROUP BY code",
        (ARCHIVE_PERIOD, date, ARCHIVE_SOURCE),
    )
    if frame.empty:
        return set()
    return {
        normalize_code(row["code"])
        for _, row in frame.iterrows()
        if int(row["n"] or 0) >= COMPLETE_BARS
    }


def priority_codes(db: Database, date: str) -> set[str]:
    """当日主线分组内的个股；归档时优先处理，保证刚进分组的票尽快有分时。"""
    try:
        frame = db.query("SELECT DISTINCT code FROM theme_role_daily WHERE date = ?", (date,))
    except Exception:  # noqa: BLE001 - 旧库缺表时按全市场顺序
        return set()
    if frame.empty:
        return set()
    return {normalize_code(code) for code in frame["code"].tolist()}


def _ordered_targets(db: Database, date: str) -> list[str]:
    targets = candidate_codes(db)
    priority = priority_codes(db, date)
    if priority:
        # 主线分组个股排在最前，其余按代码顺序，避免用户等待全市场跑完
        targets.sort(key=lambda code: (0 if code in priority else 1, code))
    return targets


def _auction_row(code: str, date: str, day: pd.DataFrame) -> pd.DataFrame | None:
    """开盘竞价取 09:30 第一根分钟线（腾讯把集合竞价并在这根里）。"""
    if day.empty:
        return None
    first = day.iloc[0]
    if str(first["ts"])[:16] != f"{date} 09:30":
        return None
    return pd.DataFrame([{
        "code": code,
        "date": date,
        "segment": "open",
        "ts": "09:25",
        "price": float(first["close"]),
        "volume": float(first["volume"]),
        "amount": float(first["amount"]),
        "source": ARCHIVE_SOURCE,
    }], columns=AUCTION_DB_COLS)


def _emit(progress: Callable[[dict], None] | None, stats: dict, stage: str, index: int, total: int) -> None:
    if progress is None:
        return
    progress({
        "stage": stage,
        "date": stats["date"],
        "total": total,
        "processed": index,
        "skipped": stats["skipped"],
        "written": stats["written"],
        "empty": stats["empty"],
        "failed": stats["failed"],
        "bars": stats["bars"],
    })


def archive_minute_day(
    db: Database,
    cfg: dict | None = None,
    date: str | None = None,
    codes: Iterable[str] | None = None,
    limit: int | None = None,
    interval: float | None = None,
    force: bool = False,
    progress: Callable[[dict], None] | None = None,
    provider: Callable[[str], pd.DataFrame] | None = None,
) -> dict:
    """把指定交易日的全市场 1 分钟线与开盘竞价写入归档表。

    ``codes`` 可指定代码子集（联调/补跑）；``limit`` 限制数量；``force`` 忽略已完成标记。
    ``progress`` 每 20 只回调一次，字段与 /api/data/sync 的后台任务进度一致。
    """
    cfg = cfg or {}
    schedule = (cfg.get("schedule", {}) or {}) if isinstance(cfg, dict) else {}
    if interval is None:
        interval = float(schedule.get("minute_archive_interval", 0.2) or 0.2)
    interval = max(0.0, float(interval))
    provider = provider or tencent_minute.minute_bars
    target_date = _resolve_date(db, date)

    if codes:
        targets = [normalize_code(code) for code in codes if normalize_code(code)]
    else:
        targets = _ordered_targets(db, target_date)
    if limit:
        targets = targets[: int(limit)]

    done = set() if force else archived_codes(db, target_date)
    todo = [code for code in targets if code not in done]
    stats = {
        "date": target_date,
        "total": len(targets),
        "skipped": len(targets) - len(todo),
        "written": 0,
        "empty": 0,
        "failed": 0,
        "bars": 0,
        "auctions": 0,
    }
    total = len(todo)
    minute_batch: list[pd.DataFrame] = []
    auction_batch: list[pd.DataFrame] = []

    def flush() -> None:
        if minute_batch:
            merged = pd.concat(minute_batch, ignore_index=True)
            db.upsert("stock_minute_bars", merged[MINUTE_DB_COLS], MINUTE_DB_COLS)
            minute_batch.clear()
        if auction_batch:
            merged = pd.concat(auction_batch, ignore_index=True)
            db.upsert("stock_auction_bars", merged[AUCTION_DB_COLS], AUCTION_DB_COLS)
            auction_batch.clear()

    _emit(progress, stats, "running", 0, total)
    for index, code in enumerate(todo, start=1):
        try:
            frame = provider(code)
        except Exception as exc:  # noqa: BLE001 - 单只失败不中断全市场归档
            stats["failed"] += 1
            log.warning("分时归档失败 %s: %s", code, exc)
        else:
            day = frame[frame["ts"].astype(str).str[:10] == target_date] if frame is not None and not frame.empty else frame
            if frame is None or frame.empty or day is None or day.empty:
                stats["empty"] += 1
            else:
                rows = day.copy()
                rows["code"] = code
                rows["period"] = ARCHIVE_PERIOD
                rows["source"] = ARCHIVE_SOURCE
                minute_batch.append(rows)
                stats["written"] += 1
                stats["bars"] += len(rows)
                auction = _auction_row(code, target_date, rows)
                if auction is not None:
                    auction_batch.append(auction)
                    stats["auctions"] += 1
        if len(minute_batch) >= BATCH_SIZE:
            flush()
        if index % 20 == 0 or index == total:
            _emit(progress, stats, "running" if index < total else "done", index, total)
        if index % 200 == 0:
            log.info(
                "分时归档 %s 进度 %d/%d，写入 %d，空 %d，失败 %d",
                target_date, index, total, stats["written"], stats["empty"], stats["failed"],
            )
        if interval:
            time.sleep(interval)
    flush()
    _emit(progress, stats, "done", total, total)
    log.info(
        "分时归档完成 %s：目标 %d，跳过 %d，写入 %d，空 %d，失败 %d，分钟行 %d",
        target_date, stats["total"], stats["skipped"], stats["written"],
        stats["empty"], stats["failed"], stats["bars"],
    )
    return stats
