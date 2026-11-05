"""回测绩效指标。"""

from __future__ import annotations

import numpy as np
import pandas as pd


def _max_consecutive_losses(trades: list[dict]) -> int:
    best = cur = 0
    for t in trades:
        if t.get("ret", 0) < 0:
            cur += 1
            best = max(best, cur)
        else:
            cur = 0
    return best


def _quality_stats(trades: list[dict]) -> dict:
    """按竞价质量（real/proxy/none）分组统计，避免把代理口径当真实竞价。"""
    groups: dict[str, list[dict]] = {}
    for t in trades:
        groups.setdefault(str(t.get("auction_quality") or "none"), []).append(t)
    out = {}
    for quality, rows in groups.items():
        rets = [float(t.get("ret", 0)) for t in rows]
        out[quality] = {
            "trades": len(rows),
            "win_rate": round(sum(1 for r in rets if r > 0) / len(rets), 4) if rets else 0.0,
            "expectancy": round(float(np.mean(rets)), 4) if rets else 0.0,
        }
    return out


def _group_stats(trades: list[dict], key: str, with_expectancy: bool = True) -> dict:
    groups: dict[str, list[dict]] = {}
    for t in trades:
        groups.setdefault(str(t.get(key) or ""), []).append(t)
    avg_key = "expectancy" if with_expectancy else "avg_return"
    out = {}
    for label, rows in groups.items():
        rets = [float(t.get("ret", 0)) for t in rows]
        out[label] = {
            "trades": len(rows),
            "win_rate": round(sum(1 for r in rets if r > 0) / len(rets), 4) if rets else 0.0,
            avg_key: round(float(np.mean(rets)), 4) if rets else 0.0,
        }
    return out


def compute_metrics(
    equity: pd.DataFrame,
    trades: list[dict],
    index_bars: pd.DataFrame | None = None,
    capital: float = 100000.0,
    start: str = "",
    end: str = "",
) -> dict:
    if equity is None or equity.empty:
        return {
            "days": 0,
            "total_return": 0.0,
            "max_drawdown": 0.0,
            "mainline_hit_rate": 0.0,
            "mainline_core_trades": 0,
            "confidence_split": {},
            "theme_tier_distribution": {},
            "one_day_trades": 0,
            "one_day_misjudgment_rate": 0.0,
            "lifecycle_attribution": {},
        }
    df = equity.copy().reset_index(drop=True)
    eq = df["equity"].astype(float)
    rets = eq.pct_change().fillna(0.0)
    days = len(df)
    total = float(eq.iloc[-1] / capital - 1) if capital > 0 else 0.0
    ann = float((1 + total) ** (252 / days) - 1) if days > 0 and total > -1 else 0.0
    vol = float(rets.std(ddof=0) * np.sqrt(252)) if days > 1 else 0.0
    sharpe = float(rets.mean() / rets.std(ddof=0) * np.sqrt(252)) if days > 1 and rets.std(ddof=0) > 0 else 0.0
    mdd = float(df["drawdown"].max()) if "drawdown" in df.columns else 0.0
    calmar = float(ann / abs(mdd)) if mdd > 0 else 0.0
    exposure = float(df["gross_exposure"].mean()) if "gross_exposure" in df.columns else 0.0

    wins = [float(t.get("ret", 0)) for t in trades if float(t.get("ret", 0)) > 0]
    losses = [float(t.get("ret", 0)) for t in trades if float(t.get("ret", 0)) <= 0]
    win_rate = len(wins) / len(trades) if trades else 0.0
    profit_factor = (sum(wins) / abs(sum(losses))) if losses and sum(losses) != 0 else (float("inf") if wins else 0.0)
    expectancy = float(np.mean([float(t.get("ret", 0)) for t in trades])) if trades else 0.0
    avg_hold = float(np.mean([int(t.get("hold_days", 0)) for t in trades])) if trades else 0.0
    max_single_loss = float(min([float(t.get("ret", 0)) for t in trades], default=0.0))
    max_consec = _max_consecutive_losses(trades)

    # 主线命中率：核心票（前排/先锋/真中军）落在真主线的占比；无角色字段时退回全样本
    core_roles = ("前排/空间龙", "情绪先锋", "中军/容量核心")
    core_trades = [t for t in trades if str(t.get("role") or "") in core_roles]
    if core_trades:
        mainline_hit_rate = (
            sum(1 for t in core_trades if str(t.get("theme_tier") or "") == "主线")
            / len(core_trades)
        )
    else:
        mainline_hit_rate = (
            sum(1 for t in trades if str(t.get("theme_tier") or "") == "主线") / len(trades)
            if trades else 0.0
        )
    confidence_split = _group_stats(trades, "theme_confidence") if any(
        t.get("theme_confidence") for t in trades
    ) else {}
    one_day = [t for t in trades if str(t.get("theme_tier") or "") == "一日游"]
    one_day_loss = sum(1 for t in one_day if float(t.get("ret", 0)) < 0)
    one_day_misjudgment_rate = (
        one_day_loss / len(one_day) if one_day else 0.0
    )

    monthly = {}
    if "date" in df.columns and len(df):
        by_month = df.groupby(df["date"].astype(str).str[:7])["equity"]
        monthly = {m: round(float(g.iloc[-1] / g.iloc[0] - 1), 4) for m, g in by_month if len(g) > 1}

    bench_total = 0.0
    if index_bars is not None and not index_bars.empty and "pct_chg" in index_bars.columns:
        idx = index_bars.copy()
        idx["date"] = idx["date"].astype(str).str[:10]
        idx = idx[(idx["date"] >= str(start)[:10]) & (idx["date"] <= str(end)[:10])]
        if not idx.empty:
            bench_total = float((1 + idx["pct_chg"].astype(float) / 100).prod() - 1)

    return {
        "start": start,
        "end": end,
        "days": days,
        "total_return": round(total, 4),
        "annual_return": round(ann, 4),
        "annual_vol": round(vol, 4),
        "sharpe": round(sharpe, 3),
        "max_drawdown": round(mdd, 4),
        "calmar": round(calmar, 3),
        "avg_exposure": round(exposure, 4),
        "trades": len(trades),
        "win_rate": round(win_rate, 4),
        "profit_factor": round(profit_factor, 3) if profit_factor != float("inf") else 999.0,
        "expectancy": round(expectancy, 4),
        "avg_hold_days": round(avg_hold, 2),
        "max_single_loss": round(max_single_loss, 4),
        "max_consecutive_losses": max_consec,
        "benchmark_return": round(bench_total, 4),
        "excess_return": round(total - bench_total, 4),
        "monthly_returns": monthly,
        "auction_quality": _quality_stats(trades),
        "mainline_hit_rate": round(mainline_hit_rate, 4),
        "mainline_core_trades": len(core_trades),
        "confidence_split": confidence_split,
        "theme_tier_distribution": _group_stats(trades, "theme_tier", with_expectancy=False),
        "one_day_trades": len(one_day),
        "one_day_misjudgment_rate": round(one_day_misjudgment_rate, 4),
        "lifecycle_attribution": _group_stats(trades, "lifecycle_state"),
        "target_mdd_ok": mdd <= 0.25,
    }
