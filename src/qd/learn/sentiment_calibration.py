"""每日情绪校准快照：大盘情绪、微盘情绪、连板高度、晋级率与绕异动。

所有查询严格限制 date <= as_of，避免回测使用未来数据；
任一子块失败只降级为 0/False，不阻断校准主流程。
"""

from __future__ import annotations

import json
from typing import Any

import pandas as pd

SNAPSHOT_COLS = [
    "date", "max_board", "height_ceiling_20", "height_break",
    "promotion_rate", "promotion_median_5", "promotion_break",
    "micro_score", "small_cap_ratio", "first_ratio", "style", "micro_weak",
    "anomaly_10d_count", "anomaly_30d_count", "anomaly_30d_break",
    "market_stage", "index_ret", "evidence_json",
]

TABLE = "strategy_sentiment_daily"


def _num(value: Any, default: float | None = 0.0) -> float | None:
    try:
        if value is None or pd.isna(value):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _int(value: Any, default: int = 0) -> int:
    number = _num(value, None)
    return default if number is None else int(number)


def _py(value: Any) -> Any:
    """把 DuckDB/pandas 标量转为可 JSON 化的 Python 类型。"""
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    if hasattr(value, "item"):
        try:
            return value.item()
        except (ValueError, AttributeError):
            pass
    return value


def _market_window(db, as_of: str) -> pd.DataFrame:
    """取 as_of 及以前最近 21 行 market_daily（当日 + 前 20 日）。"""
    try:
        return db.query(
            "SELECT date, max_board, promotion_rate_all, stage, index_ret "
            "FROM market_daily WHERE date <= ? ORDER BY date DESC LIMIT 21",
            (as_of,),
        )
    except Exception:  # noqa: BLE001 - 空库/旧库缺列时降级
        return pd.DataFrame()


def _count(db, sql: str, params: tuple) -> int:
    try:
        frame = db.query(sql, params)
    except Exception:  # noqa: BLE001 - 表缺失时按 0 处理
        return 0
    if frame is None or frame.empty:
        return 0
    return _int(frame.iloc[0].get("n"))


def _style_block(db, as_of: str) -> dict[str, Any]:
    """微盘股情绪：调用大盘风格模块，失败时返回空结构。"""
    try:
        from qd.features.market_style import compute_style

        style = compute_style(db, as_of) or {}
    except Exception:  # noqa: BLE001 - 风格计算失败降级
        style = {}
    micro_score = _num(style.get("micro_score"), None)
    small_ratio = _num(style.get("small_cap_ratio"), None)
    return {
        "micro_score": micro_score,
        "small_cap_ratio": small_ratio,
        "first_ratio": _num(style.get("first_ratio"), None),
        "style": str(style.get("style") or ""),
        "micro_weak": bool(
            micro_score is not None and small_ratio is not None
            and micro_score < 60 and small_ratio < 0.5
        ),
    }


def build_snapshot(db, cfg: dict[str, Any], date: str) -> dict[str, Any]:
    """构建某日情绪校准快照（不落库）。cfg 预留策略级开关。"""
    as_of = str(date)[:10]
    market = _market_window(db, as_of)
    max_board = 0
    ceiling = 0
    promotion_rate: float | None = None
    promotion_median: float | None = None
    market_stage = ""
    index_ret: float | None = None
    effective_date = as_of
    if market is not None and not market.empty:
        current = market.iloc[0]
        effective_date = str(current.get("date") or as_of)[:10]
        max_board = _int(current.get("max_board"))
        promotion_rate = _num(current.get("promotion_rate_all"), None)
        market_stage = str(current.get("stage") or "")
        index_ret = _num(current.get("index_ret"), None)
        prev = market.iloc[1:]
        ceiling_values = [
            value for value in (_num(v, None) for v in prev.get("max_board", []))
            if value is not None
        ]
        ceiling = int(max(ceiling_values)) if ceiling_values else 0
        promo_values = [
            value for value in (_num(v, None) for v in prev.head(5).get("promotion_rate_all", []))
            if value is not None
        ]
        if promo_values:
            promotion_median = float(pd.Series(promo_values).median())

    height_break = bool(max_board > ceiling and ceiling > 0)
    promotion_break = bool(
        height_break
        and promotion_rate is not None
        and promotion_rate > 0
        and promotion_median is not None
        and promotion_rate > promotion_median
    )

    style = _style_block(db, as_of)

    anomaly_10d = _count(
        db,
        "SELECT COUNT(*) AS n FROM stock_regulation_daily "
        "WHERE date = ? AND COALESCE(dev10, 0) >= 100",
        (effective_date,),
    )
    anomaly_30d = _count(
        db,
        "SELECT COUNT(*) AS n FROM stock_regulation_daily "
        "WHERE date = ? AND COALESCE(dev30, 0) >= 200",
        (effective_date,),
    )
    anomaly_break = _count(
        db,
        "SELECT COUNT(*) AS n FROM stock_regulation_daily r "
        "JOIN stock_daily_features f ON f.date = r.date AND f.code = r.code "
        "WHERE r.date = ? AND COALESCE(r.dev30, 0) >= 200 AND f.is_zt",
        (effective_date,),
    ) > 0

    evidence = {
        "height": (
            f"最高板 {max_board}，前 20 日上限 {ceiling}"
            + ("，高度突破" if height_break else "")
        ),
        "promotion": (
            "晋级率缺失"
            if promotion_rate is None
            else f"晋级率 {promotion_rate * 100:.1f}%，前 5 日中位 "
            + ("-" if promotion_median is None else f"{promotion_median * 100:.1f}%")
            + ("，晋级率抬升" if promotion_break else "")
        ),
        "micro": (
            "微盘情绪数据不足"
            if style["micro_score"] is None
            else f"微盘情绪分 {style['micro_score']:.0f}，小票涨停占比 "
            f"{(style['small_cap_ratio'] or 0) * 100:.1f}%，风格 {style['style'] or '未知'}"
            + ("，情绪转弱" if style["micro_weak"] else "")
        ),
        "anomaly": (
            f"10 日 100% 异动 {anomaly_10d} 只，30 日 200% 异动 {anomaly_30d} 只"
            + ("，绕异动后继续走强" if anomaly_break else "")
        ),
    }

    return {
        "date": as_of,
        "max_board": int(max_board),
        "height_ceiling_20": int(ceiling),
        "height_break": height_break,
        "promotion_rate": promotion_rate,
        "promotion_median_5": promotion_median,
        "promotion_break": promotion_break,
        "micro_score": style["micro_score"],
        "small_cap_ratio": style["small_cap_ratio"],
        "first_ratio": style["first_ratio"],
        "style": style["style"],
        "micro_weak": style["micro_weak"],
        "anomaly_10d_count": int(anomaly_10d),
        "anomaly_30d_count": int(anomaly_30d),
        "anomaly_30d_break": bool(anomaly_break),
        "market_stage": market_stage,
        "index_ret": index_ret,
        "evidence_json": json.dumps(evidence, ensure_ascii=False),
    }


def persist_snapshot(db, snapshot: dict[str, Any]) -> int:
    """按 date 幂等写入快照表。"""
    if not snapshot or not snapshot.get("date"):
        return 0
    row = {key: snapshot.get(key) for key in SNAPSHOT_COLS}
    return db.upsert(TABLE, pd.DataFrame([row]), SNAPSHOT_COLS)


def latest_snapshot(db, date: str | None = None) -> dict[str, Any]:
    """取 date 及以前最新一条快照；无数据返回空字典。"""
    target = str(date or "")[:10]
    sql = f"SELECT * FROM {TABLE}"
    params: tuple = ()
    if target:
        sql += " WHERE date <= ?"
        params = (target,)
    sql += " ORDER BY date DESC LIMIT 1"
    try:
        frame = db.query(sql, params)
    except Exception:  # noqa: BLE001 - 表缺失时视为无快照
        return {}
    if frame is None or frame.empty:
        return {}
    row = frame.iloc[0]
    out: dict[str, Any] = {}
    for key in frame.columns:
        out[str(key)] = _py(row[key])
    raw = out.get("evidence_json")
    try:
        out["evidence"] = json.loads(str(raw)) if raw else {}
    except (TypeError, ValueError):
        out["evidence"] = {}
    return out
