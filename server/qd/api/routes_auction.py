"""竞价抓取、实时表与最终决策接口（只处理候选池，不扫全市场）。"""

from __future__ import annotations

from fastapi import APIRouter, Query

from qd.api.deps import get_config, get_database, resolve_date
from qd.api.schemas import AuctionCaptureRequest
from qd.api.serializers import loads, records, row_dict
from qd.sync.auction_capture import finalize_auction, latest_signals_date

router = APIRouter(prefix="/api/auction", tags=["auction"])


@router.post("/capture")
def capture(payload: AuctionCaptureRequest) -> dict:
    db = get_database()
    cfg = get_config()
    from qd.sync.auction_capture import capture_auction

    def _run():
        if payload.finalize:
            return finalize_auction(db, cfg, payload.date, payload.plan_date, write=True)
        return capture_auction(
            db, cfg, payload.date, payload.plan_date, codes=payload.codes, write=True
        )

    return _run()


@router.get("/live")
def live(date: str | None = Query(default=None)) -> dict:
    db = get_database()
    target = resolve_date(db, date, table="auction_daily")
    target = target or resolve_date(db, date)
    if not target:
        return {"date": "", "available": False, "rows": [], "summary": {}}
    plan_date = latest_signals_date(db, target)
    auction = db.query("SELECT * FROM auction_daily WHERE date = ? ORDER BY auction_pct DESC", (target,))
    signals = db.query(
        "SELECT code, name, theme, strategy, score, priority, grade FROM signals WHERE date = ?",
        (plan_date,),
    ) if plan_date else None
    sig_map = {}
    if signals is not None and not signals.empty:
        for _, row in signals.iterrows():
            code = str(row["code"])
            existing = sig_map.get(code)
            if existing is None or float(row.get("score") or 0) > float(existing.get("score") or 0):
                sig_map[code] = row_dict(row)
    decisions = db.query("SELECT code, action, reason, score FROM auction_decisions WHERE date = ?", (target,))
    dec_map = {str(r["code"]): row_dict(r) for _, r in decisions.iterrows()} if not decisions.empty else {}
    snap = db.query(
        "SELECT code, COUNT(*) AS ticks, MIN(ts) AS first_ts, MAX(ts) AS last_ts, MAX(amount) AS amount "
        "FROM auction_snapshots WHERE date = ? GROUP BY code",
        (target,),
    )
    tick_map = {str(r["code"]): row_dict(r) for _, r in snap.iterrows()} if not snap.empty else {}

    rows = []
    for row in records(auction):
        code = str(row["code"])
        sig = sig_map.get(code, {})
        dec = dec_map.get(code, {})
        row.update(
            {
                "name": sig.get("name", ""),
                "theme": sig.get("theme", ""),
                "strategy": sig.get("strategy", ""),
                "plan_score": sig.get("score"),
                "plan_grade": sig.get("grade"),
                "action": dec.get("action") or "wait",
                "reason": dec.get("reason") or "",
                "downgraded": "；" in str(dec.get("reason") or ""),
                "ticks": int((tick_map.get(code) or {}).get("ticks") or 0),
                "first_ts": (tick_map.get(code) or {}).get("first_ts"),
                "last_ts": (tick_map.get(code) or {}).get("last_ts"),
            }
        )
        rows.append(row)

    summary = {
        "direct_buy": sum(1 for r in rows if r["action"] == "direct_buy"),
        "wait": sum(1 for r in rows if r["action"] == "wait"),
        "cancel": sum(1 for r in rows if r["action"] == "cancel"),
        "real": sum(1 for r in rows if r.get("quality") == "real"),
    }
    return {
        "date": target,
        "plan_date": plan_date,
        "available": bool(rows),
        "capture_times": (get_config().get("auction", {}) or {}).get("capture_times", []),
        "rows": rows,
        "summary": summary,
    }


@router.get("/decisions")
def decisions(date: str | None = Query(default=None), plan_date: str | None = Query(default=None)) -> dict:
    db = get_database()
    target = resolve_date(db, date, table="auction_decisions") or resolve_date(db, date)
    if not target:
        return {"date": "", "available": False, "decisions": [], "summary": {}}
    plan = plan_date or latest_signals_date(db, target)
    stored = db.query("SELECT * FROM auction_decisions WHERE date = ? ORDER BY score DESC", (target,))
    if stored.empty and plan:
        from qd.predict.auction_adjust import build_decisions

        computed = build_decisions(db, get_config(), target, plan_date=plan, write=False)
        return {"available": bool(computed.get("decisions")), **computed}
    signals = db.query(
        "SELECT code, name, theme, strategy, grade, buy_condition, ref_price, stop_price, target_price "
        "FROM signals WHERE date = ?",
        (plan,),
    ) if plan else None
    sig_map = {}
    if signals is not None and not signals.empty:
        for _, row in signals.iterrows():
            code = str(row["code"])
            if code not in sig_map:
                sig_map[code] = row_dict(row)
    rows = []
    for row in records(stored):
        code = str(row["code"])
        row["fallback"] = loads(row.pop("fallback_json", None), []) or []
        row.update(sig_map.get(code, {}))
        rows.append(row)
    market = db.query("SELECT stage FROM market_daily WHERE date = ?", (plan,)) if plan else None
    stage = "" if market is None or market.empty else str(market.iloc[0]["stage"])
    return {
        "date": target,
        "plan_date": plan,
        "available": bool(rows),
        "stage": stage,
        "stage_allowed": stage not in ("冰点", "退潮"),
        "summary": {
            "direct_buy": sum(1 for r in rows if r.get("action") == "direct_buy"),
            "wait": sum(1 for r in rows if r.get("action") == "wait"),
            "cancel": sum(1 for r in rows if r.get("action") == "cancel"),
        },
        "decisions": rows,
    }
