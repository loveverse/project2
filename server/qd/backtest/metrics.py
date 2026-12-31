"""回测绩效指标。"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd

SETUP_ORDER = (
    "龙头让位二波",
    "二波真龙",
    "龙头二波·分歧回流",
    "分歧低吸",
    "启动最强",
    "先于",
    "绕异动二波",
    "低位1进2",
    "波段二波",
    "高低切",
    "未标注",
)
# 回测归因只保留三类镜头族，子镜头明细另由 setup_split 输出
SETUP_FAMILY_ORDER = ("龙头二波", "首板打板", "一进二", "主线连板", "二波连板", "主线补涨")
SETUP_FAMILY_BY_SETUP = {
    "龙头二波·分歧回流": "龙头二波",
    "龙头让位二波": "龙头二波",
    "二波真龙": "龙头二波",
    "绕异动二波": "龙头二波",
    "首板打板": "首板打板",
    "低位1进2": "一进二",
}
DRAGON_IDENTITY = "总龙"
DRAGON_STATES = ("候选", "确认", "公认总龙", "锚定/监管")

# 分层统计优先级：一只交易命中多个标签时取第一个分组；板块龙归入题材龙
IDENTITY_GROUPS = (
    ("总龙", (DRAGON_IDENTITY,)),
    ("题材龙", ("题材龙", "板块龙")),
    ("情绪龙", ("情绪龙",)),
    ("趋势龙", ("趋势龙",)),
    ("补涨龙", ("补涨龙",)),
    ("套利", ("高波动套利", "套利")),
)
IDENTITY_OTHER = "其他"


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


def _signal_groups(trades: list[dict], key: str) -> dict:
    groups = {}
    for trade in trades:
        if trade.get(key):
            groups.setdefault(trade[key], []).append(trade)
    return {name: _full_stats(rows) for name, rows in groups.items()}


def _full_stats(trades: list[dict]) -> dict:
    rets = [float(t.get("ret", 0)) for t in trades]
    holds = [float(t.get("hold_days", 0)) for t in trades]
    return {
        "trades": len(trades),
        "win_rate": round(sum(1 for r in rets if r > 0) / len(rets), 4) if rets else 0.0,
        "expectancy": round(float(np.mean(rets)), 4) if rets else 0.0,
        "avg_return": round(float(np.mean(rets)), 4) if rets else 0.0,
        "avg_hold": round(float(np.mean(holds)), 2) if holds else 0.0,
    }


def _label_of_setup(trade: dict) -> str:
    return str(trade.get("setup") or "").strip() or "未标注"


def _identity_labels(trade: dict) -> list[str]:
    raw = trade.get("identities")
    if isinstance(raw, (list, tuple)):
        return [str(item).strip() for item in raw if str(item).strip()]
    text = str(raw or "").strip()
    if not text:
        return []
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError):
        return [text] if text.startswith(DRAGON_IDENTITY) else []
    if isinstance(parsed, list):
        return [str(item).strip() for item in parsed if str(item).strip()]
    return []


def _setup_split(trades: list[dict]) -> dict:
    groups: dict[str, list[dict]] = {}
    for trade in trades:
        groups.setdefault(_label_of_setup(trade), []).append(trade)
    ordered = [label for label in SETUP_ORDER if label in groups]
    ordered += [label for label in groups if label not in SETUP_ORDER]
    return {label: _full_stats(groups[label]) for label in ordered}


def _setup_family_of(trade: dict) -> str:
    """镜头族：优先成交上的 setup_family，缺失时按子镜头 setup 映射兜底。"""
    family = str(trade.get("setup_family") or "").strip()
    if family:
        return family
    return SETUP_FAMILY_BY_SETUP.get(str(trade.get("setup") or "").strip(), "")


def _setup_family_split(trades: list[dict]) -> dict:
    """按三镜头族统计交易数、胜率、期望与平均持有天数，只输出白名单族。"""
    groups: dict[str, list[dict]] = {}
    for trade in trades:
        family = _setup_family_of(trade)
        if family in SETUP_FAMILY_ORDER:
            groups.setdefault(family, []).append(trade)
    return {family: _full_stats(groups[family]) for family in SETUP_FAMILY_ORDER if family in groups}


def _identity_split(trades: list[dict]) -> dict:
    """按定位优先分组：总龙 > 题材龙/板块龙 > 情绪龙 > 趋势龙 > 补涨龙 > 套利 > 其他。

    有成交时固定输出全部龙头分组，没有成交的层给 0 值，便于验收核对分层是否覆盖。
    """
    if not trades:
        return {}
    groups: dict[str, list[dict]] = {}
    for trade in trades:
        labels = _identity_labels(trade)
        label = IDENTITY_OTHER
        for group, aliases in IDENTITY_GROUPS:
            if any(alias in labels for alias in aliases):
                label = group
                break
        groups.setdefault(label, []).append(trade)
    ordered = [group for group, _ in IDENTITY_GROUPS]
    if IDENTITY_OTHER in groups:
        ordered.append(IDENTITY_OTHER)
    return {label: _full_stats(groups.get(label, [])) for label in ordered}


def _exit_reason_split(trades: list[dict]) -> dict:
    groups: dict[str, list[dict]] = {}
    for trade in trades:
        groups.setdefault(str(trade.get("reason") or ""), []).append(trade)
    return {label: _full_stats(rows) for label, rows in groups.items()}


def attach_ended_check(db, trades: list[dict]) -> int:
    """统计买入日落在 ``end_date < buy_date <= exit_only_until`` 的交易数。

    终结后 10 个交易日内该题材禁止买入，验收要求该值为 0。
    """
    if not trades:
        return 0
    try:
        ends = db.query(
            "SELECT theme_id, theme_name, end_date, exit_only_until FROM theme_end_daily"
        )
    except Exception:  # noqa: BLE001 - 终结表缺失时视为无终结事件
        return 0
    if ends is None or ends.empty:
        return 0
    windows: dict[str, list[tuple[str, str]]] = {}
    for row in ends.to_dict("records"):
        end = str(row.get("end_date") or "")[:10]
        if not end:
            continue
        until = str(row.get("exit_only_until") or "")[:10] or end
        for key in (str(row.get("theme_id") or ""), str(row.get("theme_name") or "")):
            if key:
                windows.setdefault(key, []).append((end, until))
    count = 0
    for trade in trades:
        theme = str(trade.get("theme") or "").strip()
        buy_date = str(trade.get("buy_date") or "")[:10]
        if not theme or not buy_date:
            continue
        if any(end < buy_date <= until for end, until in windows.get(theme, [])):
            count += 1
    return count


def attach_regulated_check(db, trades: list[dict]) -> int:
    """统计买入日 ``trade_forbidden=1`` 的交易数，验收要求为 0；表缺失返回 0。"""
    if not trades:
        return 0
    pairs: set[tuple[str, str]] = set()
    for trade in trades:
        buy_date = str(trade.get("buy_date") or "")[:10]
        code = str(trade.get("code") or "").strip()
        if buy_date and code:
            pairs.add((buy_date, code))
    if not pairs:
        return 0
    dates = sorted({buy_date for buy_date, _ in pairs})
    try:
        rows = db.query(
            "SELECT date, code FROM stock_regulation_daily "
            "WHERE trade_forbidden AND date BETWEEN ? AND ?",
            (dates[0], dates[-1]),
        )
    except Exception:  # noqa: BLE001 - 监管表缺失时视为无监管交易
        return 0
    if rows is None or rows.empty:
        return 0
    forbidden = {
        (str(row.get("date") or "")[:10], str(row.get("code") or "").strip())
        for row in rows.to_dict("records")
    }
    return sum(1 for pair in pairs if pair in forbidden)


def compute_dragon_premium(db, start: str, end: str) -> dict:
    """总龙次日溢价：个股 D+1 涨幅减去同题材 D 日涨停股 D+1 涨幅中位数。"""
    placeholders = ", ".join("?" for _ in DRAGON_STATES)
    try:
        dragons = db.query(
            "SELECT date, theme_id, code FROM theme_dragon_daily "
            f"WHERE dragon_type = '总龙' AND leader_state IN ({placeholders}) "
            "AND date BETWEEN ? AND ?",
            (*DRAGON_STATES, str(start)[:10], str(end)[:10]),
        )
        calendar = db.query(
            "SELECT DISTINCT date FROM trade_calendar WHERE date >= ? ORDER BY date",
            (str(start)[:10],),
        )
    except Exception:  # noqa: BLE001 - 表缺失时降级为空
        return {}
    if dragons is None or dragons.empty or calendar is None or calendar.empty:
        return {}
    dates = [str(value)[:10] for value in calendar["date"].tolist()]
    next_date = {day: dates[i + 1] for i, day in enumerate(dates[:-1])}
    end_day = str(end)[:10]
    end_idx = dates.index(end_day) if end_day in dates else len(dates) - 1
    last_needed = next_date.get(dates[end_idx], "") if end_idx >= 0 else ""
    if not last_needed:
        return {"days": 0, "dragon_premium": 0.0, "hit_rate": 0.0, "samples": 0}

    try:
        features = db.query(
            "SELECT date, code, pct_chg, is_zt FROM stock_daily_features "
            "WHERE date BETWEEN ? AND ?",
            (dates[0], last_needed),
        )
        roles = db.query(
            "SELECT date, theme_id, code FROM theme_role_daily WHERE date BETWEEN ? AND ?",
            (str(start)[:10], str(end)[:10]),
        )
    except Exception:  # noqa: BLE001 - 输入表缺失时降级为空
        return {}
    if features is None or features.empty:
        return {}

    features = features.copy()
    features["date"] = features["date"].astype(str).str[:10]
    features["code"] = features["code"].astype(str).str.zfill(6)
    pct = {
        (row["date"], row["code"]): float(row["pct_chg"])
        for row in features.to_dict("records")
        if row.get("pct_chg") is not None and not pd.isna(row.get("pct_chg"))
    }

    # 同题材 D 日涨停股 → D+1 涨幅中位数
    baseline: dict[tuple[str, str], float] = {}
    if roles is not None and not roles.empty:
        roles = roles.copy()
        roles["date"] = roles["date"].astype(str).str[:10]
        roles["code"] = roles["code"].astype(str).str.zfill(6)
        zt = features[features["is_zt"].fillna(False).astype(bool)][["date", "code"]]
        members = roles.merge(zt, on=["date", "code"], how="inner")
        members = members[members["date"].isin(next_date)]
        for (date, theme_id), group in members.groupby(["date", "theme_id"], sort=False):
            values = [
                pct.get((next_date[date], code))
                for code in group["code"].astype(str).tolist()
            ]
            values = [value for value in values if value is not None]
            if values:
                baseline[(str(date), str(theme_id))] = float(np.median(values))

    diffs: list[float] = []
    days: set[str] = set()
    seen: set[tuple[str, str]] = set()
    for row in dragons.to_dict("records"):
        date = str(row.get("date") or "")[:10]
        code = str(row.get("code") or "").zfill(6)
        theme_id = str(row.get("theme_id") or "")
        if (date, code) in seen or date not in next_date:
            continue
        seen.add((date, code))
        stock = pct.get((next_date[date], code))
        base = baseline.get((date, theme_id))
        if stock is None or base is None:
            continue
        diffs.append(stock - base)
        days.add(date)
    if not diffs:
        return {"days": 0, "dragon_premium": 0.0, "hit_rate": 0.0, "samples": 0}
    array = np.array(diffs, dtype=float)
    return {
        "days": len(days),
        "dragon_premium": round(float(array.mean()), 4),
        "hit_rate": round(float((array > 0).mean()), 4),
        "samples": len(diffs),
    }


def _win_interval(rate: float, n: int) -> list[float] | None:
    """Wilson 95% 区间，独立交易假设下的样本不确定性提示。"""
    if not n:
        return None
    z = 1.96
    center = rate + z**2 / (2 * n)
    margin = z * ((rate * (1 - rate) + z**2 / (4 * n)) / n) ** .5
    return [round(x / (1 + z**2 / n), 4) for x in (center - margin, center + margin)]


def compute_metrics(
    equity: pd.DataFrame,
    trades: list[dict],
    index_bars: pd.DataFrame | None = None,
    capital: float = 100000.0,
    start: str = "",
    end: str = "",
    ended_theme_trades: int = 0,
    regulated_buy_count: int = 0,
) -> dict:
    if equity is None or equity.empty:
        return {
            "days": 0, "trades": 0, "win_rate_ci95": None, "payoff_ratio": None,
            "total_return": 0.0,
            "max_drawdown": 0.0,
            "mainline_hit_rate": 0.0,
            "mainline_core_trades": 0,
            "confidence_split": {},
            "theme_tier_distribution": {},
            "one_day_trades": 0,
            "one_day_misjudgment_rate": 0.0,
            "lifecycle_attribution": {},
            "setup_split": {},
            "setup_family_split": {},
            "identity_split": {},
            "exit_reason_split": {},
            "ended_theme_trades": 0,
            "regulated_buy_count": 0,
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
    negative = [r for r in losses if r < 0]
    payoff = (sum(wins) / len(wins)) / abs(sum(negative) / len(negative)) if wins and negative else None
    profit_factor = (sum(wins) / abs(sum(losses))) if losses and sum(losses) != 0 else (float("inf") if wins else 0.0)
    expectancy = float(np.mean([float(t.get("ret", 0)) for t in trades])) if trades else 0.0
    avg_hold = float(np.mean([int(t.get("hold_days", 0)) for t in trades])) if trades else 0.0
    max_single_loss = float(min([float(t.get("ret", 0)) for t in trades], default=0.0))
    max_consec = _max_consecutive_losses(trades)

    # 主线命中率：成交带 mainline_locked 时按入场时锁定标记统计；
    # 旧数据无该字段时保留原口径（核心票落在真主线的占比）
    core_roles = ("前排/空间龙", "情绪先锋", "中军/容量核心")
    core_trades = [t for t in trades if str(t.get("role") or "") in core_roles]
    if trades and any("mainline_locked" in t for t in trades):
        mainline_hit_rate = sum(
            1 for t in trades if bool(t.get("mainline_locked"))
        ) / len(trades)
    elif core_trades:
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
        "win_rate_ci95": _win_interval(win_rate, len(trades)),
        "payoff_ratio": round(payoff, 3) if payoff is not None else None,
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
        "stage_split": _signal_groups(trades, "stage"),
        "relay_phase_split": _signal_groups(trades, "relay_phase"),
        "relay_mode_split": _signal_groups(trades, "relay_mode"),
        "relay_anchor_split": _signal_groups(trades, "relay_anchor"),
        "relay_rotation_split": _signal_groups(trades, "relay_rotation"),
        "setup_split": _setup_split(trades),
        "setup_family_split": _setup_family_split(trades),
        "identity_split": _identity_split(trades),
        "exit_reason_split": _exit_reason_split(trades),
        "ended_theme_trades": int(ended_theme_trades),
        "regulated_buy_count": int(regulated_buy_count),
        "target_mdd_ok": mdd <= 0.0135,
    }
