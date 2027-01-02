"""不联网验证历史分钟读取、终端回退和策略时点隔离。"""

import datetime as dt
import hashlib
import json
from types import SimpleNamespace

import pandas as pd
import pyarrow as pa
import pytest

from qd.backtest.data import MarketData, input_coverage
from qd.store.daily_archive import _encode
from qd.store.five_archive import ArchiveError, FiveArchive, archive_status
from qd.sync import minute_cache
from qd.sync.five_audit import SLOTS

FIRST = "2024-01-02"
SECOND = "2024-01-03"


def _fixture(root, future=20.0):
    root.mkdir(exist_ok=True)
    parts = {}
    for day in (FIRST, SECOND):
        rows = []
        for code in ("000001", "600000"):
            for i, slot in enumerate(SLOTS):
                px = 10.0 if slot <= "10:00" else future
                rows.append(
                    {
                        "code": code,
                        "date": day,
                        "ts": pd.Timestamp(f"{day} {slot}"),
                        "open": px,
                        "high": px + 1,
                        "low": px - 1,
                        "close": px,
                        "volume": 0 if not i else 100,
                        "amount": 0 if not i else px * 100,
                    }
                )
        part = _encode("candidate", day, pa.Table.from_pylist(rows), root)
        parts[day] = {"candidate": part}
    meta = {
        "version": 1,
        "days": 2,
        "frequency": 5,
        "timezone": "Asia/Shanghai",
        "partitions": parts,
        "summary": {"rows": 192, "codes": 2, "coverage_complete": True},
    }
    candidate = json.dumps(meta).encode()
    (root / "candidate.json").write_bytes(candidate)
    blocked = f"date,code\n{SECOND},600000\n".encode()
    (root / "unresolved.csv").write_bytes(blocked)
    (root / "cross-check.json").write_text(
        json.dumps(
            {
                "candidate_sha256": hashlib.sha256(candidate).hexdigest(),
                "unresolved_sha256": hashlib.sha256(blocked).hexdigest(),
                "exceptions": {"unresolved": 1},
            }
        )
    )
    return root


@pytest.fixture
def archive(tmp_path, monkeypatch):
    path = _fixture(tmp_path / "archive")
    monkeypatch.setenv("QD_FIVE_ROOT", str(path))
    monkeypatch.setattr(minute_cache, "now_cn", lambda: dt.datetime(2024, 1, 4, 11))
    return path


def test_snapshot_and_decision_time(archive):
    reader = FiveArchive(archive)
    before = reader.read(FIRST, "10:02")
    assert len(before) == 12 and before.ts.max() == pd.Timestamp(FIRST + " 10:00")
    assert len(reader.read(FIRST, "10:05", "600000")) == 7
    assert not reader.read(FIRST, "09:35", "000001").iloc[0].has_volume
    assert reader.read(FIRST, "09:34:59").empty
    assert reader.read(SECOND, "15:00", "600000").empty
    assert len(reader.read(SECOND, "15:00")) == 48
    with pytest.raises(ArchiveError, match="未覆盖"):
        reader.read("2024-01-04", "10:02")
    _fixture(archive, future=30.0)
    pd.testing.assert_frame_equal(before, FiveArchive(archive).read(FIRST, "10:02"))


def _no_network(*args):
    pytest.fail("历史行情不应触发在线查询")


@pytest.mark.parametrize(("period", "size"), [(5, 48), (15, 16), (30, 8), (60, 4)])
def test_chart_uses_history_without_writing_cache(tmp_db, archive, monkeypatch, period, size):
    monkeypatch.setattr(minute_cache, "_fetch", _no_network)
    result = minute_cache.load_minutes(tmp_db, "000001", SECOND, period, 2)
    assert result["available"] and result["source"] == "five_archive"
    rows = result["rows"]
    assert len(rows) == 2 * size
    assert rows[size // 2 - 1]["ts"].endswith("11:30:00")
    assert rows[size // 2]["ts"][11:13] in ("13", "14")
    assert rows[-1]["ts"] == SECOND + " 15:00:00"
    assert sum(r["volume"] for r in rows) == 9400
    assert rows[size - 1]["avg_price"] == rows[-1]["avg_price"]
    assert tmp_db.count("stock_minute_bars") == 0


def test_excluded_stock_cannot_be_restored_by_stale_cache(tmp_db, archive, monkeypatch):
    monkeypatch.setattr(minute_cache, "_fetch", _no_network)
    tmp_db.execute(
        "INSERT INTO stock_minute_bars (code,ts,period,close) VALUES ('600000',?,5,11)",
        (SECOND + " 09:35:00",),
    )
    result = minute_cache.load_minutes(tmp_db, "600000", SECOND, 5, 1)
    assert result["excluded_dates"] == [SECOND] and not result["available"]
    assert archive_status()["usable_rows"] == 144
    (archive / "unresolved.csv").write_text("date,code\n")
    assert not archive_status()["available"]
    with pytest.raises(ArchiveError, match="校验"):
        FiveArchive(archive).read(FIRST, "10:02")
    assert not minute_cache.load_minutes(tmp_db, "600000", SECOND, 5, 1)["available"]


def test_live_merges_only_new_dates_and_preserves_one_minute(tmp_db, archive, monkeypatch):
    monkeypatch.setattr(minute_cache, "market_status", lambda db: "交易中")

    def fetch(code, start, end, period):
        return pd.DataFrame({"ts": [SECOND + " 09:35:00", "2024-01-04 09:35:00"], "close": [999.0, 12.0]})

    provider = SimpleNamespace(minute_bars=fetch)
    result = minute_cache.load_minutes(tmp_db, "600000", "2024-01-04", 5, 3, provider)
    assert len(result["rows"]) == 49 and result["source"] == "five_mixed"
    assert result["excluded_dates"] == [SECOND] and result["rows"][-1]["close"] == 12
    assert minute_cache.load_minutes(tmp_db, "600000", SECOND, 1, 1, provider)["source"] == "akshare"


def test_context_is_scoped_to_its_date(tmp_db, archive):
    tmp_db.execute("INSERT INTO trade_calendar(date) VALUES (?)", (FIRST,))
    tmp_db.execute("INSERT INTO daily_bars(date,code,close) VALUES (?,'000001',10)", (FIRST,))
    status = input_coverage(tmp_db, FIRST, FIRST)
    assert status["daily_bars"]["days"] == 1 and status["market_daily"]["missing_days"] == 1
    with pytest.raises(ValueError, match="market_daily.*stock_daily_features"):
        MarketData.load(tmp_db, FIRST, FIRST)
    tmp_db.execute("INSERT INTO market_daily(date,stage) VALUES (?,'启动')", (FIRST,))
    with pytest.raises(ValueError, match="stock_daily_features"):
        MarketData.load(tmp_db, FIRST, FIRST)
    tmp_db.execute("INSERT INTO stock_daily_features(date,code,close) VALUES (?,'000001',10)", (FIRST,))
    md = MarketData.load(tmp_db, FIRST, FIRST)
    ctx = md.context(FIRST, {})
    bars = ctx.five_minutes("10:02", "sh600000")
    assert len(bars) == 6 and set(bars.date) == {FIRST}
    assert len(ctx.five_minutes("15:00")) == 96
    assert tmp_db.count("stock_minute_bars") == 0
    with pytest.raises(ValueError, match="交易日历"):
        md.five_minutes(SECOND, "15:00")


def test_digest_guard_and_optional_archive(tmp_db, archive, monkeypatch):
    part = next((archive / "candidate").glob(f"{FIRST}-*.parquet"))
    content = bytearray(part.read_bytes())
    content[12] ^= 1
    part.write_bytes(content)
    with pytest.raises(ArchiveError, match="校验"):
        FiveArchive(archive).read(FIRST, "10:02")
    assert not archive_status({"app": {"five_root": False}})["available"]
    monkeypatch.setenv("QD_FIVE_ROOT", str(archive / "absent"))
    provider = SimpleNamespace(
        minute_bars=lambda *_: pd.DataFrame(
            {
                "ts": [FIRST + " 09:35:00"],
                "close": [10.0],
            }
        )
    )
    result = minute_cache.load_minutes(tmp_db, "000001", FIRST, 5, 1, provider)
    assert result["source"] == "akshare" and result["available"]


def test_coverage_api_reports_dates_and_exclusions(tmp_db, archive, monkeypatch):
    from qd.api import routes_backtest

    monkeypatch.setattr(routes_backtest, "get_database", lambda: tmp_db)
    monkeypatch.setattr(routes_backtest, "get_config", lambda: {"app": {"five_root": archive}})
    tmp_db.execute("INSERT INTO trade_calendar(date) VALUES (?),(?)", (FIRST, SECOND))
    tmp_db.execute("INSERT INTO stock_daily_features(date,code,close) VALUES (?,'000001',10)", (SECOND,))
    result = routes_backtest.data_status(dt.date.fromisoformat(FIRST), dt.date.fromisoformat(SECOND))
    assert result["inputs"]["stock_daily_features"]["first"] == SECOND
    assert result["inputs"]["stock_daily_features"]["first_missing"] == FIRST
    assert result["five_minutes"]["excluded_stock_days"] == 1
    assert result["inputs"]["auction_daily"]["missing_days"] == 2


@pytest.mark.parametrize("period", [5, 15, 30, 60])
def test_minute_pages_advance_past_excluded_dates(tmp_db, archive, monkeypatch, period):
    monkeypatch.setattr(minute_cache, "_fetch", _no_network)
    recent = minute_cache.load_minutes(tmp_db, "600000", SECOND, period, 1)
    assert recent["rows"] == [] and recent["older_date"] == FIRST
    older = minute_cache.load_minutes(tmp_db, "600000", recent["older_date"], period, 64)
    assert older["older_date"] is None
    assert len(older["rows"]) == 240 // period
    assert {r["ts"][:10] for r in older["rows"]} == {FIRST}


def test_minute_pages_join_without_duplicates(tmp_db, archive, monkeypatch):
    monkeypatch.setattr(minute_cache, "_fetch", _no_network)
    recent = minute_cache.load_minutes(tmp_db, "000001", SECOND, 5, 1)
    older = minute_cache.load_minutes(tmp_db, "000001", recent["older_date"], 5, 64)
    combined = older["rows"] + recent["rows"]
    assert len({r["ts"] for r in combined}) == 96
    assert combined == minute_cache.load_minutes(tmp_db, "000001", SECOND, 5, 64)["rows"]


def test_single_stock_cache_does_not_filter_subsequent_reads(archive):
    reader = FiveArchive(archive)
    assert len(reader.read(FIRST, "15:00", "000001")) == 48
    assert set(reader.read(FIRST, "15:00", "600000").code) == {"600000"}
    assert len(reader.read(FIRST, "15:00")) == 96
