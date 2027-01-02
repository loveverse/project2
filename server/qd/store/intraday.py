"""盘中明细与全市场报价的统一读取口径。"""

from __future__ import annotations

import pandas as pd


def latest_market_ts(db, date: str) -> str:
    try:
        df = db.query("SELECT MAX(ts) AS ts FROM intraday_market WHERE date = ?", (date,))
    except Exception:  # noqa: BLE001
        return ""
    if df.empty or not df.iloc[0]["ts"]:
        return ""
    return str(df.iloc[0]["ts"])


def latest_prices(db, date: str, codes: list[str]) -> pd.DataFrame:
    """逐股选择最新时点；同一时点优先使用含名称的完整明细。"""
    if not codes:
        return pd.DataFrame()
    return db.query(
        """
        WITH prices AS (
            SELECT date, ts, code, name, price, pct_chg, amount, volume, boards,
                   is_zt, is_broken, is_dt, open, high, low, preclose, 1 AS priority
            FROM intraday_snapshots WHERE date = ? AND code IN (SELECT unnest(?))
            UNION ALL
            SELECT date, ts, code, NULL, price, pct_chg, amount, volume, boards,
                   is_zt, is_broken, is_dt, open, high, low, preclose, 2 AS priority
            FROM intraday_quotes WHERE date = ? AND code IN (SELECT unnest(?))
        ), latest AS (
            SELECT * FROM prices
            QUALIFY row_number() OVER (PARTITION BY code ORDER BY ts DESC, priority) = 1
        )
        SELECT p.* EXCLUDE (name, priority), coalesce(p.name, b.name, '') AS name
        FROM latest p LEFT JOIN stock_basic b USING (code)
        """,
        (date, codes, date, codes),
    )


def display_quotes(db, date: str, codes: list[str]) -> pd.DataFrame:
    """终端和搜索共用本地报价，逐股取最新数据日，同日已落库日线优先。"""
    if not codes:
        return pd.DataFrame()
    return db.query(
        """
        SELECT * FROM (
            SELECT code, date, ts, price, pct_chg, amount, 'intraday' AS source
            FROM intraday_quotes WHERE code IN (SELECT unnest(?)) AND date <= ? AND price > 0
            UNION ALL
            SELECT code, date, '' AS ts, close AS price, pct_chg, amount, 'daily' AS source
            FROM daily_bars WHERE code IN (SELECT unnest(?)) AND date <= ? AND close > 0
        )
        QUALIFY row_number() OVER (
            PARTITION BY code ORDER BY date DESC, (source = 'daily') DESC, ts DESC
        ) = 1
        """,
        (codes, date, codes, date),
    )
