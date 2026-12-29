"""回测结果落库与导出。"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import pandas as pd

RUN_COLS = [
    "run_id", "created_at", "start_date", "end_date", "capital", "adaptive",
    "params_json", "status", "metrics_json", "param_versions_json", "strategy_profile",
    "strategy_version",
]
TRADE_COLS = [
    "run_id", "seq", "code", "name", "strategy", "stage", "buy_date", "sell_date",
    "buy_price", "sell_price", "shares", "ret", "hold_days", "auction_quality",
    "param_version", "risk_amount", "reason", "theme_tier", "role", "theme_confidence",
    "setup", "setup_family", "mainline_locked", "identities", "dragon_state", "exit_hint",
    "buy_reason", "fills_json",
]
EQUITY_COLS = ["run_id", "date", "equity", "cash", "market_value", "gross_exposure", "drawdown"]


def save_report(result: dict, reports_dir: str | Path) -> dict[str, str]:
    path = Path(reports_dir)
    path.mkdir(parents=True, exist_ok=True)
    run_id = str(result["run_id"])
    json_path = path / f"{run_id}.json"
    trades_path = path / f"{run_id}_trades.csv"
    payload = {
        "run_id": run_id,
        "start": result.get("start"),
        "end": result.get("end"),
        "capital": result.get("capital"),
        "adaptive": result.get("adaptive"),
        "param_version": result.get("param_version"),
        "metrics": result.get("metrics", {}),
    }
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    trades = pd.DataFrame(result.get("trades", []))
    trades.to_csv(trades_path, index=False, encoding="utf-8-sig")
    return {"json": str(json_path), "trades": str(trades_path)}


def persist_run(db, cfg: dict, result: dict) -> None:
    run_id = str(result["run_id"])
    now = dt.datetime.now().isoformat(timespec="seconds")
    run_row = {
        "run_id": run_id,
        "created_at": now,
        "start_date": result.get("start"),
        "end_date": result.get("end"),
        "capital": float(result.get("capital", 0)),
        "adaptive": bool(result.get("adaptive", False)),
        "params_json": json.dumps(cfg.get("strategies", {}), ensure_ascii=False),
        "status": "done",
        "metrics_json": json.dumps(result.get("metrics", {}), ensure_ascii=False, default=str),
        "param_versions_json": json.dumps(
            result.get("param_versions") or {"default": result.get("param_version", "default")},
            ensure_ascii=False,
        ),
        "strategy_profile": result.get("strategy_profile") or "",
        "strategy_version": result.get("strategy_version") or "",
    }
    db.execute("DELETE FROM backtest_trades WHERE run_id = ?", (run_id,))
    db.execute("DELETE FROM backtest_equity WHERE run_id = ?", (run_id,))
    db.upsert("backtest_runs", pd.DataFrame([run_row]), RUN_COLS)

    trades = result.get("trades", [])
    if trades:
        rows = []
        for i, t in enumerate(trades, start=1):
            rows.append({
                "run_id": run_id,
                "seq": i,
                "code": t.get("code"),
                "name": t.get("name"),
                "strategy": t.get("strategy"),
                "stage": t.get("stage"),
                "buy_date": t.get("buy_date"),
                "sell_date": t.get("sell_date"),
                "buy_price": t.get("buy_price"),
                "sell_price": t.get("sell_price"),
                "shares": int(t.get("shares", 0)),
                "ret": float(t.get("ret", 0)),
                "hold_days": int(t.get("hold_days", 0)),
                "auction_quality": t.get("auction_quality"),
                "param_version": t.get("param_version"),
                "risk_amount": float(t.get("risk_amount", 0)),
                "reason": t.get("reason"),
                "theme_tier": t.get("theme_tier"),
                "role": t.get("role"),
                "theme_confidence": t.get("theme_confidence"),
                "setup": t.get("setup"),
                "setup_family": t.get("setup_family"),
                "mainline_locked": bool(t.get("mainline_locked", False)),
                "identities": t.get("identities"),
                "dragon_state": t.get("dragon_state"),
                "exit_hint": t.get("exit_hint"),
                "buy_reason": t.get("buy_reason") or "",
                "fills_json": json.dumps(t.get("fills") or [], ensure_ascii=False, default=str),
            })
        db.upsert("backtest_trades", pd.DataFrame(rows), TRADE_COLS)

    equity = result.get("equity")
    if equity is not None and not equity.empty:
        frame = equity.copy()
        frame.insert(0, "run_id", run_id)
        db.upsert("backtest_equity", frame, EQUITY_COLS)

    reports_dir = cfg.get("app", {}).get("reports_dir", "data/reports")
    save_report(result, reports_dir)
