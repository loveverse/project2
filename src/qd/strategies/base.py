"""策略上下文与候选数据结构。

决策时点固定为 T 日收盘后：上下文只加载 ≤T 的行情与特征，T+1 才成交。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Callable

import pandas as pd

from qd.store.db import Database
from qd.utils.symbols import limit_percent


FORBIDDEN_STAGES = ("冰点", "退潮")
CORE_GRADE = 75.0
ALT_GRADE = 60.0
WATCH_GRADE = 50.0


@dataclass
class Candidate:
    code: str
    name: str
    strategy: str
    score: float
    grade: str
    stage: str
    theme: str
    anchor_relation: str
    buy_condition: str
    ref_price: float
    stop_price: float
    target_price: float
    max_hold: int
    priority: int = 0
    reasons: list[str] = field(default_factory=list)
    risks: list[str] = field(default_factory=list)
    position_hint: float = 0.0
    entry_mode: str = ""
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["score"] = round(float(self.score), 2)
        data["ref_price"] = round(float(self.ref_price), 2)
        data["stop_price"] = round(float(self.stop_price), 2)
        data["target_price"] = round(float(self.target_price), 2)
        data["position_hint"] = round(float(self.position_hint), 4)
        return data


def grade_of(score: float) -> str:
    if score >= CORE_GRADE:
        return "核心"
    if score >= ALT_GRADE:
        return "备选"
    if score >= WATCH_GRADE:
        return "观察"
    return "淘汰"


def _num(row: Any, key: str, default: float = 0.0) -> float:
    try:
        value = row[key] if not isinstance(row, dict) else row.get(key)
    except (KeyError, IndexError, TypeError):
        return default
    if value is None or pd.isna(value):
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _flag(row: Any, key: str) -> bool:
    try:
        value = row[key] if not isinstance(row, dict) else row.get(key)
    except (KeyError, IndexError, TypeError):
        return False
    return bool(value) if value is not None and not pd.isna(value) else False


@dataclass
class StrategyContext:
    date: str
    market: dict[str, Any]
    regime: dict[str, Any]
    themes: pd.DataFrame
    features: pd.DataFrame
    history: dict[str, pd.DataFrame]
    anchor_codes: set[str]
    config: dict[str, Any]
    lookback: int = 45
    history_fn: Callable[[str], pd.DataFrame] | None = None

    # -- 查询 ---------------------------------------------------------
    @property
    def stage(self) -> str:
        return str(self.market.get("stage") or "混沌")

    def row(self, code: str) -> pd.Series | None:
        if self.features.empty:
            return None
        hit = self.features[self.features["code"].astype(str) == str(code)]
        return None if hit.empty else hit.iloc[0]

    def theme_row(self, theme: str) -> dict[str, Any]:
        if self.themes.empty:
            return {}
        hit = self.themes[self.themes["theme"].astype(str) == str(theme)]
        return {} if hit.empty else hit.iloc[0].to_dict()

    def hist(self, code: str) -> pd.DataFrame:
        code = str(code)
        df = self.history.get(code)
        if df is not None:
            return df
        if self.history_fn is not None:
            return self.history_fn(code)
        return pd.DataFrame()

    # -- 构造 ---------------------------------------------------------
    @classmethod
    def load(cls, db: Database, cfg: dict[str, Any], date: str, lookback: int = 45) -> "StrategyContext":
        date = str(date)[:10]
        market_df = db.query("SELECT * FROM market_daily WHERE date = ?", (date,))
        if market_df.empty:
            raise ValueError(f"{date} 缺少 market_daily，请先构建特征")
        market = market_df.iloc[0].to_dict()

        regime_df = db.query("SELECT * FROM regime_daily WHERE date = ?", (date,))
        regime = {} if regime_df.empty else regime_df.iloc[0].to_dict()

        themes = db.query("SELECT * FROM theme_daily WHERE date = ? ORDER BY heat DESC", (date,))
        features = db.query("SELECT * FROM stock_daily_features WHERE date = ?", (date,))

        cal = db.query(
            "SELECT date FROM trade_calendar WHERE date <= ? ORDER BY date DESC LIMIT ?",
            (date, lookback),
        )
        dates = cal["date"].astype(str).tolist() if not cal.empty else [date]
        start = min(dates)
        hist_all = db.query(
            "SELECT date, code, name, close, open, high, low, preclose, pct_chg, amount, "
            "boards, is_zt, is_broken, is_one_word, seal_quality, theme, industry, "
            "anchor_relation, anchor_risk, official_seal_amount, official_first_seal, "
            "official_boards, official_broken_times, pool_quality "
            "FROM stock_daily_features WHERE date BETWEEN ? AND ? ORDER BY date",
            (start, date),
        )
        history = {str(code): g.reset_index(drop=True) for code, g in hist_all.groupby("code", sort=False)}
        anchors = db.query(
            "SELECT DISTINCT code FROM anchor_history WHERE role = 'market_anchor' AND date BETWEEN ? AND ?",
            (start, date),
        )
        anchor_codes = set(anchors["code"].astype(str).tolist()) if not anchors.empty else set()

        return cls(
            date=date,
            market=market,
            regime=regime,
            themes=themes,
            features=features,
            history=history,
            anchor_codes=anchor_codes,
            config=cfg,
            lookback=lookback,
        )


class Strategy:
    """统一策略接口；子类只需实现 generate / stages。"""

    name: str = ""
    stages: tuple[str, ...] = ()

    def __init__(self, params: dict[str, Any] | None, cfg: dict[str, Any]):
        self.params = params or {}
        self.cfg = cfg

    def eligible(self, ctx: StrategyContext) -> bool:
        if not self.params.get("enabled", True):
            return False
        if ctx.stage in FORBIDDEN_STAGES:
            return False
        if self.stages and ctx.stage not in self.stages:
            return False
        return True

    def generate(self, ctx: StrategyContext) -> list[Candidate]:
        raise NotImplementedError

    # -- 公共辅助 -----------------------------------------------------
    def buy_condition(self, code: str) -> str:
        board_pct = limit_percent(code)
        high = 0.12 if board_pct >= 0.20 else 0.07
        low = -0.02
        return f"T+1 开盘涨幅 {low * 100:.0f}%~{high * 100:.0f}%；一字/开盘即涨停不买；跌停无法卖出"

    def make_candidate(
        self,
        ctx: StrategyContext,
        row: pd.Series,
        *,
        score: float,
        reasons: list[str],
        risks: list[str],
        stop_pct: float,
        target_pct: float,
        max_hold: int,
        position_hint: float,
        extra_stop: float | None = None,
        meta: dict[str, Any] | None = None,
    ) -> Candidate:
        close = _num(row, "close")
        stop = close * (1 + stop_pct)
        if extra_stop is not None:
            stop = max(stop, float(extra_stop))
        target = close * (1 + target_pct)
        return Candidate(
            code=str(row["code"]),
            name=str(row.get("name") or ""),
            strategy=self.name,
            score=float(score),
            grade=grade_of(score),
            stage=ctx.stage,
            theme=str(row.get("theme") or ""),
            anchor_relation=str(row.get("anchor_relation") or "none"),
            buy_condition=self.buy_condition(str(row["code"])),
            ref_price=close,
            stop_price=stop,
            target_price=target,
            max_hold=max_hold,
            reasons=reasons,
            risks=risks,
            position_hint=position_hint,
            meta=meta or {},
        )

    def risk_adj(self, row: pd.Series) -> float:
        """把 anchor_risk（0–1）转成 0–100 的风险调整分，越高越安全。"""
        return 100.0 * (1.0 - min(1.0, max(0.0, _num(row, "anchor_risk"))))
