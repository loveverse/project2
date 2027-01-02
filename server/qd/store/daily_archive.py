"""按交易日发布不可变 Parquet 文件，以 manifest.json 的原子替换作为提交点。"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import duckdb
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from qd.store.daily_audit import COLUMNS, audit, window
from qd.store.db import Database

VERSION = 1
PARTITIONED = ("daily_bars", "adj_factors")


def _partitions(conn, name):
    if name not in PARTITIONED:
        key = "date" if name == "trade_calendar" else "code"
        cursor = conn.sql(f"SELECT * FROM hs_{name} ORDER BY {key}")
        yield "all", cursor.to_arrow_table() if hasattr(cursor, "to_arrow_table") else cursor.fetch_arrow_table()
        return

    # 批量排序读取，避免对百万行表逐日全表扫描。跨批次的同一天拼成一份文件。
    cursor = conn.sql(f"SELECT * FROM hs_{name} ORDER BY date,code")
    reader = cursor.to_arrow_reader(65536) if hasattr(cursor, "to_arrow_reader") else cursor.fetch_record_batch(65536)
    current, pieces = None, []
    for batch in reader:
        offset = 0
        counts = pc.value_counts(batch.column("date")).to_pylist()
        for entry in sorted(counts, key=lambda item: item["values"]):
            day, count = entry["values"], entry["counts"]
            if pieces and day != current:
                yield current, pa.Table.from_batches(pieces).combine_chunks()
                pieces = []
            pieces.append(batch.slice(offset, count))
            current = day
            offset += count
    if pieces:
        yield current, pa.Table.from_batches(pieces).combine_chunks()


def _path(name: str, day: str, digest: str) -> str:
    return f"{name}/{day}-{digest}.parquet"


def _encode(name, day, table, stage):
    sink = pa.BufferOutputStream()
    pq.write_table(table, sink, compression="zstd")
    buf = sink.getvalue()
    digest = hashlib.sha256(buf).hexdigest()
    rel = _path(name, day, digest)
    file = stage / rel
    file.parent.mkdir(exist_ok=True)
    file.write_bytes(buf)
    if not pq.ParquetFile(file).read().equals(table):
        raise ValueError(f"分区读回不一致 {rel}")
    return {
        "path": rel, "sha256": digest, "rows": len(table), "bytes": len(buf),
        "sources": sorted(set(table["source"].to_pylist()) - {None}) if "source" in table.column_names else [],
    }


def _check_file(root, entry):
    path = root / entry["path"]
    if path.is_symlink() or path.parent.is_symlink() or not path.is_file():
        raise ValueError(f"分区缺失或路径无效 {path}")
    if path.stat().st_size != entry["bytes"] or hashlib.sha256(path.read_bytes()).hexdigest() != entry["sha256"]:
        raise ValueError(f"分区校验失败 {path}")
    if pq.ParquetFile(path).metadata.num_rows != entry["rows"]:
        raise ValueError(f"分区行数不符 {path}")
    return path


def export_daily(source: Path, root: Path, start=None, end=None, report_dir=None) -> dict:
    """在同一个只读快照内核验并导出。重复发布时保留已有文件的内容和修改时间。"""
    root = root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    manifest = root / "manifest.json"
    if manifest.exists():
        previous = json.loads(manifest.read_text(encoding="utf-8"))
        if previous.get("format") != "qd-daily" or previous.get("version") != VERSION:
            raise ValueError("目标目录已有其他格式的清单")
    with TemporaryDirectory(dir=root, prefix=".staging-") as work:
        stage = Path(work)
        partitions = {}
        with duckdb.connect(str(source), read_only=True) as conn:
            conn.execute("SET threads=4")
            conn.begin()
            summary = audit(conn, *window(conn, start, end), report_dir)
            if not summary["complete"]:
                raise ValueError(f"日线或复权因子未通过核验，未发布。{summary['issues']}")
            for name in COLUMNS:
                partitions[name] = {
                    day: _encode(name, day, table, stage) for day, table in _partitions(conn, name)
                }
                if sum(e["rows"] for e in partitions[name].values()) != summary["rows"][name]:
                    raise ValueError(f"导出行数不符 {name}")
        data = {"format": "qd-daily", "version": VERSION, "audit": summary, "partitions": partitions}
        payload = (json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()
        changed = size = 0
        for entries in partitions.values():
            for entry in entries.values():
                src = _check_file(stage, entry)
                dest = root / entry["path"]
                if dest.parent.is_symlink() or dest.is_symlink():
                    raise ValueError(f"不可写入链接路径 {dest}")
                if dest.exists():
                    _check_file(root, entry)
                else:
                    dest.parent.mkdir(exist_ok=True)
                    src.replace(dest)
                    changed += 1
                size += entry["bytes"]
        if not manifest.exists() or manifest.read_bytes() != payload:
            (stage / manifest.name).write_bytes(payload)
            (stage / manifest.name).replace(manifest)
    return {"manifest": str(manifest), "new_files": changed, "parquet_bytes": size, "audit": summary}


def _files(root, name, entries):
    paths = []
    for day, entry in entries.items():
        if name in PARTITIONED:
            if dt.date.fromisoformat(day).isoformat() != day:
                raise ValueError("无效分区日期")
        elif day != "all":
            raise ValueError("无效基础表分区")
        digest = entry["sha256"]
        if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            raise ValueError("无效分区摘要")
        if entry["path"] != _path(name, day, digest):
            raise ValueError("分区路径与清单不符")
        path = _check_file(root, entry)
        if name in PARTITIONED and pc.unique(pq.ParquetFile(path).read(columns=["date"])["date"]).to_pylist() != [day]:
            raise ValueError(f"分区日期不符 {day}")
        paths.append(str(path))
    if not paths:
        raise ValueError(f"缺少分区 {name}")
    return paths


def restore_daily(root: Path, target: Path) -> dict:
    """校验后恢复到全新的 DuckDB，拒绝覆盖任何已有文件。"""
    if target.exists() or target.is_symlink():
        raise FileExistsError(f"请指定新文件，目标已存在 {target}")
    root = root.resolve()
    data = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    if data.get("format") != "qd-daily" or data.get("version") != VERSION:
        raise ValueError("不支持的日线清单格式")
    parts = data["partitions"]
    if set(parts) != set(COLUMNS):
        raise ValueError("清单表集合不符")
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent, prefix=".restore-") as work:
        path = Path(work) / "restore.duckdb"
        db = Database(str(path))
        db.init_schema()
        with db.transaction() as conn:
            conn.execute("SET threads=4")
            for name, columns in COLUMNS.items():
                files = _files(root, name, parts[name])
                conn.execute(f"INSERT INTO {name} ({columns}) SELECT {columns} FROM read_parquet(?)", [files])
                count = conn.execute(f"SELECT count(*) FROM {name}").fetchone()[0]
                if count != data["audit"]["rows"][name]:
                    raise ValueError(f"恢复行数不符 {name}")
            days = {d for (d,) in conn.execute("SELECT date FROM trade_calendar").fetchall()}
            if any(set(parts[name]) != days for name in PARTITIONED):
                raise ValueError("交易日历和分区清单不一致")
            expected = data["audit"]
            result = audit(conn, expected["start"], expected["end"])
            if not result["complete"] or result != expected:
                raise ValueError("恢复核验未通过")
        # 临时文件在同一文件系统，link 同时确保并发创建时也不会覆盖已有库。
        os.link(path, target)
    return result
