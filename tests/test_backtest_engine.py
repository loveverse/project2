"""回测引擎：T 收盘计划 → T+1 成交、T+1 卖出、涨跌停约束与净值曲线。"""

from __future__ import annotations

import pandas as pd
import pytest

from qd.backtest import engine
from qd.backtest.book import Book, Position
from qd.backtest.broker import can_buy, limit_prices_of
from qd.backtest.data import MarketData
from qd.backtest.metrics import _setup_split
from qd.config import load_config
from qd.predict import daily_selection

DATES = ["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05", "2024-01-08"]

FEATURE_COLS = [
    "date", "code", "name", "close", "open", "high", "low", "preclose", "pct_chg",
    "amount", "turnover", "boards", "is_zt", "is_dt", "is_broken", "is_one_word",
    "theme", "industry", "is_st",
]

MARKET_COLS = ["date", "zt_count", "dt_count", "max_board", "heat", "stage", "raw_stage"]


def _seed(
    db,
    closes: list[float],
    opens: list[float] | None = None,
    stage: str = "启动",
    amounts: list[float] | None = None,
    turnovers: list[float] | None = None,
) -> None:
    opens = opens or list(closes)
    db.upsert("trade_calendar", pd.DataFrame({"date": DATES}), ["date"])
    bars = []
    for i, date in enumerate(DATES):
        preclose = closes[i - 1] if i > 0 else closes[0]
        bars.append(
            {
                "date": date, "code": "600000", "name": "测试股",
                "close": closes[i], "open": opens[i],
                "high": max(opens[i], closes[i]) + 0.2,
                "low": min(opens[i], closes[i]) - 0.2,
                "preclose": preclose,
                "pct_chg": round((closes[i] / preclose - 1) * 100, 4),
                "amount": amounts[i] if amounts else 1e8,
                "turnover": turnovers[i] if turnovers else 1.0, "boards": 0,
                "is_zt": False, "is_dt": False, "is_broken": False, "is_one_word": False,
                "theme": "半导体", "industry": "半导体", "is_st": False,
            }
        )
    db.upsert("stock_daily_features", pd.DataFrame(bars), FEATURE_COLS)
    market = pd.DataFrame(
        [{"date": d, "zt_count": 10, "dt_count": 0, "max_board": 3, "heat": 50.0, "stage": stage, "raw_stage": stage}
         for d in DATES]
    )
    db.upsert("market_daily", market, MARKET_COLS)


def _candidate(date_stage: str = "启动") -> dict:
    return {
        "code": "600000", "name": "测试股", "strategy": "dragon_capture",
        "score": 80.0, "grade": "核心", "stage": date_stage, "theme": "半导体",
        "anchor_relation": "none", "buy_condition": "", "ref_price": 10.0,
        "stop_price": 9.5, "target_price": 10.8, "max_hold": 5,
        "priority": 1, "reasons": [], "risks": [], "position_hint": 0.2, "meta": {},
        "entry_mode": "open",
    }


def _run(db, monkeypatch, first_only: bool = True, **kw):
    cand = _candidate()
    calls = {"n": 0}

    def fake_collect(ctx, cfg=None):
        calls["n"] += 1
        if first_only and calls["n"] > 1:
            return []
        from qd.strategies.base import Candidate

        return [Candidate(**cand)]

    monkeypatch.setattr(daily_selection, "collect", fake_collect)
    return engine.run_backtest(db, load_config(), start=DATES[0], end=DATES[-1], write=False, **kw)


def test_plan_then_buy_next_open_and_t1_hold(tmp_db, monkeypatch):
    _seed(tmp_db, closes=[10.0] * 5)
    result = _run(tmp_db, monkeypatch)

    assert len(result["trades"]) == 1
    trade = result["trades"][0]
    assert trade["buy_date"] == DATES[1]          # T 日收盘出计划，T+1 开盘买入
    assert trade["sell_date"] == DATES[-1]        # 期末平仓
    assert trade["buy_date"] != trade["sell_date"]
    assert trade["buy_price"] == pytest.approx(10.0 * (1 + 0.001), abs=1e-6)
    assert trade["shares"] % 100 == 0

    equity = result["equity"]
    assert len(equity) == len(DATES)
    assert equity["equity"].iloc[0] > 0
    assert result["metrics"]["days"] == len(DATES)


def test_limit_up_open_cannot_buy(tmp_db, monkeypatch):
    # D1 一字涨停开盘：preclose=10，open=11，无法成交
    _seed(tmp_db, closes=[10.0] * 5, opens=[10.0, 11.0, 11.0, 10.0, 10.0])
    result = _run(tmp_db, monkeypatch)

    bar = tmp_db.query("SELECT * FROM stock_daily_features WHERE date = ? AND code = '600000'", (DATES[1],)).iloc[0].to_dict()
    assert can_buy(bar) is False
    assert limit_prices_of(bar)[0] == pytest.approx(11.0)

    assert result["trades"] == []
    assert result["equity"]["equity"].iloc[-1] == pytest.approx(100000.0, abs=0.01)


def test_stop_exit_never_same_day(tmp_db, monkeypatch):
    # D1 开盘 10 买入后收盘 9.4；D2 低开 9.3 触发跳空止损
    _seed(tmp_db, closes=[10.0, 9.4, 9.3, 9.2, 9.1], opens=[10.0, 10.0, 9.3, 9.2, 9.1])
    result = _run(tmp_db, monkeypatch)

    assert len(result["trades"]) == 1
    trade = result["trades"][0]
    assert trade["buy_date"] == DATES[1]
    assert trade["sell_date"] == DATES[2]        # 买入当日绝不卖出（T+1）
    assert trade["hold_days"] == 1
    assert "止损" in trade["reason"]
    assert trade["ret"] < 0
    assert all(t["buy_date"] != t["sell_date"] for t in result["trades"])


def test_forbidden_stage_blocks_new_positions(tmp_db, monkeypatch):
    _seed(tmp_db, closes=[10.0] * 5, stage="退潮")
    result = _run(tmp_db, monkeypatch)

    assert result["trades"] == []
    assert result["equity"]["equity"].iloc[-1] == pytest.approx(100000.0, abs=0.01)


def test_regulated_candidate_skipped_on_buy_date(tmp_db, monkeypatch):
    _seed(tmp_db, closes=[10.0] * 5)
    tmp_db.upsert(
        "stock_regulation_daily",
        pd.DataFrame(
            [{"date": DATES[1], "code": "600000", "reg_state": "重点监控",
              "is_black_room": True, "trade_forbidden": True}]
        ),
        ["date", "code", "reg_state", "is_black_room", "trade_forbidden"],
    )

    result = _run(tmp_db, monkeypatch)

    # 买入日处于监管期：候选被跳过，不产生持仓/成交
    assert result["trades"] == []
    assert result["metrics"]["regulated_buy_count"] == 0
    assert result["equity"]["equity"].iloc[-1] == pytest.approx(100000.0, abs=0.01)


def test_closed_trade_carries_identity_columns():
    cfg = load_config()
    book = Book(cash=100000)
    pos = Position(
        code="600000", name="测试股", strategy="second_wave", stage="启动",
        theme="半导体", shares=1000, orig_shares=1000, buy_date=DATES[0], buy_idx=0,
        cost_price=10.0, buy_cost=10000.0, stop_price=9.5, tp1_price=10.6,
        target_price=11.0, max_hold=10, risk_amount=0.0, last_price=10.0,
        setup="绕异动二波", identities='["总龙", "绕异动"]',
        dragon_state="确认", exit_hint="题材已终结，反抽即离场",
    )
    assert book.buy(pos, 10.0, cfg)
    book.sell(pos, pos.shares, 10.5, "测试离场", DATES[1], 1, cfg)

    trade = book.closed[0]
    assert trade.setup == "绕异动二波"
    assert trade.identities == '["总龙", "绕异动"]'
    assert trade.dragon_state == "确认"
    assert trade.exit_hint == "题材已终结，反抽即离场"


def test_run_exits_staged_reduction(tmp_db):
    cfg = load_config()
    # 本用例验证「爆量减半 → 断板再减半」的分批路径；清仓路径见 test_risk
    cfg["risk"]["exits"]["volume_climax_clear"] = False
    _seed(
        tmp_db,
        closes=[10.0, 10.0, 10.2, 10.3, 10.0],
        amounts=[1e8, 1e8, 3e8, 1e8, 1e8],
        turnovers=[1.0, 1.0, 22.0, 1.0, 1.0],
    )
    md = MarketData.load(tmp_db, DATES[0], DATES[-1], cfg=cfg)
    book = Book(cash=100000)
    pos = Position(
        code="600000", name="测试股", strategy="dragon_capture", stage="启动",
        theme="半导体", shares=1000, orig_shares=1000, buy_date=DATES[0], buy_idx=0,
        cost_price=10.0, buy_cost=10000.0, stop_price=9.5, tp1_price=10.6,
        target_price=11.0, max_hold=10, risk_amount=0.0, last_price=10.0,
    )
    assert book.buy(pos, 10.0, cfg)

    engine._run_exits(book, md, md.bars_by_date[DATES[2]], DATES[2], 2, cfg)
    assert pos.shares == 500
    assert pos.volume_half_done is True
    assert pos.stop_price == pytest.approx(10.0)  # 止损上移至爆量日最低价

    engine._run_exits(book, md, md.bars_by_date[DATES[3]], DATES[3], 3, cfg)
    assert pos.shares == 300
    assert pos.broken_half_done is True
    assert book.closed == []


def test_setup_split_covers_dragon_reflux_lenses():
    trades = [
        {"setup": "龙头让位二波", "ret": 0.05, "hold_days": 2},
        {"setup": "龙头让位二波", "ret": -0.02, "hold_days": 4},
        {"setup": "二波真龙", "ret": 0.10, "hold_days": 3},
        {"setup": "龙头二波·分歧回流", "ret": -0.03, "hold_days": 1},
    ]

    split = _setup_split(trades)

    assert list(split) == ["龙头让位二波", "二波真龙", "龙头二波·分歧回流"]
    assert split["龙头让位二波"]["trades"] == 2
    assert split["龙头让位二波"]["win_rate"] == pytest.approx(0.5)
    assert split["龙头让位二波"]["avg_hold"] == pytest.approx(3.0)
    assert split["二波真龙"]["trades"] == 1
    assert split["二波真龙"]["win_rate"] == pytest.approx(1.0)
    assert split["龙头二波·分歧回流"]["trades"] == 1
    assert split["龙头二波·分歧回流"]["win_rate"] == pytest.approx(0.0)
