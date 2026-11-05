"""每日增量同步：收盘快照、官方涨停/炸板/跌停池及派生回退。"""

from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd

from qd.logging import get_logger
from qd.providers import akshare_pool, sina_snapshot, tencent_snapshot
from qd.store.db import Database
from qd.utils.calendar import now_cn, trading_days
from qd.utils.symbols import board_of, is_st_name, limit_percent

log = get_logger("sync.daily")

BARS_COLS = [
    "code", "date", "open", "high", "low", "close", "preclose", "volume",
    "amount", "turnover", "pct_chg", "is_st", "trade_status", "source",
]

POOL_COLS = {
    "zt_pool": [
        "date", "code", "name", "boards", "seal_amount", "first_seal_time",
        "last_seal_time", "broken_times", "zt_stat", "industry", "quality",
    ],
    "zb_pool": ["date", "code", "name", "industry", "quality"],
    "dt_pool": ["date", "code", "name", "industry", "quality"],
    "prev_zt_pool": ["date", "code", "name", "pct_chg", "industry", "quality"],
    "strong_pool": ["date", "code", "name", "pct_chg", "industry", "quality"],
}

# 东财官方池仅覆盖最近约 30 个交易日；更早日期直接派生，避免无效重试
OFFICIAL_WINDOW_DAYS = 45


def _weekday_trade_date(now: dt.datetime) -> str:
    today = now.date()
    days = trading_days(today - dt.timedelta(days=30), today)
    if now.hour < 15 and days and days[-1] == today:
        days = days[:-1]
    return (days[-1] if days else today).isoformat()


def latest_trade_date(calendar: list[str] | None = None, now: dt.datetime | None = None) -> str:
    """返回最近一个已收盘的交易日（15:00 后取当日，否则取上一交易日）。"""
    now = now or now_cn()
    today = now.date()
    today_s = today.isoformat()
    if calendar:
        all_days = sorted(str(d)[:10] for d in calendar)
        days = [d for d in all_days if d <= today_s]
        if days:
            if all_days[-1] < today_s:
                # 日历未覆盖今天：不能静默沿用旧日期，按工作日推导并提示同步
                log.warning(
                    "交易日历止于 %s，未覆盖今天 %s，暂按工作日推导；请执行 sync-calendar",
                    all_days[-1], today_s,
                )
                return _weekday_trade_date(now)
            latest = days[-1]
            if latest == today_s and now.hour < 15:
                return days[-2] if len(days) > 1 else latest
            return latest
        log.warning("交易日历均晚于今天 %s，按工作日推导；请检查日历", today_s)
        return _weekday_trade_date(now)
    return _weekday_trade_date(now)


def sync_snapshot(db: Database, date: str) -> int:
    """实时快照只能写当天；历史日期直接拒绝，避免把今天快照写到过去。"""
    day = str(date)[:10]
    today = now_cn().date().isoformat()
    if day != today:
        log.warning("实时快照仅能写当天：请求 %s，今天 %s，已跳过", day, today)
        return 0
    try:
        snap = sina_snapshot.snapshot(force=True)
        source = "sina"
    except Exception as exc:  # noqa: BLE001 - 收盘快照同样需要备用源
        log.warning("收盘快照新浪失败，切换腾讯报价: %s", exc)
        from qd.sync.intraday_sync import _universe_codes

        snap = tencent_snapshot.snapshot(_universe_codes(db))
        source = "tencent"
    if snap.empty:
        return 0
    df = snap.copy()
    df["date"] = day
    df["is_st"] = df["name"].fillna("").map(is_st_name)
    df["trade_status"] = "normal"
    df["source"] = source
    if "board" not in df.columns:
        df["board"] = df["code"].map(board_of)
    df = df[
        (df["close"] > 0) & (df["preclose"] > 0)
        & (df["open"] > 0) & (df["high"] > 0) & (df["low"] > 0)
    ]
    n = db.upsert("daily_bars", df, BARS_COLS)
    log.info("收盘快照写入 %s 行 (date=%s)", n, day)
    return n


def _limit_frame(db: Database, date: str) -> pd.DataFrame:
    """读取某日 daily_bars 并计算涨停/炸板/跌停标记。"""
    df = db.query(
        """
        SELECT b.code, b.date, b.open, b.high, b.low, b.close, b.preclose,
               b.volume, b.amount, b.turnover, b.pct_chg, b.is_st, b.trade_status,
               s.name, s.industry
        FROM daily_bars b
        LEFT JOIN stock_basic s ON b.code = s.code
        WHERE b.date = ?
        """,
        (date,),
    )
    if df.empty:
        return df
    df["code"] = df["code"].astype(str).str.zfill(6)
    df["name"] = df["name"].fillna("").astype(str)
    df["industry"] = df["industry"].fillna("").astype(str)
    df["is_st"] = df["is_st"].fillna(False).astype(bool) | df["name"].map(is_st_name)
    preclose = df["preclose"].astype(float).replace(0, np.nan).fillna(df["close"].astype(float))
    pct = np.array([limit_percent(c, s) for c, s in zip(df["code"], df["is_st"])], dtype=float)
    close = df["close"].astype(float).to_numpy()
    high = df["high"].astype(float).to_numpy()
    up = np.floor(preclose.to_numpy() * (1 + pct) * 100 + 0.5) / 100
    down = np.maximum(np.floor(preclose.to_numpy() * (1 - pct) * 100 + 0.5) / 100, 0)
    ok = df["trade_status"].fillna("normal").astype(str).ne("suspended").to_numpy()
    df["_is_zt"] = ok & (np.abs(close - up) <= 0.005)
    df["_is_zb"] = ok & (np.abs(high - up) <= 0.005) & (close < up - 0.005)
    df["_is_dt"] = ok & (np.abs(close - down) <= 0.005)
    df["pct_chg"] = df["pct_chg"].fillna(pd.Series((close / preclose.to_numpy() - 1) * 100, index=df.index))
    return df


def _prev_trade_date(db: Database, date: str) -> str:
    df = db.query(
        "SELECT date FROM trade_calendar WHERE date < ? ORDER BY date DESC LIMIT 1",
        (str(date)[:10],),
    )
    if not df.empty:
        return str(df.iloc[0]["date"])[:10]
    days = trading_days(
        dt.date.fromisoformat(str(date)[:10]) - dt.timedelta(days=10),
        dt.date.fromisoformat(str(date)[:10]) - dt.timedelta(days=1),
    )
    return days[-1].isoformat() if days else ""


def _prev_boards(db: Database, date: str, depth: int = 0) -> dict[str, int]:
    """前一交易日连板数；优先读 zt_pool，缺失时按日线继续向前推导。"""
    if depth > 30:
        return {}
    prev_date = _prev_trade_date(db, date)
    if not prev_date:
        return {}
    prev = db.query("SELECT code, boards FROM zt_pool WHERE date = ?", (prev_date,))
    if not prev.empty:
        result: dict[str, int] = {}
        for _, row in prev.iterrows():
            code = str(row["code"]).zfill(6)
            try:
                boards = int(float(row["boards"]))
            except (TypeError, ValueError):
                boards = 1
            result[code] = max(1, boards)
        return result
    prev_day = _limit_frame(db, prev_date)
    if prev_day.empty:
        return {}
    codes = set(prev_day[prev_day["_is_zt"]]["code"].astype(str).str.zfill(6))
    if not codes:
        return {}
    older = _prev_boards(db, prev_date, depth + 1)
    return {code: older.get(code, 0) + 1 for code in codes}


def derive_pools(db: Database, date: str) -> dict[str, pd.DataFrame]:
    """由 daily_bars 派生当日 zt/zb/dt/prev_zt/strong 池（quality='derived'）。"""
    day = _limit_frame(db, date)
    if day.empty:
        return {table: pd.DataFrame(columns=cols) for table, cols in POOL_COLS.items()}

    zt = day[day["_is_zt"]].copy()
    prev_boards = _prev_boards(db, date)
    zt["_boards"] = [
        prev_boards.get(str(code).zfill(6), 0) + 1 for code in zt["code"].astype(str)
    ]
    zt_pool = pd.DataFrame(
        {
            "date": str(date)[:10],
            "code": zt["code"],
            "name": zt["name"],
            "boards": zt["_boards"],
            "seal_amount": np.nan,
            "first_seal_time": "",
            "last_seal_time": "",
            "broken_times": 0,
            "zt_stat": "",
            "industry": zt["industry"],
            "quality": "derived",
        }
    )

    zb = day[day["_is_zb"]].copy()
    zb_pool = pd.DataFrame(
        {
            "date": str(date)[:10], "code": zb["code"], "name": zb["name"],
            "industry": zb["industry"], "quality": "derived",
        }
    )

    dtm = day[day["_is_dt"]].copy()
    dt_pool = pd.DataFrame(
        {
            "date": str(date)[:10], "code": dtm["code"], "name": dtm["name"],
            "industry": dtm["industry"], "quality": "derived",
        }
    )

    prev_zt_pool = pd.DataFrame(columns=POOL_COLS["prev_zt_pool"])
    prev_date = _prev_trade_date(db, date)
    if prev_date:
        prev = db.query("SELECT code FROM zt_pool WHERE date = ?", (prev_date,))
        if prev.empty:
            prev_day = _limit_frame(db, prev_date)
            if not prev_day.empty:
                prev = prev_day[prev_day["_is_zt"]][["code"]]
        if not prev.empty:
            codes = set(prev["code"].astype(str).str.zfill(6))
            hit = day[day["code"].isin(codes)][["code", "name", "pct_chg", "industry"]].copy()
            prev_zt_pool = pd.DataFrame(
                {
                    "date": str(date)[:10],
                    "code": hit["code"],
                    "name": hit["name"],
                    "pct_chg": hit["pct_chg"],
                    "industry": hit["industry"],
                    "quality": "derived",
                }
            )

    strong = day[~day["_is_zt"]].sort_values("pct_chg", ascending=False).head(100)
    strong_pool = pd.DataFrame(
        {
            "date": str(date)[:10],
            "code": strong["code"],
            "name": strong["name"],
            "pct_chg": strong["pct_chg"],
            "industry": strong["industry"],
            "quality": "derived",
        }
    )

    return {
        "zt_pool": zt_pool,
        "zb_pool": zb_pool,
        "dt_pool": dt_pool,
        "prev_zt_pool": prev_zt_pool,
        "strong_pool": strong_pool,
    }


def _official_window_ok(date: str) -> bool:
    try:
        gap = (now_cn().date() - dt.date.fromisoformat(str(date)[:10])).days
    except ValueError:
        return False
    return 0 <= gap <= OFFICIAL_WINDOW_DAYS


def _existing_pool_rows(db: Database, table: str, date: str) -> int:
    """已有池行数；避免官方数据已存在时被派生结果反向覆盖。"""
    if table == "zt_pool":
        df = db.query("SELECT COUNT(*) AS n FROM zt_pool WHERE date = ? AND quality = 'official'", (date,))
    else:
        df = db.query(f"SELECT COUNT(*) AS n FROM {table} WHERE date = ?", (date,))
    return 0 if df.empty else int(df.iloc[0]["n"] or 0)


def sync_pools(db: Database, date: str) -> dict:
    """官方池优先；官方池为空/异常/超出可用窗口时用当日日线派生补齐。"""
    from qd.providers import akshare_pool as pool_provider

    date = str(date)[:10]
    jobs = {
        "zt_pool": pool_provider.zt_pool,
        "zb_pool": pool_provider.zb_pool,
        "dt_pool": pool_provider.dt_pool,
        "prev_zt_pool": pool_provider.prev_zt_pool,
        "strong_pool": pool_provider.strong_pool,
    }
    counts = {table: 0 for table in jobs}
    need_derived: list[str] = []
    try_official = _official_window_ok(date)

    for table, fn in jobs.items():
        if try_official:
            try:
                df = fn(date)
            except Exception as exc:  # noqa: BLE001 - 官方池为增强项
                log.warning("%s 拉取失败 (%s): %s", table, date, exc)
                df = pd.DataFrame()
            if df is not None and not df.empty:
                counts[table] = db.upsert(table, df, POOL_COLS[table])
                continue
        existing = _existing_pool_rows(db, table, date)
        if existing:
            counts[table] = existing
            continue
        need_derived.append(table)

    if need_derived:
        derived = derive_pools(db, date)
        for table in need_derived:
            df = derived.get(table)
            if df is not None and not df.empty:
                counts[table] = db.upsert(table, df, POOL_COLS[table])
        log.info("%s 官方池缺失/不可用，派生写入: %s", date, need_derived)
    log.info("%s 池写入: %s", date, counts)
    return counts


def _sync_history_day(db: Database, date: str) -> int:
    """历史日期缺日线时按缺口补该日全 A（含北交所，AkShare 优先）。"""
    from qd.sync.history_sync import sync_history

    return sync_history(db, date, date)


def repair_day_gaps(db: Database, date: str, workers: int = 6) -> dict:
    """收盘后精确回补当日缺失个股日线（含北交所）。

    当日日线来自实时快照：新浪失败切腾讯时不含北交所代码，快照本身也会漏掉
    个别有行情的个股；这里按缺失代码拉单日历史补齐，停牌股上游返回空自动跳过。
    """
    from qd.providers import akshare_history

    target = str(date)[:10]
    rows = db.query(
        "SELECT b.code FROM stock_basic b "
        "WHERE COALESCE(b.out_date, '') = '' "
        "AND b.code NOT IN (SELECT code FROM daily_bars WHERE date = ?) ORDER BY b.code",
        (target,),
    )
    codes = [str(code) for code in rows["code"].tolist()] if not rows.empty else []
    if not codes:
        return {"missing": 0, "written": 0, "empty": 0}
    frame = akshare_history.daily_gap_many(
        {code: [(target, target)] for code in codes}, workers=workers
    )
    if frame is None or frame.empty:
        log.info("%s 缺口回补：%s 只均无上游数据（多为停牌）", target, len(codes))
        return {"missing": len(codes), "written": 0, "empty": len(codes)}
    written = db.upsert("daily_bars", frame, BARS_COLS)
    log.info("%s 缺口回补：缺失 %s 只，写入 %s 行", target, len(codes), written)
    return {"missing": len(codes), "written": written, "empty": len(codes) - written}


def sync_daily(db: Database, date: str | None = None, with_pools: bool = True) -> dict:
    calendar = db.query("SELECT date FROM trade_calendar ORDER BY date")["date"].astype(str).tolist()
    target = str(date)[:10] if date else latest_trade_date(calendar)
    today = now_cn().date().isoformat()
    if target == today:
        bars = sync_snapshot(db, target)
    else:
        existing = db.query("SELECT COUNT(*) AS n FROM daily_bars WHERE date = ?", (target,))
        missing = existing.empty or int(existing.iloc[0]["n"] or 0) == 0
        bars = _sync_history_day(db, target) if missing else 0
    counts = {"daily_bars": bars, "date": target}
    if with_pools:
        counts.update(sync_pools(db, target))
    return counts
