"""盘中实时同步：交易时段快照、市场/题材聚合与收盘完整性校验。

口径说明：
- 盘中快照复用新浪全 A 实时行情，涨跌停价按板块/ST 规则计算，与 ``daily_sync`` 保持一致；
- 同一 ``(date, ts)`` 重复写入前先删除旧行，保证调度重试与手动补跑幂等；
- 盘中聚合只用于观察当日情绪，不参与策略信号与回测。
"""

from __future__ import annotations

import datetime as dt
import json
import time

import numpy as np
import pandas as pd

from qd.features.deviation import BENCHMARK_INDEX_CODES
from qd.features.ladder import first_seal_minutes
from qd.logging import get_logger
from qd.providers import sina_snapshot, tencent_snapshot, ths_limit_pool
from qd.store.db import Database
from qd.store.intraday import latest_market_ts
from qd.utils.calendar import now_cn
from qd.utils.symbols import limit_percent, is_st_name, normalize_code

log = get_logger("sync.intraday")

# 快照指标列（price 对应实时 close）
SNAPSHOT_VALUE_COLS = [
    "code", "name", "price", "pct_chg", "open", "high", "low", "preclose",
    "volume", "amount", "turnover", "is_zt", "is_broken", "is_dt", "boards",
    "theme", "theme_code",
]
SNAPSHOT_COLS = ["date", "ts"] + SNAPSHOT_VALUE_COLS

MARKET_COLS = [
    "date", "ts", "zt_count", "dt_count", "broken_count", "up_count", "down_count",
    "flat_count", "total_amount", "seal_rate", "broken_rate", "max_board", "heat",
    "stage_est", "prev_zt_count", "zt_ratio",
    "source", "expected", "repaired", "missing", "quote_count",
]

THEME_COLS = [
    "date", "ts", "theme_code", "theme_name", "zt_count", "broken_count", "max_board",
    "leader_code", "leader_pct", "strength", "momentum", "theme_state",
    "intraday_estimate", "confidence",
]

QUOTE_COLS = [
    "date", "ts", "code", "price", "pct_chg", "amount",
    "is_zt", "is_broken", "is_dt", "boards", "theme_code",
    "open", "high", "low", "preclose", "volume",
]

# 盘中涨停帧输出列：对齐日线涨停特征表，便于后续题材聚类直接复用
ZT_FRAME_COLS = [
    "code", "name", "industry", "boards", "pct_chg", "amount", "zt_5d", "zt_10d",
    "seal_quality", "is_broken", "is_one_word", "is_zt", "reason_raw", "primary_theme",
    "reason_confidence", "float_market_cap", "first_seal_time", "seal_amount",
    "ths_boards", "theme",
]

# 行情栏四大指数与异动基准共用一次请求，科创 50 只取一次。
INDEX_SYMBOLS = ["sh000001", "sz399001", "sz399006", "sh000688"]
_INTRADAY_INDEX_SYMBOLS = list(dict.fromkeys([*INDEX_SYMBOLS, *BENCHMARK_INDEX_CODES]))
INDEX_COLS = ["date", "ts", "code", "name", "open", "preclose", "close", "pct_chg"]

DEFAULT_FULL_TIMES = ["10:00", "11:00", "13:30", "14:30"]
ACTIVE_PCT = 5.0
TOP_AMOUNT = 200
UNCLASSIFIED_THEME = "未归类"

# 主题材归属缓存：盘中每 3 分钟一次 tick，避免反复读大表
_THEME_CACHE: dict[str, dict] = {}
_THEME_CACHE_TTL = 300.0
# 主源失败后短暂熔断，避免每个 tick 都先等一次超时
_SOURCE_COOLDOWN = 600.0
_SOURCE_STATE: dict[str, float] = {"sina_down_until": 0.0}


def _is_trade_day(db: Database | None, day: str) -> bool:
    """优先查交易日历；日历为空/不可用时回退工作日。"""
    if db is not None:
        try:
            hit = db.query("SELECT date FROM trade_calendar WHERE date = ?", (day,))
            if not hit.empty:
                return True
            total = db.query("SELECT COUNT(*) AS n FROM trade_calendar")
            if not total.empty and int(total.iloc[0]["n"] or 0) > 0:
                return False
        except Exception:  # noqa: BLE001 - 无日历表时回退工作日
            pass
    try:
        return dt.date.fromisoformat(day).weekday() < 5
    except ValueError:
        return False


def market_status(db: Database | None = None, now: dt.datetime | None = None) -> str:
    """返回 未开盘 / 集合竞价 / 交易中 / 午间休市 / 已收盘 / 休市。"""
    now = now or now_cn()
    day = now.date().isoformat()
    if not _is_trade_day(db, day):
        return "休市"
    second = now.hour * 3600 + now.minute * 60 + now.second
    if second < 9 * 3600 + 15 * 60:
        return "未开盘"
    if second < 9 * 3600 + 30 * 60:
        return "集合竞价"
    if second <= 11 * 3600 + 30 * 60:
        return "交易中"
    if second < 13 * 3600:
        return "午间休市"
    if second <= 15 * 3600:
        return "交易中"
    return "已收盘"


def is_intraday_session(db: Database | None = None, now: dt.datetime | None = None) -> bool:
    """仅连续竞价时段（不含集合竞价）返回 True。"""
    return market_status(db, now) == "交易中"


def _code_text(value) -> str:
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    text = str(value).strip()
    if text.endswith(".0"):
        text = text[:-2]
    return normalize_code(text)


def _valid_quotes(snap: pd.DataFrame) -> pd.DataFrame:
    """主备源按同一口径校验；分页重复的代码只能参与一次聚合。"""
    if snap is None or snap.empty:
        return pd.DataFrame(columns=tencent_snapshot.COLUMNS)

    df = snap.copy()
    for col in ("code", "name", "close", "preclose", "open", "high", "low",
                "volume", "amount", "turnover", "pct_chg"):
        if col not in df.columns:
            df[col] = np.nan

    df["code"] = df["code"].map(_code_text)
    df = df[df["code"].str.match(r"^\d{6}$").fillna(False)].copy()
    df["name"] = df["name"].fillna("").astype(str)

    for col in ("close", "preclose", "open", "high", "low", "volume", "amount", "turnover"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df[
        (df["close"] > 0) & (df["preclose"] > 0) & (df["open"] > 0)
        & (df["high"] > 0) & (df["low"] > 0)
    ].copy()
    return df.drop_duplicates("code", keep="last").reset_index(drop=True)


def compute_snapshot_metrics(snap: pd.DataFrame, prev_boards: dict[str, int] | None = None) -> pd.DataFrame:
    """把实时快照转成盘中指标：涨停/炸板/跌停、连板数与主题材空列。"""
    return _metrics(_valid_quotes(snap), prev_boards)


def _metrics(df: pd.DataFrame, prev_boards: dict[str, int] | None) -> pd.DataFrame:
    if df.empty:
        return pd.DataFrame(columns=SNAPSHOT_VALUE_COLS)

    df = df.copy()
    df["is_st"] = df["name"].map(is_st_name)
    preclose = df["preclose"].astype(float).to_numpy()
    close = df["close"].astype(float).to_numpy()
    high = df["high"].astype(float).to_numpy()
    pct_limit = np.array(
        [limit_percent(code, is_st) for code, is_st in zip(df["code"], df["is_st"])],
        dtype=float,
    )
    up = np.floor(preclose * (1 + pct_limit) * 100 + 0.5) / 100
    down = np.maximum(np.floor(preclose * (1 - pct_limit) * 100 + 0.5) / 100, 0)

    is_zt = close >= up - 0.005
    is_broken = (high >= up - 0.005) & (close < up - 0.005)
    is_dt = close <= down + 0.005

    prev = prev_boards or {}
    prev_arr = np.array([int(prev.get(code, 0) or 0) for code in df["code"]], dtype=int)
    # 涨停加一板；炸板保留昨日板数但不虚增；其余归零
    boards = np.where(is_zt, prev_arr + 1, np.where(is_broken, prev_arr, 0))

    pct = pd.to_numeric(df["pct_chg"], errors="coerce")
    calc_pct = (close / preclose - 1) * 100
    df["pct_chg"] = pct.where(pct.notna(), pd.Series(calc_pct, index=df.index)).fillna(0.0)

    out = pd.DataFrame(
        {
            "code": df["code"].to_numpy(),
            "name": df["name"].to_numpy(),
            "price": close,
            "pct_chg": pd.to_numeric(df["pct_chg"], errors="coerce").fillna(0.0).to_numpy(),
            "open": pd.to_numeric(df["open"], errors="coerce").fillna(0.0).to_numpy(),
            "high": high,
            "low": pd.to_numeric(df["low"], errors="coerce").fillna(0.0).to_numpy(),
            "preclose": preclose,
            "volume": pd.to_numeric(df["volume"], errors="coerce").fillna(0.0).to_numpy(),
            "amount": pd.to_numeric(df["amount"], errors="coerce").fillna(0.0).to_numpy(),
            "turnover": pd.to_numeric(df["turnover"], errors="coerce").fillna(0.0).to_numpy(),
            "is_zt": is_zt.astype(bool),
            "is_broken": is_broken.astype(bool),
            "is_dt": is_dt.astype(bool),
            "boards": boards.astype(int),
            "theme": "",
            "theme_code": "",
        }
    )
    return out[SNAPSHOT_VALUE_COLS].reset_index(drop=True)


def _prev_boards_map(db: Database, date: str) -> dict[str, int]:
    """最近一个早于 date 的 stock_daily_features 日期的连板映射。"""
    prev = db.query(
        "SELECT MAX(date) AS date FROM stock_daily_features WHERE date < ?", (date,)
    )
    if prev.empty or not prev.iloc[0]["date"]:
        return {}
    prev_date = str(prev.iloc[0]["date"])[:10]
    rows = db.query("SELECT code, boards FROM stock_daily_features WHERE date = ?", (prev_date,))
    result: dict[str, int] = {}
    for _, row in rows.iterrows():
        code = _code_text(row["code"])
        if not code:
            continue
        try:
            result[code] = int(float(row["boards"] or 0))
        except (TypeError, ValueError):
            result[code] = 0
    return result


def _prev_zt_count(db: Database, date: str) -> int:
    rows = db.query(
        "SELECT zt_count FROM market_daily WHERE date < ? ORDER BY date DESC LIMIT 1", (date,)
    )
    if rows.empty:
        return 0
    try:
        return int(float(rows.iloc[0]["zt_count"] or 0))
    except (TypeError, ValueError):
        return 0


def _universe_codes(db: Database, date: str) -> set[str]:
    """腾讯可补查的在市股票，剔除尚未上市和已经退市的代码。"""
    rows = db.query(
        "SELECT code FROM stock_basic WHERE COALESCE(list_date, '') <= ? "
        "AND (COALESCE(out_date, '') = '' OR out_date > ?) "
        "AND COALESCE(board, '') IN ('', 'sh', 'sz', 'cy', 'kc', 'bj') "
        "AND (code LIKE '6%' OR code LIKE '0%' OR code LIKE '3%' OR code LIKE '92%')", (date, date),
    )
    return set(rows["code"])


def _pool_codes(db: Database, date: str) -> set[str]:
    """盘中全字段池：最近计划候选 + 主线 core（当日涨停另由 active 覆盖）。"""
    codes: set[str] = set()
    try:
        signal_date = db.query(
            "SELECT MAX(date) AS date FROM signals WHERE date <= ?", (date,)
        )
        if not signal_date.empty and signal_date.iloc[0]["date"]:
            rows = db.query(
                "SELECT DISTINCT code FROM signals WHERE date = ?",
                (str(signal_date.iloc[0]["date"])[:10],),
            )
            codes.update(_code_text(value) for value in rows["code"].tolist())
    except Exception:  # noqa: BLE001 - 缺表时跳过
        pass
    try:
        mainline_date = db.query(
            "SELECT MAX(date) AS date FROM theme_mainline_daily WHERE date <= ?", (date,)
        )
        if not mainline_date.empty and mainline_date.iloc[0]["date"]:
            day = str(mainline_date.iloc[0]["date"])[:10]
            themes = db.query(
                "SELECT DISTINCT theme_id FROM theme_mainline_daily "
                "WHERE date = ? AND tier = '主线'",
                (day,),
            )
            theme_ids = [_code_text(value) for value in themes["theme_id"].tolist()]
            if theme_ids:
                placeholders = ",".join("?" for _ in theme_ids)
                rows = db.query(
                    f"SELECT DISTINCT code FROM theme_membership_daily "
                    f"WHERE date = ? AND membership_type = 'core' "
                    f"AND theme_id IN ({placeholders})",
                    (day, *theme_ids),
                )
                codes.update(_code_text(value) for value in rows["code"].tolist())
    except Exception:  # noqa: BLE001 - 缺表时跳过
        pass
    return {code for code in codes if code}


def reset_source_state() -> None:
    """清空行情源熔断状态；测试与手动恢复时使用。"""
    _SOURCE_STATE["sina_down_until"] = 0.0


def _snapshot_with_fallback(db: Database, date: str) -> tuple[pd.DataFrame, dict]:
    """优先新浪。对部分返回、无效行和整源失败，都只补查本轮缺少的代码。"""
    codes = _universe_codes(db, date)
    primary = pd.DataFrame(columns=tencent_snapshot.COLUMNS)
    if not codes or time.time() >= _SOURCE_STATE["sina_down_until"]:
        try:
            primary = _valid_quotes(sina_snapshot.snapshot(force=True))
            if primary.empty:
                raise RuntimeError("新浪快照无有效数据")
            reset_source_state()
        except Exception as exc:  # noqa: BLE001 - 整源失败才熔断
            if not codes:
                raise
            log.warning("新浪快照失败，切换腾讯报价: %s", exc)
            _SOURCE_STATE["sina_down_until"] = time.time() + _SOURCE_COOLDOWN

    primary["source"] = "sina"
    missing = codes.difference(primary["code"])
    repaired = 0
    source = "sina"
    if missing:
        try:
            extra = _valid_quotes(tencent_snapshot.snapshot(sorted(missing)))
            extra = extra[extra["code"].isin(missing)].copy()
            if extra.empty:
                raise RuntimeError("腾讯补查无有效数据")
            extra["source"] = "tencent"
            repaired = len(extra)
            source = "tencent" if primary.empty else "sina+tencent"
            primary = extra if primary.empty else pd.concat([primary, extra], ignore_index=True)
        except Exception as exc:  # noqa: BLE001 - 备用源故障保留本轮有效主源
            if primary.empty:
                reset_source_state()
                raise
            log.warning("腾讯补查 %s 只失败，保留新浪有效行情: %s", len(missing), exc)
    return primary, {
        "source": source, "expected": len(codes), "repaired": repaired,
        "missing": len(missing) - repaired,
    }


def _membership(db: Database) -> pd.DataFrame:
    try:
        df = db.query(
            "SELECT code, theme_code, theme_name, source, is_primary FROM stock_theme_membership"
        )
    except Exception:  # noqa: BLE001 - 表缺失时返回空
        return pd.DataFrame(columns=["code", "theme_code", "theme_name", "source", "is_primary"])
    if df.empty:
        return pd.DataFrame(columns=["code", "theme_code", "theme_name", "source", "is_primary"])
    out = df.copy()
    out["code"] = out["code"].map(_code_text)
    for col in ("theme_code", "theme_name", "source"):
        out[col] = out[col].fillna("").astype(str).str.strip()
    out["source"] = out["source"].str.lower()
    out["is_primary"] = out["is_primary"].fillna(False).astype(bool)
    return out[out["code"].str.match(r"^\d{6}$").fillna(False)].reset_index(drop=True)


def _industry_membership(db: Database) -> pd.DataFrame:
    """membership 为空时的行业兜底；theme_code 统一为 IND_<名称>，避免空主键冲突。"""
    try:
        basic = db.query("SELECT code, industry FROM stock_basic")
    except Exception:  # noqa: BLE001 - 表缺失时返回空
        return pd.DataFrame(columns=["code", "theme_code", "theme_name"])
    if basic.empty:
        return pd.DataFrame(columns=["code", "theme_code", "theme_name"])
    out = basic.copy()
    out["code"] = out["code"].map(_code_text)
    out["theme_name"] = out["industry"].fillna("").astype(str).str.strip().replace("", "未分类")
    out["theme_code"] = out["theme_name"].map(lambda name: f"IND_{name}")
    out = out[out["code"].str.match(r"^\d{6}$").fillna(False)]
    return out[["code", "theme_code", "theme_name"]].drop_duplicates(["code", "theme_code"])


def _active_theme_codes(db: Database) -> set[str]:
    try:
        active = db.query("SELECT theme_code FROM theme_registry WHERE is_active = TRUE")
    except Exception:  # noqa: BLE001 - 表缺失时视为无过滤
        return set()
    return {str(code).strip() for code in active["theme_code"].tolist() if str(code).strip()}


def _primary_theme_map(db: Database) -> dict[str, dict]:
    """每只股票一个主题材：is_primary → 东财概念 → 其他概念 → 行业。"""
    key = str(db.path)
    cached = _THEME_CACHE.get(key)
    if cached and time.time() - cached["at"] < _THEME_CACHE_TTL:
        return cached["map"]

    mem = _membership(db)
    active_codes = _active_theme_codes(db)
    if active_codes and not mem.empty:
        # 已下线的概念不作为主题材，行业兜底行（theme_code 为空）保留
        concept = mem["theme_code"].ne("")
        mem = mem[(~concept) | mem["theme_code"].isin(active_codes)]
    result: dict[str, dict] = {}
    if not mem.empty:
        for code, group in mem.groupby("code", sort=False):
            picked = None
            for bucket in (
                group[group["is_primary"] & group["theme_code"].ne("")],
                group[(~group["is_primary"]) & group["source"].eq("eastmoney") & group["theme_code"].ne("")],
                group[group["theme_code"].ne("")],
                group[group["source"].eq("industry")],
                group,
            ):
                if not bucket.empty:
                    picked = bucket.sort_values("theme_name", kind="stable").iloc[0]
                    break
            if picked is None:
                continue
            result[str(code)] = {
                "theme": str(picked["theme_name"]),
                "theme_code": str(picked["theme_code"]),
            }

    try:
        basic = db.query("SELECT code, industry FROM stock_basic")
    except Exception:  # noqa: BLE001 - 表缺失时跳过行业兜底
        basic = pd.DataFrame()
    if not basic.empty:
        for _, row in basic.iterrows():
            code = _code_text(row["code"])
            if not code or code in result:
                continue
            industry = str(row["industry"] or "").strip()
            result[code] = {"theme": industry or "未分类", "theme_code": ""}

    _THEME_CACHE[key] = {"at": time.time(), "map": result}
    return result


def _active_theme_membership(db: Database) -> pd.DataFrame:
    """盘中主题聚合用 membership：只保留有板块代码的活跃概念。"""
    mem = _membership(db)
    concept = mem[mem["theme_code"].ne("")].copy()
    active_codes = _active_theme_codes(db)
    if active_codes and not concept.empty:
        concept = concept[concept["theme_code"].isin(active_codes)]
    if concept.empty:
        return _industry_membership(db)
    concept = (
        concept.sort_values(["code", "theme_code", "theme_name"], kind="stable")
        .drop_duplicates(["code", "theme_code"], keep="first")
    )
    return concept[["code", "theme_code", "theme_name"]].reset_index(drop=True)


def _industry_map(db: Database, membership: pd.DataFrame | None = None) -> dict[str, str]:
    """股票行业映射：stock_basic 为主，membership 的行业行兜底。"""
    result: dict[str, str] = {}
    try:
        basic = db.query("SELECT code, industry FROM stock_basic")
    except Exception:  # noqa: BLE001 - 表缺失时返回空
        basic = pd.DataFrame()
    if not basic.empty:
        for _, row in basic.iterrows():
            code = _code_text(row["code"])
            if code:
                result[code] = str(row["industry"] or "").strip()
    if membership is not None and not membership.empty and "source" in membership.columns:
        for _, row in membership[membership["source"].eq("industry")].iterrows():
            code = _code_text(row["code"])
            if code:
                result.setdefault(code, str(row["theme_name"] or "").strip())
    return result


def _number(value) -> float:
    try:
        if pd.isna(value):
            return 0.0
    except (TypeError, ValueError):
        pass
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _intraday_reason_map(
    db: Database, date: str, membership: pd.DataFrame | None = None
) -> tuple[dict[str, dict], str]:
    """盘中唯一主因：优先读当日已落库涨停原因，缺失时再拉同花顺/退回概念主题材。

    返回 ``(code -> {theme, theme_code, [seal_amount, float_market_cap, first_seal_time]}, confidence)``；
    命中库内主因或 THS 成功时 ``confidence='exact'``，回退 ``_primary_theme_map`` 时为 ``'snapshot'``。
    """
    from qd.features.theme_taxonomy import load_taxonomy, select_primary

    # 优先复用盘中 tick 已幂等落库的当日涨停原因，避免每个 tick 重复拉网络
    try:
        stored = db.query(
            "SELECT code, reason_raw, primary_theme_id, primary_theme_name, "
            "seal_amount, float_market_cap, first_seal_time, confidence "
            "FROM stock_limit_reason WHERE date = ?",
            (date,),
        )
    except Exception as exc:  # noqa: BLE001 - 缺表/旧库时退回网络拉取
        log.warning("读取当日涨停原因失败 %s: %s", date, exc)
        stored = pd.DataFrame()
    if stored is not None and not stored.empty:
        stored = stored.copy()
        for col in ("primary_theme_id", "primary_theme_name", "first_seal_time"):
            if col not in stored.columns:
                stored[col] = ""
            stored[col] = stored[col].fillna("").astype(str).str.strip()
        if stored["primary_theme_name"].ne("").any():
            stored_result: dict[str, dict] = {}
            for _, row in stored.iterrows():
                code = _code_text(row["code"])
                if not code:
                    continue
                theme = str(row["primary_theme_name"])
                entry = {
                    "theme": theme or UNCLASSIFIED_THEME,
                    "theme_code": str(row["primary_theme_id"] or "")
                    if theme and theme != UNCLASSIFIED_THEME else "",
                    "seal_amount": _number(row["seal_amount"]),
                    "float_market_cap": _number(row["float_market_cap"]),
                    "first_seal_time": str(row["first_seal_time"] or ""),
                }
                stored_result[code] = entry
            if stored_result:
                return stored_result, "exact"

    industries = _industry_map(db, membership)
    try:
        pool = ths_limit_pool.pool(date)
    except Exception as exc:  # noqa: BLE001 - 网络/接口失败退回概念主题材
        log.warning("盘中涨停原因拉取失败 %s: %s", date, exc)
        pool = None

    if pool is not None and not pool.empty:
        raw_reason = pool["reason_raw"] if "reason_raw" in pool.columns else pd.Series("", index=pool.index)
        reasons = pd.DataFrame(
            {
                "date": date,
                "code": pool["code"].map(_code_text),
                "reason_tags": raw_reason.fillna("").astype(str),
            }
        )
        reasons["industry"] = reasons["code"].map(lambda code: industries.get(code, ""))
        reasons = reasons[reasons["code"].str.match(r"^\d{6}$").fillna(False)].copy()
        try:
            primary = select_primary(reasons, load_taxonomy()) if not reasons.empty else pd.DataFrame()
        except Exception as exc:  # noqa: BLE001 - 分类失败退回概念主题材
            log.warning("盘中主因分类失败 %s: %s", date, exc)
            primary = pd.DataFrame()
        if not primary.empty:
            meta = pool.copy()
            meta["code"] = meta["code"].map(_code_text)
            meta = meta.drop_duplicates("code", keep="first").set_index("code")
            result: dict[str, dict] = {}
            for _, row in primary.iterrows():
                code = _code_text(row["code"])
                if not code:
                    continue
                entry = {
                    "theme": str(row["primary_theme_name"] or UNCLASSIFIED_THEME),
                    "theme_code": str(row["primary_theme_id"] or ""),
                }
                if entry["theme"] == UNCLASSIFIED_THEME:
                    entry["theme_code"] = ""
                if code in meta.index:
                    item = meta.loc[code]
                    entry["seal_amount"] = _number(item.get("seal_amount"))
                    entry["float_market_cap"] = _number(item.get("float_market_cap"))
                    entry["first_seal_time"] = str(item.get("first_seal_time") or "")
                result[code] = entry
            if result:
                return result, "exact"

    fallback = {code: dict(item) for code, item in _primary_theme_map(db).items()}
    return fallback, "snapshot"


def _prev_theme_zt(db: Database, date: str, ts: str) -> dict[str, int]:
    """同一交易日、当前 ts 之前最近一个 ts 的板块涨停数。"""
    prev = db.query(
        "SELECT MAX(ts) AS ts FROM intraday_theme WHERE date = ? AND ts < ?", (date, ts)
    )
    if prev.empty or not prev.iloc[0]["ts"]:
        return {}
    prev_ts = str(prev.iloc[0]["ts"])
    rows = db.query(
        "SELECT theme_code, zt_count FROM intraday_theme WHERE date = ? AND ts = ?",
        (date, prev_ts),
    )
    if rows.empty:
        return {}
    return {str(row["theme_code"]): int(float(row["zt_count"] or 0)) for _, row in rows.iterrows()}


def _market_row(df: pd.DataFrame, date: str, ts: str, prev_zt: int) -> dict:
    zt_count = int(df["is_zt"].sum())
    dt_count = int(df["is_dt"].sum())
    broken_count = int(df["is_broken"].sum())
    pct = pd.to_numeric(df["pct_chg"], errors="coerce").fillna(0.0)
    up_count = int((pct > 0).sum())
    down_count = int((pct < 0).sum())
    flat_count = int((pct == 0).sum())
    total_amount = float(pd.to_numeric(df["amount"], errors="coerce").fillna(0.0).sum())

    denom = zt_count + broken_count
    seal_rate = zt_count / denom if denom else 0.0
    broken_rate = broken_count / denom if denom else 0.0
    max_board = int(pd.to_numeric(df.loc[df["is_zt"], "boards"], errors="coerce").fillna(0).max()) \
        if zt_count else 0

    zt_ratio = zt_count / max(1, prev_zt)
    up_ratio = up_count / (up_count + down_count) if (up_count + down_count) else 0.0
    heat = min(
        100.0,
        40.0 * min(1.5, zt_ratio)
        + 25.0 * seal_rate
        + 15.0 * min(1.0, max_board / 7.0)
        + 20.0 * up_ratio,
    )

    if zt_count <= 20 and dt_count >= 10:
        stage_est = "冰点"
    elif zt_ratio >= 1.3 and zt_count >= 50:
        stage_est = "升温"
    elif zt_ratio <= 0.7:
        stage_est = "降温"
    else:
        stage_est = "延续"

    return {
        "date": date,
        "ts": ts,
        "zt_count": zt_count,
        "dt_count": dt_count,
        "broken_count": broken_count,
        "up_count": up_count,
        "down_count": down_count,
        "flat_count": flat_count,
        "total_amount": total_amount,
        "seal_rate": round(float(seal_rate), 4),
        "broken_rate": round(float(broken_rate), 4),
        "max_board": max_board,
        "heat": round(float(heat), 2),
        "stage_est": stage_est,
        "prev_zt_count": int(prev_zt),
        "zt_ratio": round(float(zt_ratio), 4),
    }


def _theme_rows(
    df: pd.DataFrame,
    date: str,
    ts: str,
    prev_zt: dict[str, int] | None = None,
    confidence: str = "snapshot",
    intraday_estimate: bool = True,
) -> pd.DataFrame:
    """按唯一主因聚合题材：每只股票只进入一个题材，涨停家数不重复计数。"""
    prev_zt = prev_zt or {}
    if df is None or df.empty:
        return pd.DataFrame(columns=THEME_COLS)

    frame = df.copy()
    for col in ("theme", "theme_code"):
        if col not in frame.columns:
            frame[col] = ""
    codes = frame["theme_code"].fillna("").astype(str).str.strip().to_numpy()
    names = frame["theme"].fillna("").astype(str).str.strip().to_numpy()
    # 无板块代码但有名称时用 IND_<名称>，两者都没有则归入未归类
    frame["_theme_code"] = np.where(
        codes != "", codes,
        np.where(names != "", np.array([f"IND_{name}" for name in names], dtype=object), UNCLASSIFIED_THEME),
    )
    frame["_theme_name"] = np.where(names != "", names, np.where(codes != "", codes, UNCLASSIFIED_THEME))
    frame["code"] = frame["code"].map(_code_text)

    rows: list[dict] = []
    for (theme_code, theme_name), group in frame.groupby(
        ["_theme_code", "_theme_name"], sort=True
    ):
        zt = group[group["is_zt"]].copy()
        zt_count = int(len(zt))
        max_board = 0
        leader_code = ""
        leader_pct = 0.0
        if zt_count:
            zt["_boards"] = pd.to_numeric(zt["boards"], errors="coerce").fillna(0.0)
            zt["_amount"] = pd.to_numeric(zt["amount"], errors="coerce").fillna(0.0)
            zt["_pct"] = pd.to_numeric(zt["pct_chg"], errors="coerce").fillna(0.0)
            seal = pd.to_numeric(zt.get("seal_amount"), errors="coerce").fillna(0.0) \
                if "seal_amount" in zt.columns else pd.Series(0.0, index=zt.index)
            cap = pd.to_numeric(zt.get("float_market_cap"), errors="coerce").fillna(0.0) \
                if "float_market_cap" in zt.columns else pd.Series(0.0, index=zt.index)
            zt["_seal_ratio"] = np.where(cap > 0, seal / cap.where(cap > 0, 1.0), 0.0)
            zt["_first"] = pd.to_numeric(
                zt["first_seal_time"].map(first_seal_minutes), errors="coerce"
            ) if "first_seal_time" in zt.columns else np.nan
            max_board = int(zt["_boards"].max())
            # 与日线龙头规则一致：板数 → 封单/流通市值 → 首封时间 → 成交额 → 代码
            ranked = zt.sort_values(
                ["_boards", "_seal_ratio", "_first", "_amount", "code"],
                ascending=[False, False, True, False, True],
                na_position="last",
                kind="stable",
            )
            leader = ranked.iloc[0]
            leader_code = str(leader["code"])
            leader_pct = float(leader["_pct"])
            avg_pct = float(zt["_pct"].mean())
        else:
            avg_pct = 0.0

        broken_count = int(group["is_broken"].sum())
        strength = zt_count * 10 + max_board * 2 + avg_pct
        key = str(theme_code)
        momentum = zt_count - int(prev_zt.get(key, zt_count)) if key in prev_zt else 0

        if broken_count >= max(2, zt_count * 0.5):
            theme_state = "分歧"
        elif momentum >= 2:
            theme_state = "加强"
        elif momentum <= -2:
            theme_state = "退潮"
        elif zt_count >= 5:
            theme_state = "发酵"
        else:
            theme_state = "观察"

        rows.append(
            {
                "date": date,
                "ts": ts,
                "theme_code": key,
                "theme_name": str(theme_name) or key,
                "zt_count": zt_count,
                "broken_count": broken_count,
                "max_board": max_board,
                "leader_code": leader_code,
                "leader_pct": round(float(leader_pct), 4),
                "strength": round(float(strength), 4),
                "momentum": int(momentum),
                "theme_state": theme_state,
                "intraday_estimate": bool(intraday_estimate),
                "confidence": str(confidence),
            }
        )

    out = pd.DataFrame(rows, columns=THEME_COLS)
    if out.empty:
        return out
    # 保存全部有涨停的板块，以及强度前 60 名的观察板块
    out = out.sort_values("strength", ascending=False, kind="stable").reset_index(drop=True)
    keep = (out["zt_count"] > 0) | (out.index < 60)
    return out[keep].reset_index(drop=True)


def sync_intraday_indices(db: Database, ts: str) -> int:
    """抓取四大指数和异动基准写入 intraday_index，失败不影响全市场报价。"""
    ts = str(ts)
    date = ts[:10]
    try:
        quotes = sina_snapshot.index_quote(_INTRADAY_INDEX_SYMBOLS)
    except Exception as exc:  # noqa: BLE001 - 指数失败不影响股票快照
        log.warning("盘中指数抓取失败 %s: %s", ts, exc)
        return 0
    if quotes is None or quotes.empty or "code" not in quotes.columns:
        log.warning("盘中指数无有效数据 %s", ts)
        return 0

    frame = quotes.copy()
    frame["code"] = frame["code"].fillna("").astype(str).str.strip()
    frame = frame[frame["code"].isin(_INTRADAY_INDEX_SYMBOLS)].copy()
    if frame.empty:
        return 0
    for col in ("open", "preclose", "close"):
        if col not in frame.columns:
            frame[col] = np.nan
        frame[col] = pd.to_numeric(frame[col], errors="coerce")
    if "name" not in frame.columns:
        frame["name"] = ""
    frame = frame[(frame["close"] > 0) & (frame["preclose"] > 0)].copy()
    if frame.empty:
        return 0

    # 开盘前 open 可能为 0/空，用昨收兜底
    frame["open"] = frame["open"].where(frame["open"] > 0, frame["preclose"])
    frame["pct_chg"] = ((frame["close"] / frame["preclose"] - 1) * 100).round(4)
    frame["name"] = frame["name"].fillna("").astype(str)
    frame["date"] = date
    frame["ts"] = ts
    frame = frame.drop_duplicates(["date", "ts", "code"], keep="last")
    try:
        return db.upsert("intraday_index", frame, INDEX_COLS)
    except Exception as exc:  # noqa: BLE001 - 缺表等写入异常不影响主流程
        log.warning("盘中指数写入失败 %s: %s", ts, exc)
        return 0


def sync_intraday_snapshot(
    db: Database,
    cfg: dict,
    ts: str | None = None,
    force: bool = False,
    full: bool = False,
) -> dict:
    """抓取一次盘中快照并写入指标、市场与题材聚合；失败返回 error 不抛给调度器。"""
    ts = ts or now_cn().strftime("%Y-%m-%d %H:%M:%S")
    date = ts[:10]
    if not force and not is_intraday_session(db):
        return {"skipped": True, "reason": market_status(db), "date": date, "ts": ts}

    try:
        snap, coverage = _snapshot_with_fallback(db, date)
    except Exception as exc:  # noqa: BLE001 - 主备源均失败只记录，不阻塞调度
        log.warning("盘中快照抓取失败 %s: %s", ts, exc)
        return {"error": f"{type(exc).__name__}: {exc}", "date": date, "ts": ts}

    metrics = _metrics(snap, _prev_boards_map(db, date))
    if metrics.empty:
        log.warning("盘中快照无有效数据 %s", ts)
        return {"error": "快照无有效数据", "date": date, "ts": ts}

    membership = _membership(db)
    # 盘中先行幂等落库当日同花顺涨停原因（含唯一主因），失败仅记录日志、不阻断 tick
    try:
        from qd.sync.reason_sync import sync_limit_reason

        sync_limit_reason(db, cfg, date=date, force=True, source="ths_intraday")
    except Exception as exc:  # noqa: BLE001 - 原因落库失败不影响盘中快照
        log.warning("盘中涨停原因落库失败 %s: %s", ts, exc)
    reason_map, confidence = _intraday_reason_map(db, date, membership)
    metrics["theme"] = metrics["code"].map(lambda code: reason_map.get(code, {}).get("theme", ""))
    metrics["theme_code"] = metrics["code"].map(
        lambda code: reason_map.get(code, {}).get("theme_code", "")
    )
    for extra in ("seal_amount", "float_market_cap", "first_seal_time"):
        metrics[extra] = metrics["code"].map(
            lambda code: reason_map.get(code, {}).get(extra, np.nan)
        )

    prev_zt = _prev_zt_count(db, date)
    market = _market_row(metrics, date, ts, prev_zt)
    market.update(coverage, quote_count=len(metrics))
    theme_frame = _theme_rows(
        metrics, date, ts, _prev_theme_zt(db, date, ts), confidence=confidence
    )

    schedule = (cfg or {}).get("schedule", {}) or {}
    full_times = {str(item) for item in schedule.get("intraday_full_times", DEFAULT_FULL_TIMES) or []}
    save_all = bool(full) or ts[11:16] in full_times

    active = (
        metrics["is_zt"] | metrics["is_broken"] | metrics["is_dt"]
        | metrics["pct_chg"].abs().ge(ACTIVE_PCT)
    )
    top_idx = pd.to_numeric(metrics["amount"], errors="coerce").fillna(0.0).nlargest(TOP_AMOUNT).index
    pool_codes = _pool_codes(db, date)
    in_pool = metrics["code"].astype(str).isin(pool_codes)
    save_metrics = (
        metrics if save_all
        else metrics[active | metrics.index.isin(top_idx) | in_pool]
    )

    snapshots = save_metrics.copy()
    snapshots.insert(0, "ts", ts)
    snapshots.insert(0, "date", date)

    quotes = metrics[QUOTE_COLS[2:]].copy()
    quotes.insert(0, "ts", ts)
    quotes.insert(0, "date", date)

    # 页面跟随市场时间刷新指数，指数请求完成后再发布这一轮行情。
    try:
        index_written = sync_intraday_indices(db, ts)
    except Exception as exc:  # noqa: BLE001 - 指数失败不影响股票快照结果
        log.warning("盘中指数同步失败 %s: %s", ts, exc)
        index_written = 0

    # 原子替换，避免读到已更新市场时间却还没有对应个股报价的半轮数据。
    frames = {
        "intraday_market": pd.DataFrame([market], columns=MARKET_COLS),
        "intraday_theme": theme_frame.reindex(columns=THEME_COLS),
        "intraday_snapshots": snapshots[SNAPSHOT_COLS],
        "intraday_quotes": quotes,
    }
    with db.transaction() as conn:
        for table, frame in frames.items():
            conn.execute(f"DELETE FROM {table} WHERE date = ? AND ts = ?", (date, ts))
            if not frame.empty:
                conn.register("_tick", frame)
                conn.execute(f"INSERT INTO {table} BY NAME SELECT * FROM _tick")
                conn.unregister("_tick")

    # 报价与明细按自然日保留，默认 20 天。
    retention = int(schedule.get("intraday_retention_days", 20) or 0)
    if retention > 0:
        cutoff = (dt.date.fromisoformat(date) - dt.timedelta(days=retention)).isoformat()
        db.execute("DELETE FROM intraday_quotes WHERE date < ?", (cutoff,))
        db.execute("DELETE FROM intraday_snapshots WHERE date < ?", (cutoff,))

    top_themes = [
        {
            "theme_code": str(row["theme_code"]),
            "theme_name": str(row["theme_name"]),
            "zt_count": int(row["zt_count"]),
            "strength": float(row["strength"]),
        }
        for _, row in theme_frame.sort_values("strength", ascending=False, kind="stable").head(5).iterrows()
    ] if not theme_frame.empty else []

    result = {
        "date": date,
        "ts": ts,
        **coverage,
        "zt_count": market["zt_count"],
        "dt_count": market["dt_count"],
        "broken_count": market["broken_count"],
        "snapshots_written": len(frames["intraday_snapshots"]),
        "quotes_written": len(frames["intraday_quotes"]),
        "market_written": len(frames["intraday_market"]),
        "theme_written": len(frames["intraday_theme"]),
        "index_written": index_written,
        "top_themes": top_themes,
        "full": save_all,
        # 涨停原因来源：exact 表示命中同花顺当日口径（含库内复用），snapshot 表示概念主题材回退
        "reason_source": "ths_intraday" if confidence == "exact" else "snapshot",
    }
    log.info(
        "盘中同步 %s 来源 %s 涨停 %s 跌停 %s 炸板 %s 快照 %s 全市场 %s 板块 %s 补查 %s 仍缺 %s",
        ts, coverage["source"], market["zt_count"], market["dt_count"], market["broken_count"],
        len(snapshots), len(quotes), len(theme_frame), coverage["repaired"], coverage["missing"],
    )
    return result


def _ratio(current: int, prev: int) -> float:
    if prev > 0:
        return round(float(current) / float(prev), 4)
    return 1.0 if current > 0 else 0.0


def _verify_counts(db: Database, date: str) -> dict:
    prev = db.query("SELECT MAX(date) AS date FROM daily_bars WHERE date < ?", (date,))
    prev_date = "" if prev.empty or not prev.iloc[0]["date"] else str(prev.iloc[0]["date"])[:10]

    def _count(table: str, day: str) -> int:
        try:
            df = db.query(f"SELECT COUNT(*) AS n FROM {table} WHERE date = ?", (day,))
            return 0 if df.empty else int(df.iloc[0]["n"] or 0)
        except Exception:  # noqa: BLE001 - 表缺失按 0 处理
            return 0

    bars = _count("daily_bars", date)
    prev_bars = _count("daily_bars", prev_date) if prev_date else 0
    features = _count("stock_daily_features", date)
    prev_features = _count("stock_daily_features", prev_date) if prev_date else 0
    market_rows = _count("market_daily", date)
    theme_rows = _count("theme_daily", date)
    signal_rows = _count("signals", date)

    bars_ratio = _ratio(bars, prev_bars)
    feat_ratio = _ratio(features, prev_features)
    ok = (
        bars_ratio >= 0.90
        and feat_ratio >= 0.90
        and market_rows > 0
        and theme_rows > 0
    )
    return {
        "ok": bool(ok),
        "prev_date": prev_date,
        "counts": {
            "daily_bars": bars,
            "prev_daily_bars": prev_bars,
            "features": features,
            "prev_features": prev_features,
            "market_daily": market_rows,
            "theme_daily": theme_rows,
            "signals": signal_rows,
        },
        "ratios": {
            "bars_ratio": bars_ratio,
            "feat_ratio": feat_ratio,
        },
    }


def verify_close_complete(
    db: Database,
    date: str | None = None,
    retry: bool = False,
    cfg: dict | None = None,
) -> dict:
    """收盘完整性校验；retry=True 且不完整时补拉一次日线/特征/计划。"""
    from qd.sync.daily_sync import latest_trade_date

    if not date:
        cal = db.query("SELECT date FROM trade_calendar ORDER BY date")
        calendar = [] if cal.empty else cal["date"].astype(str).tolist()
        date = latest_trade_date(calendar)
    date = str(date)[:10]

    result = _verify_counts(db, date)
    retried = False
    errors: list[str] = []

    if retry and not result["ok"]:
        retried = True
        try:
            from qd.sync.daily_sync import sync_daily

            sync_daily(db, date, with_pools=True)
        except Exception as exc:  # noqa: BLE001 - 补齐失败需记录后重新统计
            errors.append(f"sync_daily: {type(exc).__name__}: {exc}")
            log.warning("%s 收盘补齐 sync_daily 失败: %s", date, exc)
        try:
            from qd.sync.feature_build import build_features

            build_features(db, cfg or {}, start=date, end=date)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"build_features: {type(exc).__name__}: {exc}")
            log.warning("%s 收盘补齐 build_features 失败: %s", date, exc)
        try:
            from qd.predict.planner import make_plan

            make_plan(db, cfg or {}, date, write=True)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"make_plan: {type(exc).__name__}: {exc}")
            log.warning("%s 收盘补齐 make_plan 失败: %s", date, exc)

        result = _verify_counts(db, date)
        result["errors"] = errors

    at = dt.datetime.now().isoformat(timespec="seconds")
    payload = {
        "ok": result["ok"],
        "counts": result["counts"],
        "ratios": result["ratios"],
        "retried": retried,
        "at": at,
    }
    if errors:
        payload["errors"] = errors
    try:
        db.set_state(
            f"close_complete_{date}",
            json.dumps(payload, ensure_ascii=False, default=str),
            at,
        )
    except Exception as exc:  # noqa: BLE001 - 状态写入失败不影响校验结果
        log.warning("写入收盘校验状态失败 %s: %s", date, exc)

    return {
        "date": date,
        "ok": result["ok"],
        "prev_date": result.get("prev_date", ""),
        "counts": result["counts"],
        "ratios": result["ratios"],
        "retried": retried,
        "at": at,
        **({"errors": errors} if errors else {}),
    }


def _default_date(db: Database) -> str:
    """当天有盘中数据取当天，否则回退到 intraday_market 最新日期。"""
    today = now_cn().date().isoformat()
    try:
        df = db.query("SELECT COUNT(*) AS n FROM intraday_market WHERE date = ?", (today,))
        if not df.empty and int(df.iloc[0]["n"] or 0) > 0:
            return today
        latest = db.query("SELECT MAX(date) AS date FROM intraday_market")
        if not latest.empty and latest.iloc[0]["date"]:
            return str(latest.iloc[0]["date"])[:10]
    except Exception:  # noqa: BLE001 - 空库返回今天
        pass
    return today


def _row_dict(row) -> dict:
    return json.loads(pd.Series(row).to_json(force_ascii=False, date_format="iso"))


def latest_intraday(db: Database, date: str | None = None) -> dict:
    """最近一行盘中市场聚合；date 指定时只取该日。"""
    try:
        if date:
            df = db.query(
                "SELECT * FROM intraday_market WHERE date = ? ORDER BY ts DESC LIMIT 1",
                (str(date)[:10],),
            )
        else:
            df = db.query("SELECT * FROM intraday_market ORDER BY date DESC, ts DESC LIMIT 1")
    except Exception:  # noqa: BLE001 - 空库/无表返回空
        return {}
    return {} if df.empty else _row_dict(df.iloc[0])


def intraday_history(db: Database, date: str | None = None) -> pd.DataFrame:
    date = str(date)[:10] if date else _default_date(db)
    try:
        return db.query("SELECT * FROM intraday_market WHERE date = ? ORDER BY ts", (date,))
    except Exception:  # noqa: BLE001
        return pd.DataFrame()


def latest_intraday_themes(
    db: Database, date: str | None = None, limit: int = 20, *, ts: str | None = None
) -> pd.DataFrame:
    date = str(date)[:10] if date else _default_date(db)
    if ts is None:
        ts = latest_market_ts(db, date)
    if not ts:
        return pd.DataFrame()
    try:
        return db.query(
            "SELECT * FROM intraday_theme WHERE date = ? AND ts = ? "
            f"ORDER BY strength DESC, theme_code LIMIT {int(limit)}",
            (date, ts),
        )
    except Exception:  # noqa: BLE001
        return pd.DataFrame()


def latest_intraday_stocks(
    db: Database, date: str | None = None, limit: int = 20, *, ts: str | None = None
) -> pd.DataFrame:
    date = str(date)[:10] if date else _default_date(db)
    if ts is None:
        ts = latest_market_ts(db, date)
    if not ts:
        return pd.DataFrame()
    try:
        return db.query(
            "SELECT * FROM intraday_snapshots WHERE date = ? AND ts = ? "
            f"ORDER BY is_zt DESC, pct_chg DESC, amount DESC LIMIT {int(limit)}",
            (date, ts),
        )
    except Exception:  # noqa: BLE001
        return pd.DataFrame()


def intraday_zt_frame(db: Database, date: str) -> pd.DataFrame:
    """从当日最新盘中快照还原涨停股清单，供盘中题材聚类使用；纯查询不写库。

    取 ``intraday_snapshots`` 当日最新 ts 的 ``is_zt`` 行，关联行业与当日已落库涨停原因。
    缺表、无数据或查询失败均返回带固定列名的空 DataFrame，不抛异常。
    """
    empty = pd.DataFrame(columns=ZT_FRAME_COLS)
    date = str(date)[:10]
    try:
        latest = db.query(
            "SELECT MAX(ts) AS ts FROM intraday_snapshots WHERE date = ?", (date,)
        )
        if latest.empty or not latest.iloc[0]["ts"]:
            return empty
        ts = str(latest.iloc[0]["ts"])
        rows = db.query(
            """
            SELECT s.code, s.name, s.boards, s.pct_chg, s.amount, s.is_broken,
                   s.is_zt, s.open, s.price, s.high, s.theme,
                   b.industry,
                   r.reason_raw, r.primary_theme_name, r.confidence,
                   r.float_market_cap, r.first_seal_time, r.seal_amount,
                   COALESCE(r.boards, s.boards) AS ths_boards
            FROM intraday_snapshots s
            LEFT JOIN stock_basic b ON b.code = s.code
            LEFT JOIN stock_limit_reason r ON r.date = s.date AND r.code = s.code
            WHERE s.date = ? AND s.ts = ? AND s.is_zt = TRUE
            ORDER BY s.amount DESC
            """,
            (date, ts),
        )
    except Exception as exc:  # noqa: BLE001 - 缺表/查询失败一律按空帧处理
        log.warning("盘中涨停帧查询失败 %s: %s", date, exc)
        return empty
    if rows is None or rows.empty:
        return empty

    frame = rows.copy()
    frame["code"] = frame["code"].map(_code_text)
    for col in ("name", "theme", "industry", "reason_raw", "first_seal_time"):
        frame[col] = frame[col].fillna("").astype(str)
    # 主因优先取涨停原因表，缺失时用快照主题兜底
    primary = frame["primary_theme_name"].fillna("").astype(str).str.strip()
    frame["primary_theme"] = primary.where(primary.ne(""), frame["theme"])
    frame["reason_confidence"] = frame["confidence"].fillna("").astype(str)
    for col in ("boards", "float_market_cap", "seal_amount", "ths_boards"):
        frame[col] = pd.to_numeric(frame[col], errors="coerce").fillna(0)
    frame["boards"] = frame["boards"].astype(int)
    frame["ths_boards"] = frame["ths_boards"].astype(int)
    for col in ("pct_chg", "amount"):
        frame[col] = pd.to_numeric(frame[col], errors="coerce").fillna(0.0)
    frame["is_broken"] = frame["is_broken"].fillna(False).astype(bool)
    frame["is_zt"] = True
    # 一字板：开盘价、最新价、最高价三者相等
    open_ = pd.to_numeric(frame["open"], errors="coerce")
    price = pd.to_numeric(frame["price"], errors="coerce")
    high = pd.to_numeric(frame["high"], errors="coerce")
    frame["is_one_word"] = (
        open_.notna() & price.notna() & high.notna()
        & (open_ == price) & (price == high)
    )
    frame["zt_5d"] = 0
    frame["zt_10d"] = 0
    frame["seal_quality"] = 0
    return frame[ZT_FRAME_COLS].reset_index(drop=True)


BARS_COLS = ["ts", "open", "high", "low", "close", "volume", "amount", "is_zt"]


def _bucket_ts(ts: str, interval: int = 3) -> str:
    """把 tick 时间归入 3 分钟桶；返回 HH:MM:00。"""
    text = str(ts)
    try:
        hour = int(text[11:13])
        minute = int(text[14:16])
    except (ValueError, IndexError):
        return text[11:19]
    minute = (minute // max(1, interval)) * interval
    return f"{hour:02d}:{minute:02d}:00"


def intraday_bars(
    db: Database,
    code: str,
    date: str | None = None,
    interval: int = 3,
) -> pd.DataFrame:
    """按时间合并两类行情，同一时刻优先完整明细，普通股不会在全量时点后停更。"""
    target = str(date)[:10] if date else _default_date(db)
    stock = _code_text(code)
    if not stock:
        return pd.DataFrame(columns=BARS_COLS)
    frame = db.query(
        "SELECT ts, price, volume, amount, is_zt FROM ("
        "SELECT ts, price, volume, amount, is_zt, 1 AS priority FROM intraday_snapshots "
        "WHERE date = ? AND code = ? UNION ALL "
        "SELECT ts, price, volume, amount, is_zt, 2 AS priority FROM intraday_quotes "
        "WHERE date = ? AND code = ?) "
        "QUALIFY row_number() OVER (PARTITION BY ts ORDER BY priority) = 1 ORDER BY ts",
        (target, stock, target, stock),
    )
    if frame.empty:
        return pd.DataFrame(columns=BARS_COLS)

    frame = frame.copy()
    frame["is_zt"] = frame["is_zt"].fillna(False)
    frame["bucket"] = frame["ts"].map(lambda value: _bucket_ts(value, interval))
    # 旧版轻量报价没有累计成交量。缺失时不重置累计值，避免下一条重复计量。
    for col in ("price", "volume", "amount"):
        frame[col] = pd.to_numeric(frame[col], errors="coerce").ffill().fillna(0.0)
    frame["vol_delta"] = frame["volume"].diff().fillna(frame["volume"]).clip(lower=0.0)
    frame["amt_delta"] = frame["amount"].diff().fillna(frame["amount"]).clip(lower=0.0)

    rows: list[dict] = []
    for bucket, group in frame.groupby("bucket", sort=True):
        prices = group["price"].to_numpy(dtype=float)
        rows.append(
            {
                "ts": f"{target} {bucket}",
                "open": round(float(prices[0]), 3),
                "high": round(float(prices.max()), 3),
                "low": round(float(prices.min()), 3),
                "close": round(float(prices[-1]), 3),
                "volume": round(float(group["vol_delta"].sum()), 2),
                "amount": round(float(group["amt_delta"].sum()), 2),
                "is_zt": bool(group["is_zt"].iloc[-1]),
            }
        )
    return pd.DataFrame(rows, columns=BARS_COLS)
