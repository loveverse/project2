"""固定版本的公开行情包。只接收长度与发布方 SHA-256 一致的文件。"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path

import httpx

from qd.providers.five_candidates import DATASET, REVISION


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def atomic_json(path: Path, value: dict):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def catalog(client: httpx.Client, directory: Path, counts: dict) -> dict:
    path = directory / f"{REVISION}.json"
    if path.exists():
        entries = json.loads(path.read_text(encoding="utf-8"))
    else:
        counts["catalog"] += 1
        response = client.get(f"https://huggingface.co/api/datasets/{DATASET}/tree/{REVISION}/minute")
        response.raise_for_status()
        entries = {
            f["path"][7:-8]: {"bytes": f["size"], "sha256": f["lfs"]["oid"]}
            for f in response.json()
            if re.fullmatch(r"minute/\d{4}-\d{2}\.parquet", f["path"])
        }
        atomic_json(path, entries)
    return entries


def download(client: httpx.Client, directory: Path, month: str, entry: dict, counts: dict) -> Path:
    """断线时从本地已有字节续传。站点忽略 Range 时重读该月，绝不拼接两个完整响应。"""
    if not re.fullmatch(r"\d{4}-\d{2}", month) or not re.fullmatch("[0-9a-f]{64}", entry["sha256"]):
        raise ValueError("无效月份或文件摘要")
    path = directory / f"{month}.part"
    url = f"https://huggingface.co/datasets/{DATASET}/resolve/{REVISION}/minute/{month}.parquet"
    for attempt in range(4):
        offset = path.stat().st_size if path.exists() else 0
        size = entry["bytes"]
        if offset >= size:
            if offset == size and digest(path) == entry["sha256"]:
                return path
            path.unlink()
            offset = 0
        try:
            counts["files"] += 1
            headers = {"Range": f"bytes={offset}-"} if offset else {}
            with client.stream("GET", url, headers=headers) as r:
                r.raise_for_status()
                if r.status_code == 206:
                    if r.headers.get("content-range") != f"bytes {offset}-{size - 1}/{size}":
                        raise ValueError(f"{month} 续传范围不符")
                elif r.status_code == 200:
                    offset = 0
                else:
                    raise ValueError(f"{month} 不支持的 HTTP 响应")
                with path.open("ab" if offset else "wb") as f:
                    for chunk in r.iter_bytes(1 << 20):
                        counts["bytes"] += len(chunk)
                        f.write(chunk)
            if path.stat().st_size == size and digest(path) == entry["sha256"]:
                return path
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code < 500 or attempt == 3:
                raise RuntimeError(f"{month} 下载失败 HTTP {exc.response.status_code}") from None
        except httpx.TransportError:
            if attempt == 3:
                raise RuntimeError(f"{month} 网络中断，下次将自动续传") from None
        time.sleep(2**attempt)
    raise ValueError(f"{month} 文件长度或 SHA-256 不符")
