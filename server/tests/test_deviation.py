"""个股偏离值计算与 T+1 测算测试：使用合成个股/指数日线。"""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
import pytest

from qd.features.deviation import (
    benchmark_info,
    compute_deviation,
    simulate_next_day,
    stock_board,
)
from qd.utils.symbols import board_of


def _days(count: int, start: date = date(2024, 1, 2)) -> list[str]:
    return [(start + timedelta(days=i)).isoformat() for i in range(count)]


def _frame(closes: list[float], dates: list[str]) -> pd.DataFrame:
    """按收盘价序列生成日线，pct_chg 由前收盘推算。"""
    rows = []
    prev: float | None = None
    for close, day in zip(closes, dates):
        pct = 0.0 if prev is None else (close / prev - 1) * 100
        rows.append({"date": day, "close": float(close), "pct_chg": round(pct, 6)})
        prev = close
    return pd.DataFrame(rows)


def _frame_from_pcts(pcts: list[float], dates: list[str], base: float = 10.0) -> pd.DataFrame:
    closes = []
    close = base
    for index, pct in enumerate(pcts):
        if index:
            close = close * (1 + pct / 100)
        closes.append(close)
    return _frame(closes, dates)


def _flat_index(dates: list[str], close: float = 3000.0) -> pd.DataFrame:
    return pd.DataFrame([
        {"date": day, "code": "sh000002", "close": close, "pct_chg": 0.0}
        for day in dates
    ])


def test_board_and_benchmark_mapping():
    assert stock_board("600000") == "sh_main"
    assert stock_board("000993") == "sz_main"
    assert stock_board("300001") == "gem"
    assert stock_board("302132") == "gem"
    assert stock_board("688981") == "star"
    assert stock_board("830799") == "bj"
    assert board_of("302132") == "cy"

    sh_main = benchmark_info("600000", "浦发银行")
    assert sh_main["board"] == "sh_main"
    assert sh_main["board_label"] == "沪市主板"
    assert sh_main["benchmark"]["code"] == "sh000002"
    assert sh_main["supported"] is True
    assert sh_main["thresholds"]["dev3"] == 20.0
    assert sh_main["thresholds"]["same_dir_10d"] == 4
    assert sh_main["thresholds"]["limit_pct"] == 10.0

    sz_main = benchmark_info("000993", "闽东电力")
    assert sz_main["benchmark"]["code"] == "sz399107"
    assert sz_main["thresholds"]["dev3"] == 20.0
    assert sz_main["thresholds"]["same_dir_10d"] == 4

    for code in ("300001", "302132"):
        gem = benchmark_info(code, "创业板示例")
        assert gem["board"] == "gem"
        assert gem["benchmark"]["code"] == "sz399102"
        assert gem["thresholds"]["dev3"] == 30.0
        assert gem["thresholds"]["same_dir_10d"] == 3
        assert gem["thresholds"]["limit_pct"] == 20.0

    star = benchmark_info("688981", "中芯国际")
    assert star["benchmark"]["code"] == "sh000688"
    assert star["thresholds"]["dev3"] == 30.0
    assert star["thresholds"]["same_dir_10d"] == 3

    bj = benchmark_info("830799", "艾融软件")
    assert bj["board"] == "bj"
    assert bj["benchmark"]["code"] == ""
    assert bj["supported"] is False

    # ST 沿用 anomaly 的 st 阈值，但基准仍按代码前缀所属板块
    st = benchmark_info("600002", "ST测试")
    assert st["thresholds"]["dev3"] == 12.0
    assert st["thresholds"]["same_dir_10d"] == 3
    assert st["benchmark"]["code"] == "sh000002"


def test_dev10_compound_returns():
    dates = _days(11)
    closes = [10.0] * 10 + [20.0]
    bars = _frame(closes, dates)
    result = compute_deviation(bars, _flat_index(dates), "600000", "浦发银行")

    latest = result.iloc[-1]
    assert latest["dev10"] == pytest.approx(100.0)
    assert pd.isna(result.iloc[0]["dev10"])


def test_suspension_day_excluded_from_window():
    start = date(2024, 1, 2)
    all_days = _days(12, start)
    stock_days = [day for index, day in enumerate(all_days) if index != 5]
    closes = [10.0 * (1.01**i) for i in range(len(stock_days))]
    bars = _frame(closes, stock_days)
    result = compute_deviation(bars, _flat_index(all_days), "600000", "浦发银行")

    assert len(result) == len(stock_days)
    assert all_days[5] not in result["date"].tolist()
    expected = (closes[-1] / closes[-11] - 1) * 100
    assert result.iloc[-1]["dev10"] == pytest.approx(expected)


def test_three_day_events_and_severe_direction():
    dates = _days(12)

    up_bars = _frame([10.0 * (1.07**i) for i in range(12)], dates)
    up = compute_deviation(up_bars, _flat_index(dates), "600000", "浦发银行")
    up_last = up.iloc[-1]
    assert bool(up_last["severe_up"]) is True
    assert int(up_last["abn_up_count_10d"]) >= 4
    assert not up["severe_down"].any()

    down_bars = _frame([10.0 * (0.92**i) for i in range(12)], dates)
    down = compute_deviation(down_bars, _flat_index(dates), "600000", "浦发银行")
    down_last = down.iloc[-1]
    assert bool(down_last["severe_down"]) is True
    assert int(down_last["abn_down_count_10d"]) >= 4
    assert not down["severe_up"].any()


def test_simulate_next_day_dev10_trigger_and_safe():
    dates = _days(11)
    bars = _frame([10.0] * 10 + [19.5], dates)
    series = compute_deviation(bars, _flat_index(dates), "600000", "浦发银行")

    triggered = simulate_next_day(series, "600000", "浦发银行", next_pct=10)
    assert triggered["severe"] is True
    assert triggered["dev10"] is not None and triggered["dev10"] > 100
    assert any("10日偏离" in reason for reason in triggered["reasons"])
    assert triggered["reasons"][0].startswith("模拟次日涨停后")

    safe = simulate_next_day(series, "600000", "浦发银行", next_pct=1)
    assert safe["severe"] is False
    assert safe["headroom_dev10"] is not None and safe["headroom_dev10"] > 0
    assert any("10日偏离" in reason for reason in safe["reasons"]) is False


def test_simulate_next_day_fourth_same_direction_event():
    dates = _days(11)
    # 事件落在第 3/5/7 行，次日（第 11 行）3 日偏离再次达标形成第 4 次
    pcts = [0, 10, 10, 10, 0, 10, 0, 10, 0, 0, 0]
    bars = _frame_from_pcts(pcts, dates)
    series = compute_deviation(bars, _flat_index(dates), "600000", "浦发银行")
    assert int(series.iloc[-1]["abn_up_count_10d"]) == 3

    simulation = simulate_next_day(series, "600000", "浦发银行", next_pct=25)
    assert int(simulation["abn_up_count_10d"]) == 4
    assert simulation["severe"] is True
    assert any("同向事件" in reason for reason in simulation["reasons"])


def test_simulate_next_day_empty_history():
    empty = pd.DataFrame()
    result = simulate_next_day(empty, "600000", "浦发银行")
    assert result["dev3"] is None
    assert result["dev10"] is None
    assert result["severe"] is False
    assert result["reasons"] == ["历史数据不足"]
    assert result["next_pct"] == 10.0
