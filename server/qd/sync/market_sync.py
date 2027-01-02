"""启动和收盘共用的行情仓同步。运行库是待上传数据的持久来源。"""

from __future__ import annotations

import json
import threading
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import duckdb

from qd.config import ROOT
from qd.logging import get_logger
from qd.store.daily_archive import PARTITIONED, export_daily, restore_daily
from qd.store.daily_audit import COLUMNS, window
from qd.store.db import Database
from qd.store.market_git import DAILY, MarketGit, TransportError
from qd.utils.calendar import now_cn

log = get_logger("sync.market")
_LOCK = threading.Lock()
STATE = "market_git"
DEFAULT_STORE = ROOT.parent / "pc_stock_data"


@contextmanager
def _exclusive(store):
    # 线程间非阻塞，进程间用 DuckDB 的文件锁。崩溃时由系统释放。
    if not _LOCK.acquire(blocking=False):
        raise ValueError("行情同步正在运行")
    try:
        store.parent.mkdir(parents=True, exist_ok=True)
        with duckdb.connect(str(store.with_name(f".{store.name}.lock.duckdb"))):
            yield
    finally:
        _LOCK.release()


def _names(data):
    return {"manifest.json"} | {
        part["path"] for entries in data["partitions"].values() for part in entries.values()
    }


def _attach(conn, path):
    escaped = str(path).replace("'", "''")
    conn.execute(f"ATTACH '{escaped}' AS incoming (READ_ONLY)")


def _merge(db: Database, incoming: Path, store: Path, commit: str):
    """先比较、后补缺。相同键内容不同保留双方，冲突明细只在本机。"""
    inserted, conflicts, keep_remote = {}, set(), set()
    with db.transaction() as conn:
        _attach(conn, incoming)
        conn.execute("CREATE TEMP TABLE diffs(kind VARCHAR, date VARCHAR, code VARCHAR, lhs JSON, rhs JSON)")
        for name, cols in COLUMNS.items():
            keys = "date" if name == "trade_calendar" else "code"
            if name in PARTITIONED:
                keys = "code,date"
                cond = " OR ".join(
                    f"l.{k} IS DISTINCT FROM r.{k}"
                    for k in cols.split(",")
                    if k not in ("code", "date", "source")
                )
                keep_remote.update(
                    d
                    for (d,) in conn.execute(f"""
                    SELECT DISTINCT l.date FROM {name} l JOIN incoming.{name} r USING ({keys})
                    WHERE l.source IS DISTINCT FROM r.source
                """).fetchall()
                )
                conn.execute(f"""
                    INSERT INTO diffs SELECT '{name}',l.date,l.code,to_json(l),to_json(r)
                    FROM {name} l JOIN incoming.{name} r USING ({keys}) WHERE {cond}
                """)
            inserted[name] = conn.execute(f"""
                INSERT INTO {name} ({cols}) SELECT {cols} FROM incoming.{name}
                ANTI JOIN {name} USING ({keys})
            """).fetchone()[0]
        count = conn.execute("SELECT count(*) FROM diffs").fetchone()[0]
        if count:
            conflicts = {d for (d,) in conn.execute("SELECT DISTINCT date FROM diffs").fetchall()}
            report = store.parent / f"{store.name}.conflicts"
            report.mkdir(exist_ok=True)
            conn.sql("SELECT * FROM diffs ORDER BY date,code,kind").write_csv(
                str(report / f"{commit}.csv"), header=True
            )
    return inserted, sorted(conflicts), count, sorted(conflicts | keep_remote)


def _publication_source(db, incoming, keep_remote, tmp):
    if not keep_remote:
        return Path(db.path)
    # 仅在发布副本保留远端争议行与来源，避免两台机器来回改写相同价格的来源。
    snapshot = tmp / "publish.duckdb"
    with db.connect(read_only=True) as conn:
        start, end = window(conn)
    with duckdb.connect(str(snapshot)) as conn:
        _attach(conn, Path(db.path))
        for name, cols in COLUMNS.items():
            where = "" if name == "stock_basic" else "WHERE date BETWEEN ? AND ?"
            conn.execute(
                f"CREATE TABLE {name} AS SELECT {cols} FROM incoming.{name} {where}",
                [start, end] if where else [],
            )
        conn.execute("DETACH incoming")
        _attach(conn, incoming)
        for name in PARTITIONED:
            cols = COLUMNS[name].split(",")[2:]
            updates = ",".join(f"{col}=r.{col}" for col in cols)
            conn.execute(
                f"""UPDATE {name} AS l SET {updates} FROM incoming.{name} r
                WHERE l.date=r.date AND l.code=r.code AND l.date IN (SELECT unnest(?))""",
                [keep_remote],
            )
    return snapshot


def _snapshot(db, git, tmp, base, pull_only, five_root):
    incoming = tmp / "incoming.duckdb"
    result = {"conflicts": 0, "inserted": {}, "commit": base, "changed": False}
    keep_remote = []
    remote = git.path
    out = tmp / "write"
    if base and (git.repo or pull_only):
        remote = tmp / "read"
        remote.mkdir()
        files = git.checkout(base, remote)
        data = json.loads((remote / "manifest.json").read_bytes())
        if _names(data) != {n for n in files if not n.startswith("five/")}:
            raise ValueError("远端文件与日线清单不符")
        audit = restore_daily(remote, incoming)
        with duckdb.connect(str(incoming), read_only=True) as conn:
            window(conn, audit["start"], audit["end"])
    if five_root:
        from qd.sync.market_five import sync_candidates

        result["five"] = sync_candidates(
            remote / "five", five_root, out / "five", pull_only=pull_only, local_only=not git.repo
        )
    if base and (git.repo or pull_only):
        inserted, conflicts, count, keep_remote = _merge(db, incoming, git.path, base)
        result.update(
            inserted=inserted,
            conflicts=count,
            conflict_days=conflicts,
            start=audit["start"],
            end=audit["end"],
        )
        git.accept(base)
    if pull_only:
        if not base:
            result["empty"] = True
        return result
    with db._lock:
        source = _publication_source(db, incoming, keep_remote, tmp)
        summary = export_daily(source, out)
    data = json.loads((out / "manifest.json").read_bytes())
    names = _names(data)
    names.update(p.relative_to(out).as_posix() for p in (out / "five").rglob("*") if p.is_file())
    commit = git.publish(out, names, base)
    return {
        **result,
        "changed": commit != base,
        "commit": commit,
        "start": summary["audit"]["start"],
        "end": summary["audit"]["end"],
        "days": len(data["partitions"]["daily_bars"]),
        "bytes": summary["parquet_bytes"],
    }


def _attempt(db, git, pull_only, five_root):
    for attempt in range(3):
        with TemporaryDirectory(dir=git.metadata, prefix="sync-") as tmp:
            try:
                base = git.fetch()
                return _snapshot(db, git, Path(tmp), base, pull_only, five_root)
            except TransportError:
                # 拒推或响应丢失，重新拉取后根据实际树决定是否仍需要提交。
                if attempt == 2:
                    raise


def synchronize(db, cfg, *, pull_only=False):
    settings = cfg.get("market_git") or {}
    store = Path(settings.get("store") or DEFAULT_STORE).expanduser().resolve()
    repo = settings.get("repo", "")
    if store == ROOT or ROOT in store.parents:
        raise ValueError("请使用代码仓外的独立行情仓")
    if repo and settings.get("authorized") is not True:
        raise ValueError("尚未确认日线远端同步授权")
    include_five = settings.get("five") is True
    if include_five and repo and settings.get("five_authorized") is not True:
        raise ValueError("尚未确认五分钟候选数据同步授权")
    with _exclusive(store):
        git = MarketGit(store, DAILY, repo)
        root = None
        if include_five:
            app = cfg["app"]
            root = Path(app.get("five_root") or Path(app["reports_dir"]) / "hs-5m/backfill-2026")
        result = _attempt(db, git, pull_only, root)
        result["status"] = "synced" if repo else "local"
        if result.get("empty"):
            result["status"] = "empty"
        if result["conflicts"]:
            result["status"] = "conflict"
        if result.get("five", {}).get("status") == "missing":
            result["status"] = "pending"
        return result


def automatic(db, cfg, *, pull_only=False):
    settings = cfg.get("market_git") or {}
    if not settings.get("enabled"):
        return None
    configured_db = cfg.get("app", {}).get("db_path")
    if configured_db and Path(getattr(db, "path", "")).resolve() != Path(configured_db).resolve():
        return None
    if pull_only and not settings.get("repo"):
        return None
    try:
        result = synchronize(db, cfg, pull_only=pull_only)
    except Exception as exc:  # noqa: BLE001 - 独立同步失败不阻塞原收盘链路
        message = str(exc) if isinstance(exc, (TransportError, ValueError)) else type(exc).__name__
        result = {"status": "pending", "error": message[:250]}
        log.warning("行情仓待重试 %s", result["error"])
    try:
        db.set_state(STATE, json.dumps(result, ensure_ascii=False), now_cn().isoformat())
    except Exception:  # noqa: BLE001 - 存储状态失败也不阻塞行情处理
        log.warning("无法保存行情仓状态")
    return result
