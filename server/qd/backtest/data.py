"""回测数据集：一次加载特征/情绪/题材/锚，按日构造策略上下文，避免逐日查库。"""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass, field
from functools import partial
from typing import Any

import pandas as pd

from qd.strategies.profiles import RELAY_PROFILES

from qd.features.mainline_cycle import build_mainline_cycle, load_theme_taxonomy
from qd.features.theme_view import attach_primary_theme, attach_recent_theme, strength_view
from qd.store.db import Database
from qd.store.five_archive import ArchiveError, FiveArchive, archive_root
from qd.strategies.base import StrategyContext


_EMPTY = pd.DataFrame()

# 监管禁买状态：与 strategies.base.REG_FORBIDDEN_STATES 保持一致
_FORBIDDEN_STATES = ("严重异常", "停牌核查", "重点监控")

_LEGACY_THEMES_SQL = (
    "SELECT * FROM theme_daily WHERE date BETWEEN ? AND ? "
    "AND COALESCE(theme_source, '') <> 'concept' ORDER BY date"
)


def _text(value: Any) -> str:
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    return str(value).strip()


def _normalize_keys(frame: pd.DataFrame) -> pd.DataFrame:
    out = frame.copy()
    if "date" in out.columns:
        out["date"] = _text_series(out["date"]).str[:10]
    if "code" in out.columns:
        out["code"] = _text_series(out["code"])
    return out


def _text_series(values: pd.Series) -> pd.Series:
    """向量化清洗文本列（等价于逐元素 ``_text``，但避免百万次 Python 调用）。"""
    return values.fillna("").astype(str).str.strip().replace({"nan": "", "None": ""})


def _flag(value: Any) -> bool:
    """把 DuckDB/pandas 布尔、0/1、true/false 文本统一成 bool。"""
    if value is None:
        return False
    try:
        if pd.isna(value):
            return False
    except (TypeError, ValueError):
        pass
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "y")
    return bool(value)


def _fill(out: pd.DataFrame, column: str, incoming: pd.Series) -> pd.Series:
    """用 v2 值覆盖 features 已有值；v2 为空时保留原值。"""
    new = _text_series(incoming)
    current = _text_series(out[column]) if column in out.columns else pd.Series("", index=out.index)
    return new.where(new.ne(""), current)


def _apply_reason_theme(features: pd.DataFrame, reasons: pd.DataFrame) -> pd.DataFrame:
    """用当日唯一主因覆盖 features 的 theme；尚未进入 membership 的涨停股也能对齐。"""
    if features is None or features.empty or reasons is None or reasons.empty:
        return features
    if not {"date", "code", "primary_theme_name"}.issubset(reasons.columns):
        return features
    out = features.copy()
    right = reasons[["date", "code", "primary_theme_id", "primary_theme_name"]].copy()
    right["date"] = right["date"].astype(str).str[:10]
    right["code"] = right["code"].astype(str).str.zfill(6)
    right["primary_theme_name"] = right["primary_theme_name"].fillna("").astype(str).str.strip()
    right = right[right["primary_theme_name"].ne("")].drop_duplicates(["date", "code"], keep="last")
    if right.empty:
        return out
    merged = out.merge(right, on=["date", "code"], how="left", sort=False)
    mask = merged["primary_theme_name"].fillna("").astype(str).str.strip().ne("")
    merged.loc[mask, "theme"] = merged.loc[mask, "primary_theme_name"]
    merged.loc[mask, "theme_v2_id"] = merged.loc[mask, "primary_theme_id"]
    return merged.drop(columns=["primary_theme_id", "primary_theme_name"])


def _enrich_features(
    features: pd.DataFrame,
    roles: pd.DataFrame,
    lifecycle: pd.DataFrame,
    mainline: pd.DataFrame,
) -> pd.DataFrame:
    """按 (date, code/theme_id) 把 v2 角色/生命周期/主线写回 features。"""
    if features is None or features.empty:
        return features
    out = features.copy()
    for col in ("role", "lifecycle_state", "quadrant", "theme_tier", "theme_id"):
        if col not in out.columns:
            out[col] = ""
        out[col] = _text_series(out[col])
    if "theme_v2_id" in out.columns:
        out["theme_id"] = _fill(out, "theme_id", out["theme_v2_id"])

    if roles is not None and not roles.empty and "role" in roles.columns:
        right = _normalize_keys(roles)
        if "role_rank" in right.columns:
            right = right.assign(
                _rank=pd.to_numeric(right["role_rank"], errors="coerce").fillna(9999.0)
            ).sort_values("_rank", kind="stable")
        right = right.drop_duplicates(["date", "code"], keep="first")[["date", "code", "role"]]
        out = out.merge(
            right.rename(columns={"role": "_role"}), on=["date", "code"], how="left", sort=False
        )
        out["role"] = _fill(out, "role", out["_role"])
        out = out.drop(columns=["_role"])

    if lifecycle is not None and not lifecycle.empty:
        life = _normalize_keys(lifecycle).drop_duplicates(["date", "code"], keep="first")
        mapping = {
            "state": "_life_state",
            "quadrant": "_life_quadrant",
            "theme_id": "_life_theme_id",
            "money_score": "_life_money",
            "sector_score": "_life_sector",
        }
        cols = [col for col in mapping if col in life.columns]
        out = out.merge(
            life[["date", "code"] + cols].rename(columns=mapping),
            on=["date", "code"], how="left", sort=False,
        )
        if "_life_state" in out.columns:
            out["lifecycle_state"] = _fill(out, "lifecycle_state", out["_life_state"])
        if "_life_quadrant" in out.columns:
            out["quadrant"] = _fill(out, "quadrant", out["_life_quadrant"])
        if "_life_theme_id" in out.columns:
            out["theme_id"] = _fill(out, "theme_id", out["_life_theme_id"])
        for src, dst in (("_life_money", "money_score"), ("_life_sector", "sector_score")):
            if src in out.columns:
                incoming = pd.to_numeric(out[src], errors="coerce")
                current = (
                    pd.to_numeric(out[dst], errors="coerce")
                    if dst in out.columns
                    else pd.Series(float("nan"), index=out.index)
                )
                out[dst] = incoming.where(incoming.notna(), current).fillna(0.0)
        out = out.drop(columns=[col for col in mapping.values() if col in out.columns])

    if mainline is not None and not mainline.empty and {"theme_id", "tier"}.issubset(mainline.columns):
        ml = _normalize_keys(mainline)
        ml["theme_id"] = _text_series(ml["theme_id"])
        ml["tier"] = _text_series(ml["tier"])
        exact = ml.drop_duplicates(["date", "theme_id"], keep="first")[["date", "theme_id", "tier"]]
        out = out.merge(
            exact.rename(columns={"tier": "_tier"}), on=["date", "theme_id"], how="left", sort=False
        )
        out["theme_tier"] = _fill(out, "theme_tier", out["_tier"])
        out = out.drop(columns=["_tier"])
        if "theme_name" in ml.columns and "theme" in out.columns:
            by_name = ml.drop_duplicates(["date", "theme_name"], keep="first")[
                ["date", "theme_name", "tier"]
            ].rename(columns={"tier": "_tier_name"})
            out = out.merge(
                by_name,
                left_on=["date", "theme"],
                right_on=["date", "theme_name"],
                how="left",
                sort=False,
            )
            out["theme_tier"] = _fill(out, "theme_tier", out["_tier_name"])
            out = out.drop(columns=["_tier_name", "theme_name"])
    return out


def input_coverage(db: Database, start: str, end: str) -> dict:
    """列出各输入的实有日期。可选题材与竞价缺口仅作提示，不修改原策略的回退规则。"""
    tables = (
        "trade_calendar", "daily_bars", "adj_factors", "market_daily", "stock_daily_features",
        "index_bars", "theme_daily", "theme_strength_daily", "stock_limit_reason", "auction_daily",
    )
    statements = []
    for table in tables:
        where = " WHERE code='sh000001'" if table == "index_bars" else ""
        statements.append(f"SELECT DISTINCT '{table}' AS source,date FROM {table}{where}")
    dates = db.query(" UNION ALL ".join(statements))
    by_table = {table: set(dates.loc[dates.source == table, "date"].astype(str)) for table in tables}
    expected = {day for day in by_table["trade_calendar"] if start <= day <= end}
    result = {}
    for table, have in by_table.items():
        missing = expected - have
        result[table] = {
            "first": min(have, default=None), "last": max(have, default=None),
            "days": len(expected & have), "missing_days": len(missing),
            "first_missing": min(missing, default=None),
        }
    return result


def _missing_inputs(db, start, end):
    inputs = input_coverage(db, start, end)
    missing = [name for name, item in inputs.items() if not item["days"]]
    return ValueError(f"{start}~{end} 无回测输入 {', '.join(missing)}，请先同步并构建特征")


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
    theme_v2_by_date: dict[str, pd.DataFrame] = field(default_factory=dict)
    theme_roles_by_date: dict[str, pd.DataFrame] = field(default_factory=dict)
    mainline_by_date: dict[str, pd.DataFrame] = field(default_factory=dict)
    lifecycle_by_date: dict[str, pd.DataFrame] = field(default_factory=dict)
    membership_by_date: dict[str, pd.DataFrame] = field(default_factory=dict)
    catchup_by_date: dict[str, pd.DataFrame] = field(default_factory=dict)
    identity_by_date: dict[str, pd.DataFrame] = field(default_factory=dict)
    regulation_by_date: dict[str, pd.DataFrame] = field(default_factory=dict)
    theme_end_by_date: dict[str, pd.DataFrame] = field(default_factory=dict)
    # 题材强度历史（≤当日切片后传给策略上下文，供启动判定与原龙头识别）
    theme_strength_history: pd.DataFrame = field(default_factory=pd.DataFrame)
    # 情绪闸门历史：整段 market_daily 与监管日表，context 按 date<=T 切片
    relay_ladders: dict | None = field(default=None, repr=False)
    market_history: pd.DataFrame = field(default_factory=pd.DataFrame)
    regulation_history: pd.DataFrame = field(default_factory=pd.DataFrame)
    # 父题材主升周期：整段历史 + 按日索引，供 strategy 判断主线归属
    mainline_cycle_history: pd.DataFrame = field(default_factory=pd.DataFrame)
    mainline_cycle_by_date: dict[str, dict] = field(default_factory=dict)
    v2_active: bool = False
    theme_end_by_id: dict[str, list[tuple[str, str]]] = field(default_factory=dict)
    theme_end_by_name: dict[str, list[tuple[str, str]]] = field(default_factory=dict)
    _avg_cache: dict[tuple[str, str, int], float] = field(default_factory=dict, repr=False)

    _five: FiveArchive | None = field(default=None, repr=False, compare=False)

    def five_minutes(self, date: str, as_of: str, code: str | None = None) -> pd.DataFrame:
        """按整日分区读取，不受日线策略股票池裁剪。仅返回当前时点已收完的 K 线。"""
        if date not in self.calendar:
            raise ValueError(f"{date} 不在回测交易日历中")
        if self._five is None:
            raise ArchiveError("未启用本地五分钟归档")
        return self._five.read(date, as_of, code)

    @classmethod
    def load(
        cls,
        db: Database,
        start: str,
        end: str,
        lookback: int = 60,
        cfg: dict[str, Any] | None = None,
    ) -> "MarketData":
        bt_cfg = (cfg or {}).get("backtest", {}) or {}
        legacy_industry = bool(bt_cfg.get("legacy_industry", False))
        calendar = db.query("SELECT date FROM trade_calendar WHERE date >= ? AND date <= ? ORDER BY date", (start, end))
        # 回看日历需要更早的日期
        cal_all = db.query("SELECT date FROM trade_calendar WHERE date <= ? ORDER BY date", (end,))
        all_dates = cal_all["date"].astype(str).tolist() if not cal_all.empty else []
        start_idx = max(0, bisect_left(all_dates, str(start)[:10]) - lookback - 10)
        window_start = all_dates[start_idx] if all_dates else str(start)[:10]

        market_raw = db.query("SELECT * FROM market_daily WHERE date BETWEEN ? AND ? ORDER BY date", (window_start, end))
        date_col = "date" if "date" in market_raw.columns else None
        if date_col is None or market_raw.empty:
            raise _missing_inputs(db, start, end)
        market_raw = market_raw.copy()
        market_raw["date"] = market_raw["date"].astype(str).str[:10]
        in_range = market_raw[market_raw["date"] >= str(start)[:10]]
        dates = in_range["date"].tolist()
        market = {str(r["date"]): r for r in market_raw.to_dict("records")}
        decision_dates = set(dates)

        # 超短只会从有来源涨停归因的股票产生计划。仅裁剪加载量，保留这些股票整段日线。
        # 逐日决策仍只读 T 当日及历史归因。
        relay = (cfg or {}).get("strategy_profile") in RELAY_PROFILES
        universe = (" AND code IN (SELECT code FROM stock_limit_reason "
                    "WHERE confidence='exact' AND date BETWEEN ? AND ?)") if relay else ""
        features = db.query(
            "SELECT date, code, name, close, open, high, low, preclose, pct_chg, amount, turnover, "
            "boards, is_zt, is_dt, is_broken, is_one_word, seal_quality, theme, industry, "
            "theme_source, anchor_relation, anchor_risk, is_st, official_seal_amount, "
            "official_first_seal, official_boards, official_broken_times, pool_quality "
            "FROM stock_daily_features WHERE date BETWEEN ? AND ?" + universe + " ORDER BY date",
            (window_start, end, window_start, end) if relay else (window_start, end),
        )
        if features.empty or not features["date"].astype(str).ge(start).any():
            # 超短策略在有特征但没有准确归因时允许空选股。
            if not relay or db.query(
                "SELECT 1 FROM stock_daily_features WHERE date BETWEEN ? AND ? LIMIT 1", (start, end)
            ).empty:
                raise _missing_inputs(db, start, end)
        # v2 题材表：默认走题材强度/主线/角色/生命周期/核心归属；legacy 或 v2 为空时退回旧表
        v2_strength = pd.DataFrame()
        v2_roles = pd.DataFrame()
        v2_mainline = pd.DataFrame()
        v2_lifecycle = pd.DataFrame()
        v2_membership = pd.DataFrame()
        v2_reasons = pd.DataFrame()
        v2_catchup = pd.DataFrame()
        if not legacy_industry:
            v2_strength = db.query(
                "SELECT * FROM theme_strength_daily WHERE date BETWEEN ? AND ? ORDER BY date",
                (window_start, end),
            )
            v2_roles = db.query(
                "SELECT * FROM theme_role_daily WHERE date BETWEEN ? AND ? ORDER BY date",
                (window_start, end),
            )
            v2_mainline = db.query(
                "SELECT * FROM theme_mainline_daily WHERE date BETWEEN ? AND ? ORDER BY date",
                (window_start, end),
            )
            v2_lifecycle = db.query(
                "SELECT * FROM leader_lifecycle_daily WHERE date BETWEEN ? AND ? ORDER BY date",
                (window_start, end),
            )
            v2_membership = db.query(
                "SELECT * FROM theme_membership_daily WHERE membership_type = 'core' "
                "AND date BETWEEN ? AND ? ORDER BY date",
                (window_start, end),
            )
            v2_reasons = db.query(
                "SELECT date, code, primary_theme_id, primary_theme_name "
                "FROM stock_limit_reason WHERE date BETWEEN ? AND ? ORDER BY date",
                (window_start, end),
            )
            v2_catchup = db.query(
                "SELECT * FROM theme_catchup_daily WHERE date BETWEEN ? AND ? ORDER BY date",
                (window_start, end),
            )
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
        try:
            theme_ends = db.query(
                "SELECT theme_id, theme_name, end_date, exit_only_until, end_reason "
                "FROM theme_end_daily WHERE end_date <= ? AND exit_only_until >= ? "
                "ORDER BY end_date",
                (end, window_start),
            )
        except Exception:  # noqa: BLE001 - 表未建时按无终结事件处理
            theme_ends = pd.DataFrame()
        try:
            identity = db.query(
                "SELECT * FROM stock_identity_daily WHERE date BETWEEN ? AND ? ORDER BY date",
                (window_start, end),
            )
        except Exception:  # noqa: BLE001 - 表未建时按无定位标签处理
            identity = pd.DataFrame()
        try:
            # Task 8：按 as-of 读取监管日表，供候选过滤与指标统计
            # dev10/dev30 同时供绕异动情绪闸门计算 T-1 突破票反馈
            regulation = db.query(
                "SELECT date, code, dev10, dev30, reg_state, is_black_room, trade_forbidden, "
                "black_room_until, anchor_health FROM stock_regulation_daily "
                "WHERE date BETWEEN ? AND ? ORDER BY date",
                (window_start, end),
            )
        except Exception:  # noqa: BLE001 - 表未建时按无监管处理
            regulation = pd.DataFrame()

        for frame in (
            features, v2_strength, v2_roles, v2_mainline, v2_lifecycle, v2_membership,
            anchors, index, auction, v2_catchup, identity, regulation,
        ):
            if not frame.empty and "date" in frame.columns:
                frame["date"] = frame["date"].astype(str).str[:10]

        v2_active = not legacy_industry and not v2_strength.empty
        mainline_cycle_history = pd.DataFrame()
        mainline_cycle_by_date: dict[str, dict] = {}
        if v2_active:
            strength = v2_strength.copy()
            if not v2_mainline.empty and "tier" not in strength.columns:
                strength = strength.merge(
                    v2_mainline[["date", "theme_id", "tier"]].drop_duplicates(
                        ["date", "theme_id"]
                    ),
                    on=["date", "theme_id"],
                    how="left",
                    sort=False,
                )
            themes = strength_view(strength, v2_lifecycle)
            features = attach_primary_theme(features, v2_membership)
            features = _apply_reason_theme(features, v2_reasons)
            features = attach_recent_theme(features, v2_reasons)
            features = _enrich_features(features, v2_roles, v2_lifecycle, v2_mainline)
            # 父题材主升周期：分类表缺失时由 load_theme_taxonomy 用配置兜底
            taxonomy = load_theme_taxonomy(db, cfg)
            mainline_cycle_history = build_mainline_cycle(strength, taxonomy, cfg or {})
            if not mainline_cycle_history.empty:
                mainline_cycle_by_date = {
                    str(record["date"])[:10]: record
                    for record in mainline_cycle_history.to_dict("records")
                }
        else:
            # 旧口径：只读行业题材行，概念题材行不进入旧策略候选。
            themes = db.query(_LEGACY_THEMES_SQL, (window_start, end))
            if not themes.empty and "date" in themes.columns:
                themes["date"] = themes["date"].astype(str).str[:10]

        features_by_date = {str(d): g.reset_index(drop=True) for d, g in features.groupby("date", sort=True)}
        themes_by_date = {str(d): g.reset_index(drop=True) for d, g in themes.groupby("date", sort=True)}
        history_by_code = {str(c): g.reset_index(drop=True) for c, g in features.groupby("code", sort=False)}

        theme_v2_by_date: dict[str, pd.DataFrame] = {}
        theme_roles_by_date: dict[str, pd.DataFrame] = {}
        mainline_by_date: dict[str, pd.DataFrame] = {}
        lifecycle_by_date: dict[str, pd.DataFrame] = {}
        membership_by_date: dict[str, pd.DataFrame] = {}
        catchup_by_date: dict[str, pd.DataFrame] = {}
        if v2_active:
            theme_v2_by_date = {
                str(d): g.reset_index(drop=True) for d, g in strength.groupby("date", sort=True)
            }
            for frame, target in (
                (v2_roles, theme_roles_by_date),
                (v2_mainline, mainline_by_date),
                (v2_lifecycle, lifecycle_by_date),
                (v2_membership, membership_by_date),
                (v2_catchup, catchup_by_date),
            ):
                if not frame.empty:
                    target.update(
                        {str(d): g.reset_index(drop=True) for d, g in frame.groupby("date", sort=True)}
                    )

        bars_by_date: dict[str, dict[str, dict]] = {}
        # 一次 records 转换后按日期归组，比逐日 iterrows/to_dict 快一个数量级
        for record in features.to_dict("records"):
            bars_by_date.setdefault(str(record["date"]), {})[str(record["code"])] = record

        auction_by_date: dict[str, dict[str, dict]] = {}
        if not auction.empty:
            for d, g in auction.groupby("date", sort=True):
                auction_by_date[str(d)] = {str(r["code"]): r for r in g.to_dict("records")}

        anchor_map = {
            str(r["date"]): str(r["code"]) for r in anchors.to_dict("records")
        } if not anchors.empty else {}
        anchor_codes_by_date: dict[str, set[str]] = {}
        running: set[str] = set()
        for d in all_dates:
            if d in anchor_map:
                running = running | {anchor_map[d]}
            anchor_codes_by_date[d] = set(running)

        theme_end_by_id: dict[str, list[tuple[str, str]]] = {}
        theme_end_by_name: dict[str, list[tuple[str, str]]] = {}
        end_records: list[dict] = []
        for record in theme_ends.to_dict("records"):
            end_date = _text(record.get("end_date"))[:10]
            if not end_date:
                continue
            until = _text(record.get("exit_only_until"))[:10] or end_date
            theme_id = _text(record.get("theme_id"))
            theme_name = _text(record.get("theme_name"))
            if theme_id:
                theme_end_by_id.setdefault(theme_id, []).append((end_date, until))
            if theme_name:
                theme_end_by_name.setdefault(theme_name, []).append((end_date, until))
            end_records.append(
                {
                    "theme_id": theme_id,
                    "theme_name": theme_name,
                    "end_date": end_date,
                    "exit_only_until": until,
                    "end_reason": _text(record.get("end_reason")),
                }
            )

        identity_by_date: dict[str, pd.DataFrame] = {}
        if not identity.empty:
            identity_by_date = {
                str(d): g.reset_index(drop=True) for d, g in identity.groupby("date", sort=True)
            }
        regulation_clean = regulation.copy() if not regulation.empty else _EMPTY
        if not regulation_clean.empty:
            if "code" in regulation_clean.columns:
                regulation_clean["code"] = _text_series(regulation_clean["code"])
        regulation_by_date: dict[str, pd.DataFrame] = {}
        if not regulation_clean.empty:
            regulation_by_date = {
                str(d): g.reset_index(drop=True)
                for d, g in regulation_clean.groupby("date", sort=True)
            }
        theme_end_by_date: dict[str, pd.DataFrame] = {}
        for day in all_dates:
            active = [
                record for record in end_records
                if record["end_date"] <= day <= record["exit_only_until"]
            ]
            if active:
                theme_end_by_date[day] = pd.DataFrame(active)

        ladders = None
        if relay:
            from qd.features.ultra_cycle import load_ladders
            ladders = load_ladders(db, window_start, end)
        root = archive_root(cfg)
        return cls(
            _five=FiveArchive(root) if root else None,
            relay_ladders=ladders,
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
            theme_v2_by_date=theme_v2_by_date,
            theme_roles_by_date=theme_roles_by_date,
            mainline_by_date=mainline_by_date,
            lifecycle_by_date=lifecycle_by_date,
            membership_by_date=membership_by_date,
            catchup_by_date=catchup_by_date,
            identity_by_date=identity_by_date,
            regulation_by_date=regulation_by_date,
            theme_end_by_date=theme_end_by_date,
            theme_strength_history=v2_strength.copy() if v2_active else _EMPTY,
            market_history=market_raw.copy(),
            regulation_history=regulation_clean,
            mainline_cycle_history=mainline_cycle_history,
            mainline_cycle_by_date=mainline_cycle_by_date,
            v2_active=v2_active,
            theme_end_by_id=theme_end_by_id,
            theme_end_by_name=theme_end_by_name,
        )

    # -- 访问 ---------------------------------------------------------
    def bar(self, date: str, code: str) -> dict | None:
        return self.bars_by_date.get(str(date)[:10], {}).get(str(code))

    def auction(self, date: str, code: str) -> dict | None:
        return self.auction_by_date.get(str(date)[:10], {}).get(str(code))

    def is_trade_forbidden(self, date: str, code: str) -> bool:
        """监管股禁买（as-of）：只读 date 当日监管行，再退回定位行，禁止未来数据。"""
        day = str(date)[:10]
        target = str(code).strip()
        for frame in (
            self.regulation_by_date.get(day),
            self.identity_by_date.get(day),
        ):
            if frame is None or frame.empty or "code" not in frame.columns:
                continue
            hit = frame[frame["code"].astype(str) == target]
            if hit.empty:
                continue
            row = hit.iloc[0]
            if _flag(row.get("trade_forbidden")) or _flag(row.get("is_black_room")):
                return True
            if _text(row.get("reg_state")) in _FORBIDDEN_STATES:
                return True
        return False

    def theme_ended(self, theme: str, date: str) -> bool:
        """题材是否处于终结窗口（end_date ≤ date ≤ exit_only_until）；名称或 ID 均可命中。"""
        key = _text(theme)
        if not key:
            return False
        target = str(date)[:10]
        windows = self.theme_end_by_id.get(key, []) + self.theme_end_by_name.get(key, [])
        return any(end and end <= target <= (until or end) for end, until in windows)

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
        if self.v2_active:
            theme_v2 = self.theme_v2_by_date.get(date, _EMPTY)
            theme_roles = self.theme_roles_by_date.get(date, _EMPTY)
            mainline = self.mainline_by_date.get(date, _EMPTY)
            lifecycle = self.lifecycle_by_date.get(date, _EMPTY)
            membership = self.membership_by_date.get(date, _EMPTY)
        else:
            theme_v2 = theme_roles = mainline = lifecycle = membership = _EMPTY
        index_returns = {
            str(row["date"])[:10]: float(row.get("pct_chg") or 0.0)
            for row in self.index.to_dict("records")
        } if self.index is not None and not self.index.empty else {}
        strength_history = self.theme_strength_history
        if strength_history is not None and not strength_history.empty:
            strength_history = strength_history[
                strength_history["date"].astype(str).str[:10] <= date
            ]
        else:
            strength_history = _EMPTY
        mainline_cycle = self.mainline_cycle_by_date.get(date, {})
        mainline_cycle_history = self.mainline_cycle_history
        if mainline_cycle_history is not None and not mainline_cycle_history.empty:
            mainline_cycle_history = mainline_cycle_history[
                mainline_cycle_history["date"].astype(str).str[:10] <= date
            ]
        else:
            mainline_cycle_history = _EMPTY
        # 情绪闸门：market 只保留最近 21 个交易日，监管历史保留 date<=T 全段
        market_history = self.market_history
        if (
            market_history is not None
            and not market_history.empty
            and "date" in market_history.columns
        ):
            market_history = market_history[
                market_history["date"].astype(str).str[:10] <= date
            ].tail(21)
        else:
            market_history = _EMPTY
        regulation_history = self.regulation_history
        if (
            regulation_history is not None
            and not regulation_history.empty
            and "date" in regulation_history.columns
        ):
            regulation_history = regulation_history[
                regulation_history["date"].astype(str).str[:10] <= date
            ]
        else:
            regulation_history = _EMPTY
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
            five_minutes_fn=partial(self.five_minutes, date),
            theme_v2=theme_v2,
            theme_roles=theme_roles,
            mainline=mainline,
            lifecycle=lifecycle,
            membership=membership,
            catchup=self.catchup_by_date.get(date, _EMPTY),
            index_returns=index_returns,
            identity=self.identity_by_date.get(date, _EMPTY),
            theme_end=self.theme_end_by_date.get(date, _EMPTY),
            regulation=self.regulation_by_date.get(date, _EMPTY),
            theme_strength_history=strength_history,
            market_history=market_history,
            relay_ladders=({d: v for d, v in self.relay_ladders.items() if d <= date}
                           if self.relay_ladders is not None else None),
            regulation_history=regulation_history,
            mainline_cycle=mainline_cycle,
            mainline_cycle_history=mainline_cycle_history,
        )
