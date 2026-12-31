"""大盘风格：科技主升 / 微盘抱团 / 混沌。

口径来自真实数据核对：
- 2 万亿是 2024 年以来成交额的前 25% 分位，作为科技趋势主升的必要条件；
- 科技涨停占比长期只有 10%–33%，不能作为 40% 硬门槛，只作辅助；
- 微盘抱团用涨停股中位流通市值与 < 50 亿占比衡量；
- 跷跷板日频相关性很弱，只输出滚动趋势，不生成买卖信号。
"""

from __future__ import annotations

from datetime import date as date_type, timedelta
from typing import Any

import numpy as np
import pandas as pd

AMOUNT_THRESHOLD = 2.0e12
SMALL_CAP = 5.0e9
TECH_INDUSTRIES = ("C39", "C40", "I64", "I65")
GROWTH_INDEXES = ("sz399006", "sh000688")
BASE_INDEX = "sh000001"
INDEX_NAMES = {
    "sh000001": "上证指数",
    "sz399006": "创业板指",
    "sh000688": "科创50",
}


def _num(value: Any, default: float | None = None) -> float | None:
    try:
        if value is None or pd.isna(value):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _amount_stats(db, date: str) -> tuple[float, float]:
    """当日成交额与近 60 日分位。"""
    try:
        frame = db.query(
            "SELECT total_amount FROM market_daily WHERE date <= ? ORDER BY date DESC LIMIT 60",
            (str(date)[:10],),
        )
    except Exception:  # noqa: BLE001 - 空库降级
        return 0.0, 0.0
    if frame is None or frame.empty:
        return 0.0, 0.0
    values = pd.to_numeric(frame["total_amount"], errors="coerce").dropna().tolist()
    if not values:
        return 0.0, 0.0
    current = float(values[0])
    rank = sum(1 for value in values if float(value) <= current) / len(values)
    return current, round(rank, 4)


def _zt_frame(db, date: str) -> pd.DataFrame:
    target = str(date)[:10]
    try:
        frame = db.query(
            "SELECT f.code, f.amount, f.industry, f.boards, "
            "COALESCE(r.float_market_cap, 0) AS float_market_cap "
            "FROM stock_daily_features f "
            "LEFT JOIN stock_limit_reason r ON f.date = r.date AND f.code = r.code "
            "WHERE f.date = ? AND f.is_zt",
            (target,),
        )
    except Exception:  # noqa: BLE001 - 旧库缺表时退回成交额代理
        frame = db.query(
            "SELECT code, amount, industry, boards, 0 AS float_market_cap "
            "FROM stock_daily_features WHERE date = ? AND is_zt",
            (target,),
        )
    if frame is None or frame.empty:
        return pd.DataFrame()
    frame = frame.copy()
    frame["amount"] = pd.to_numeric(frame["amount"], errors="coerce").fillna(0.0)
    frame["boards"] = pd.to_numeric(frame["boards"], errors="coerce").fillna(0).astype(int)
    frame["float_market_cap"] = pd.to_numeric(frame["float_market_cap"], errors="coerce").fillna(0.0)
    frame["industry"] = frame["industry"].fillna("").astype(str)
    return frame


def _zt_metrics(frame: pd.DataFrame) -> dict:
    if frame.empty:
        return {
            "total_zt": 0, "small_ratio": 0.0, "zt_mv_median": None,
            "first_ratio": 0.0, "tech_breadth": 0.0, "max_board": 0,
            "mv_available": False,
        }
    mv = frame["float_market_cap"]
    valid_mv = mv[mv > 0]
    mv_available = len(valid_mv) >= max(3, int(len(frame) * 0.5))
    if mv_available:
        small_ratio = float((valid_mv < SMALL_CAP).mean())
        zt_mv_median = float(valid_mv.median())
    else:
        small_ratio = float((frame["amount"] < 5e8).mean())
        zt_mv_median = None
    tech = frame["industry"].map(lambda value: str(value)[:3] in TECH_INDUSTRIES)
    return {
        "total_zt": int(len(frame)),
        "small_ratio": round(small_ratio, 4),
        "zt_mv_median": None if zt_mv_median is None else round(zt_mv_median, 2),
        "first_ratio": round(float((frame["boards"] == 1).mean()), 4),
        "tech_breadth": round(float(tech.mean()), 4),
        "max_board": int(frame["boards"].max()),
        "mv_available": mv_available,
    }


def _index_frame(db, date: str, days: int = 30) -> pd.DataFrame:
    codes = (BASE_INDEX, *GROWTH_INDEXES)
    placeholders = ",".join("?" for _ in codes)
    try:
        frame = db.query(
            f"SELECT date, code, close FROM index_bars WHERE code IN ({placeholders}) "
            "AND date <= ? ORDER BY date",
            (*codes, str(date)[:10]),
        )
    except Exception:  # noqa: BLE001 - 空库降级
        return pd.DataFrame()
    if frame is None or frame.empty:
        return pd.DataFrame()
    frame = frame.copy()
    frame["close"] = pd.to_numeric(frame["close"], errors="coerce")
    frame = frame.dropna(subset=["close"])
    pivot = frame.pivot(index="date", columns="code", values="close").sort_index()
    return pivot.tail(int(days))


def _growth_excess_series(pivot: pd.DataFrame, periods: int = 5) -> pd.Series:
    if pivot.empty or BASE_INDEX not in pivot.columns:
        return pd.Series(dtype="float64")
    base = pivot[BASE_INDEX].pct_change(periods)
    growth = {}
    for code in GROWTH_INDEXES:
        if code in pivot.columns:
            growth[code] = pivot[code].pct_change(periods)
    if not growth:
        return pd.Series(dtype="float64")
    strongest = pd.concat(growth.values(), axis=1).max(axis=1)
    return (strongest - base) * 100.0


def _small_ratio_history(db, date: str, days: int = 20) -> pd.DataFrame:
    if not date:  # 首次启动自检尚未生成市场情绪数据
        return pd.DataFrame()
    start = (date_type.fromisoformat(str(date)[:10]) - timedelta(days=45)).isoformat()
    try:
        frame = db.query(
            "SELECT f.date, f.amount, f.boards, "
            "COALESCE(r.float_market_cap, 0) AS float_market_cap "
            "FROM stock_daily_features f "
            "LEFT JOIN stock_limit_reason r ON f.date = r.date AND f.code = r.code "
            "WHERE f.date BETWEEN ? AND ? AND f.is_zt",
            (start, str(date)[:10]),
        )
    except Exception:  # noqa: BLE001 - 旧库缺表时退回成交额代理
        try:
            frame = db.query(
                "SELECT date, amount, boards, 0 AS float_market_cap "
                "FROM stock_daily_features WHERE date BETWEEN ? AND ? AND is_zt",
                (start, str(date)[:10]),
            )
        except Exception:  # noqa: BLE001 - 空库
            return pd.DataFrame()
    if frame is None or frame.empty:
        return pd.DataFrame()
    frame = frame.copy()
    frame["amount"] = pd.to_numeric(frame["amount"], errors="coerce").fillna(0.0)
    frame["float_market_cap"] = pd.to_numeric(frame["float_market_cap"], errors="coerce").fillna(0.0)
    rows = []
    for day, group in frame.groupby("date"):
        mv = group["float_market_cap"]
        valid = mv[mv > 0]
        if len(valid) >= max(3, int(len(group) * 0.5)):
            ratio = float((valid < SMALL_CAP).mean())
        else:
            ratio = float((group["amount"] < 5e8).mean())
        rows.append({"date": str(day)[:10], "small_ratio": ratio})
    out = pd.DataFrame(rows).sort_values("date")
    return out.tail(int(days))


def _playbook(style: str) -> str:
    if style == "科技主升":
        return "科技板块内部核心做趋势波段；分歧低吸、回踩不破，量能跌破 2 万亿降级。"
    if style == "微盘抱团":
        return "小主线首板/二板快进快出；周期偏短、严格止盈，不追高位加速。"
    return "降低仓位，等待小主线雷达出现批量首板，或量能重新放大。"


def classify_style(
    *,
    amount: float,
    amount_pct: float,
    zt_mv_median: float | None,
    small_ratio: float,
    first_ratio: float,
    growth_excess: float | None,
    growth_excess_1d: float | None,
    tech_breadth: float,
    max_board: int,
    data_complete: bool,
    data_note: str = "",
) -> dict:
    volume_ok = bool(amount and amount >= AMOUNT_THRESHOLD)
    growth = float(growth_excess) if growth_excess is not None else 0.0
    growth_1d = float(growth_excess_1d) if growth_excess_1d is not None else 0.0

    tech_score = 0.0
    if volume_ok:
        tech_score += 30.0
    if growth > 0:
        tech_score += 25.0 * min(1.0, growth / 5.0)
    if growth_1d > 0:
        tech_score += 15.0 * min(1.0, growth_1d / 3.0)
    if zt_mv_median is not None and zt_mv_median >= 8e9:
        tech_score += 20.0
    elif zt_mv_median is None and small_ratio < 0.5:
        tech_score += 12.0
    if tech_breadth >= 0.25:
        tech_score += 15.0 * min(1.0, tech_breadth / 0.4)

    micro_score = 0.0
    if small_ratio >= 0.55:
        micro_score += 30.0
    if not volume_ok:
        micro_score += 20.0
    if first_ratio >= 0.6:
        micro_score += 20.0
    if growth <= 0:
        micro_score += 20.0
    if growth_1d <= 0:
        micro_score += 10.0
    if max_board <= 4:
        micro_score += 10.0

    tech_score = min(100.0, tech_score)
    micro_score = min(100.0, micro_score)
    margin = tech_score - micro_score
    if tech_score >= 60 and margin >= 10 and volume_ok:
        style = "科技主升"
    elif micro_score >= 60 and margin <= -10:
        style = "微盘抱团"
    else:
        style = "混沌"

    if abs(margin) >= 25 and data_complete:
        confidence = "high"
    elif abs(margin) >= 12:
        confidence = "medium"
    else:
        confidence = "low"

    evidence = [
        {"label": "两市成交额", "value": round(amount / 1e12, 2) if amount else 0.0, "unit": "万亿", "ok": volume_ok},
        {"label": "成交额分位", "value": round(amount_pct * 100, 1), "unit": "%", "ok": amount_pct >= 0.75},
        {"label": "涨停中位流通市值", "value": None if zt_mv_median is None else round(zt_mv_median / 1e8, 1), "unit": "亿", "ok": bool(zt_mv_median and zt_mv_median >= 8e9)},
        {"label": "小票涨停占比", "value": round(small_ratio * 100, 1), "unit": "%", "ok": small_ratio >= 0.55},
        {"label": "首板占比", "value": round(first_ratio * 100, 1), "unit": "%", "ok": first_ratio >= 0.6},
        {"label": "双创相对上证超额", "value": None if growth_excess is None else round(growth, 2), "unit": "%", "ok": growth > 0},
        {"label": "双创单日超额", "value": None if growth_excess_1d is None else round(growth_1d, 2), "unit": "%", "ok": growth_1d > 0},
        {"label": "科技行业涨停占比", "value": round(tech_breadth * 100, 1), "unit": "%", "ok": tech_breadth >= 0.25},
    ]
    return {
        "style": style,
        "confidence": confidence,
        "volume_ok": volume_ok,
        "amount": round(amount, 2) if amount else 0.0,
        "amount_pct": round(amount_pct, 4),
        "amount_threshold": AMOUNT_THRESHOLD,
        "small_cap_ratio": round(small_ratio, 4),
        "zt_mv_median": zt_mv_median,
        "first_ratio": round(first_ratio, 4),
        "growth_excess": None if growth_excess is None else round(growth, 4),
        "tech_breadth": round(tech_breadth, 4),
        "max_board": int(max_board),
        "tech_score": round(tech_score, 1),
        "micro_score": round(micro_score, 1),
        "margin": round(margin, 1),
        "evidence": evidence,
        "playbook": _playbook(style),
        "data_note": data_note,
    }


def compute_style(db, date: str) -> dict:
    """计算某日风格；单块失败时返回混沌并带中文说明。"""
    target = str(date)[:10]
    notes: list[str] = []
    amount, amount_pct = _amount_stats(db, target)
    frame = _zt_frame(db, target)
    metrics = _zt_metrics(frame)
    if frame.empty:
        notes.append("当日无涨停数据")
    if not metrics["mv_available"] and not frame.empty:
        notes.append("流通市值数据不足，小票强度用成交额代理")

    pivot = _index_frame(db, target, days=30)
    growth_series = _growth_excess_series(pivot, 5) if not pivot.empty else pd.Series(dtype="float64")
    growth_1d_series = _growth_excess_series(pivot, 1) if not pivot.empty else pd.Series(dtype="float64")
    growth_excess = None
    growth_excess_1d = None
    if not growth_series.empty:
        value = growth_series.dropna()
        if not value.empty:
            growth_excess = float(value.iloc[-1])
    if not growth_1d_series.empty:
        value = growth_1d_series.dropna()
        if not value.empty:
            growth_excess_1d = float(value.iloc[-1])
    if growth_excess is None:
        notes.append("指数数据不足，无法计算双创超额")

    ratio_history = _small_ratio_history(db, target, days=20)
    small_5 = None
    small_prev5 = None
    correlation = None
    if not ratio_history.empty:
        values = ratio_history["small_ratio"].astype(float).tolist()
        small_5 = float(np.mean(values[-5:])) if values else None
        small_prev5 = float(np.mean(values[-10:-5])) if len(values) >= 10 else None
        if not growth_series.empty:
            merged = ratio_history.set_index("date").join(
                growth_series.rename("growth_excess"), how="inner"
            ).dropna()
            if len(merged) >= 5 and merged["small_ratio"].std() > 0 and merged["growth_excess"].std() > 0:
                correlation = float(merged["small_ratio"].corr(merged["growth_excess"]))

    current_ratio = metrics["small_ratio"]
    small_chg = None if small_5 is None else round(current_ratio - small_5, 4)
    if growth_excess is not None and growth_excess > 0 and current_ratio < 0.5:
        bias = "科技占优"
    elif growth_excess is not None and growth_excess <= 0 and current_ratio >= 0.5:
        bias = "情绪占优"
    else:
        bias = "混合"
    seesaw_note = "日频相关性弱，仅作辅助"
    if correlation is not None and abs(correlation) >= 0.3:
        seesaw_note = "近期呈中等相关，仍仅作辅助"

    data_complete = bool(
        not frame.empty
        and amount > 0
        and growth_excess is not None
        and metrics["total_zt"] > 0
    )
    result = classify_style(
        amount=amount,
        amount_pct=amount_pct,
        zt_mv_median=metrics["zt_mv_median"],
        small_ratio=metrics["small_ratio"],
        first_ratio=metrics["first_ratio"],
        growth_excess=growth_excess,
        growth_excess_1d=growth_excess_1d,
        tech_breadth=metrics["tech_breadth"],
        max_board=metrics["max_board"],
        data_complete=data_complete,
        data_note="；".join(notes),
    )
    result.update({
        "date": target,
        "available": bool(metrics["total_zt"] > 0),
        "total_zt": metrics["total_zt"],
        "growth_excess_1d": None if growth_excess_1d is None else round(growth_excess_1d, 4),
        "seesaw": {
            "bias": bias,
            "growth_excess": None if growth_excess is None else round(growth_excess, 2),
            "small_ratio_5d": None if small_5 is None else round(small_5, 4),
            "small_ratio_chg": small_chg,
            "correlation": None if correlation is None else round(correlation, 3),
            "note": seesaw_note,
        },
    })
    return result
