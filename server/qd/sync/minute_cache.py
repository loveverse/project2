"""分钟线与竞价缓存：本地表优先，当日交易时段强制刷新，失败自动降级。"""

from __future__ import annotations

import datetime as dt

import pandas as pd

from qd.config import load_config
from qd.logging import get_logger
from qd.providers import minute as minute_provider
from qd.providers import tencent_minute
from qd.store.db import Database
from qd.store.five_archive import ArchiveError, FiveArchive, archive_root, resample_stock
from qd.sync.intraday_sync import market_status
from qd.utils.calendar import now_cn
from qd.utils.symbols import board_of, normalize_code

log = get_logger("sync.minute")

MINUTE_COLS = [
    "ts", "open", "high", "low", "close", "volume", "amount", "avg_price",
]
MINUTE_DB_COLS = [
    "code", "ts", "period", "open", "high", "low", "close", "volume", "amount",
    "avg_price", "source",
]
AUCTION_DB_COLS = ["code", "date", "segment", "ts", "price", "volume", "amount", "source"]
AUCTION_COLS = ["ts", "price", "volume", "amount"]

NO_MINUTE_REASON = "分钟数据仅支持最近约 5 个交易日（无数据或数据源不可用）"
NO_OPEN_AUCTION_REASON = "早盘竞价数据尚未生成或数据源不可用"
HISTORY_OPEN_AUCTION_REASON = "早盘竞价仅当日抓取，历史仅保留计划候选"
TAIL_WAIT_REASON = "尾盘撮合尚未开始"
TAIL_NO_DATA_REASON = "尾盘分钟数据不可用（仅最近约 5 个交易日可回溯）"

# 连续竞价时段（字符串 HH:MM 可直接比较）
CONTINUOUS_SEGMENTS = (("09:30", "11:30"), ("13:00", "15:00"))
TAIL_START = "14:57"


def _number(value, digits: int | None = None) -> float:
    try:
        if value is None or pd.isna(value):
            return 0.0
        result = float(value)
    except (TypeError, ValueError):
        return 0.0
    return result if digits is None else round(result, digits)


def _text(value) -> str:
    return "" if value is None or pd.isna(value) else str(value).strip()


def _hhmm(value) -> str:
    """把完整时间戳或 HH:MM:SS 统一成 HH:MM。"""
    text = str(value or "")
    if len(text) >= 16:
        return text[11:16]
    if len(text) >= 5:
        return text[:5]
    return text


def _name(db: Database, code: str) -> str:
    try:
        row = db.query("SELECT name FROM stock_basic WHERE code = ?", (code,))
    except Exception:  # noqa: BLE001 - 旧库缺表时按空名处理
        return ""
    return "" if row.empty else _text(row.iloc[0]["name"])


def _retention_days() -> int:
    try:
        schedule = (load_config() or {}).get("schedule", {}) or {}
        return int(schedule.get("minute_retention_days", 10) or 0)
    except Exception:  # noqa: BLE001 - 配置不可用时使用默认值
        return 10


def _row_dicts(frame: pd.DataFrame) -> list[dict]:
    if frame is None or frame.empty:
        return []
    rows: list[dict] = []
    for item in frame.to_dict("records"):
        rows.append({
            "ts": _text(item.get("ts")),
            "open": _number(item.get("open")),
            "high": _number(item.get("high")),
            "low": _number(item.get("low")),
            "close": _number(item.get("close")),
            "volume": _number(item.get("volume")),
            "amount": _number(item.get("amount")),
            "avg_price": _number(item.get("avg_price")),
        })
    return rows


def _read_cache(db: Database, code: str, date: str, period: int, days: int) -> pd.DataFrame:
    """读取本地分钟线；days>1 时取 date 之前一段时间（保留原始行）。"""
    try:
        if days > 1:
            start_day = (dt.date.fromisoformat(date) - dt.timedelta(days=2 * days)).isoformat()
            return db.query(
                "SELECT * FROM stock_minute_bars WHERE code = ? AND period = ? "
                "AND ts BETWEEN ? || ' ' AND ? || ' 23:59:59' ORDER BY ts",
                (code, period, start_day, date),
            )
        return db.query(
            "SELECT * FROM stock_minute_bars WHERE code = ? AND period = ? "
            "AND ts LIKE ? || '%' ORDER BY ts",
            (code, period, date),
        )
    except Exception:  # noqa: BLE001 - 旧库缺表时视为无缓存
        return pd.DataFrame(columns=MINUTE_COLS)


def _normalize_frame(frame: pd.DataFrame, date: str) -> pd.DataFrame:
    if frame is None or frame.empty or "ts" not in frame.columns:
        return pd.DataFrame(columns=MINUTE_COLS)
    out = frame.copy()
    out["ts"] = out["ts"].astype(str)
    out = out[out["ts"].str.len() >= 16]
    out = out[out["ts"].str[:10] <= date]
    for col in ("open", "high", "low", "close", "volume", "amount", "avg_price"):
        if col not in out.columns:
            out[col] = 0.0
        out[col] = pd.to_numeric(out[col], errors="coerce").fillna(0.0)
    return out[MINUTE_COLS].drop_duplicates("ts", keep="last").sort_values("ts").reset_index(drop=True)


def _fetch(
    code: str, date: str, period: int, days: int, provider
) -> pd.DataFrame:
    try:
        day = dt.date.fromisoformat(date)
    except ValueError:
        return pd.DataFrame(columns=MINUTE_COLS)
    if days == 1:
        start = f"{date} 09:30:00"
    else:
        start_day = (day - dt.timedelta(days=days * 2)).isoformat()
        start = f"{start_day} 09:30:00"
    end = f"{date} 15:00:00"
    try:
        frame = provider.minute_bars(code, start, end, period)
    except Exception as exc:  # noqa: BLE001 - 数据源异常降级到缓存
        log.warning("分钟线拉取失败 %s: %s", code, exc)
        return pd.DataFrame(columns=MINUTE_COLS)
    frame = _normalize_frame(frame, date)
    # 部分数据源按最近交易日返回，不能把前一天的分钟点拼到当天分时。
    return frame[frame["ts"].str[:10] >= start[:10]]


def _upsert(db: Database, code: str, period: int, frame: pd.DataFrame) -> None:
    if frame.empty:
        return
    out = frame.copy()
    out["code"] = code
    out["period"] = int(period)
    if "source" not in out:
        out["source"] = "akshare"
    db.upsert("stock_minute_bars", out[MINUTE_DB_COLS], MINUTE_DB_COLS)


def _supplement_minutes(code: str, date: str, fresh: pd.DataFrame, cached: pd.DataFrame) -> pd.DataFrame:
    """仅用腾讯当日分钟线补缺，保留主源已有的真实成交额。"""
    fallback = tencent_minute.minute_bars(code, timeout=3.0, wait_for_host=False)
    extra = _normalize_frame(fallback, date)
    extra = extra[(extra["ts"].str[:10] == date) & ~extra["ts"].isin(fresh["ts"])]
    if not cached.empty:
        original = cached.loc[cached["source"] == "akshare", "ts"]
        extra = extra[~extra["ts"].isin(original)]
    if extra.empty:
        return fresh
    extra = extra.assign(source="tencent_live")
    return extra if fresh.empty else pd.concat([fresh, extra], ignore_index=True).sort_values("ts")


def _cleanup(db: Database, date: str) -> None:
    """按 minute_retention_days 清理超期分钟线；0 表示不清理。"""
    retention = _retention_days()
    if retention <= 0:
        return
    try:
        cutoff = (dt.date.fromisoformat(date) - dt.timedelta(days=retention)).isoformat()
        db.execute("DELETE FROM stock_minute_bars WHERE substr(ts, 1, 10) < ?", (cutoff,))
    except Exception as exc:  # noqa: BLE001 - 清理失败不影响本次返回
        log.warning("分钟线清理失败 %s: %s", date, exc)


def load_minutes(
    db: Database,
    code: str,
    date: str,
    period: int = 1,
    days: int = 1,
    provider=None,
) -> dict:
    """归档日期由只读分区负责。实时、北交所及归档之外的日期使用原缓存服务。"""
    code = normalize_code(code)
    date = str(date or "")[:10]
    period, days = int(period), max(1, int(days))
    # 历史分页只扩大本地归档窗口，在线服务及实时缓存仍使用原来的上限。
    live_days = min(days, 10)
    if period not in (5, 15, 30, 60) or not code or board_of(code) == "bj":
        return _load_current(db, code, date, period, live_days, provider)
    try:
        target = dt.date.fromisoformat(date)
    except ValueError:
        return _load_current(db, code, date, period, live_days, provider)
    root = archive_root()
    if not root or not (root / "candidate.json").is_file():
        return _load_current(db, code, date, period, live_days, provider)
    now = now_cn()
    today = now.date().isoformat()
    base = dict(code=code, name=_name(db, code), date=date, period=period, days=days,
                available=False, rows=[], source="five_archive", reason="")
    try:
        archive = FiveArchive(root)
        history = [d for d in archive.dates if d <= date and d < today]
        if not history or (days == 1 and history[-1] != date):
            return _load_current(db, code, date, period, live_days, provider)
        last = history[-1]
        if (target - dt.date.fromisoformat(last)).days > 2 * live_days + 3:
            current = _load_current(db, code, date, period, live_days, provider, after=last)
            current["older_date"] = last
            current["reason"] = "，".join(filter(None, [current.get("reason"), f"历史归档截至 {last}，中间可能有缺口"]))
            return current
        # 周末和节假日仍显示最近交易日。跨到新交易日时，只接受归档末日之后的在线行。
        live = None
        if date > last and (date > archive.dates[-1] or date >= today):
            newer = db.query("SELECT date FROM trade_calendar WHERE date>? AND date<=?", (last, date))
            if not newer.empty or (date == today and market_status(db) != "休市"):
                live = _load_current(db, code, date, period, live_days, provider, after=last)
        recent = [row for row in (live or {}).get("rows", []) if last < row["ts"][:10] <= date]
        recent_dates = sorted({r["ts"][:10] for r in recent})[-days:]
        recent = [r for r in recent if r["ts"][:10] in recent_dates]
        window = history[-(days - len(recent_dates)):] if len(recent_dates) < days else []
        # 游标按扫描过的交易日推进，停牌、未上市、待复核的空页也能继续向前翻。
        remaining = len(history) - len(window)
        base["older_date"] = history[remaining - 1] if remaining else None
        skipped, rows = [], []
        for day in window:
            if code in archive.excluded(day):
                skipped.append(day)
                continue
            frame = archive.read(day, "15:00", code)
            rows.extend(_row_dicts(resample_stock(frame, period)))
        notes = []
        if skipped:
            notes.append("量价待复核，已排除 " + "、".join(skipped))
        if live and live.get("reason"):
            notes.append(live["reason"])
        if recent:
            base["source"] = "five_mixed" if rows else live["source"]
        elif live:
            notes.append(f"最新可用归档截至 {last}")
        rows.extend(recent)
        if not rows and not notes:
            notes.append("所选交易日无可用行情，可能停牌或未上市")
        if rows:
            base["date"] = rows[-1]["ts"][:10]
        base.update(rows=rows, available=bool(rows), reason="，".join(notes), excluded_dates=skipped)
    except ArchiveError as exc:
        base.update(reason=str(exc), archive_error=True, older_date=None)
    return base


def _load_current(
    db: Database,
    code: str,
    date: str,
    period: int = 1,
    days: int = 1,
    provider=None,
    *,
    after: str = "",
) -> dict:
    """读取/拉取分钟 K，返回统一结构；失败时优先回退本地缓存。"""
    code = normalize_code(code)
    date = str(date or "")[:10]
    period = int(period)
    days = max(1, int(days))
    provider = provider or minute_provider
    result = {
        "code": code,
        "name": _name(db, code),
        "date": date,
        "period": period,
        "days": days,
        "available": False,
        "rows": [],
        "source": "",
        "reason": "",
    }
    if not code or not date:
        result["reason"] = "股票代码或日期非法"
        return result
    try:
        dt.date.fromisoformat(date)
    except ValueError:
        result["reason"] = "日期格式非法"
        return result

    cached = _read_cache(db, code, date, period, days)
    if after and not cached.empty:
        cached = cached[cached["ts"].astype(str).str[:10] > after]
    now = now_cn()
    status = market_status(db) if date == now.date().isoformat() else ""
    # 午休和收盘前最后一次轮询往往早于最后一根 K 线，补至该时段末尾后复用缓存。
    end = {"午间休市": "11:30", "已收盘": "15:00"}.get(status)
    latest = "" if cached.empty else str(cached.iloc[-1]["ts"])[:16]
    refresh = status == "交易中" or (end is not None and latest < f"{date} {end}")
    if days == 1 and status == "集合竞价" and cached.empty:
        result["reason"] = "连续竞价尚未开始"
        return result

    frame = cached
    source = "cache"
    notes = []
    if refresh or cached.empty:
        fresh = _fetch(code, date, period, days, provider).assign(source="akshare")
        if after and not fresh.empty:
            fresh = fresh[fresh["ts"].astype(str).str[:10] > after]
        # 允许一分钟线发布有两分钟延迟，午休和收盘时则核对最后一根。
        due = end or (now - dt.timedelta(minutes=2)).strftime("%H:%M")
        if "11:30" < due < "13:00":
            due = "11:30"
        target = f"{date} {due}" if refresh and period == 1 and days == 1 else ""
        if target and provider is minute_provider and (fresh.empty or str(fresh.iloc[-1]["ts"]) < target):
            fresh = _supplement_minutes(code, date, fresh, cached)
        if not fresh.empty:
            # 供应商可能在 14:59:30 就返回以 15:00 标记的未完成柱。
            # 实时图可以展示它，但不能让它阻止午休或收盘后的最后一次补查。
            complete = fresh[fresh["ts"] <= now.strftime("%Y-%m-%d %H:%M:%S")] if refresh else fresh
            _upsert(db, code, period, complete)
            _cleanup(db, date)
            source = fresh.iloc[-1]["source"]
            newest = str(fresh.iloc[-1]["ts"])[:16]
            if newest < latest:
                notes.append(f"上游数据较旧，已保留截至 {latest} 的缓存")
            elif newest < target or (end and newest < f"{date} {end}") or (refresh and newest[:10] < date):
                notes.append(f"分钟数据暂时只到 {newest}")
            # 增量或延迟响应只覆盖同一时间点，保留缓存里的其余分钟。
            frame = fresh
            if not cached.empty:
                frame = pd.concat([cached, frame]).drop_duplicates("ts", keep="last").sort_values("ts")
        elif not cached.empty:
            source = "cache"
            notes.append(f"本次未获取到行情，显示截至 {latest} 的缓存")
        else:
            result["reason"] = NO_MINUTE_REASON
            return result

    if frame["source"].isin(["tencent_live", "tencent"]).any():
        notes.append("腾讯分时的成交额和均价为估算值")
    result.update(available=True, rows=_row_dicts(frame), source="tencent" if source == "tencent_live" else source,
                  reason="，".join(notes))
    return result


def _preclose(db: Database, code: str, date: str) -> float:
    try:
        row = db.query(
            "SELECT preclose FROM daily_bars WHERE code = ? AND date = ?", (code, date)
        )
        if not row.empty:
            value = _number(row.iloc[0]["preclose"])
            if value > 0:
                return value
    except Exception as exc:  # noqa: BLE001 - 缺表时回退历史收盘
        log.debug("读取昨收失败: %s", exc)
    try:
        row = db.query(
            "SELECT close FROM daily_bars WHERE code = ? AND date < ? "
            "ORDER BY date DESC LIMIT 1",
            (code, date),
        )
        if not row.empty:
            value = _number(row.iloc[0]["close"])
            if value > 0:
                return value
    except Exception as exc:  # noqa: BLE001
        log.debug("读取历史收盘失败: %s", exc)
    return 0.0


def _in_continuous(hhmm: str) -> bool:
    return any(start <= hhmm <= end for start, end in CONTINUOUS_SEGMENTS)


def _default_intraday_date(db: Database, code: str) -> str:
    """交易日优先今日；休市或非交易日回退最新分钟/竞价/日线日期。"""
    today = now_cn().date().isoformat()
    status = market_status(db)
    # 集合竞价/交易中/午休/已收盘都说明今天是有效交易日，直接看今日分时。
    if status in ("集合竞价", "交易中", "午间休市", "已收盘"):
        return today
    latest = ""
    for table, column in (("stock_minute_bars", "ts"), ("stock_auction_bars", "date"), ("daily_bars", "date")):
        try:
            row = db.query(
                f"SELECT MAX({column}) AS value FROM {table} WHERE code = ? AND {column} <= ?",
                (code, today + " 23:59:59"),
            )
            if not row.empty:
                latest = max(latest, _text(row.iloc[0]["value"])[:10])
        except Exception as exc:  # noqa: BLE001 - 缺表则继续回退
            log.debug("读取 %s 最新日期失败: %s", table, exc)
    return latest or today


def _empty_summary() -> dict:
    return {
        "open": None, "high": None, "low": None, "last": None, "pct": None,
        "volume": 0.0, "amount": 0.0,
    }


def _summary(frame: pd.DataFrame, preclose: float) -> dict:
    if frame is None or frame.empty:
        return _empty_summary()
    closes = pd.to_numeric(frame["close"], errors="coerce").dropna()
    if closes.empty:
        return _empty_summary()
    first = float(closes.iloc[0])
    last = float(closes.iloc[-1])
    pct = (last / preclose - 1) * 100 if preclose > 0 else 0.0
    return {
        "open": round(first, 4),
        "high": round(float(closes.max()), 4),
        "low": round(float(closes.min()), 4),
        "last": round(last, 4),
        "pct": round(pct, 4),
        "volume": round(float(pd.to_numeric(frame["volume"], errors="coerce").fillna(0.0).sum()), 2),
        "amount": round(float(pd.to_numeric(frame["amount"], errors="coerce").fillna(0.0).sum()), 2),
    }


def _auction_points(frame: pd.DataFrame) -> list[dict]:
    if frame is None or frame.empty:
        return []
    points = []
    for item in frame.to_dict("records"):
        points.append({
            "ts": _hhmm(item.get("ts")),
            "price": _number(item.get("price")),
            "volume": _number(item.get("volume")),
            "amount": _number(item.get("amount")),
        })
    points.sort(key=lambda point: point["ts"])
    return points


def _upsert_open_auction(db: Database, code: str, date: str, frame: pd.DataFrame) -> None:
    if frame is None or frame.empty:
        return
    out = frame[AUCTION_COLS].copy()
    out["code"] = code
    out["date"] = date
    out["segment"] = "open"
    out["source"] = "akshare"
    try:
        db.upsert("stock_auction_bars", out[AUCTION_DB_COLS], AUCTION_DB_COLS)
    except Exception as exc:  # noqa: BLE001 - 归档失败不影响当日展示
        log.warning("竞价归档失败 %s %s: %s", code, date, exc)


def _read_open_auction(db: Database, code: str, date: str) -> pd.DataFrame:
    """读取已归档的早盘竞价；优先逐 tick 表，旧数据回退 auction_snapshots。"""
    try:
        frame = db.query(
            "SELECT ts, price, volume, amount FROM stock_auction_bars "
            "WHERE code = ? AND date = ? AND segment = 'open' ORDER BY ts",
            (code, date),
        )
    except Exception:  # noqa: BLE001 - 缺表时回退快照
        frame = pd.DataFrame(columns=AUCTION_COLS)
    if not frame.empty:
        return frame
    try:
        return db.query(
            "SELECT ts, price, volume, amount FROM auction_snapshots "
            "WHERE date = ? AND code = ? ORDER BY ts",
            (date, code),
        )
    except Exception:  # noqa: BLE001
        return pd.DataFrame(columns=AUCTION_COLS)


def _open_auction(db: Database, code: str, date: str, provider) -> dict:
    provider = provider or minute_provider
    today = now_cn().date().isoformat()
    block = {
        "label": "早盘集合竞价", "start": "09:15", "end": "09:25",
        "available": False, "reason": "", "points": [],
    }
    cached = _read_open_auction(db, code, date)
    # 收盘归档可能只有一个 09:25 结果，仍需尝试获取当日完整路径。
    complete = len(cached) > 1 and "09:25" in cached["ts"].map(_hhmm).values
    if date == today and not complete:
        try:
            frame = provider.premarket_path(code)
            if frame is not None and not frame.empty:
                ts = frame["ts"].astype(str)
                frame = frame[(ts.str.len() < 16) | ts.str.startswith(date)]
        except Exception as exc:  # noqa: BLE001 - 竞价接口异常按无数据展示
            log.warning("早盘竞价拉取失败 %s: %s", code, exc)
            frame = None
        if frame is not None and not frame.empty:
            _upsert_open_auction(db, code, date, frame)
            cached = frame if cached.empty else pd.concat([cached, frame]).drop_duplicates("ts", keep="last")
    if cached.empty:
        block["reason"] = NO_OPEN_AUCTION_REASON if date == today else HISTORY_OPEN_AUCTION_REASON
    else:
        block.update(available=True, points=_auction_points(cached))
    return block


def _close_auction(frame: pd.DataFrame, date: str) -> dict:
    block = {
        "label": "尾盘撮合", "start": "14:57", "end": "15:00",
        "available": False, "reason": "", "points": [],
    }
    tail = frame if frame is not None else pd.DataFrame(columns=MINUTE_COLS)
    if not tail.empty:
        tail = tail[tail["ts"].map(lambda value: _hhmm(value) >= TAIL_START)]
    if not tail.empty:
        points = [
            {
                "ts": _hhmm(row["ts"]),
                "price": _number(row["close"]),
                "volume": _number(row["volume"]),
                "amount": _number(row["amount"]),
            }
            for _, row in tail.iterrows()
        ]
        block.update(available=True, points=points)
        return block
    now = now_cn()
    if date == now.date().isoformat() and now.strftime("%H:%M") < TAIL_START:
        block["reason"] = TAIL_WAIT_REASON
    else:
        block["reason"] = TAIL_NO_DATA_REASON
    return block


def load_intraday(db: Database, code: str, date: str | None = None, provider=None) -> dict:
    """组装分时：连续竞价 bars、均价线、昨收、汇总与竞价两段。"""
    code = normalize_code(code)
    target = str(date)[:10] if date else _default_intraday_date(db, code)
    result = {
        "code": code,
        "name": _name(db, code),
        "date": target,
        "available": False,
        "preclose": 0.0,
        "source": "",
        "reason": "",
        "summary": _empty_summary(),
        "bars": [],
        "auction": {},
    }
    if not code or not target:
        result["reason"] = "股票代码或日期非法"
        result["auction"] = {
            "open": _open_auction(db, code, target, provider),
            "close": _close_auction(pd.DataFrame(columns=MINUTE_COLS), target),
        }
        return result

    minutes = load_minutes(db, code, target, period=1, days=1, provider=provider)
    preclose = _preclose(db, code, target)
    frame = pd.DataFrame(minutes["rows"], columns=MINUTE_COLS)
    if not frame.empty:
        frame["ts"] = frame["ts"].astype(str)
        frame["hhmm"] = frame["ts"].map(_hhmm)
        frame = frame[frame["hhmm"].map(_in_continuous)].sort_values("ts")
        frame = frame.drop(columns=["hhmm"]).reset_index(drop=True)

    bars = [
        {
            "ts": _hhmm(row["ts"]),
            "price": _number(row["close"]),
            "avg_price": _number(row["avg_price"]),
            "volume": _number(row["volume"]),
            "amount": _number(row["amount"]),
            "segment": "continuous",
        }
        for _, row in frame.iterrows()
    ]
    result.update(
        available=bool(bars),
        preclose=round(preclose, 4),
        source=minutes["source"],
        reason=minutes["reason"],
        summary=_summary(frame, preclose),
        bars=bars,
        auction={
            "open": _open_auction(db, code, target, provider),
            "close": _close_auction(frame, target),
        },
    )
    return result
