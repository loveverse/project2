"""策略上下文与候选数据结构。

决策时点固定为 T 日收盘后：上下文只加载 ≤T 的行情与特征，T+1 才成交。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Callable

import pandas as pd

from qd.features.theme_view import attach_primary_theme, parse_json, strength_view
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


def _text(value: Any) -> str:
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    return str(value).strip()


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
    theme_v2: pd.DataFrame = field(default_factory=pd.DataFrame)
    theme_roles: pd.DataFrame = field(default_factory=pd.DataFrame)
    mainline: pd.DataFrame = field(default_factory=pd.DataFrame)
    lifecycle: pd.DataFrame = field(default_factory=pd.DataFrame)
    membership: pd.DataFrame = field(default_factory=pd.DataFrame)
    catchup: pd.DataFrame = field(default_factory=pd.DataFrame)

    # -- 查询 ---------------------------------------------------------
    @property
    def stage(self) -> str:
        return str(self.market.get("stage") or "混沌")

    @property
    def v2_active(self) -> bool:
        """v2 强度表非空时，四个策略才启用新的题材/角色/生命周期门控。"""
        return self.theme_v2 is not None and not self.theme_v2.empty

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

    @staticmethod
    def _theme_hit(frame: pd.DataFrame, theme: str) -> dict[str, Any]:
        """在任意 v2 表中按题材名或题材 ID 命中一行；找不到返回空字典。"""
        if frame is None or frame.empty or not theme:
            return {}
        key = str(theme)
        for col in ("theme", "theme_name"):
            if col in frame.columns:
                hit = frame[frame[col].astype(str) == key]
                if not hit.empty:
                    return hit.iloc[0].to_dict()
        for col in ("theme_code", "theme_id"):
            if col in frame.columns:
                hit = frame[frame[col].astype(str) == key]
                if not hit.empty:
                    return hit.iloc[0].to_dict()
        return {}

    def theme_v2_row(self, theme: str) -> dict[str, Any]:
        return self._theme_hit(self.theme_v2, theme)

    def theme_tier(self, theme: str) -> str:
        """主线状态：优先 ``theme_mainline_daily``，缺失时退回 v2 强度的 theme_state。"""
        row = self._theme_hit(self.mainline, theme)
        if row:
            return _text(row.get("tier"))
        row = self.theme_v2_row(theme)
        return _text(row.get("theme_state")) or _text(row.get("tier"))

    def is_mainline(self, theme: str) -> bool:
        return self.theme_tier(theme) == "主线"

    def _lifecycle_hit(self, code: str, theme: str = "") -> dict[str, Any]:
        if self.lifecycle is None or self.lifecycle.empty:
            return {}
        life = self.lifecycle
        mask = life["code"].astype(str) == str(code) if "code" in life.columns else None
        if mask is None:
            return {}
        if theme:
            key = str(theme)
            theme_mask = pd.Series(False, index=life.index)
            for col in ("theme_name", "theme_id"):
                if col in life.columns:
                    theme_mask |= life[col].astype(str) == key
            hit = life[mask & theme_mask]
            if not hit.empty:
                return hit.iloc[0].to_dict()
        hit = life[mask]
        return {} if hit.empty else hit.iloc[0].to_dict()

    def lifecycle_row(self, code: str, theme: str = "") -> dict[str, Any]:
        return self._lifecycle_hit(code, theme)

    def lifecycle_state(self, code: str, theme: str = "") -> str:
        return _text(self._lifecycle_hit(code, theme).get("state"))

    def theme_role(self, code: str, theme: str) -> dict[str, Any]:
        if self.theme_roles is None or self.theme_roles.empty:
            return {}
        roles = self.theme_roles
        if "code" not in roles.columns:
            return {}
        mask = roles["code"].astype(str) == str(code)
        key = str(theme)
        theme_mask = pd.Series(False, index=roles.index)
        for col in ("theme_id", "theme_name"):
            if col in roles.columns:
                theme_mask |= roles[col].astype(str) == key
        hit = roles[mask & theme_mask]
        if hit.empty and theme and "theme_id" in roles.columns:
            # theme_role_daily 只有 theme_id；用 v2 强度/主线表把题材名解析成 ID 再查
            v2_row = self.theme_v2_row(theme)
            resolved = (
                _text(v2_row.get("theme_code"))
                or _text(v2_row.get("theme_id"))
                or _text(self._theme_hit(self.mainline, theme).get("theme_id"))
            )
            if resolved:
                hit = roles[mask & (roles["theme_id"].astype(str) == resolved)]
        if hit.empty:
            return {}
        hit = hit.sort_values("role_rank", kind="stable") if "role_rank" in hit.columns else hit
        return hit.iloc[0].to_dict()

    def quadrant(self, code: str, theme: str) -> str:
        """从 ``theme_role_daily.metrics_json`` 取双轴四象限；解析失败退回生命周期表。"""
        metrics = parse_json(self.theme_role(code, theme).get("metrics_json"))
        label = _text(metrics.get("quadrant"))
        if label:
            return label
        return _text(self._lifecycle_hit(code, theme).get("quadrant"))

    def role_of(self, code: str, theme: str) -> str:
        return _text(self.theme_role(code, theme).get("role"))

    def primary_theme_of(self, code: str) -> str:
        code = str(code)
        if self.membership is not None and not self.membership.empty:
            mem = self.membership
            if {"code", "membership_type"}.issubset(mem.columns):
                core = mem[
                    (mem["code"].astype(str) == code)
                    & (mem["membership_type"].astype(str).str.lower() == "core")
                ]
                if not core.empty:
                    row = core.iloc[0]
                    name = _text(row.get("theme_name")) or _text(row.get("theme_id"))
                    if name:
                        return name
        row = self.row(code)
        return "" if row is None else _text(row.get("theme"))

    def hist(self, code: str) -> pd.DataFrame:
        code = str(code)
        df = self.history.get(code)
        if df is not None:
            return df
        if self.history_fn is not None:
            return self.history_fn(code)
        return pd.DataFrame()

    # -- 构造 ---------------------------------------------------------
    @staticmethod
    def _query_or_empty(db: Database, sql: str, params: tuple) -> pd.DataFrame:
        try:
            frame = db.query(sql, params)
            return pd.DataFrame() if frame is None else frame
        except Exception:  # noqa: BLE001 - v2 表尚未建好时降级为空
            return pd.DataFrame()

    @classmethod
    def _load_v2(
        cls, db: Database, date: str
    ) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
        strength = cls._query_or_empty(
            db, "SELECT * FROM theme_strength_daily WHERE date = ?", (date,)
        )
        roles = cls._query_or_empty(
            db, "SELECT * FROM theme_role_daily WHERE date = ?", (date,)
        )
        mainline = cls._query_or_empty(
            db, "SELECT * FROM theme_mainline_daily WHERE date = ?", (date,)
        )
        lifecycle = cls._query_or_empty(
            db, "SELECT * FROM leader_lifecycle_daily WHERE date = ?", (date,)
        )
        membership = cls._query_or_empty(
            db, "SELECT * FROM theme_membership_daily WHERE date = ?", (date,)
        )
        return strength, roles, mainline, lifecycle, membership

    @classmethod
    def load(cls, db: Database, cfg: dict[str, Any], date: str, lookback: int = 45) -> "StrategyContext":
        date = str(date)[:10]
        market_df = db.query("SELECT * FROM market_daily WHERE date = ?", (date,))
        if market_df.empty:
            raise ValueError(f"{date} 缺少 market_daily，请先构建特征")
        market = market_df.iloc[0].to_dict()

        regime_df = db.query("SELECT * FROM regime_daily WHERE date = ?", (date,))
        regime = {} if regime_df.empty else regime_df.iloc[0].to_dict()

        # 旧策略只读取行业题材行；概念题材行（theme_source='concept'）走新的板块研究 API，
        # 避免概念板块候选混入旧策略导致回测口径漂移。
        legacy_themes = db.query(
            "SELECT * FROM theme_daily WHERE date = ? "
            "AND COALESCE(theme_source, '') <> 'concept' ORDER BY heat DESC",
            (date,),
        )
        features = db.query("SELECT * FROM stock_daily_features WHERE date = ?", (date,))

        # v2 题材表：强度/角色/主线/生命周期/归属；任一表缺失时按空表降级
        theme_v2, theme_roles, mainline, lifecycle, membership = cls._load_v2(db, date)
        if theme_v2.empty:
            themes = legacy_themes
        else:
            if not mainline.empty and "tier" not in theme_v2.columns:
                theme_v2 = theme_v2.merge(
                    mainline[["theme_id", "tier"]].drop_duplicates("theme_id"),
                    on="theme_id",
                    how="left",
                    sort=False,
                )
            themes = strength_view(theme_v2, lifecycle)
        if not membership.empty:
            features = attach_primary_theme(features, membership)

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
        catchup = cls._query_or_empty(
            db,
            "SELECT date, theme_id, theme_name, cycle_id, leader_code, leader_name, "
            "leader_boards, node_date, batch, code, name, boards, is_zt, score, "
            "authentic_score, money_score, low_position_score, support_score, "
            "target_boards, evidence_json FROM theme_catchup_daily "
            "WHERE date = ? ORDER BY score DESC",
            (date,),
        )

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
            theme_v2=theme_v2,
            theme_roles=theme_roles,
            mainline=mainline,
            lifecycle=lifecycle,
            membership=membership,
            catchup=catchup,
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
