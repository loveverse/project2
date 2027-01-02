"""日 K 独立数据仓。所有写入只针对临时库和临时目录。"""

import datetime as dt
import hashlib
import json
import shutil

import duckdb
import pytest
from typer.testing import CliRunner

from qd.cli import app
from qd.store.daily_archive import export_daily, restore_daily
from qd.store.daily_audit import COLUMNS, audit, window
from qd.store.db import Database

START = "2026-01-05"
END = "2026-01-07"


@pytest.fixture
def source(tmp_path, monkeypatch):
    monkeypatch.setattr("qd.store.daily_audit.now_cn", lambda: dt.datetime(2026, 1, 8, 15, 1))
    path = tmp_path / "source.duckdb"
    db = Database(str(path))
    db.init_schema()
    with db.transaction() as c:
        c.execute("""
            INSERT INTO trade_calendar VALUES ('2026-01-05'),('2026-01-06'),('2026-01-07'),('2026-01-08');
            INSERT INTO stock_basic (code,board,list_date,out_date,source) VALUES
            ('000001','sz','1991-01-01',NULL,'test'),
            ('600001','sh','2026-01-06','','test'),
            ('300001','cy','2020-03-10','2026-01-07','test'),
            ('688001','kc','2026-01-07','','test'),
            ('920001','bj','2020-01-01','','test');
            INSERT INTO daily_bars
            SELECT code,date,10,11,9,10,10,
                   CASE WHEN code='300001' THEN 0 ELSE 100 END,1000,1,0,false,
                   CASE WHEN code='300001' AND date='2026-01-06' THEN 'suspended' ELSE 'normal' END,'fixture'
            FROM stock_basic CROSS JOIN trade_calendar
            WHERE date>=list_date AND date<coalesce(nullif(out_date,''),'9999-12-31');
            INSERT INTO adj_factors SELECT code,date,1.01,'fixture','official' FROM daily_bars;
            CREATE TABLE unrelated(private_value VARCHAR);
            INSERT INTO unrelated VALUES ('must-not-be-exported');
        """)
    return path


def test_window_and_read_only_audit(source, tmp_path):
    before = hashlib.sha256(source.read_bytes()).digest()
    report = tmp_path / "report"
    with duckdb.connect(str(source), read_only=True) as c:
        now = dt.datetime(2026, 1, 8, 14, 59)
        assert window(c, now=now) == ("2025-01-08", END)
        assert window(c, now=now.replace(hour=15))[1] == "2026-01-08"
        with pytest.raises(ValueError, match="已收盘"):
            window(c, end="2026-01-08", now=now)
        result = audit(c, START, END, report)
    assert result["complete"] and result["stocks"] == 4
    assert result["rows"]["daily_bars"] == result["expected_stock_days"] == 8
    assert result["issues"]["suspended"] == 1
    assert result["issues"]["normal_zero_volume"] == 1
    assert json.loads((report / "summary.json").read_text()) == result
    assert "suspended,300001,2026-01-06" in (report / "details.csv").read_text()
    assert hashlib.sha256(source.read_bytes()).digest() == before


def test_gaps_duplicates_and_quality_are_blocking(source, tmp_path):
    with duckdb.connect(str(source)) as c:
        c.execute("""
            DELETE FROM daily_bars WHERE date='2026-01-06' OR (code='000001' AND date='2026-01-05');
            UPDATE daily_bars SET low=20 WHERE code='000001';
            INSERT INTO daily_bars (code,date) VALUES ('300001','2026-01-07');
            DELETE FROM adj_factors WHERE code='688001';
            UPDATE adj_factors SET quality='failed', factor=0 WHERE code='600001';
            CREATE OR REPLACE TABLE daily_bars AS SELECT * FROM daily_bars UNION ALL
                SELECT * FROM daily_bars WHERE code='000001' AND date='2026-01-07';
        """)
        result = audit(c, START, END, tmp_path)
    assert not result["complete"]
    counts = result["issues"]
    assert counts["missing_day"] == 1 and counts["missing_bar"] == 4
    assert counts["extra_bar"] == counts["duplicate_bar"] == counts["missing_factor"] == 1
    assert counts["failed_factor"] == counts["invalid_factor"] == 2
    assert counts["invalid_bar"] == 3
    assert "missing_bar,000001,2026-01-05" in (tmp_path / "details.csv").read_text()
    with pytest.raises(ValueError, match="未通过核验"):
        export_daily(source, tmp_path / "out", START, END)
    assert not (tmp_path / "out" / "manifest.json").exists()


def test_roundtrip_and_idempotence(source, tmp_path):
    root = tmp_path / "data"
    first = export_daily(source, root, START, END)
    assert first["new_files"] == 8
    stamps = {p: p.stat().st_mtime_ns for p in root.rglob("*") if p.is_file()}
    second = export_daily(source, root, START, END)
    assert second["new_files"] == 0
    assert stamps == {p: p.stat().st_mtime_ns for p in root.rglob("*") if p.is_file()}
    manifest = json.loads((root / "manifest.json").read_text())
    assert set(manifest["partitions"]) == set(COLUMNS)
    assert all(p.suffix in {".json", ".parquet"} for p in stamps)
    copy = shutil.copytree(root, tmp_path / "other")
    target = tmp_path / "new.duckdb"
    assert restore_daily(copy, target) == first["audit"]
    with duckdb.connect(str(target), read_only=True) as c, duckdb.connect(str(source), read_only=True) as orig:
        audit(orig, START, END)
        for name in COLUMNS:
            assert c.execute(f"SELECT * FROM {name} ORDER BY ALL").fetchall() == orig.execute(
                f"SELECT * FROM hs_{name} ORDER BY ALL"
            ).fetchall()
        assert not c.execute("SELECT * FROM daily_bars WHERE code='920001'").fetchall()
        assert c.execute("SELECT min(code) FROM stock_basic").fetchone()[0] == "000001"
    with pytest.raises(FileExistsError):
        restore_daily(copy, target)


def test_one_day_change_and_failed_publication(source, tmp_path):
    root = tmp_path / "out"
    export_daily(source, root, START, END)
    manifest = root / "manifest.json"
    old = json.loads(manifest.read_text())
    with duckdb.connect(str(source)) as c:
        c.execute("UPDATE daily_bars SET amount=2000 WHERE date=?", [END])
    assert export_daily(source, root, START, END)["new_files"] == 1
    new = json.loads(manifest.read_text())
    new["partitions"]["daily_bars"][END] = old["partitions"]["daily_bars"][END]
    assert new == old
    previous = manifest.read_bytes()
    with duckdb.connect(str(source)) as c:
        c.execute("DELETE FROM adj_factors WHERE date=?", [START])
    with pytest.raises(ValueError, match="未通过核验"):
        export_daily(source, root, START, END)
    assert manifest.read_bytes() == previous
    assert restore_daily(root, tmp_path / "recovered.duckdb")["complete"]


@pytest.mark.parametrize("fault", ["corruption", "missing", "wrong_day", "wrong_path"])
def test_broken_archives_never_publish_a_database(source, tmp_path, fault):
    root = tmp_path / "out"
    export_daily(source, root, START, END)
    manifest = root / "manifest.json"
    data = json.loads(manifest.read_text())
    parts = data["partitions"]["daily_bars"]
    if fault == "corruption":
        file = root / parts[START]["path"]
        buf = file.read_bytes()
        file.write_bytes(b"X" + buf[1:])
    elif fault == "missing":
        del parts[END]
    elif fault == "wrong_day":
        parts[END] = parts[START]
    else:
        parts[END]["path"] = "../source.duckdb"
    manifest.write_text(json.dumps(data))
    target = tmp_path / "restored.duckdb"
    with pytest.raises(ValueError):
        restore_daily(root, target)
    assert not target.exists()


def test_cli_commands(source, tmp_path, monkeypatch):
    monkeypatch.setenv("QD_DB_PATH", str(source))
    runner = CliRunner()
    root = ["--root", str(tmp_path / "archive")]
    opts = ["--start", START, "--end", END, "--report", str(tmp_path / "reports")]
    for args in (
        ["daily-audit", *opts],
        ["daily-export", *opts, *root],
        ["daily-restore", *root, "--target", str(tmp_path / "restored.duckdb")],
    ):
        result = runner.invoke(app, args)
        assert result.exit_code == 0, result.exception
        assert json.loads(result.stdout)


def test_interrupted_publication_preserves_last_manifest(source, tmp_path, monkeypatch):
    from pathlib import Path

    root = tmp_path / "out"
    export_daily(source, root, START, END)
    manifest = root / "manifest.json"
    previous = manifest.read_bytes()
    with duckdb.connect(str(source)) as c:
        c.execute("UPDATE daily_bars SET amount=2345 WHERE date=?", [END])
    replace = Path.replace

    def interrupt(path, target):
        if target == manifest:
            raise OSError("模拟发布中断")
        return replace(path, target)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", interrupt)
        with pytest.raises(OSError, match="模拟发布中断"):
            export_daily(source, root, START, END)
    assert manifest.read_bytes() == previous
    old = tmp_path / "old.duckdb"
    restore_daily(root, old)
    with duckdb.connect(str(old), read_only=True) as c:
        assert c.execute("SELECT max(amount) FROM daily_bars").fetchone()[0] == 1000
    export_daily(source, root, START, END)
    assert manifest.read_bytes() != previous
    recovered = tmp_path / "recovered.duckdb"
    restore_daily(root, recovered)
    with duckdb.connect(str(recovered), read_only=True) as c:
        assert c.execute("SELECT max(amount) FROM daily_bars").fetchone()[0] == 2345
