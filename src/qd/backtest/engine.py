"""日频事件驱动回测：T 收盘生成计划 → T+1 开盘成交，T+1 制度与涨跌停约束。"""

from __future__ import annotations

import datetime as dt
from dataclasses import asdict
from typing import Any

import pandas as pd

from qd.backtest import broker
from qd.backtest.book import Book, Position
from qd.backtest.data import MarketData
from qd.backtest.metrics import compute_metrics
from qd.learn.params import apply_params, params_from_config
from qd.predict.auction_adjust import decide_action, proxy_decision
from qd.predict.forecast import compute_forecast, save_forecast
from qd.risk.budget import evaluate_brakes, pause_days_for, risk_multiplier
from qd.risk.exits import evaluate_exit, update_trailing
from qd.risk.sizing import liquidity_cap, single_cap, size_shares, stage_budget, theme_budget
from qd.strategies.base import FORBIDDEN_STAGES
from qd.strategies.registry import collect
from qd.utils.symbols import limit_percent


def _new_run_id() -> str:
    return "bt_" + dt.datetime.now().strftime("%Y%m%d_%H%M%S")


def _consecutive_losses(trades) -> int:
    n = 0
    for t in reversed(trades):
        if t.ret < 0:
            n += 1
        else:
            break
    return n


def _force_stage_exit(book: Book, bars: dict[str, dict], date: str, idx: int, stage: str, cfg: dict) -> None:
    """阶段转退潮/冰点时，次日开盘减仓或清仓。"""
    for pos in list(book.positions.values()):
        if pos.buy_date >= date:
            continue
        bar = bars.get(pos.code)
        if bar is None or not broker.can_sell(bar):
            continue
        if stage == "退潮":
            shares = pos.shares
            reason = "阶段转退潮清仓"
        else:
            shares = (pos.shares // 2 // 100) * 100
            reason = "阶段转冰点减半"
        if shares < 100:
            continue
        price = broker.sell_price(float(bar["open"]), cfg)
        book.sell(pos, shares, price, reason, date, idx, cfg)


def _run_exits(book: Book, bars: dict[str, dict], date: str, idx: int, cfg: dict) -> None:
    for pos in list(book.positions.values()):
        if pos.buy_date >= date:
            continue
        bar = bars.get(pos.code)
        if bar is None or not broker.can_sell(bar):
            continue
        decision = evaluate_exit(pos, bar, idx - pos.buy_idx, cfg)
        if decision.shares <= 0:
            continue
        price = broker.sell_price(decision.price, cfg)
        book.sell(pos, decision.shares, price, decision.reason, date, idx, cfg)
        if decision.mark_tp1:
            pos.tp1_done = True


def _entry_mode_of(cand: dict) -> str:
    """回测候选未带 entry_mode 时按开盘买入处理；有计划字段则沿用计划口径。"""
    return str(cand.get("entry_mode") or "open")


def _auction_entry(
    md: MarketData, cfg: dict, date: str, code: str, bar: dict, stage_allowed: bool,
    entry_mode: str = "auction",
) -> dict:
    """回测买入前的竞价过滤：archive_first 优先真实归档，否则开盘价代理。"""
    mode = str((cfg.get("backtest", {}) or {}).get("auction_mode", "archive_first"))
    if mode == "none":
        return {"action": "direct_buy", "quality": "none", "price": broker.buy_price(bar, cfg), "reason": "关闭竞价"}

    row = md.auction(date, code)
    preclose = float(bar.get("preclose") or 0)
    if mode == "archive_first" and row is not None and str(row.get("quality") or "") == "real":
        metrics = {
            key: row.get(key)
            for key in ("auction_price", "auction_pct", "prev_amount_ratio", "path_slope", "path_drawdown")
        }
        decision = decide_action(
            metrics, cfg, code,
            stage_allowed=stage_allowed,
            theme_strength=row.get("theme_strength"),
            entry_mode=entry_mode,
        )
        price = float(row.get("auction_price") or 0)
        if decision.get("action") == "direct_buy" and price > 0:
            if entry_mode == "open":
                price = float(bar.get("open") or 0)
            return {
                "action": "direct_buy",
                "quality": "real",
                "price": price * (1 + broker.slippage(cfg)),
                "reason": decision.get("reason", ""),
            }
        return {**decision, "quality": "real", "price": 0.0}

    decision = proxy_decision(
        float(bar.get("open") or 0), preclose, cfg, code,
        stage_allowed=stage_allowed,
        is_st=bool(bar.get("is_st")),
        entry_mode=entry_mode,
    )
    return {
        **decision,
        "quality": "proxy",
        "price": broker.buy_price(bar, cfg) if decision.get("action") == "direct_buy" else 0.0,
    }


def _execute_buys(
    book: Book,
    md: MarketData,
    cfg: dict,
    date: str,
    prev_date: str,
    idx: int,
    pending: list[dict],
    stage_prev: str,
    brake,
    consecutive_losses: int,
    param_version: str = "default",
) -> None:
    if not pending:
        return
    risk_cfg = cfg.get("risk", {}) or {}
    max_positions = int(risk_cfg.get("max_positions", 4))
    max_per_theme = int(cfg.get("backtest", {}).get("max_per_theme", 2))
    selected = sorted(pending, key=lambda c: (c.get("priority", 99), -float(c.get("score", 0))))
    for cand in selected:
        if len(book.positions) >= max_positions:
            break
        code = str(cand["code"])
        if code in book.positions:
            continue
        if float(cand.get("score", 0)) < brake.score_min:
            continue
        meta = cand.get("meta") or {}
        if meta.get("executable") is False:
            continue
        if float(cand.get("position_hint") or 0.0) <= 0.0:
            continue
        theme = str(cand.get("theme") or "")
        theme_count = sum(1 for p in book.positions.values() if p.theme == theme)
        if theme_count >= max_per_theme:
            continue

        bar = md.bar(date, code)
        if bar is None or not broker.can_buy(bar):
            continue
        entry = _auction_entry(
            md, cfg, date, code, bar,
            stage_allowed=stage_prev not in FORBIDDEN_STAGES,
            entry_mode=_entry_mode_of(cand),
        )
        if entry.get("action") != "direct_buy":
            continue
        price = float(entry.get("price") or 0)
        stop = float(cand.get("stop_price") or 0)
        if price <= 0 or stop <= 0 or stop >= price:
            continue
        # 次日被证伪的小止损：按成交价收紧止损；仓位仍按原计划止损计算，避免放大仓位
        size_stop = stop
        entry_stop_pct = float(risk_cfg.get("entry_stop", 0.0) or 0.0)
        if 0 < entry_stop_pct < 1:
            stop = max(stop, price * (1 - entry_stop_pct))

        equity = book.equity()
        gross = book.market_value()
        stage_cap = float(risk_cfg.get("stage_position_cap", {}).get(stage_prev, 0.20))
        budget = stage_budget(equity, gross, stage_cap, brake.exposure_mult)
        if budget <= 0:
            continue
        single = single_cap(equity, float(risk_cfg.get("max_single_position", 0.30)))
        theme_cap_value = theme_budget(equity, book.theme_value(theme), float(risk_cfg.get("max_theme_exposure", 0.50)))
        liq = liquidity_cap(
            md.avg_amount(code, prev_date, 20),
            float(risk_cfg.get("liquidity_ratio", 0.05)),
        )
        stress_loss = limit_percent(code, bool(bar.get("is_st"))) + float(
            risk_cfg.get("stress_gap", 0.05)
        )
        shares, risk_amt = size_shares(
            equity=equity,
            cash=book.cash,
            price=price,
            stop=size_stop,
            stage_budget=budget,
            single_cap=single,
            theme_budget=theme_cap_value,
            liquidity_cap=liq,
            risk_per_trade=float(risk_cfg.get("risk_per_trade", 0.02)),
            risk_mult=risk_multiplier(consecutive_losses, risk_cfg),
            stress_loss=stress_loss,
            max_risk_per_trade=float(risk_cfg.get("max_risk_per_trade", 0.03)),
        )
        while shares >= 100 and price * shares + broker.buy_fees(price * shares, cfg) > book.cash:
            shares -= 100
        size_mult = max(0.0, min(1.0, float(meta.get("size_mult") or 1.0)))
        if size_mult < 1.0:
            shares = int(shares * size_mult) // 100 * 100
        if shares < 100:
            continue

        tp1_pct = 0.08 if cand.get("strategy") == "second_wave" else float(
            risk_cfg.get("exits", {}).get("take_profit_1", 0.06)
        )
        pos = Position(
            code=code,
            name=str(cand.get("name") or ""),
            strategy=str(cand.get("strategy") or ""),
            stage=str(cand.get("stage") or stage_prev),
            theme=theme,
            shares=shares,
            orig_shares=shares,
            buy_date=date,
            buy_idx=idx,
            cost_price=price,
            buy_cost=price * shares,
            stop_price=stop,
            tp1_price=price * (1 + tp1_pct),
            target_price=float(cand.get("target_price") or price * 1.10),
            max_hold=int(cand.get("max_hold") or 5),
            risk_amount=risk_amt,
            last_price=price,
            param_version=param_version,
            auction_quality=str(entry.get("quality") or "proxy"),
        )
        if not book.buy(pos, price, cfg):
            book.positions.pop(code, None)


def _is_calibration_day(date: str, cfg: dict) -> bool:
    """默认每周五（weekday=4）收盘后校准。"""
    weekday = int((((cfg.get("learn") or {}).get("calibration") or {}).get("weekday", 4)))
    try:
        return dt.date.fromisoformat(str(date)[:10]).weekday() == weekday
    except ValueError:
        return False


def _run_calibration(db, cfg, date, params, closed, calibrate_fn=None) -> dict:
    """自适应回测内的校准：只传 ≤date 的已平仓成交，persist=False 不改线上参数。"""
    trades = [asdict(t) for t in closed if str(t.sell_date)[:10] <= str(date)[:10]]
    try:
        if calibrate_fn is None:
            from qd.learn.calibrate import calibrate as calibrate_fn
        return calibrate_fn(
            db, cfg, as_of=date, mode="weekly", base_params=params,
            trades=trades, persist=False,
        )
    except Exception:  # noqa: BLE001 - 单次校准失败不阻塞回测
        return {"applied": False, "reason": "校准异常"}


def run_backtest(
    db,
    cfg: dict[str, Any],
    start: str | None = None,
    end: str | None = None,
    write: bool = True,
    run_id: str | None = None,
    adaptive: bool | None = None,
    calibrate_fn=None,
) -> dict[str, Any]:
    """执行回测；adaptive=True 时按周五收盘滚动校准（walk-forward）。

    calibrate_fn 仅供测试注入，签名与 qd.learn.calibrate.calibrate 一致。
    """
    bt_cfg = cfg.get("backtest", {}) or {}
    start = str(start or bt_cfg.get("start", "2023-01-01"))[:10]
    end = str(end or bt_cfg.get("end", "2999-12-31"))[:10]
    if end == "latest":
        end = "2999-12-31"
    run_id = run_id or _new_run_id()
    capital = float(bt_cfg.get("capital", 100000))
    risk_cfg = cfg.get("risk", {}) or {}
    adaptive_mode = bool(bt_cfg.get("adaptive", False)) if adaptive is None else bool(adaptive)

    params = params_from_config(cfg)
    cfg_current = apply_params(cfg, params) if adaptive_mode else cfg
    param_version = "default"
    param_versions: dict[str, str] = {"default": "配置基线"}
    param_changes: list[dict[str, Any]] = []

    md = MarketData.load(db, start, end)
    if not md.dates:
        raise ValueError(f"{start}~{end} 没有可回测的交易日，请先 build-features")
    book = Book(cash=capital)
    pending: list[dict] = []
    prev_stage = "混沌"
    pause_until = -1
    last_pause_losses = 0
    prev_daily_ret = 0.0
    market_hist = pd.DataFrame(list(md.market.values())).sort_values("date").reset_index(drop=True)

    for idx, date in enumerate(md.dates):
        bars = md.bars_by_date.get(date, {})
        stage_prev = prev_stage
        _force_stage_exit(book, bars, date, idx, stage_prev, cfg_current)
        _run_exits(book, bars, date, idx, cfg_current)

        brake = evaluate_brakes(book.drawdown(), risk_cfg)
        consecutive = _consecutive_losses(book.closed)
        can_open = (
            stage_prev not in FORBIDDEN_STAGES
            and not brake.pause_new
            and not brake.reduce_only
            and prev_daily_ret > -float(risk_cfg.get("daily_loss_halt", 0.04))
            and idx > pause_until
        )
        if can_open:
            prev_date = md.dates[idx - 1] if idx > 0 else date
            _execute_buys(
                book, md, cfg_current, date, prev_date, idx, pending,
                stage_prev, brake, consecutive, param_version,
            )

        for pos in book.positions.values():
            bar = bars.get(pos.code)
            if bar is not None and float(bar.get("close") or 0) > 0:
                pos.last_price = float(bar["close"])
                update_trailing(pos, pos.last_price, cfg)

        equity = book.equity()
        prev_equity = book.equity_rows[-1]["equity"] if book.equity_rows else capital
        daily_ret = equity / prev_equity - 1 if prev_equity > 0 else 0.0
        book.peak_equity = max(book.peak_equity, equity)
        drawdown = max(0.0, 1 - equity / book.peak_equity) if book.peak_equity > 0 else 0.0
        book.equity_rows.append(
            {
                "date": date,
                "equity": round(equity, 2),
                "cash": round(book.cash, 2),
                "market_value": round(book.market_value(), 2),
                "gross_exposure": round(book.market_value() / equity, 4) if equity > 0 else 0.0,
                "drawdown": round(drawdown, 4),
                "daily_ret": round(daily_ret, 6),
            }
        )

        consecutive = _consecutive_losses(book.closed)
        pause_days = pause_days_for(consecutive, risk_cfg)
        if pause_days and consecutive > last_pause_losses:
            pause_until = idx + pause_days
            last_pause_losses = consecutive
        elif consecutive == 0:
            last_pause_losses = 0
        prev_daily_ret = daily_ret

        market_row = md.market.get(date, {})
        stage_now = str(market_row.get("stage") or "混沌")
        if stage_now in FORBIDDEN_STAGES:
            pending = []
        else:
            ctx = md.context(date, cfg_current)
            pending = [c.to_dict() for c in collect(ctx, cfg_current)]
        if write:
            try:
                save_forecast(
                    db,
                    compute_forecast(
                        market_hist,
                        date,
                        min_samples=int(cfg.get("holdout", {}).get("forecast_min_samples", 20)),
                    ),
                )
            except Exception:  # noqa: BLE001 - 预测失败不阻塞回测
                pass
        if adaptive_mode and _is_calibration_day(date, cfg):
            outcome = _run_calibration(
                db, cfg, date, params, book.closed, calibrate_fn,
            )
            if outcome.get("applied"):
                params = outcome.get("params") or params
                cfg_current = apply_params(cfg, params)
                param_version = str(outcome.get("version") or param_version)
                param_versions[param_version] = str(outcome.get("reason") or "自适应校准")
                param_changes.append(
                    {
                        "date": date,
                        "version": param_version,
                        "changes": outcome.get("changes") or [],
                        "shadow_passed": bool((outcome.get("shadow") or {}).get("passed")),
                    }
                )
        prev_stage = stage_now

    # 期末按最后收盘价平仓，保证交易明细完整
    last_date = md.dates[-1]
    last_bars = md.bars_by_date.get(last_date, {})
    for pos in list(book.positions.values()):
        bar = last_bars.get(pos.code)
        price = float(bar["close"]) if bar is not None else pos.last_price
        book.sell(pos, pos.shares, price, "回测结束平仓", last_date, len(md.dates), cfg_current)

    equity_df = pd.DataFrame(book.equity_rows)
    trades = [asdict(t) for t in book.closed]
    metrics = compute_metrics(equity_df, trades, md.index, capital, start, last_date)
    result = {
        "run_id": run_id,
        "start": start,
        "end": last_date,
        "capital": capital,
        "metrics": metrics,
        "trades": trades,
        "equity": equity_df,
        "param_version": param_version,
        "param_versions": param_versions,
        "param_changes": param_changes,
        "adaptive": adaptive_mode,
    }
    if write:
        from qd.backtest.report import persist_run

        persist_run(db, cfg, result)
    return result
