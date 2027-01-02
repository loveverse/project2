"""腾讯批量实时报价（新浪快照的备用源）。

腾讯接口一次可查询多只股票，返回 GBK 文本；本模块按股票池分批并发抓取，
列名与 ``sina_snapshot`` 保持一致，供盘中同步降级使用。
"""

from __future__ import annotations

import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Iterable

import pandas as pd

from qd.logging import get_logger
from qd.utils.calendar import now_cn
from qd.providers.base import retry, to_float, to_int

log = get_logger("providers.tencent")

_URL = "http://qt.gtimg.cn/q="
_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36",
    "Referer": "https://gu.qq.com/",
}
_BATCH_SIZE = 80

COLUMNS = [
    "code", "name", "close", "preclose", "open", "high", "low",
    "volume", "amount", "turnover", "pct_chg",
]


def _prefix(code: str) -> str:
    """腾讯实时报价支持沪深及北交所 92 开头的股票。"""
    if code.startswith("92"):
        return "bj"
    if code.startswith("6"):
        return "sh"
    if code.startswith(("0", "3")):
        return "sz"
    return ""


@retry(times=2, delay=0.3, backoff=1.0)
def _fetch_batch(codes: list[str], timeout: float = 10.0) -> list[dict]:
    symbols = ",".join(f"{_prefix(code)}{code}" for code in codes if _prefix(code))
    if not symbols:
        return []
    req = urllib.request.Request(_URL + symbols, headers=_HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        text = resp.read().decode("gbk", "ignore")

    rows: list[dict] = []
    today = now_cn().strftime("%Y%m%d")
    for line in text.strip().splitlines():
        if '="' not in line:
            continue
        payload = line.split('="', 1)[1].rstrip('";').split("~")
        # 昨日收盘报价不能作为今天的盘中补点。
        if len(payload) < 45 or payload[30][:8] != today:
            continue
        code = payload[2].strip().zfill(6)
        if not _prefix(code):
            continue
        rows.append(
            {
                "code": code,
                "name": payload[1].strip(),
                "close": to_float(payload[3]),
                "preclose": to_float(payload[4]),
                "open": to_float(payload[5]),
                # 腾讯成交量单位：主板/创业板为手，科创板直接为股
                "volume": to_float(payload[6]) if code.startswith(("688", "689")) else to_float(payload[6]) * 100.0,
                "amount": to_float(payload[37]) * 10000.0,
                "turnover": to_float(payload[38]),
                "pct_chg": to_float(payload[32]),
                "high": to_float(payload[33]),
                "low": to_float(payload[34]),
            }
        )
    return rows


def snapshot(
    codes: Iterable[str],
    max_workers: int = 16,
    timeout: float = 10.0,
) -> pd.DataFrame:
    """按股票池抓取腾讯报价；全部失败时抛出异常，由调用方决定是否继续降级。"""
    normalized = sorted({str(code).strip().zfill(6) for code in codes if str(code).strip()})
    normalized = [code for code in normalized if _prefix(code)]
    if not normalized:
        raise RuntimeError("腾讯快照股票池为空")

    batches = [
        normalized[index : index + _BATCH_SIZE]
        for index in range(0, len(normalized), _BATCH_SIZE)
    ]
    rows: list[dict] = []
    with ThreadPoolExecutor(max_workers=max(1, max_workers)) as pool:
        futures = [pool.submit(_fetch_batch, batch, timeout) for batch in batches]
        for future in futures:
            try:
                rows.extend(future.result())
            except Exception as exc:  # noqa: BLE001 - 单批失败不拖垮整轮
                log.warning("腾讯报价分片失败: %s", exc)

    if not rows:
        raise RuntimeError("腾讯全 A 快照为空")

    df = pd.DataFrame(rows)
    for col in ("close", "preclose", "open", "high", "low", "volume", "amount", "turnover", "pct_chg"):
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0.0)
    df["volume"] = df["volume"].map(to_int)
    df = df[(df["close"] > 0) & (df["preclose"] > 0)].drop_duplicates("code", keep="first")
    if df.empty:
        raise RuntimeError("腾讯快照无有效行情")
    return df[COLUMNS].reset_index(drop=True)
