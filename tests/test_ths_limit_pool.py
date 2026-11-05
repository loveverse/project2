"""同花顺涨停池解析与涨停原因同步测试（不依赖真实网络）。"""

from __future__ import annotations

import json
import urllib.parse

import pandas as pd

from qd.providers import ths_limit_pool
from qd.sync.reason_sync import reason_stats, split_reason_tags, sync_limit_reason


def _payload(rows: list[dict], total: int | None = None, pages: int | None = None) -> dict:
    return {
        "status_code": 0,
        "data": {
            "page": {
                "total": len(rows) if total is None else total,
                "count": 1 if pages is None else pages,
            },
            "info": rows,
        },
    }


def _row(code: str, name: str, **extra) -> dict:
    return {"code": code, "name": name, **extra}


def _reason_frame() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "code": "603137", "name": "恒尚节能", "reason_raw": "机器人+储能",
                "first_seal_time": "14:10:17", "last_seal_time": "14:17:53",
                "seal_amount": 1.2e8, "open_count": 2, "boards": 11,
                "boards_desc": "12天11板", "limit_type": "换手板",
                "seal_success_rate": 0.35, "float_market_cap": 5.2e9, "turnover_rate": 8.5,
                "close": 35.61, "pct_chg": 10.0,
            },
            {
                "code": "600000", "name": "浦发银行", "reason_raw": "",
                "first_seal_time": "09:25:00", "last_seal_time": "09:25:00",
                "seal_amount": 5e7, "open_count": 0, "boards": 1,
                "boards_desc": "首板", "limit_type": "一字板",
                "seal_success_rate": 0.5, "float_market_cap": 1.5e11, "turnover_rate": 1.2,
                "close": 10.0, "pct_chg": 10.0,
            },
        ],
        columns=ths_limit_pool.COLUMNS,
    )


def _sync_cfg() -> dict:
    return {"limit_reason": {"enabled": True, "request_interval": 0.0}}


def test_pool_single_page_maps_fields_and_normalizes_date(monkeypatch):
    urls: list[str] = []
    rows = [
        _row(
            "603137", "恒尚节能", reason_type="机器人+储能",
            first_limit_up_time="1784095817", last_limit_up_time="092500",
            order_amount=1.2e8, open_num=2, high_days="12天11板",
            limit_up_type="换手板", limit_up_suc_rate=0.35,
            currency_value=5.2e9, turnover_rate=8.5,
            close=35.61, pct_chg=10.0,
        ),
        _row(
            "600000", "浦发银行", reason_type="银行、金融",
            first_limit_up_time="09:25:00", last_limit_up_time="92500",
            high_days="首板",
        ),
    ]

    def fake_request(url: str) -> dict:
        urls.append(url)
        return _payload(rows)

    monkeypatch.setattr(ths_limit_pool, "_request_json", fake_request)
    df = ths_limit_pool.pool("2026-07-15")

    assert "date=20260715" in urls[0]
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(urls[0]).query)
    assert query["field"] == [ths_limit_pool._FIELDS]  # 必须带 field 才返回原因/封单等列
    assert list(df["code"]) == ["603137", "600000"]
    assert list(df["reason_raw"]) == ["机器人+储能", "银行、金融"]

    first = df.iloc[0]
    assert first["first_seal_time"] == "14:10:17"  # epoch 秒按东八区转换
    assert first["last_seal_time"] == "09:25:00"    # HHMMSS
    assert first["boards"] == 11
    assert first["boards_desc"] == "12天11板"
    assert first["seal_amount"] == 1.2e8
    assert first["open_count"] == 2
    assert first["limit_type"] == "换手板"
    assert first["seal_success_rate"] == 0.35
    assert first["float_market_cap"] == 5.2e9
    assert first["turnover_rate"] == 8.5

    second = df.iloc[1]
    assert second["first_seal_time"] == "09:25:00"
    assert second["last_seal_time"] == "09:25:00"
    assert second["boards"] == 1


def test_pool_follows_pagination(monkeypatch):
    calls: list[int] = []
    rows = [
        _row("603137", "甲", high_days="12天11板"),
        _row("600000", "乙"),
        _row("000001", "丙"),
    ]

    def fake_fetch(date: str, page: int = 1, limit: int = 200) -> dict:
        calls.append(page)
        if page == 1:
            return _payload(rows[:2], total=3, pages=2)
        if page == 2:
            return _payload(rows[2:], total=3, pages=2)
        return _payload([], total=3, pages=2)

    monkeypatch.setattr(ths_limit_pool, "fetch_page", fake_fetch)
    df = ths_limit_pool.pool("20260715")

    assert calls == [1, 2]
    assert len(df) == 3
    assert list(df["code"]) == ["603137", "600000", "000001"]


def test_pool_empty_result_returns_empty_frame(monkeypatch):
    monkeypatch.setattr(ths_limit_pool, "_request_json", lambda url: _payload([], total=0, pages=0))
    df = ths_limit_pool.pool("2026-07-15")
    assert df.empty
    assert list(df.columns) == ths_limit_pool.COLUMNS


def test_pool_nonzero_status_returns_empty_frame(monkeypatch):
    monkeypatch.setattr(
        ths_limit_pool,
        "_request_json",
        lambda url: {"status_code": 1, "data": {"page": {"total": 0, "count": 0}, "info": []}},
    )
    assert ths_limit_pool.pool("20260715").empty


def test_pool_missing_fields_uses_defaults(monkeypatch):
    monkeypatch.setattr(
        ths_limit_pool,
        "_request_json",
        lambda url: _payload([_row("1", "甲")]),
    )
    df = ths_limit_pool.pool("20260715")

    row = df.iloc[0]
    assert row["code"] == "000001"
    assert row["name"] == "甲"
    assert row["reason_raw"] == ""
    assert row["first_seal_time"] == ""
    assert row["last_seal_time"] == ""
    assert row["seal_amount"] == 0.0
    assert row["open_count"] == 0
    assert row["boards"] == 1  # 无法解析 high_days 时按首板
    assert row["limit_type"] == ""


def test_high_days_parsing_variants(monkeypatch):
    rows = [
        _row("600001", "甲", high_days="12天11板"),
        _row("600002", "乙", high_days="3天2板"),
        _row("600003", "丙", high_days="首板"),
        _row("600004", "丁"),
    ]
    monkeypatch.setattr(ths_limit_pool, "_request_json", lambda url: _payload(rows))
    df = ths_limit_pool.pool("20260715").set_index("code")
    assert df.loc["600001", "boards"] == 11
    assert df.loc["600002", "boards"] == 2
    assert df.loc["600003", "boards"] == 1
    assert df.loc["600004", "boards"] == 1


def test_split_reason_tags():
    assert split_reason_tags("机器人+储能/算力、锂电") == ["机器人", "储能", "算力", "锂电"]
    assert split_reason_tags("机器人+机器人") == ["机器人"]
    assert split_reason_tags("") == []


def test_sync_limit_reason_idempotent(tmp_db, monkeypatch):
    frame = _reason_frame()
    monkeypatch.setattr(ths_limit_pool, "pool", lambda date: frame.copy())

    first = sync_limit_reason(tmp_db, _sync_cfg(), date="2026-07-15")
    second = sync_limit_reason(tmp_db, _sync_cfg(), date="2026-07-15", force=True)

    assert first["written"] == 2
    assert first["missing_reason"] == 1
    assert second["written"] == 2
    assert tmp_db.count("stock_limit_reason") == 2  # 每只股票每日仍只有 1 行

    rows = tmp_db.query(
        "SELECT code, reason_raw, reason_tags, source, confidence, "
        "primary_theme_id, primary_theme_name "
        "FROM stock_limit_reason WHERE date = '2026-07-15' ORDER BY code"
    )
    assert list(rows["code"]) == ["600000", "603137"]
    assert set(rows["source"]) == {"ths"}
    assert set(rows["confidence"]) == {"exact"}
    # exact 行落库后已回填唯一主因；无原因行归入「未归类」
    assert rows["primary_theme_id"].fillna("").ne("").all()
    primary = rows.set_index("code")
    assert primary.loc["603137", "primary_theme_name"] == "机器人"
    assert primary.loc["600000", "primary_theme_name"] == "未归类"
    tags = dict(zip(rows["code"], rows["reason_tags"]))
    assert json.loads(tags["603137"]) == ["机器人", "储能"]
    assert json.loads(tags["600000"]) == []


def test_sync_limit_reason_skips_existing_without_force(tmp_db, monkeypatch):
    calls: list[str] = []

    def fake_pool(date: str) -> pd.DataFrame:
        calls.append(date)
        return _reason_frame()

    monkeypatch.setattr(ths_limit_pool, "pool", fake_pool)
    sync_limit_reason(tmp_db, _sync_cfg(), date="2026-07-15")
    result = sync_limit_reason(tmp_db, _sync_cfg(), date="2026-07-15")

    assert calls == ["2026-07-15"]
    assert result["written"] == 0
    assert tmp_db.count("stock_limit_reason") == 2


def test_sync_limit_reason_provider_failure_does_not_raise(tmp_db, monkeypatch):
    def fake_pool(date: str) -> pd.DataFrame:
        raise RuntimeError("network down")

    monkeypatch.setattr(ths_limit_pool, "pool", fake_pool)
    result = sync_limit_reason(tmp_db, _sync_cfg(), date="2026-07-15")

    assert result["written"] == 0
    assert result["dates"] == []
    assert result["errors"] == [{"date": "2026-07-15", "error": "network down"}]
    assert tmp_db.count("stock_limit_reason") == 0


def test_reason_stats_reports_coverage(tmp_db, monkeypatch):
    monkeypatch.setattr(ths_limit_pool, "pool", lambda date: _reason_frame())
    sync_limit_reason(tmp_db, _sync_cfg(), date="2026-07-15")

    stats = reason_stats(tmp_db, "2026-07-15", "2026-07-15")

    assert len(stats["days"]) == 1
    day = stats["days"][0]
    assert day["date"] == "2026-07-15"
    assert day["total"] == 2
    assert day["with_reason"] == 1
    assert day["missing_reason"] == 1
    assert day["low_confidence"] == 0
    assert day["with_reason_ratio"] == 0.5
    assert day["missing_reason_ratio"] == 0.5
    assert day["first_seal_missing"] == 0
    assert day["first_seal_missing_ratio"] == 0.0
    # 当日无竞价定稿时覆盖率为 0，不报错
    assert day["auction_codes"] == 0
    assert day["auction_coverage_ratio"] == 0.0
    assert stats["summary"]["total"] == 2
    assert stats["summary"]["auction_coverage_ratio"] == 0.0
