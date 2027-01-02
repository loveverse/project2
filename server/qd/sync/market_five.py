"""五分钟候选目录只收归档分区与复核结果，不复制原始下载、运行日志或辅助库。"""

from __future__ import annotations

import csv
import datetime as dt
import json
import re
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

import pyarrow.compute as pc
import pyarrow.parquet as pq

from qd.providers.five_candidates import DATASET, REVISION
from qd.providers.five_monthly import digest
from qd.store.daily_archive import _check_file, _path

_META = {"candidate.json", "cross-check.json", "unresolved.csv"}
_COLUMNS = {
    "candidate": "code date ts open high low close volume amount",
    "stock_days": (
        "code date daily_source trade_status traded extra slots input_rows duplicates empty_auction "
        "incomplete invalid_slots volume amount delta_open delta_high delta_low delta_close "
        "delta_volume delta_amount missing_slots state"
    ),
}


def _inspect(root: Path):
    if root.is_symlink() or any((root / name).is_symlink() for name in _META):
        raise ValueError("候选目录或清单是链接")
    check = json.loads((root / "cross-check.json").read_bytes())
    if (
        set(check) != {"candidate_sha256", "unresolved_sha256", "exceptions"}
        or digest(root / "candidate.json") != check["candidate_sha256"]
        or digest(root / "unresolved.csv") != check["unresolved_sha256"]
    ):
        raise ValueError("五分钟复核结果已过期或损坏")
    meta = json.loads((root / "candidate.json").read_bytes())
    parts = meta["partitions"]
    if (
        set(meta)
        != {
            "dataset",
            "revision",
            "version",
            "frequency",
            "timezone",
            "status",
            "days",
            "summary",
            "partitions",
        }
        or meta["version"] != 1
        or meta["status"] != "candidate"
        or meta["frequency"] != 5
        or meta["dataset"] != DATASET
        or meta["revision"] != REVISION
        or meta["timezone"] != "Asia/Shanghai"
        or meta["days"] != len(parts)
        or not parts
        or not meta["summary"]["coverage_complete"]
    ):
        raise ValueError("五分钟候选来源或覆盖异常")
    summary = meta["summary"]
    if (
        set(check["exceptions"])
        - {"reference_suspended", "reference_match", "unresolved", "missing_reference"}
        or any(type(n) is not int or n < 0 for n in check["exceptions"].values())
        or any(not isinstance(n, (int, type(None))) for k, n in summary.items() if k != "states")
        or not all(isinstance(n, int) for n in summary["states"].values())
        or summary["rows"] != 48 * summary["traded_days"]
        or summary["gaps"]
        or summary["duplicates"]
    ):
        raise ValueError("五分钟核验指标不完整")
    with (root / "unresolved.csv").open(encoding="utf-8", newline="") as stream:
        rows = csv.DictReader(stream)
        expected = _COLUMNS["stock_days"].split() + [
            "minute_open",
            "minute_high",
            "minute_low",
            "minute_close",
            "tradestatus",
            "ref_close_diff",
            "ref_volume_diff",
            "ref_amount_diff",
            "verdict",
        ]
        if rows.fieldnames != expected:
            raise ValueError("异常清单列不符")
        excluded = set()
        for row in rows:
            if (
                None in row
                or row["date"] not in parts
                or not re.fullmatch("[0-9]{6}", row["code"])
                or row["verdict"] not in ("unresolved", "missing_reference")
            ):
                raise ValueError("异常清单记录不符")
            excluded.add((row["date"], row["code"]))
    if len(excluded) != sum(check["exceptions"].get(k, 0) for k in ("unresolved", "missing_reference")):
        raise ValueError("异常清单数量不符")
    names = set(_META)
    for day, entry in parts.items():
        if (
            dt.date.fromisoformat(day).isoformat() != day
            or set(entry) != {"key", *_COLUMNS}
            or len(entry["key"]) != 4
            or entry["key"][:2] != [1, REVISION]
            or not all(re.fullmatch("[0-9a-f]{64}", v) for v in entry["key"][2:])
        ):
            raise ValueError("五分钟分区来源无效")
        for kind, columns in _COLUMNS.items():
            part = entry[kind]
            sha = part["sha256"]
            if (
                set(part) != {"path", "bytes", "rows", "sha256", "sources"}
                or part["sources"]
                or not re.fullmatch("[0-9a-f]{64}", sha)
                or part["path"] != _path(kind, day, sha)
            ):
                raise ValueError("五分钟分区路径异常")
            path = _check_file(root, part)
            file = pq.ParquetFile(path)
            if file.schema_arrow.names != columns.split() or pc.unique(
                file.read(columns=["date"])["date"]
            ).to_pylist() != [day]:
                raise ValueError(f"五分钟分区字段或日期不符 {day}")
            names.add(part["path"])
    for kind, key in (("candidate", "rows"), ("stock_days", "expected_days")):
        if sum(entry[kind]["rows"] for entry in parts.values()) != meta["summary"][key]:
            raise ValueError("五分钟总行数不符")
    return names, parts, excluded


def _copy(root, dest, names):
    for name in names:
        target = dest / name
        target.parent.mkdir(exist_ok=True)
        shutil.copyfile(root / name, target)


def sync_candidates(remote, root, out, *, pull_only, local_only):
    local = _inspect(root) if (root / "candidate.json").exists() else None
    if remote.is_dir():
        names, parts, excluded = _inspect(remote)
        if names != {p.relative_to(remote).as_posix() for p in remote.rglob("*") if p.is_file()}:
            raise ValueError("五分钟目录包含清单外文件")
        if local and digest(remote / "cross-check.json") == digest(root / "cross-check.json"):
            return {"changed": False, "days": len(parts), "excluded": len(excluded)}
        if local and local_only and not pull_only:
            return _publish(out, root, local)
        if local:
            overlap = parts.keys() & local[1].keys()
            if any(parts[d] != local[1][d] for d in overlap) or any(
                d in overlap for d, _ in excluded ^ local[2]
            ):
                raise ValueError("五分钟候选或异常名单冲突，已保留双方版本")
        if not local:
            root.parent.mkdir(parents=True, exist_ok=True)
            if root.exists() and any(root.iterdir()):
                raise ValueError("候选目录已有其他文件，拒绝覆盖")
            with TemporaryDirectory(dir=root.parent) as work:
                stage = Path(work) / "archive"
                stage.mkdir()
                _copy(remote, stage, names)
                _inspect(stage)
                if root.exists():
                    root.rmdir()
                stage.rename(root)
            local = names, parts, excluded
        if parts.keys() - local[1].keys():
            if local[1].keys() - parts.keys():
                raise ValueError("两份候选归档各含独有日期，需重新复核合并结果")
            # 远端是本地的严格超集。先补不可变分区，最后替换复核文件作为提交点。
            _extend(root, remote, names, local)
            local = names, parts, excluded
    if not local:
        return {"status": "missing", "days": 0}
    if pull_only or remote.is_dir() and local[1] == parts:
        return {"changed": False, "days": len(local[1]), "excluded": len(local[2])}
    return _publish(out, root, local)


def _extend(root, remote, names, local):
    import duckdb

    with duckdb.connect(str(root / "writer.duckdb")), TemporaryDirectory(dir=root) as work:
        stage = Path(work)
        if _inspect(root) != local:
            raise ValueError("本地候选归档在同步期间已更新")
        _copy(remote, stage, (names - local[0]) | _META)
        for name in names - local[0]:
            dest = root / name
            if dest.is_symlink() or dest.parent.is_symlink():
                raise ValueError("不能写入候选分区链接")
            if dest.exists():
                if digest(dest) != digest(stage / name):
                    raise ValueError("已有候选分区损坏，未覆盖")
            else:
                (stage / name).replace(dest)
        previous = {name: (root / name).read_bytes() for name in _META}
        try:
            for name in ("candidate.json", "unresolved.csv", "cross-check.json"):
                (stage / name).replace(root / name)
            _inspect(root)
        except BaseException:
            for name, content in previous.items():
                (stage / name).write_bytes(content)
                (stage / name).replace(root / name)
            raise


def _publish(out, root, local):
    names, parts, excluded = local
    out.mkdir(parents=True)
    _copy(root, out, names)
    _inspect(out)
    return {"changed": True, "days": len(parts), "excluded": len(excluded)}
