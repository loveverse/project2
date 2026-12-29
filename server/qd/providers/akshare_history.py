"""AkShare 东财历史日线（并发批量，不复权）与北交所补充/复权因子。"""

from __future__ import annotations

import time
import threading
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError, as_completed
from datetime import datetime
from typing import Callable, Mapping

import pandas as pd

from qd.logging import get_logger
from qd.utils.symbols import board_of, is_st_name, normalize_code

log = get_logger("providers.akshare_history")

# 输出列与 qd.sync.history_sync.BARS_COLS 保持一致
BARS_COLS = [
    "code", "date", "open", "high", "low", "close", "preclose", "volume",
    "amount", "turnover", "pct_chg", "is_st", "trade_status", "source",
]
ADJ_COLS = ["code", "date", "factor", "source", "quality"]

# 东财 stock_zh_a_hist 的成交量单位是“手”（1 手 = 100 股），统一换算为股数
_VOLUME_LOT_SIZE = 100
_RETRY_TIMES = 3  # 首次 + 重试 2 次
_RETRY_DELAY = 0.5
# py_mini_racer/V8 不是线程安全的：新浪日线会创建 MiniRacer 执行 JS，
# 并发创建多个实例会触发 V8 partition allocator 的 FATAL 崩溃，必须串行。
_SINA_LOCK = threading.Lock()


def _ak():
    import akshare as ak

    return ak


def _col(df: pd.DataFrame, *keys: str) -> str | None:
    for key in keys:
        for col in df.columns:
            if key in str(col):
                return str(col)
    return None


def _num(df: pd.DataFrame, name: str | None, default: float = 0.0) -> pd.Series:
    if name is None:
        return pd.Series(default, index=df.index, dtype="float64")
    return pd.to_numeric(df[name], errors="coerce")


def _normalize(raw: pd.DataFrame, code: str, is_st: bool = False) -> pd.DataFrame:
    if raw is None or raw.empty:
        return pd.DataFrame()
    df = raw.copy()
    date_col = _col(df, "日期")
    if date_col is None:
        return pd.DataFrame()

    out = pd.DataFrame(index=df.index)
    out["code"] = normalize_code(code)
    out["date"] = df[date_col].astype(str).str[:10]
    out["open"] = _num(df, _col(df, "开盘"))
    out["high"] = _num(df, _col(df, "最高"))
    out["low"] = _num(df, _col(df, "最低"))
    out["close"] = _num(df, _col(df, "收盘"))
    out["volume"] = _num(df, _col(df, "成交量")) * _VOLUME_LOT_SIZE
    out["amount"] = _num(df, _col(df, "成交额"))
    out["turnover"] = _num(df, _col(df, "换手率"))
    out["pct_chg"] = _num(df, _col(df, "涨跌幅"))

    # preclose = close - 涨跌额；涨跌额缺失时用同组（单只）close.shift(1) 兜底
    chg_col = _col(df, "涨跌额")
    if chg_col is not None:
        chg = pd.to_numeric(df[chg_col], errors="coerce")
        preclose = out["close"] - chg
    else:
        preclose = pd.Series(float("nan"), index=df.index, dtype="float64")
    out["preclose"] = preclose.where(preclose > 0)
    out = out.sort_values("date").reset_index(drop=True)
    out["preclose"] = out["preclose"].fillna(out["close"].shift(1)).fillna(out["close"])

    out["is_st"] = bool(is_st)
    out["trade_status"] = "normal"
    out["source"] = "akshare"
    out = out[(out["date"].str.len() >= 10) & (out["close"] > 0)]
    return out[BARS_COLS].reset_index(drop=True)


def _normalize_sina(raw: pd.DataFrame, code: str, is_st: bool = False) -> pd.DataFrame:
    """新浪 ``stock_zh_a_daily`` 输出标准化；北交所日线优先使用该数据源。

    新浪返回日期/开高低收/成交量(股)/成交额/换手率(小数)，与东财口径不同：
    换手率乘以 100 转成百分比，preclose 与 pct_chg 由收盘价推导。
    """
    if raw is None or raw.empty or "date" not in raw.columns:
        return pd.DataFrame()
    df = raw.copy()
    out = pd.DataFrame(index=df.index)
    out["code"] = normalize_code(code)
    out["date"] = df["date"].astype(str).str[:10]
    for name in ("open", "high", "low", "close", "volume", "amount"):
        values = pd.to_numeric(df[name], errors="coerce") if name in df.columns else pd.Series(0.0, index=df.index)
        out[name] = values
    turnover = pd.to_numeric(df["turnover"], errors="coerce") if "turnover" in df.columns else pd.Series(0.0, index=df.index)
    out["turnover"] = turnover * 100
    out = out.sort_values("date").reset_index(drop=True)
    out["preclose"] = out["close"].shift(1).fillna(out["open"]).fillna(out["close"])
    out["pct_chg"] = (out["close"] / out["preclose"] - 1) * 100
    out["is_st"] = bool(is_st)
    out["trade_status"] = "normal"
    out["source"] = "akshare_sina"
    out = out[(out["date"].str.len() >= 10) & (out["close"] > 0)]
    return out[BARS_COLS].reset_index(drop=True)


def _sina_symbol(code: str) -> str:
    code = normalize_code(code)
    board = board_of(code)
    if board == "bj":
        return f"bj{code}"
    if board in ("sh", "kc"):
        return f"sh{code}"
    return f"sz{code}"


def _fetch_one(
    code: str,
    start_date: str,
    end_date: str,
    is_st_map: Mapping[str, bool],
    timeout: float = 10.0,
) -> pd.DataFrame:
    code = normalize_code(code)
    if board_of(code) == "bj":
        return _fetch_sina_one(code, start_date, end_date, is_st_map)
    last: Exception | None = None
    for attempt in range(_RETRY_TIMES):
        try:
            try:
                raw = _ak().stock_zh_a_hist(
                    symbol=code,
                    period="daily",
                    start_date=start_date,
                    end_date=end_date,
                    adjust="",
                    timeout=timeout,
                )
            except TypeError as exc:
                # 兼容不支持 timeout 参数的 AkShare/测试替身
                if "timeout" not in str(exc):
                    raise
                raw = _ak().stock_zh_a_hist(
                    symbol=code,
                    period="daily",
                    start_date=start_date,
                    end_date=end_date,
                    adjust="",
                )
            return _normalize(raw, code, bool(is_st_map.get(code, False)))
        except Exception as exc:  # noqa: BLE001 - 单只失败不影响整体
            last = exc
            time.sleep(_RETRY_DELAY * (attempt + 1))
    log.warning("akshare 日线拉取失败 %s: %s，回退新浪", code, last)
    return _fetch_sina_one(code, start_date, end_date, is_st_map)


def _fetch_sina_one(
    code: str,
    start_date: str,
    end_date: str,
    is_st_map: Mapping[str, bool],
) -> pd.DataFrame:
    """新浪 ``stock_zh_a_daily`` 兜底；北交所东财新代码 92xxxx 会直接断连。"""
    code = normalize_code(code)
    last: Exception | None = None
    for attempt in range(_RETRY_TIMES):
        try:
            with _SINA_LOCK:
                raw = _ak().stock_zh_a_daily(
                    symbol=_sina_symbol(code), start_date=start_date, end_date=end_date, adjust=""
                )
            return _normalize_sina(raw, code, bool(is_st_map.get(code, False)))
        except Exception as exc:  # noqa: BLE001 - 单只失败不影响整批
            last = exc
            time.sleep(_RETRY_DELAY * (attempt + 1))
    log.warning("akshare 新浪日线拉取失败 %s: %s", code, last)
    return pd.DataFrame()


def daily_many(
    codes: list[str],
    start: str,
    end: str,
    workers: int = 6,
    on_progress: Callable[[int, int, str], None] | None = None,
    is_st: Mapping[str, bool] | None = None,
) -> pd.DataFrame:
    """并发拉取多只股票不复权日线；单只失败重试 2 次后跳过。"""
    codes = [normalize_code(c) for c in codes if str(c).strip()]
    if not codes:
        return pd.DataFrame(columns=BARS_COLS)
    start_date = str(start)[:10].replace("-", "")
    end_date = str(end)[:10].replace("-", "")
    is_st_map = is_st or {}
    total = len(codes)
    frames: list[pd.DataFrame] = []
    done = 0

    with ThreadPoolExecutor(max_workers=max(1, int(workers))) as pool:
        futures = {
            pool.submit(_fetch_one, code, start_date, end_date, is_st_map): code
            for code in codes
        }
        for future in as_completed(futures):
            code = futures[future]
            try:
                frame = future.result()
            except Exception as exc:  # noqa: BLE001 - 兜底，不阻塞其它股票
                log.warning("akshare 日线任务异常 %s: %s", code, exc)
                frame = pd.DataFrame()
            if not frame.empty:
                frames.append(frame)
            done += 1
            if on_progress is not None:
                on_progress(done, total, code)

    if not frames:
        return pd.DataFrame(columns=BARS_COLS)
    return pd.concat(frames, ignore_index=True)[BARS_COLS]


def _merge_ranges(
    ranges: list[tuple[str, str]], max_gap_days: int = 10
) -> list[tuple[str, str]]:
    """把相邻或间隔很近的缺口区间合并，减少同一只股票的重复请求。"""
    cleaned = sorted(
        (str(start)[:10], str(end)[:10])
        for start, end in ranges
        if start and end
    )
    if len(cleaned) <= 1:
        return cleaned
    merged: list[tuple[str, str]] = []
    current_start, current_end = cleaned[0]
    for start, end in cleaned[1:]:
        try:
            gap = (datetime.fromisoformat(start) - datetime.fromisoformat(current_end)).days
        except ValueError:
            gap = max_gap_days + 1
        if gap <= max_gap_days:
            current_end = max(current_end, end)
        else:
            merged.append((current_start, current_end))
            current_start, current_end = start, end
    merged.append((current_start, current_end))
    return merged


def daily_gap_many(
    gaps: Mapping[str, list[tuple[str, str]]],
    workers: int = 6,
    on_progress: Callable[[int, int, str], None] | None = None,
    is_st: Mapping[str, bool] | None = None,
    timeout: float = 10.0,
) -> pd.DataFrame:
    """按“股票 × 缺失区间”补日线，避免整段重复下载。

    同一只股票的相邻缺口会先合并；整批设置软超时，个别请求长时间无响应时
    取消未完成任务并返回已完成部分，剩余缺口由下一次同步继续补齐。
    """
    pending = {
        normalize_code(code): _merge_ranges(ranges)
        for code, ranges in (gaps or {}).items()
        if str(code).strip() and ranges
    }
    if not pending:
        return pd.DataFrame(columns=BARS_COLS)
    is_st_map = is_st or {}
    total = len(pending)
    frames: list[pd.DataFrame] = []

    def _one(code: str) -> pd.DataFrame:
        parts = []
        for start, end in pending[code]:
            frame = _fetch_one(
                code, start.replace("-", ""), end.replace("-", ""), is_st_map, timeout=timeout
            )
            if not frame.empty:
                parts.append(frame)
        if not parts:
            return pd.DataFrame()
        return pd.concat(parts, ignore_index=True)

    # 软超时：正常批次通常远低于该值，个别挂起请求不会无限拖死整批。
    overall_timeout = max(30.0, min(120.0, total * 0.8))
    pool = ThreadPoolExecutor(max_workers=max(1, int(workers)))
    futures = {pool.submit(_one, code): code for code in pending}
    done = 0
    try:
        try:
            for future in as_completed(futures, timeout=overall_timeout):
                code = futures[future]
                try:
                    frame = future.result()
                except Exception as exc:  # noqa: BLE001 - 单只失败不阻塞其它股票
                    log.warning("akshare 缺口日线任务异常 %s: %s", code, exc)
                    frame = pd.DataFrame()
                if not frame.empty:
                    frames.append(frame)
                done += 1
                if on_progress is not None:
                    on_progress(done, total, code)
        except FuturesTimeoutError:
            log.warning(
                "akshare 缺口日线批处理超时 %.0f 秒，完成 %s/%s，剩余缺口留待下次同步",
                overall_timeout, done, total,
            )
    finally:
        for future in futures:
            future.cancel()
        pool.shutdown(wait=False, cancel_futures=True)

    if not frames:
        return pd.DataFrame(columns=BARS_COLS)
    out = pd.concat(frames, ignore_index=True)
    out = out.drop_duplicates(["code", "date"], keep="last")
    return out[BARS_COLS].reset_index(drop=True)


def stock_basic_bj() -> pd.DataFrame:
    """北交所股票基础信息补充（Baostock 基础列表不含北交所）。"""
    ak = _ak()
    raw = pd.DataFrame()
    for fn_name in ("stock_info_a_code_name", "stock_zh_a_spot_em"):
        fn = getattr(ak, fn_name, None)
        if fn is None:
            continue
        try:
            raw = fn()
        except Exception as exc:  # noqa: BLE001 - 两种口径都可作为补充来源
            log.warning("akshare 股票列表 %s 失败: %s", fn_name, exc)
            raw = pd.DataFrame()
        if raw is not None and not raw.empty:
            break
    if raw is None or raw.empty:
        return pd.DataFrame()
    code_col = _col(raw, "code", "代码")
    name_col = _col(raw, "name", "名称")
    if code_col is None or name_col is None:
        return pd.DataFrame()
    out = pd.DataFrame(index=raw.index)
    out["code"] = raw[code_col].map(normalize_code)
    out["name"] = raw[name_col].astype(str)
    out = out[out["code"].map(board_of) == "bj"].drop_duplicates("code")
    out["board"] = "bj"
    out["industry"] = ""
    out["list_date"] = ""
    out["out_date"] = ""
    out["is_st"] = out["name"].map(is_st_name)
    out["source"] = "akshare"
    return out[["code", "name", "board", "industry", "list_date", "out_date", "is_st", "source"]]


def _fetch_adj_sina(code: str, start_date: str, end_date: str) -> pd.DataFrame:
    """北交所复权因子走新浪不复权/后复权收盘价，避免东财 92xxxx 断连。"""
    code = normalize_code(code)
    last: Exception | None = None
    for attempt in range(_RETRY_TIMES):
        try:
            ak = _ak()
            with _SINA_LOCK:
                raw = ak.stock_zh_a_daily(
                    symbol=_sina_symbol(code), start_date=start_date, end_date=end_date, adjust=""
                )
                hfq = ak.stock_zh_a_daily(
                    symbol=_sina_symbol(code), start_date=start_date, end_date=end_date, adjust="hfq"
                )
            if raw is None or raw.empty or hfq is None or hfq.empty:
                return pd.DataFrame(columns=ADJ_COLS)
            left = pd.DataFrame({
                "date": raw["date"].astype(str).str[:10],
                "raw_close": pd.to_numeric(raw["close"], errors="coerce"),
            })
            right = pd.DataFrame({
                "date": hfq["date"].astype(str).str[:10],
                "hfq_close": pd.to_numeric(hfq["close"], errors="coerce"),
            })
            merged = left.merge(right, on="date", how="inner")
            merged = merged[(merged["raw_close"] > 0) & (merged["hfq_close"] > 0)]
            if merged.empty:
                return pd.DataFrame(columns=ADJ_COLS)
            merged["code"] = code
            merged["factor"] = merged["hfq_close"] / merged["raw_close"]
            merged["source"] = "akshare_sina"
            merged["quality"] = "official"
            return merged[ADJ_COLS].reset_index(drop=True)
        except Exception as exc:  # noqa: BLE001 - 单只失败重试后跳过
            last = exc
            time.sleep(_RETRY_DELAY * (attempt + 1))
    log.warning("akshare 北交所复权因子拉取失败 %s: %s", code, last)
    return pd.DataFrame(columns=ADJ_COLS)


def _fetch_adj_one(
    code: str, start_date: str, end_date: str, timeout: float = 15.0
) -> pd.DataFrame:
    """复用东财不复权与后复权序列，计算累计因子 factor=hfq_close/raw_close。"""
    code = normalize_code(code)
    if board_of(code) == "bj":
        return _fetch_adj_sina(code, start_date, end_date)
    last: Exception | None = None
    for attempt in range(_RETRY_TIMES):
        try:
            ak = _ak()
            try:
                raw = ak.stock_zh_a_hist(
                    symbol=code, period="daily", start_date=start_date, end_date=end_date,
                    adjust="", timeout=timeout,
                )
                hfq = ak.stock_zh_a_hist(
                    symbol=code, period="daily", start_date=start_date, end_date=end_date,
                    adjust="hfq", timeout=timeout,
                )
            except TypeError as exc:
                if "timeout" not in str(exc):
                    raise
                raw = ak.stock_zh_a_hist(
                    symbol=code, period="daily", start_date=start_date, end_date=end_date, adjust=""
                )
                hfq = ak.stock_zh_a_hist(
                    symbol=code, period="daily", start_date=start_date, end_date=end_date, adjust="hfq"
                )
            if raw is None or raw.empty or hfq is None or hfq.empty:
                return pd.DataFrame(columns=ADJ_COLS)
            raw_date, hfq_date = _col(raw, "日期"), _col(hfq, "日期")
            raw_close, hfq_close = _col(raw, "收盘"), _col(hfq, "收盘")
            if not all((raw_date, hfq_date, raw_close, hfq_close)):
                return pd.DataFrame(columns=ADJ_COLS)
            left = pd.DataFrame(
                {
                    "date": raw[raw_date].astype(str).str[:10],
                    "raw_close": pd.to_numeric(raw[raw_close], errors="coerce"),
                }
            )
            right = pd.DataFrame(
                {
                    "date": hfq[hfq_date].astype(str).str[:10],
                    "hfq_close": pd.to_numeric(hfq[hfq_close], errors="coerce"),
                }
            )
            merged = left.merge(right, on="date", how="inner")
            merged = merged[(merged["raw_close"] > 0) & (merged["hfq_close"] > 0)]
            if merged.empty:
                return pd.DataFrame(columns=ADJ_COLS)
            merged["code"] = normalize_code(code)
            merged["factor"] = merged["hfq_close"] / merged["raw_close"]
            merged["source"] = "akshare"
            merged["quality"] = "official"
            return merged[ADJ_COLS].reset_index(drop=True)
        except Exception as exc:  # noqa: BLE001 - 单只失败重试后跳过
            last = exc
            time.sleep(_RETRY_DELAY * (attempt + 1))
    log.warning("akshare 复权因子拉取失败 %s: %s，回退新浪", code, last)
    return _fetch_adj_sina(code, start_date, end_date)


def adj_factors(
    codes: list[str],
    start: str,
    end: str,
    workers: int = 6,
    on_progress: Callable[[int, int, str], None] | None = None,
) -> pd.DataFrame:
    """北交所复权因子：东财后复权/不复权 close 比值。"""
    codes = [normalize_code(c) for c in codes if str(c).strip()]
    if not codes:
        return pd.DataFrame(columns=ADJ_COLS)
    start_date = str(start)[:10].replace("-", "")
    end_date = str(end)[:10].replace("-", "")
    total = len(codes)
    frames: list[pd.DataFrame] = []
    done = 0
    with ThreadPoolExecutor(max_workers=max(1, int(workers))) as pool:
        futures = {pool.submit(_fetch_adj_one, code, start_date, end_date): code for code in codes}
        for future in as_completed(futures):
            code = futures[future]
            try:
                frame = future.result()
            except Exception as exc:  # noqa: BLE001 - 兜底，不阻塞其它股票
                log.warning("akshare 复权因子任务异常 %s: %s", code, exc)
                frame = pd.DataFrame()
            if not frame.empty:
                frames.append(frame)
            done += 1
            if on_progress is not None:
                on_progress(done, total, code)
    if not frames:
        return pd.DataFrame(columns=ADJ_COLS)
    return pd.concat(frames, ignore_index=True)[ADJ_COLS].reset_index(drop=True)

