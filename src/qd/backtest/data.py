"""回测数据集：一次加载特征/情绪/题材/锚，按日构造策略上下文，避免逐日查库。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from qd.store.db import Database
from qd.strategies.base import StrategyContext


_EMPTY = pd.DataFrame()


@dataclass
class MarketData:
    dates: list[str]
    calendar: list[str]
    market: dict[str, dict]
    features_by_date: dict[str, pd.DataFrame]
    themes_by_date: dict[str, pd.DataFrame]
    history_by_code: dict[str, pd.DataFrame]
    anchor_codes_by_date: dict[str, set[str]]
    index: pd.DataFrame = field(default_factory=pd.DataFrame)
    bars_by_date: dict[str, dict[str, dict]] = field(default_factory=dict)
    auction_by_date: dict[str, dict[str, dict]] = field(default_factory=dict)
    _avg_cache: dict[tuple[str, str, int], float] = field(default_factory=dict, repr=False)

    @classmethod
    def load(cls, db: Database, start: str, end: str, lookback: int = 60) -> "MarketData":
        calendar = db.query("SELECT date FROM trade_calendar WHERE date >= ? AND date <= ? ORDER BY date", (start, end))
        # 回看日历需要更早的日期
        cal_all = db.query("SELECT date FROM trade_calendar WHERE date <= ? ORDER BY date", (end,))
        all_dates = cal_all["date"].astype(str).tolist() if not cal_all.empty else []
        pos = {d: i for i, d in enumerate(all_dates)}
        start_idx = max(0, pos.get(str(start)[:10], 0) - lookback - 10)
        window_start = all_dates[start_idx] if all_dates else str(start)[:10]

        market_raw = db.query("SELECT * FROM market_daily WHERE date BETWEEN ? AND ? ORDER BY date", (window_start, end))
        date_col = "date" if "date" in market_raw.columns else None
        if date_col is None or market_raw.empty:
            raise ValueError("market_daily 为空，请先构建特征")
        market_raw = market_raw.copy()
        market_raw["date"] = market_raw["date"].astype(str).str[:10]
        in_range = market_raw[market_raw["date"] >= str(start)[:10]]
        dates = in_range["date"].tolist()
        market = {str(r["date"]): r.to_dict() for _, r in market_raw.iterrows()}
        decision_dates = set(dates)

        features = db.query(
            "SELECT date, code, name, close, open, high, low, preclose, pct_chg, amount, turnover, "
            "boards, is_zt, is_dt, is_broken, is_one_word, seal_quality, theme, industry, "
            "anchor_relation, anchor_risk, is_st "
            "FROM stock_daily_features WHERE date BETWEEN ? AND ? ORDER BY date",
            (window_start, end),
        )
        themes = db.query("SELECT * FROM theme_daily WHERE date BETWEEN ? AND ? ORDER BY date", (window_start, end))
        anchors = db.query(
            "SELECT date, code FROM anchor_history WHERE role = 'market_anchor' AND date BETWEEN ? AND ?",
            (window_start, end),
        )
        index = db.query("SELECT * FROM index_bars WHERE code = 'sh000001' AND date BETWEEN ? AND ? ORDER BY date", (window_start, end))
        auction = db.query(
            "SELECT date, code, auction_price, auction_pct, prev_amount_ratio, path_slope, "
            "path_drawdown, theme_strength, quality FROM auction_daily "
            "WHERE date BETWEEN ? AND ? ORDER BY date",
            (window_start, end),
        )

        for frame in (features, themes, anchors, index, auction):
            if not frame.empty and "date" in frame.columns:
                frame["date"] = frame["date"].astype(str).str[:10]

        features_by_date = {str(d): g.reset_index(drop=True) for d, g in features.groupby("date", sort=True)}
        themes_by_date = {str(d): g.reset_index(drop=True) for d, g in themes.groupby("date", sort=True)}
        history_by_code = {str(c): g.reset_index(drop=True) for c, g in features.groupby("code", sort=False)}

        bars_by_date: dict[str, dict[str, dict]] = {}
        for d, g in features_by_date.items():
            bars_by_date[d] = {str(r["code"]): r.to_dict() for _, r in g.iterrows()}

        auction_by_date: dict[str, dict[str, dict]] = {}
        if not auction.empty:
            for d, g in auction.groupby("date", sort=True):
                auction_by_date[str(d)] = {str(r["code"]): r.to_dict() for _, r in g.iterrows()}

        anchor_map = {str(r["date"]): str(r["code"]) for _, r in anchors.iterrows()} if not anchors.empty else {}
        anchor_codes_by_date: dict[str, set[str]] = {}
        running: set[str] = set()
        for d in all_dates:
            if d in anchor_map:
                running = running | {anchor_map[d]}
            anchor_codes_by_date[d] = set(running)

        return cls(
            dates=dates,
            calendar=all_dates,
            market=market,
            features_by_date=features_by_date,
            themes_by_date=themes_by_date,
            history_by_code=history_by_code,
            anchor_codes_by_date=anchor_codes_by_date,
            index=index,
            bars_by_date=bars_by_date,
            auction_by_date=auction_by_date,
        )

    # -- 访问 ---------------------------------------------------------
    def bar(self, date: str, code: str) -> dict | None:
        return self.bars_by_date.get(str(date)[:10], {}).get(str(code))

    def auction(self, date: str, code: str) -> dict | None:
        return self.auction_by_date.get(str(date)[:10], {}).get(str(code))

    def avg_amount(self, code: str, date: str, days: int = 20) -> float:
        key = (str(code), str(date)[:10], days)
        if key in self._avg_cache:
            return self._avg_cache[key]
        hist = self.history_by_code.get(str(code))
        if hist is None or hist.empty:
            self._avg_cache[key] = 0.0
            return 0.0
        window = hist[hist["date"] <= str(date)[:10]].tail(days)
        value = float(window["amount"].astype(float).mean()) if not window.empty else 0.0
        self._avg_cache[key] = value
        return value

    def history_fn(self, date: str, lookback: int = 45):
        def _get(code: str) -> pd.DataFrame:
            hist = self.history_by_code.get(str(code))
            if hist is None:
                return _EMPTY.copy()
            return hist[hist["date"] <= str(date)[:10]].tail(lookback).reset_index(drop=True)

        return _get

    def context(self, date: str, cfg: dict[str, Any], lookback: int = 45) -> StrategyContext:
        date = str(date)[:10]
        return StrategyContext(
            date=date,
            market=self.market.get(date, {}),
            regime={},
            themes=self.themes_by_date.get(date, _EMPTY),
            features=self.features_by_date.get(date, _EMPTY),
            history={},
            anchor_codes=set(self.anchor_codes_by_date.get(date, set())),
            config=cfg,
            lookback=lookback,
            history_fn=self.history_fn(date, lookback),
        )
