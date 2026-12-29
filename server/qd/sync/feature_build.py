"""特征流水线：日线 → 涨停特征 → 个股/题材 → 锚定 → 市场情绪 → regime → 阶段。"""

from __future__ import annotations

import datetime as dt

import pandas as pd

from qd.features.anchor import compute_anchors
from qd.features.cycle import build_market_stages
from qd.features.ladder import THEME_COLS, compute_concept_theme_daily, compute_theme_daily
from qd.features.limit import add_limit_fields
from qd.features.sentiment import build_market_daily
from qd.features.stock import add_stock_fields, attach_anchor_relations
from qd.features.theme_cycle import enrich_theme_cycle
from qd.features.theme_membership import load_membership, primary_theme_map
from qd.learn.regime import compute_regime
from qd.logging import get_logger
from qd.store.db import Database
from qd.store.repository import Repository
from qd.sync.theme_index import fill_equal_weight_index, load_theme_index
from qd.utils.calendar import to_date

log = get_logger("sync.feature_build")

STOCK_COLS = [
    "date", "code", "name", "close", "open", "high", "low", "preclose", "pct_chg",
    "amount", "turnover", "boards", "is_zt", "is_dt", "is_broken", "is_one_word",
    "zt_5d", "zt_10d", "theme", "theme_primary", "industry", "theme_source", "anchor_relation",
    "anchor_alignment", "anchor_risk", "seal_quality", "auction_pct",
    "auction_amount_ratio", "is_st",
    "official_seal_amount", "official_first_seal", "official_boards",
    "official_broken_times", "pool_quality",
]
ANCHOR_COLS = ["date", "code", "role", "boards", "state", "ret", "is_zt", "broken"]
REGIME_COLS = [
    "date", "height_center_20", "height_center_60", "height_ratio",
    "zt_center_20", "zt_center_60", "zt_ratio",
    "premium_center_20", "premium_center_60", "premium_ratio",
    "dt_center_60", "broken_center_60",
    "height_state", "amount_state", "premium_state",
    "ewma_height", "ewma_zt", "ewma_premium",
]
MARKET_COLS = [
    "date", "zt_count", "dt_count", "broken_count", "seal_rate", "broken_rate",
    "up_count", "down_count", "flat_count", "total_amount",
    "zt_1_count", "zt_2_count", "zt_3_count", "zt_4plus_count",
    "max_board", "avg_board", "high_board_count",
    "prev_zt_avg_ret", "prev_zt_median_ret", "prev_zt_up_ratio", "prev_zt_big_loss_ratio",
    "promotion_rate_all", "promotion_1to2", "promotion_2to3", "promotion_3to4plus",
    "first_board_premium", "high_board_promotion", "prev_broken_repair_rate",
    "index_ret", "index_amount", "limit_amount_ratio", "amount_chg_5d",
    "theme_top_concentration", "theme_hhi", "theme_count_ge3",
    "theme_regime", "mainline_theme", "mainline_state", "first_board_ratio", "rotation_flag",
    "concept_regime", "concept_mainline_theme", "concept_rotation_flag",
    "assist_score", "theme_leader_break_count",
    "anchor_code", "anchor_boards", "anchor_is_zt", "anchor_broken",
    "anchor_state", "anchor_ret", "anchor_amount_chg", "max_board_drop",
    "prev_anchor_code", "prev_anchor_state",
    "heat", "stage", "raw_stage", "stage_stable", "stage_score",
    "confidence", "position_suggestion", "evidence_json",
]


WARMUP_DAYS = 120
WARMUP_FALLBACK_DAYS = 180


def _fit(df: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    out = pd.DataFrame(index=df.index)
    for col in cols:
        out[col] = df[col] if col in df.columns else None
    return out.reset_index(drop=True)


def warmup_start(start: str, calendar: list[str] | None, warmup_days: int = WARMUP_DAYS) -> str:
    """返回加载日线的起点：start 之前最近 warmup_days 个交易日。

    日历中 start 之前的交易日不足 warmup_days 时，退回 start 往前 180 个自然日，
    保证连板/分位/regime 仍有足够历史样本。
    """
    start_iso = to_date(start).isoformat()
    if warmup_days <= 0:
        return start_iso
    target = to_date(start)
    earlier = sorted({to_date(d).isoformat() for d in (calendar or []) if to_date(d) < target})
    if len(earlier) >= warmup_days:
        return earlier[-warmup_days]
    return (target - dt.timedelta(days=WARMUP_FALLBACK_DAYS)).isoformat()


def _between(df: pd.DataFrame | None, start: str, end: str) -> pd.DataFrame:
    """裁剪为 date ∈ [start, end]，派生表写库前统一调用。"""
    if df is None or df.empty or "date" not in df.columns:
        return pd.DataFrame() if df is None else df
    dates = df["date"].astype(str).str[:10]
    keep = (dates >= to_date(start).isoformat()) & (dates <= to_date(end).isoformat())
    return df[keep].reset_index(drop=True)


def _write_table(
    db: Database,
    table: str,
    frame: pd.DataFrame,
    cols: list[str],
    start: str,
    end: str,
) -> int:
    """只替换目标区间：先删除 [start, end] 旧行，再幂等 upsert，避免旧值残留。"""
    start_iso, end_iso = to_date(start).isoformat(), to_date(end).isoformat()
    subset = _between(frame, start, end)
    db.execute(f"DELETE FROM {table} WHERE date BETWEEN ? AND ?", (start_iso, end_iso))
    if subset.empty:
        return 0
    return db.upsert(table, _fit(subset, cols), cols)


def attach_official_pool(features: pd.DataFrame, db: Database, start: str, end: str) -> pd.DataFrame:
    """按 date+code 左连接窗口内官方涨停池，补充仅用于计算的封板质量列。"""
    if features.empty:
        return features.copy()
    cols = ["date", "code", "boards", "seal_amount", "first_seal_time", "broken_times", "quality"]
    pool = db.query(
        "SELECT date, code, boards, seal_amount, first_seal_time, broken_times, quality "
        "FROM zt_pool WHERE date BETWEEN ? AND ?",
        (to_date(start).isoformat(), to_date(end).isoformat()),
    )
    if pool.empty:
        return features.copy()
    pool = pool[cols].copy()
    pool["date"] = pool["date"].astype(str).str[:10]
    pool["code"] = pool["code"].astype(str).str.zfill(6)
    pool = pool.rename(
        columns={
            "boards": "official_boards",
            "seal_amount": "official_seal_amount",
            "first_seal_time": "official_first_seal",
            "broken_times": "official_broken_times",
            "quality": "pool_quality",
        }
    )
    df = features.copy()
    df["date"] = df["date"].astype(str).str[:10]
    df["code"] = df["code"].astype(str).str.zfill(6)
    df = df.drop(
        columns=[c for c in ("official_boards", "official_seal_amount", "official_first_seal",
                             "official_broken_times", "pool_quality") if c in df.columns],
        errors="ignore",
    )
    return df.merge(pool, on=["date", "code"], how="left")


def filter_universe(
    bars: pd.DataFrame,
    basic: pd.DataFrame,
    universe: dict,
    calendar: list[str] | None = None,
) -> pd.DataFrame:
    """按配置剔除 ST/退市/北交所/上市不足 N 日，并去掉停牌日。"""
    if bars.empty:
        return bars.copy()
    df = bars.copy()
    df["date"] = df["date"].astype(str).str[:10]
    df["code"] = df["code"].astype(str).str.zfill(6)
    if basic is not None and not basic.empty:
        info = basic[["code", "name", "board", "industry", "list_date", "out_date"]].drop_duplicates("code")
        df = df.merge(info, on="code", how="left", suffixes=("", "_basic"))
    else:
        for col in ("name", "board", "industry", "list_date", "out_date"):
            if col not in df.columns:
                df[col] = ""

    include = set(universe.get("include_boards") or ["sh", "sz", "cy", "kc"])
    if "board" in df.columns:
        df = df[df["board"].fillna("").isin(include)]
    if universe.get("exclude_bj", True):
        df = df[~df["code"].map(lambda c: c.startswith(("4", "8", "92")))]
    if universe.get("exclude_st", True) and "is_st" in df.columns:
        df = df[~df["is_st"].fillna(False).astype(bool)]
    if "trade_status" in df.columns:
        df = df[df["trade_status"].astype(str).ne("suspended")]

    if universe.get("exclude_delisted", True) and "out_date" in df.columns:
        out_date = df["out_date"].fillna("").astype(str).str[:10]
        df = df[(out_date == "") | (df["date"] <= out_date)]

    min_days = int(universe.get("min_list_days") or 0)
    if min_days > 0 and "list_date" in df.columns:
        cal = calendar or sorted(df["date"].unique().tolist())
        idx = {str(d)[:10]: i for i, d in enumerate(cal)}
        list_idx = df["list_date"].fillna("").astype(str).str[:10].map(lambda d: idx.get(d))
        date_idx = df["date"].map(idx.get)
        keep = list_idx.isna() | (date_idx - list_idx >= min_days)
        df = df[keep]
    return df.reset_index(drop=True)


def attach_theme_primary(features: pd.DataFrame, membership: pd.DataFrame | None) -> pd.DataFrame:
    """为个股补充兼容旧策略的单一主题材 ``theme_primary``。

    概念优先（``source=eastmoney`` 的概念板块），没有概念归属的股票退回
    ``features["theme"]``（行业映射），保证旧策略仍能按单字段读取题材。
    """
    if features is None or features.empty:
        return pd.DataFrame() if features is None else features.copy()
    df = features.copy()
    df["code"] = df["code"].astype(str).str.zfill(6)
    mapping = primary_theme_map(membership)
    picked = df["code"].map(lambda code: mapping.get(str(code), {}) or {})
    theme = picked.map(lambda item: str(item.get("theme") or ""))
    source = picked.map(lambda item: str(item.get("theme_source") or ""))
    code = picked.map(lambda item: str(item.get("theme_code") or ""))
    concept = source.ne("industry") & code.ne("") & theme.ne("")
    fallback = (
        df["theme"].fillna("").astype(str)
        if "theme" in df.columns
        else df.get("industry", pd.Series("", index=df.index)).fillna("").astype(str)
    )
    df["theme_primary"] = theme.where(concept, fallback)
    df["theme_primary"] = df["theme_primary"].where(df["theme_primary"].ne(""), "未分类")
    return df


def _industry_theme_daily(features: pd.DataFrame, themes: dict) -> pd.DataFrame:
    """行业口径题材日线，并补齐 theme_code/theme_source/quality 供合并使用。"""
    daily = compute_theme_daily(features, themes)
    if daily is None or daily.empty:
        return pd.DataFrame()
    out = daily.copy()
    out["theme_code"] = ["IND_" + str(theme) for theme in out["theme"]]
    out["theme_source"] = "industry"
    out["quality"] = "industry"
    return out


def combine_theme_daily(concept_daily: pd.DataFrame | None, industry_daily: pd.DataFrame | None) -> pd.DataFrame:
    """合并概念与行业题材日线：概念行在前，同 ``(date, theme)`` 时概念优先。"""
    frames = [f for f in (concept_daily, industry_daily) if f is not None and not f.empty]
    if not frames:
        return pd.DataFrame()
    out = pd.concat(frames, ignore_index=True, sort=False)
    out["date"] = out["date"].astype(str).str[:10]
    out = out.drop_duplicates(["date", "theme"], keep="first")
    return out.sort_values(["date", "theme"], kind="stable").reset_index(drop=True)


def _active_theme_codes(db: Database) -> set[str]:
    """读取启用中的概念板块代码；注册表缺失或为空时返回空集（表示不过滤）。"""
    try:
        rows = db.query("SELECT theme_code FROM theme_registry WHERE is_active = TRUE")
    except Exception:  # noqa: BLE001 - 表缺失/查询失败时退回不过滤
        return set()
    if rows is None or rows.empty:
        return set()
    return {str(code).strip() for code in rows["theme_code"].tolist() if str(code).strip()}


def build_features(
    db: Database,
    cfg: dict,
    start: str = "1990-01-01",
    end: str = "2999-12-31",
    index_code: str = "sh000001",
    warmup_days: int = WARMUP_DAYS,
    theme_v2: bool = False,
) -> dict:
    """构建全部派生特征并写入数据库，返回目标区间各表行数。

    无论 start/end 是单日还是区间，都会先加载 start 之前 warmup_days 个交易日
    的日线，让连板、滚动分位、regime 与情绪阶段基于完整历史计算；
    所有派生表写库前统一裁剪为 date ∈ [start, end]；
    ``theme_v2=True`` 时在旧派生表写完后额外重建 v2 题材强度与归属。
    """
    repo = Repository(db)
    basic = repo.stock_basic()
    calendar = repo.calendar()
    load_start = warmup_start(start, calendar, warmup_days)
    bars = repo.bars(load_start, end)
    if bars.empty:
        raise ValueError("daily_bars 为空，请先执行 sync-basic / sync-history")
    if basic.empty:
        log.warning("stock_basic 为空，将缺少行业与 ST 信息")

    bars = filter_universe(bars, basic, cfg.get("universe", {}), calendar)
    if bars.empty:
        raise ValueError("过滤后无可用日线，请检查 universe 配置")
    log.info(
        "特征构建窗口 %s ~ %s（目标 %s ~ %s），输入 %s 行，%s 只股票",
        load_start,
        to_date(end).isoformat(),
        to_date(start).isoformat(),
        to_date(end).isoformat(),
        len(bars),
        bars["code"].nunique(),
    )

    features = add_limit_fields(bars, basic)
    features = attach_official_pool(features, db, load_start, to_date(end).isoformat())
    features = add_stock_fields(features, cfg.get("themes", {}))

    # 多标签题材归属：概念板块优先，行业映射兜底；概念失败不阻塞旧口径
    membership = load_membership(db, cfg)
    active_codes = _active_theme_codes(db)
    features = attach_theme_primary(features, membership)
    industry_daily = _industry_theme_daily(features, cfg.get("themes", {}))
    try:
        concept_daily = compute_concept_theme_daily(features, membership, active_codes)
    except Exception as exc:  # noqa: BLE001 - 概念数据异常时保留行业行
        log.warning("概念题材日线聚合失败，跳过 concept 行: %s", exc)
        concept_daily = pd.DataFrame()
    theme_daily = combine_theme_daily(concept_daily, industry_daily)

    anchors, market_anchors = compute_anchors(features)
    features = attach_anchor_relations(features, theme_daily, market_anchors, anchors)
    index_bars = repo.db.query(
        "SELECT * FROM index_bars WHERE code = ? AND date BETWEEN ? AND ? ORDER BY date",
        (index_code, load_start, to_date(end).isoformat()),
    )
    market = build_market_daily(features, theme_daily, market_anchors, anchors, index_bars)

    learn = cfg.get("learn", {}).get("regime", {})
    regime = compute_regime(
        market,
        short=int(learn.get("short_window", 20)),
        long=int(learn.get("long_window", 60)),
        ewma_halflife=tuple(learn.get("ewma_halflife", [10, 20])),
        thresholds=tuple(learn.get("height_ratio_threshold", [0.85, 1.15])),
    )
    market = build_market_stages(market, regime, cfg.get("risk", {}).get("stage_position_cap", {}))

    # 板块指数与六阶段周期：始终补齐缺失日期，已有官方/等权指数不覆盖
    end_iso = to_date(end).isoformat()
    try:
        fill_equal_weight_index(
            db, cfg, load_start, end_iso, membership=membership, features=features
        )
    except Exception as exc:  # noqa: BLE001 - 指数回补失败时周期字段退化为涨停强度口径
        log.warning("板块等权指数回补失败: %s", exc)
    theme_index = load_theme_index(db, load_start, end_iso)
    theme_daily = enrich_theme_cycle(
        theme_daily,
        theme_index,
        index_bars,
        market,
        cfg.get("risk", {}).get("stage_position_cap", {}),
    )

    counts = {
        "stock_daily_features": _write_table(
            db, "stock_daily_features", features, STOCK_COLS, start, end
        ),
        "theme_daily": _write_table(db, "theme_daily", theme_daily, THEME_COLS, start, end),
        "anchor_history": _write_table(db, "anchor_history", anchors, ANCHOR_COLS, start, end),
        "regime_daily": _write_table(db, "regime_daily", regime, REGIME_COLS, start, end),
        "market_daily": _write_table(db, "market_daily", market, MARKET_COLS, start, end),
    }
    log.info("特征写入完成: %s", counts)
    # 每日情绪校准快照：依赖已落库的 market_daily/个股特征，单日失败只跳过该日
    try:
        from qd.learn.sentiment_calibration import build_snapshot, persist_snapshot

        start_iso = to_date(start).isoformat()
        snapshot_count = 0
        if "date" in market.columns:
            snapshot_dates = sorted(
                {
                    str(value)[:10]
                    for value in market["date"].tolist()
                    if start_iso <= str(value)[:10] <= end_iso
                }
            )
            for day in snapshot_dates:
                try:
                    persist_snapshot(db, build_snapshot(db, cfg, day))
                    snapshot_count += 1
                except Exception as exc:  # noqa: BLE001 - 单日快照失败不阻塞主流程
                    log.warning("情绪校准快照失败 %s: %s", day, exc)
        log.info("情绪校准快照写入 %d 天", snapshot_count)
    except Exception as exc:  # noqa: BLE001 - 快照模块不可用时保留原特征结果
        log.warning("情绪校准快照生成失败: %s", exc)
    if theme_v2:
        # v2 题材重建只读写新表，失败不阻塞旧 theme_daily 流程
        try:
            from qd.features.theme_rebuild import rebuild_theme_v2

            v2 = rebuild_theme_v2(db, cfg, start, end)
            counts["theme_strength_daily"] = v2["theme_strength_daily"]
            counts["theme_membership_daily"] = v2["theme_membership_daily"]
            log.info("题材 v2 写入完成: %s", v2)
        except Exception as exc:  # noqa: BLE001 - v2 失败不影响旧特征
            log.warning("题材 v2 重建失败（旧特征已写入）: %s", exc)
    return counts
