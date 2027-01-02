"""用本机临时 bare remote 模拟两台机器，不接触真实行情和 GitHub。"""

import json
import subprocess

import pytest

from qd.store import market_git
from qd.store.db import Database
from qd.sync.market_sync import automatic, synchronize

DAY = "2026-01-05"


def machine(root, code=None):
    db = Database(str(root / "run.duckdb"))
    db.init_schema()
    if code:
        with db.transaction() as c:
            c.execute("INSERT INTO trade_calendar VALUES (?)", [DAY])
            c.execute("INSERT INTO stock_basic (code,board,list_date) VALUES (?,'sz','2000-01-01')", [code])
            c.execute(
                """
                INSERT INTO daily_bars VALUES (?, ?, 10,11,9,10,10,100,1000,1,0,false,'normal','test')
            """,
                [code, DAY],
            )
            c.execute("INSERT INTO adj_factors VALUES (?, ?, 1,'test','official')", [code, DAY])
    return db, {
        "market_git": {
            "store": str(root / "archive.git"),
            "repo": "example/test",
            "authorized": True,
            "enabled": True,
        }
    }


@pytest.fixture
def remote(tmp_path, monkeypatch):
    path = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", "-b", "main", str(path)], check=True)
    monkeypatch.setattr(market_git, "private_url", lambda repo: str(path))
    return path


def test_roundtrip(tmp_path, remote):
    a, cfg = machine(tmp_path / "first", "000001")
    b, other = machine(tmp_path / "second")
    first = synchronize(a, cfg)
    assert first["changed"]
    result = synchronize(b, other)
    assert result["inserted"]["daily_bars"] == 1
    assert result["commit"] == first["commit"]
    assert not synchronize(a, cfg)["changed"]
    assert b.count("adj_factors") == 1


def test_union_and_conflict(tmp_path, remote):
    a, cfg = machine(tmp_path / "first", "000001")
    b, other = machine(tmp_path / "second", "000002")
    synchronize(a, cfg)
    assert synchronize(b, other)["changed"]
    assert synchronize(a, cfg)["inserted"]["daily_bars"] == 1
    assert a.count("adj_factors") == b.count("daily_bars") == 2
    b.execute("UPDATE daily_bars SET close=11, source='other' WHERE code='000001'")
    result = synchronize(b, other)
    assert result["conflicts"] == 1 and not result["changed"]
    report = next((tmp_path / "second/archive.git.conflicts").glob("*.csv")).read_text()
    assert "other" in report and "test" in report
    assert b.query("SELECT max(close) AS v FROM daily_bars").iloc[0].v == 11


def test_lost_response(tmp_path, remote, monkeypatch):
    a, cfg = machine(tmp_path / "first", "000001")
    run = market_git.MarketGit.git
    pushes = []

    def interrupt(self, *args, **kw):
        result = run(self, *args, **kw)
        if args[0] == "push":
            pushes.append(1)
            raise market_git.TransportError("timeout")
        return result

    monkeypatch.setattr(market_git.MarketGit, "git", interrupt)
    assert synchronize(a, cfg)["status"] == "synced"
    assert len(pushes) == 1


def test_private_only(monkeypatch):
    for result in ({}, {"visibility": "public", "private": False, "full_name": "demo/data"}):
        monkeypatch.setattr(market_git, "_run", lambda *a, value=result, **kw: json.dumps(value))
        with pytest.raises(ValueError, match="私有"):
            market_git.private_url("demo/data")
    with pytest.raises(ValueError, match="owner/repo"):
        market_git.private_url("https://example.com/private")


def test_offline(tmp_path, remote, monkeypatch):
    a, cfg = machine(tmp_path / "first", "000001")
    attempts = []

    def fail(*args):
        attempts.append(True)
        raise market_git.TransportError("offline")

    with monkeypatch.context() as patch:
        patch.setattr(market_git, "private_url", fail)
        assert automatic(a, cfg)["status"] == "pending"
        assert len(attempts) == 3
    assert synchronize(Database(a.path), cfg)["changed"]


def test_racing_push_retries_without_force(tmp_path, remote, monkeypatch):
    other = tmp_path / "other.git"
    subprocess.run(["git", "init", "--bare", "-b", "main", str(other)], check=True)
    a, cfg = machine(tmp_path / "first", "000001")
    b, cfg_b = machine(tmp_path / "second", "000002")
    with monkeypatch.context() as patch:
        patch.setattr(market_git, "private_url", lambda repo: str(other))
        first = synchronize(a, cfg)["commit"]
    git = market_git.MarketGit.git
    attempts = []

    def race(self, *args, **kwargs):
        if args[0] == "push":
            if not attempts:
                subprocess.run(["git", "-C", str(other), "push", str(remote), "main"], check=True)
            attempts.append(args)
        return git(self, *args, **kwargs)

    monkeypatch.setattr(market_git.MarketGit, "git", race)
    assert synchronize(b, cfg_b)["changed"]
    assert len(attempts) == 2 and b.count("daily_bars") == 2
    assert (
        subprocess.check_output(["git", "-C", str(remote), "rev-parse", "main^"], text=True).strip() == first
    )


def test_incremental_local_and_dirty_tree(tmp_path):
    db, cfg = machine(tmp_path, "000001")
    cfg["market_git"]["repo"] = ""
    assert synchronize(db, cfg)["status"] == "local"
    db.execute("UPDATE daily_bars SET amount=2000")
    assert synchronize(db, cfg)["changed"]
    store = tmp_path / "archive.git"
    changes = subprocess.check_output(
        ["git", "-C", str(store), "diff", "--no-renames", "--name-only", "HEAD^", "HEAD"], text=True
    ).splitlines()
    assert "manifest.json" in changes and sum(n.startswith("daily_bars/") for n in changes) == 2
    secret = store / ".env"
    secret.write_text("test-private")
    with pytest.raises(ValueError, match="本地改动"):
        synchronize(db, cfg)
    assert secret.read_text() == "test-private"


@pytest.mark.parametrize("fault", ["manifest", "private", "bad_hash"])
def test_invalid_tree_never_imports(tmp_path, remote, fault):
    a, cfg = machine(tmp_path / "first", "000001")
    b, cfg_b = machine(tmp_path / "other")
    synchronize(a, cfg)
    clone = tmp_path / "tamper"
    subprocess.run(["git", "clone", str(remote), str(clone)], check=True)
    if fault == "private":
        (clone / "trades.csv").write_text("secret")
    else:
        meta = clone / "manifest.json"
        data = json.loads(meta.read_bytes())
        entry = data["partitions"]["daily_bars"][DAY]
        if fault == "manifest":
            entry["path"] = "../private"
            meta.write_text(json.dumps(data))
        else:
            (clone / entry["path"]).write_bytes(b"test")
    for args in [
        ["add", "."],
        ["-c", "user.name=test", "-c", "user.email=t@t", "commit", "-m", "bad"],
        ["push"],
    ]:
        subprocess.run(["git", *args], cwd=clone, check=True)
    result = automatic(b, cfg_b)
    assert result["status"] == "pending" and b.count("daily_bars") == 0
    assert "secret" not in str(result)


def test_missing_authorization_and_disabled(tmp_path):
    a, cfg = machine(tmp_path, "000001")
    cfg["market_git"]["authorized"] = False
    assert automatic(a, cfg)["status"] == "pending"
    assert not (tmp_path / "archive.git").exists()
    cfg["market_git"]["enabled"] = False
    assert automatic(a, cfg) is None


def test_five_candidates_restored_and_extended(tmp_path, remote, monkeypatch):
    import pandas as pd
    import pyarrow as pa

    from qd.providers.five_candidates import REVISION
    from qd.store.daily_archive import _encode
    from qd.sync.five_backfill import run
    from qd.sync.five_review import cross_check
    from tests.test_five_backfill import daily, minutes

    a, cfg = machine(tmp_path / "first", "000001")
    b, cfg_b = machine(tmp_path / "second")
    daily_root = tmp_path / "daily"
    daily_root.mkdir()
    for config, name in [(cfg, "a"), (cfg_b, "b")]:
        config["market_git"].update(five=True, five_authorized=True)
        config["app"] = {"five_root": tmp_path / name}
    root = cfg["app"]["five_root"]
    root.mkdir()
    (root / f"{REVISION}.json").write_text(json.dumps({"2026-01": {"sha256": "a" * 64}}))
    (root / ".env").write_text("must stay local")
    days = [DAY]

    def download(client, folder, month, entry, counts):
        path = folder / "data"
        pd.concat([minutes("000001", day) for day in days]).to_parquet(path, index=False)
        return path

    monkeypatch.setattr("qd.sync.five_backfill.download", download)
    for n in (1, 2):
        files = {
            d: _encode("daily_bars", d, pa.Table.from_pylist([daily("000001", d)]), daily_root) for d in days
        }
        manifest = {
            "format": "qd-daily",
            "version": 1,
            "audit": {"complete": True, "expected_stock_days": n},
            "partitions": {"daily_bars": files},
        }
        (daily_root / "manifest.json").write_text(json.dumps(manifest))
        run(daily_root, root)
        cross_check(daily_root, root, offline=True)
        assert synchronize(a, cfg)["five"]["changed"]
        assert synchronize(b, cfg_b, pull_only=True)["five"]["days"] == n
        assert not (cfg_b["app"]["five_root"] / ".env").exists()
        assert not synchronize(b, cfg_b)["five"]["changed"]
        days.append("2026-01-06")
    def tree(*args):
        return subprocess.check_output(["git", "-C", str(remote), *args], text=True).strip()

    assert tree("branch", "--format=%(refname:short)") == "main"
    before = tree("rev-parse", "main:five")
    cfg["market_git"]["five"] = False
    a.execute("INSERT INTO trade_calendar VALUES ('2026-01-06')")
    a.execute("INSERT INTO daily_bars SELECT * REPLACE ('2026-01-06' AS date) FROM daily_bars")
    a.execute("INSERT INTO adj_factors SELECT * REPLACE ('2026-01-06' AS date) FROM adj_factors")
    assert synchronize(a, cfg)["changed"]
    assert tree("rev-parse", "main:five") == before
    cfg["market_git"]["five"] = True
    (root / "unresolved.csv").write_text("invalid")
    with pytest.raises(ValueError, match="复核"):
        synchronize(a, cfg)


def test_same_price_from_different_sources_does_not_churn(tmp_path, remote):
    a, cfg = machine(tmp_path / "first", "000001")
    b, other = machine(tmp_path / "second", "000001")
    b.execute("UPDATE daily_bars SET source='other'")
    first = synchronize(a, cfg)
    second = synchronize(b, other)
    assert first["commit"] == second["commit"] and second["conflicts"] == 0
    assert b.query("SELECT source FROM daily_bars").iloc[0].source == "other"


def test_automatic_skips_other_database_and_respects_lock(tmp_path):
    from qd.sync.market_sync import _exclusive

    db, cfg = machine(tmp_path, "000001")
    cfg["market_git"]["repo"] = ""
    cfg["app"] = {"db_path": tmp_path / "elsewhere.duckdb"}
    assert automatic(db, cfg) is None
    cfg["app"]["db_path"] = db.path
    with _exclusive(tmp_path / "archive.git"):
        result = automatic(db, cfg)
        assert result["status"] == "pending" and "正在运行" in result["error"]
    assert automatic(db, cfg)["status"] == "local"
    assert json.loads(db.get_state("market_git"))["status"] == "local"


def test_startup_pulls_before_gap_scan_and_publishes_even_when_complete(tmp_path, monkeypatch):
    from qd.sync import market_sync, startup_sync

    db, cfg = machine(tmp_path, "000001")
    events = []

    def scan(*args):
        events.append("scan")
        return {"target": DAY, "has_gap": False}

    def sync(*args, pull_only=False):
        events.append("pull" if pull_only else "publish")
        return {"status": "synced"}

    monkeypatch.setattr(market_sync, "synchronize", sync)
    monkeypatch.setattr(startup_sync, "detect_gaps", scan)
    monkeypatch.setattr(startup_sync, "_step_calendar", lambda *args: {})
    assert startup_sync.run_startup_sync(db, cfg)["status"] == "done"
    assert events == ["pull", "scan", "scan", "publish"]


def test_close_publishes_after_factors(tmp_path, monkeypatch):
    from qd import scheduler
    from qd.predict import planner
    from qd.sync import daily_sync, feature_build, history_sync, intraday_sync, market_sync

    db, cfg = machine(tmp_path, "000001")
    events = []

    def record(name):
        def call(*args, **kwargs):
            events.append(name)
            return {"date": DAY}

        return call

    monkeypatch.setattr(
        market_sync,
        "automatic",
        lambda *args, pull_only=False: events.append("pull" if pull_only else "publish"),
    )
    monkeypatch.setattr(daily_sync, "sync_daily", record("bars"))
    monkeypatch.setattr(daily_sync, "repair_day_gaps", record("repair"))
    monkeypatch.setattr(feature_build, "build_features", record("features"))
    monkeypatch.setattr(history_sync, "sync_indices", record("indices"))
    monkeypatch.setattr(history_sync, "sync_adj_factors", record("factors"))
    monkeypatch.setattr(scheduler, "_theme_v2_chain", record("theme"))
    monkeypatch.setattr(planner, "make_plan", record("plan"))
    monkeypatch.setattr(intraday_sync, "verify_close_complete", record("verify"))
    scheduler._close_sync(db, cfg)
    assert events[:2] == ["pull", "bars"]
    assert events.index("publish") > events.index("factors")
