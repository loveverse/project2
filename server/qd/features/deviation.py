"""个股偏离值与 T+1 严重异动测算（板块基准 + 复利口径）。

与 ``qd.features.regulation`` 的近似口径相互独立：这里严格按个股所属板块匹配
基准指数，并用区间收盘价复利计算 3/10/30 日累计偏离，不改动监管日表。
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from qd.features.anomaly import board_key, load_rules
from qd.utils.symbols import is_st_name, limit_percent, normalize_code

BENCHMARK_INDEX_NAMES = {
    "sh000002": "上证A指",
    "sz399107": "深证A指",
    "sz399102": "创业板综指",
    "sh000688": "科创50",
}
BENCHMARK_INDEX_CODES = ["sh000002", "sz399107", "sz399102", "sh000688"]

# 板块键：sh_main / sz_main / gem / star / bj / unknown
BENCHMARK_BY_BOARD = {
    "sh_main": "sh000002",
    "sz_main": "sz399107",
    "gem": "sz399102",
    "star": "sh000688",
}

BOARD_LABELS = {
    "sh_main": "沪市主板",
    "sz_main": "深市主板",
    "gem": "创业板",
    "star": "科创板",
    "bj": "北交所",
    "unknown": "未知",
}

OUTPUT_COLUMNS = [
    "date",
    "stock_close",
    "index_close",
    "pct_chg",
    "index_pct",
    "dev1",
    "dev3",
    "dev10",
    "dev30",
    "abn_up_event",
    "abn_down_event",
    "abn_up_count_10d",
    "abn_down_count_10d",
    "hit_dev3_up",
    "hit_dev3_down",
    "hit_dev10_up",
    "hit_dev10_down",
    "hit_dev30_up",
    "hit_dev30_down",
    "severe_up",
    "severe_down",
    "severe_direction",
    "severe_reasons",
    "base_stock_3",
    "base_index_3",
    "base_stock_10",
    "base_index_10",
    "base_stock_30",
    "base_index_30",
]


def stock_board(code: str) -> str:
    """按 6 位代码前缀返回板块键：sh_main/sz_main/gem/star/bj/unknown。"""
    text = normalize_code(code)
    if text.startswith(("688", "689")):
        return "star"
    if text.startswith(("300", "301", "302")):
        return "gem"
    if text.startswith(("600", "601", "603", "605")):
        return "sh_main"
    if text.startswith(("000", "001", "002", "003")):
        return "sz_main"
    if text.startswith(("8", "4", "92")):
        return "bj"
    if text.startswith("6"):
        return "sh_main"
    if text.startswith(("0", "3")):
        return "sz_main"
    return "unknown"


def _board_rules(rules: dict[str, Any], key: str) -> dict[str, Any]:
    boards = rules.get("boards") or {}
    return boards.get(key) or boards.get("main") or {}


def benchmark_info(code: str, name: str = "", rules: dict[str, Any] | None = None) -> dict:
    """板块、基准指数、可用性与阈值；ST 标的沿用 anomaly 的 st 阈值。"""
    rule_set = rules if rules is not None else load_rules()
    board = stock_board(code)
    key = board_key(code, name)
    board_rules = _board_rules(rule_set, key)
    is_st = is_st_name(name) or "ST" in str(name or "").upper()
    bench_code = BENCHMARK_BY_BOARD.get(board, "")
    return {
        "board": board,
        "board_label": BOARD_LABELS.get(board, "未知"),
        "benchmark": {
            "code": bench_code,
            "name": BENCHMARK_INDEX_NAMES.get(bench_code, ""),
        },
        "supported": board != "bj",
        "thresholds": {
            "dev3": float(board_rules.get("dev3", 20.0)),
            "dev10": float(board_rules.get("dev10", 100.0)),
            "dev30": float(board_rules.get("dev30", 200.0)),
            "dev10_neg": float(rule_set.get("severe_dev10_neg", -50.0)),
            "dev30_neg": float(rule_set.get("severe_dev30_neg", -70.0)),
            "same_dir_10d": int(board_rules.get("same_dir_10d", 3)),
            "limit_pct": round(limit_percent(code, is_st) * 100, 4),
        },
    }


def _float_series(frame: pd.DataFrame, column: str) -> pd.Series:
    if column not in frame.columns:
        return pd.Series(np.nan, index=frame.index, dtype=float)
    return pd.to_numeric(frame[column], errors="coerce").astype(float)


def _fill_closes(closes: list[float | None], pcts: list[float]) -> list[float]:
    """缺失收盘价用涨跌幅复利合成；全部缺失时以 1.0 为基准合成相对序列。"""
    values = list(closes)
    count = len(values)
    if count == 0:
        return values
    first = next((i for i, value in enumerate(values) if value is not None), None)
    if first is None:
        result = [1.0]
        for i in range(1, count):
            ratio = 1.0 + pcts[i] / 100.0
            result.append(result[-1] * (ratio if abs(ratio) > 1e-9 else 1.0))
        return result
    for i in range(first + 1, count):
        if values[i] is None:
            ratio = 1.0 + pcts[i] / 100.0
            values[i] = values[i - 1] * (ratio if abs(ratio) > 1e-9 else 1.0)
    for i in range(first - 1, -1, -1):
        ratio = 1.0 + pcts[i + 1] / 100.0
        values[i] = values[i + 1] / (ratio if abs(ratio) > 1e-9 else 1.0)
    return values


def _clean_frame(frame: pd.DataFrame) -> pd.DataFrame:
    """按日期排序去重，并补齐 close/pct_chg：close 用复利合成，pct 用 close 反推。"""
    df = frame.copy()
    df["date"] = df["date"].astype(str).str[:10]
    df = df.sort_values("date").drop_duplicates("date", keep="last").reset_index(drop=True)
    close = _float_series(df, "close").where(lambda series: series > 0)
    pct = _float_series(df, "pct_chg")
    pct = pct.where(pct.notna(), close.pct_change() * 100)
    closes = _fill_closes(
        [None if pd.isna(value) else float(value) for value in close], pct.fillna(0.0).tolist()
    )
    close_series = pd.Series(closes, index=df.index, dtype=float)
    pct = pct.where(pct.notna(), close_series.pct_change() * 100).fillna(0.0)
    df["_close"] = close_series
    df["_pct"] = pct.astype(float)
    return df


def _event_flags(values: pd.Series, threshold: float, direction: int) -> np.ndarray:
    """3 日累计偏离达标记一次事件；同一轮只计一次，事件后间隔 2 个交易日再起算。"""
    flags = np.zeros(len(values), dtype=bool)
    last = -10**9
    for position, value in enumerate(values.to_numpy(dtype=float)):
        if np.isnan(value):
            continue
        hit = value >= threshold if direction > 0 else value <= -threshold
        if hit and position >= last + 2:
            flags[position] = True
            last = position
    return flags


def _valid(value) -> bool:
    return value is not None and not pd.isna(value) and np.isfinite(float(value))


def _judge(
    dev10, dev30, up_count: int, down_count: int, thresholds: dict, prefix: str = ""
) -> tuple[bool, bool, str, list[str]]:
    """按 10/30 日偏离与同向事件数判定上涨/下跌严重异动，并生成中文原因。"""
    dev10_thr = float(thresholds.get("dev10", 100.0))
    dev30_thr = float(thresholds.get("dev30", 200.0))
    neg10 = float(thresholds.get("dev10_neg", -50.0))
    neg30 = float(thresholds.get("dev30_neg", -70.0))
    same_dir = int(thresholds.get("same_dir_10d", 3))

    reasons: list[str] = []
    severe_up = False
    severe_down = False
    if _valid(dev10) and float(dev10) >= dev10_thr:
        severe_up = True
        reasons.append(f"{prefix}10日偏离 {float(dev10):.2f} >= {dev10_thr:.2f}")
    if _valid(dev30) and float(dev30) >= dev30_thr:
        severe_up = True
        reasons.append(f"{prefix}30日偏离 {float(dev30):.2f} >= {dev30_thr:.2f}")
    if int(up_count or 0) >= same_dir:
        severe_up = True
        reasons.append(f"{prefix}10日同向事件 {int(up_count)} 达到 {same_dir}")
    if _valid(dev10) and float(dev10) <= neg10:
        severe_down = True
        reasons.append(f"{prefix}10日偏离 {float(dev10):.2f} <= {neg10:.2f}")
    if _valid(dev30) and float(dev30) <= neg30:
        severe_down = True
        reasons.append(f"{prefix}30日偏离 {float(dev30):.2f} <= {neg30:.2f}")
    if int(down_count or 0) >= same_dir:
        severe_down = True
        reasons.append(f"{prefix}10日同向下跌事件 {int(down_count)} 达到 {same_dir}")

    if severe_up and severe_down:
        direction = "both"
    elif severe_up:
        direction = "up"
    elif severe_down:
        direction = "down"
    else:
        direction = ""
    return severe_up, severe_down, direction, reasons


def compute_deviation(
    bars: pd.DataFrame,
    index: pd.DataFrame,
    code: str = "",
    name: str = "",
    rules: dict[str, Any] | None = None,
) -> pd.DataFrame:
    """按板块基准与复利口径计算 1/3/10/30 日偏离、3 日同向事件与严重异动标记。

    只按个股实际有行情的交易日计算；基准指数按相同日期 reindex + ffill，
    基准不可用时把基准涨跌幅视为 0，仅计算个股自身涨跌，不抛异常。
    """
    info = benchmark_info(code, name, rules)
    thresholds = info["thresholds"]
    if bars is None or bars.empty:
        return pd.DataFrame(columns=OUTPUT_COLUMNS)

    stock = _clean_frame(bars)
    bench_code = info["benchmark"]["code"]
    idx = None
    if index is not None and not index.empty:
        candidate = index.copy()
        if "code" in candidate.columns:
            codes = candidate["code"].astype(str).str.strip().str.lower()
            candidate = candidate[codes == bench_code.lower()] if bench_code else candidate.iloc[0:0]
        if not candidate.empty:
            idx = _clean_frame(candidate)

    available = idx is not None and not idx.empty
    if available:
        bench_close = pd.Series(
            idx["_close"].to_numpy(dtype=float), index=idx["date"].astype(str).tolist()
        ).reindex(stock["date"].astype(str).tolist()).ffill()
        bench_pct = pd.Series(
            idx["_pct"].to_numpy(dtype=float), index=idx["date"].astype(str).tolist()
        ).reindex(stock["date"].astype(str).tolist())
        available = bool(bench_close.notna().any())
        bench_pct = bench_pct.where(bench_pct.notna(), bench_close.pct_change() * 100).fillna(0.0)
        bench_close = bench_close.reset_index(drop=True)
        bench_pct = bench_pct.reset_index(drop=True)

    if not available:
        bench_close = pd.Series(np.nan, index=stock.index, dtype=float)
        bench_pct = pd.Series(0.0, index=stock.index, dtype=float)

    stock_close = stock["_close"].astype(float)
    stock_pct = stock["_pct"].astype(float)
    dev1 = stock_pct - bench_pct

    result = pd.DataFrame({
        "date": stock["date"].astype(str),
        "stock_close": stock_close,
        "index_close": bench_close,
        "pct_chg": stock_pct,
        "index_pct": bench_pct,
        "dev1": dev1,
    })
    for span in (3, 10, 30):
        stock_ret = (stock_close / stock_close.shift(span) - 1) * 100
        if available:
            index_ret = (bench_close / bench_close.shift(span) - 1) * 100
        else:
            index_ret = pd.Series(0.0, index=stock.index, dtype=float)
        result[f"dev{span}"] = stock_ret - index_ret
        result[f"base_stock_{span}"] = stock_close.shift(span)
        result[f"base_index_{span}"] = bench_close.shift(span)

    up_flags = _event_flags(result["dev3"], thresholds["dev3"], 1)
    down_flags = _event_flags(result["dev3"], thresholds["dev3"], -1)
    result["abn_up_event"] = up_flags
    result["abn_down_event"] = down_flags
    result["abn_up_count_10d"] = (
        pd.Series(up_flags.astype(int)).rolling(10, min_periods=1).sum().astype(int)
    )
    result["abn_down_count_10d"] = (
        pd.Series(down_flags.astype(int)).rolling(10, min_periods=1).sum().astype(int)
    )

    result["hit_dev3_up"] = result["dev3"] >= thresholds["dev3"]
    result["hit_dev3_down"] = result["dev3"] <= -thresholds["dev3"]
    result["hit_dev10_up"] = result["dev10"] >= thresholds["dev10"]
    result["hit_dev10_down"] = result["dev10"] <= thresholds["dev10_neg"]
    result["hit_dev30_up"] = result["dev30"] >= thresholds["dev30"]
    result["hit_dev30_down"] = result["dev30"] <= thresholds["dev30_neg"]

    judges = [
        _judge(row.dev10, row.dev30, row.abn_up_count_10d, row.abn_down_count_10d, thresholds)
        for row in result.itertuples(index=False)
    ]
    result["severe_up"] = [item[0] for item in judges]
    result["severe_down"] = [item[1] for item in judges]
    result["severe_direction"] = [item[2] for item in judges]
    result["severe_reasons"] = [item[3] for item in judges]
    return result[OUTPUT_COLUMNS]


def _valid_float(value) -> float | None:
    if value is None or pd.isna(value):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if np.isfinite(number) and number > 0 else None


def simulate_next_day(
    series: pd.DataFrame,
    code: str = "",
    name: str = "",
    next_pct: float | None = None,
    next_index_pct: float = 0.0,
    rules: dict[str, Any] | None = None,
) -> dict:
    """以次日为新窗口末端，重算 3/10/30 日偏离与同向事件，给出 T+1 严重异动结论。"""
    thresholds = benchmark_info(code, name, rules)["thresholds"]
    limit_pct = float(thresholds.get("limit_pct") or 0.0)
    next_pct = limit_pct if next_pct is None else float(next_pct)
    next_index_pct = float(next_index_pct or 0.0)

    empty = {
        "next_pct": next_pct,
        "next_index_pct": next_index_pct,
        "dev3": None,
        "dev10": None,
        "dev30": None,
        "abn_up_count_10d": 0,
        "abn_down_count_10d": 0,
        "severe": False,
        "severe_down": False,
        "reasons": ["历史数据不足"],
        "headroom_dev10": None,
        "headroom_dev30": None,
    }
    if series is None or len(series) == 0:
        return empty

    frame = series.reset_index(drop=True)
    last = frame.iloc[-1]
    stock_last = _valid_float(last.get("stock_close"))
    index_last = _valid_float(last.get("index_close"))
    if stock_last is None or index_last is None:
        return empty

    next_stock = stock_last * (1 + next_pct / 100.0)
    next_index = index_last * (1 + next_index_pct / 100.0)
    count = len(frame)

    def _dev(span: int) -> float | None:
        position = count - span
        if position < 0:
            return None
        base_stock = _valid_float(frame.iloc[position].get("stock_close"))
        base_index = _valid_float(frame.iloc[position].get("index_close"))
        if base_stock is None or base_index is None:
            return None
        return (next_stock / base_stock - 1) * 100 - (next_index / base_index - 1) * 100

    dev3 = _dev(3)
    dev10 = _dev(10)
    dev30 = _dev(30)

    def _last_event(column: str) -> int:
        if column not in frame.columns:
            return -10**9
        positions = np.flatnonzero(frame[column].fillna(False).astype(bool).to_numpy())
        return int(positions[-1]) if len(positions) else -10**9

    def _recent_count(column: str) -> int:
        if column not in frame.columns:
            return 0
        tail = frame[column].fillna(False).astype(bool).iloc[max(0, count - 9):]
        return int(tail.sum())

    up_block = _last_event("abn_up_event") + 2
    down_block = _last_event("abn_down_event") + 2
    new_up = dev3 is not None and count >= up_block and dev3 >= thresholds["dev3"]
    new_down = dev3 is not None and count >= down_block and dev3 <= -thresholds["dev3"]
    up_count = _recent_count("abn_up_event") + (1 if new_up else 0)
    down_count = _recent_count("abn_down_event") + (1 if new_down else 0)

    prefix = (
        "模拟次日涨停后"
        if limit_pct and next_pct >= limit_pct - 1e-9
        else f"模拟次日涨幅 {next_pct:.2f}%后"
    )
    severe_up, severe_down, _, reasons = _judge(
        dev10, dev30, up_count, down_count, thresholds, prefix
    )
    return {
        "next_pct": next_pct,
        "next_index_pct": next_index_pct,
        "dev3": dev3,
        "dev10": dev10,
        "dev30": dev30,
        "abn_up_count_10d": up_count,
        "abn_down_count_10d": down_count,
        "severe": bool(severe_up),
        "severe_down": bool(severe_down),
        "reasons": reasons,
        "headroom_dev10": None if dev10 is None else thresholds["dev10"] - dev10,
        "headroom_dev30": None if dev30 is None else thresholds["dev30"] - dev30,
    }
