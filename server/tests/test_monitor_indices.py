"""异动基准与大盘行情共用一批盘口，日线读取同一指数的昨收。"""

from types import SimpleNamespace

import pandas as pd
import pytest

from qd.providers import akshare_pool
from qd.sync import history_sync, intraday_sync


def test_monitor_indices_share_one_tick_with_market(tmp_db, monkeypatch):
    requests = []

    def fetch(symbols):
        requests.append(list(symbols))
        return pd.DataFrame(
            [
                {"code": symbol, "open": 100.0, "preclose": 100.0, "close": 102.5}
                for symbol in symbols
            ]
        )

    monkeypatch.setattr(intraday_sync.sina_snapshot, "index_quote", fetch)
    ts = "2026-12-30 10:03:00"
    assert intraday_sync.sync_intraday_indices(tmp_db, ts) == 7
    assert len(requests) == 1 and len(requests[0]) == 7
    expected = {"sh000001", "sz399001", "sz399006", "sh000688", "sh000002", "sz399107", "sz399102"}
    assert set(requests[0]) == expected
    ticks = tmp_db.query("SELECT code, pct_chg FROM intraday_index WHERE ts = ?", (ts,))
    assert set(ticks["code"]) == expected
    assert ticks["pct_chg"].tolist() == pytest.approx([2.5] * 7)


def test_monitor_history_uses_previous_close_before_sync_range(tmp_db, monkeypatch):
    def disconnected(symbol):
        raise ConnectionError(symbol)

    def daily(symbol):
        return pd.DataFrame({
            "date": ["2026-12-29", "2026-12-30"],
            "open": [99.0, 102.0],
            "high": [101.0, 104.0],
            "low": [98.0, 101.0],
            "close": [100.0, 103.0],
        })

    fake = SimpleNamespace(stock_zh_index_daily_em=disconnected, stock_zh_index_daily=daily)
    monkeypatch.setattr(akshare_pool, "_ak", lambda: fake)
    assert history_sync.sync_index(tmp_db, "sz399102", "2026-12-30", "2026-12-30") == 1
    rows = tmp_db.query("SELECT code, date, preclose, pct_chg FROM index_bars")
    assert rows.iloc[0]["code"] == "sz399102"
    assert rows.iloc[0]["date"] == "2026-12-30"
    assert rows.iloc[0]["preclose"] == 100.0
    assert rows.iloc[0]["pct_chg"] == pytest.approx(3.0)
