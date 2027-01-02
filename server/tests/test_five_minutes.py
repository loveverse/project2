from __future__ import annotations

import io
from types import SimpleNamespace

import httpx
import pandas as pd
import pytest

from qd.providers import baostock_five as bao
from qd.providers import five_candidates as candidates
from qd.sync import five_sample
from qd.sync.five_audit import SLOTS, reconcile
from qd.sync.five_compare import compare

DATE = "2026-01-05"
CODE = "600000"


def _daily():
    return pd.DataFrame(
        [
            {
                "code": CODE,
                "date": DATE,
                "trade_status": "normal",
                "open": 10,
                "high": 11,
                "low": 9,
                "close": 10,
                "volume": 4800,
                "amount": 48000,
            }
        ]
    )


def _raw():
    return pd.DataFrame(
        [
            [
                DATE,
                "20260105" + slot.replace(":", "") + "00000",
                "sh.600000",
                "10",
                "11",
                "9",
                "10",
                "100",
                "1000",
                "3",
            ]
            for slot in SLOTS
        ],
        columns=bao.FIELDS.split(","),
    )


def test_fixed_pages_interruption_and_full_page_end(monkeypatch):
    from baostock.common import contants

    monkeypatch.setattr(contants, "BAOSTOCK_PER_PAGE_COUNT", 2)
    rows = _raw().values.tolist()
    pages = []
    rs = SimpleNamespace(error_code="0", error_msg="", fields=bao.FIELDS.split(","))

    def load(number, page):
        rs.data, rs.cur_page_num = page, str(number)
        rs.get_row_data = iter(page).__next__
        return bool(page)

    def query(symbol, fields, **options):
        assert symbol == "sh.600000" and fields == bao.FIELDS
        assert options["frequency"] == "5" and options["adjustflag"] == "3"
        load(1, rows[:2])
        return rs

    sdk = SimpleNamespace(query_history_k_data_plus=query)
    rs.next = lambda: False
    with pytest.raises(bao.SourceError, match="第 2 页中断"):
        bao.fetch(sdk, CODE, DATE, DATE)
    rs.next = lambda: load(2, [])
    frame, stats = bao.fetch(sdk, CODE, DATE, DATE, on_page=lambda: pages.append(1))
    assert len(frame) == 2 and stats["pages"] == len(pages) == 2
    rs.next = lambda: load(2, rows[2:3])
    frame, stats = bao.fetch(sdk, CODE, DATE, DATE)
    assert len(frame) == 3 and stats["terminal"] == "end"


@pytest.mark.parametrize(
    "field,value",
    [("adjustflag", "1"), ("code", "sz.000001"), ("time", "20260105093500001"), ("date", "2026-01-06")],
)
def test_invalid_response(field, value):
    with pytest.raises(bao.SourceError):
        bao.normalize(_raw().assign(**{field: value}), CODE, DATE, DATE)


def test_sessions_and_duplicates():
    assert (SLOTS[0], SLOTS[23], SLOTS[24], SLOTS[-1]) == ("09:35", "11:30", "13:05", "15:00")
    bars = bao.normalize(_raw(), CODE, DATE, DATE)
    assert reconcile(bars, _daily()).iloc[0].state == "matched"
    bars.loc[0, "ts"] = pd.Timestamp(DATE + " 12:30")
    bars.loc[1, "ts"] = bars.ts.iloc[2]
    day = reconcile(bars, _daily()).iloc[0]
    assert day.missing == "09:35|09:40" and day.duplicates == 1 and day.unexpected == "12:30"
    assert day.state == "review"


def test_empty_and_suspended():
    bars = bao.normalize(_raw(), CODE, DATE, DATE)
    assert reconcile(bars.iloc[:0], _daily()).iloc[0].missing == "|".join(SLOTS)
    daily = _daily().assign(volume=0)
    assert reconcile(bars.iloc[:0], daily).iloc[0]["flags"] == "daily_zero_volume"
    daily["trade_status"] = "suspended"
    assert reconcile(bars, daily).iloc[0]["flags"] == "suspended_with_data"
    bars[bao.MEASURES] = 0
    day = reconcile(bars, daily).iloc[0]
    assert day.state == "suspended" and day.placeholders == 48


def _minutes():
    times = sorted(candidates.MINUTES | {"0930"})
    data = pd.DataFrame(
        {
            "code": CODE,
            "date": DATE,
            "time": times,
            "open": 10,
            "high": 11,
            "low": 9,
            "close": 10,
            "volume": 100,
            "money": 1000,
        }
    )
    data.loc[0, ["open", "high"]] = [12, 12]
    return data


def test_auction_aggregation_and_missing_minute():
    raw = _minutes()
    bars = candidates.aggregate_minutes(raw)
    assert tuple(bars.ts.dt.strftime("%H:%M")) == SLOTS
    assert bars.iloc[0].open == bars.iloc[0].high == 12
    assert bars.volume.sum() == 24100 and bars.iloc[0].volume == 600
    assert bars.iloc[24].volume == 500
    partial = candidates.aggregate_minutes(raw.drop(index=2))
    assert "missing_minutes" in reconcile(partial, _daily()).iloc[0]["flags"]
    with pytest.raises(ValueError, match="重复"):
        candidates.aggregate_minutes(pd.concat([raw, raw]))


def test_comparison_only_pairs_complete_days_and_never_estimates_amount():
    bars = bao.normalize(_raw(), CODE, DATE, DATE)
    rows = [[ts.strftime("%Y%m%d%H%M"), 10, 10, 11, 9, 1] for ts in bars.ts]
    qq = candidates.quotes("tencent", CODE, rows)
    sina = candidates.quotes(
        "sina",
        CODE,
        [
            {
                "day": str(bars.ts.iloc[0]),
                "open": 10,
                "high": 11,
                "low": 9,
                "close": 10,
                "volume": 100,
                "amount": 1000,
            }
        ],
    )
    result, days = compare(_daily(), {"monthly": bars, "sina": sina, "tencent": qq})
    assert result["sina"]["vs_monthly"]["common_bars"] == 0
    assert result["tencent"]["vs_monthly"]["common_bars"] == 48
    assert result["tencent"]["missing_amount"] == 1
    assert pd.isna(days[days.source == "tencent"].iloc[0].delta_amount)
    assert candidates.quotes("tencent", "688981", rows).volume.iloc[0] == 1


def test_select_range_not_entire_dataset():
    file = io.BytesIO()
    _minutes().to_parquet(file, index=False)
    data = file.getvalue()

    def response(request):
        spec = request.headers["range"].split("=")[1]
        if spec.startswith("-"):
            return httpx.Response(206, content=data)
        start, end = map(int, spec.split("-"))
        return httpx.Response(
            206, content=data[start : end + 1], headers={"Content-Range": f"bytes {spec}/{len(data)}"}
        )

    with httpx.Client(transport=httpx.MockTransport(response)) as client:
        assert len(candidates.month_sample(client, "2026-01", (CODE,))) == 48
    transport = httpx.MockTransport(lambda req: httpx.Response(200))
    with httpx.Client(transport=transport) as client, pytest.raises(ValueError, match="HTTP 200"):
        candidates.month_sample(client, "2026-01", (CODE,))


def test_offline_price_mismatch_preserves_raw(tmp_path, monkeypatch):
    monkeypatch.setattr(five_sample, "daily_sample", lambda *_: _daily().assign(high=12))
    raw = _raw()
    raw.attrs.update(terminal="end", pages=1, seconds=0.1)
    raw.to_parquet(tmp_path / f"{CODE}.parquet")
    result = five_sample.run_sample(tmp_path, tmp_path, [CODE], offline=True)
    assert not result["verified"] and result["samples"][0]["high_low_diff_days"] == 1
    assert pd.read_csv(tmp_path / "stock-days.csv").delta_high.iloc[0] == -1
    assert pd.read_parquet(tmp_path / f"{CODE}.parquet").high.iloc[0] == "11"
