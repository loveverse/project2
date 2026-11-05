"""实盘交易 API：下单校验、手续费、T+1、账户重算、设置与底仓导入。"""

from __future__ import annotations

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from qd.api import deps
from qd.api.app import create_app
from qd.config import load_config

BASIC_COLS = ["code", "name", "board", "industry", "list_date", "out_date", "is_st", "source"]
BAR_COLS = [
    "code", "date", "open", "high", "low", "close", "preclose", "volume",
    "amount", "turnover", "pct_chg", "is_st", "trade_status", "source",
]
SNAPSHOT_COLS = [
    "snapshot_id", "trade_date", "source", "confidence", "raw_path",
    "cash", "total_equity", "is_complete", "created_at",
]
POSITION_COLS = [
    "snapshot_id", "code", "name", "shares", "available_shares", "cost_price",
    "buy_date", "stop_price", "current_price", "market_value", "pnl", "theme",
]


def _basic(code: str, name: str, industry: str) -> dict:
    return {
        "code": code, "name": name, "board": "sh", "industry": industry,
        "list_date": "2000-01-01", "out_date": "", "is_st": False, "source": "test",
    }


def _bar(code: str, day: str, preclose: float, close: float) -> dict:
    return {
        "code": code, "date": day, "open": preclose,
        "high": max(preclose, close), "low": min(preclose, close), "close": close,
        "preclose": preclose, "volume": 1e6, "amount": 1e8, "turnover": 1.0,
        "pct_chg": round((close / preclose - 1) * 100, 4) if preclose else 0.0,
        "is_st": False, "trade_status": "normal", "source": "test",
    }


def _seed(db) -> None:
    db.upsert(
        "stock_basic",
        pd.DataFrame([
            _basic("600000", "浦发银行", "银行"),
            _basic("600001", "华夏银行", "银行"),
            _basic("600002", "测试股份", "电子"),
        ]),
        BASIC_COLS,
    )
    db.upsert(
        "daily_bars",
        pd.DataFrame([
            _bar("600000", "2024-12-30", 10.2, 10.5),
            _bar("600000", "2024-12-31", 10.5, 11.0),
            _bar("600001", "2024-12-31", 8.2, 8.5),
            _bar("600002", "2024-12-31", 5.0, 5.2),
        ]),
        BAR_COLS,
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


def _order(client, **kwargs):
    payload = {"code": "600000", "side": "buy", "shares": 1000, "price": 10.0}
    payload.update(kwargs)
    return client.post("/api/trading/orders", json=payload)


def _position(account: dict, code: str) -> dict:
    return next(p for p in account["positions"] if p["code"] == code)


def test_account_default(client):
    body = client.get("/api/trading/account").json()
    assert body["initial_cash"] == 100000.0
    assert body["cash"] == 100000.0
    assert body["market_value"] == 0.0
    assert body["total_equity"] == 100000.0
    assert body["positions"] == []
    assert body["warnings"] == []


def test_buy_success_updates_cash_and_position(client):
    resp = _order(client)
    assert resp.status_code == 200
    body = resp.json()
    trade = body["trade"]
    # 佣金 max(5, 10000*0.00025)=5 + 过户费 0.1，买入无印花税
    assert trade["fee"] == pytest.approx(5.1)
    assert trade["amount"] == 10000.0
    assert trade["side"] == "buy"
    assert trade["shares"] == 1000

    account = body["account"]
    assert account["cash"] == pytest.approx(89994.9)
    assert account["market_value"] == 11000.0
    assert account["total_equity"] == pytest.approx(100994.9)
    assert account["float_pnl"] == pytest.approx(1000.0)
    assert account["today_pnl"] == pytest.approx(994.9)
    position = _position(account, "600000")
    assert position["shares"] == 1000
    assert position["available_shares"] == 0  # 当日买入 T+1
    assert position["avg_cost"] == 10.0
    assert position["last_price"] == 11.0
    assert position["prev_close"] == 10.5
    assert position["market_value"] == 11000.0


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({"shares": 20000, "price": 10.0}, "可用资金不足"),
        ({"shares": 150, "price": 10.0}, "买入股数必须为 100 的整数倍"),
        ({"code": "999999", "shares": 100, "price": 10.0}, "股票不存在"),
        ({"side": "hold", "shares": 100, "price": 10.0}, "方向仅支持 buy/sell"),
        ({"shares": 100, "price": 0.0}, "成交价必须大于 0"),
    ],
)
def test_buy_rejected(client, payload, message):
    resp = _order(client, **payload)
    assert resp.status_code == 400
    assert message in resp.json()["detail"]


def test_sell_rejected_without_position_and_same_day_t1(client):
    resp = _order(client, side="sell", shares=100, price=11.0)
    assert resp.status_code == 400
    assert "未持有该股票" in resp.json()["detail"]

    assert _order(client, shares=100, price=10.0).status_code == 200
    resp = _order(client, side="sell", shares=100, price=11.0)
    assert resp.status_code == 400
    assert "可用股数不足" in resp.json()["detail"]
    assert "可卖 0 股" in resp.json()["detail"]


def test_sell_success_realized_pnl_and_avg_cost_unchanged(client):
    assert _order(client, shares=1000, price=10.0, trade_date="2024-12-30").status_code == 200
    resp = _order(client, side="sell", shares=500, price=12.0)
    assert resp.status_code == 200
    body = resp.json()
    # 佣金 max(5, 6000*0.00025)=5 + 过户费 0.06 + 印花税 3.0
    assert body["trade"]["fee"] == pytest.approx(8.06)
    account = body["account"]
    assert account["realized_pnl"] == pytest.approx(991.94)
    assert account["cash"] == pytest.approx(95986.84)
    position = _position(account, "600000")
    assert position["shares"] == 500
    assert position["avg_cost"] == 10.0
    assert position["available_shares"] == 500
    assert account["float_pnl"] == pytest.approx(500.0)
    assert account["today_pnl"] == pytest.approx(991.94)


def test_avg_cost_across_two_buys(client):
    assert _order(client, shares=1000, price=10.0).status_code == 200
    assert _order(client, shares=1000, price=12.0).status_code == 200
    account = client.get("/api/trading/account").json()
    position = _position(account, "600000")
    assert position["shares"] == 2000
    assert position["avg_cost"] == pytest.approx(11.0)
    assert account["cash"] == pytest.approx(77989.78)
    assert account["float_pnl"] == 0.0
    assert account["market_value"] == 22000.0


def test_delete_trade_recalculates_account(client):
    assert _order(client, shares=1000, price=10.0, trade_date="2024-12-30").status_code == 200
    sell = _order(client, side="sell", shares=500, price=12.0)
    assert sell.status_code == 200
    trade_id = sell.json()["trade"]["trade_id"]

    resp = client.delete(f"/api/trading/trades/{trade_id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["deleted"] is True
    account = body["account"]
    assert account["realized_pnl"] == 0.0
    assert account["cash"] == pytest.approx(89994.9)
    position = _position(account, "600000")
    assert position["shares"] == 1000
    assert position["available_shares"] == 1000

    assert client.delete(f"/api/trading/trades/{trade_id}").status_code == 404


def test_list_trades_filters(client):
    assert _order(client, shares=1000, price=10.0, trade_date="2024-12-30").status_code == 200
    assert _order(client, code="600001", shares=500, price=8.0).status_code == 200
    body = client.get("/api/trading/trades").json()
    assert body["count"] == 2
    assert body["rows"][0]["code"] == "600001"
    filtered = client.get("/api/trading/trades", params={"code": "600000"}).json()
    assert filtered["count"] == 1
    assert filtered["rows"][0]["trade_date"] == "2024-12-30"


def test_update_initial_cash(client):
    resp = client.put("/api/trading/settings", json={"initial_cash": 50000})
    assert resp.status_code == 200
    account = resp.json()
    assert account["initial_cash"] == 50000.0
    assert account["cash"] == 50000.0
    assert account["total_equity"] == 50000.0

    assert client.put("/api/trading/settings", json={"initial_cash": -1}).status_code == 400


def _seed_snapshot(db) -> None:
    db.upsert(
        "portfolio_snapshots",
        pd.DataFrame([{
            "snapshot_id": "ps_20241231_text_test",
            "trade_date": "2024-12-31",
            "source": "text",
            "confidence": 1.0,
            "raw_path": "",
            "cash": 20000.0,
            "total_equity": 50000.0,
            "is_complete": True,
            "created_at": "2024-12-31T15:00:00",
        }]),
        SNAPSHOT_COLS,
    )
    db.upsert(
        "positions",
        pd.DataFrame([
            {
                "snapshot_id": "ps_20241231_text_test", "code": "600000", "name": "浦发银行",
                "shares": 1000, "available_shares": 1000, "cost_price": 10.0,
                "buy_date": "2024-01-02", "stop_price": None, "current_price": 11.0,
                "market_value": 11000.0, "pnl": 1000.0, "theme": "银行",
            },
            {
                "snapshot_id": "ps_20241231_text_test", "code": "600001", "name": "华夏银行",
                "shares": 500, "available_shares": 500, "cost_price": 8.0,
                "buy_date": "2024-01-02", "stop_price": None, "current_price": 8.5,
                "market_value": 4250.0, "pnl": 250.0, "theme": "银行",
            },
        ]),
        POSITION_COLS,
    )


def test_import_snapshot_once(client, tmp_db):
    _seed_snapshot(tmp_db)
    resp = client.post("/api/trading/import-snapshot", json={})
    assert resp.status_code == 200
    body = resp.json()
    assert body["created"] == 2
    assert body["date"] == "2024-12-31"
    account = body["account"]
    assert account["initial_cash"] == 20000.0
    position = _position(account, "600000")
    assert position["shares"] == 1000
    assert position["avg_cost"] == 10.0
    assert position["last_trade_date"] == "2024-12-31"
    trades = client.get("/api/trading/trades").json()
    assert trades["count"] == 2
    assert all(row["note"] == "快照导入" for row in trades["rows"])

    resp = client.post("/api/trading/import-snapshot", json={})
    assert resp.status_code == 409
    assert "已存在" in resp.json()["detail"]


def test_import_snapshot_without_snapshot(client):
    resp = client.post("/api/trading/import-snapshot", json={})
    assert resp.status_code == 400
    assert "暂无持仓快照" in resp.json()["detail"]
