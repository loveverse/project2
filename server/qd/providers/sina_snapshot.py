"""新浪全 A 当日快照（复用项目 1 已验证接口）。"""

from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, wait
from typing import Any

import pandas as pd

from qd.logging import get_logger
from qd.providers.base import retry, to_float, to_int

log = get_logger("providers.sina")

_URL = "http://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQNodeData"
_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36",
    "Referer": "https://finance.sina.com.cn/",
}

_CACHE: dict[str, Any] = {"ts": 0.0, "df": None}


@retry(times=2, delay=0.3, backoff=1.0)
def _fetch_page(page: int, num: int = 80, timeout: float = 8.0) -> list[dict]:
    params = {
        "page": page,
        "num": num,
        "sort": "symbol",
        "asc": 1,
        "node": "hs_a",
        "symbol": "",
        "_s_r_a": "page",
    }
    url = _URL + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers=_HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        text = resp.read().decode("utf-8", "ignore")
    text = text.strip()
    if not text or text == "null":
        return []
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # 新浪有时返回非严格 JSON（单引号），做一次宽松替换
        return json.loads(text.replace("'", '"'))


def snapshot(
    force: bool = False,
    max_pages: int = 75,
    max_seconds: float = 30.0,
    workers: int = 8,
) -> pd.DataFrame:
    """返回全 A 快照 DataFrame；缓存 15 秒。

    分页并发抓取并带整轮超时，避免单页重试把一次 tick 拖到几十分钟。
    """
    now = time.time()
    if not force and _CACHE["df"] is not None and now - _CACHE["ts"] < 15:
        return _CACHE["df"].copy()

    rows: list[dict] = []
    pool = ThreadPoolExecutor(max_workers=max(1, workers))
    try:
        futures = [pool.submit(_fetch_page, page) for page in range(1, max_pages + 1)]
        done, pending = wait(futures, timeout=max_seconds)
    finally:
        # 上游超时时不再阻塞整轮，运行中的请求仍受单页超时限制。
        pool.shutdown(wait=False, cancel_futures=True)
    failed = len(pending)
    for future in futures:
        if future not in done:
            continue
        try:
            batch = future.result()
        except Exception as exc:  # noqa: BLE001 - 保留其余分页，缺失代码由腾讯补查
            failed += 1
            log.warning("新浪快照分页失败: %s", exc)
            continue
        if batch:
            rows.extend(batch)
    if failed:
        log.warning("新浪快照缺少 %d 页，其中超时 %d 页", failed, len(pending))
    if not rows:
        raise RuntimeError("新浪全 A 快照为空")

    df = pd.DataFrame(rows)
    df = df.rename(
        columns={
            "symbol": "symbol",
            "code": "code",
            "name": "name",
            "trade": "close",
            "settlement": "preclose",
            "open": "open",
            "high": "high",
            "low": "low",
            "volume": "volume",
            "amount": "amount",
            "turnoverratio": "turnover",
            "changepercent": "pct_chg",
        }
    )
    for col in ("close", "preclose", "open", "high", "low", "volume", "amount", "turnover", "pct_chg"):
        df[col] = df[col].map(to_float)
    df["code"] = df["code"].astype(str).str.zfill(6)
    df["volume"] = df["volume"].map(to_int)
    df = df[df["close"] > 0].copy()
    if not failed:
        _CACHE["df"] = df
        _CACHE["ts"] = now
    return df.copy()


def index_quote(symbols: list[str]) -> pd.DataFrame:
    """新浪实时指数：symbols 形如 sh000001。"""
    url = "https://hq.sinajs.cn/list=" + ",".join(symbols)
    req = urllib.request.Request(url, headers={"Referer": "https://finance.sina.com.cn/"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        text = resp.read().decode("gbk", "ignore")
    rows = []
    for line in text.strip().splitlines():
        if "=" not in line:
            continue
        symbol = line.split("=")[0].split("_")[-1]
        payload = line.split('="', 1)[-1].rstrip('";').split(",")
        if len(payload) < 4:
            continue
        rows.append(
            {
                "code": symbol,
                "name": payload[0],
                "open": to_float(payload[1]),
                "preclose": to_float(payload[2]),
                "close": to_float(payload[3]),
            }
        )
    return pd.DataFrame(rows)
