"""固定输入验证候选数据、缺口、断线与已有分区复用。"""

import hashlib
import json

import duckdb
import httpx
import pandas as pd
import pyarrow as pa
import pytest

from qd.providers.five_candidates import MINUTES, REVISION
from qd.providers.five_monthly import download
from qd.store.daily_archive import _encode
from qd.sync.five_backfill import aggregate, run

DAY = "2026-01-05"


def minutes(code, day=DAY):
    times = sorted(MINUTES | {"0930"})
    return pd.DataFrame(
        {
            "code": code,
            "date": pd.Timestamp(day).date(),
            "time": times,
            "open": 10,
            "high": 11,
            "low": 9,
            "close": 10,
            "volume": 100,
            "money": 1000,
        }
    )


def daily(code, day=DAY):
    return {
        "code": code,
        "date": day,
        "source": "test",
        "open": 10,
        "high": 11,
        "low": 9,
        "close": 10,
        "volume": 24100,
        "amount": 241000,
        "trade_status": "normal",
    }


def test_auction_missing_duplicate_and_nontraded(tmp_path):
    a = minutes("600000")
    a.loc[0, ["open", "high", "low", "volume", "money"]] = 0
    a.loc[0, "close"] = 8
    a.loc[240, ["open", "high", "low", "close"]] = 12
    a.loc[240, ["volume", "money"]] = 0
    b = minutes("000001")
    b.loc[1, "time"] = "0932"
    c = minutes("300001")
    raw = tmp_path / "raw.parquet"
    pd.concat([a, b, c[~c.time.between("1301", "1305")]]).to_parquet(raw, index=False)
    ref = tmp_path / "ref.parquet"
    pd.DataFrame(
        [
            dict(daily("600000"), volume=23900, amount=239000, high=12, close=12),
            daily("000001"),
            daily("300001"),
            daily("301698"),
            dict(daily("600717"), trade_status="suspended", volume=0),
        ]
    ).to_parquet(ref, index=False)
    with duckdb.connect() as conn:
        aggregate(conn, raw, [str(ref)])
        days = conn.sql("SELECT * FROM stock_days").df().set_index("code")
        assert days.loc["600000", "state"] == "matched"
        assert days.loc["600000", "empty_auction"]
        assert days.loc["000001", "state"] == "gap" and days.loc["000001", "incomplete"] == "09:35"
        assert days.loc["000001", "duplicates"] == 1
        assert days.loc["300001", "missing_slots"] == "13:05"
        assert days.loc["301698", "slots"] == 0 and days.loc["301698", "state"] == "gap"
        assert days.loc["600717", "state"] == "suspended"
        bars = conn.sql("SELECT * FROM candidate ORDER BY ts").df()
        assert len(bars) == 48 and bars.open.iloc[0] == 10 and bars.high.iloc[-1] == 12
        assert [x.strftime("%H:%M") for x in bars.ts.iloc[[0, 23, 24, 47]]] == [
            "09:35",
            "11:30",
            "13:05",
            "15:00",
        ]


@pytest.mark.parametrize("partial", [False, True])
def test_resume_source_and_ignore_range(tmp_path, partial):
    payload = b"1234567"
    path = tmp_path / "2026-01.part"
    path.write_bytes(payload[:3])

    def respond(req):
        assert req.headers["range"] == "bytes=3-"
        if partial:
            return httpx.Response(206, content=payload[3:], headers={"Content-Range": "bytes 3-6/7"})
        return httpx.Response(200, content=payload)

    counts = {"files": 0, "bytes": 0}
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        item = {"sha256": hashlib.sha256(payload).hexdigest(), "bytes": 7}
        assert download(client, tmp_path, "2026-01", item, counts).read_bytes() == payload
        assert download(client, tmp_path, "2026-01", item, counts) == path
        assert counts["files"] == 1


def test_checkpoints_and_offline_repair(tmp_path, monkeypatch):
    root, out = tmp_path / "daily", tmp_path / "out"
    root.mkdir()
    out.mkdir()
    dates = [DAY, "2026-01-06"]
    daily_files = {
        d: _encode("daily_bars", d, pa.Table.from_pylist([daily("600000", d)]), root) for d in dates
    }
    manifest = {
        "format": "qd-daily",
        "version": 1,
        "audit": {"complete": True, "expected_stock_days": 2},
        "partitions": {"daily_bars": daily_files},
    }
    (root / "manifest.json").write_text(json.dumps(manifest))
    (out / f"{REVISION}.json").write_text(json.dumps({"2026-01": {"sha256": "a" * 64}}))

    def source(client, folder, month, entry, counts):
        path = folder / "fixture"
        pd.concat([minutes("600000", d) for d in dates]).to_parquet(path, index=False)
        return path

    monkeypatch.setattr("qd.sync.five_backfill.download", source)
    result = run(root, out)
    assert result["summary"]["coverage_complete"] and result["summary"]["rows"] == 96
    meta = json.loads((out / "candidate.json").read_text())
    paths = [out / meta["partitions"][d]["candidate"]["path"] for d in dates]
    before = paths[1].stat().st_mtime_ns
    assert run(root, out, offline=True) == result
    paths[0].write_bytes(b"broken")
    with pytest.raises(ValueError, match="校验错误"):
        run(root, out, offline=True)
    assert run(root, out) == result
    assert paths[1].stat().st_mtime_ns == before
    assert len(pd.read_parquet(paths[0])) == 48


def test_review_does_not_replace_prices_or_accept_missing_reference(tmp_path):
    from qd.sync.five_review import review

    ref = tmp_path / "daily.parquet"
    stocks = ["600001", "600002", "600003"]
    pd.DataFrame([daily(code) for code in stocks]).to_parquet(ref, index=False)
    cache = tmp_path / "daily-check"
    cache.mkdir()
    for code in stocks[:2]:
        pd.DataFrame([dict(daily(code), tradestatus="1")]).to_parquet(cache / f"{code}.parquet", index=False)
    raw = tmp_path / "monthly.parquet"
    ticks = pd.concat([minutes(code) for code in stocks], ignore_index=True)
    ticks.loc[ticks.time.eq("1500"), "close"] = 11
    ticks.to_parquet(raw, index=False)
    pd.DataFrame([dict(daily(stocks[0]), close=11, tradestatus="1")]).to_parquet(
        cache / f"{stocks[0]}.parquet", index=False
    )
    with duckdb.connect() as c:
        aggregate(c, raw, [str(ref)])
        c.execute("CREATE VIEW checks AS SELECT * FROM stock_days")
        assert review(c, [str(ref)], tmp_path, offline=True) == {
            "reference_match": 1,
            "missing_reference": 1,
            "unresolved": 1,
        }
        assert c.sql("SELECT count(*) FROM candidate WHERE close=11").fetchall() == [(3,)]
        assert len(pd.read_csv(tmp_path / "unresolved.csv")) == 2
