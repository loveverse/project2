"""计划与回测共用的选股规则：事件加分、买点、触发区间、竞价视图。"""

from __future__ import annotations

import datetime as dt
from typing import Any

import pandas as pd

from qd.store.db import Database
from qd.strategies.base import grade_of
from qd.utils.symbols import normalize_code

AUCTION_SCORE_MIN = 70.0


def board_trigger_cap(limit: float, is_st: bool) -> float:
    """触发价允许的最高涨幅：10% 板 7%、20% 板 12%、30% 板 18%、ST 5%。"""
    if is_st:
        return 0.05
    if limit >= 0.30:
        return 0.18
    if limit >= 0.20:
        return 0.12
    return 0.07


def trigger_range(
    ref_price: float, setup: str, limit: float, is_st: bool = False
) -> tuple[float, float]:
    """按 T 日收盘价给出 T+1 可买区间：1进2 高开 2%~7%，其余 -1%~板块触发上限。"""
    ref = float(ref_price or 0.0)
    if ref <= 0:
        return 0.0, 0.0
    limit_up = ref * (1 + limit)
    if setup == "低位1进2":
        low = round(ref * 1.02, 2)
        high = round(min(ref * 1.07, limit_up * 0.99), 2)
    elif setup == "分歧低吸":
        # 分歧日次日低吸：允许小幅低开，但不追高
        low = round(ref * 0.98, 2)
        high = round(min(ref * 1.05, limit_up * 0.99), 2)
    elif any(token in setup for token in ("分歧", "回流", "二波")):
        # 龙头二波/回流镜头：次日低吸，-2%~+3%，不追分歧后的高开一致
        low = round(ref * 0.98, 2)
        high = round(min(ref * 1.03, limit_up * 0.99), 2)
    else:
        cap = board_trigger_cap(limit, is_st)
        low = round(ref * 0.99, 2)
        high = round(min(ref * (1 + cap), limit_up * 0.99), 2)
    return low, high


def pick_entry_mode(
    grade: str, score: float, executable: bool, preferred: str = ""
) -> str:
    """竞价/开盘/打板三选一；打板标记优先保留，不可执行统一 none。"""
    preferred = str(preferred or "").strip()
    if preferred == "limit_seal":
        return "limit_seal" if executable and grade != "观察" else "none"
    if not executable or grade == "观察":
        return "none"
    if grade == "核心" or float(score or 0.0) >= AUCTION_SCORE_MIN:
        return "auction"
    return "open"


def event_bonus_map(db: Database, date: str, codes: list[str]) -> dict[str, int]:
    """读取当日涨停原因的事件催化加分；缺表/缺列时返回空映射。"""
    if not codes:
        return {}
    unique = sorted({normalize_code(str(code)) for code in codes if str(code or "").strip()})
    if not unique:
        return {}
    placeholders = ",".join("?" for _ in unique)
    try:
        df = db.query(
            "SELECT code, event_bonus FROM stock_limit_reason "
            f"WHERE date = ? AND code IN ({placeholders})",
            [str(date)[:10], *unique],
        )
    except Exception:  # noqa: BLE001 - 旧库无 event_bonus 列时降级为 0 加分
        return {}
    if df is None or df.empty:
        return {}
    result: dict[str, int] = {}
    for _, row in df.iterrows():
        value = row.get("event_bonus")
        try:
            bonus = int(float(value)) if value is not None and not pd.isna(value) else 0
        except (TypeError, ValueError):
            bonus = 0
        result[normalize_code(str(row["code"]))] = bonus
    return result


def apply_event_bonus(candidates: list[dict[str, Any]], bonuses: dict[str, int]) -> None:
    """把事件催化加分合并进候选分：封顶 100，同步重算分档与理由。"""
    for cand in candidates:
        code = normalize_code(str(cand.get("code") or ""))
        bonus = int(bonuses.get(code, 0) or 0)
        if bonus <= 0:
            continue
        cand["score"] = round(min(100.0, float(cand.get("score") or 0.0) + bonus), 2)
        cand["grade"] = grade_of(float(cand["score"]))
        cand["reasons"] = [
            *list(cand.get("reasons") or []),
            f"事件催化 +{bonus}（事件题材成簇，按阶段加分封顶 10）",
        ]
        meta = cand.get("meta")
        if not isinstance(meta, dict):
            meta = {}
        meta["event_bonus"] = bonus
        cand["meta"] = meta


def next_trade_date(db: Database, date: str) -> str:
    """计划日 T 的下一个交易日（竞价日）。"""
    try:
        df = db.query(
            "SELECT date FROM trade_calendar WHERE date > ? ORDER BY date LIMIT 1",
            (str(date)[:10],),
        )
        if not df.empty and df.iloc[0]["date"] is not None:
            return str(df.iloc[0]["date"])[:10]
    except Exception:  # noqa: BLE001 - 缺日历回退工作日
        pass
    try:
        day = dt.date.fromisoformat(str(date)[:10]) + dt.timedelta(days=1)
        while day.weekday() >= 5:
            day += dt.timedelta(days=1)
        return day.isoformat()
    except ValueError:
        return ""


def _num(value: Any) -> float | None:
    try:
        if value is None or pd.isna(value):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def auction_view(db: Database, plan_date: str) -> dict[str, Any]:
    """读取计划日 T 对应的 T+1 竞价动作与指标；无数据时动作统一 pending。"""
    auction_date = next_trade_date(db, plan_date)
    result: dict[str, Any] = {
        "auction_date": auction_date,
        "available": False,
        "summary": {"direct_buy": 0, "wait": 0, "cancel": 0, "pending": 0},
        "by_code": {},
    }
    if not auction_date:
        return result
    try:
        daily = db.query(
            "SELECT code, auction_price, auction_pct, prev_amount_ratio, path_slope, "
            "path_drawdown, theme_strength, quality FROM auction_daily WHERE date = ?",
            (auction_date,),
        )
    except Exception:  # noqa: BLE001
        daily = pd.DataFrame()
    try:
        decisions = db.query(
            "SELECT code, action, reason, score FROM auction_decisions WHERE date = ?",
            (auction_date,),
        )
    except Exception:  # noqa: BLE001
        decisions = pd.DataFrame()
    by_code: dict[str, dict[str, Any]] = {}
    if daily is not None and not daily.empty:
        for row in daily.to_dict("records"):
            code = normalize_code(str(row.get("code") or ""))
            if not code:
                continue
            by_code[code] = {
                "auction_price": _num(row.get("auction_price")),
                "auction_pct": _num(row.get("auction_pct")),
                "prev_amount_ratio": _num(row.get("prev_amount_ratio")),
                "path_slope": _num(row.get("path_slope")),
                "path_drawdown": _num(row.get("path_drawdown")),
                "theme_strength": _num(row.get("theme_strength")),
                "auction_quality": str(row.get("quality") or ""),
            }
    if decisions is not None and not decisions.empty:
        for row in decisions.to_dict("records"):
            code = normalize_code(str(row.get("code") or ""))
            if not code:
                continue
            item = by_code.setdefault(code, {})
            item.update({
                "auction_action": str(row.get("action") or "pending"),
                "auction_reason": str(row.get("reason") or ""),
                "auction_score": _num(row.get("score")),
            })
    for item in by_code.values():
        item.setdefault("auction_action", "pending")
        item.setdefault("auction_reason", "竞价未定稿")
    summary = {"direct_buy": 0, "wait": 0, "cancel": 0, "pending": 0}
    for item in by_code.values():
        action = str(item.get("auction_action") or "pending")
        summary[action] = summary.get(action, 0) + 1
    result.update(available=bool(by_code), by_code=by_code, summary=summary)
    return result
