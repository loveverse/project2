"""走势对比与强势选股 API 测试：归一化、去重、缺口、过滤与排序。"""

from __future__ import annotations

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from qd.api import deps
from qd.api.app import create_app
from qd.config import load_config

COMPARE_DATES = ["2024-12-25", "2024-12-26", "2024-12-27", "2024-12-30", "2024-12-31"]
COMPARE_STOCKS = {
    "600519": ("贵州茅台", [100.0, 101.0, 102.0, 103.0, 110.0]),
    "000858": ("五粮液", [50.0, None, None, None, 55.0]),
    "300750": ("宁德时代", [200.0, 202.0, 204.0, 206.0, 210.0]),
    "601398": ("工商银行", [6.0, 6.05, 6.1, 6.15, 6.2]),
    "600036": ("招商银行", [30.0, 30.5, 31.0, 31.5, 32.0]),
    "600030": ("中信证券", [20.0, 20.2, 20.4, 20.6, 21.0]),
}
BASIC_COLS = ["code", "name", "board", "industry", "list_date", "out_date", "is_st", "source"]
FEATURE_COLS = [
    "date", "code", "name", "close", "pct_chg", "amount", "boards",
    "is_zt", "is_broken", "theme", "theme_primary", "is_st",
]


def _feature(code: str, name: str, pct: float, amount: float, boards: int = 0,
             is_zt: bool = False, theme: str = "", is_st: bool = False) -> dict:
    return {
        "date": "2024-12-31", "code": code, "name": name, "close": 10.0,
        "pct_chg": pct, "amount": amount, "boards": boards, "is_zt": is_zt,
        "is_broken": False, "theme": theme, "theme_primary": theme, "is_st": is_st,
    }


def _seed(db) -> None:
    basics = [
        {"code": code, "name": name, "board": "sh", "industry": "测试",
         "list_date": "2000-01-01", "out_date": "", "is_st": False, "source": "test"}
        for code, (name, _) in COMPARE_STOCKS.items()
    ]
    basics += [
        {"code": code, "name": name, "board": "sh", "industry": "测试",
         "list_date": "2000-01-01", "out_date": "", "is_st": False, "source": "test"}
        for code, name in (
            ("600100", "主线龙头"), ("600101", "启动跟随"), ("600102", "轮动股"),
            ("600103", "弱势股"), ("600104", "缩量股"), ("600105", "ST测试"),
            ("600106", "ST名称"), ("600107", "新能源股"), ("600108", "盘中强势"),
        )
    ]
    db.upsert("stock_basic", pd.DataFrame(basics), BASIC_COLS)

    bars = [
        {"code": code, "date": day, "close": close}
        for code, (_, closes) in COMPARE_STOCKS.items()
        for day, close in zip(COMPARE_DATES, closes)
        if close is not None
    ]
    db.upsert("daily_bars", pd.DataFrame(bars), ["code", "date", "close"])

    index_rows = [
        {"code": "sh000001", "date": day, "close": close}
        for day, close in zip(COMPARE_DATES, [3000.0, 3010.0, 3020.0, 3030.0, 3100.0])
    ]
    db.upsert("index_bars", pd.DataFrame(index_rows), ["code", "date", "close"])

    theme_index_rows = [
        {"theme_code": "TH_ROBOT", "date": day, "open": open_, "high": high, "low": low, "close": close}
        for day, (open_, high, low, close) in zip(COMPARE_DATES, [
            (999.0, 1005.0, 996.0, 1000.0),
            (1002.0, 1012.0, 1001.0, 1010.0),
            (1008.0, 1022.0, 1006.0, 1020.0),
            (1021.0, 1032.0, 1019.0, 1030.0),
            (1035.0, 1102.0, 1030.0, 1100.0),
        ])
    ]
    db.upsert(
        "theme_index_daily", pd.DataFrame(theme_index_rows),
        ["theme_code", "date", "open", "high", "low", "close"],
    )

    # 数据源切换导致量级跳变，叠加柱体需按前收接续
    semi_rows = [
        {"theme_code": "TH_SEMI", "date": COMPARE_DATES[0], "open": 995.0, "high": 1010.0,
         "low": 990.0, "close": 1000.0, "source": "eastmoney"},
        {"theme_code": "TH_SEMI", "date": COMPARE_DATES[1], "open": 1004.0, "high": 1020.0,
         "low": 1000.0, "close": 1010.0, "source": "eastmoney"},
        {"theme_code": "TH_SEMI", "date": COMPARE_DATES[2], "open": 49.8, "high": 51.0,
         "low": 49.0, "close": 50.5, "source": "equal_weight"},
        {"theme_code": "TH_SEMI", "date": COMPARE_DATES[3], "open": 50.6, "high": 52.0,
         "low": 50.0, "close": 51.5, "source": "equal_weight"},
        {"theme_code": "TH_SEMI", "date": COMPARE_DATES[4], "open": 51.6, "high": 53.0,
         "low": 51.0, "close": 52.0, "source": "equal_weight"},
    ]
    db.upsert(
        "theme_index_daily", pd.DataFrame(semi_rows),
        ["theme_code", "date", "open", "high", "low", "close", "source"],
    )

    features = [
        _feature("600100", "主线龙头", 9.9, 3.0e8, boards=3, is_zt=True, theme="机器人"),
        _feature("600101", "启动跟随", 6.5, 2.4e8, boards=1, theme="机器人"),
        _feature("600102", "轮动股", 5.0, 1.5e8, theme="半导体"),
        _feature("600103", "弱势股", 2.0, 3.0e8, theme="机器人"),
        _feature("600104", "缩量股", 7.0, 5.0e7, theme="机器人"),
        _feature("600105", "ST测试", 9.9, 3.0e8, boards=2, is_zt=True, theme="机器人", is_st=True),
        _feature("600106", "ST名称", 9.9, 3.0e8, theme="机器人"),
        _feature("600107", "新能源股", 4.0, 1.2e8, theme="新能源"),
    ]
    db.upsert("stock_daily_features", pd.DataFrame(features), FEATURE_COLS)

    mainline = [
        {"date": "2024-12-31", "theme_id": "TH_ROBOT", "theme_name": "机器人", "tier": "主线"},
        {"date": "2024-12-31", "theme_id": "TH_SEMI", "theme_name": "半导体", "tier": "轮动"},
        {"date": "2024-12-31", "theme_id": "TH_NEW", "theme_name": "新能源", "tier": "启动"},
    ]
    db.upsert(
        "theme_mainline_daily", pd.DataFrame(mainline),
        ["date", "theme_id", "theme_name", "tier"],
    )

    roles = [
        {"date": "2024-12-31", "theme_id": "TH_ROBOT", "code": "600100",
         "role": "龙头", "role_rank": 1},
        {"date": "2024-12-31", "theme_id": "TH_ROBOT", "code": "600101",
         "role": "跟风", "role_rank": 2},
    ]
    db.upsert(
        "theme_role_daily", pd.DataFrame(roles),
        ["date", "theme_id", "code", "role", "role_rank"],
    )

    registry = [
        {"theme_code": "TH_ROBOT", "theme_name": "机器人", "source": "test",
         "is_active": True, "member_count": 10, "updated_at": "2024-12-31"},
        {"theme_code": "TH_SEMI", "theme_name": "半导体", "source": "test",
         "is_active": True, "member_count": 10, "updated_at": "2024-12-31"},
    ]
    db.upsert(
        "theme_registry", pd.DataFrame(registry),
        ["theme_code", "theme_name", "source", "is_active", "member_count", "updated_at"],
    )

    quotes = [
        {"date": "2024-12-31", "ts": "2024-12-31 10:00:00", "code": "600100",
         "price": 11.0, "pct_chg": 9.9, "amount": 3.0e8, "is_zt": True,
         "is_broken": False, "is_dt": False, "boards": 3, "theme_code": "TH_ROBOT"},
        {"date": "2024-12-31", "ts": "2024-12-31 10:00:00", "code": "600101",
         "price": 10.6, "pct_chg": 6.5, "amount": 2.4e8, "is_zt": False,
         "is_broken": False, "is_dt": False, "boards": 1, "theme_code": "TH_ROBOT"},
        {"date": "2024-12-31", "ts": "2024-12-31 10:00:00", "code": "600108",
         "price": 9.0, "pct_chg": 1.0, "amount": 5.0e8, "is_zt": False,
         "is_broken": False, "is_dt": False, "boards": 0, "theme_code": "TH_SEMI"},
    ]
    db.upsert(
        "intraday_quotes", pd.DataFrame(quotes),
        ["date", "ts", "code", "price", "pct_chg", "amount", "is_zt", "is_broken",
         "is_dt", "boards", "theme_code"],
    )


@pytest.fixture()
def client(tmp_db, monkeypatch):
    _seed(tmp_db)
    cfg = load_config()
    cfg["app"]["db_path"] = tmp_db.path
    monkeypatch.setattr("qd.api.deps.load_config", lambda: cfg)
    deps.get_config.cache_clear()
    deps._READY.clear()
    try:
        yield TestClient(create_app())
    finally:
        deps.get_config.cache_clear()
        deps._READY.clear()


def _series(body: dict, key: str) -> list[dict]:
    return [item for item in body["series"] if item["key"] == key]


# ------------------------------------------------------------------ 对比
def test_compare_dedupe_and_base_100(client):
    body = client.get(
        "/api/stocks/compare", params={"codes": "600519,600519,600519"}
    ).json()
    assert body["dates"] == COMPARE_DATES
    assert body["base_date"] == COMPARE_DATES[0]
    stocks = _series(body, "stock")
    assert len(stocks) == 1
    stock = stocks[0]
    assert stock["code"] == "600519"
    assert stock["name"] == "贵州茅台"
    assert [point["value"] for point in stock["points"]] == [100.0, 101.0, 102.0, 103.0, 110.0]
    assert stock["last_ret"] == pytest.approx(10.0)


def test_compare_keeps_null_gaps(client):
    body = client.get(
        "/api/stocks/compare", params={"codes": "600519,000858"}
    ).json()
    stock = _series(body, "stock")[1]
    assert stock["code"] == "000858"
    assert [point["value"] for point in stock["points"]] == [100.0, None, None, None, 110.0]
    assert stock["last_ret"] == pytest.approx(10.0)


def test_compare_max_five_stocks(client):
    codes = ",".join(COMPARE_STOCKS)
    body = client.get("/api/stocks/compare", params={"codes": codes}).json()
    assert len(_series(body, "stock")) == 5
    assert len(_series(body, "index")) == 1
    assert body["series"][0]["key"] == "index"
    assert body["series"][0]["name"] == "上证指数"


def test_compare_without_index(client):
    body = client.get(
        "/api/stocks/compare",
        params={"codes": "600519", "include_index": "false"},
    ).json()
    assert _series(body, "index") == []
    assert len(_series(body, "stock")) == 1


def test_compare_theme_series_aligned_to_range(client):
    body = client.get(
        "/api/stocks/compare",
        params={
            "include_index": "false",
            "theme_name": "机器人",
            "start": "2024-12-26",
            "end": "2024-12-31",
        },
    ).json()
    assert body["dates"] == COMPARE_DATES[1:]
    themes = _series(body, "theme")
    assert len(themes) == 1
    assert themes[0]["name"] == "机器人"
    assert themes[0]["points"][0]["value"] == 100.0
    assert themes[0]["last_ret"] == pytest.approx(8.91, abs=0.01)


def test_compare_index_can_switch(client):
    body = client.get(
        "/api/stocks/compare",
        params={"include_index": "true", "index_code": "sz399001"},
    ).json()
    index_series = _series(body, "index")
    assert len(index_series) == 1
    assert index_series[0]["name"] == "深证成指"


def test_compare_points_carry_normalized_ohlc(client):
    """叠加按柱体绘制：每个点需带归一化开高低收。"""
    body = client.get(
        "/api/stocks/compare", params={"include_index": "false", "theme_name": "机器人"}
    ).json()
    points = _series(body, "theme")[0]["points"]
    assert points[0]["value"] == 100.0
    day2 = points[1]
    assert day2["open"] == pytest.approx(100.2)
    assert day2["high"] == pytest.approx(101.2)
    assert day2["low"] == pytest.approx(100.1)
    assert day2["close"] == pytest.approx(101.0)
    assert day2["value"] == pytest.approx(101.0)

    # 仅有收盘价的标的（测试里的个股）开高低收退化为收盘价，仍可画柱。
    stock_body = client.get(
        "/api/stocks/compare", params={"codes": "600519", "include_index": "false"}
    ).json()
    stock_point = _series(stock_body, "stock")[0]["points"][0]
    assert stock_point["open"] == stock_point["high"] == stock_point["low"] == stock_point["close"]
    assert stock_point["close"] == stock_point["value"]

    # 缺口日开高低收全部为 null，前端画空柱。
    gap = _series(
        client.get("/api/stocks/compare", params={"codes": "000858", "include_index": "false"}).json(),
        "stock",
    )[0]["points"][1]
    assert gap["open"] is None and gap["high"] is None and gap["low"] is None and gap["close"] is None


def test_compare_theme_series_stitches_source_scale_break(client):
    """题材指数换源后量级跳变：按前收接续，柱体涨跌保持连续。"""
    body = client.get(
        "/api/stocks/compare", params={"include_index": "false", "theme_name": "半导体"}
    ).json()
    points = _series(body, "theme")[0]["points"]
    assert points[0]["value"] == pytest.approx(100.0)
    assert points[1]["value"] == pytest.approx(101.0)
    assert points[2]["value"] == pytest.approx(101.0, abs=0.01)
    assert points[3]["value"] == pytest.approx(103.0, abs=0.01)
    assert points[4]["value"] == pytest.approx(104.0, abs=0.01)
    assert points[2]["open"] == pytest.approx(99.6, abs=0.01)
    assert points[2]["high"] == pytest.approx(102.0, abs=0.01)
    assert points[2]["low"] == pytest.approx(98.0, abs=0.01)


def test_compare_empty_codes_returns_index(client):
    body = client.get("/api/stocks/compare", params={"codes": ""}).json()
    assert _series(body, "stock") == []
    assert len(_series(body, "index")) == 1
    assert body["dates"] == COMPARE_DATES


def test_compare_ignores_invalid_codes(client):
    body = client.get(
        "/api/stocks/compare", params={"codes": "abc,60051,600519"}
    ).json()
    assert len(_series(body, "stock")) == 1
    assert _series(body, "stock")[0]["code"] == "600519"


# ------------------------------------------------------------------ 选股
def test_picks_intraday_uses_latest_full_tick(client):
    body = client.get(
        "/api/stocks/picks", params={"date": "2024-12-31", "mode": "intraday"}
    ).json()
    assert body["mode"] == "intraday"
    # 盘中 ts 必须保留完整时刻，按 ts 关联才能命中报价行。
    assert body["ts"] == "2024-12-31 10:00:00"
    assert body["available"] is True
    codes = [item["code"] for item in body["items"]]
    assert "600108" not in codes  # 涨幅不足
    top = body["items"][0]
    assert top["code"] == "600100"
    assert top["theme"] == "机器人"
    assert top["theme_tier"] == "主线"


def test_picks_daily_filters(client):
    body = client.get(
        "/api/stocks/picks", params={"date": "2024-12-31", "mode": "daily"}
    ).json()
    assert body["available"] is True
    assert body["mode"] == "daily"
    codes = [item["code"] for item in body["items"]]
    assert "600103" not in codes  # 涨幅不足
    assert "600104" not in codes  # 成交额不足
    assert "600105" not in codes  # is_st
    assert "600106" not in codes  # 名称含 ST
    assert body["criteria"] == {
        "min_pct": 3.0, "min_amount": 1e8, "mainline_only": False, "limit": 20,
    }


def test_picks_daily_ordering_and_reasons(client):
    body = client.get(
        "/api/stocks/picks", params={"date": "2024-12-31", "mode": "daily"}
    ).json()
    scores = [item["score"] for item in body["items"]]
    assert scores == sorted(scores, reverse=True)
    top = body["items"][0]
    assert top["code"] == "600100"
    assert top["theme_tier"] == "主线"
    assert top["role"] == "龙头"
    assert "涨停" in top["reasons"]
    assert "3连板" in top["reasons"]
    assert "主线:机器人" in top["reasons"]


def test_picks_mainline_only(client):
    body = client.get(
        "/api/stocks/picks",
        params={"date": "2024-12-31", "mode": "daily", "mainline_only": "true"},
    ).json()
    codes = {item["code"] for item in body["items"]}
    assert "600100" in codes  # 主线
    assert "600107" in codes  # 启动
    assert "600102" not in codes  # 轮动


def test_picks_no_match_returns_reason(client):
    body = client.get(
        "/api/stocks/picks",
        params={"date": "2024-12-31", "mode": "daily", "min_pct": 50},
    ).json()
    assert body["available"] is False
    assert body["items"] == []
    assert body["reason"] == "当日暂无符合条件的强势股"


def test_picks_invalid_mode(client):
    resp = client.get("/api/stocks/picks", params={"mode": "xx"})
    assert resp.status_code == 400
