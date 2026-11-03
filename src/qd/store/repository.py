"""常用读写封装。"""

from __future__ import annotations

import datetime as dt
from typing import Iterable

import pandas as pd

from qd.store.db import Database, get_db


def iso(value) -> str:
    if isinstance(value, (dt.datetime, dt.date)):
        return value.strftime("%Y-%m-%d")
    return str(value)[:10]


class Repository:
    def __init__(self, db: Database | None = None):
        self.db = db or get_db()

    # -- basic ---------------------------------------------------------
    def calendar(self) -> list[str]:
        df = self.db.query("SELECT date FROM trade_calendar ORDER BY date")
        return [] if df.empty else df["date"].astype(str).tolist()

    def stock_basic(self) -> pd.DataFrame:
        return self.db.query("SELECT * FROM stock_basic")

    def bars(self, start: str, end: str, codes: Iterable[str] | None = None) -> pd.DataFrame:
        if codes is None:
            return self.db.query("SELECT * FROM daily_bars WHERE date BETWEEN ? AND ? ORDER BY date, code", (start, end))
        codes = list(codes)
        if not codes:
            return pd.DataFrame()
        placeholders = ",".join("?" for _ in codes)
        return self.db.query(
            f"SELECT * FROM daily_bars WHERE date BETWEEN ? AND ? AND code IN ({placeholders}) ORDER BY date, code",
            [start, end, *codes],
        )

    def market_daily(self, start: str | None = None, end: str | None = None) -> pd.DataFrame:
        if start and end:
            return self.db.query("SELECT * FROM market_daily WHERE date BETWEEN ? AND ? ORDER BY date", (start, end))
        return self.db.query("SELECT * FROM market_daily ORDER BY date")

    def latest_market(self) -> dict:
        df = self.db.query("SELECT * FROM market_daily ORDER BY date DESC LIMIT 1")
        return {} if df.empty else df.iloc[0].to_dict()

    def theme_daily(self, date: str) -> pd.DataFrame:
        return self.db.query("SELECT * FROM theme_daily WHERE date = ? ORDER BY heat DESC", (date,))

    def stock_features(self, date: str, codes: Iterable[str] | None = None) -> pd.DataFrame:
        if codes is None:
            return self.db.query("SELECT * FROM stock_daily_features WHERE date = ?", (date,))
        codes = list(codes)
        if not codes:
            return pd.DataFrame()
        ph = ",".join("?" for _ in codes)
        return self.db.query(f"SELECT * FROM stock_daily_features WHERE date = ? AND code IN ({ph})", [date, *codes])

    def stock_feature_history(self, code: str, end: str, limit: int = 30) -> pd.DataFrame:
        return self.db.query(
            "SELECT * FROM stock_daily_features WHERE code = ? AND date <= ? ORDER BY date DESC LIMIT ?",
            (code, end, limit),
        ).sort_values("date")

    def signals(self, date: str) -> pd.DataFrame:
        return self.db.query("SELECT * FROM signals WHERE date = ? ORDER BY priority, score DESC", (date,))

    def auction_decisions(self, date: str) -> pd.DataFrame:
        return self.db.query("SELECT * FROM auction_decisions WHERE date = ? ORDER BY score DESC", (date,))

    def regime(self, date: str) -> dict:
        df = self.db.query("SELECT * FROM regime_daily WHERE date = ?", (date,))
        return {} if df.empty else df.iloc[0].to_dict()

    def regime_history(self, end: str, limit: int = 120) -> pd.DataFrame:
        return self.db.query(
            "SELECT * FROM regime_daily WHERE date <= ? ORDER BY date DESC LIMIT ?", (end, limit)
        ).sort_values("date")

    def snapshot(self, snapshot_id: str) -> dict:
        df = self.db.query("SELECT * FROM portfolio_snapshots WHERE snapshot_id = ?", (snapshot_id,))
        return {} if df.empty else df.iloc[0].to_dict()

    def latest_snapshot(self, on_or_before: str | None = None) -> dict:
        if on_or_before:
            df = self.db.query(
                "SELECT * FROM portfolio_snapshots WHERE trade_date <= ? ORDER BY trade_date DESC LIMIT 1",
                (on_or_before,),
            )
        else:
            df = self.db.query("SELECT * FROM portfolio_snapshots ORDER BY trade_date DESC LIMIT 1")
        return {} if df.empty else df.iloc[0].to_dict()

    def positions(self, snapshot_id: str) -> pd.DataFrame:
        return self.db.query("SELECT * FROM positions WHERE snapshot_id = ?", (snapshot_id,))

    def portfolio_daily(self, start: str = "1900-01-01", end: str = "2999-12-31") -> pd.DataFrame:
        return self.db.query("SELECT * FROM portfolio_daily WHERE date BETWEEN ? AND ? ORDER BY date", (start, end))

    def save_market_daily(self, df: pd.DataFrame) -> int:
        return self.db.upsert("market_daily", df)
