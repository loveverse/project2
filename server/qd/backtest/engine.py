"""日频事件驱动回测：T 收盘生成计划 → T+1 开盘成交，T+1 制度与涨跌停约束。"""

from __future__ import annotations

import datetime as dt
import json
import math
from collections import Counter
from dataclasses import asdict
from typing import Any

import pandas as pd

from qd.strategies.profiles import FOCUS_PROFILES, LEADER_PROFILES, RELAY_PROFILES

from qd.backtest import broker
from qd.backtest.book import Book, Position
from qd.backtest.data import MarketData
from qd.backtest.metrics import (
    attach_ended_check,
    attach_regulated_check,
    compute_dragon_premium,
    compute_metrics,
)
from qd.features.theme_taxonomy import taxonomy_version
from qd.learn.params import apply_params, params_from_config
from qd.predict.auction_adjust import decide_action, proxy_decision
from qd.predict.daily_selection import select_daily_top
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
    if stage not in FORBIDDEN_STAGES:
        return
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


def _frame_cell(frame, code: str, column: str) -> float | None:
    if frame is None or frame.empty or column not in frame.columns:
        return None
    sub = frame[frame["code"].astype(str) == str(code)]
    if sub.empty:
        return None
    try:
        value = float(sub[column].iloc[0])
    except (TypeError, ValueError):
        return None
    return value if value == value else None


def _enrich_exit_bar(md: MarketData, date: str, pos: Position, raw: dict | None) -> dict:
    """补齐卖出规则需要的均线、量能、异动空间与题材终结标记。"""
    bar = dict(raw or {})
    hist = md.history_by_code.get(str(pos.code))
    if hist is not None and not hist.empty and {"date", "close"}.issubset(hist.columns):
        window = hist[hist["date"] <= date]
        if not window.empty:
            closes = pd.to_numeric(window["close"], errors="coerce").dropna()
            if len(closes) >= 5:
                bar["ma5"] = float(closes.tail(5).mean())
            if len(closes) >= 10:
                bar["ma10"] = float(closes.tail(10).mean())
        prior = hist[hist["date"] < date]
        if "amount" in prior.columns:
            amounts = pd.to_numeric(prior["amount"], errors="coerce").dropna()
            if not amounts.empty:
                bar["avg_amount_5"] = float(amounts.tail(5).mean())
                bar["max_amount_20"] = float(amounts.tail(20).max())
    headroom = _frame_cell(md.features_by_date.get(date), pos.code, "anomaly_headroom")
    if headroom is None:
        headroom = _frame_cell(md.lifecycle_by_date.get(date), pos.code, "anomaly_headroom")
    bar["headroom"] = headroom
    bar["theme_ended"] = md.theme_ended(pos.theme, date)
    # 卖在一致：取当日市场阶段、龙头生命周期与题材状态
    bar["market_stage"] = str((md.market.get(date) or {}).get("stage") or "")
    life = md.lifecycle_by_date.get(date)
    if life is not None and not life.empty and "code" in life.columns:
        hit = life[life["code"].astype(str) == str(pos.code)]
        if not hit.empty and pos.theme and "theme_name" in hit.columns:
            matched = hit[hit["theme_name"].astype(str) == str(pos.theme)]
            if not matched.empty:
                hit = matched
        if not hit.empty:
            bar["lifecycle_state"] = str(hit.iloc[0].get("state") or "")
    themes = md.themes_by_date.get(date)
    if themes is not None and not themes.empty and "theme" in themes.columns:
        hit = themes[themes["theme"].astype(str) == str(pos.theme)]
        if not hit.empty:
            bar["theme_state"] = str(hit.iloc[0].get("theme_state") or "")
    return bar


def _run_exits(book: Book, md: MarketData, bars: dict[str, dict], date: str, idx: int, cfg: dict) -> None:
    for pos in list(book.positions.values()):
        if pos.buy_date >= date:
            continue
        rich = _enrich_exit_bar(md, date, pos, bars.get(pos.code))
        if not broker.can_sell(rich):
            continue
        decision = evaluate_exit(pos, rich, idx - pos.buy_idx, cfg)
        if decision.shares <= 0:
            continue
        price = broker.sell_price(decision.price, cfg)
        book.sell(pos, decision.shares, price, decision.reason, date, idx, cfg)
        if decision.mark_tp1:
            pos.tp1_done = True
        if decision.mark_volume_half:
            pos.volume_half_done = True
            low = float(rich.get("low") or 0)
            if low > 0:  # 剩余仓位止损上移至爆量日最低价
                pos.stop_price = max(pos.stop_price, low)
        if decision.mark_broken_half:
            pos.broken_half_done = True
        if decision.mark_accel_half:
            pos.accel_half_done = True


def _entry_mode_of(cand: dict) -> str:
    """回测候选未带 entry_mode 时按开盘买入处理；有计划字段则沿用计划口径。"""
    return str(cand.get("entry_mode") or "open")


def _buy_reason_of(cand: dict) -> str:
    """拼装入场原因：评分/等级、候选入选依据与买点说明，供成交明细展示。"""
    parts: list[str] = []
    score = cand.get("score")
    grade = str(cand.get("grade") or "").strip()
    if score is not None:
        try:
            parts.append(f"评分 {float(score):.0f}" + (f"（{grade}）" if grade else ""))
        except (TypeError, ValueError):
            pass
    reasons = cand.get("reasons")
    if isinstance(reasons, (list, tuple)):
        parts.extend(str(item).strip() for item in reasons if str(item).strip())
    elif reasons:
        text = str(reasons).strip()
        if text:
            parts.append(text)
    condition = str(cand.get("buy_condition") or "").strip()
    if condition:
        parts.append(f"买点：{condition}")
    return "；".join(parts)


_META_FIELDS = ("theme_tier", "quadrant", "lifecycle_state", "role", "theme_id", "theme_confidence")


def _fill_candidate_meta(cands, ctx) -> None:
    """候选 meta 缺失时按候选题材补齐，便于沉淀主线命中与生命周期归因。"""
    for cand in cands:
        meta = cand.meta
        theme = str(cand.theme or "")
        if not meta.get("theme_tier") and theme:
            meta["theme_tier"] = ctx.theme_tier(theme)
        if not meta.get("theme_confidence") and theme:
            mainline_row = ctx._theme_hit(ctx.mainline, theme)
            v2_row = ctx.theme_v2_row(theme)
            meta["theme_confidence"] = str(
                mainline_row.get("confidence") or v2_row.get("confidence") or ""
            ).strip()
        if not meta.get("quadrant") and theme:
            meta["quadrant"] = ctx.quadrant(cand.code, theme)
        if not meta.get("lifecycle_state") and theme:
            meta["lifecycle_state"] = ctx.lifecycle_state(cand.code, theme)
        if not meta.get("role") and theme:
            meta["role"] = ctx.role_of(cand.code, theme)
        row = ctx.row(cand.code)
        if row is None:
            continue
        for key in ("theme_id", "role"):
            if meta.get(key):
                continue
            value = row.get(key) if key in row.index else ""
            meta[key] = "" if value is None or pd.isna(value) else str(value).strip()


def _fill_identity_meta(cands, ctx) -> None:
    """用 T 日上下文补齐镜头/定位/总龙状态/离场提示，供成交明细归因。"""
    for cand in cands:
        meta = cand.meta
        theme = str(cand.theme or "")
        if not meta.get("setup"):
            meta["setup"] = str(cand.setup or "")
        if not meta.get("identities"):
            meta["identities"] = json.dumps(
                list(cand.identity_labels or []), ensure_ascii=False
            )
        if not meta.get("dragon_state"):
            state = ""
            if theme:
                state = str(ctx.identity_row(cand.code, theme).get("leader_state") or "").strip()
            meta["dragon_state"] = state
        if not meta.get("exit_hint") and theme:
            meta["exit_hint"] = ctx.exit_hint(theme)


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


_SETUP_FAMILY_BY_SETUP = {
    "龙头二波·分歧回流": "龙头二波",
    "龙头让位二波": "龙头二波",
    "二波真龙": "龙头二波",
    "绕异动二波": "龙头二波",
    "首板打板": "首板打板",
    "低位1进2": "一进二",
}


def _setup_family_of(cand: dict, meta: dict, setup: str) -> str:
    """镜头族归因：优先候选/meta，缺失时按子镜头映射兜底。"""
    family = str(cand.get("setup_family") or meta.get("setup_family") or "").strip()
    return family or _SETUP_FAMILY_BY_SETUP.get(str(setup or "").strip(), "")


def _limit_seal_entry(bar: dict, cfg: dict) -> dict:
    """日线近似打板：一字板买不到；盘中触及涨停按涨停价成交。

    收盘是否封住只用于归因，不参与是否成交：真实盘中封板时无法预知尾盘。
    """
    preclose = float(bar.get("preclose") or 0)
    open_ = float(bar.get("open") or 0)
    high = float(bar.get("high") or 0)
    close = float(bar.get("close") or 0)
    if not all(math.isfinite(p) and p > 0 for p in (preclose, open_, high)):
        return {"action": "skip", "quality": "limit", "reason": "无有效报价", "price": 0.0}
    up, _ = broker.limit_prices_of(bar)
    if up <= 0:
        return {"action": "skip", "quality": "limit", "reason": "无法计算涨停价", "price": 0.0}
    if open_ >= up * 0.995:
        return {"action": "skip", "quality": "limit", "reason": "一字板排队买不到", "price": 0.0}
    if high < up - 0.005:
        return {"action": "skip", "quality": "limit", "reason": "全日未触及涨停", "price": 0.0}
    sealed = close >= up - 0.005
    return {
        "action": "direct_buy",
        "quality": "limit",
        "price": up,
        "reason": "封板成交（收盘封住）" if sealed else "封板成交（尾盘炸板）",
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
    record=None,
) -> None:
    if not pending:
        return
    risk_cfg = cfg.get("risk", {}) or {}
    max_positions = int(risk_cfg.get("max_positions", 4))
    max_per_theme = int(cfg.get("backtest", {}).get("max_per_theme", 2))
    selected = sorted(pending, key=lambda c: (c.get("priority", 99), -float(c.get("score", 0))))

    def outcome(cand, reason):
        if record is not None:
            record(cand, reason)

    filled = False
    for cand in selected:
        if filled and cfg.get("strategy_profile") in FOCUS_PROFILES:
            outcome(cand, "同主线前序已成交")
            continue
        if len(book.positions) >= max_positions:
            outcome(cand, "持仓已满")
            continue
        code = str(cand["code"])
        if code in book.positions:
            outcome(cand, "已持有")
            continue
        if float(cand.get("score", 0)) < brake.score_min:
            outcome(cand, "回撤降仓评分不足")
            continue
        meta = cand.get("meta") or {}
        if meta.get("executable") is False:
            outcome(cand, "仅观察")
            continue
        if float(cand.get("position_hint") or 0.0) <= 0.0:
            outcome(cand, "无计划仓位")
            continue
        theme = str(cand.get("theme") or "")
        theme_count = sum(1 for p in book.positions.values() if p.theme == theme)
        if theme_count >= max_per_theme:
            outcome(cand, "同题材仓位已满")
            continue

        bar = md.bar(date, code)
        if bar is None:
            outcome(cand, "无当日报价")
            continue
        # 监管股只锚定、不交易：策略侧已过滤，这里再做 as-of 双保险
        if md.is_trade_forbidden(date, code):
            risks = cand.get("risks")
            if isinstance(risks, list):
                risks.append("监管中仅锚定，不交易")
            outcome(cand, "监管禁买")
            continue
        if cfg.get("strategy_profile") == "mainline_focus":
            peer = meta.get("opening_anchor")
            quote = md.bar(date, peer) if peer and peer != code else None
            opening = float((quote or {}).get("open") or 0)
            base = float((quote or {}).get("preclose") or 0)
            if not all(math.isfinite(x) and x > 0 for x in (opening, base)):
                outcome(cand, "缺少独立锚开盘价")
                continue
            if opening <= base:
                outcome(cand, "同题材锚无开盘溢价")
                continue
        entry_mode = _entry_mode_of(cand)
        if entry_mode == "none":
            outcome(cand, "无可用买点")
            continue
        setup = str(cand.get("setup") or meta.get("setup") or "")
        trigger_low = float(cand.get("trigger_low") or 0.0)
        trigger_high = float(cand.get("trigger_high") or 0.0)
        if entry_mode != "limit_seal":
            preclose = float(bar.get("preclose") or 0)
            open_ = float(bar.get("open") or 0)
            if not math.isfinite(open_) or open_ <= 0:
                outcome(cand, "无有效开盘价")
                continue
            if trigger_low > 0 and trigger_high > 0:
                # 计划与回测共用同一触发区间：低于下沿/高于上沿都不买
                if not (trigger_low - 1e-6 <= open_ <= trigger_high + 1e-6):
                    outcome(cand, "低于触发区间" if open_ < trigger_low else "高于触发区间")
                    continue
            elif setup and preclose > 0 and open_ > 0:
                gap = open_ / preclose - 1
                # 旧候选缺少触发区间时回退原镜头规则
                if setup == "低位1进2" and not (0.02 <= gap <= 0.07):
                    outcome(cand, "不在触发区间")
                    continue
                if setup in ("先于", "绕异动二波") and gap > 0.07:
                    outcome(cand, "高于触发区间")
                    continue
        if entry_mode == "limit_seal":
            # 首板打板只吃 T+1 封首板：板高已是二板及以上则不成交
            if meta.get("first_board_only") and int(bar.get("boards") or 0) > 1:
                outcome(cand, "非首板")
                continue
            entry = _limit_seal_entry(bar, cfg)
        else:
            if not broker.can_buy(bar):
                outcome(cand, "开盘不可成交")
                continue
            auction_cfg = cfg
            if "auction_min" in meta:
                auction_cfg = {**cfg, "auction": {**(cfg.get("auction") or {}), "strong_pct_min": meta["auction_min"]}}
            entry = _auction_entry(
                md, auction_cfg, date, code, bar,
                stage_allowed=stage_prev not in FORBIDDEN_STAGES,
                entry_mode=entry_mode,
            )
        if entry.get("action") != "direct_buy":
            outcome(cand, "竞价未通过")
            continue
        price = float(entry.get("price") or 0)
        if not math.isfinite(price) or price <= 0:
            outcome(cand, "无有效成交价")
            continue
        # 打板按涨停价成交，止损/目标需从成交价重算，不能沿用 T 日收盘价口径
        if entry_mode == "limit_seal":
            stop = price * (1 + float(meta.get("stop_pct") or -0.06))
            target = price * (1 + float(meta.get("target_pct") or 0.10))
        else:
            stop = float(cand.get("stop_price") or 0)
            target = float(cand.get("target_price") or price * 1.10)
        if stop <= 0 or stop >= price:
            outcome(cand, "止损价无效")
            continue
        # 次日被证伪的小止损：按成交价收紧止损；仓位仍按原计划止损计算，避免放大仓位
        size_stop = stop
        entry_stop_pct = float(risk_cfg.get("entry_stop", 0.0) or 0.0)
        if 0 < entry_stop_pct < 1:
            stop = max(stop, price * (1 - entry_stop_pct))

        equity = book.equity()
        gross = book.market_value()
        stage_cap = float(
            cand.get("position_cap")
            or risk_cfg.get("stage_position_cap", {}).get(stage_prev, 0.20)
        )
        budget = stage_budget(equity, gross, stage_cap, brake.exposure_mult)
        if budget <= 0:
            outcome(cand, "总仓位已满")
            continue
        single = single_cap(
            equity,
            float(cand.get("single_cap") or risk_cfg.get("max_single_position", 0.30)),
        )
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
            outcome(cand, "仓位或风险预算不足一手")
            continue

        tp1_pct = 0.08 if cand.get("strategy") == "second_wave" else float(
            risk_cfg.get("exits", {}).get("take_profit_1", 0.06)
        )
        # 持仓标注：优先候选 meta，缺失时用 T 日 features 行补齐
        theme_tier = str(meta.get("theme_tier") or bar.get("theme_tier") or "")
        quadrant = str(meta.get("quadrant") or bar.get("quadrant") or "")
        lifecycle_state = str(meta.get("lifecycle_state") or bar.get("lifecycle_state") or "")
        role = str(meta.get("role") or bar.get("role") or "")
        theme_confidence = str(meta.get("theme_confidence") or "")
        take_profit_mode = str(meta.get("take_profit_mode") or cand.get("take_profit_mode") or "").strip()
        theme_ended = bool(meta.get("theme_ended") or bar.get("theme_ended"))
        setup = str(cand.get("setup") or meta.get("setup") or "").strip()
        setup_family = _setup_family_of(cand, meta, setup)
        mainline_locked = bool(meta.get("mainline_locked") or cand.get("mainline_locked"))
        identities = str(meta.get("identities") or "")
        if isinstance(meta.get("identities"), (list, tuple)):
            identities = json.dumps(list(meta["identities"]), ensure_ascii=False)
        if not identities:
            identities = json.dumps(list(cand.get("identity_labels") or []), ensure_ascii=False)
        dragon_state = str(meta.get("dragon_state") or "").strip()
        exit_hint = str(meta.get("exit_hint") or "")
        buy_reason = _buy_reason_of(cand)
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
            target_price=target,
            max_hold=int(cand.get("max_hold") or 5),
            risk_amount=risk_amt,
            last_price=price,
            param_version=param_version,
            auction_quality=str(entry.get("quality") or "proxy"),
            theme_tier=theme_tier,
            quadrant=quadrant,
            lifecycle_state=lifecycle_state,
            role=role,
            theme_confidence=theme_confidence,
            take_profit_mode=take_profit_mode,
            theme_ended=theme_ended,
            setup=setup,
            setup_family=setup_family,
            mainline_locked=mainline_locked,
            identities=identities,
            dragon_state=dragon_state,
            exit_hint=exit_hint,
            buy_reason=buy_reason,
        )
        if not book.buy(pos, price, cfg):
            book.positions.pop(code, None)
            outcome(cand, "现金不足")
        else:
            filled = True
            outcome(cand, "成交")


def _is_calibration_day(date: str, cfg: dict) -> bool:
    """默认每周五（weekday=4）收盘后校准。"""
    weekday = int((((cfg.get("learn") or {}).get("calibration") or {}).get("weekday", 4)))
    try:
        return dt.date.fromisoformat(str(date)[:10]).weekday() == weekday
    except ValueError:
        return False


def _run_calibration(
    db, cfg, date, params, closed, calibrate_fn=None, shadow_verify: bool = True,
) -> dict:
    """自适应回测内的校准：只传 ≤date 的已平仓成交，persist=False 不改线上参数。"""
    trades = [asdict(t) for t in closed if str(t.sell_date)[:10] <= str(date)[:10]]
    try:
        if calibrate_fn is None:
            from qd.learn.calibrate import calibrate as calibrate_fn
        return calibrate_fn(
            db, cfg, as_of=date, mode="weekly", base_params=params,
            trades=trades, persist=False, shadow_verify=shadow_verify,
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
    md: MarketData | None = None,
    strategy_profile: str | None = None,
    strategy_version: str | None = None,
) -> dict[str, Any]:
    """执行回测；adaptive=True 时按周五收盘滚动校准（walk-forward）。

    calibrate_fn 仅供测试注入，签名与 qd.learn.calibrate.calibrate 一致；
    md 可由调用方预加载复用（影子回测的旧/新参数共用同一份数据）。
    strategy_profile 为空时沿用 cfg 中已应用的策略，不改变既有调用行为。
    strategy_version 指定策略版本时，以该版本参数为基线运行。
    """
    bt_cfg = cfg.get("backtest", {}) or {}
    # 策略档案：先按注册表应用子策略与选股条件，再进行回测专用风险覆盖
    if strategy_profile:
        from qd.strategies.profiles import apply_strategy_profile

        cfg = apply_strategy_profile(cfg, strategy_profile)
    # 回测专用风险覆盖：验收窗口用更小单笔风险，不改动实盘风险参数
    risk_override = bt_cfg.get("risk_override") or {}
    if risk_override:
        cfg = {**cfg, "risk": {**(cfg.get("risk") or {}), **risk_override}}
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
    strategy_version = str(strategy_version or "").strip()
    if strategy_version:
        from qd.learn.versions import load_version_params

        version_params = load_version_params(db, strategy_version)
        if version_params:
            # 指定版本：完整参数作为基线，自适应校准也基于该参数
            params = version_params
            cfg_current = apply_params(cfg, params)
            param_version = strategy_version
            param_versions = {strategy_version: "指定策略版本"}
    param_changes: list[dict[str, Any]] = []
    last_calib_trades = 0

    md = md or MarketData.load(db, start, end, cfg=cfg)
    if not md.dates:
        raise ValueError(f"{start}~{end} 没有可回测的交易日，请先 build-features")
    # 不能把下一个有行情的日期当成下一交易日。
    sessions = {d: i for i, d in enumerate(md.calendar)}
    missing = sorted({d for d in sessions if start <= d <= md.dates[-1]} - set(md.dates))
    book = Book(cash=capital)
    pending: list[dict] = []
    relay = cfg.get("strategy_profile") in RELAY_PROFILES
    backfill_days = 0
    leader_exclusions = Counter()
    signal_context = {}
    activity = dict(holding_days=0, flat_days=0, buy_days=0, sell_days=0, changed_days=0,
                    rotation_days=0, eligible_days=0, active_eligible_days=0)
    focus_days = Counter()
    flat_reasons = Counter()
    no_plan = "首日无前日计划"
    relay_signals = dict.fromkeys(("主线连板", "二波连板", "主线补涨"), 0)
    execution = {family: Counter() for family in relay_signals}

    def record(cand, reason):
        if relay:
            execution[cand["setup_family"]][reason] += 1

    relay_days = {"no_attribution": 0, "no_mainline": 0, "blocked": 0, "with_candidates": 0, "filtered": 0}
    prev_stage = "混沌"
    pause_until = -1
    last_pause_losses = 0
    prev_daily_ret = 0.0
    market_hist = pd.DataFrame(list(md.market.values())).sort_values("date").reset_index(drop=True)

    for idx, date in enumerate(md.dates):
        bars = md.bars_by_date.get(date, {})
        before = {code: p.shares for code, p in book.positions.items()}
        gap = False
        if idx and missing:
            previous = md.dates[idx - 1]
            if sessions.get(date) != sessions.get(previous, -2) + 1:
                gap = True
                for item in pending:
                    record(item, "交易日缺口")
                pending = []
        stage_prev = prev_stage
        _force_stage_exit(book, bars, date, idx, stage_prev, cfg_current)

        brake = evaluate_brakes(book.drawdown(), risk_cfg)
        consecutive = _consecutive_losses(book.closed)
        ds_cfg = (cfg_current.get("strategies", {}) or {}).get("daily_selection", {}) or {}
        allow_weak = bool(ds_cfg.get("allow_weak_trade", True))
        can_open = (
            (allow_weak or stage_prev not in FORBIDDEN_STAGES)
            and not brake.pause_new
            and not brake.reduce_only
            and prev_daily_ret > -float(risk_cfg.get("daily_loss_halt", 0.04))
            and idx > pause_until
        )
        if can_open and idx < len(md.dates) - 1:
            prev_date = md.dates[idx - 1] if idx > 0 else date
            _execute_buys(
                book, md, cfg_current, date, prev_date, idx, pending,
                stage_prev, brake, consecutive, param_version, record=record if relay else None,
            )
        elif relay:
            for item in pending:
                record(item, "期末不再开仓" if idx == len(md.dates) - 1 else "风控暂停")

        # 当天日内卖出的现金和盈亏不能影响当天开盘的下单决策。
        _run_exits(book, md, bars, date, idx, cfg_current)
        for pos in book.positions.values():
            bar = bars.get(pos.code)
            if bar is not None and float(bar.get("close") or 0) > 0:
                pos.last_price = float(bar["close"])
                update_trailing(pos, pos.last_price, cfg)

        # 期末在记净值之前结算可卖持仓，停牌/封跌停保留市值，不计入已平仓。
        if idx == len(md.dates) - 1:
            for pos in list(book.positions.values()):
                bar = bars.get(pos.code)
                if not bar or pos.buy_idx >= idx or not broker.can_sell(bar):
                    continue
                close = float(bar.get("close") or 0)
                _, down = broker.limit_prices_of(bar)
                if close > down + 0.005:
                    price = max(down, broker.sell_price(close, cfg_current))
                    book.sell(pos, pos.shares, price, "回测结束平仓", date, idx, cfg_current)

        if relay:
            # 买卖按真实股数变化计数，部分减仓算变动，单纯净值波动不计。
            after = {code: p.shares for code, p in book.positions.items()}
            bought = {code for code, qty in after.items() if qty > before.get(code, 0)}
            sold = {code for code, qty in before.items() if qty > after.get(code, 0)}
            activity["buy_days"] += bool(bought)
            activity["sell_days"] += bool(sold)
            activity["changed_days"] += bool(bought or sold)
            activity["rotation_days"] += bool(bought and sold)
            activity["holding_days"] += bool(after)
            eligible = 0 < idx < len(md.dates) - 1 and not gap and stage_prev not in FORBIDDEN_STAGES
            activity["eligible_days"] += eligible
            activity["active_eligible_days"] += eligible and bool(bought or sold)
            if not after:
                activity["flat_days"] += 1
                reason = ("当日清仓" if sold else "交易日缺口" if gap else
                          "期末不再开仓" if idx == len(md.dates) - 1 else
                          "情绪或风控暂停" if not can_open else
                          "候选均未成交" if pending else no_plan)
                flat_reasons[reason] += 1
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
        if stage_now in FORBIDDEN_STAGES and not allow_weak and not relay:
            pending = []
        else:
            ctx = md.context(date, cfg_current)
            selection = select_daily_top(db, cfg_current, date, ctx=ctx)
            pending = [dict(item) for item in (selection.get("candidates") or [])]
            if relay:
                cycle = selection["cycle"]
                if "focus" in cycle:
                    focus_days[cycle["focus"]["state"]] += 1
                backfill_days += int(cycle["backfilled"] > 0)
                if pending and idx + 1 < len(md.dates):
                    for item in pending:
                        signal_context[md.dates[idx + 1], item["code"]] = {
                            "relay_phase": cycle["phase"], "relay_mode": cycle["mode"],
                            "relay_rotation": (cycle.get("focus") or cycle.get("rotation", {})).get("state", ""),
                            "relay_anchor": (item.get("anchor") or {}).get("state", ""),
                        }
                if cycle["phase"] in FORBIDDEN_STAGES:
                    stage_now = cycle["phase"]
                key = ("no_attribution" if not cycle["attributed"] else
                       "blocked" if stage_now in FORBIDDEN_STAGES or not cycle["amount"] else
                       "no_mainline" if not cycle["mainlines"] else
                       "with_candidates" if pending else "filtered")
                relay_days[key] += 1
                no_plan = {"no_attribution": "无可用归因", "blocked": "情绪或风控暂停",
                           "no_mainline": "无确认主线", "filtered": "主线内无合格个股"}.get(key, "候选均未成交")
                for item in selection.get("excluded", []):
                    reason = item["reason"]
                    leader_exclusions["昨日高标大幅负反馈" if reason.startswith("昨日高标") else reason] += 1
                for candidate in pending:
                    relay_signals[candidate["setup_family"]] += 1
                    if idx == len(md.dates) - 1:
                        record(candidate, "区间内无下一交易日")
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
            # 没有新成交时只做参数预演，不做两次影子回测；有新成交才开启影子验证
            closed_now = len(
                [t for t in book.closed if str(t.sell_date)[:10] <= str(date)[:10]]
            )
            outcome = _run_calibration(
                db, cfg, date, params, book.closed, calibrate_fn,
                shadow_verify=closed_now > last_calib_trades,
            )
            last_calib_trades = closed_now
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

    last_date = md.dates[-1]
    equity_df = pd.DataFrame(book.equity_rows)
    trades = [{**asdict(t), **signal_context.get((t.buy_date, t.code), {})} for t in book.closed]
    try:
        ended_theme_trades = attach_ended_check(db, trades)
    except Exception:  # noqa: BLE001 - 终结表缺失时按 0 处理
        ended_theme_trades = 0
    try:
        regulated_buy_count = attach_regulated_check(db, trades)
    except Exception:  # noqa: BLE001 - 监管表缺失时按 0 处理
        regulated_buy_count = 0
    metrics = compute_metrics(
        equity_df, trades, md.index, capital, start, last_date,
        ended_theme_trades=ended_theme_trades,
        regulated_buy_count=regulated_buy_count,
    )
    metrics["open_positions"] = len(book.positions)
    metrics["risk_per_trade"] = min(float(risk_cfg.get("risk_per_trade", .02)),
                                    float(risk_cfg.get("max_risk_per_trade", .03)))
    metrics["slippage_bps"] = float(bt_cfg.get("slippage_bps", 10))
    metrics["missing_sessions"] = missing
    if relay:
        metrics["activity"] = {**activity, "flat_reasons": dict(flat_reasons.most_common())}
        metrics["taxonomy_version"] = taxonomy_version()
        if focus_days:
            metrics["focus_days"] = dict(focus_days)
        metrics["relay_days"] = relay_days
        metrics["relay_backfill_days"] = backfill_days
        metrics["relay_signals"] = relay_signals
        metrics["relay_execution"] = {k: dict(v.most_common()) for k, v in execution.items()}
        if cfg.get("strategy_profile") in LEADER_PROFILES:
            metrics["leader_exclusions"] = dict(leader_exclusions.most_common())
    try:
        metrics["dragon_premium"] = compute_dragon_premium(db, start, last_date)
    except Exception:  # noqa: BLE001 - 总龙表缺失时降级为空
        metrics["dragon_premium"] = {}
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
        "strategy_profile": str(cfg.get("strategy_profile") or ""),
        "strategy_label": str(cfg.get("strategy_profile_label") or ""),
        "strategy_version": strategy_version,
        "final_params": params,
    }
    if write:
        from qd.backtest.report import persist_run

        persist_run(db, cfg, result)
    return result
