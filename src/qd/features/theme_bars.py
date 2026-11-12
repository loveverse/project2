"""主线分组板块指数 K 线：官方概念指数优先，缺失时按成分股等权合成。

口径：
- 官方路径读取 ``theme_index_daily`` 中 ``source in ('eastmoney', 'official')``
  的概念板块日线，按区间首个收盘价归一化到 100；
- 官方数据不足（覆盖不足 80%、末条滞后超过 3 个交易日或开高低收全等）时，
  用复盘分类成员（``_category_member_codes``）与 ``theme_cycle`` 的周期成员
  合成等权指数；周期成员为空时才回退最近 20 个交易日的 ``zt_frame``；
- 合成指数逐日按 ``open/high/low/close ÷ preclose`` 的成分均值累乘，
  首日基准 100，成交额为成分合计；
- 周期与阶段直接复用 ``theme_cluster.theme_cycle``。
- 读查询复用单条只读连接（``_QuerySession``），避免 DuckDB 逐次建连的开销。

缺表、查询失败或数据不足时返回 ``available: false`` 与 ``warnings``，不抛异常。
"""

from __future__ import annotations

import json
import threading
import time
from copy import deepcopy
from datetime import date as date_type, timedelta
from typing import Any

import pandas as pd

from qd.features.theme_cluster import _category_member_codes, theme_cycle, zt_frame
from qd.utils.calendar import now_cn

OFFICIAL_SOURCES = ("eastmoney", "official")
DEFAULT_TRADING_DAYS = 60
MAX_MEMBERS = 200
MAX_SELECTED = 250
ZT_FALLBACK_DAYS = 20
OFFICIAL_MIN_COVERAGE = 0.8
OFFICIAL_MAX_LAG = 3
BASE_VALUE = 100.0

_CACHE_TTL = 300.0
_CACHE_MAX = 64
_CACHE: dict[tuple, tuple[float, dict]] = {}
_CACHE_LOCK = threading.Lock()


class _QuerySession:
    """复用单条只读连接，规避每次 ``db.query`` 重新打开 DuckDB 连接的开销。

    持有数据库写锁直到会话结束，保证只读连接不会与写入连接同时存在；
    连接打开失败时自动退回原 ``db.query``。
    """

    def __init__(self, db):
        self._db = db
        self.path = str(getattr(db, "path", ""))
        self._lock = getattr(db, "_lock", None)
        self._conn = None

    def __enter__(self) -> "_QuerySession":
        if self._lock is not None:
            self._lock.acquire()
        try:
            self._conn = self._db.connect(read_only=True)
        except Exception:  # noqa: BLE001 - 建连失败时退回原查询
            self._conn = None
            if self._lock is not None:
                self._lock.release()
                self._lock = None
        return self

    def query(self, sql: str, params=None) -> pd.DataFrame:
        if self._conn is None:
            return self._db.query(sql, params)
        return self._conn.execute(sql, list(params) if params else None).df()

    def __exit__(self, exc_type, exc, tb) -> bool:
        try:
            if self._conn is not None:
                self._conn.close()
        finally:
            self._conn = None
            if self._lock is not None:
                self._lock.release()
                self._lock = None
        return False


def _empty(theme: str, warnings: list[str] | None = None, **extra: Any) -> dict:
    result = {
        "theme": theme,
        "available": False,
        "source": "",
        "base": BASE_VALUE,
        "base_date": "",
        "rows": [],
        "cycle": {
            "cycle_start": "",
            "launch_leader": {},
            "gain_leader": {},
            "stage_leader": {},
        },
        "stages": [],
        "warnings": list(warnings or []),
    }
    result.update(extra)
    return result


def _text(value: Any) -> str:
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    return str(value).strip()


def _num(value) -> float | None:
    try:
        if value is None or pd.isna(value):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _date(value: Any) -> str:
    text = _text(value)[:10]
    if not text:
        return ""
    try:
        date_type.fromisoformat(text)
    except ValueError:
        return ""
    return text


def _weekdays(start: str, end: str) -> list[str]:
    try:
        first, last = date_type.fromisoformat(start), date_type.fromisoformat(end)
    except ValueError:
        return []
    days: list[str] = []
    cur = first
    while cur <= last:
        if cur.weekday() < 5:
            days.append(cur.isoformat())
        cur += timedelta(days=1)
    return days


def _trading_days(db, start: str, end: str) -> list[str]:
    """区间交易日：日历 > 日线 distinct date > 工作日回退。"""
    try:
        frame = db.query(
            "SELECT date FROM trade_calendar WHERE date BETWEEN ? AND ? ORDER BY date",
            (start, end),
        )
        days = [_date(value) for value in frame["date"].tolist()] if not frame.empty else []
        days = [day for day in days if day]
        if days:
            return days
    except Exception:  # noqa: BLE001 - 缺表时退回日线/工作日
        pass
    try:
        frame = db.query(
            "SELECT DISTINCT date FROM daily_bars WHERE date BETWEEN ? AND ? ORDER BY date",
            (start, end),
        )
        days = [_date(value) for value in frame["date"].tolist()] if not frame.empty else []
        days = [day for day in days if day]
        if days:
            return days
    except Exception:  # noqa: BLE001 - 缺表时退回工作日
        pass
    days = _weekdays(start, end)
    return days or [end]


def _default_start(db, end: str) -> str:
    """默认起始日：end 往前 60 个交易日，缺日历时回退自然日。"""
    for sql in (
        "SELECT date FROM trade_calendar WHERE date <= ? ORDER BY date DESC LIMIT ?",
        "SELECT DISTINCT date FROM daily_bars WHERE date <= ? ORDER BY date DESC LIMIT ?",
    ):
        try:
            frame = db.query(sql, (end, DEFAULT_TRADING_DAYS))
            days = sorted(_date(value) for value in frame["date"].tolist()) if not frame.empty else []
            days = [day for day in days if day]
            if len(days) >= 2:
                return days[0]
        except Exception:  # noqa: BLE001 - 缺表时继续回退
            continue
    try:
        fallback = date_type.fromisoformat(end) - timedelta(days=DEFAULT_TRADING_DAYS)
    except ValueError:
        return end
    return fallback.isoformat()


def _latest_bar_date(db, end: str) -> str:
    try:
        frame = db.query("SELECT MAX(date) AS d FROM daily_bars WHERE date <= ?", (end,))
        latest = _date(frame.iloc[0]["d"]) if frame is not None and not frame.empty else ""
        if latest:
            return latest
    except Exception:  # noqa: BLE001 - 缺表时以 end 作为最新交易日
        pass
    return end


def _index_codes(db, theme: str) -> list[str]:
    """收集题材对应的指数代码：证据 index_code 优先，注册表/成员表补充。"""
    codes: list[str] = []

    def _add(value: Any) -> None:
        for part in _text(value).replace("，", ",").split(","):
            code = part.strip()
            if code and code.upper().startswith("BK") and code not in codes:
                codes.append(code)

    try:
        frame = db.query(
            "SELECT evidence_json FROM theme_strength_daily WHERE theme_name = ? "
            "ORDER BY date DESC LIMIT 20",
            (theme,),
        )
        for raw in frame["evidence_json"].tolist() if not frame.empty else []:
            try:
                payload = json.loads(raw) if isinstance(raw, str) else {}
            except (TypeError, ValueError):
                payload = {}
            if isinstance(payload, dict):
                _add(payload.get("index_code"))
    except Exception:  # noqa: BLE001 - 缺表时继续用注册表兜底
        pass
    try:
        frame = db.query(
            "SELECT theme_code FROM theme_registry WHERE theme_name = ?", (theme,)
        )
        for value in frame["theme_code"].tolist() if not frame.empty else []:
            _add(value)
    except Exception:  # noqa: BLE001 - 缺表时继续用成员表兜底
        pass
    try:
        frame = db.query(
            "SELECT DISTINCT theme_code FROM stock_theme_membership WHERE theme_name = ?",
            (theme,),
        )
        for value in frame["theme_code"].tolist() if not frame.empty else []:
            _add(value)
    except Exception:  # noqa: BLE001 - 缺表时忽略
        pass
    return codes


def _official_rows(
    db, codes: list[str], start: str, end: str, trading_days: list[str]
) -> dict | None:
    """官方指数路径：返回归一化后的 K 线；不满足条件返回 None。"""
    if not codes:
        return None
    placeholders = ",".join("?" for _ in codes)
    try:
        frame = db.query(
            "SELECT theme_code, date, open, high, low, close, pct_chg, amount "
            "FROM theme_index_daily "
            f"WHERE theme_code IN ({placeholders}) AND date BETWEEN ? AND ? "
            "AND lower(source) IN ('eastmoney', 'official') "
            "ORDER BY date",
            (*codes, start, end),
        )
    except Exception:  # noqa: BLE001 - 缺表按无官方数据处理
        return None
    if frame is None or frame.empty:
        return None

    frame = frame.copy()
    frame["date"] = frame["date"].astype(str).str[:10]
    for column in ("open", "high", "low", "close", "pct_chg", "amount"):
        frame[column] = pd.to_numeric(frame[column], errors="coerce")

    best: tuple[tuple[float, int], pd.DataFrame] | None = None
    for _, group in frame.groupby("theme_code", sort=False):
        rows = group.dropna(subset=["open", "high", "low", "close"])
        rows = rows[(rows["open"] > 0) & (rows["high"] > 0) & (rows["low"] > 0) & (rows["close"] > 0)]
        if len(rows) < 2:
            continue
        flat = (
            ((rows["high"] - rows["low"]).abs() < 1e-9)
            & ((rows["close"] - rows["open"]).abs() < 1e-9)
        )
        if bool(flat.all()):
            continue
        dates = sorted(set(rows["date"].tolist()))
        coverage = len(set(dates) & set(trading_days)) / len(trading_days) if trading_days else 1.0
        if coverage < OFFICIAL_MIN_COVERAGE:
            continue
        max_date = dates[-1]
        lag = sum(1 for day in trading_days if day > max_date)
        if lag > OFFICIAL_MAX_LAG:
            continue
        score = (coverage, len(rows))
        if best is None or score > best[0]:
            best = (score, rows.sort_values("date", kind="stable"))

    if best is None:
        return None

    rows = best[1]
    base_close = float(rows.iloc[0]["close"])
    if base_close <= 0:
        return None
    output: list[dict] = []
    previous: float | None = None
    for _, row in rows.iterrows():
        close = float(row["close"])
        pct = _num(row.get("pct_chg"))
        if previous is None:
            pct = pct if pct is not None else 0.0
        else:
            pct = (close / previous - 1.0) * 100.0
        previous = close
        factor = BASE_VALUE / base_close
        output.append({
            "date": str(row["date"])[:10],
            "open": round(float(row["open"]) * factor, 4),
            "high": round(float(row["high"]) * factor, 4),
            "low": round(float(row["low"]) * factor, 4),
            "close": round(close * factor, 4),
            "volume": 0.0,
            "amount": round(float(row["amount"]), 2) if pd.notna(row["amount"]) else 0.0,
            "pct_chg": round(pct, 4),
        })
    return {
        "source": "official",
        "base_date": output[0]["date"],
        "rows": output,
    }


def _intraday_rows(db, day: str, codes: list[str]) -> dict[str, dict]:
    """当日盘中最新快照：code -> 价格字段。"""
    if not codes:
        return {}
    placeholders = ",".join("?" for _ in codes)
    try:
        frame = db.query(
            "SELECT code, price, open, high, low, preclose, volume, amount FROM ("
            "SELECT code, price, open, high, low, preclose, volume, amount, "
            "ROW_NUMBER() OVER (PARTITION BY code ORDER BY ts DESC) AS rn "
            f"FROM intraday_snapshots WHERE date = ? AND code IN ({placeholders})"
            ") WHERE rn = 1",
            (day, *codes),
        )
    except Exception:  # noqa: BLE001 - 缺表/无盘中数据时返回空
        return {}
    if frame is None or frame.empty:
        return {}
    return {
        _text(row.get("code")): {
            "open": _num(row.get("open")),
            "high": _num(row.get("high")),
            "low": _num(row.get("low")),
            "close": _num(row.get("price")),
            "preclose": _num(row.get("preclose")),
            "volume": _num(row.get("volume")) or 0.0,
            "amount": _num(row.get("amount")) or 0.0,
        }
        for _, row in frame.iterrows()
        if _text(row.get("code"))
    }


def _load_bars(db, codes: list[str], start: str, end: str) -> pd.DataFrame:
    if not codes:
        return pd.DataFrame()
    placeholders = ",".join("?" for _ in codes)
    try:
        frame = db.query(
            "SELECT date, code, open, high, low, close, preclose, volume, amount "
            "FROM daily_bars "
            f"WHERE code IN ({placeholders}) AND date BETWEEN ? AND ?",
            (*codes, start, end),
        )
    except Exception:  # noqa: BLE001 - 缺表按无数据处理
        return pd.DataFrame()
    if frame is None or frame.empty:
        return pd.DataFrame()
    frame = frame.copy()
    frame["date"] = frame["date"].astype(str).str[:10]
    frame["code"] = frame["code"].astype(str)
    for column in ("open", "high", "low", "close", "preclose", "volume", "amount"):
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    return frame


def _amount_map(db, codes: list[str], day: str) -> dict[str, float]:
    if not codes:
        return {}
    placeholders = ",".join("?" for _ in codes)
    for sql in (
        "SELECT code, amount FROM stock_daily_features WHERE date = ? AND code IN "
        f"({placeholders})",
        "SELECT code, amount FROM daily_bars WHERE date = ? AND code IN "
        f"({placeholders})",
    ):
        try:
            frame = db.query(sql, (day, *codes))
        except Exception:  # noqa: BLE001 - 缺表时继续回退
            continue
        if frame is None or frame.empty:
            continue
        return {
            _text(row.get("code")): float(_num(row.get("amount")) or 0.0)
            for _, row in frame.iterrows()
            if _text(row.get("code"))
        }
    return {}


def _theme_zt_codes(db, theme: str, days: list[str]) -> set[str]:
    codes: set[str] = set()
    for day in days:
        try:
            frame = zt_frame(db, day)
        except Exception:  # noqa: BLE001 - 单日数据异常不影响整体
            continue
        if frame is None or frame.empty or "review_category" not in frame.columns:
            continue
        matched = frame.loc[frame["review_category"].astype(str) == theme, "code"]
        codes.update(_text(value) for value in matched.tolist() if _text(value))
    return codes


def _synthetic_rows(
    db,
    theme: str,
    start: str,
    end: str,
    days: list[str],
    cycle_members: set[str],
    warnings: list[str],
) -> dict | None:
    members = set(_category_member_codes(db, theme))
    zt_codes: set[str] = set()
    if cycle_members:
        # 周期成员已覆盖周期内涨停股，无需再逐日扫描 zt_frame。
        members |= cycle_members
    else:
        zt_codes = _theme_zt_codes(db, theme, days[-ZT_FALLBACK_DAYS:])
        members |= zt_codes
    candidates = set(members)
    if not candidates:
        warnings.append("板块无可用成员或成分数据")
        return None

    latest = _latest_bar_date(db, end)
    amounts = _amount_map(db, sorted(candidates), latest)
    ranked = sorted(
        candidates,
        key=lambda code: (-amounts.get(code, 0.0), code),
    )
    forced = (cycle_members | zt_codes) & candidates
    selected = set(ranked[:MAX_MEMBERS]) | forced
    if len(selected) > MAX_SELECTED:
        # 强制保留周期成员/涨停股，其余按成交额排序截断。
        ordered = [code for code in ranked if code in forced] + [
            code for code in ranked if code in selected and code not in forced
        ]
        selected = set(ordered[:MAX_SELECTED])

    bars = _load_bars(db, sorted(selected), start, end)
    if not bars.empty:
        selected &= set(bars["code"].tolist())
    else:
        selected = set()
    if end == now_cn().date().isoformat():
        # 当日日线未落库时用盘中快照补齐；仅保留能取到快照的代码。
        snapshots = _intraday_rows(db, end, sorted(selected | forced))
        if snapshots:
            have = set(zip(bars["date"].tolist(), bars["code"].tolist())) if not bars.empty else set()
            supplement: list[dict] = []
            for code, item in snapshots.items():
                if (end, code) in have:
                    continue
                supplement.append({"date": end, "code": code, **item})
            if supplement:
                bars = pd.concat([bars, pd.DataFrame(supplement)], ignore_index=True)
            selected |= set(snapshots)
    if len(selected) < 2:
        warnings.append("板块成员不足（<2 只）")
        return {"selected": selected, "rows": []}
    if bars.empty:
        warnings.append("板块缺少日线数据")
        return {"selected": selected, "rows": []}

    bars = bars[bars["code"].isin(selected)]
    output: list[dict] = []
    previous: float | None = None
    for day in days:
        frame = bars[bars["date"] == day]
        if frame.empty:
            continue
        valid = frame[
            (frame["preclose"] > 0)
            & (frame["open"] > 0)
            & (frame["high"] > 0)
            & (frame["low"] > 0)
            & (frame["close"] > 0)
        ]
        if len(valid) < 2:
            continue
        open_ratio = float((valid["open"] / valid["preclose"]).mean())
        high_ratio = float((valid["high"] / valid["preclose"]).mean())
        low_ratio = float((valid["low"] / valid["preclose"]).mean())
        close_ratio = float((valid["close"] / valid["preclose"]).mean())
        prev_close = BASE_VALUE if previous is None else previous
        index_open = prev_close * open_ratio
        index_high = prev_close * high_ratio
        index_low = prev_close * low_ratio
        index_close = prev_close * close_ratio
        output.append({
            "date": day,
            "open": round(index_open, 4),
            "high": round(index_high, 4),
            "low": round(index_low, 4),
            "close": round(index_close, 4),
            "volume": round(float(valid["volume"].fillna(0.0).sum()), 2),
            "amount": round(float(valid["amount"].fillna(0.0).sum()), 2),
            "pct_chg": round((index_close / prev_close - 1.0) * 100.0, 4),
        })
        previous = index_close

    if len(output) < 2:
        warnings.append("有效交易日不足（<2 天）")
        return {"selected": selected, "rows": output}
    return {"selected": selected, "rows": output}


def _load_cycle(
    db, theme: str, end: str, start: str
) -> tuple[dict, dict, list[dict], list[str]]:
    """一次计算周期，同时供阶段标注与周期成员复用。"""
    warnings: list[str] = []
    cycle: dict = {}
    try:
        cycle = theme_cycle(db, theme, end, category=theme) or {}
    except Exception as exc:  # noqa: BLE001 - 周期失败只降级为空
        warnings.append(f"周期计算失败：{exc}")
    stages = [
        stage
        for stage in (cycle.get("cycle_stages") or [])
        if _text(stage.get("start")) <= end and _text(stage.get("end")) >= start
    ]
    block = {
        "cycle_start": _text(cycle.get("cycle_start")),
        "launch_leader": cycle.get("cycle_launch_leader") or {},
        "gain_leader": cycle.get("cycle_gain_leader") or {},
        "stage_leader": cycle.get("stage_leader") or {},
    }
    return cycle, block, stages, warnings


def _build(
    db, theme: str, start: str, end: str, days: list[str]
) -> dict:
    warnings: list[str] = []
    cycle_raw, cycle_block, stages, cycle_warnings = _load_cycle(db, theme, end, start)
    warnings.extend(cycle_warnings)
    cycle_members = {
        _text(item.get("code"))
        for item in (cycle_raw.get("cycle_members") or [])
        if _text(item.get("code"))
    }
    official = _official_rows(db, _index_codes(db, theme), start, end, days)
    if official is not None:
        source = "official"
        rows = official["rows"]
        base_date = official["base_date"]
    else:
        synthetic = _synthetic_rows(
            db, theme, start, end, days, cycle_members, warnings
        )
        source = "equal_weight"
        rows = synthetic["rows"] if synthetic else []
        base_date = rows[0]["date"] if rows else ""
        if rows:
            warnings.append("官方板块指数数据不足，已按成分等权合成")

    available = len(rows) >= 2
    return {
        "theme": theme,
        "available": available,
        "source": source,
        "base": BASE_VALUE,
        "base_date": base_date,
        "rows": rows,
        "cycle": cycle_block,
        "stages": stages,
        "warnings": warnings,
    }


def _cache_get(key: tuple) -> dict | None:
    now = time.monotonic()
    with _CACHE_LOCK:
        item = _CACHE.get(key)
        if item is None:
            return None
        if now - item[0] > _CACHE_TTL:
            _CACHE.pop(key, None)
            return None
        return deepcopy(item[1])


def _cache_put(key: tuple, value: dict) -> None:
    with _CACHE_LOCK:
        if len(_CACHE) >= _CACHE_MAX:
            oldest = min(_CACHE.items(), key=lambda pair: pair[1][0])[0]
            _CACHE.pop(oldest, None)
        _CACHE[key] = (time.monotonic(), deepcopy(value))


def theme_has_index(db, theme: str) -> bool:
    """轻量判断该分组是否能画出板块指数 K 线。"""
    name = _text(theme)
    if not name:
        return False
    codes = _index_codes(db, name)
    if codes:
        placeholders = ",".join("?" for _ in codes)
        try:
            frame = db.query(
                "SELECT COUNT(*) AS n FROM theme_index_daily "
                f"WHERE theme_code IN ({placeholders}) "
                "AND lower(source) IN ('eastmoney', 'official')",
                tuple(codes),
            )
            if frame is not None and not frame.empty and int(frame.iloc[0]["n"] or 0) >= 2:
                return True
        except Exception:  # noqa: BLE001 - 缺表时继续检查其它来源
            pass
    try:
        frame = db.query("SELECT MAX(date) AS d FROM stock_daily_features")
        latest = _date(frame.iloc[0]["d"]) if frame is not None and not frame.empty else ""
        if latest:
            zt = zt_frame(db, latest)
            if not zt.empty and (zt["review_category"].astype(str) == name).any():
                return True
    except Exception:  # noqa: BLE001 - 缺表按无法判断处理
        pass
    try:
        return len(_category_member_codes(db, name)) >= 2
    except Exception:  # noqa: BLE001 - 成员查询失败返回 False
        return False


def build_theme_bars(
    db, theme: str, start: str | None = None, end: str | None = None
) -> dict:
    """板块指数 K 线：官方概念指数优先，缺失时按成员等权合成。"""
    name = _text(theme)
    if not name:
        return _empty(name, ["缺少板块名称"])
    end_text = _date(end) if end else ""
    start_text = _date(start) if start else ""
    warnings: list[str] = []
    if end and not end_text:
        warnings.append("end 日期格式无效，已使用当天")
    if start and not start_text:
        warnings.append("start 日期格式无效，已使用默认区间")
    end_text = end_text or now_cn().date().isoformat()
    if not start_text:
        start_text = _default_start(db, end_text)
    if start_text > end_text:
        return _empty(name, warnings + ["起始日期晚于结束日期"], start=start_text, end=end_text)

    latest = _latest_bar_date(db, end_text)
    key = (str(getattr(db, "path", id(db))), name, start_text, end_text, latest)
    cached = _cache_get(key)
    if cached is not None:
        return cached

    try:
        with _QuerySession(db) as session:
            days = _trading_days(session, start_text, end_text)
            result = _build(session, name, start_text, end_text, days)
        result["start"] = start_text
        result["end"] = end_text
        result["warnings"] = warnings + result.get("warnings", [])
    except Exception as exc:  # noqa: BLE001 - 任何查询失败都降级为空，不抛异常
        return _empty(name, warnings + [f"板块 K 线生成失败：{exc}"], start=start_text, end=end_text)
    if result["available"]:
        _cache_put(key, result)
    return result
