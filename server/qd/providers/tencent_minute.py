"""腾讯 1 分钟 K 线（盘后全市场归档用，不封 IP）。

东方财富的 1 分钟接口对全市场批量请求有较强限流，腾讯 ``mkline`` 接口可承受
逐个股票顺序拉取，适合每天收盘后把当天所有股票的分时落库。腾讯分钟线一次最多
返回 320 根，覆盖最近约 1.3 个交易日，因此只能归档当天（含前一交易日尾部）。

成交量单位：科创板（688/689）为股，其余为手，统一换算为股；腾讯不返回成交额，
按 ``收盘价 × 成交量`` 估算，并据此计算累计均价（VWAP），与东财口径基本一致。
"""

from __future__ import annotations

import json
import time
import urllib.request
from typing import Any

import pandas as pd

from qd.logging import get_logger
from qd.providers.base import to_float
from qd.utils.symbols import board_of, normalize_code

log = get_logger("providers.tencent_minute")

MINUTE_COLS = ["ts", "open", "high", "low", "close", "volume", "amount", "avg_price"]

_HOSTS = [
    "https://ifzq.gtimg.cn",
    "https://web.ifzq.gtimg.cn",
    "https://proxy.finance.qq.com/ifzqgtimg",
]
_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36",
    "Referer": "https://gu.qq.com/",
}
_COOLDOWN_SECONDS = 120.0
_DOWN_UNTIL: dict[str, float] = {}


def reset_host_state() -> None:
    """清空主机熔断状态（测试或手动重试用）。"""
    _DOWN_UNTIL.clear()


def _empty() -> pd.DataFrame:
    return pd.DataFrame(columns=MINUTE_COLS)


def _symbol(code: str) -> str:
    """腾讯分钟线只支持沪深；北交所返回空串。"""
    board = board_of(code)
    if board == "bj":
        return ""
    return ("sh" if board in ("sh", "kc") else "sz") + code


def _ts_text(raw: Any) -> str:
    """``202611060930`` → ``2026-11-06 09:30:00``。"""
    text = str(raw or "").strip()
    if len(text) < 12:
        return ""
    return f"{text[:4]}-{text[4:6]}-{text[6:8]} {text[8:10]}:{text[10:12]}:00"


def parse_rows(rows: list, code: str) -> pd.DataFrame:
    """把腾讯 ``m1`` 行解析为统一分钟线；成交量换算为股，均价为累计 VWAP。"""
    lot = 1.0 if code.startswith(("688", "689")) else 100.0
    records: list[dict] = []
    for item in rows or []:
        if not isinstance(item, (list, tuple)) or len(item) < 6:
            continue
        ts = _ts_text(item[0])
        close = to_float(item[2])
        if not ts or close <= 0:
            continue
        volume = max(to_float(item[5]), 0.0) * lot
        records.append({
            "ts": ts,
            "open": to_float(item[1]) or close,
            "high": to_float(item[3]) or close,
            "low": to_float(item[4]) or close,
            "close": close,
            "volume": volume,
            "amount": close * volume,
        })
    if not records:
        return _empty()
    frame = pd.DataFrame(records).sort_values("ts").reset_index(drop=True)
    # 320 根通常跨两个交易日，昨日尾盘不能计入今日均价。
    sessions = frame.groupby(frame["ts"].str[:10])
    cumulative_volume = sessions["volume"].cumsum()
    cumulative_amount = sessions["amount"].cumsum()
    frame["avg_price"] = [
        amount / volume if volume > 0 else close
        for amount, volume, close in zip(cumulative_amount, cumulative_volume, frame["close"])
    ]
    return frame[MINUTE_COLS]


def _request(host: str, symbol: str, count: int, timeout: float) -> list:
    url = f"{host}/appstock/app/kline/mkline?param={symbol},m1,,{count}"
    request = urllib.request.Request(url, headers=_HEADERS)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        text = response.read().decode("utf-8", "ignore")
    payload = json.loads(text)
    if not isinstance(payload, dict):
        raise RuntimeError("腾讯分钟线返回的不是 JSON 对象")
    node = (payload.get("data") or {}).get(symbol)
    if not isinstance(node, dict) or "m1" not in node:
        # 主机被限流时 data 为空；不能当成「该股停牌」
        raise RuntimeError("腾讯分钟线返回里没有该股票数据")
    rows = node.get("m1")
    if not isinstance(rows, list):
        raise RuntimeError("腾讯分钟线 m1 字段不是列表")
    return rows


def minute_bars(
    code: str, count: int = 320, timeout: float = 20.0, *, wait_for_host: bool = True
) -> pd.DataFrame:
    """拉取最近 ``count`` 根 1 分钟线；北交所、无数据或全部主机不可用时返回空表。"""
    code = normalize_code(code)
    symbol = _symbol(code)
    if not symbol or not code:
        return _empty()
    count = max(1, min(int(count), 320))
    errors: list[str] = []
    # 主机被限流后冷却 120 秒；最多等待 3 轮，避免单只股票把归档任务卡死
    for _ in range(3):
        now = time.time()
        available = [host for host in _HOSTS if _DOWN_UNTIL.get(host, 0.0) <= now]
        if not available:
            if not wait_for_host:
                break
            wait = min(_DOWN_UNTIL.values()) - now
            time.sleep(max(1.0, min(wait, 30.0)))
            continue
        for host in available:
            try:
                return parse_rows(_request(host, symbol, count, timeout), code)
            except Exception as exc:  # noqa: BLE001 - 单主机失败换下一个
                _DOWN_UNTIL[host] = time.time() + _COOLDOWN_SECONDS
                errors.append(f"{host}: {type(exc).__name__}: {exc}")
        if not wait_for_host:
            break
        time.sleep(0.2)
    log.warning("腾讯分钟线失败 %s: %s", code, "; ".join(errors[-3:]))
    return _empty()
