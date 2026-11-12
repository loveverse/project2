"""回测分批卖出明细与月度盈亏汇总。"""

from __future__ import annotations

import json

import pytest

from qd.api.routes_backtest import _monthly_pnl, _trade_rows_with_fills
from qd.backtest.book import Book, Position
from qd.backtest.engine import _buy_reason_of
from qd.backtest.report import persist_run
from qd.config import load_config

DATES = ["2024-01-02", "2024-01-03", "2024-01-04"]


def _position(shares: int = 1000) -> Position:
    return Position(
        code="600000", name="测试股", strategy="dragon_capture", stage="启动",
        theme="半导体", shares=shares, orig_shares=shares, buy_date=DATES[0], buy_idx=0,
        cost_price=0.0, buy_cost=0.0, stop_price=9.5, tp1_price=10.6,
        target_price=11.0, max_hold=10, risk_amount=0.0, last_price=10.0,
        setup="绕异动二波", role="龙头", buy_reason="评分 80（核心）；主线题材强度 70",
    )


def test_partial_sells_record_two_fills():
    cfg = load_config()
    book = Book(cash=100000)
    pos = _position(1000)
    assert book.buy(pos, 10.0, cfg)
    assert pos.buy_gross == pytest.approx(10000.0)
    assert pos.buy_fee > 0

    book.sell(pos, 400, 10.5, "爆量减半", DATES[1], 1, cfg)
    assert pos.shares == 600
    assert len(pos.sell_fills) == 1
    assert book.closed == []  # 部分卖出不生成聚合交易

    book.sell(pos, 600, 11.0, "回测结束平仓", DATES[2], 2, cfg)
    assert book.closed
    trade = book.closed[0]
    assert len(trade.fills) == 2

    first, second = trade.fills
    assert [first["batch"], second["batch"]] == [1, 2]
    assert [first["shares"], second["shares"]] == [400, 600]
    assert first["sell_date"] == DATES[1]
    assert second["sell_date"] == DATES[2]
    assert first["sell_price"] == pytest.approx(10.5)
    assert second["sell_price"] == pytest.approx(11.0)
    assert first["hold_days"] == 1
    assert second["hold_days"] == 2

    # 每次卖出的成本按原始股数分摊，合计等于买入总成本
    assert first["cost_basis"] + second["cost_basis"] == pytest.approx(pos.buy_cost)
    assert first["cost_basis"] == pytest.approx(pos.buy_cost * 0.4)

    # 分批 pnl 之和等于聚合口径的盈亏
    aggregate_pnl = trade.ret * pos.buy_cost
    assert first["pnl"] + second["pnl"] == pytest.approx(aggregate_pnl)
    assert first["pnl"] > 0 and second["pnl"] > 0
    assert first["ret"] == pytest.approx(first["pnl"] / first["cost_basis"])

    # 明细自带股票与策略信息
    assert first["code"] == "600000"
    assert first["name"] == "测试股"
    assert first["strategy"] == "dragon_capture"
    assert first["setup"] == "绕异动二波"
    assert first["role"] == "龙头"
    assert first["buy_reason"] == "评分 80（核心）；主线题材强度 70"
    assert second["buy_reason"] == first["buy_reason"]
    assert trade.buy_reason == first["buy_reason"]


def test_monthly_pnl_groups_by_sell_month():
    fills = [
        {"sell_date": "2024-02-05", "pnl": -50.0, "cost_basis": 500.0},
        {"sell_date": "2024-01-10", "pnl": 100.0, "cost_basis": 1000.0},
        {"sell_date": "2024-01-20", "pnl": 0.0, "cost_basis": 200.0},
    ]
    rows = _monthly_pnl(fills)

    assert [r["month"] for r in rows] == ["2024-01", "2024-02"]
    jan, feb = rows
    assert jan["pnl"] == pytest.approx(100.0)
    assert jan["cost_basis"] == pytest.approx(1200.0)
    assert jan["trades"] == 2
    assert jan["wins"] == 1
    assert jan["win_rate"] == pytest.approx(0.5)
    assert jan["return"] == pytest.approx(round(100.0 / 1200.0, 4))
    assert feb["pnl"] == pytest.approx(-50.0)
    assert feb["return"] == pytest.approx(-0.1)
    assert feb["win_rate"] == pytest.approx(0.0)


def test_trade_rows_synthesize_fill_for_legacy_run(tmp_db):
    run_id = "bt_legacy"
    tmp_db.execute(
        "INSERT INTO backtest_trades (run_id, seq, code, name, strategy, stage, buy_date, "
        "sell_date, buy_price, sell_price, shares, ret, hold_days, reason) "
        "VALUES (?, 1, '600000', '测试股', 'dragon_capture', '启动', '2024-01-02', "
        "'2024-01-05', 10.0, 11.0, 1000, 0.1, 3, '测试离场')",
        (run_id,),
    )
    df = tmp_db.query("SELECT * FROM backtest_trades WHERE run_id = ?", (run_id,))
    rows = _trade_rows_with_fills(df)

    assert len(rows) == 1
    fills = rows[0]["fills"]
    assert len(fills) == 1
    fill = fills[0]
    assert fill["batch"] == 1
    assert fill["code"] == "600000"
    assert fill["name"] == "测试股"
    assert fill["shares"] == 1000
    assert fill["cost_basis"] == pytest.approx(10000.0)
    assert fill["pnl"] == pytest.approx(1000.0)
    assert fill["sell_amount"] == pytest.approx(11000.0)
    assert fill["buy_reason"] == ""


def test_buy_reason_includes_score_reasons_and_condition():
    text = _buy_reason_of(
        {
            "score": 78.6,
            "grade": "核心",
            "reasons": ["主线题材强度 72", "分歧日收盘选入"],
            "buy_condition": "T+1 开盘低吸",
        }
    )
    assert text.startswith("评分 79（核心）")
    assert "主线题材强度 72" in text
    assert "分歧日收盘选入" in text
    assert text.endswith("买点：T+1 开盘低吸")


def test_persist_run_writes_fills_json(tmp_db, tmp_path):
    cfg = {"app": {"reports_dir": str(tmp_path / "reports")}}
    result = {
        "run_id": "bt_fills",
        "start": DATES[0],
        "end": DATES[2],
        "capital": 100000,
        "trades": [
            {
                "code": "600000", "name": "测试股", "strategy": "dragon_capture",
                "stage": "启动", "buy_date": DATES[0], "sell_date": DATES[2],
                "buy_price": 10.0, "sell_price": 10.8, "shares": 1000,
                "ret": 0.08, "hold_days": 2, "auction_quality": "proxy",
                "param_version": "default", "risk_amount": 500.0, "reason": "回测结束平仓",
                "buy_reason": "评分 80（核心）；主线题材强度 70",
                "fills": [
                    {"batch": 1, "sell_date": DATES[1], "shares": 400, "pnl": 180.0},
                    {"batch": 2, "sell_date": DATES[2], "shares": 600, "pnl": 300.0},
                ],
            }
        ],
        "equity": None,
    }
    persist_run(tmp_db, cfg, result)

    row = tmp_db.query(
        "SELECT fills_json, buy_reason FROM backtest_trades WHERE run_id = ? AND seq = 1",
        ("bt_fills",),
    ).iloc[0]
    fills = json.loads(row["fills_json"])
    assert [f["batch"] for f in fills] == [1, 2]
    assert [f["shares"] for f in fills] == [400, 600]
    assert row["buy_reason"] == "评分 80（核心）；主线题材强度 70"
