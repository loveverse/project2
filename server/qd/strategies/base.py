"""策略上下文与候选数据结构。

决策时点固定为 T 日收盘后：上下文只加载 ≤T 的行情与特征，T+1 才成交。
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from typing import Any, Callable

import pandas as pd

from qd.features.ladder import first_seal_minutes
from qd.features.mainline_cycle import build_mainline_cycle, load_theme_taxonomy
from qd.features.theme_view import attach_primary_theme, attach_recent_theme, parse_json, strength_view
from qd.store.db import Database
from qd.utils.symbols import limit_percent


FORBIDDEN_STAGES = ("冰点", "退潮")
CORE_GRADE = 75.0
ALT_GRADE = 60.0
WATCH_GRADE = 50.0

# 监管禁买状态与锚定提示（监管股只锚定、不交易）
REG_FORBIDDEN_STATES = ("严重异常", "停牌核查", "重点监控")
ANCHOR_WARNING = "监管中仅锚定，不交易；重点监控后2-3个跌停属正常调整"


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
    setup: str = ""
    take_profit_mode: str = ""
    identity_labels: list[str] = field(default_factory=list)
    reg_state: str = ""
    is_black_room: bool = False
    anchor_warning: str = ""
    anchor_health: str = ""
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


def _json_list(value: Any) -> list[str]:
    """容错解析 JSON 数组；已解析列表或非法输入返回空列表。"""
    if isinstance(value, (list, tuple)):
        return [_text(item) for item in value if _text(item)]
    text = _text(value)
    if not text:
        return []
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError):
        return []
    if not isinstance(parsed, list):
        return []
    return [_text(item) for item in parsed if _text(item)]


def _float_series(frame: pd.DataFrame, key: str) -> pd.Series:
    """取数值列并填充 0；缺列时返回与索引对齐的全 0 序列。"""
    if frame is None or frame.empty:
        return pd.Series(dtype="float64")
    if key not in frame.columns:
        return pd.Series(0.0, index=frame.index, dtype="float64")
    return pd.to_numeric(frame[key], errors="coerce").fillna(0.0)


_SETUP_TIERS = ("主线", "启动", "确认")
_LAST_SEAL_MINUTES = 14 * 60  # 14:00
_MIN_SEAL_RATIO = 0.003


def shot_setup(ctx: "StrategyContext", row: Any, tier: str) -> str:
    """选强镜头打标：先于优先，其次启动最强；排除一字/弱封/尾盘封板。"""
    code = _text(row.get("code"))
    theme = _text(row.get("theme"))
    labels = ctx.identity_labels(code, theme)
    if "先于" in labels:
        return "先于"
    if tier not in _SETUP_TIERS or _flag(row, "is_one_word"):
        return ""
    max_board = _num(ctx.theme_row(theme), "max_board")
    if max_board <= 0 and not ctx.features.empty and "theme" in ctx.features.columns:
        same = ctx.features[ctx.features["theme"].astype(str) == theme]
        if not same.empty:
            max_board = float(
                pd.to_numeric(same["boards"], errors="coerce").fillna(0.0).max()
            )
    if max_board <= 0 or _num(row, "boards") < max_board:
        return ""
    metrics = parse_json(ctx.theme_role(code, theme).get("metrics_json"))
    seal = _num(row, "official_seal_amount") or _num(metrics, "seal_amount")
    cap = _num(metrics, "float_market_cap")
    if seal > 0 and cap > 0 and seal / cap < _MIN_SEAL_RATIO:
        return ""
    minutes = first_seal_minutes(row.get("official_first_seal")) or first_seal_minutes(
        metrics.get("first_seal_time")
    )
    if minutes is not None and minutes > _LAST_SEAL_MINUTES:
        return ""
    return "启动最强"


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
    index_returns: dict[str, float] = field(default_factory=dict)
    identity: pd.DataFrame = field(default_factory=pd.DataFrame)
    theme_end: pd.DataFrame = field(default_factory=pd.DataFrame)
    regulation: pd.DataFrame = field(default_factory=pd.DataFrame)
    theme_strength_history: pd.DataFrame = field(default_factory=pd.DataFrame, repr=False)
    # 情绪闸门历史：date<=T 最近 21 个交易日 market_daily 与全部监管日表
    relay_ladders: dict | None = field(default=None, repr=False)
    market_history: pd.DataFrame = field(default_factory=pd.DataFrame, repr=False)
    regulation_history: pd.DataFrame = field(default_factory=pd.DataFrame, repr=False)
    # 父题材主升周期：当日行为 dict，历史为 date<=T 的整段结果
    mainline_cycle: dict[str, Any] = field(default_factory=dict)
    mainline_cycle_history: pd.DataFrame = field(default_factory=pd.DataFrame, repr=False)
    _pullback_cache: dict[tuple[str, str, int], dict[str, Any]] = field(
        default_factory=dict, repr=False
    )
    _health_cache: dict[tuple[str, str, int], dict[str, Any]] = field(
        default_factory=dict, repr=False
    )

    five_minutes_fn: Callable[[str, str | None], pd.DataFrame] | None = field(
        default=None, repr=False, compare=False
    )

    def five_minutes(self, as_of: str, code: str | None = None) -> pd.DataFrame:
        """只限制分钟行情的可见时间。其余日线特征仍为原有收盘后口径。"""
        if self.five_minutes_fn is None:
            raise ValueError("当前策略上下文未接入五分钟归档")
        return self.five_minutes_fn(as_of, code)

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

    def resolve_theme_id(self, theme: str) -> str:
        """把题材名解析成 theme_id；无法解析时返回空串。"""
        if not theme:
            return ""
        row = self.theme_v2_row(theme)
        resolved = _text(row.get("theme_code")) or _text(row.get("theme_id"))
        if resolved:
            return resolved
        return _text(self._theme_hit(self.mainline, theme).get("theme_id"))

    def identity_row(self, code: str, theme: str = "") -> dict[str, Any]:
        """按 code + theme_id/theme_name 取当日个股定位行；theme 不匹配时返回空。"""
        frame = self.identity
        if frame is None or frame.empty or "code" not in frame.columns:
            return {}
        hit = frame[frame["code"].astype(str) == str(code)]
        if hit.empty:
            return {}
        key = _text(theme)
        if not key:
            return hit.iloc[0].to_dict()
        mask = pd.Series(False, index=hit.index)
        for col in ("theme_name", "theme_id"):
            if col in hit.columns:
                mask |= hit[col].astype(str) == key
        if not mask.any():
            resolved = self.resolve_theme_id(key)
            if resolved and "theme_id" in hit.columns:
                mask = hit["theme_id"].astype(str) == resolved
        matched = hit[mask]
        return {} if matched.empty else matched.iloc[0].to_dict()

    def identity_labels(self, code: str, theme: str = "") -> list[str]:
        """解析 ``stock_identity_daily.identities``；兼容 JSON 字符串与已解析列表。"""
        raw = self.identity_row(code, theme).get("identities")
        if isinstance(raw, (list, tuple)):
            return [_text(item) for item in raw if _text(item)]
        text = _text(raw)
        if not text:
            return []
        try:
            parsed = json.loads(text)
        except (TypeError, ValueError):
            return []
        if isinstance(parsed, list):
            return [_text(item) for item in parsed if _text(item)]
        return []

    def is_exit_only(self, theme: str) -> bool:
        """题材是否处于终结后禁买窗口 ``end_date <= ctx.date <= exit_only_until``。"""
        frame = self.theme_end
        if frame is None or frame.empty or not _text(theme):
            return False
        key = str(theme)
        mask = pd.Series(False, index=frame.index)
        for col in ("theme_id", "theme_name"):
            if col in frame.columns:
                mask |= frame[col].astype(str) == key
        if not mask.any():
            resolved = self.resolve_theme_id(key)
            if resolved and "theme_id" in frame.columns:
                mask = frame["theme_id"].astype(str) == resolved
        if not mask.any():
            return False
        target = str(self.date)[:10]
        for row in frame[mask].to_dict("records"):
            end = _text(row.get("end_date"))[:10]
            until = _text(row.get("exit_only_until"))[:10] or end
            if end and end <= target <= until:
                return True
        return False

    def exit_hint(self, theme: str) -> str:
        return "题材已终结，反抽即离场" if self.is_exit_only(theme) else ""

    def regulation_row(self, code: str) -> dict[str, Any]:
        """按 code（必要时叠加当日）取监管状态行；缺表时返回空字典。"""
        frame = self.regulation
        if frame is None or frame.empty or "code" not in frame.columns:
            return {}
        hit = frame[frame["code"].astype(str) == str(code)]
        if hit.empty:
            return {}
        if "date" in hit.columns:
            target = str(self.date)[:10]
            dated = hit[hit["date"].astype(str).str[:10] == target]
            if not dated.empty:
                hit = dated
        return hit.iloc[0].to_dict()

    def is_trade_forbidden(self, code: str, theme: str = "") -> bool:
        """监管股禁止买入：先看定位行，再看监管日表；任一命中即 True。"""
        identity = self.identity_row(code, theme)
        if identity and (
            _flag(identity, "trade_forbidden")
            or _flag(identity, "is_black_room")
            or _text(identity.get("reg_state")) in REG_FORBIDDEN_STATES
        ):
            return True
        reg = self.regulation_row(code)
        if reg and (
            _flag(reg, "trade_forbidden")
            or _flag(reg, "is_black_room")
            or _text(reg.get("reg_state")) in REG_FORBIDDEN_STATES
        ):
            return True
        return False

    def anchor_warning(self, code: str, theme: str = "") -> str:
        """监管股锚定提示；非监管股返回空串。"""
        return ANCHOR_WARNING if self.is_trade_forbidden(code, theme) else ""

    def anchor_health(self, theme: str) -> str:
        """题材锚定健康度：优先 v2 强度行，缺失时退回旧题材行。"""
        return _text(self.theme_v2_row(theme).get("anchor_health")) or _text(
            self.theme_row(theme).get("anchor_health")
        )

    def support_score(self, code: str, theme: str = "") -> float:  # noqa: ARG002 - 保持统一签名
        """日线承接代理：收盘位置 0–6 + 下影线 0–2 + 未炸板 0–2，折算 0–100。"""
        row = self.row(code)
        if row is None:
            hist = self.hist(code)
            if hist is None or hist.empty:
                return 0.0
            row = hist.iloc[-1]
        high = _num(row, "high")
        low = _num(row, "low")
        close = _num(row, "close")
        daily = 0.0
        if high > low:
            position = (close - low) / (high - low)
            daily += 6.0 if position >= 0.8 else (4.0 if position >= 0.6 else 0.0)
        open_price = _num(row, "open", close)
        if low > 0 and (min(open_price, close) - low) / low <= 0.01:
            daily += 2.0
        if not _flag(row, "is_broken") and _num(row, "official_broken_times") <= 0:
            daily += 2.0
        return max(0.0, min(100.0, daily / 10.0 * 100.0))

    def anomaly_headroom(self, code: str, theme: str = "") -> float | None:
        """异动剩余空间（pp）：优先生命周期表，缺失时按指数收益代理计算。

        代理口径与 ``qd.features.anomaly`` 一致：3 日同向偏离（个股累计 − 指数累计）
        距离板别阈值的剩余空间，并用 10 日 100pp 阈值再收一次。
        """
        life = self._lifecycle_hit(code, theme)
        if life and "anomaly_headroom" in life and pd.notna(life.get("anomaly_headroom")):
            return float(life.get("anomaly_headroom"))
        hist = self.hist(code)
        if hist is None or hist.empty or len(hist) < 4:
            return None
        frame = hist.tail(10)
        pct = pd.to_numeric(frame.get("pct_chg"), errors="coerce").fillna(0.0)
        dates = frame["date"].astype(str).tolist() if "date" in frame.columns else []
        index_pct = [float(self.index_returns.get(day, 0.0)) for day in dates]
        dev3 = float(pct.tail(3).sum()) - float(sum(index_pct[-3:]))
        dev10 = float(pct.sum()) - float(sum(index_pct))
        daily_limit = float(limit_percent(code))
        # 与 qd.features.anomaly 一致：3 日偏离阈值 主板 20pp / 20cm 30pp / ST 15pp
        limit = 30.0 if daily_limit >= 0.20 else (20.0 if daily_limit >= 0.10 else 15.0)
        limit10 = 100.0
        return round(min(limit - abs(dev3), limit10 - abs(dev10)), 4)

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

    def is_core_member(self, code: str, theme: str) -> bool | None:
        """T 日题材归属表是否存在该股的核心成员行。

        返回 None 表示归属数据缺失（空表或缺列），调用方回退旧口径；
        True 表示该 code 在匹配题材下有 core 行，False 表示明确不具备 core 身份。
        """
        frame = self.membership
        if frame is None or frame.empty:
            return None
        if "code" not in frame.columns or "membership_type" not in frame.columns:
            return None
        hit = frame[frame["code"].astype(str) == str(code)]
        if hit.empty:
            return False
        core = hit[hit["membership_type"].astype(str).str.lower() == "core"]
        if core.empty:
            return False
        key = _text(theme)
        if not key:
            return True
        mask = pd.Series(False, index=core.index)
        for col in ("theme_name", "theme_id"):
            if col in core.columns:
                mask |= core[col].astype(str) == key
        if mask.any():
            return True
        resolved = self.resolve_theme_id(key)
        if resolved and "theme_id" in core.columns:
            return bool((core["theme_id"].astype(str) == resolved).any())
        return False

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

    def _theme_strength_series(self, theme: str) -> pd.DataFrame:
        """题材强度历史序列（≤T，按日期升序）；题材或历史缺失时返回空表。"""
        frame = self.theme_strength_history
        if frame is None or frame.empty or not theme:
            return pd.DataFrame()
        key = str(theme)
        mask = pd.Series(False, index=frame.index)
        for col in ("theme_name", "theme_id"):
            if col in frame.columns:
                mask |= frame[col].astype(str) == key
        hit = frame[mask]
        if hit.empty:
            return pd.DataFrame()
        if "date" in hit.columns:
            target = str(self.date)[:10]
            hit = hit[hit["date"].astype(str).str[:10] <= target]
            hit = hit.sort_values("date", kind="stable")
        return hit.reset_index(drop=True)

    def theme_strength_row(self, theme: str) -> dict[str, Any]:
        """取题材当日强度行；按 theme_name/theme_id 命中，找不到返回空字典。"""
        series = self._theme_strength_series(theme)
        if series.empty or "date" not in series.columns:
            return {}
        target = str(self.date)[:10]
        hit = series[series["date"].astype(str).str[:10] == target]
        return {} if hit.empty else hit.iloc[-1].to_dict()

    def mainline_row(self) -> dict[str, Any]:
        """当日父题材主升周期行；无数据时返回空字典。"""
        if not self.mainline_cycle:
            return {}
        return dict(self.mainline_cycle)

    def locked_parents(self) -> list[str]:
        """当日锁定（含并行锁定）的根父题材列表。"""
        row = self.mainline_row()
        return _json_list(row.get("locked_parents"))

    def mainline_parent_of(self, theme: str) -> str:
        """题材的根父题材名；无法解析时返回空串。"""
        key = _text(theme)
        if not key:
            return ""
        row = self.mainline_row()
        mapping = parse_json(row.get("theme_parent_json"))
        parent = _text(mapping.get(key))
        if parent:
            return parent
        locked = self.locked_parents()
        if key in locked:
            return key
        hit = self._theme_hit(self.theme_strength_history, key)
        name = _text(hit.get("theme_name"))
        if not name:
            return ""
        parent = _text(mapping.get(name))
        if parent:
            return parent
        return name if name in locked else ""

    def is_theme_in_mainline(self, theme: str) -> bool:
        """题材名或 theme_id 是否属于锁定父题材下的可交易子题材。"""
        key = _text(theme)
        if not key or not self.mainline_cycle:
            return False
        locked = self.locked_parents()
        if not locked:
            return False
        parent = self.mainline_parent_of(key)
        if not parent or parent not in locked:
            return False
        eligible = _json_list(self.mainline_row().get("eligible_themes_json"))
        if not eligible:
            return False
        if key in eligible:
            return True
        hit = self._theme_hit(self.theme_strength_history, key)
        name = _text(hit.get("theme_name"))
        return bool(name and name in eligible)

    def theme_cycle_peak_boards(self, theme: str) -> int:
        """题材当日 ``theme_role_daily`` 中所有行的周期最高板最大值；缺表返回 0。"""
        roles = self.theme_roles
        if (
            roles is None
            or roles.empty
            or "cycle_peak_boards" not in roles.columns
        ):
            return 0
        key = _text(theme)
        if not key:
            return 0
        mask = pd.Series(False, index=roles.index)
        for col in ("theme_id", "theme_name"):
            if col in roles.columns:
                mask |= roles[col].astype(str) == key
        if not mask.any():
            resolved = self.resolve_theme_id(key)
            if resolved and "theme_id" in roles.columns:
                mask = roles["theme_id"].astype(str) == resolved
        if not mask.any():
            return 0
        values = pd.to_numeric(roles.loc[mask, "cycle_peak_boards"], errors="coerce").dropna()
        return int(values.max()) if not values.empty else 0

    def _cycle_start_date(self, theme: str) -> str:
        """从 theme_role_daily 取该题材本轮周期起点；优先 cycle_start_date。"""
        roles = self.theme_roles
        if roles is None or roles.empty:
            return ""
        key = str(theme)
        mask = pd.Series(False, index=roles.index)
        for col in ("theme_id", "theme_name"):
            if col in roles.columns:
                mask |= roles[col].astype(str) == key
        starts = []
        for row in roles[mask].to_dict("records"):
            value = _text(row.get("cycle_start_date")) or _text(row.get("theme_launch_date"))
            if value:
                starts.append(value[:10])
        return max(starts) if starts else ""

    def theme_launch_info(
        self, theme: str, min_launch_zt: int = 5, min_persistence: int = 2
    ) -> dict[str, Any]:
        """判断题材是否完成批量启动；只用 ≤T 的强度历史。"""
        empty = {
            "ok": False,
            "launch_date": "",
            "launch_zt": 0,
            "max_zt": 0,
            "persistence": 0,
            "has_20cm": False,
            "zt_count": 0,
            "max_board": 0,
        }
        series = self._theme_strength_series(theme)
        if series.empty:
            return empty
        start = self._cycle_start_date(theme)
        if start and "date" in series.columns:
            cycle = series[series["date"].astype(str).str[:10] >= start]
        else:
            cycle = pd.DataFrame()
        if cycle.empty:
            cycle = series.tail(30)

        zt_cycle = _float_series(cycle, "zt_count")
        launch_zt = int(zt_cycle.max()) if len(zt_cycle) else 0
        launch_date = ""
        if len(zt_cycle) and "date" in cycle.columns:
            launch_date = _text(cycle.loc[zt_cycle.idxmax(), "date"])[:10]
        max_zt = int(_float_series(series, "zt_count").max())
        has_20cm = bool((_float_series(cycle, "zt_20cm") > 0).any())
        cycle_persistence = int(_float_series(cycle, "persistence").max())

        today = self.theme_strength_row(theme)
        if not today:
            today = series.iloc[-1].to_dict()
        persistence = int(_num(today, "persistence"))
        zt_count = int(_num(today, "zt_count"))
        max_board = int(_num(today, "max_board"))

        ok = launch_zt >= min_launch_zt and (
            has_20cm or cycle_persistence >= min_persistence
        )
        return {
            "ok": ok,
            "launch_date": launch_date,
            "launch_zt": launch_zt,
            "max_zt": max_zt,
            "persistence": persistence,
            "has_20cm": has_20cm,
            "zt_count": zt_count,
            "max_board": max_board,
        }

    def theme_member_codes(self, theme: str) -> list[str]:
        """当日 features 中归属该题材的成员代码（去重、保序）。"""
        frame = self.features
        if frame is None or frame.empty or "code" not in frame.columns or not theme:
            return []
        key = str(theme)
        mask = pd.Series(False, index=frame.index)
        for col in ("theme", "theme_primary"):
            if col in frame.columns:
                mask |= frame[col].astype(str) == key
        return frame.loc[mask, "code"].astype(str).drop_duplicates().tolist()

    @staticmethod
    def _hist_pullback(hist: pd.DataFrame, window: int) -> tuple[float, int, bool] | None:
        """个股窗口回撤、窗口内跌停次数与 T 日涨停；历史不足返回 None。"""
        if hist is None or hist.empty or len(hist) < window + 2:
            return None
        if "close" not in hist.columns:
            return None
        frame = hist.tail(window)
        closes = pd.to_numeric(frame["close"], errors="coerce").dropna()
        if len(closes) < 2:
            return None
        peak = float(closes.max())
        drawdown = 1.0 - float(closes.iloc[-1]) / peak if peak > 0 else 0.0
        drawdown = max(0.0, drawdown)
        dt_count = (
            int(
                frame["is_dt"]
                .map(lambda value: bool(value) if pd.notna(value) else False)
                .sum()
            )
            if "is_dt" in frame.columns
            else 0
        )
        last = frame.iloc[-1]
        is_zt = bool(last.get("is_zt")) if pd.notna(last.get("is_zt")) else False
        return drawdown, dt_count, is_zt

    def theme_pullback_stats(self, theme: str, window: int = 5) -> dict[str, Any]:
        """同题材成员截至 T 的窗口回撤与跌停统计；成员不足时返回 0 值。"""
        cache_key = (str(self.date)[:10], str(theme), int(window))
        cached = self._pullback_cache.get(cache_key)
        if cached is not None:
            return dict(cached)

        result: dict[str, Any] = {
            "members": 0,
            "median_drawdown": 0.0,
            "mean_drawdown": 0.0,
            "dt_count": 0,
            "zt_count": 0,
        }
        drawdowns: list[float] = []
        dt_total = 0
        zt_total = 0
        for code in self.theme_member_codes(theme):
            stat = self._hist_pullback(self.hist(code), window)
            if stat is None:
                continue
            drawdown, dt_count, is_zt = stat
            drawdowns.append(drawdown)
            dt_total += dt_count
            zt_total += 1 if is_zt else 0
        if drawdowns:
            series = pd.Series(drawdowns, dtype="float64")
            result = {
                "members": len(drawdowns),
                "median_drawdown": float(series.median()),
                "mean_drawdown": float(series.mean()),
                "dt_count": int(dt_total),
                "zt_count": int(zt_total),
            }
        self._pullback_cache[cache_key] = result
        return dict(result)

    def _trend_member(self, theme: str, window: int) -> tuple[str, float, int]:
        """取趋势龙/中军成员及其窗口回撤与跌停数；无可用数据时返回空。"""
        roles = self.theme_roles
        if (
            roles is None
            or roles.empty
            or "code" not in roles.columns
            or "role" not in roles.columns
        ):
            return "", 0.0, 0
        key = str(theme)
        mask = pd.Series(False, index=roles.index)
        for col in ("theme_id", "theme_name"):
            if col in roles.columns:
                mask |= roles[col].astype(str) == key
        hit = roles[mask]
        if hit.empty:
            return "", 0.0, 0
        role_text = hit["role"].map(_text)
        picked = hit[role_text.str.contains("趋势龙", na=False)]
        if picked.empty:
            picked = hit[role_text.str.contains("中军", na=False)]
        if picked.empty:
            return "", 0.0, 0
        if "role_rank" in picked.columns:
            picked = picked.sort_values("role_rank", kind="stable")
        code = _text(picked.iloc[0].get("code"))
        if not code:
            return "", 0.0, 0
        stat = self._hist_pullback(self.hist(code), window)
        if stat is None:
            return "", 0.0, 0
        drawdown, dt_count, _ = stat
        return code, drawdown, dt_count

    def theme_health(self, theme: str, window: int = 5) -> dict[str, Any]:
        """题材健康分与中军负反馈；缺表/缺成员时安全降级。"""
        cache_key = (str(self.date)[:10], str(theme), int(window))
        cached = self._health_cache.get(cache_key)
        if cached is not None:
            return dict(cached)

        stats = self.theme_pullback_stats(theme, window)
        members = int(stats["members"])
        zt_count = int(stats["zt_count"])
        dt_count = int(stats["dt_count"])
        median_drawdown = float(stats["median_drawdown"])
        trend_code, trend_drawdown, trend_dt = self._trend_member(theme, window)
        has_trend = bool(trend_code)

        score = 60.0 + min(20.0, zt_count * 2.0) - min(20.0, dt_count * 5.0)
        if has_trend and trend_drawdown <= 0.12:
            score += 10.0
        if has_trend and (trend_drawdown > 0.25 or trend_dt >= 2):
            score -= 20.0
        score = max(0.0, min(100.0, score))

        tier = self.theme_tier(theme)
        negative = bool(has_trend and (trend_dt >= 2 or trend_drawdown > 0.25))
        if tier == "退潮" and zt_count < 3:
            negative = True

        if negative:
            reasons = []
            if has_trend and trend_dt >= 2:
                reasons.append(f"中军窗口内跌停{trend_dt}次")
            if has_trend and trend_drawdown > 0.25:
                reasons.append(f"中军回撤{trend_drawdown:.0%}")
            if tier == "退潮" and zt_count < 3:
                reasons.append(f"题材退潮且涨停仅{zt_count}家")
            reason = "中军负反馈：" + "、".join(reasons)
        elif has_trend:
            reason = f"中军健康：回撤{trend_drawdown:.0%}，跌停{trend_dt}次"
        elif zt_count:
            reason = f"缺少中军数据，按题材强度评分：涨停{zt_count}家"
        else:
            reason = "缺少题材强度数据"

        result = {
            "score": round(score, 2),
            "members": members,
            "zt_count": zt_count,
            "dt_count": dt_count,
            "median_drawdown": median_drawdown,
            "trend_code": trend_code,
            "trend_drawdown": trend_drawdown,
            "trend_dt": trend_dt,
            "negative_feedback": negative,
            "reason": reason,
        }
        self._health_cache[cache_key] = result
        return dict(result)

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
    ) -> tuple[
        pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame,
        pd.DataFrame, pd.DataFrame, pd.DataFrame,
    ]:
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
        identity = cls._query_or_empty(
            db, "SELECT * FROM stock_identity_daily WHERE date = ?", (date,)
        )
        theme_end = cls._query_or_empty(
            db,
            "SELECT * FROM theme_end_daily WHERE date = ? "
            "OR (end_date <= ? AND exit_only_until >= ?)",
            (date, date, date),
        )
        regulation = cls._query_or_empty(
            db, "SELECT * FROM stock_regulation_daily WHERE date = ?", (date,)
        )
        return strength, roles, mainline, lifecycle, membership, identity, theme_end, regulation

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

        # v2 题材表：强度/角色/主线/生命周期/归属/定位/终结；任一表缺失时按空表降级
        (
            theme_v2,
            theme_roles,
            mainline,
            lifecycle,
            membership,
            identity,
            theme_end,
            regulation,
        ) = cls._load_v2(db, date)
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
        # 当日无 v2 归属的个股：回填最近一次涨停主因题材，避免行业映射股被误挂主线
        recent_reasons = cls._query_or_empty(
            db,
            "SELECT date, code, primary_theme_id, primary_theme_name "
            "FROM stock_limit_reason WHERE date BETWEEN ? AND ? ORDER BY date",
            (start, date),
        )
        features = attach_recent_theme(features, recent_reasons)
        hist_all = db.query(
            "SELECT date, code, name, close, open, high, low, preclose, pct_chg, amount, "
            "boards, is_zt, is_dt, is_broken, is_one_word, seal_quality, theme, industry, "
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
        index_rows = cls._query_or_empty(
            db,
            "SELECT date, pct_chg FROM index_bars WHERE code = 'sh000001' "
            "AND date BETWEEN ? AND ?",
            (start, date),
        )
        index_returns = {
            _text(row.get("date"))[:10]: float(row.get("pct_chg") or 0.0)
            for row in index_rows.to_dict("records")
        } if not index_rows.empty else {}
        catchup = cls._query_or_empty(
            db,
            "SELECT date, theme_id, theme_name, cycle_id, leader_code, leader_name, "
            "leader_boards, node_date, batch, code, name, boards, is_zt, score, "
            "authentic_score, money_score, low_position_score, support_score, "
            "target_boards, evidence_json FROM theme_catchup_daily "
            "WHERE date = ? ORDER BY score DESC",
            (date,),
        )
        theme_strength_history = cls._query_or_empty(
            db,
            "SELECT date, theme_id, theme_name, theme_level, zt_count, max_board, zt_20cm, "
            "persistence, cycle_leader_code, cycle_leader_peak_boards, leader_reg_state, "
            "zt_2, zt_3, zt_4plus, leader_code FROM theme_strength_daily "
            "WHERE date BETWEEN ? AND ? ORDER BY date",
            (start, date),
        )
        taxonomy = load_theme_taxonomy(db, cfg)
        mainline_cycle_history = build_mainline_cycle(theme_strength_history, taxonomy, cfg)
        mainline_cycle: dict[str, Any] = {}
        if not mainline_cycle_history.empty:
            today_cycle = mainline_cycle_history[
                mainline_cycle_history["date"].astype(str).str[:10] == date
            ]
            if not today_cycle.empty:
                mainline_cycle = today_cycle.iloc[-1].to_dict()

        # 情绪闸门：当日 + 前 20 个交易日 market_daily；监管历史按 date<=T 一次取回
        market_history = cls._query_or_empty(
            db,
            "SELECT * FROM market_daily WHERE date <= ? ORDER BY date DESC LIMIT 21",
            (date,),
        )
        if not market_history.empty:
            market_history = market_history.copy()
            market_history["date"] = market_history["date"].astype(str).str[:10]
            market_history = market_history.sort_values("date", kind="stable").reset_index(drop=True)
        regulation_history = cls._query_or_empty(
            db,
            "SELECT * FROM stock_regulation_daily WHERE date <= ? ORDER BY date",
            (date,),
        )
        if not regulation_history.empty:
            regulation_history = regulation_history.copy()
            regulation_history["date"] = regulation_history["date"].astype(str).str[:10]
            if "code" in regulation_history.columns:
                regulation_history["code"] = regulation_history["code"].astype(str)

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
            index_returns=index_returns,
            identity=identity,
            theme_end=theme_end,
            regulation=regulation,
            theme_strength_history=theme_strength_history,
            market_history=market_history,
            regulation_history=regulation_history,
            mainline_cycle=mainline_cycle,
            mainline_cycle_history=mainline_cycle_history,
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
        setup: str = "",
        take_profit_mode: str = "",
        identity_labels: list[str] | None = None,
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
            setup=setup,
            take_profit_mode=take_profit_mode,
            identity_labels=list(identity_labels or []),
            meta=meta or {},
        )

    def risk_adj(self, row: pd.Series) -> float:
        """把 anchor_risk（0–1）转成 0–100 的风险调整分，越高越安全。"""
        return 100.0 * (1.0 - min(1.0, max(0.0, _num(row, "anchor_risk"))))
