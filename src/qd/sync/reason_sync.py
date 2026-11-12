"""同花顺涨停原因同步：单日/区间、幂等覆盖与数据质检。"""

from __future__ import annotations

import datetime as dt
import json
import re
import time
from typing import Any

import pandas as pd

from qd.logging import get_logger
from qd.providers import ths_limit_pool
from qd.utils.calendar import now_cn, trading_days

log = get_logger("sync.reason")

REASON_COLS = [
    "date", "code", "name", "reason_raw", "reason_tags",
    "primary_theme_id", "primary_theme_name", "source", "confidence",
    "seal_amount", "first_seal_time", "last_seal_time", "open_count",
    "boards", "boards_desc", "limit_type", "seal_success_rate",
    "float_market_cap", "turnover_rate", "fetched_at", "event_bonus",
]

_TAG_SPLIT_RE = re.compile(r"[+＋、,，/／;；|｜]+")


def _reason_cfg(cfg: dict[str, Any] | None) -> dict[str, Any]:
    value = (cfg or {}).get("limit_reason")
    return value if isinstance(value, dict) else {}


def _interval(cfg: dict[str, Any] | None) -> float:
    try:
        return max(0.0, float(_reason_cfg(cfg).get("request_interval", 0.3)))
    except (TypeError, ValueError):
        return 0.3


def _iso_date(value: str) -> str:
    text = str(value).strip()
    if "-" in text:
        return dt.date.fromisoformat(text[:10]).isoformat()
    return dt.datetime.strptime(text[:8], "%Y%m%d").date().isoformat()


def split_reason_tags(raw: Any) -> list[str]:
    """原始涨停原因按 +、/ 等分隔符拆分，去空去重并保持顺序。"""
    tags: list[str] = []
    for part in _TAG_SPLIT_RE.split(str(raw or "")):
        tag = part.strip()
        if tag and tag not in tags:
            tags.append(tag)
    return tags


def _target_dates(db, date: str | None, start: str | None, end: str | None) -> list[str]:
    if date:
        return [_iso_date(date)]
    if not start and not end:
        return [now_cn().date().isoformat()]
    start_s = _iso_date(start) if start else "0001-01-01"
    end_s = _iso_date(end) if end else now_cn().date().isoformat()
    if db.count("trade_calendar") == 0:
        return [d.isoformat() for d in trading_days(start_s, end_s)]
    cal = db.query(
        "SELECT date FROM trade_calendar WHERE date BETWEEN ? AND ? ORDER BY date",
        (start_s, end_s),
    )
    if cal.empty:
        return []
    return [str(d)[:10] for d in cal["date"].tolist()]


def _has_rows(db, date: str) -> bool:
    df = db.query("SELECT COUNT(*) AS n FROM stock_limit_reason WHERE date = ?", (date,))
    return False if df.empty else int(df.iloc[0]["n"] or 0) > 0


def _build_frame(df: pd.DataFrame, date: str, source: str = "ths") -> pd.DataFrame:
    out = df.copy()
    out["date"] = date
    out["code"] = out["code"].astype(str).str.zfill(6)
    out["name"] = out.get("name", "").fillna("").astype(str)
    out["reason_raw"] = out.get("reason_raw", "").fillna("").astype(str).str.strip()
    out["reason_tags"] = out["reason_raw"].map(
        lambda raw: json.dumps(split_reason_tags(raw), ensure_ascii=False)
    )
    out["primary_theme_id"] = ""
    out["primary_theme_name"] = ""
    out["source"] = source
    out["confidence"] = "exact"
    out["seal_amount"] = out.get("seal_amount", 0.0)
    out["first_seal_time"] = out.get("first_seal_time", "").fillna("").astype(str)
    out["last_seal_time"] = out.get("last_seal_time", "").fillna("").astype(str)
    out["open_count"] = out.get("open_count", 0)
    out["boards"] = out.get("boards", 1)
    out["boards_desc"] = out.get("boards_desc", "").fillna("").astype(str)
    out["limit_type"] = out.get("limit_type", "").fillna("").astype(str)
    out["seal_success_rate"] = out.get("seal_success_rate", 0.0)
    out["float_market_cap"] = out.get("float_market_cap", 0.0)
    out["turnover_rate"] = out.get("turnover_rate", 0.0)
    out["fetched_at"] = now_cn().strftime("%Y-%m-%d %H:%M:%S")
    out["event_bonus"] = 0
    return out.reindex(columns=REASON_COLS)


def sync_limit_reason(
    db,
    cfg: dict[str, Any] | None,
    date: str | None = None,
    start: str | None = None,
    end: str | None = None,
    force: bool = False,
    source: str = "ths",
) -> dict:
    """同步涨停原因到 stock_limit_reason；单日失败不阻塞区间内其它日期。

    ``source`` 默认 ``ths``（收盘口径）；盘中 tick 传 ``ths_intraday`` 便于区分数据来源。
    """
    result: dict[str, Any] = {"dates": [], "written": 0, "missing_reason": 0, "errors": []}
    if not _reason_cfg(cfg).get("enabled", True):
        log.info("limit_reason 未启用，跳过")
        return result

    days = _target_dates(db, date, start, end)
    interval = _interval(cfg)
    for idx, day in enumerate(days):
        if idx and interval > 0:
            time.sleep(interval)
        if not force and _has_rows(db, day):
            result["dates"].append(day)
            continue
        try:
            df = ths_limit_pool.pool(day)
        except Exception as exc:  # noqa: BLE001 - 单日失败继续后续日期
            log.warning("%s 涨停原因拉取失败: %s", day, exc)
            result["errors"].append({"date": day, "error": str(exc)})
            continue
        if df is None or df.empty:
            log.warning("%s 涨停原因为空", day)
            result["errors"].append({"date": day, "error": "empty"})
            continue

        frame = _build_frame(df, day, source=source)
        missing = int(frame["reason_raw"].eq("").sum())
        db.execute("DELETE FROM stock_limit_reason WHERE date = ?", (day,))
        result["written"] += db.upsert("stock_limit_reason", frame, REASON_COLS)
        result["missing_reason"] += missing
        result["dates"].append(day)
        log.info("%s 涨停原因写入 %d 行（缺原因 %d）", day, len(frame), missing)
        # exact 行落库后再按题材分类补唯一主因；失败不影响已写入的原因
        try:
            from qd.features.reason_infer import apply_primary_themes

            apply_primary_themes(db, day, day)
        except Exception as exc:  # noqa: BLE001 - 主因填充失败不阻塞原因同步
            log.warning("%s 涨停原因主因填充失败（不影响原因写入）: %s", day, exc)

    return result


def _auction_counts(db, start_s: str, end_s: str) -> dict[str, int]:
    """每日竞价定稿覆盖股票数；缺表时返回空映射。"""
    try:
        df = db.query(
            "SELECT date, COUNT(DISTINCT code) AS auction_codes FROM auction_daily "
            "WHERE date BETWEEN ? AND ? GROUP BY date",
            (start_s, end_s),
        )
    except Exception as exc:  # noqa: BLE001 - 竞价表尚未运行时覆盖率记 0
        log.warning("读取竞价覆盖失败: %s", exc)
        return {}
    if df is None or df.empty:
        return {}
    return {
        str(row["date"])[:10]: int(row["auction_codes"] or 0) for _, row in df.iterrows()
    }


def reason_stats(db, start: str | None = None, end: str | None = None) -> dict:
    """逐日统计有原因 / 无原因 / 低置信度 / 首封缺失占比与竞价覆盖率。"""
    start_s = _iso_date(start) if start else "0001-01-01"
    end_s = _iso_date(end) if end else "9999-12-31"
    df = db.query(
        """
        SELECT date,
               COUNT(*) AS total,
               SUM(CASE WHEN TRIM(COALESCE(reason_raw, '')) = '' THEN 1 ELSE 0 END) AS missing,
               SUM(CASE WHEN LOWER(TRIM(COALESCE(confidence, ''))) = 'low' THEN 1 ELSE 0 END) AS low,
               SUM(CASE WHEN TRIM(COALESCE(first_seal_time, '')) = '' THEN 1 ELSE 0 END) AS first_seal_missing
        FROM stock_limit_reason
        WHERE date BETWEEN ? AND ?
        GROUP BY date
        ORDER BY date
        """,
        (start_s, end_s),
    )
    auction = _auction_counts(db, start_s, end_s)

    days: list[dict] = []
    total_all = missing_all = low_all = first_seal_all = auction_all = 0
    for _, row in df.iterrows():
        total = int(row["total"] or 0)
        missing = int(row["missing"] or 0)
        low = int(row["low"] or 0)
        first_seal_missing = int(row["first_seal_missing"] or 0)
        with_reason = total - missing
        auction_codes = int(auction.get(str(row["date"])[:10], 0) or 0)
        days.append(
            {
                "date": str(row["date"])[:10],
                "total": total,
                "with_reason": with_reason,
                "missing_reason": missing,
                "low_confidence": low,
                "first_seal_missing": first_seal_missing,
                "auction_codes": auction_codes,
                "with_reason_ratio": round(with_reason / total, 4) if total else 0.0,
                "missing_reason_ratio": round(missing / total, 4) if total else 0.0,
                "low_confidence_ratio": round(low / total, 4) if total else 0.0,
                "first_seal_missing_ratio": round(first_seal_missing / total, 4) if total else 0.0,
                "auction_coverage_ratio": round(auction_codes / total, 4) if total else 0.0,
            }
        )
        total_all += total
        missing_all += missing
        low_all += low
        first_seal_all += first_seal_missing
        auction_all += auction_codes

    return {
        "start": start_s,
        "end": end_s,
        "days": days,
        "summary": {
            "total": total_all,
            "with_reason": total_all - missing_all,
            "missing_reason": missing_all,
            "low_confidence": low_all,
            "first_seal_missing": first_seal_all,
            "auction_codes": auction_all,
            "with_reason_ratio": round((total_all - missing_all) / total_all, 4) if total_all else 0.0,
            "missing_reason_ratio": round(missing_all / total_all, 4) if total_all else 0.0,
            "low_confidence_ratio": round(low_all / total_all, 4) if total_all else 0.0,
            "first_seal_missing_ratio": round(first_seal_all / total_all, 4) if total_all else 0.0,
            "auction_coverage_ratio": round(auction_all / total_all, 4) if total_all else 0.0,
        },
    }
