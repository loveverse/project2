"""竞价抓取与归档：候选竞价路径 → auction_snapshots / auction_daily → 最终清单。"""

from __future__ import annotations

from typing import Any, Callable

import pandas as pd

from qd.logging import get_logger
from qd.predict.auction_adjust import build_decisions
from qd.providers.auction import auction_path, summarize
from qd.utils.calendar import now_cn
from qd.utils.symbols import normalize_code

log = get_logger("sync.auction_capture")

SNAPSHOT_COLS = ["date", "ts", "code", "price", "volume", "amount", "source"]
DAILY_COLS = [
    "date", "code", "auction_price", "auction_pct", "auction_amount",
    "prev_amount_ratio", "path_slope", "path_drawdown", "theme_strength", "quality",
]


def _prev_date(db, date: str) -> str:
    df = db.query(
        "SELECT date FROM trade_calendar WHERE date < ? ORDER BY date DESC LIMIT 1", (str(date)[:10],)
    )
    return "" if df.empty else str(df.iloc[0]["date"])


def latest_signals_date(db, date: str) -> str:
    df = db.query(
        "SELECT date FROM signals WHERE date <= ? ORDER BY date DESC LIMIT 1", (str(date)[:10],)
    )
    return "" if df.empty else str(df.iloc[0]["date"])


def _prev_bar(db, prev_date: str, code: str) -> dict:
    if prev_date:
        df = db.query(
            "SELECT close, amount FROM stock_daily_features WHERE date = ? AND code = ?",
            (prev_date, code),
        )
        if not df.empty:
            return {"close": float(df.iloc[0]["close"] or 0.0), "amount": float(df.iloc[0]["amount"] or 0.0)}
    df = db.query(
        "SELECT close, amount FROM daily_bars WHERE date <= ? AND code = ? ORDER BY date DESC LIMIT 1",
        (prev_date or "2999-12-31", code),
    )
    if df.empty:
        return {"close": 0.0, "amount": 0.0}
    return {"close": float(df.iloc[0]["close"] or 0.0), "amount": float(df.iloc[0]["amount"] or 0.0)}


def _theme_strength(db, plan_date: str, theme: str) -> float | None:
    if not plan_date or not theme:
        return None
    df = db.query(
        "SELECT assist_score FROM theme_daily WHERE date = ? AND theme = ?", (plan_date, theme)
    )
    if df.empty:
        return None
    return float(df.iloc[0]["assist_score"] or 0.0)


def candidate_signals(db, plan_date: str, cfg: dict) -> pd.DataFrame:
    if not plan_date:
        return pd.DataFrame()
    return db.query(
        "SELECT date, strategy, code, name, theme, score, priority FROM signals "
        "WHERE date = ? ORDER BY priority, score DESC",
        (plan_date,),
    )


def capture_auction(
    db,
    cfg: dict,
    date: str | None = None,
    plan_date: str | None = None,
    codes: list[str] | None = None,
    provider: Callable[..., pd.DataFrame] | None = None,
    write: bool = True,
) -> dict[str, Any]:
    """抓取候选竞价路径并归档；provider 可注入（测试/付费源）。"""
    date = str(date or now_cn().date().isoformat())[:10]
    plan_date = str(plan_date or latest_signals_date(db, date))[:10]
    fetch = provider or auction_path
    prev_date = _prev_date(db, date)
    signals = candidate_signals(db, plan_date, cfg)
    max_candidates = int((cfg.get("auction", {}) or {}).get("max_candidates", 30))
    if codes is not None:
        code_list = [normalize_code(c) for c in codes if normalize_code(c)]
    else:
        code_list = []
        raw_codes = signals["code"].astype(str).tolist() if not signals.empty else []
        for code in raw_codes:
            code = normalize_code(code)
            if code and code not in code_list:
                code_list.append(code)
        # 竞价锚只补充行情，不进入信号表，也不挤掉既有候选。
        if prev_date and len(code_list) < max_candidates and "mainline_focus" in cfg.get("strategy_profiles", {}):
            from qd.predict.daily_selection import select_daily_top
            from qd.strategies.profiles import apply_strategy_profile

            try:
                focus = apply_strategy_profile(cfg, "mainline_focus")
                plan = select_daily_top(db, focus, prev_date)
                for item in plan["candidates"]:
                    peer = item["meta"]["opening_anchor"]
                    if peer not in code_list:
                        code_list.append(peer)
            except Exception:
                log.exception("跳过独立竞价锚，仍抓取原候选 %s", prev_date)
        code_list = code_list[:max_candidates]

    theme_of = {}
    if not signals.empty:
        theme_of = {normalize_code(str(r["code"])): str(r.get("theme") or "") for _, r in signals.iterrows()}
    snapshot_rows: list[dict] = []
    daily_rows: list[dict] = []
    captured: list[str] = []
    for code in code_list:
        try:
            path = fetch(code, "09:15:00", "09:26:00")
        except Exception as exc:  # noqa: BLE001 - 单只失败不阻塞其余候选
            log.warning("竞价抓取失败 %s: %s", code, exc)
            continue
        if path is None or path.empty:
            continue
        bar = _prev_bar(db, prev_date, code)
        summary = summarize(path, bar["close"], bar["amount"])
        if not summary:
            continue
        for _, row in path.iterrows():
            snapshot_rows.append({
                "date": date,
                "ts": str(row["ts"]),
                "code": code,
                "price": float(row["price"]),
                "volume": float(row.get("volume") or 0.0),
                "amount": float(row.get("amount") or 0.0),
                "source": "akshare",
            })
        daily_rows.append({
            "date": date,
            "code": code,
            "auction_price": summary["auction_price"],
            "auction_pct": summary["auction_pct"],
            "auction_amount": summary["auction_amount"],
            "prev_amount_ratio": summary["prev_amount_ratio"],
            "path_slope": summary["path_slope"],
            "path_drawdown": summary["path_drawdown"],
            "theme_strength": _theme_strength(db, plan_date, theme_of.get(code, "")),
            "quality": "real",
        })
        captured.append(code)

    if daily_rows:
        # 同题材实时强度：用同题材候选竞价涨幅均值补强，避免只看 T 日助攻分
        by_theme: dict[str, list[float]] = {}
        for item in daily_rows:
            theme = theme_of.get(str(item["code"]), "")
            if theme:
                by_theme.setdefault(theme, []).append(float(item.get("auction_pct") or 0.0))
        for item in daily_rows:
            theme = theme_of.get(str(item["code"]), "")
            gaps = by_theme.get(theme) or []
            if not gaps:
                continue
            live = max(0.0, min(100.0, 50.0 + sum(gaps) / len(gaps) * 5.0))
            base = item.get("theme_strength")
            item["theme_strength"] = round(
                live if base is None else 0.6 * float(base) + 0.4 * live, 2
            )

    if write and snapshot_rows:
        for code in captured:
            db.execute("DELETE FROM auction_snapshots WHERE date = ? AND code = ?", (date, code))
        db.insert("auction_snapshots", pd.DataFrame(snapshot_rows), SNAPSHOT_COLS)
    if write and daily_rows:
        db.upsert("auction_daily", pd.DataFrame(daily_rows), DAILY_COLS)
        if any(code in theme_of for code in captured):
            db.execute(
                "UPDATE signals SET auction_state = 'pending' WHERE date = ?", (plan_date,)
            )

    return {
        "date": date,
        "plan_date": plan_date,
        "prev_date": prev_date,
        "requested": len(code_list),
        "captured": len(captured),
        "codes": captured,
        "summaries": daily_rows,
    }


def finalize_auction(
    db,
    cfg: dict,
    date: str | None = None,
    plan_date: str | None = None,
    provider: Callable[..., pd.DataFrame] | None = None,
    write: bool = True,
) -> dict[str, Any]:
    """9:26 抓取最终竞价价与量能，并生成 direct_buy/wait/cancel 清单。"""
    capture = capture_auction(db, cfg, date, plan_date, provider=provider, write=write)
    decisions = build_decisions(
        db, cfg, capture["date"], plan_date=capture["plan_date"], write=write
    )
    return {"capture": capture, "decisions": decisions}
