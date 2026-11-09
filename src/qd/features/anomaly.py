"""异动规则库与绕异动空间（可配置的近似口径）。"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yaml

from qd.utils.symbols import board_of, is_st_name

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_PATH = ROOT / "config" / "anomaly_rules.yaml"

DEFAULT_RULES: dict[str, Any] = {
    "version": "2026.1",
    "effective_from": "2026-01-01",
    "monitor_days": 10,
    "suspend_days_max": 5,
    "abn_window": 3,
    "severe_dev10_neg": -50.0,
    "severe_dev30_neg": -70.0,
    "watch_same_dir_10d": 3,
    "watch_dev10": 50.0,
    "watch_monitor_days": 10,
    "boards": {
        "main": {"dev3": 20.0, "same_dir_10d": 4, "dev10": 100.0, "dev30": 200.0},
        "gem": {"dev3": 30.0, "same_dir_10d": 3, "dev10": 100.0, "dev30": 200.0},
        "star": {"dev3": 30.0, "same_dir_10d": 3, "dev10": 100.0, "dev30": 200.0},
        "st": {"dev3": 12.0, "same_dir_10d": 3, "dev10": 100.0, "dev30": 200.0},
    },
}

OUTPUT_COLUMNS = [
    "date",
    "dev3",
    "dev10",
    "dev30",
    "same_dir_count_10d",
    "state",
    "headroom_pct",
    "headroom_10d",
    "headroom_30d",
    "rule_version",
    "board",
]


def _merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def load_rules(path=None) -> dict[str, Any]:
    """读取异动规则；文件缺失或不可解析时回退到内置默认规则。"""
    file = Path(path) if path is not None else DEFAULT_PATH
    data: dict[str, Any] = {}
    if file.exists():
        try:
            with file.open("r", encoding="utf-8") as fh:
                loaded = yaml.safe_load(fh) or {}
            if isinstance(loaded, dict):
                data = loaded
        except (OSError, yaml.YAMLError):
            data = {}
    return _merge(DEFAULT_RULES, data)


def board_key(code: str, name: str = "") -> str:
    """按 ST 优先、再按代码所属板块返回规则键：st/gem/star/main。"""
    text = str(name or "").replace(" ", "").replace("\u3000", "").upper()
    if is_st_name(name) or "ST" in text:
        return "st"
    board = board_of(code)
    if board == "cy":
        return "gem"
    if board == "kc":
        return "star"
    return "main"


def _board_rules(rules: dict[str, Any], board: str) -> dict[str, Any]:
    boards = rules.get("boards") or DEFAULT_RULES["boards"]
    return boards.get(board) or boards.get("main") or DEFAULT_RULES["boards"]["main"]


def compute_anomaly(
    bars: pd.DataFrame,
    index: pd.DataFrame,
    rules: dict[str, Any] | None = None,
    code: str = "",
    name: str = "",
) -> pd.DataFrame:
    """计算每日偏离、异动状态与绕异动剩余空间。

    bars 需含 ``date/close/pct_chg``；index 需含 ``date/pct_chg``（如上证指数）。
    默认只对上涨方向判断严重异常与停牌风险，``dev3`` 按绝对偏离判断异常波动。
    """
    rule_set = rules if rules is not None else load_rules()
    if bars is None or bars.empty:
        return pd.DataFrame(columns=OUTPUT_COLUMNS)

    df = bars.copy()
    df["_date"] = df["date"].astype(str).str[:10]
    if "pct_chg" not in df.columns:
        df["pct_chg"] = pd.to_numeric(df["close"], errors="coerce").pct_change() * 100
    df["pct_chg"] = pd.to_numeric(df["pct_chg"], errors="coerce").fillna(0.0)
    df = df.sort_values("_date").reset_index(drop=True)

    if index is None or index.empty:
        index_pct = pd.Series(0.0, index=df.index)
    else:
        idx = index.copy()
        idx["_date"] = idx["date"].astype(str).str[:10]
        idx["pct_chg"] = pd.to_numeric(idx["pct_chg"], errors="coerce").fillna(0.0)
        idx = idx.drop_duplicates("_date", keep="last")
        index_pct = df["_date"].map(idx.set_index("_date")["pct_chg"]).fillna(0.0).astype(float)

    dev = df["pct_chg"] - index_pct
    dev3 = dev.rolling(3, min_periods=1).sum()
    dev10 = dev.rolling(10, min_periods=1).sum()
    dev30 = dev.rolling(30, min_periods=1).sum()

    board = board_key(code, name)
    board_rules = _board_rules(rule_set, board)
    dev3_thr = float(board_rules.get("dev3", 20.0))
    dev10_thr = float(board_rules.get("dev10", 100.0))
    dev30_thr = float(board_rules.get("dev30", 200.0))
    same_dir_limit = int(board_rules.get("same_dir_10d", 3))

    hit = (dev3.abs() >= dev3_thr).astype(int)
    same_dir_count = hit.rolling(10, min_periods=1).sum().astype(int)

    severe = (dev10 >= dev10_thr) | (same_dir_count >= same_dir_limit) | (dev30 >= dev30_thr)
    abnormal = dev3.abs() >= dev3_thr
    halt = severe & (dev10 >= dev10_thr)
    state = np.where(
        halt,
        "停牌风险",
        np.where(severe, "严重异常", np.where(abnormal, "异常波动", "正常")),
    )

    abs3 = dev3.abs()
    headroom = np.where(
        abs3 < dev3_thr,
        dev3_thr - abs3,
        np.where(dev10 < dev10_thr, dev10_thr - dev10.abs(), dev10_thr - dev10),
    )

    out = pd.DataFrame(
        {
            "date": df["_date"],
            "dev3": dev3.astype(float),
            "dev10": dev10.astype(float),
            "dev30": dev30.astype(float),
            "same_dir_count_10d": same_dir_count,
            "state": state,
            "headroom_pct": headroom.astype(float),
            "headroom_10d": (dev10_thr - dev10).astype(float),
            "headroom_30d": (dev30_thr - dev30).astype(float),
            "rule_version": str(rule_set.get("version", DEFAULT_RULES["version"])),
            "board": board,
        }
    )
    return out


def anomaly_snapshot(df: pd.DataFrame, date=None) -> dict[str, Any]:
    """取指定日期（默认最后一行）的状态与剩余空间，供其他模块调用。"""
    if df is None or len(df) == 0:
        return {}
    if date is not None:
        key = str(date)[:10]
        matched = df[df["date"].astype(str).str[:10] == key]
        if matched.empty:
            return {}
        row = matched.iloc[-1]
    else:
        row = df.iloc[-1]
    out: dict[str, Any] = {}
    for key, value in row.to_dict().items():
        out[key] = value.item() if isinstance(value, np.generic) else value
    return out
