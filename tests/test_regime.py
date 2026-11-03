"""regime 中枢与漂移测试。"""

from __future__ import annotations

import pandas as pd

from qd.learn.regime import compute_regime


def _market(n=40):
    dates = pd.date_range("2024-01-01", periods=n, freq="B").strftime("%Y-%m-%d")
    max_board = [7] * 25 + [6] * (n - 25)
    zt = [80] * 25 + [60] * (n - 25)
    premium = [3.0] * 25 + [1.0] * (n - 25)
    return pd.DataFrame(
        {
            "date": dates,
            "max_board": max_board,
            "zt_count": zt,
            "prev_zt_median_ret": premium,
            "dt_count": [5] * n,
            "broken_rate": [0.2] * n,
            "total_amount": [1e10] * n,
        }
    )


def test_height_center_tracks_drift():
    regime = compute_regime(_market())
    # 后 15 天为 6 板，20 日中枢应低于 7 且高于 5.5
    assert 5.5 < regime.iloc[-1]["height_center_20"] < 7.0
    assert regime.iloc[-1]["height_ratio"] <= 1.05
    assert regime.iloc[-1]["height_state"] in ("中", "低")


def test_no_lookahead():
    full = compute_regime(_market(40))
    part = compute_regime(_market(30))
    pd.testing.assert_frame_equal(full.iloc[:30].reset_index(drop=True), part.reset_index(drop=True))
