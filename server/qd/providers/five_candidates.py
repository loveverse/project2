"""仅用于对照实验。按样本读取免费源，不接入回测或定时任务。"""

from __future__ import annotations

import io
import json
import struct
import tempfile

import httpx
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from qd.providers.baostock_five import MEASURES, PRICES

DATASET = "ball11133/ashare-market-data"
REVISION = "a5f40e078f302cea1a46c2cc8e914aa025e6d8f8"
MINUTES = {
    f"{minute // 60:02d}{minute % 60:02d}" for start in (570, 780) for minute in range(start + 1, start + 121)
}


def quote_rows(client: httpx.Client, source: str, code: str) -> list:
    symbol = ("sh" if code.startswith("6") else "sz") + code
    if source == "sina":
        r = client.get(
            "https://quotes.sina.cn/cn/api/jsonp_v2.php/=/CN_MarketDataService.getKLineData",
            params={"symbol": symbol, "scale": "5", "ma": "no", "datalen": "1970"},
        )
        r.raise_for_status()
        return json.loads(r.text.partition("=(")[2].partition(");")[0]) or []
    if source == "tencent":
        r = client.get(
            "https://ifzq.gtimg.cn/appstock/app/kline/mkline", params={"param": f"{symbol},m5,,320"}
        )
        r.raise_for_status()
        return r.json()["data"][symbol]["m5"] or []
    raise ValueError(source)


def quotes(source: str, code: str, rows: list) -> pd.DataFrame:
    if source == "tencent":
        df = pd.DataFrame(
            [row[:6] for row in rows], columns=["day", "open", "close", "high", "low", "volume"]
        )
        df["volume"] = pd.to_numeric(df.volume) * (1 if code.startswith(("688", "689")) else 100)
        df["amount"] = float("nan")  # 腾讯没有原始成交额，不用收盘价估算。
        fmt = "%Y%m%d%H%M"
    elif source == "sina":
        df = pd.DataFrame(rows, columns=["day", *MEASURES])
        fmt = "%Y-%m-%d %H:%M:%S"
    else:
        raise ValueError(source)
    df["ts"] = pd.to_datetime(df.pop("day"), format=fmt)
    df["date"] = df.ts.dt.strftime("%Y-%m-%d")
    df["code"] = code
    for field in MEASURES:
        df[field] = pd.to_numeric(df[field]).astype("float64")
    return df


def aggregate_minutes(raw: pd.DataFrame) -> pd.DataFrame:
    """09:30 并入 09:35。仅汇总实际存在的行，缺失时点保留在诊断列中。"""
    df = raw.sort_values(["code", "date", "time"]).rename(columns={"money": "amount"})
    df["date"] = df.date.astype(str)
    for field in PRICES:
        df[field] = df[field].astype(float)
    if df[MEASURES].isna().any().any():
        raise ValueError("原始分钟数据包含空值")
    if not df.time.isin(MINUTES | {"0930"}).all():
        raise ValueError("原始分钟数据含异常时段")
    if df.duplicated(["code", "date", "time"]).any():
        raise ValueError("原始分钟数据有重复")
    stamp = pd.to_datetime(df.date + df.time.replace("0930", "0931"), format="%Y-%m-%d%H%M")
    df["ts"] = stamp.dt.ceil("5min")
    grouped = df.groupby(["code", "date", "ts"], as_index=False)
    return grouped.agg(
        open=("open", "first"),
        high=("high", "max"),
        low=("low", "min"),
        close=("close", "last"),
        volume=("volume", "sum"),
        amount=("amount", "sum"),
        input_rows=("time", "size"),
    )


def _range(client, url, spec):
    # 若站点不支持 Range，直接终止，防止样本验证下载整月全市场。
    with client.stream("GET", url, headers={"Range": "bytes=" + spec}) as r:
        if r.status_code != 206:
            raise ValueError(f"无法按区间读取 Parquet，HTTP {r.status_code}")
        if not spec.startswith("-") and not r.headers["content-range"].startswith(f"bytes {spec}/"):
            raise ValueError("响应文件范围不符")
        return r.read()


def month_sample(client, month: str, codes: tuple[str, ...]) -> pd.DataFrame:
    """只取命中样本的行组，投影到量价列。临时文件内的偏移与远端文件一致。"""
    url = f"https://huggingface.co/datasets/{DATASET}/resolve/{REVISION}/minute/{month}.parquet"
    footer = _range(client, url, "-65536")
    if footer[-4:] != b"PAR1":
        raise ValueError("无效的 Parquet 文件尾")
    size = struct.unpack("<I", footer[-8:-4])[0] + 8
    if size > 8_000_000:
        raise ValueError("文件元数据异常")
    if size > len(footer):
        footer = _range(client, url, f"-{size}")
    meta = pq.read_metadata(io.BytesIO(footer))
    columns = ["code", "date", "time", *PRICES, "volume", "money"]
    if meta.schema.names[: len(columns)] != columns:
        raise ValueError("分钟表列定义变化")
    frames = []
    for i in range(meta.num_row_groups):
        group = meta.row_group(i)
        first, last = group.column(0), group.column(len(columns) - 1)
        stats = first.statistics
        if not stats or not stats.has_min_max:
            raise ValueError("缺少代码范围，不能按样本抽取")
        if not any(stats.min <= code <= stats.max for code in codes):
            continue
        start = first.dictionary_page_offset or first.data_page_offset
        end = (last.dictionary_page_offset or last.data_page_offset) + last.total_compressed_size
        chunk = _range(client, url, f"{start}-{end - 1}")
        with tempfile.TemporaryFile() as f:
            f.seek(start)
            f.write(chunk)
            f.flush()
            table = pq.ParquetFile(f, metadata=meta).read_row_group(i, columns=columns)
            subset = table.filter(pc.is_in(table["code"], value_set=pa.array(codes)))
            if len(subset):
                frames.append(subset.to_pandas())
    if not frames:
        raise ValueError(f"{month} 无样本记录")
    return aggregate_minutes(pd.concat(frames, ignore_index=True))
