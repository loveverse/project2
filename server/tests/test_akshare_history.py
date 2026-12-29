"""AkShare 历史日线 provider：列映射、单位换算与容错。"""

from __future__ import annotations

import pandas as pd
import pytest

from qd.providers import akshare_history
from qd.sync.history_sync import BARS_COLS


def _raw(rows: list[dict]) -> pd.DataFrame:
    return pd.DataFrame(rows)


def _fake_ak(frames: dict[str, pd.DataFrame], failures: set[str] | None = None):
    failures = failures or set()

    class FakeAk:
        def stock_zh_a_hist(self, symbol, period, start_date, end_date, adjust):
            if symbol in failures:
                raise RuntimeError(f"boom {symbol}")
            return frames.get(symbol, pd.DataFrame()).copy()

    return FakeAk()


@pytest.fixture()
def no_sleep(monkeypatch):
    monkeypatch.setattr(akshare_history.time, "sleep", lambda _seconds: None)


def test_daily_many_column_mapping(monkeypatch):
    raw = _raw(
        [
            {
                "日期": "2026-10-29",
                "开盘": 10.0,
                "收盘": 11.0,
                "最高": 11.0,
                "最低": 9.9,
                "成交量": 1000,
                "成交额": 1.1e7,
                "换手率": 3.5,
                "涨跌幅": 10.0,
                "涨跌额": 1.0,
            },
            {
                "日期": "2026-10-30",
                "开盘": 11.0,
                "收盘": 11.5,
                "最高": 11.8,
                "最低": 10.8,
                "成交量": 800,
                "成交额": 9.0e6,
                "换手率": 2.5,
                "涨跌幅": 4.55,
                "涨跌额": 0.5,
            },
            {
                "日期": "",
                "开盘": 0,
                "收盘": 0,
                "最高": 0,
                "最低": 0,
                "成交量": 0,
                "成交额": 0,
                "换手率": 0,
                "涨跌幅": 0,
                "涨跌额": 0,
            },
        ]
    )
    monkeypatch.setattr(akshare_history, "_ak", lambda: _fake_ak({"600000": raw}))
    df = akshare_history.daily_many(["600000"], "2026-10-29", "2026-10-30", is_st={"600000": True})

    assert list(df.columns) == BARS_COLS
    assert len(df) == 2  # 空日期/零价格行被过滤
    assert df["code"].tolist() == ["600000", "600000"]
    assert df["volume"].tolist() == [100000.0, 80000.0]  # 手 → 股
    assert df["preclose"].tolist() == pytest.approx([10.0, 11.0])
    assert df["turnover"].tolist() == [3.5, 2.5]
    assert df["pct_chg"].tolist() == pytest.approx([10.0, 4.55])
    assert df["is_st"].tolist() == [True, True]
    assert df["trade_status"].tolist() == ["normal", "normal"]
    assert df["source"].tolist() == ["akshare", "akshare"]


def test_daily_many_preclose_falls_back_to_shift(monkeypatch):
    raw = _raw(
        [
            {"日期": "2026-10-29", "开盘": 10.0, "收盘": 10.0, "最高": 10.0, "最低": 10.0,
             "成交量": 100, "成交额": 1e5, "换手率": 1.0, "涨跌幅": 0.0},
            {"日期": "2026-10-30", "开盘": 10.0, "收盘": 11.0, "最高": 11.0, "最低": 10.0,
             "成交量": 100, "成交额": 1.1e5, "换手率": 1.0, "涨跌幅": 10.0},
        ]
    )
    monkeypatch.setattr(akshare_history, "_ak", lambda: _fake_ak({"600000": raw}))
    df = akshare_history.daily_many(["600000"], "2026-10-29", "2026-10-30")
    # 无涨跌额：首日回退到 close，次日用组内 close.shift(1)
    assert df["preclose"].tolist() == pytest.approx([10.0, 10.0])
    assert df["is_st"].tolist() == [False, False]


def test_daily_many_single_failure_does_not_block(monkeypatch, no_sleep):
    frames = {
        "600000": _raw(
            [{"日期": "2026-10-30", "开盘": 10.0, "收盘": 10.5, "最高": 10.6, "最低": 9.9,
              "成交量": 100, "成交额": 1e5, "换手率": 1.0, "涨跌幅": 5.0, "涨跌额": 0.5}]
        )
    }
    monkeypatch.setattr(
        akshare_history, "_ak", lambda: _fake_ak(frames, failures={"600001"})
    )
    seen: list[tuple[int, int, str]] = []
    df = akshare_history.daily_many(
        ["600000", "600001"], "2026-10-30", "2026-10-30",
        workers=2, on_progress=lambda done, total, code: seen.append((done, total, code)),
    )
    assert set(df["code"]) == {"600000"}
    assert seen[-1][:2] == (2, 2)
