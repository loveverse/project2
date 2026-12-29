"""股票搜索 / 资料 / K 线 API 测试：合成 stock_basic、daily_bars 与 adj_factors。"""

from __future__ import annotations

import math
from datetime import date, timedelta

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from qd.api import deps
from qd.api.app import create_app
from qd.config import load_config

ADJ_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS adj_factors (
  code VARCHAR, date VARCHAR, factor DOUBLE, source VARCHAR, quality VARCHAR,
  PRIMARY KEY (code, date)
)
"""

BASIC_COLS = ["code", "name", "board", "industry", "list_date", "out_date", "is_st", "source"]
BAR_COLS = [
    "code", "date", "open", "high", "low", "close", "preclose", "volume",
    "amount", "turnover", "pct_chg", "is_st", "trade_status", "source",
]


def _basic(code: str, name: str, board: str, industry: str, list_date: str = "2001-01-01",
           out_date: str = "", is_st: bool = False) -> dict:
    return {
        "code": code, "name": name, "board": board, "industry": industry,
        "list_date": list_date, "out_date": out_date, "is_st": is_st, "source": "test",
    }


def _bar(code: str, day: str, preclose: float, close: float, amount: float = 1e8,
         is_st: bool = False) -> dict:
    return {
        "code": code, "date": day, "open": preclose,
        "high": max(preclose, close), "low": min(preclose, close), "close": close,
        "preclose": preclose, "volume": 1e6, "amount": amount, "turnover": 1.0,
        "pct_chg": round((close / preclose - 1) * 100, 4) if preclose else 0.0,
        "is_st": is_st, "trade_status": "normal", "source": "test",
    }


def _seed(db) -> None:
    db.execute(ADJ_TABLE_SQL)
    basic = [
        _basic("600519", "贵州茅台", "sh", "白酒", "2001-08-27"),
        _basic("000858", "五粮液", "sz", "白酒", "1998-04-27"),
        _basic("300750", "宁德时代", "cy", "电池", "2018-06-11"),
        _basic("688981", "中芯国际", "kc", "半导体", "2020-07-16"),
        _basic("830799", "艾融软件", "bj", "软件", "2015-12-17"),
        _basic("600001", "退市示例", "sh", "钢铁", "1999-01-01", out_date="2024-05-20"),
        _basic("600002", "ST测试", "sh", "综合", "2000-01-01", is_st=True),
        _basic("600003", "无因子测试", "sh", "电子", "2001-01-01"),
        _basic("600004", "无行情测试", "sh", "电子", "2001-01-01"),
        _basic("600036", "招商银行", "sh", "银行", "2002-04-09"),
        _basic("601398", "工商银行", "sh", "银行", "2006-10-27"),
    ]
    db.upsert("stock_basic", pd.DataFrame(basic), BASIC_COLS)

    bars = [
        _bar("600519", "2023-01-03", 78.0, 80.0, amount=1.0e8),
        _bar("600519", "2024-01-02", 95.0, 100.0, amount=1.2e8),
        _bar("600519", "2024-06-28", 105.0, 110.0, amount=1.5e8),
        _bar("600519", "2024-12-31", 118.0, 120.0, amount=3.0e8),
        _bar("000858", "2024-12-31", 150.0, 152.0, amount=2.0e8),
        _bar("300750", "2024-12-31", 200.0, 205.0, amount=1.5e8),
        _bar("688981", "2024-12-31", 55.0, 56.0, amount=1.0e8),
        _bar("830799", "2024-12-31", 19.0, 20.0, amount=5.0e7),
        _bar("600001", "2024-05-17", 8.0, 8.2, amount=3.0e7),
        _bar("600002", "2024-12-31", 4.8, 5.0, amount=6.0e7, is_st=True),
        _bar("600003", "2024-06-28", 8.5, 9.0, amount=1.0e7),
        _bar("600003", "2024-12-31", 9.5, 10.0, amount=1.0e7),
        _bar("600036", "2024-12-31", 30.0, 31.0, amount=1.0e8),
        _bar("601398", "2024-12-31", 6.0, 6.2, amount=2.0e8),
    ]
    db.upsert("daily_bars", pd.DataFrame(bars), BAR_COLS)

    factors = [
        {"code": "600519", "date": "2023-01-03", "factor": 1.0, "source": "test", "quality": "test"},
        {"code": "600519", "date": "2024-01-02", "factor": 1.2, "source": "test", "quality": "test"},
        {"code": "600519", "date": "2024-06-28", "factor": 1.4, "source": "test", "quality": "test"},
        {"code": "600519", "date": "2024-12-31", "factor": 1.5, "source": "test", "quality": "test"},
    ]
    db.upsert(
        "adj_factors", pd.DataFrame(factors),
        ["code", "date", "factor", "source", "quality"],
    )

    regulation = [{
        "date": "2024-12-31", "code": "600519", "name": "贵州茅台", "board": "sh",
        "dev3": 12.5, "dev10": 105.2, "dev30": 230.0,
        "abn_up_count_10d": 4, "abn_down_count_10d": 0, "abn_direction": "up",
        "reg_state": "重点监控", "is_severe": True, "is_suspended": False,
        "is_watch": True, "is_black_room": True, "trade_forbidden": True,
        "reg_reason": "10日累计偏离", "monitor_start": "2024-12-16",
        "monitor_until": "2024-12-31", "black_room_start": "2024-12-16",
        "black_room_until": "2024-12-31", "anchor_health": "监管观察",
        "next_zt_severe": True, "next_zt_reason": "明日涨停将触发第3次同向异动",
        "evidence_json": "{}",
    }]
    db.upsert(
        "stock_regulation_daily",
        pd.DataFrame(regulation),
        ["date", "code", "name", "board", "dev3", "dev10", "dev30", "abn_up_count_10d",
         "abn_down_count_10d", "abn_direction", "reg_state", "is_severe", "is_suspended",
         "is_watch", "is_black_room", "trade_forbidden", "reg_reason", "monitor_start",
         "monitor_until", "black_room_start", "black_room_until", "anchor_health",
         "next_zt_severe", "next_zt_reason", "evidence_json"],
    )

    identity = [{
        "date": "2024-12-31", "theme_id": "BK1128", "theme_name": "机器人",
        "code": "600519", "name": "贵州茅台",
        "identities": '["总龙", "题材龙", "情绪龙"]', "primary_identity": "总龙",
        "is_early": True, "is_cross": False, "is_anomaly_ok": False,
        "leader_state": "确认", "confidence": "exact", "evidence_json": "{}",
        "reg_state": "重点监控", "is_black_room": True, "black_room_until": "2024-12-31",
        "trade_forbidden": True, "cycle_peak_boards": 6, "cycle_zt_count": 7,
        "cycle_dt_count": 2, "cycle_dt_pre_reg": 0, "is_arbitrage": False,
        "appear_date": "2024-10-16", "appear_phase": "启动期", "is_supplement": False,
        "is_launch_leader": True, "leader_divergence_date": "2024-10-26",
        "anchor_health": "监管观察",
    }]
    db.upsert(
        "stock_identity_daily",
        pd.DataFrame(identity),
        ["date", "theme_id", "theme_name", "code", "name", "identities", "primary_identity",
         "is_early", "is_cross", "is_anomaly_ok", "leader_state", "confidence", "evidence_json",
         "reg_state", "is_black_room", "black_room_until", "trade_forbidden",
         "cycle_peak_boards", "cycle_zt_count", "cycle_dt_count", "cycle_dt_pre_reg",
         "is_arbitrage", "appear_date", "appear_phase", "is_supplement", "is_launch_leader",
         "leader_divergence_date", "anchor_health"],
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


# ------------------------------------------------------------------ 搜索
def test_search_by_code_exact(client):
    body = client.get("/api/stocks/search", params={"q": "600519"}).json()
    assert body["items"][0]["code"] == "600519"
    assert body["items"][0]["match_type"] == "code_exact"
    assert body["items"][0]["name"] == "贵州茅台"
    assert body["items"][0]["board"] == "sh"
    assert body["items"][0]["last_date"] == "2024-12-31"
    assert body["items"][0]["last_close"] == 120.0


def test_search_routed_before_legacy_stock_detail(client):
    # 旧路由 /api/stocks/{code} 不能吞掉 /api/stocks/search
    resp = client.get("/api/stocks/search", params={"q": "600519"})
    assert resp.status_code == 200
    assert "items" in resp.json()
    assert client.get("/api/stocks/600519").status_code == 200


def test_search_by_name_contains(client):
    body = client.get("/api/stocks/search", params={"q": "茅台"}).json()
    assert body["items"][0]["code"] == "600519"
    assert body["items"][0]["match_type"] == "name_contains"


def test_search_name_contains_sorted_by_amount(client):
    body = client.get("/api/stocks/search", params={"q": "银行"}).json()
    assert [item["code"] for item in body["items"]] == ["601398", "600036"]


@pytest.mark.parametrize("query", ["GZMT", "gzmt", "GzMt"])
def test_search_pinyin_initials(client, query):
    body = client.get("/api/stocks/search", params={"q": query}).json()
    assert body["items"][0]["code"] == "600519"
    assert body["items"][0]["match_type"] == "pinyin"


def test_search_delisted_excluded_by_default(client):
    body = client.get("/api/stocks/search", params={"q": "600001"}).json()
    assert body["items"] == []
    body = client.get("/api/stocks/search", params={"q": "退市"}).json()
    assert body["items"] == []


def test_search_include_delisted(client):
    body = client.get(
        "/api/stocks/search", params={"q": "退市", "include_delisted": True}
    ).json()
    item = body["items"][0]
    assert item["code"] == "600001"
    assert item["is_delisted"] is True
    assert item["out_date"] == "2024-05-20"


def test_search_beijing_stock(client):
    body = client.get("/api/stocks/search", params={"q": "830799"}).json()
    assert body["items"][0]["board"] == "bj"


def test_search_st_not_excluded(client):
    body = client.get("/api/stocks/search", params={"q": "600002"}).json()
    assert body["items"][0]["is_st"] is True


def test_search_empty_query_and_limit(client):
    assert client.get("/api/stocks/search", params={"q": ""}).json()["items"] == []
    body = client.get("/api/stocks/search", params={"q": "600", "limit": 2}).json()
    assert len(body["items"]) == 2


# ------------------------------------------------------------------ 资料
def test_profile_basic_fields(client):
    body = client.get("/api/stocks/600519/profile").json()
    assert body["code"] == "600519"
    assert body["name"] == "贵州茅台"
    assert body["bar_count"] == 4
    assert body["first_bar"] == "2023-01-03"
    assert body["last_bar"] == "2024-12-31"
    assert body["last_date"] == "2024-12-31"
    assert body["last_close"] == 120.0
    assert body["latest_pct_chg"] == pytest.approx(1.6949)
    assert body["adj_factor_count"] == 4
    assert body["factor_coverage"] == 1.0
    assert body["adjust_available"] is True
    # 1 年前基准为 2023-01-03 收盘 80，最新 120
    assert body["return_1y"] == pytest.approx(50.0)
    assert body["return_3y"] is None

    regulation = body["regulation"]
    assert isinstance(regulation, dict)
    assert regulation["reg_state"] == "重点监控"
    assert regulation["is_black_room"] is True
    assert regulation["trade_forbidden"] is True
    assert regulation["dev10"] == pytest.approx(105.2)
    assert regulation["monitor_until"] == "2024-12-31"
    assert regulation["next_zt_severe"] is True
    assert "同向异动" in regulation["next_zt_reason"]

    cycle = body["cycle"]
    assert isinstance(cycle, dict)
    assert cycle["theme_name"] == "机器人"
    assert cycle["identities"] == ["总龙", "题材龙", "情绪龙"]
    assert cycle["primary_identity"] == "总龙"
    assert cycle["cycle_peak_boards"] == 6
    assert cycle["cycle_zt_count"] == 7
    assert cycle["appear_phase"] == "启动期"
    assert cycle["is_black_room"] is True


def test_profile_without_factors(client):
    body = client.get("/api/stocks/600003/profile").json()
    assert body["bar_count"] == 2
    assert body["adj_factor_count"] == 0
    assert body["factor_coverage"] == 0.0
    assert body["adjust_available"] is False


def test_profile_delisted_and_empty_bars(client):
    delisted = client.get("/api/stocks/600001/profile").json()
    assert delisted["is_delisted"] is True
    assert delisted["last_bar"] == "2024-05-17"
    empty = client.get("/api/stocks/600004/profile").json()
    assert empty["bar_count"] == 0
    assert empty["last_close"] is None
    assert empty["return_1y"] is None
    assert empty["regulation"] == {}
    assert empty["cycle"] == {}


@pytest.mark.parametrize("code", ["999999", "abc", "60051"])
def test_profile_unknown_code_404(client, code):
    resp = client.get(f"/api/stocks/{code}/profile")
    assert resp.status_code == 404


# ------------------------------------------------------------------ K 线
def test_bars_default_range(client):
    body = client.get("/api/stocks/600519/bars").json()
    assert body["available"] is True
    assert body["end"] == "2024-12-31"
    assert body["start"] == "2023-01-03"
    assert [row["date"] for row in body["rows"]] == [
        "2023-01-03", "2024-01-02", "2024-06-28", "2024-12-31",
    ]
    assert body["factor_missing"] == 0


def test_bars_explicit_start_returns_older_rows(client):
    body = client.get(
        "/api/stocks/600519/bars", params={"start": "2023-01-01", "end": "2024-12-31"}
    ).json()
    assert [row["date"] for row in body["rows"]][0] == "2023-01-03"
    assert len(body["rows"]) == 4


def test_bars_adjust_none(client):
    body = client.get(
        "/api/stocks/600519/bars",
        params={"start": "2023-01-01", "end": "2024-12-31", "adjust": "none"},
    ).json()
    rows = body["rows"]
    assert rows[0]["close"] == 80.0
    assert rows[1]["close"] == 100.0
    assert rows[2]["close"] == 110.0
    assert rows[3]["close"] == 120.0
    assert body["latest_factor"] == 1.5


def test_bars_adjust_hfq(client):
    body = client.get(
        "/api/stocks/600519/bars",
        params={"start": "2023-01-01", "end": "2024-12-31", "adjust": "hfq"},
    ).json()
    rows = body["rows"]
    # hfq = raw * factor
    assert rows[0]["close"] == pytest.approx(80.0)
    assert rows[1]["close"] == pytest.approx(120.0)
    assert rows[2]["close"] == pytest.approx(154.0)
    assert rows[3]["close"] == pytest.approx(180.0)
    assert rows[2]["preclose"] == pytest.approx(147.0)
    assert rows[3]["open"] == pytest.approx(118.0 * 1.5)


def test_bars_adjust_qfq(client):
    body = client.get(
        "/api/stocks/600519/bars",
        params={"start": "2023-01-01", "end": "2024-12-31", "adjust": "qfq"},
    ).json()
    rows = body["rows"]
    # qfq = raw * factor / latest_factor(1.5)
    assert rows[0]["close"] == pytest.approx(80.0 / 1.5)
    assert rows[1]["close"] == pytest.approx(80.0)
    assert rows[2]["close"] == pytest.approx(110.0 * 1.4 / 1.5)
    assert rows[3]["close"] == pytest.approx(120.0)
    assert rows[1]["preclose"] == pytest.approx(95.0 * 1.2 / 1.5)
    # 未复权量额与涨跌幅保持不变
    assert rows[2]["pct_chg"] == pytest.approx(4.7619)
    assert rows[2]["amount"] == 1.5e8


def test_bars_factor_missing_keeps_raw_values(client):
    body = client.get("/api/stocks/600003/bars", params={"adjust": "qfq"}).json()
    assert body["available"] is True
    assert body["latest_factor"] is None
    assert body["factor_missing"] == 2
    assert all(row["factor"] is None for row in body["rows"])
    assert [row["close"] for row in body["rows"]] == [9.0, 10.0]


def test_bars_empty_data_available_false(client):
    body = client.get("/api/stocks/600004/bars").json()
    assert body["available"] is False
    assert body["rows"] == []


@pytest.mark.parametrize("params", [
    {"adjust": "xx"},
    {"start": "2024-13-01"},
    {"start": "2024-12-31", "end": "2024-01-01"},
    {"end": "2025-01-01"},
])
def test_bars_invalid_params(client, params):
    resp = client.get("/api/stocks/600519/bars", params=params)
    assert resp.status_code == 400


def test_bars_unknown_code_404(client):
    assert client.get("/api/stocks/999999/bars").status_code == 404


# ------------------------------------------------------------------ 缠论段
def _synth_history(code: str, count: int = 80) -> list[dict]:
    """独立于 _seed 的震荡上行日线，供 /chan 合成序列测试。"""
    base = date(2024, 1, 1)
    rows: list[dict] = []
    prev = 100.0
    for i in range(count):
        close = 100.0 + 0.6 * i + 6.0 * math.sin(2 * math.pi * i / 16)
        high = max(prev, close) + 0.4
        low = min(prev, close) - 0.4
        rows.append({
            "code": code, "date": (base + timedelta(days=i)).isoformat(),
            "open": prev, "high": high, "low": low, "close": close,
            "preclose": prev, "volume": 1e6, "amount": 1e8, "turnover": 1.0,
            "pct_chg": round((close / prev - 1) * 100, 4) if prev else 0.0,
            "is_st": False, "trade_status": "normal", "source": "test",
        })
        prev = close
    return rows


@pytest.fixture()
def chan_client(tmp_db, monkeypatch):
    """只写入合成个股 600010 的独立 fixture，不影响原有 _seed 数据。"""
    tmp_db.upsert(
        "stock_basic",
        pd.DataFrame([_basic("600010", "缠论合成", "sh", "测试")]),
        BASIC_COLS,
    )
    tmp_db.upsert("daily_bars", pd.DataFrame(_synth_history("600010")), BAR_COLS)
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


def test_chan_short_history_available_empty_segments(client):
    body = client.get(
        "/api/stocks/600519/chan", params={"start": "2023-01-01", "end": "2024-12-31"}
    ).json()
    assert body["code"] == "600519"
    assert body["name"] == "贵州茅台"
    assert body["available"] is True
    assert body["bar_count"] == 4
    assert body["algorithm"] == "chan_simplified"
    assert body["segments"] == []


def test_chan_empty_stock(client):
    body = client.get("/api/stocks/600004/chan").json()
    assert body["available"] is False
    assert body["bar_count"] == 0
    assert body["segments"] == []


@pytest.mark.parametrize("params", [
    {"adjust": "xx"},
    {"start": "2024-13-01"},
    {"start": "2024-12-31", "end": "2024-01-01"},
    {"end": "2025-01-01"},
])
def test_chan_invalid_params(client, params):
    resp = client.get("/api/stocks/600519/chan", params=params)
    assert resp.status_code == 400


def test_chan_unknown_code_404(client):
    assert client.get("/api/stocks/999999/chan").status_code == 404


def test_chan_synthetic_segments(chan_client):
    body = chan_client.get("/api/stocks/600010/chan").json()
    assert body["available"] is True
    assert body["bar_count"] == 80
    segments = body["segments"]
    assert segments, "80 根震荡上行 K 线应识别出段"
    assert segments[0]["label"] == "段一"
    for idx, seg in enumerate(segments, start=1):
        assert seg["index"] == idx
        assert seg["direction"] in ("up", "down")
        for key in ("start_date", "start_price", "end_date", "end_price",
                    "high", "low", "change_pct", "strokes", "bars", "is_open"):
            assert key in seg
        assert body["start"] <= seg["start_date"] <= seg["end_date"] <= body["end"]
        assert seg["high"] >= seg["low"]
        if idx > 1:
            assert seg["direction"] != segments[idx - 2]["direction"]


def test_chan_without_factors_uses_raw_prices(chan_client):
    body = chan_client.get("/api/stocks/600010/chan", params={"adjust": "qfq"}).json()
    assert body["adjust"] == "qfq"
    assert body["available"] is True
    assert body["segments"]


def test_chan_v2_full_fields(chan_client):
    body = chan_client.get("/api/stocks/600010/chan").json()
    assert body["version"] == "v2"
    assert body["algorithm"] == "chan_simplified"
    for key in ("fractals", "strokes", "segments", "zhongshu", "divergences", "signals"):
        assert isinstance(body[key], list), key
    assert isinstance(body["trend"], dict)
    assert isinstance(body["summary"], dict)
    assert body["summary"]["bias"] in {"opportunity", "risk", "neutral"}
    assert body["segments"], "80 根震荡上行 K 线应识别出段"


def test_chan_calc_window_fixed_from_2023(client):
    # 显式传 start 仅校验格式，计算窗口仍固定从 2023-01-03 开始
    body = client.get(
        "/api/stocks/600519/chan", params={"start": "2024-06-01", "end": "2024-12-31"}
    ).json()
    assert body["start"] == "2023-01-03"
    assert body["bar_count"] == 4
    assert body["segments"] == []


def test_bars_and_chan_default_start_after_2023(chan_client):
    # 首根 K 线晚于 2023-01-03 的股票，默认起点取首根 K 线
    bars = chan_client.get("/api/stocks/600010/bars").json()
    assert bars["start"] == "2024-01-01"
    assert bars["rows"][0]["date"] == "2024-01-01"

    chan = chan_client.get("/api/stocks/600010/chan").json()
    assert chan["start"] == "2024-01-01"
    assert chan["bar_count"] == 80


def test_chan_empty_stock_v2_fields(client):
    body = client.get("/api/stocks/600004/chan").json()
    assert body["available"] is False
    assert body["bar_count"] == 0
    for key in ("fractals", "strokes", "zhongshu", "divergences", "signals"):
        assert body[key] == [], key
    assert body["summary"] is None
    assert body["version"] == "v2"



# ------------------------------------------------------------- 拼音覆盖 20+
COMMON_STOCKS = [
    ("600519", "贵州茅台", "gzmt"),
    ("000858", "五粮液", "wly"),
    ("601318", "中国平安", "zgpa"),
    ("600036", "招商银行", "zsyh"),
    ("000333", "美的集团", "mdjt"),
    ("600276", "恒瑞医药", "hryy"),
    ("002594", "比亚迪", "byd"),
    ("600030", "中信证券", "zxzq"),
    ("601012", "隆基绿能", "ljln"),
    ("600900", "长江电力", "cjdl"),
    ("000651", "格力电器", "gldq"),
    ("601888", "中国中免", "zgzm"),
    ("603259", "药明康德", "ymkd"),
    ("002415", "海康威视", "hkws"),
    ("600887", "伊利股份", "ylgf"),
    ("601899", "紫金矿业", "zjky"),
    ("600028", "中国石化", "zgsh"),
    ("601398", "工商银行", "gsyh"),
    ("000001", "平安银行", "payh"),
    ("300750", "宁德时代", "ndsd"),
    ("688981", "中芯国际", "zxgj"),
    ("002475", "立讯精密", "lxjm"),
    ("600585", "海螺水泥", "hlsn"),
]


@pytest.fixture()
def pinyin_client(tmp_db, monkeypatch):
    rows = [
        _basic(code, name, "sh" if code.startswith("6") else "sz", "测试") 
        for code, name, _ in COMMON_STOCKS
    ]
    tmp_db.upsert("stock_basic", pd.DataFrame(rows), BASIC_COLS)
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


@pytest.mark.parametrize("code,name,initials", COMMON_STOCKS)
def test_pinyin_initials_common_stocks(pinyin_client, code, name, initials):
    body = pinyin_client.get("/api/stocks/search", params={"q": initials.upper()}).json()
    assert body["items"], (name, initials)
    assert body["items"][0]["code"] == code
    assert body["items"][0]["match_type"] == "pinyin"


# ------------------------------------------------------------- 偏离值 / T+1
INDEX_COLS = ["code", "date", "open", "high", "low", "close", "preclose", "amount", "pct_chg"]


def _deviation_days(count: int = 40) -> list[str]:
    start = date(2026, 9, 1)
    return [(start + timedelta(days=index)).isoformat() for index in range(count)]


def _dense_stock_bars(
    code: str, days: list[str], close0: float = 100.0, step: float = 0.5
) -> list[dict]:
    rows: list[dict] = []
    prev: float | None = None
    for index, day in enumerate(days):
        close = close0 + step * index
        rows.append(_bar(code, day, prev if prev is not None else close, close))
        prev = close
    return rows


def _flat_index_rows(code: str, days: list[str], close: float = 3000.0) -> list[dict]:
    return [
        {
            "code": code, "date": day, "open": close, "high": close, "low": close,
            "close": close, "preclose": close, "amount": 1e9, "pct_chg": 0.0,
        }
        for day in days
    ]


def test_deviation_normal(client, tmp_db):
    days = _deviation_days()
    tmp_db.upsert("daily_bars", pd.DataFrame(_dense_stock_bars("600519", days)), BAR_COLS)
    tmp_db.upsert(
        "index_bars", pd.DataFrame(_flat_index_rows("sh000002", days)), INDEX_COLS
    )

    body = client.get("/api/stocks/600519/deviation", params={"next_pct": 10}).json()
    assert body["code"] == "600519"
    assert body["supported"] is True
    assert body["benchmark"]["code"] == "sh000002"
    assert body["benchmark"]["available"] is True
    assert body["benchmark"]["close"] == pytest.approx(3000.0)
    assert body["series"]
    assert body["latest"]["date"] == days[-1]
    assert body["latest"]["dev10"] is not None
    assert body["simulation"]["dev10"] is not None
    assert body["thresholds"]["dev3"] == 20.0
    assert body["thresholds"]["limit_pct"] == 10.0


def test_deviation_benchmark_missing(client):
    # client 预置了 600519 稀疏日线，但没有写入 sh000002 基准指数
    body = client.get("/api/stocks/600519/deviation").json()
    assert body["benchmark"]["available"] is False
    assert body["latest"] is None
    assert body["series"] == []
    assert body["simulation"] is None
    assert "基准指数数据缺失" in body["reason"]


def test_deviation_beijing_unsupported(client):
    body = client.get("/api/stocks/830799/deviation").json()
    assert body["supported"] is False
    assert body["benchmark"]["available"] is False
    assert body["latest"] is None
    assert body["simulation"] is None
    assert "北交所" in body["reason"]
