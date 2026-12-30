"""历史数据回补：股票列表、交易日历、全 A 日线（缺口）、指数、复权因子、历史池。"""

from __future__ import annotations

import bisect
import json
import time
from datetime import datetime, timedelta, timezone
from typing import Callable

import pandas as pd

from qd.logging import get_logger
from qd.providers import akshare_history, akshare_pool, baostock_daily
from qd.store.db import Database
from qd.utils.calendar import trading_days
from qd.utils.symbols import board_of, is_st_name

log = get_logger("sync.history")

BARS_COLS = [
    "code", "date", "open", "high", "low", "close", "preclose", "volume",
    "amount", "turnover", "pct_chg", "is_st", "trade_status", "source",
]
ADJ_COLS = ["code", "date", "factor", "source", "quality"]

# 历史回补默认区间：2023-01-01 至最新已收盘交易日
DEFAULT_START = "2023-01-01"
MAIN_INDEX_CODES = ["sh000001", "sz399001", "sz399006", "sh000688"]
# 个股偏离值基准：上证 A 指 / 深证 A 指 / 创业板综指（科创 50 已在主要指数内）
BENCHMARK_INDEX_CODES = ["sh000002", "sz399107", "sz399102"]
BJ_INDEX_CODE = "bj899050"


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S")


def sync_basic(db: Database, replace: bool = True) -> int:
    """基础信息：Baostock 为主，AkShare 补北交所；失败绝不删除已有 daily_bars。"""
    df = baostock_daily.stock_basic()
    if df.empty:
        log.warning("stock_basic 拉取为空，保留旧基础信息与日线")
        db.set_state("basic_sync_failed", "baostock_empty", _now())
        return 0
    supplement = pd.DataFrame()
    try:
        supplement = akshare_history.stock_basic_bj()
    except Exception as exc:  # noqa: BLE001 - 北交所补充失败不影响沪深
        log.warning("AkShare 北交所基础信息补充失败: %s", exc)
    if supplement.empty:
        # 补充失败时沿用旧北交所记录，避免 replace 后丢失
        supplement = db.query(
            "SELECT code, name, board, industry, list_date, out_date, is_st, source "
            "FROM stock_basic WHERE board = 'bj'"
        )
        db.set_state("basic_bj_supplement", "failed", _now())
    else:
        db.set_state("basic_bj_supplement", str(len(supplement)), _now())
    merged = pd.concat([df, supplement], ignore_index=True)
    merged = merged.drop_duplicates("code", keep="first")
    # 北交所上市日期由日线回填后，后续基础信息同步不得把已有日期覆盖为空
    try:
        old_bj = db.query("SELECT code, list_date FROM stock_basic WHERE board = 'bj'")
    except Exception:  # noqa: BLE001 - 空库首次同步
        old_bj = pd.DataFrame()
    if not old_bj.empty:
        old_bj = old_bj.rename(columns={"list_date": "_old_list_date"})
        merged = merged.merge(old_bj, on="code", how="left")
        empty = merged["list_date"].fillna("").astype(str).str.strip() == ""
        merged.loc[empty, "list_date"] = merged.loc[empty, "_old_list_date"].fillna("")
        merged = merged.drop(columns=["_old_list_date"])
    if replace:
        # 仅替换股票列表，不再连带删除 daily_bars
        db.execute("DELETE FROM stock_basic")
    n = db.upsert("stock_basic", merged, ["code", "name", "board", "industry", "list_date", "out_date", "is_st", "source"])
    db.set_state("basic_sync", str(n), _now())
    log.info("股票列表写入 %s 条（北交所补充 %s 条）", n, len(supplement))
    return n


def _ak_trade_dates(start: str, end: str) -> pd.DataFrame:
    """AkShare 真实交易日（1990-12-19 起），按 start~end 过滤。"""
    try:
        import akshare as ak

        raw = ak.tool_trade_date_hist_sina()
    except Exception as exc:  # noqa: BLE001 - 日历回退失败不阻塞
        log.warning("AkShare 交易日历拉取失败: %s", exc)
        return pd.DataFrame()
    if raw is None or raw.empty:
        return pd.DataFrame()
    col = "trade_date" if "trade_date" in raw.columns else raw.columns[0]
    dates = pd.to_datetime(raw[col], errors="coerce").dt.strftime("%Y-%m-%d").dropna()
    days = sorted({d for d in dates if start <= d <= end})
    return pd.DataFrame({"date": days})


def sync_calendar(db: Database, start: str, end: str) -> int:
    start, end = str(start)[:10], str(end)[:10]
    try:
        df = baostock_daily.trade_dates(start, end)
    except Exception as exc:  # noqa: BLE001 - Baostock 不可用时走 AkShare
        log.warning("Baostock 交易日历拉取失败: %s", exc)
        df = pd.DataFrame()
    if not df.empty:
        df = pd.DataFrame({"date": df["date"].astype(str).str[:10]})
        df = df[(df["date"] >= start) & (df["date"] <= end)].drop_duplicates("date")
    else:
        log.warning("Baostock 交易日历为空，回退 AkShare（%s → %s）", start, end)
        df = _ak_trade_dates(start, end)
    if df.empty:
        log.warning("AkShare 交易日历不可用，按工作日回退（%s → %s）", start, end)
        days = [d.isoformat() for d in trading_days(start, end)]
        df = pd.DataFrame({"date": days})
    # 先清理旧区间，避免之前按工作日写入的节假日残留
    db.execute("DELETE FROM trade_calendar WHERE date BETWEEN ? AND ?", (start, end))
    n = db.upsert("trade_calendar", df, ["date"])
    log.info("交易日历写入 %s 条 (%s → %s)", n, start, end)
    return n


def sync_index(
    db: Database,
    code: str = "sh000001",
    start: str | None = None,
    end: str | None = None,
) -> int:
    """补主要指数日线，可传 start/end 过滤。"""
    df = akshare_pool.index_daily(code)
    if df.empty:
        log.warning("指数 %s 拉取为空", code)
        return 0
    df["date"] = df["date"].astype(str).str[:10]
    if start:
        df = df[df["date"] >= str(start)[:10]]
    if end:
        df = df[df["date"] <= str(end)[:10]]
    if df.empty:
        return 0
    cols = ["code", "date", "open", "high", "low", "close", "preclose", "amount", "pct_chg"]
    n = db.upsert("index_bars", df[cols], cols)
    log.info("指数 %s 写入 %s 条", code, n)
    return n


def sync_indices(
    db: Database,
    start: str | None = None,
    end: str | None = None,
    codes: list[str] | None = None,
) -> dict:
    """补齐主要指数与个股偏离值基准指数；北证 50 尽力而为并写质量状态。"""
    if codes:
        targets = list(codes)
    else:
        targets = list(MAIN_INDEX_CODES)
        for code in BENCHMARK_INDEX_CODES:
            if code not in targets:
                targets.append(code)
    # 科创 50 是科创板基准，即使调用方只传了部分代码也补同步一次
    if "sh000688" not in targets:
        targets.append("sh000688")
    targets = list(dict.fromkeys(targets))

    result: dict[str, dict] = {}
    for code in targets:
        try:
            n = sync_index(db, code, start, end)
        except Exception as exc:  # noqa: BLE001 - 单个指数失败不阻塞其它
            log.warning("指数 %s 同步失败: %s", code, exc)
            n = 0
        result[code] = {"rows": int(n), "quality": "ok" if n else "unavailable"}
        db.set_state(f"index_quality:{code}", result[code]["quality"], _now())
    if BJ_INDEX_CODE not in result:
        try:
            n = sync_index(db, BJ_INDEX_CODE, start, end)
        except Exception as exc:  # noqa: BLE001 - 北证 50 为尽力而为
            log.warning("北证 50 同步失败: %s", exc)
            n = 0
        result[BJ_INDEX_CODE] = {"rows": int(n), "quality": "ok" if n else "unavailable"}
        db.set_state(f"index_quality:{BJ_INDEX_CODE}", result[BJ_INDEX_CODE]["quality"], _now())
    return result


def _latest_closed_day(db: Database) -> str:
    from qd.sync.daily_sync import latest_trade_date

    calendar = db.query("SELECT date FROM trade_calendar ORDER BY date")["date"].astype(str).tolist() \
        if db.count("trade_calendar") else []
    return latest_trade_date(calendar)


def default_history_range(db: Database) -> tuple[str, str]:
    """默认回补区间：2023-01-01 至最新已收盘交易日。"""
    return DEFAULT_START, _latest_closed_day(db)


def _fetch_with_retry(pull, label: str, retry_empty: bool = False):
    """批次式拉取失败时立即重试一次，仍失败则返回空表并记日志。

    上游偶发断连会让一整批（默认 100 只）全部丢失，若不留一次立即重试，
    就要等下一轮自检/收盘任务才补，实测曾出现整轮 13 小时跑成 partial。
    ``retry_empty`` 仅用于复权因子：新浪复权接口偶发整批返回空而无异常，
    日线整批为空多为停牌，重试无意义。
    """
    for attempt in (1, 2):
        try:
            frame = pull()
        except Exception as exc:  # noqa: BLE001 - 单批失败最多重试一次，保留缺口给下次
            if attempt == 1:
                log.warning("%s 第 1 次拉取失败，立即重试: %s", label, exc)
                time.sleep(1.0)
                continue
            log.warning("%s 重试仍失败: %s", label, exc)
            return pd.DataFrame()
        if frame is not None and not frame.empty:
            return frame
        if attempt == 1 and retry_empty:
            log.info("%s 返回空，重试一次", label)
            time.sleep(0.5)
            continue
        return pd.DataFrame()
    return pd.DataFrame()


def _clean_date(value) -> str:
    text = "" if value is None or pd.isna(value) else str(value).strip()
    return text[:10]


def a_share_codes(
    db: Database,
    start: str | None = None,
    end: str | None = None,
    include_bj: bool = False,
) -> list[str]:
    """A 股代码；include_bj=False 保持策略侧“排除北交所”旧语义。

    同步侧应显式传 include_bj=True 使用全市场同步池。
    """
    basic = db.query("SELECT code, list_date, out_date FROM stock_basic ORDER BY code")
    if basic.empty:
        sync_basic(db)
        basic = db.query("SELECT code, list_date, out_date FROM stock_basic ORDER BY code")
    if basic.empty:
        return []
    start = str(start)[:10] if start else None
    end = str(end)[:10] if end else None
    codes: list[str] = []
    for _, row in basic.iterrows():
        code = str(row["code"]).zfill(6)
        if not include_bj and board_of(code) == "bj":
            continue
        out_date = _clean_date(row["out_date"])
        if start and out_date and out_date < start:
            continue
        list_date = _clean_date(row["list_date"])
        if end and list_date and list_date > end:
            continue
        codes.append(code)
    return codes


def market_codes(db: Database, start: str | None = None, end: str | None = None) -> list[str]:
    """全市场同步池（含北交所）；策略候选仍使用 a_share_codes 默认排除北交所。"""
    return a_share_codes(db, start, end, include_bj=True)


def _st_map(db: Database) -> dict[str, bool]:
    basic = db.query("SELECT code, name, is_st FROM stock_basic")
    if basic.empty:
        return {}
    result: dict[str, bool] = {}
    for _, row in basic.iterrows():
        code = str(row["code"]).zfill(6)
        result[code] = is_st_name(str(row["name"] or "")) or bool(row["is_st"])
    return result


def _coverage_ok(db: Database, start: str, end: str, total: int) -> bool:
    """区间内 distinct code 数 >= total*0.9 视为已覆盖。"""
    if total <= 0:
        return True
    df = db.query(
        "SELECT COUNT(DISTINCT code) AS n FROM daily_bars WHERE date BETWEEN ? AND ?",
        (str(start)[:10], str(end)[:10]),
    )
    if df.empty:
        return False
    return int(df.iloc[0]["n"] or 0) >= total * 0.9


def _calendar_days(db: Database, start: str, end: str) -> list[str]:
    cal = db.query(
        "SELECT date FROM trade_calendar WHERE date BETWEEN ? AND ? ORDER BY date",
        (str(start)[:10], str(end)[:10]),
    )
    if not cal.empty:
        return [str(d)[:10] for d in cal["date"].tolist()]
    return [d.isoformat() for d in trading_days(str(start)[:10], str(end)[:10])]


def _basic_window(db: Database) -> dict[str, tuple[str, str]]:
    try:
        basic = db.query("SELECT code, list_date, out_date FROM stock_basic")
    except Exception:  # noqa: BLE001 - 空库/无表时按全区间处理
        return {}
    return {
        str(row["code"]).zfill(6): (_clean_date(row["list_date"]), _clean_date(row["out_date"]))
        for _, row in basic.iterrows()
    }


def _gap_ranges(
    db: Database,
    codes: list[str],
    start: str,
    end: str,
) -> dict[str, list[tuple[str, str]]]:
    """按“股票 × 交易日”识别缺口，并把连续缺失日压缩为区间。"""
    days = _calendar_days(db, start, end)
    if not days or not codes:
        return {}
    window = _basic_window(db)
    code_set = {str(c).zfill(6) for c in codes}
    existing = db.query(
        "SELECT code, date FROM daily_bars WHERE date BETWEEN ? AND ?",
        (str(start)[:10], str(end)[:10]),
    )
    have: dict[str, set[str]] = {}
    if not existing.empty:
        for code, date in zip(existing["code"].astype(str).str.zfill(6), existing["date"].astype(str).str[:10]):
            if code in code_set:
                have.setdefault(code, set()).add(date)
    index_of = {day: idx for idx, day in enumerate(days)}
    gaps: dict[str, list[tuple[str, str]]] = {}
    for code in codes:
        code = str(code).zfill(6)
        list_date, out_date = window.get(code, ("", ""))
        begin = bisect.bisect_left(days, list_date) if list_date else 0
        finish = bisect.bisect_left(days, out_date) if out_date else len(days)
        expected = days[begin:finish]
        if not expected:
            continue
        missing = [day for day in expected if day not in have.get(code, set())]
        if not missing:
            continue
        ranges: list[tuple[str, str]] = []
        first = previous = missing[0]
        for day in missing[1:]:
            if index_of[day] != index_of[previous] + 1:
                ranges.append((first, previous))
                first = day
            previous = day
        ranges.append((first, previous))
        gaps[code] = ranges
    return gaps


def _filter_to_gaps(df: pd.DataFrame, gaps: dict[str, list[tuple[str, str]]]) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame(columns=BARS_COLS)
    allowed = {
        (code, day)
        for code, ranges in gaps.items()
        for first, last in ranges
        for day in _date_span(first, last)
    }
    keys = list(zip(df["code"].astype(str).str.zfill(6), df["date"].astype(str).str[:10]))
    return df[[pair in allowed for pair in keys]].reset_index(drop=True)


def _date_span(first: str, last: str) -> list[str]:
    start = datetime.fromisoformat(first).date()
    end = datetime.fromisoformat(last).date()
    return [d.isoformat() for d in trading_days(start, end)]


def fill_bj_list_dates(db: Database) -> int:
    """北交所基础信息无上市日期时，用最早日线日期回填，避免覆盖分母虚高。"""
    df = db.query(
        "SELECT s.code, MIN(b.date) AS first_date "
        "FROM stock_basic s JOIN daily_bars b ON s.code = b.code "
        "WHERE s.board = 'bj' AND (s.list_date IS NULL OR TRIM(s.list_date) = '') "
        "GROUP BY s.code"
    )
    if df.empty:
        return 0
    rows = [
        (str(r["first_date"])[:10], str(r["code"]).zfill(6))
        for _, r in df.iterrows()
    ]
    for first_date, code in rows:
        db.execute("UPDATE stock_basic SET list_date = ? WHERE code = ?", (first_date, code))
    log.info("北交所上市日期回填 %s 只", len(rows))
    return len(rows)


def sync_history(
    db: Database,
    start: str | None = None,
    end: str | None = None,
    limit: int | None = None,
    batch_codes: int = 100,
    provider: str = "akshare",
    progress=None,
    progress_key: str | None = None,
    workers: int = 8,
    timeout: float = 10.0,
    should_stop: Callable[[], bool] | None = None,
) -> int | dict:
    """按“股票 × 交易日”缺口回补全 A 日线（含北交所），支持断点与进度回调。

    AkShare 为主；沪深缺口若仍缺失则用 Baostock 兜底。按 batch_codes 分批拉取并
    立即写入数据库，任何一批失败或进程中断都不会丢失已完成批次；再次执行时
    ``_gap_ranges`` 只会识别剩余缺口，从而实现断点续传。

    ``should_stop`` 在每个批次开始处检查，为真时跳出循环并返回
    ``{"written": 已写入行数, "stopped": True, ...}``；不传时仍返回写入行数（int），
    保持原有返回结构。
    """
    default_start, default_end = default_history_range(db)
    start = str(start or default_start)[:10]
    end = str(end or default_end)[:10]
    provider = (provider or "akshare").lower()
    codes = a_share_codes(db, start, end, include_bj=True)
    if limit:
        codes = codes[:limit]
    total = len(codes)
    if total == 0:
        log.warning("stock_basic 为空，无法回补历史日线")
        return 0

    state_key = f"history_sync:{provider}:{start}:{end}:{total}"
    state: dict = {
        "provider": provider,
        "start": start,
        "end": end,
        "stage": "daily_bars",
        "done": 0,
        "total": total,
        "missing_codes": 0,
        "written": 0,
        "failed": 0,
        "message": "识别缺口",
    }

    def _emit(persist: bool = True) -> None:
        raw_state = json.dumps(state, ensure_ascii=False)
        if persist:
            db.set_state(state_key, raw_state, _now())
            if progress_key:
                db.set_state(progress_key, raw_state, _now())
        if progress is not None:
            progress(dict(state))

    gaps = _gap_ranges(db, codes, start, end)
    state["missing_codes"] = len(gaps)
    if not gaps:
        fill_bj_list_dates(db)
        state.update({"done": total, "total": total, "message": "无缺口"})
        _emit()
        log.info("区间 %s → %s 无缺口（%s 只），跳过重复回补", start, end, total)
        return 0

    _emit()
    st_map = _st_map(db)
    written = 0
    state["total"] = len(gaps)
    state["universe_total"] = total
    batch_size = max(1, int(batch_codes or 100))
    pending = list(gaps.items())
    batches = [pending[i:i + batch_size] for i in range(0, len(pending), batch_size)]
    processed = 0
    stopped = False

    for batch_idx, batch in enumerate(batches, 1):
        if should_stop is not None and should_stop():
            stopped = True
            log.info("历史缺口批次 %s/%s 前收到停止请求，已写入 %s 行", batch_idx, len(batches), written)
            break
        batch_gaps = dict(batch)

        def _on_progress(
            done: int, pull_total: int, code: str, base: int = processed, idx: int = batch_idx
        ) -> None:
            state.update({
                "stage": "daily_bars",
                "done": int(base + done),
                "total": len(gaps),
                "pull_total": int(pull_total),
                "written": written,
                "message": f"批次 {idx}/{len(batches)} 拉取 {code}",
            })
            _emit(persist=(done % 20 == 0 or done == pull_total))

        def _pull_batch(batch_gaps=batch_gaps, idx=batch_idx):
            if provider == "baostock":
                frame = baostock_daily.daily_many(
                    list(batch_gaps), start, end, on_progress=_on_progress
                )
                return _filter_to_gaps(frame, batch_gaps)
            return akshare_history.daily_gap_many(
                batch_gaps, workers=workers, is_st=st_map,
                on_progress=_on_progress, timeout=timeout,
            )

        df = _fetch_with_retry(_pull_batch, f"历史缺口批次 {batch_idx}/{len(batches)}")

        if df is not None and not df.empty:
            written += db.upsert("daily_bars", df, BARS_COLS)
        processed += len(batch_gaps)
        state.update({
            "stage": "daily_bars",
            "done": processed,
            "total": len(gaps),
            "written": written,
            "message": f"批次 {batch_idx}/{len(batches)} 完成，写入 {written} 行",
        })
        _emit()
        log.info(
            "历史缺口批次 %s/%s 完成：%s 只，累计写入 %s 行",
            batch_idx, len(batches), len(batch_gaps), written,
        )

    # AkShare 失败/北交所以外的缺口用 Baostock 兜底，同样分批写库
    if provider != "baostock" and not stopped:
        remaining = _gap_ranges(db, list(gaps), start, end)
        fallback = [code for code in remaining if board_of(code) != "bj"]
        fallback_batches = [
            fallback[i:i + batch_size] for i in range(0, len(fallback), batch_size)
        ]
        for idx, chunk in enumerate(fallback_batches, 1):
            if should_stop is not None and should_stop():
                stopped = True
                log.info("Baostock 兜底批次 %s/%s 前收到停止请求", idx, len(fallback_batches))
                break
            chunk_gaps = {code: remaining[code] for code in chunk}

            def _pull_fallback(chunk=chunk, chunk_gaps=chunk_gaps):
                frame = baostock_daily.daily_many(chunk, start, end)
                return _filter_to_gaps(frame, chunk_gaps)

            fallback_df = _fetch_with_retry(
                _pull_fallback, f"Baostock 历史缺口兜底第 {idx}/{len(fallback_batches)} 批"
            )
            if not fallback_df.empty:
                written += db.upsert("daily_bars", fallback_df, BARS_COLS)
            state.update({
                "stage": "baostock",
                "done": len(gaps),
                "total": len(gaps),
                "written": written,
                "message": f"Baostock 兜底 {idx}/{len(fallback_batches)}，写入 {written} 行",
            })
            _emit()
            log.info("Baostock 兜底批次 %s/%s 完成，累计写入 %s 行", idx, len(fallback_batches), written)

    if stopped:
        state.update({
            "stage": "daily_bars",
            "done": processed,
            "total": len(gaps),
            "written": written,
            "message": f"已停止，写入 {written} 行",
        })
        _emit()
        log.info("历史日线回补已停止：%s 行（%s → %s）", written, start, end)
        return {"written": written, "stopped": True, "start": start, "end": end}

    final_gaps = _gap_ranges(db, codes, start, end)
    fill_bj_list_dates(db)
    state.update({
        "done": len(gaps),
        "total": len(gaps),
        "missing_codes": len(final_gaps),
        "failed": len(final_gaps),
        "written": written,
        "message": f"完成，写入 {written} 行，剩余缺口 {len(final_gaps)} 只",
    })
    _emit()
    log.info("历史日线回补完成：%s 行（%s → %s），剩余缺口 %s 只", written, start, end, len(final_gaps))
    return written


def sync_pools_range(
    db: Database,
    start: str,
    end: str,
    progress=None,
    should_stop: Callable[[], bool] | None = None,
) -> dict:
    """遍历交易日逐日回补官方池；官方池不可用时用 daily_bars 派生。

    ``should_stop`` 在每日开始处检查，为真时跳出并在结果里带 ``stopped: True``。
    """
    from qd.sync.daily_sync import sync_pools

    start, end = str(start)[:10], str(end)[:10]
    cal = db.query(
        "SELECT date FROM trade_calendar WHERE date BETWEEN ? AND ? ORDER BY date",
        (start, end),
    )
    if cal.empty:
        days = [d.isoformat() for d in trading_days(start, end)]
    else:
        days = [str(d)[:10] for d in cal["date"].tolist()]

    totals: dict[str, int] = {}
    stopped = False
    for idx, date in enumerate(days, 1):
        if should_stop is not None and should_stop():
            stopped = True
            log.info("池回补在 %s 前收到停止请求", date)
            break
        counts = sync_pools(db, date)
        for table, n in counts.items():
            totals[table] = totals.get(table, 0) + int(n or 0)
        if progress is not None:
            progress({
                "stage": "pools",
                "date": date,
                "done": idx,
                "total": len(days),
                "written": sum(totals.values()),
                "message": f"池回补 {date}",
            })
        if idx % 5 == 0 or idx == len(days):
            log.info("池回补进度 %s/%s (%s)", idx, len(days), date)
    log.info("池回补完成 %s → %s：%s", start, end, totals)
    result = {"start": start, "end": end, "days": len(days), "rows": totals}
    if stopped:
        result["stopped"] = True
    return result


def sync_adj_factors(
    db: Database,
    start: str | None = None,
    end: str | None = None,
    codes: list[str] | None = None,
    recent_days: int | None = None,
    progress=None,
    progress_key: str | None = None,
    workers: int = 8,
    batch_codes: int = 100,
    should_stop: Callable[[], bool] | None = None,
) -> dict:
    """补后复权累计因子；增量可传 recent_days 只更新最近窗口。

    factor = hfq_close / raw_close，因此 hfq = raw * factor，qfq = raw * factor / latest_factor。
    按 batch_codes 分批拉取并立即写库，中断后再次执行只处理剩余缺失因子。
    ``should_stop`` 在每个批次开始处检查，为真时跳出、跳过失败标记，并在结果里带 ``stopped: True``。
    """
    default_start, default_end = default_history_range(db)
    start = str(start or default_start)[:10]
    end = str(end or default_end)[:10]
    if recent_days is not None and recent_days > 0:
        begin = datetime.fromisoformat(end).date() - timedelta(days=int(recent_days))
        start = max(start, begin.isoformat())
    state_key = f"adj_factors:{start}:{end}"
    state: dict = {
        "stage": "adj_factors",
        "start": start,
        "end": end,
        "done": 0,
        "total": 0,
        "written": 0,
        "failed": 0,
        "message": "识别复权因子缺口",
    }

    def _emit(persist: bool = True) -> None:
        raw_state = json.dumps(state, ensure_ascii=False)
        if persist:
            db.set_state(state_key, raw_state, _now())
            if progress_key:
                db.set_state(progress_key, raw_state, _now())
        if progress is not None:
            progress(dict(state))

    bars = db.query(
        "SELECT code, date, close FROM daily_bars WHERE date BETWEEN ? AND ? AND close > 0",
        (start, end),
    )
    if bars.empty:
        state.update({"done": 0, "total": 0, "message": "区间无日线"})
        _emit()
        return {"written": 0, "failed": 0, "missing_pairs": 0, "start": start, "end": end}
    if codes:
        wanted = {str(c).zfill(6) for c in codes}
        bars = bars[bars["code"].astype(str).str.zfill(6).isin(wanted)]
    if bars.empty:
        state.update({"message": "指定股票无日线"})
        _emit()
        return {"written": 0, "failed": 0, "missing_pairs": 0, "start": start, "end": end}
    bars["code"] = bars["code"].astype(str).str.zfill(6)
    bars["date"] = bars["date"].astype(str).str[:10]

    existing = db.query(
        "SELECT code, date FROM adj_factors "
        "WHERE date BETWEEN ? AND ? AND factor IS NOT NULL AND quality <> 'failed'",
        (start, end),
    )
    done_pairs = set()
    if not existing.empty:
        done_pairs = {
            (str(c).zfill(6), str(d)[:10])
            for c, d in zip(existing["code"].astype(str), existing["date"].astype(str))
        }
    pairs = [(c, d) for c, d in zip(bars["code"], bars["date"]) if (c, d) not in done_pairs]
    if not pairs:
        state.update({"total": len(bars), "message": "复权因子已齐"})
        _emit()
        return {"written": 0, "failed": 0, "missing_pairs": 0, "start": start, "end": end}

    all_codes = sorted({code for code, _date in pairs})
    # 只为缺失对的最小~最大日期拉因子，避免每日增量重复下载三年
    fetch_start = min(day for _code, day in pairs)
    fetch_end = max(day for _code, day in pairs)
    state["total"] = len(all_codes)
    state["missing_pairs"] = len(pairs)
    _emit()

    target = set(pairs)

    def _prepare(frame: pd.DataFrame) -> pd.DataFrame:
        if frame is None or frame.empty:
            return pd.DataFrame(columns=ADJ_COLS)
        frame = frame.copy()
        frame["code"] = frame["code"].astype(str).str.zfill(6)
        frame["date"] = frame["date"].astype(str).str[:10]
        frame = frame[pd.to_numeric(frame["factor"], errors="coerce") > 0]
        keys = list(zip(frame["code"], frame["date"]))
        frame = frame[[key in target for key in keys]].drop_duplicates(["code", "date"], keep="last")
        return frame

    written = 0
    got: set[tuple[str, str]] = set()
    batch_size = max(1, int(batch_codes or 100))
    batches = [all_codes[i:i + batch_size] for i in range(0, len(all_codes), batch_size)]
    processed = 0
    stopped = False

    for batch_idx, batch in enumerate(batches, 1):
        if should_stop is not None and should_stop():
            stopped = True
            log.info("复权因子批次 %s/%s 前收到停止请求，已写入 %s 行", batch_idx, len(batches), written)
            break

        def _on_progress(
            done: int, total_codes: int, code: str, base: int = processed, idx: int = batch_idx
        ) -> None:
            state.update({
                "stage": "adj_factors:akshare",
                "done": int(base + done),
                "total": len(all_codes),
                "message": f"批次 {idx}/{len(batches)} 复权因子 {code}",
                "written": written,
            })
            _emit(persist=(done % 50 == 0 or done == total_codes))

        factors_batch = _fetch_with_retry(
            lambda batch=batch: akshare_history.adj_factors(
                batch, fetch_start, fetch_end, workers=workers,
                on_progress=_on_progress,
            ),
            f"AkShare 复权因子批次 {batch_idx}/{len(batches)}",
            retry_empty=True,
        )

        factors_batch = _prepare(factors_batch)
        if not factors_batch.empty:
            written += db.upsert("adj_factors", factors_batch, ADJ_COLS)
            got |= set(zip(factors_batch["code"], factors_batch["date"]))
        processed += len(batch)
        state.update({
            "stage": "adj_factors:akshare",
            "done": processed,
            "total": len(all_codes),
            "written": written,
            "message": f"批次 {batch_idx}/{len(batches)} 完成，写入 {written} 行",
        })
        _emit()
        log.info("复权因子批次 %s/%s 完成，累计写入 %s 行", batch_idx, len(batches), written)

    missing_codes = sorted({
        code for code, day in pairs
        if (code, day) not in got and board_of(code) != "bj"
    })
    state.update({
        "stage": "adj_factors:baostock",
        "message": f"AkShare 完成，写入 {written}，缺失 {len(missing_codes)} 只待兜底",
        "written": written,
        "failed": len(missing_codes),
    })
    _emit()
    log.info("AkShare 复权因子写入 %s，缺失 %s 只待 Baostock 兜底", written, len(missing_codes))

    fallback_batches = [
        missing_codes[i:i + batch_size] for i in range(0, len(missing_codes), batch_size)
    ]
    for idx, chunk in enumerate(fallback_batches, 1):
        if should_stop is not None and should_stop():
            stopped = True
            log.info("Baostock 复权因子批次 %s/%s 前收到停止请求", idx, len(fallback_batches))
            break

        def _fallback_progress(
            done: int, total_codes: int, code: str, bidx: int = idx
        ) -> None:
            state.update({
                "stage": "adj_factors:baostock",
                "done": len(all_codes),
                "total": len(all_codes),
                "message": f"Baostock 批次 {bidx}/{len(fallback_batches)} 复权因子 {code}",
                "written": written,
            })
            _emit(persist=(done % 20 == 0 or done == total_codes))

        fallback = _fetch_with_retry(
            lambda chunk=chunk: baostock_daily.adj_factors(
                chunk, fetch_start, fetch_end, on_progress=_fallback_progress,
            ),
            f"Baostock 复权因子批次 {idx}/{len(fallback_batches)}",
        )
        fallback = _prepare(fallback)
        if not fallback.empty:
            written += db.upsert("adj_factors", fallback, ADJ_COLS)
            got |= set(zip(fallback["code"], fallback["date"]))
        state.update({
            "stage": "adj_factors:baostock",
            "done": len(all_codes),
            "total": len(all_codes),
            "written": written,
            "message": f"Baostock 批次 {idx}/{len(fallback_batches)} 完成，写入 {written} 行",
        })
        _emit()
        log.info("Baostock 复权因子批次 %s/%s 完成，累计写入 %s 行", idx, len(fallback_batches), written)

    failed_pairs = [pair for pair in pairs if pair not in got]
    failed = 0
    # 被停止时不把未拉取的对标成 failed，留给下次续跑
    if failed_pairs and not stopped:
        failed_df = pd.DataFrame(failed_pairs, columns=["code", "date"])
        failed_df["factor"] = None
        failed_df["source"] = "provider"
        failed_df["quality"] = "failed"
        failed = db.upsert("adj_factors", failed_df, ADJ_COLS)

    state.update({
        "done": state.get("total", 0),
        "written": written,
        "failed": failed,
        "message": f"复权因子完成，写入 {written}，失败 {failed}" if not stopped else f"已停止，写入 {written}",
    })
    _emit()
    log.info("复权因子 %s → %s：写入 %s，失败 %s", start, end, written, failed)
    result = {
        "written": written,
        "failed": failed,
        "missing_pairs": len(pairs),
        "start": start,
        "end": end,
    }
    if stopped:
        result["stopped"] = True
    return result
