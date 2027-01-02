"""从同一批行情扫描沪深上涨异动，不改动选股和回测使用的监管日表。"""

from __future__ import annotations

from datetime import datetime, timedelta

import numpy as np
import pandas as pd

from qd.features.anomaly_thresholds import limit_prices, thresholds
from qd.features.deviation import BENCHMARK_BY_BOARD, BENCHMARK_INDEX_NAMES, BOARD_LABELS, stock_board
from qd.store.db import Database
from qd.utils.symbols import is_st_name

# 30 日偏离窗口之前再读 30 日，供历史触线后的重算和同向计数预热。
_HISTORY = 62
_NEW_RULES = "2026-07-06"


def history_days(db: Database, now: datetime) -> list[str]:
    closed = (now.date() - timedelta(days=int(now.hour < 15))).isoformat()
    frame = db.query(
        "SELECT DISTINCT date FROM daily_bars WHERE date <= ? ORDER BY date DESC LIMIT ?",
        (closed, _HISTORY),
    )
    return frame["date"].tolist()[::-1]


def _index_frame(db, days):
    frame = db.query(
        "SELECT date, code, close FROM index_bars WHERE date BETWEEN ? AND ? "
        "AND code IN (SELECT unnest(?)) AND close > 0 AND isfinite(close)",
        (days[0], days[-1], list(BENCHMARK_INDEX_NAMES)),
    )
    return frame.pivot(index="date", columns="code", values="close").reindex(
        index=days, columns=list(BENCHMARK_INDEX_NAMES),
    )


def missing_indices(db, days):
    missing = _index_frame(db, days).isna().any()
    return missing.index[missing].tolist()


def _quotes(db, day, ts):
    # 老快照只在活跃股明细中有前收。其余股票由前一日线补，不能用已舍入的涨幅反推。
    return db.query(
        """
        SELECT code, date, coalesce(s.price, q.price) AS close,
               coalesce(nullif(s.preclose, 0), nullif(q.preclose, 0)) AS preclose,
               s.name
        FROM (SELECT * FROM intraday_quotes WHERE date = ? AND ts = ?) q
        FULL JOIN (SELECT * FROM intraday_snapshots WHERE date = ? AND ts = ?) s
          USING (date, ts, code)
        WHERE coalesce(s.price, q.price) > 0 AND coalesce(s.volume, q.volume, 1) > 0
        """, (day, ts, day, ts),
    )


def _stocks(db, dates, ts, query):
    latest = dates[-1]
    bars = db.query(
        """
        SELECT code, date,
               CASE WHEN trade_status = 'suspended' THEN -1 ELSE close END AS close, preclose
        FROM daily_bars WHERE date BETWEEN ? AND ?
        """, (dates[0], dates[-2] if ts else latest),
    )
    meta = db.query(
        "SELECT code, name, list_date, out_date, is_st FROM stock_basic",
    ).set_index("code")
    if ts:
        quotes = _quotes(db, latest, ts)
        bars = pd.concat([bars, quotes.drop(columns="name")], ignore_index=True)
    codes = bars.loc[(bars.date == latest) & (bars.close > 0), "code"]
    meta = meta.reindex(codes).copy()
    if ts:
        live_names = quotes.set_index("code")["name"].replace("", None)
        meta["name"] = live_names.reindex(codes).fillna(meta["name"])
    meta = meta[meta.out_date.fillna("").eq("") | meta.out_date.gt(latest)]
    meta["name"] = meta["name"].fillna("")
    meta["board"] = meta.index.map(stock_board)
    meta = meta[meta.board.isin(BENCHMARK_BY_BOARD) & ~meta.name.str.contains("退")]
    if query:
        meta = meta[meta.index.str.contains(query, regex=False) |
                    meta.name.str.contains(query, case=False, regex=False)]
    wide = bars[bars.code.isin(meta.index)].pivot(
        index="date", columns="code", values=["close", "preclose"],
    ).reindex(index=dates)
    partial = len(dates) > 1 and len(codes) < 0.99 * (bars.date == dates[-2]).sum()
    return meta, wide, partial


def _history(ratios, suspended, index, ordinary):
    """停牌日不计入天数。数据断档或无涨跌幅日之前的价格不跨段拼接。"""
    valid = np.isfinite(ratios) & (ratios > 0)
    valid &= np.isfinite(index[1:, None]) & np.isfinite(index[:-1, None])
    # 各股自最近一次断档开始，右对齐至同一目标日。NaN 起点不会参与反算。
    valid &= np.logical_and.accumulate((valid | suspended)[::-1], axis=0)[::-1]
    rows, cols = np.where(valid)
    positions = len(ratios) - np.cumsum(valid[::-1], axis=0)[::-1][rows, cols]
    packed = np.ones_like(ratios)
    before = np.full_like(ratios, np.nan)
    close = np.full_like(ratios, np.nan)
    levels = ordinary.copy()
    packed[positions, cols] = ratios[rows, cols]
    before[positions, cols] = index[rows]
    close[positions, cols] = index[rows + 1]
    levels[positions, cols] = ordinary[rows, cols]
    return packed, before, close, levels


def _scan_board(meta, wide, index, target, index_pct, next_day, searching):
    board = meta.board.iloc[0]
    main = board in ("sh_main", "sz_main")
    dates = wide.index.to_numpy(dtype=str)
    close = wide["close"][meta.index].to_numpy(dtype=float)
    pre = wide["preclose"][meta.index].to_numpy(dtype=float)
    previous = pd.DataFrame(np.where(close > 0, close, np.nan)).ffill().shift().to_numpy()
    pre = np.where(pre > 0, pre, previous)
    # 新股前五个交易日没有涨跌幅限制。历史首日仅用作期初收盘。
    listing = meta.list_date.fillna("").to_numpy(dtype=str)
    first = np.where(listing < dates[0], -5, np.searchsorted(dates, listing))
    eligible = (len(dates) - 1 + int(next_day) >= first + 5)
    eligible &= np.isfinite(close[-1]) & (pre[-1] > 0) & np.isfinite(pre[-1])
    ipo_name = meta.name.str.startswith(("N", "C")).to_numpy(dtype=bool)
    eligible &= ~(ipo_name & ((listing == "") | (not next_day)))
    st = meta.is_st.to_numpy(dtype=bool, na_value=False) | meta.name.map(is_st_name).to_numpy(dtype=bool)
    latest_limits = np.where(main & (dates[-1] < _NEW_RULES) & st, 5, 10 if main else 20)
    lower, upper = limit_prices(pre[-1], latest_limits)
    # 上市第 5 日无价格限制，但可以从这个收盘价估算第 6 日。
    fifth_day = (len(dates) == first + 5) & next_day
    eligible &= fifth_day | ((close[-1] >= lower) & (close[-1] <= upper))
    if not eligible.any():
        return 0, []

    meta = meta.iloc[np.flatnonzero(eligible)]
    close, pre = close[:, eligible], pre[:, eligible]
    price = close[-1]
    reference = price if next_day else pre[-1]
    end = len(dates) if next_day else len(dates) - 1
    session_dates = np.append(dates[1:end], target or dates[-1])
    # 2026 年 7 月 6 日主板风险警示股与一般股票的涨停和异常波动标准统一。
    old_st = main & (session_dates[:, None] < _NEW_RULES) & st[eligible]
    ordinary = np.where(old_st, 12.0, 20.0 if main else 30.0)
    limits = np.where(old_st, 5, 10 if main else 20)
    prior = close[1:end]
    with np.errstate(invalid="ignore", divide="ignore"):
        ratios = prior / pre[1:end]
    ratios[np.arange(1, end)[:, None] < first[eligible] + 5] = np.nan
    lower, upper = limit_prices(pre[1:end], limits[:-1])
    ratios[(prior < lower) | (prior > upper)] = np.nan
    historical = _history(ratios, prior == -1, index[:end], ordinary)
    _, ceilings = limit_prices(reference, limits[-1])
    events, matches = thresholds(
        *historical, price=price, preclose=reference, target_index=index[end - 1] * (1 + index_pct / 100),
        last_index=index[end - 1], ceilings=ceilings, repeat=4 if main else 3,
        include_unreachable=searching,
    )
    rows = []
    for i, rules in matches:
        rows.append({
            "code": meta.index[i], "name": meta.name.iloc[i],
            "board_label": BOARD_LABELS[board], "benchmark": BENCHMARK_INDEX_NAMES[BENCHMARK_BY_BOARD[board]],
            "price": float(price[i]), "preclose": float(reference[i]), "limit_price": float(ceilings[i]),
            "pct_chg": round(float((price[i] / pre[-1, i] - 1) * 100), 6),
            "index_pct": round(float(index_pct), 6), "events": int(events[i]), "rules": rules,
        })
    return len(meta), rows


def scan_market(db: Database, now: datetime, mode="auto", index_pct=None, query="") -> dict:
    days = history_days(db, now)
    today = now.date().isoformat()
    ts = ""
    if days and days[-1] < today:
        tick = db.query(
            "SELECT max(ts) AS ts FROM (SELECT ts FROM intraday_quotes WHERE date = ? "
            "UNION ALL SELECT ts FROM intraday_snapshots WHERE date = ?) WHERE ts <= ?",
            (today, today, now.strftime("%Y-%m-%d %H:%M:%S")),
        ).iloc[0]["ts"]
        ts = "" if pd.isna(tick) else str(tick)
    if mode == "auto":
        mode = "current" if ts and now.hour < 15 else "next"
    next_day = mode == "next"
    dates = days + ([today] if ts else [])
    warnings = []
    result = {
        "source": "intraday" if ts else "daily", "mode": mode, "ts": ts,
        "base_date": "", "target_date": "", "scanned": 0, "rows": [],
        "warnings": warnings, "missing_indices": [],
    }
    if len(dates) < 2:
        warnings.append("日线不足，请先在数据状态中同步最近交易日行情。")
        return result
    calendar = db.query("SELECT date FROM trade_calendar WHERE date >= ? ORDER BY date", (dates[0],))
    session_days = calendar.date.tolist()
    upcoming = next((day for day in session_days if day > dates[-1]), "")
    result["target_date"] = upcoming if next_day else dates[-1]
    result["base_date"] = dates[-1] if next_day else dates[-2]
    if ts:
        if next_day:
            warnings.append("暂以本轮快照价格和指数作为收盘值，日线同步后请重新核对。")
        clock = now.strftime("%H:%M")
        trading = "09:30" <= clock <= "11:30" or "13:00" <= clock < "15:00"
        age = now.replace(tzinfo=None) - datetime.fromisoformat(ts)
        if trading and age > timedelta(minutes=10):
            warnings.append("盘中行情已超过 10 分钟未更新，请核对快照时间。")
        if now.hour >= 15 and ts[11:16] < "15:00":
            warnings.append("尚未取得收盘报价，结果使用收盘前快照。")
    elif dates[-1] < today and (not next_day or not upcoming or upcoming <= today):
        warnings.append(f"最新行情为 {dates[-1]} 收盘，请留意测算日期。")
    gaps = [day for day in session_days if day < dates[-1] and day not in dates]
    if gaps:
        warnings.append(f"日线缺少 {len(gaps)} 个交易日，未跨缺口累计。")
        dates = sorted(dates + gaps)[-_HISTORY:]
        result["base_date"] = dates[-1] if next_day else dates[-2]
    if len(dates) < 30 + int(not next_day):
        warnings.append("历史行情不足 30 个交易日，仅测算已有区间，可能遗漏更长区间的异动。")
    indices = _index_frame(db, days)
    result["missing_indices"] = indices.columns[indices.isna().any()].tolist()
    if result["missing_indices"]:
        warnings.append("历史基准指数有缺口，仅计算有连续行情的区间。")
    if ts:
        realtime = db.query(
            "SELECT code, close FROM intraday_index WHERE date = ? AND ts = ? AND close > 0 AND isfinite(close)",
            (today, ts),
        ).set_index("code")
        indices.loc[today] = realtime["close"]
        result["pending_indices"] = bool(indices.loc[today].isna().any())
    meta, wide, partial = _stocks(db, dates, ts, query)
    if partial:
        warnings.append("本轮报价数量低于前一交易日的 99%，名单可能不完整。")
    indices = indices.reindex(index=dates)
    unavailable = []
    for board, group in meta.groupby("board"):
        benchmark = BENCHMARK_BY_BOARD[board]
        index = indices[benchmark].to_numpy(dtype=float)
        end = len(index) if next_day else len(index) - 1
        if not np.isfinite(index[end - 1]) or (not next_day and index_pct is None and not np.isfinite(index[-1])):
            unavailable.append(BENCHMARK_INDEX_NAMES[benchmark])
            continue
        pct = index_pct if index_pct is not None else (0 if next_day else (index[-1] / index[-2] - 1) * 100)
        scanned, rows = _scan_board(
            group, wide, index, result["target_date"], pct, next_day, bool(query),
        )
        result["scanned"] += scanned
        result["rows"].extend(rows)
    if unavailable:
        warnings.append("、".join(unavailable) + " 缺少对应时点行情，已跳过相关股票。")
    result["rows"].sort(key=lambda row: (
        min(r["remaining_pct"] for r in row["rules"]), row["code"],
    ))
    return result
