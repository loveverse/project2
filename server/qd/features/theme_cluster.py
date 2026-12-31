"""题材簇：同花顺涨停复盘式动态分类与簇级强度。

口径：
- 当日按同花顺涨停原因复盘归因（``theme_review.classify_frame``），归因结果即一级分组；
  当日家数低于 ``min_zt`` 的分类并入「其他概念」，次日家数回升可重新成组。
- 不再构建固定 L1/L2 题材树，也不生成合成父级或子题材。
- 周期复用 ``theme_cycle``，按复盘分类统计；状态复用 ``ladder.classify_theme_state``。
- 当日缺少日线特征时改用盘中快照还原涨停股，并在返回中标记 ``live`` / ``data_time``。
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

from qd.config import CONFIG_DIR
from qd.features.ladder import classify_theme_state
from qd.features.theme_review import FALLBACK, classify_frame, classify_row, fold_categories
from qd.features.theme_taxonomy import load_taxonomy

STATE_PRIORITY = {
    "大主线": 0, "小主线": 1, "首板潮": 2, "分歧": 3, "退潮": 4, "普通": 5, "沉寂": 6,
}
RADAR_STATES = ("首板潮", "小主线", "大主线", "退潮")
STREAK_MIN_ZT = 5

# 运行周期口径：
# - 当日涨停 ≥ 2 家视为活跃；
# - 连续 3 个交易日不活跃（trailing > CYCLE_MAX_GAP）视为周期结束；
# - 周期累计涨停 ≥ 5 家才认定为有效周期，避免偶发 1-2 家造成噪声分组。
CYCLE_WINDOW = 20
CYCLE_ACTIVE_MIN_ZT = 2
CYCLE_START_MIN_ZT = 3
CYCLE_MAX_GAP = 2
CYCLE_MIN_TOTAL_ZT = 5
CYCLE_MIN_PEAK_ZT = 5
# 周期起点回填：活跃段前一/两日的 fresh 首板，若其后 5 个交易日内家数达到该值，
# 则把周期起点前移到该首板日（机器人 2026-10-16 大业股份首板即为此情形）。
CYCLE_BACKFILL_MIN_ZT = 5
STAGE_MIN_HEIGHT = 3
STAGE_LABELS = ("一阶段", "二阶段", "三阶段", "四阶段", "五阶段", "六阶段")

_PARENT_CACHE: dict[str, str] | None = None
_TAXONOMY = None


def _load_parents() -> dict[str, str]:
    global _PARENT_CACHE
    if _PARENT_CACHE is not None:
        return _PARENT_CACHE
    path = CONFIG_DIR / "theme_parent.yaml"
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001 - 配置缺失时退回分类体系
        data = {}
    parents = data.get("parents") or {}
    _PARENT_CACHE = {
        str(key).strip(): str(value).strip()
        for key, value in parents.items()
        if str(key).strip() and str(value).strip()
    }
    return _PARENT_CACHE


def _taxonomy():
    global _TAXONOMY
    if _TAXONOMY is None:
        _TAXONOMY = load_taxonomy()
    return _TAXONOMY


def canonical_theme(name: Any) -> tuple[str, bool]:
    """题材名归一化为分类体系名称；返回 ``(名称, 是否风格标签)``。"""
    text = str(name or "").strip()
    if not text:
        return "", False
    if len(text) > 2 and text[0] in "“\"'‘" and text[-1] in "”\"'’":
        # 同花顺的“名称包含”类标签（如 “东方”）不是题材，交由行业兜底。
        return "", False
    resolved = _taxonomy().resolve(text)
    if resolved.get("is_style"):
        return "", True
    canonical = str(resolved.get("theme_name") or text).strip()
    if "#" in canonical:
        canonical = canonical.split("#", 1)[0].strip()
    return canonical, False


def parent_of(theme: str) -> str:
    """题材父级：显式配置 > 包含匹配 > 分类体系。"""
    text = str(theme or "").strip()
    if not text:
        return ""
    parents = _load_parents()
    if text in parents:
        return parents[text]
    for key, parent in parents.items():
        if key and key != text and key in text:
            return parent
    rule = _taxonomy().by_name.get(text)
    if rule is not None and getattr(rule, "parent", ""):
        return str(rule.parent)
    return ""


_HOT_CACHE: dict[tuple[str, str], dict[str, str]] = {}
_ZT_CACHE: dict[tuple[str, str], pd.DataFrame] = {}


def _hot_theme_map(db, date: str, codes: list[str] | None = None) -> dict[str, str]:
    """用当日概念题材强度为个股选择最强归属，作为同花顺原因缺失时的兜底。

    结果按 (数据库路径, 日期) 缓存，避免题材树/核心个股重复计算。
    """
    target = str(date)[:10]
    key = (str(getattr(db, "path", id(db))), target)
    cached = _HOT_CACHE.get(key)
    if cached is None:
        cached = _compute_hot_theme_map(db, target)
        _HOT_CACHE[key] = cached
        if len(_HOT_CACHE) > 24:
            _HOT_CACHE.clear()
    if codes:
        return {str(code): cached[str(code)] for code in codes if str(code) in cached}
    return cached


def _compute_hot_theme_map(db, date: str) -> dict[str, str]:
    try:
        zt_frame_data = db.query(
            "SELECT code FROM stock_daily_features WHERE date = ? AND is_zt",
            (str(date)[:10],),
        )
    except Exception:  # noqa: BLE001 - 缺表降级
        return {}
    if zt_frame_data is None or zt_frame_data.empty:
        return {}
    codes = sorted({str(code) for code in zt_frame_data["code"].tolist() if str(code)})
    if not codes:
        return {}
    placeholders = ",".join("?" for _ in codes)
    try:
        frame = db.query(
            "SELECT m.code, t.theme, t.zt_count, t.heat "
            "FROM stock_theme_membership m "
            "JOIN theme_daily t ON t.theme_code = m.theme_code AND t.date = ? "
            f"WHERE m.code IN ({placeholders}) AND t.theme_source = 'concept' "
            "AND t.zt_count >= 2 AND (m.as_of IS NULL OR m.as_of <= ?)",
            (str(date)[:10], *codes, str(date)[:10]),
        )
    except Exception:  # noqa: BLE001 - 缺表降级
        return {}
    if frame is None or frame.empty:
        return {}
    taxonomy = _taxonomy()
    skip_words = ("昨日", "振幅", "涨停", "连板", "首板", "破净", "融资融券", "沪股通", "深股通")
    best: dict[str, tuple[tuple[int, float], str]] = {}
    for code, theme, zt_count, heat in zip(
        frame["code"].tolist(), frame["theme"].tolist(),
        frame["zt_count"].tolist(), frame["heat"].tolist(),
    ):
        text = str(theme or "")
        if not text or any(word in text for word in skip_words):
            continue
        name, is_style = canonical_theme(text)
        if is_style or not name:
            continue
        if taxonomy.resolve(text).get("is_event"):
            continue
        score = (_int_value(zt_count), float(heat or 0.0))
        current = best.get(str(code))
        if current is None or score > current[0]:
            best[str(code)] = (score, name)
    return {code: item[1] for code, item in best.items()}


def _int_value(value) -> int:
    try:
        return int(float(value or 0))
    except (TypeError, ValueError):
        return 0


def _recent_dates(db, date: str, count: int = 6) -> list[str]:
    try:
        frame = db.query(
            "SELECT DISTINCT date FROM stock_daily_features WHERE date <= ? "
            "ORDER BY date DESC LIMIT ?",
            (str(date)[:10], int(count)),
        )
    except Exception:  # noqa: BLE001 - 空库降级
        frame = pd.DataFrame()
    dates = sorted(str(value)[:10] for value in frame["date"].tolist()) if not frame.empty else []
    if not dates:
        dates = [str(date)[:10]]
    if str(date)[:10] not in dates:
        dates = sorted(set(dates + [str(date)[:10]]))[-int(count):]
    return dates


def _has_features(db, date: str) -> bool:
    """当日是否有日线特征行（哪怕没有涨停）。"""
    try:
        frame = db.query(
            "SELECT COUNT(*) AS n FROM stock_daily_features WHERE date = ?",
            (str(date)[:10],),
        )
    except Exception:  # noqa: BLE001 - 缺表按无数据处理
        return False
    if frame is None or frame.empty:
        return False
    return _int_value(frame.iloc[0].get("n")) > 0


def zt_frame(db, date: str) -> pd.DataFrame:
    """某日涨停股、细题材与复盘分类；无日线特征时回退盘中快照。"""
    target = str(date)[:10]
    cache_key = (str(getattr(db, "path", id(db))), target)
    cached = _ZT_CACHE.get(cache_key)
    if cached is not None:
        return cached.copy()
    try:
        frame = db.query(
            "SELECT f.code, f.name, f.industry, f.boards, f.pct_chg, f.amount, "
            "f.zt_5d, f.zt_10d, f.seal_quality, f.is_broken, f.is_one_word, "
            "COALESCE(r.reason_raw, '') AS reason_raw, "
            "COALESCE(r.primary_theme_name, '') AS primary_theme, "
            "COALESCE(r.confidence, '') AS reason_confidence, "
            "COALESCE(r.float_market_cap, 0) AS float_market_cap, "
            "COALESCE(r.first_seal_time, '') AS first_seal_time, "
            "COALESCE(r.last_seal_time, '') AS last_seal_time, "
            "COALESCE(r.seal_amount, 0) AS seal_amount, "
            "COALESCE(r.boards, f.boards) AS ths_boards "
            "FROM stock_daily_features f "
            "LEFT JOIN stock_limit_reason r ON f.date = r.date AND f.code = r.code "
            "WHERE f.date = ? AND f.is_zt",
            (target,),
        )
        source = "ths"
    except Exception:  # noqa: BLE001 - 旧库或缺表时退回日线特征
        try:
            frame = db.query(
                "SELECT code, name, industry, boards, pct_chg, amount, zt_5d, zt_10d, "
                "seal_quality, is_broken, is_one_word, '' AS reason_raw, "
                "theme AS primary_theme, "
                "'' AS reason_confidence, 0 AS float_market_cap, '' AS first_seal_time, "
                "'' AS last_seal_time, 0 AS seal_amount, boards AS ths_boards "
                "FROM stock_daily_features WHERE date = ? AND is_zt",
                (target,),
            )
        except Exception:  # noqa: BLE001 - 缺表时返回空帧
            frame = pd.DataFrame()
        source = "features"
    if (frame is None or frame.empty) and not _has_features(db, target):
        try:
            from qd.sync.intraday_sync import intraday_zt_frame

            intraday = intraday_zt_frame(db, target)
        except Exception:  # noqa: BLE001 - 盘中帧失败按无数据处理
            intraday = pd.DataFrame()
        if intraday is not None and not intraday.empty:
            frame = intraday
            source = "intraday"
    if frame is None or frame.empty:
        _ZT_CACHE[cache_key] = pd.DataFrame()
        return pd.DataFrame()
    frame = frame.copy()
    for column in ("reason_raw", "primary_theme", "name", "industry", "last_seal_time"):
        if column not in frame.columns:
            frame[column] = ""
        frame[column] = frame[column].fillna("").astype(str)
    if "reason_confidence" not in frame.columns:
        frame["reason_confidence"] = ""
    canonical: list[str] = []
    for value in frame["primary_theme"].tolist():
        canonical.append(canonical_theme(value)[0])
    frame["_canonical"] = canonical
    fallback = frame["reason_confidence"].fillna("").ne("exact") | frame["primary_theme"].eq("")
    junk = frame["primary_theme"].map(
        lambda value: any(word in str(value) for word in ("昨日", "振幅", "涨停", "连板", "首板"))
    )
    missing = frame["_canonical"].eq("") | junk
    if missing.any():
        frame.loc[missing, "_canonical"] = frame.loc[missing, "industry"].map(
            lambda value: canonical_theme(value)[0]
        )
    if fallback.any():
        hot = _hot_theme_map(db, target, frame.loc[fallback, "code"].astype(str).tolist())
        if hot:
            mapped = frame.loc[fallback, "code"].astype(str).map(hot)
            frame.loc[fallback, "_canonical"] = mapped.fillna(frame.loc[fallback, "_canonical"])
    frame["theme"] = frame["_canonical"]
    frame["theme_source"] = {"ths": "ths", "features": "industry"}.get(source, "intraday")
    frame["theme_fallback"] = fallback | (source == "features")
    review_input = pd.DataFrame(
        {
            "name": frame["name"],
            "reason_raw": frame["reason_raw"],
            "primary_theme_name": frame["primary_theme"],
            # 仅当原因为空且主题材本身来自行业/概念兜底时，才按行业兜底处理。
            "industry_fallback": frame["reason_raw"].eq("") & frame["theme_fallback"].astype(bool),
        },
        index=frame.index,
    )
    frame["review_category"] = classify_frame(review_input)
    frame["frame_source"] = source
    # 原因源的 N 天 M 板不等于连续板高，优先使用日线逐日计算的连板数。
    frame["boards"] = pd.to_numeric(frame["boards"], errors="coerce").fillna(
        pd.to_numeric(frame["ths_boards"], errors="coerce")
    ).fillna(0).astype(int)
    frame["amount"] = pd.to_numeric(frame["amount"], errors="coerce").fillna(0.0)
    frame["float_market_cap"] = pd.to_numeric(frame["float_market_cap"], errors="coerce").fillna(0.0)
    result = frame.reset_index(drop=True)
    _ZT_CACHE[cache_key] = result
    if len(_ZT_CACHE) > 64:
        _ZT_CACHE.clear()
        _ZT_CACHE[cache_key] = result
    return result.copy()


def _empty_cycle() -> dict:
    return {
        "cycle_start": "",
        "cycle_days": 0,
        "cycle_active": False,
        "cycle_zt": 0,
        "peak_zt": 0,
        "active_days": 0,
        "valid": False,
        "gap_days": 0,
        "capped": False,
        "stage": 0,
        "stage_label": "",
        "stage_start": "",
        "stage_leader": {},
        "cycle_leader": {},
        "cycle_launch_leader": {},
        "cycle_gain_leader": {},
        "cycle_stages": [],
    }


def _scope_frame(frame: pd.DataFrame | None, scope: set[str]) -> pd.DataFrame:
    if frame is None or frame.empty:
        return pd.DataFrame()
    return frame[frame["theme"].isin(scope)]


def _float_value(value, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return default if pd.isna(number) else number


def _is_true(value) -> bool:
    if value is None:
        return False
    try:
        if pd.isna(value):
            return False
    except (TypeError, ValueError):
        pass
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "y", "t")
    return bool(value)


# 价格历史进程内缓存：key 含库路径、首尾日期与代码集合，避免同一分组重复查库。
_PRICE_CACHE: dict[tuple, pd.DataFrame] = {}
_PRICE_CACHE_MAX = 64


def _price_history(db, dates: list[str], codes: list[str]) -> pd.DataFrame:
    """批量取周期内个股日线价格、跌停标记；当日缺日线时用盘中快照补一条。"""
    date_list = [str(day)[:10] for day in dates if str(day)[:10]]
    code_list = sorted({str(code) for code in codes if str(code)})
    if not date_list or not code_list:
        return pd.DataFrame(columns=["date", "code", "close", "preclose", "is_dt", "pct_chg"])
    key = (
        str(getattr(db, "path", id(db))),
        date_list[0],
        date_list[-1],
        len(code_list),
        hash(tuple(code_list)),
    )
    cached = _PRICE_CACHE.get(key)
    if cached is not None:
        return cached.copy()
    date_ph = ",".join("?" for _ in date_list)
    code_ph = ",".join("?" for _ in code_list)
    try:
        frame = db.query(
            "SELECT date, code, close, preclose, is_dt, pct_chg "
            "FROM stock_daily_features "
            f"WHERE date IN ({date_ph}) AND code IN ({code_ph})",
            (*date_list, *code_list),
        )
    except Exception:  # noqa: BLE001 - 缺表时按无价格处理
        frame = pd.DataFrame()
    if frame is None:
        frame = pd.DataFrame()
    frame = frame.copy()
    for column in ("date", "code"):
        if column not in frame.columns:
            frame[column] = ""
        frame[column] = frame[column].astype(str)
    if not frame.empty:
        frame["date"] = frame["date"].str[:10]
    have = set(zip(frame["date"].tolist(), frame["code"].tolist())) if not frame.empty else set()
    for day in date_list:
        missing = [code for code in code_list if (day, code) not in have]
        if not missing:
            continue
        missing_ph = ",".join("?" for _ in missing)
        try:
            snapshot = db.query(
                "SELECT date, code, price AS close, preclose, pct_chg, FALSE AS is_dt FROM ("
                "SELECT date, code, price, preclose, pct_chg, "
                "ROW_NUMBER() OVER (PARTITION BY code ORDER BY ts DESC) AS rn "
                f"FROM intraday_snapshots WHERE date = ? AND code IN ({missing_ph})"
                ") WHERE rn = 1",
                (day, *missing),
            )
        except Exception:  # noqa: BLE001 - 缺表/无盘中数据时跳过
            snapshot = pd.DataFrame()
        if snapshot is not None and not snapshot.empty:
            frame = pd.concat([frame, snapshot], ignore_index=True)
    for column in ("close", "preclose", "pct_chg"):
        if column not in frame.columns:
            frame[column] = 0.0
        frame[column] = pd.to_numeric(frame[column], errors="coerce").fillna(0.0)
    if "is_dt" not in frame.columns:
        frame["is_dt"] = False
    frame["is_dt"] = frame["is_dt"].map(_is_true)
    result = frame[["date", "code", "close", "preclose", "is_dt", "pct_chg"]].reset_index(drop=True)
    if len(_PRICE_CACHE) >= _PRICE_CACHE_MAX:
        _PRICE_CACHE.clear()
    _PRICE_CACHE[key] = result
    return result.copy()


# 板块成员缓存：key=(库路径, 复盘分类)，TTL 300s，最多 64 项。
_MEMBER_CACHE: dict[tuple[str, str], tuple[float, set[str]]] = {}
_MEMBER_CACHE_TTL = 300.0
_MEMBER_CACHE_MAX = 64


def _category_member_codes(db, category: str) -> set[str]:
    """复盘分类对应的概念板块成员：theme_name 经 ``classify_row`` 归因命中分类。"""
    name = str(category or "").strip()
    if not name:
        return set()
    key = (str(getattr(db, "path", id(db))), name)
    now = time.monotonic()
    cached = _MEMBER_CACHE.get(key)
    if cached is not None and now - cached[0] < _MEMBER_CACHE_TTL:
        return set(cached[1])
    try:
        frame = db.query(
            "SELECT code, theme_name, source FROM stock_theme_membership "
            "WHERE theme_code IS NOT NULL AND theme_code <> ''"
        )
    except Exception:  # noqa: BLE001 - 缺列/缺表时降级
        try:
            frame = db.query(
                "SELECT code, theme_name FROM stock_theme_membership "
                "WHERE theme_code IS NOT NULL AND theme_code <> ''"
            )
        except Exception:  # noqa: BLE001 - 无成员表按空集合处理
            frame = pd.DataFrame()
    codes: set[str] = set()
    if frame is not None and not frame.empty:
        rows = frame
        if "source" in frame.columns:
            preferred = frame[frame["source"].fillna("").astype(str).eq("eastmoney")]
            if not preferred.empty:
                rows = preferred
        matched: dict[str, bool] = {}
        for code, theme_name in zip(rows["code"].tolist(), rows["theme_name"].tolist()):
            stock = str(code or "").strip()
            theme = str(theme_name or "").strip()
            if not stock or not theme:
                continue
            hit = matched.get(theme)
            if hit is None:
                hit = classify_row(name="", tags=[theme], primary_theme="") == name
                matched[theme] = hit
            if hit:
                codes.add(stock)
    if len(_MEMBER_CACHE) >= _MEMBER_CACHE_MAX:
        _MEMBER_CACHE.clear()
    _MEMBER_CACHE[key] = (now, set(codes))
    return codes


def _cycle_members(
    day_rows: list[pd.DataFrame], dates: list[str], start: int, prices: pd.DataFrame
) -> dict[str, dict]:
    """周期内每只涨停股统计：板高、涨停天数、首次/末次涨停与首封时间、累计涨幅、跌停天数。"""
    stats: dict[str, dict] = {}
    for index in range(start, len(dates)):
        rows = day_rows[index] if index < len(day_rows) else None
        if rows is None or rows.empty:
            continue
        for _, row in rows.iterrows():
            code = str(row.get("code") or "")
            if not code:
                continue
            boards = _int_value(row.get("boards"))
            seal = str(row.get("first_seal_time") or "")
            last_seal = str(row.get("last_seal_time") or "") or seal
            item = stats.get(code)
            if item is None:
                item = {
                    "code": code,
                    "name": str(row.get("name") or ""),
                    "max_boards": 0,
                    "zt_days": 0,
                    "first_date": dates[index],
                    "last_date": dates[index],
                    "first_seal_time": "",
                    "last_seal_time": "",
                    "first_boards": boards,
                    "pct_sum": 0.0,
                    "dt_days": 0,
                    "boards": boards,
                }
                stats[code] = item
            item["zt_days"] += 1
            item["max_boards"] = max(item["max_boards"], boards)
            item["pct_sum"] += _float_value(row.get("pct_chg"))
            item["last_date"] = dates[index]
            item["boards"] = boards
            if seal and (not item["first_seal_time"] or seal < item["first_seal_time"]):
                item["first_seal_time"] = seal
            if last_seal > item["last_seal_time"]:
                item["last_seal_time"] = last_seal
    if prices is not None and not prices.empty and stats:
        first_day = dates[start]
        for _, row in prices.iterrows():
            code = str(row.get("code") or "")
            if code not in stats:
                continue
            if str(row.get("date") or "")[:10] < first_day:
                continue
            if _is_true(row.get("is_dt")):
                stats[code]["dt_days"] += 1
    for item in stats.values():
        item["pct_sum"] = round(item["pct_sum"], 2)
    return stats


def _backfill_cycle_start(
    day_rows: list[pd.DataFrame], dates: list[str], start: int, counts: list[int]
) -> int:
    """起点前一/两日的 fresh 首板若引出 ≥5 家的爆发，则把周期起点前移到该首板日。"""
    for offset in (2, 1):
        index = start - offset
        if index < 0:
            continue
        rows = day_rows[index]
        if rows is None or rows.empty:
            continue
        earlier: set[str] = set()
        for probe in range(index):
            frame = day_rows[probe]
            if frame is not None and not frame.empty:
                earlier.update(str(code) for code in frame["code"].astype(str).tolist())
        fresh = any(
            _int_value(row.get("boards")) == 1
            and str(row.get("code") or "") not in earlier
            for _, row in rows.iterrows()
        )
        if not fresh:
            continue
        window = counts[index + 1: index + 6]
        if window and max(window) >= CYCLE_BACKFILL_MIN_ZT:
            return index
    return start


def _top_of(rows: pd.DataFrame | None) -> tuple[str, str, int]:
    if rows is None or rows.empty:
        return "", "", 0
    ordered = rows.sort_values(["boards", "amount"], ascending=[False, False])
    top = ordered.iloc[0]
    return str(top.get("code") or ""), str(top.get("name") or ""), _int_value(top.get("boards"))


def _boards_of(rows: pd.DataFrame | None, code: str) -> int:
    if rows is None or rows.empty or not code:
        return 0
    held = rows[rows["code"].astype(str) == code]
    return _int_value(held.iloc[0].get("boards")) if not held.empty else 0


def _launch_leader(day_rows: list[pd.DataFrame], dates: list[str], start: int) -> dict:
    """周期龙：周期启动日首板，整周期固定；首封早优先，再按板高、涨幅、成交额。"""
    rows = day_rows[start] if start < len(day_rows) else None
    if rows is None or rows.empty:
        return {}
    ranked: list[tuple] = []
    for _, row in rows.iterrows():
        code = str(row.get("code") or "")
        if not code:
            continue
        seal = str(row.get("first_seal_time") or "")
        ranked.append(
            (
                (seal or "99:99:99", -_int_value(row.get("boards")),
                 -_float_value(row.get("pct_chg")), -_float_value(row.get("amount")), code),
                code,
                str(row.get("name") or ""),
                seal,
                _int_value(row.get("boards")),
            )
        )
    if not ranked:
        return {}
    ranked.sort(key=lambda item: item[0])
    _, code, name, seal, boards = ranked[0]
    return {
        "code": code,
        "name": name,
        "date": dates[start],
        "boards": boards,
        "first_seal_time": seal,
    }


def _streak_start_index(
    day_rows: list[pd.DataFrame], code: str, switch_index: int
) -> int:
    """新龙头在周期内的本段连续涨停起点（阶段性首次涨停日）。"""
    index = switch_index
    while index - 1 >= 0:
        frame = day_rows[index - 1]
        if frame is None or frame.empty:
            break
        if str(code) not in set(frame["code"].astype(str).tolist()):
            break
        index -= 1
    return index


def _pick_stage_leader(
    day_rows: list[pd.DataFrame],
    dates: list[str],
    stage_start: int,
    switch_index: int,
    members: dict[str, dict],
) -> dict:
    """二阶段起的阶段龙：阶段切换日最高板中，首封最早 → 首次涨停更早 → 涨停天数/板高/code。"""
    rows = day_rows[switch_index] if switch_index < len(day_rows) else None
    if rows is None or rows.empty:
        return {}
    top_boards = max((_int_value(value) for value in rows["boards"].tolist()), default=0)
    start_rows: dict[str, Any] = {}
    if 0 <= stage_start < len(day_rows):
        frame = day_rows[stage_start]
        if frame is not None and not frame.empty:
            start_rows = {str(row.get("code") or ""): row for _, row in frame.iterrows()}
    ranked: list[tuple] = []
    for _, row in rows.iterrows():
        if _int_value(row.get("boards")) != top_boards:
            continue
        code = str(row.get("code") or "")
        if not code:
            continue
        start_row = start_rows.get(code)
        seal = str(start_row.get("first_seal_time") or "") if start_row is not None else ""
        member = members.get(code, {})
        first_date = str(member.get("first_date") or "") or dates[switch_index]
        stage_zt = 0
        for probe in range(stage_start, switch_index + 1):
            frame = day_rows[probe]
            if frame is None or frame.empty:
                continue
            if code in set(frame["code"].astype(str).tolist()):
                stage_zt += 1
        key = (seal or "99:99:99", first_date, -stage_zt, -top_boards, code)
        ranked.append((key, code, str(row.get("name") or ""), seal, top_boards))
    if not ranked:
        return {}
    ranked.sort(key=lambda item: item[0])
    _, code, name, seal, boards = ranked[0]
    return {
        "code": code,
        "name": name,
        "boards": boards,
        "first_seal_time": seal,
        "leader_reason": "首封最早" if seal else "周期内首次涨停更早",
    }


def _stage_ranges(
    day_rows: list[pd.DataFrame],
    dates: list[str],
    start: int,
    members: dict[str, dict],
    launch_leader: dict,
) -> list[dict]:
    """阶段区间：沿用「原龙头断板 + 新高度股接棒 + 新高度低于原峰值」切换，起点回溯到新龙头首次涨停日。"""
    if not day_rows or start >= len(dates):
        return []
    top_code, top_name, top_boards = _top_of(day_rows[start])
    leader_code = str(launch_leader.get("code") or "") or top_code
    leader_name = str(launch_leader.get("name") or "") or top_name
    leader_peak = max(top_boards, _int_value(launch_leader.get("boards")))
    stage_leader = {"code": leader_code, "name": leader_name, "leader_reason": "启动首板"}
    stage = 1
    stage_start = start
    ranges: list[dict] = []
    for index in range(start + 1, len(dates)):
        rows = day_rows[index] if index < len(day_rows) else None
        if rows is None or rows.empty:
            continue
        cur_code, cur_name, cur_boards = _top_of(rows)
        held = _boards_of(rows, leader_code)
        if cur_code == leader_code:
            leader_peak = max(leader_peak, cur_boards)
            continue
        if not cur_code or held >= cur_boards:
            continue
        if cur_boards < 2:
            # 低板日不产生新龙头，避免分歧日误判为换阶段。
            continue
        if not (leader_peak >= STAGE_MIN_HEIGHT and STAGE_MIN_HEIGHT <= cur_boards < leader_peak):
            # 高度持平/抬升视为主线延续，仅换人不开新阶段。
            leader_code, leader_name, leader_peak = cur_code, cur_name, cur_boards
            continue
        next_start = max(
            stage_start + 1,
            min(_streak_start_index(day_rows, cur_code, index), index),
        )
        ranges.append(
            _stage_item(stage, dates, stage_start, next_start - 1, stage_leader)
        )
        stage += 1
        stage_start = next_start
        leader_code, leader_name, leader_peak = cur_code, cur_name, cur_boards
        picked = _pick_stage_leader(day_rows, dates, next_start, index, members)
        if picked:
            stage_leader = {
                "code": picked["code"],
                "name": picked["name"],
                "leader_reason": picked["leader_reason"],
            }
        else:
            stage_leader = {"code": cur_code, "name": cur_name, "leader_reason": "高度接棒"}
    ranges.append(_stage_item(stage, dates, stage_start, len(dates) - 1, stage_leader))
    return ranges


def _stage_item(
    stage: int, dates: list[str], start_index: int, end_index: int, leader: dict
) -> dict:
    return {
        "stage": stage,
        "start": dates[max(0, start_index)],
        "end": dates[min(len(dates) - 1, max(start_index, end_index))],
        "leader": {
            "code": str(leader.get("code") or ""),
            "name": str(leader.get("name") or ""),
        },
        "leader_reason": str(leader.get("leader_reason") or ""),
    }


def _stage_of(day_rows: list[pd.DataFrame], dates: list[str], start: int) -> dict:
    """兼容旧调用：取阶段区间的末段。"""
    members: dict[str, dict] = {}
    launch = _launch_leader(day_rows, dates, start)
    ranges = _stage_ranges(day_rows, dates, start, members, launch)
    if not ranges:
        return {"stage": 0, "stage_label": "", "stage_start": "", "stage_leader": {}}
    last = ranges[-1]
    stage = min(int(last["stage"]), len(STAGE_LABELS))
    code = str((last.get("leader") or {}).get("code") or "")
    end_index = dates.index(last["end"]) if last["end"] in dates else len(dates) - 1
    return {
        "stage": stage,
        "stage_label": STAGE_LABELS[stage - 1],
        "stage_start": last["start"],
        "stage_leader": {
            "code": code,
            "name": str((last.get("leader") or {}).get("name") or ""),
            "boards": _boards_of(day_rows[end_index], code),
        },
    }


def _gain_leader(
    db,
    dates: list[str],
    start: int,
    members: dict[str, dict],
    prices: pd.DataFrame,
    category: str = "",
    exclude_codes: set[str] | None = None,
) -> dict:
    """涨幅龙：周期起点前收盘 → 展示日收盘的当前涨幅最高者。

    板块成员可识别（≥2 只）时，只在「周期成员 ∩ 板块成员」中选，避免仅靠复盘
    原因归入分类、但不在任何板块成员里的个股抢走涨幅龙；否则退回全部周期成员。
    成员口径下剔除当前阶段龙，并优先只看周期内最高板 ≥2 的连板股，避免单日
    涨停的边缘成员（如只涨停一天但区间涨幅很大）抢走涨幅龙。
    """
    if not members or prices is None or prices.empty:
        return {}
    candidate_scope = "cycle"
    pool = members
    member_codes = _category_member_codes(db, category) if category else set()
    if len(member_codes) >= 2:
        restricted = {code: item for code, item in members.items() if code in member_codes}
        if restricted:
            pool = restricted
            candidate_scope = "member"
            if exclude_codes:
                trimmed = {code: item for code, item in pool.items() if code not in exclude_codes}
                if trimmed:
                    pool = trimmed
            strong = {
                code: item for code, item in pool.items()
                if _int_value(item.get("max_boards")) >= 2
            }
            if strong:
                pool = strong
    closes: dict[tuple[str, str], float] = {}
    precloses: dict[tuple[str, str], float] = {}
    for _, row in prices.iterrows():
        day = str(row.get("date") or "")[:10]
        code = str(row.get("code") or "")
        if not day or not code:
            continue
        close = _float_value(row.get("close"))
        if close > 0:
            closes[(day, code)] = close
        preclose = _float_value(row.get("preclose"))
        if preclose > 0:
            precloses[(day, code)] = preclose
    start_day = dates[start]
    cycle_days = dates[start:]
    candidates: list[dict] = []
    for code, member in pool.items():
        base = 0.0
        for day in reversed(dates[:start]):
            value = closes.get((day, code))
            if value:
                base = value
                break
        if not base:
            base = precloses.get((start_day, code), 0.0)
        if not base:
            continue
        now = 0.0
        for day in reversed(cycle_days):
            value = closes.get((day, code))
            if value:
                now = value
                break
        if not now:
            continue
        peak_gain: float | None = None
        peak_date = ""
        for day in cycle_days:
            value = closes.get((day, code))
            if not value:
                continue
            gain = value / base - 1.0
            if peak_gain is None or gain > peak_gain:
                peak_gain = gain
                peak_date = day
        if peak_gain is None:
            continue
        candidates.append(
            {
                "code": code,
                "name": str(member.get("name") or ""),
                "gain_now": round(now / base - 1.0, 4),
                "peak_gain": round(peak_gain, 4),
                "peak_date": peak_date,
                "dt_days": _int_value(member.get("dt_days")),
                "zt_days": _int_value(member.get("zt_days")),
                "max_boards": _int_value(member.get("max_boards")),
            }
        )
    if not candidates:
        return {}
    candidates.sort(
        key=lambda item: (
            -item["gain_now"], item["dt_days"], -item["peak_gain"], -item["zt_days"], item["code"]
        )
    )
    best = candidates[0]
    cycle_peak = max(candidates, key=lambda item: (item["peak_gain"], item["code"]))
    return {
        "code": best["code"],
        "name": best["name"],
        "gain_now": best["gain_now"],
        "gain_peak": cycle_peak["peak_gain"],
        "peak_date": cycle_peak["peak_date"],
        "dt_days": best["dt_days"],
        "zt_days": best["zt_days"],
        "max_boards": best["max_boards"],
        "candidate_scope": candidate_scope,
    }


def _cycle_leaders(
    db,
    day_rows: list[pd.DataFrame],
    dates: list[str],
    start: int,
    members: dict[str, dict],
    stages: list[dict],
    prices: pd.DataFrame,
    category: str = "",
) -> dict:
    """三种龙头：周期启动首板、当前涨幅龙、末段阶段龙。"""
    launch = _launch_leader(day_rows, dates, start)
    stage_leader: dict = {}
    if stages:
        last = stages[-1]
        code = str((last.get("leader") or {}).get("code") or "")
        member = members.get(code, {})
        stage_start = str(last.get("start") or "")
        start_index = dates.index(stage_start) if stage_start in dates else -1
        seal = ""
        if 0 <= start_index < len(day_rows):
            frame = day_rows[start_index]
            if frame is not None and not frame.empty:
                held = frame[frame["code"].astype(str) == code]
                if not held.empty:
                    seal = str(held.iloc[0].get("first_seal_time") or "")
        stage_leader = {
            "code": code,
            "name": str((last.get("leader") or {}).get("name") or ""),
            "boards": _int_value(member.get("boards")),
            "first_seal_time": seal,
            "date": stage_start,
        }
    # 板块成员口径下剔除当前阶段龙，避免「阶段龙」与「涨幅龙」重复。
    exclude = {stage_leader["code"]} if stage_leader.get("code") else None
    gain = _gain_leader(db, dates, start, members, prices, category, exclude)
    return {"launch": launch, "gain": gain, "stage": stage_leader}


def _category_frame(frame: pd.DataFrame | None, category: str) -> pd.DataFrame:
    if frame is None or frame.empty:
        return pd.DataFrame()
    if "review_category" not in frame.columns:
        return frame[frame["theme"].isin({category})]
    return frame[frame["review_category"] == category]


def theme_cycle(
    db,
    theme: str,
    date: str,
    scope: set[str] | None = None,
    dates: list[str] | None = None,
    frames: dict[str, pd.DataFrame] | None = None,
    category: str | None = None,
) -> dict:
    """题材运行周期：起点、长度、是否结束、阶段区间与三种龙头。

    ``scope`` 为该分组包含的细题材集合（旧口径，父级分组会包含子题材）；
    ``category`` 非空时按复盘分类（``review_category``）统计，优先于 ``scope``。

    龙头口径：
    - ``cycle_launch_leader``：周期启动日首板，整周期固定；
    - ``cycle_gain_leader``：周期起点前收盘 → 展示日收盘的当前涨幅最高者，附周期峰值涨幅；
    - ``cycle_stages``：阶段区间，阶段起点回溯到新龙头本轮连续涨停的首日；
    - ``stage_leader`` / ``cycle_leader``：当前阶段龙 / 周期龙（兼容旧字段）。
    """
    target = str(date)[:10]
    category_name = str(category or "").strip()
    scope_set: set[str] = set()
    if not category_name:
        scope_set = {str(item) for item in (scope or {theme}) if str(item)}
        if not scope_set:
            return _empty_cycle()
    if dates is None:
        dates = _recent_dates(db, target, CYCLE_WINDOW)
    if frames is None:
        frames = {day: zt_frame(db, day) for day in dates}
    dates = [str(day)[:10] for day in dates]
    if category_name:
        day_rows = [_category_frame(frames.get(day), category_name) for day in dates]
    else:
        day_rows = [_scope_frame(frames.get(day), scope_set) for day in dates]
    counts = [int(len(rows)) for rows in day_rows]
    n_days = len(dates)
    if n_days == 0:
        return _empty_cycle()

    index = n_days - 1
    trailing = 0
    while index >= 0 and counts[index] < CYCLE_ACTIVE_MIN_ZT:
        trailing += 1
        index -= 1
    if index < 0:
        return _empty_cycle()
    segment_end = index
    active = trailing <= CYCLE_MAX_GAP

    start = segment_end
    gap = 0
    probe = segment_end - 1
    while probe >= 0:
        if counts[probe] >= CYCLE_ACTIVE_MIN_ZT:
            start = probe
            gap = 0
        else:
            gap += 1
            if gap > CYCLE_MAX_GAP:
                break
        probe -= 1
    # 弱启动日（1-2 家）不计入周期起点，从首个 ≥3 家的交易日算起。
    start = next(
        (index for index in range(start, segment_end + 1) if counts[index] >= CYCLE_START_MIN_ZT),
        start,
    )
    # 启动首板回填：前一/两日的 fresh 首板若引出 ≥5 家爆发，周期起点前移到该首板日。
    start = _backfill_cycle_start(day_rows, dates, start, counts)

    cycle_zt = int(sum(counts[start:]))
    peak_zt = int(max(counts[start:]))
    cycle_codes: set[str] = set()
    for index in range(start, n_days):
        rows = day_rows[index]
        if rows is not None and not rows.empty:
            cycle_codes.update(str(code) for code in rows["code"].astype(str).tolist())
    prices = _price_history(db, dates, sorted(cycle_codes))
    members = _cycle_members(day_rows, dates, start, prices)
    launch_leader = _launch_leader(day_rows, dates, start)
    cycle_stages = _stage_ranges(day_rows, dates, start, members, launch_leader)
    leaders = _cycle_leaders(
        db, day_rows, dates, start, members, cycle_stages, prices, category_name
    )
    stage_leader = leaders["stage"]
    launch_code = str(launch_leader.get("code") or "")
    launch_stats = members.get(launch_code, {})
    cycle_leader = (
        {
            **launch_leader,
            "zt_days": _int_value(launch_stats.get("zt_days")),
            "max_boards": _int_value(launch_stats.get("max_boards")),
            "first_date": str(launch_stats.get("first_date") or launch_leader.get("date") or ""),
            "last_date": str(launch_stats.get("last_date") or ""),
            "pct_sum": _float_value(launch_stats.get("pct_sum")),
        }
        if launch_leader
        else {}
    )
    last_stage = cycle_stages[-1] if cycle_stages else {}
    stage_number = min(int(last_stage.get("stage") or 0), len(STAGE_LABELS))
    return {
        "cycle_start": dates[start],
        "cycle_days": n_days - start,
        "cycle_active": bool(active),
        "cycle_zt": cycle_zt,
        "peak_zt": peak_zt,
        "active_days": int(sum(1 for value in counts[start:] if value >= CYCLE_ACTIVE_MIN_ZT)),
        "valid": cycle_zt >= CYCLE_MIN_TOTAL_ZT and peak_zt >= CYCLE_MIN_PEAK_ZT,
        "gap_days": trailing,
        "capped": start == 0 and counts[0] >= CYCLE_START_MIN_ZT,
        "stage": stage_number,
        "stage_label": STAGE_LABELS[stage_number - 1] if stage_number else "",
        "stage_start": str(last_stage.get("start") or ""),
        "stage_leader": stage_leader,
        "cycle_leader": cycle_leader,
        "cycle_launch_leader": launch_leader,
        "cycle_gain_leader": leaders["gain"],
        "cycle_stages": cycle_stages,
        # 周期成员明细仅供直接调用方（如核心个股矩阵）使用，
        # 不放进 ``_cycle_fields``，避免分组接口每个节点都返回大数组。
        "cycle_members": list(members.values()),
    }


def _cycle_fields(cycle: dict) -> dict:
    return {
        "cycle_start": cycle.get("cycle_start", ""),
        "cycle_days": cycle.get("cycle_days", 0),
        "cycle_active": bool(cycle.get("cycle_active")),
        "cycle_zt": cycle.get("cycle_zt", 0),
        "peak_zt": cycle.get("peak_zt", 0),
        "cycle_capped": bool(cycle.get("capped")),
        "cycle_stage": cycle.get("stage", 0),
        "stage_label": cycle.get("stage_label", ""),
        "stage_start": cycle.get("stage_start", ""),
        "stage_leader": cycle.get("stage_leader") or {},
        "cycle_leader": cycle.get("cycle_leader") or {},
        "cycle_launch_leader": cycle.get("cycle_launch_leader") or {},
        "cycle_gain_leader": cycle.get("cycle_gain_leader") or {},
        "cycle_stages": cycle.get("cycle_stages") or [],
    }


def _streak(counts: list[int], minimum: int = STREAK_MIN_ZT) -> int:
    days = 0
    for value in reversed(counts):
        if value >= minimum:
            days += 1
        else:
            break
    return days


def _leader_of(rows: pd.DataFrame) -> dict:
    if rows.empty:
        return {}
    ordered = rows.sort_values(["boards", "amount"], ascending=[False, False])
    row = ordered.iloc[0]
    return {
        "code": str(row.get("code") or ""),
        "name": str(row.get("name") or ""),
        "boards": int(row.get("boards") or 0),
        "pct_chg": float(row.get("pct_chg") or 0.0),
        "amount": float(row.get("amount") or 0.0),
    }


def _node(theme: str, rows: pd.DataFrame, prev_zt: int, streak: int) -> dict:
    boards = rows["boards"].astype(int)
    zt_1 = int((boards == 1).sum())
    zt_2 = int((boards == 2).sum())
    zt_3 = int((boards == 3).sum())
    zt_4 = int((boards >= 4).sum())
    max_board = int(boards.max()) if len(boards) else 0
    broken = int(rows.get("is_broken", pd.Series(dtype=bool)).fillna(False).astype(bool).sum())
    first_board = zt_1
    assist = zt_2 + zt_3 + zt_4
    state = classify_theme_state(
        zt_count=len(rows),
        zt_1=zt_1,
        zt_2=zt_2,
        zt_3=zt_3,
        zt_4plus=zt_4,
        max_board=max_board,
        assist_count=assist,
        prev_day_zt=prev_zt,
        zt5_streak=streak,
        broken_count=broken,
    )
    return {
        "theme": theme,
        "parent": parent_of(theme),
        "level": "L2",
        "synthetic": False,
        "zt_count": int(len(rows)),
        "first_board_count": first_board,
        "max_board": max_board,
        "ladder": {"1": zt_1, "2": zt_2, "3": zt_3, "4plus": zt_4},
        "broken_count": broken,
        "amount": float(rows["amount"].sum()),
        "leader": _leader_of(rows),
        "state": state,
        "zt_streak": streak,
        "prev_zt": prev_zt,
        "children": [],
    }


def _tree_sort_key(node: dict) -> tuple:
    """「其他概念」固定置底；其余按周期、当日强度排序。"""
    fallback_last = 1 if str(node.get("theme") or "") == FALLBACK else 0
    active = 0 if node.get("cycle_active") else 1
    return (
        fallback_last,
        active,
        -int(node.get("cycle_days") or 0),
        -int(node.get("zt_count") or 0),
        STATE_PRIORITY.get(str(node.get("state") or ""), 9),
        -int(node.get("max_board") or 0),
    )


def _radar_sort_key(node: dict) -> tuple:
    return (
        STATE_PRIORITY.get(str(node.get("state") or ""), 9),
        -int(node.get("zt_count") or 0),
        -int(node.get("max_board") or 0),
    )


def _intraday_data_time(db, date: str) -> str:
    """当日盘中快照最新时间（HH:MM）；无数据返回空串。"""
    try:
        frame = db.query(
            "SELECT MAX(ts) AS ts FROM intraday_snapshots WHERE date = ?",
            (str(date)[:10],),
        )
    except Exception:  # noqa: BLE001 - 缺表/空库按无盘中数据处理
        return ""
    if frame is None or frame.empty or not frame.iloc[0].get("ts"):
        return ""
    return str(frame.iloc[0]["ts"])[11:16]


def _category_counts(
    frames: dict[str, pd.DataFrame], dates: list[str], category: str
) -> list[int]:
    counts: list[int] = []
    for day in dates:
        frame = frames.get(day)
        if frame is None or frame.empty or "review_category" not in frame.columns:
            counts.append(0)
            continue
        counts.append(int((frame["review_category"] == category).sum()))
    return counts


def build_theme_tree(db, date: str) -> dict:
    """构建当日动态分组、雷达与降级说明。

    一级分组即复盘分类：当日家数不足 ``min_zt`` 的分类并入「其他概念」；
    不再生成合成父级或子题材。
    """
    target = str(date)[:10]
    dates = _recent_dates(db, target, CYCLE_WINDOW)
    frames = {day: zt_frame(db, day) for day in dates if day}
    today = frames.get(target, pd.DataFrame())
    if today is None or today.empty:
        return {
            "date": target,
            "available": False,
            "live": False,
            "data_time": "",
            "nodes": [],
            "radar": [],
            "data_note": "当日无涨停数据",
        }

    live = bool(
        "frame_source" in today.columns
        and today["frame_source"].fillna("").eq("intraday").any()
    )
    data_time = _intraday_data_time(db, target) if live else ""

    notes: list[str] = []
    if bool(today.get("theme_fallback", pd.Series(dtype=bool)).any()):
        notes.append("部分个股缺少同花顺涨停原因，已按行业/其他概念兜底")
    if live and data_time:
        notes.append(f"盘中数据，更新至 {data_time}")

    today = today.copy()
    today["_review_folded"] = fold_categories(today["review_category"])
    position = dates.index(target) if target in dates else len(dates) - 1

    nodes_out: list[dict] = []
    for category, rows in today.groupby("_review_folded", sort=False):
        name = str(category)
        if name == FALLBACK:
            node = _node(name, rows, 0, 0)
            node.update(_cycle_fields(_empty_cycle()))
            node["state"] = "普通"
            node["zt_streak"] = 0
            node["prev_zt"] = 0
        else:
            counts = _category_counts(frames, dates, name)
            prev_zt = counts[position - 1] if position >= 1 else 0
            cycle = theme_cycle(
                db, name, target, category=name, dates=dates, frames=frames
            )
            node = _node(name, rows, prev_zt, _streak(counts[: position + 1]))
            node.update(_cycle_fields(cycle))
        node.update({"level": "L1", "parent": "", "synthetic": False, "children": []})
        # 非「其他概念」当日至少两家涨停，合成 K 线可用；其他概念按家数判断。
        node["has_index"] = bool(node.get("zt_count", 0) >= 2) if name == FALLBACK else True
        nodes_out.append(node)

    nodes_out.sort(key=_tree_sort_key)

    radar: list[dict] = []
    for node in nodes_out:
        if str(node.get("state") or "") not in RADAR_STATES:
            continue
        radar.append({
            "theme": node.get("theme"),
            "level": node.get("level"),
            "parent": node.get("parent"),
            "state": node.get("state"),
            "zt_count": node.get("zt_count"),
            "first_board_count": node.get("first_board_count"),
            "max_board": node.get("max_board"),
            "ladder": node.get("ladder"),
            "leader": node.get("leader"),
            "synthetic": node.get("synthetic", False),
        })
    radar.sort(key=_radar_sort_key)

    return {
        "date": target,
        "available": True,
        "live": live,
        "data_time": data_time,
        "nodes": nodes_out,
        "radar": radar,
        "data_note": "；".join(notes),
    }
