"""概念题材同步编排：板块注册表、当前成分、板块指数日线。"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import pandas as pd

from qd.logging import get_logger
from qd.providers import concept_boards
from qd.utils.calendar import now_cn

log = get_logger("sync.theme")

REGISTRY_COLS = ["theme_code", "theme_name", "source", "is_active", "member_count", "updated_at"]
MEMBERSHIP_COLS = ["code", "theme_code", "theme_name", "source", "is_primary", "quality", "as_of"]
INDEX_COLS = [
    "theme_code", "date", "open", "high", "low", "close",
    "pct_chg", "amount", "turnover", "source", "quality",
]


def _concept_cfg(cfg: dict[str, Any] | None) -> dict[str, Any]:
    value = (cfg or {}).get("concept")
    return value if isinstance(value, dict) else {}


def _cache_dir(cfg: dict[str, Any] | None) -> str | None:
    return _concept_cfg(cfg).get("cache_dir") or None


def _interval(cfg: dict[str, Any] | None) -> float:
    try:
        return max(0.0, float(_concept_cfg(cfg).get("request_interval", 0.2)))
    except (TypeError, ValueError):
        return 0.2


def _cfg_int(cfg: dict[str, Any] | None, key: str, default: int) -> int:
    try:
        return int(_concept_cfg(cfg).get(key, default))
    except (TypeError, ValueError):
        return default


def _active_mask(boards: pd.DataFrame, cfg: dict[str, Any] | None) -> pd.Series:
    """宽泛风格/指数/事件类板块不活跃：成分数超界或名称命中排除关键词。"""
    min_members = _cfg_int(cfg, "min_members", 8)
    max_members = _cfg_int(cfg, "max_members", 1000)
    keywords = [
        str(k).upper()
        for k in (_concept_cfg(cfg).get("exclude_keywords") or [])
        if str(k).strip()
    ]
    counts = pd.to_numeric(boards["member_count"], errors="coerce").fillna(0)
    names = boards["theme_name"].astype(str).str.upper()
    mask = (counts >= min_members) & (counts <= max_members)
    for keyword in keywords:
        mask &= ~names.str.contains(keyword, regex=False)
    return mask


def sync_theme_registry(db, cfg, ak=None) -> int:
    """同步东财概念板块列表到 theme_registry，并标记真正可用的概念板块。"""
    if not _concept_cfg(cfg).get("enabled", True):
        log.info("concept 配置未启用，跳过板块注册表同步")
        return 0

    boards = concept_boards.concept_list(ak=ak, cache_dir=_cache_dir(cfg))
    if boards.empty:
        log.warning("概念板块列表为空")
        return 0

    out = boards.copy()
    out["is_active"] = _active_mask(boards, cfg).astype(bool)
    out["updated_at"] = now_cn().strftime("%Y-%m-%d %H:%M:%S")
    out = out[REGISTRY_COLS]
    log.info("概念板块注册表: active=%d / total=%d", int(out["is_active"].sum()), len(out))
    return db.upsert("theme_registry", out, REGISTRY_COLS)


def _replace_members(db, code: str, frame: pd.DataFrame, as_of: str) -> int:
    if frame.empty or not frame["theme_code"].eq(code).all():
        raise ValueError("成分为空或板块代码不符")
    data = frame.assign(is_primary=False, quality="snapshot", as_of=as_of)
    data = data[MEMBERSHIP_COLS].copy()
    if "reason" in frame:
        data["concept_reason"] = frame["reason"]
    # 成分是当前快照。仅 upsert 会让已经移出板块的股票继续参与排名。
    with db.transaction() as conn:
        conn.register("_members", data)
        conn.execute(
            "DELETE FROM stock_theme_membership WHERE theme_code = ? AND source = 'eastmoney'",
            (code,),
        )
        conn.execute("INSERT INTO stock_theme_membership BY NAME SELECT * FROM _members")
    return len(data)


def sync_theme_members(
    db, cfg, ak=None, limit: int = 0, *,
    include_inactive: bool = False,
    progress: Callable[[dict], None] | None = None,
) -> int:
    """默认只同步启用的板块。找龙头可显式包含全部板块，不改变策略筛选。"""
    if not _concept_cfg(cfg).get("enabled", True):
        log.info("concept 配置未启用，跳过概念成分同步")
        return 0

    where = "" if include_inactive else "WHERE is_active = TRUE"
    boards = db.query(f"SELECT theme_code, theme_name FROM theme_registry {where} ORDER BY theme_code")
    if boards.empty:
        log.warning("theme_registry 为空，请先执行 sync-theme-registry")
        return 0
    if limit and limit > 0:
        boards = boards.head(int(limit))

    cache_dir = _cache_dir(cfg)
    as_of = now_cn().date().isoformat()
    interval = _interval(cfg) if ak is not None else 0
    if ak is None:
        groups = concept_boards.concept_snapshot(cache_dir).groupby("theme_code")

    written = failed = 0
    for idx, row in enumerate(boards.itertuples(index=False), start=1):
        code = str(row.theme_code)
        name = str(row.theme_name)
        try:
            if ak is None:
                frame = groups.get_group(code)
            else:
                frame = concept_boards.concept_members(name, theme_code=code, ak=ak, cache_dir=cache_dir)
            written += _replace_members(db, code, frame, as_of)
        except Exception as exc:  # noqa: BLE001 - 单板块失败不影响其余板块
            log.warning("概念成分同步失败 %s(%s): %s", name, code, exc)
            failed += 1
        if progress:
            progress({"done": idx, "total": len(boards), "failed": failed})
        if interval and idx < len(boards):
            time.sleep(interval)
    return written


def sync_theme_index(
    db,
    cfg,
    start: str = "2023-01-01",
    end: str = "latest",
    max_boards: int = 0,
    only_active: bool = False,
    ak=None,
) -> dict:
    """按板块拉取指数日线并写入 theme_index_daily；单板块失败继续。"""
    concept_cfg = _concept_cfg(cfg)
    start = start or concept_cfg.get("history_start", "2023-01-01")
    if str(end).lower() in ("", "latest"):
        end = now_cn().date().isoformat()

    sql = "SELECT theme_code, theme_name FROM theme_registry"
    if only_active:
        sql += " WHERE is_active = TRUE"
    sql += " ORDER BY theme_code"
    boards = db.query(sql)
    if boards.empty:
        log.warning("theme_registry 为空，请先执行 sync-theme-registry")
        return {"written": 0, "boards": 0, "failed": []}

    try:
        effective_max = int(max_boards or 0) or int(concept_cfg.get("max_boards") or 0)
    except (TypeError, ValueError):
        effective_max = 0
    if effective_max > 0:
        boards = boards.head(effective_max)

    cache_dir = _cache_dir(cfg)
    interval = _interval(cfg)
    failed: list[str] = []
    frames: list[pd.DataFrame] = []
    records = boards.to_dict("records")

    for idx, row in enumerate(records):
        name = str(row["theme_name"])
        code = str(row["theme_code"])
        try:
            frame = concept_boards.concept_history(
                name, start, end, theme_code=code, ak=ak, cache_dir=cache_dir
            )
        except Exception as exc:  # noqa: BLE001 - 失败板块计入 failed 后继续
            log.warning("板块指数同步失败 %s(%s): %s", name, code, exc)
            failed.append(name)
            frame = pd.DataFrame()
        if frame.empty:
            if name not in failed:
                log.warning("板块指数无数据 %s(%s)", name, code)
                failed.append(name)
        else:
            frames.append(frame[INDEX_COLS])
        if interval and idx < len(records) - 1:
            time.sleep(interval)

    if not frames:
        return {"written": 0, "boards": len(records), "failed": failed}

    # 一次性批量写入，减少与 API/调度器争抢 DuckDB 写锁的时间；
    # 若仍遇到文件占用，做指数退避重试，避免整轮网络抓取白跑。
    batch = pd.concat(frames, ignore_index=True)
    written = 0
    last_error: Exception | None = None
    for attempt in range(6):
        try:
            written = db.upsert("theme_index_daily", batch, INDEX_COLS)
            last_error = None
            break
        except Exception as exc:  # noqa: BLE001 - DuckDB 文件占用可重试
            last_error = exc
            wait = 2.0 * (attempt + 1)
            log.warning("板块指数写入被占用，%s 秒后重试（%s/6）: %s", wait, attempt + 1, exc)
            time.sleep(wait)
    if last_error is not None:
        raise last_error
    return {"written": written, "boards": len(records), "failed": failed}


def refresh_theme_cycle(db, cfg, start: str = "2023-01-01", end: str = "latest") -> int:
    """只重算 theme_daily 的板块指数/RS/热度分位/六阶段，不重跑个股特征。

    用于调整活跃板块黑名单、周期阈值后快速刷新，避免全量 build-features。
    """
    from qd.features.ladder import THEME_COLS
    from qd.features.theme_cycle import enrich_theme_cycle

    if str(end).lower() in ("", "latest"):
        latest = db.query("SELECT MAX(date) AS date FROM market_daily")
        end = "" if latest.empty else str(latest.iloc[0]["date"])[:10]
    start, end = str(start)[:10], str(end)[:10]
    if not end:
        return 0

    theme = db.query(
        "SELECT * FROM theme_daily WHERE date BETWEEN ? AND ?", (start, end)
    )
    if theme.empty:
        log.warning("refresh_theme_cycle: %s ~ %s 无 theme_daily 数据", start, end)
        return 0

    theme_index = db.query(
        "SELECT theme_code, date, close, pct_chg FROM theme_index_daily "
        "WHERE date BETWEEN ? AND ?",
        (start, end),
    )
    index_bars = db.query(
        "SELECT date, close, pct_chg FROM index_bars "
        "WHERE code = 'sh000001' AND date BETWEEN ? AND ?",
        (start, end),
    )
    market = db.query(
        "SELECT date, zt_count FROM market_daily WHERE date BETWEEN ? AND ?",
        (start, end),
    )
    caps = ((cfg or {}).get("risk", {}) or {}).get("stage_position_cap", {}) or {}
    out = enrich_theme_cycle(theme, theme_index, index_bars, market, caps)
    if out.empty:
        return 0
    written = db.upsert("theme_daily", out[THEME_COLS], THEME_COLS)
    refresh_concept_regime(db)
    return written


def refresh_concept_regime(db) -> int:
    """用当前 concept theme_daily 重算 market_daily 的三个 concept_* 字段。

    `theme_regime/mainline_theme/rotation_flag` 保持旧行业口径不动；
    只更新 concept_regime / concept_mainline_theme / concept_rotation_flag。
    """
    from qd.features.sentiment import _theme_effects
    from qd.sync.feature_build import MARKET_COLS

    market = db.query("SELECT * FROM market_daily ORDER BY date")
    if market.empty:
        return 0
    themes = db.query(
        "SELECT date, theme, theme_state, theme_days, zt_count, heat, zt_1, "
        "assist_score, leader_code FROM theme_daily "
        "WHERE theme_source = 'concept' ORDER BY date"
    )
    by_date = {str(d)[:10]: g for d, g in themes.groupby("date", sort=True)} if not themes.empty else {}

    rows = []
    prev_td = None
    top_hist: list[str] = []
    empty_features = pd.DataFrame()
    for _, m in market.iterrows():
        day = str(m["date"])[:10]
        td = by_date.get(day)
        top = ""
        if td is not None and not td.empty:
            live = td[td["zt_count"].astype(float) > 0]
            if not live.empty:
                top = str(live.sort_values("zt_count", ascending=False).iloc[0]["theme"])
        recent = top_hist[-3:] + [top]
        switches = sum(1 for a, b in zip(recent, recent[1:]) if a != b)
        effects = _theme_effects(td, prev_td, int(m.get("zt_count") or 0), empty_features, switches)
        row = m.to_dict()
        row["concept_regime"] = effects["theme_regime"]
        row["concept_mainline_theme"] = str(effects["mainline_theme"] or "").split("#", 1)[0]
        row["concept_rotation_flag"] = bool(effects["rotation_flag"])
        rows.append(row)
        top_hist.append(top)
        prev_td = td

    out = pd.DataFrame(rows)
    for col in MARKET_COLS:
        if col not in out.columns:
            out[col] = None
    return db.upsert("market_daily", out[MARKET_COLS], MARKET_COLS)


def prune_inactive_concept_themes(db, cfg) -> int:
    """删除已停用概念板块的历史 theme_daily 行，保留行业题材行。"""
    active = db.query("SELECT theme_code FROM theme_registry WHERE is_active = TRUE")
    if active.empty:
        return 0
    codes = [str(code) for code in active["theme_code"].tolist() if str(code).strip()]
    if not codes:
        return 0
    ph = ",".join("?" for _ in codes)
    before = db.query(
        "SELECT COUNT(*) AS n FROM theme_daily WHERE theme_source = 'concept'"
    )
    db.execute(
        f"DELETE FROM theme_daily WHERE theme_source = 'concept' "
        f"AND theme_code NOT IN ({ph})",
        codes,
    )
    after = db.query(
        "SELECT COUNT(*) AS n FROM theme_daily WHERE theme_source = 'concept'"
    )
    removed = int(before.iloc[0]["n"] or 0) - int(after.iloc[0]["n"] or 0)
    log.info("停用概念板块清理: 删除 %s 行", removed)
    return removed
