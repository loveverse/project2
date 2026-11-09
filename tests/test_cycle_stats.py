"""周期与出现时间统计测试（纯函数，不联网）。"""

from __future__ import annotations

import pandas as pd

from qd.features.cycle_stats import (
    CYCLE_STATS_COLS,
    PHASE_CONTINUE,
    PHASE_LAUNCH,
    PHASE_NOT_APPEARED,
    PHASE_RETREAT,
    compute_cycle_stats,
)

DATES = pd.bdate_range(start="2024-06-03", periods=14).strftime("%Y-%m-%d").tolist()
THEME_ID = "BK1128"


def _feature(
    date: str,
    code: str,
    boards: int = 0,
    *,
    is_zt: bool = False,
    is_dt: bool = False,
    pct_chg: float = 0.0,
    close: float = 10.0,
) -> dict:
    return {
        "date": date, "code": code, "close": close, "high": close, "low": close,
        "pct_chg": pct_chg, "boards": boards,
        "is_zt": is_zt, "is_broken": False, "is_dt": is_dt,
    }


def _roles(codes: list[str], dates: list[str] | None = None) -> pd.DataFrame:
    dates = dates or DATES
    rows = [
        {
            "date": date, "theme_id": THEME_ID, "code": code,
            "cycle_id": f"{THEME_ID}@{DATES[0]}", "cycle_start_date": DATES[0],
        }
        for date in dates
        for code in codes
    ]
    return pd.DataFrame(rows)


def _robot_case() -> pd.DataFrame:
    """机器人案例：领袖 lag 0 / 趋势 lag 1 / 补涨 lag 11 / 挑战者 lag 12。"""
    features: list[dict] = []
    for index, date in enumerate(DATES):
        features.append(
            _feature(
                date, "600001", index + 1 if index <= 5 else 0,
                is_zt=index <= 5, pct_chg=10.0 if index <= 5 else -2.0,
                close=10.0 + index,
            )
        )
        features.append(
            _feature(
                date, "600002", index if index in (1, 2) else 0,
                is_zt=index in (1, 2), pct_chg=10.0 if index in (1, 2) else 0.0,
                close=10.0 + index * 0.2,
            )
        )
        features.append(
            _feature(
                date, "600003", 5 if index == 11 else 0,
                is_zt=index == 11, pct_chg=10.0 if index == 11 else 0.0,
                close=8.0 + index * 0.1,
            )
        )
        features.append(
            _feature(
                date, "600004", 7 if index == 12 else 0,
                is_zt=index == 12, pct_chg=10.0 if index == 12 else 0.0,
                close=9.0 + index * 0.1,
            )
        )
    return compute_cycle_stats(
        pd.DataFrame(features),
        _roles(["600001", "600002", "600003", "600004"]),
    )


def _row(stats: pd.DataFrame, date: str, code: str) -> pd.Series:
    picked = stats[(stats["date"] == date) & (stats["code"] == code)]
    assert len(picked) == 1
    return picked.iloc[0]


def test_cycle_output_columns():
    stats = _robot_case()
    assert list(stats.columns) == CYCLE_STATS_COLS
    assert not stats.duplicated(["date", "theme_id", "code"]).any()


def test_appear_lag_phase_and_supplement():
    stats = _robot_case()
    day = DATES[12]

    leader = _row(stats, day, "600001")
    assert leader["appear_lag"] == 0
    assert leader["appear_phase"] == PHASE_LAUNCH
    assert bool(leader["is_launch_leader"]) is True
    assert bool(leader["is_supplement"]) is False
    assert bool(leader["height_exceeds_incumbent"]) is False
    assert leader["incumbent_code"] == "600001"
    assert leader["incumbent_peak_boards"] == 6

    trend = _row(stats, day, "600002")
    assert trend["appear_lag"] == 1
    assert trend["appear_phase"] == PHASE_LAUNCH
    assert bool(trend["is_launch_leader"]) is False
    assert bool(trend["is_supplement"]) is False
    assert bool(trend["height_exceeds_incumbent"]) is False

    catchup = _row(stats, day, "600003")
    assert catchup["appear_lag"] == 11
    assert catchup["appear_phase"] == PHASE_CONTINUE
    assert bool(catchup["is_supplement"]) is True
    assert bool(catchup["height_exceeds_incumbent"]) is False
    assert bool(catchup["is_launch_leader"]) is False
    assert catchup["cycle_peak_boards"] == 5


def test_continuation_stock_exceeding_incumbent():
    stats = _robot_case()
    challenger = _row(stats, DATES[12], "600004")
    assert challenger["appear_lag"] == 12
    assert challenger["appear_phase"] == PHASE_CONTINUE
    assert challenger["cycle_peak_boards"] == 7
    assert bool(challenger["height_exceeds_incumbent"]) is True
    assert bool(challenger["is_supplement"]) is False


def test_metrics_are_asof_without_future_leak():
    stats = _robot_case()

    # 补涨票 11 日才首板：10 日行必须是「未出现」，不能提前泄露 appear_date
    before = _row(stats, DATES[10], "600003")
    assert before["appear_date"] == ""
    assert before["appear_phase"] == PHASE_NOT_APPEARED
    assert pd.isna(before["appear_lag"])
    assert bool(before["is_supplement"]) is False
    assert bool(before["is_launch_leader"]) is False
    assert before["cycle_peak_boards"] == 0
    assert before["cycle_zt_count"] == 0

    # 领袖峰值板数与分歧日同样只算到 T
    assert _row(stats, DATES[4], "600001")["cycle_peak_boards"] == 5
    assert _row(stats, DATES[5], "600001")["cycle_peak_boards"] == 6
    assert _row(stats, DATES[4], "600001")["leader_divergence_date"] == ""
    assert _row(stats, DATES[6], "600001")["leader_divergence_date"] == DATES[6]

    # 挑战者 12 日才 7 板：11 日行仍是 0 板
    assert _row(stats, DATES[11], "600004")["cycle_peak_boards"] == 0
    assert _row(stats, DATES[12], "600004")["cycle_peak_boards"] == 7


def test_arbitrage_counts_dt_before_regulation_only():
    features: list[dict] = []
    for index, date in enumerate(DATES):
        is_dt = index in (0, 1, 2, 10)
        is_zt = 3 <= index <= 7
        features.append(
            _feature(
                date, "600101",
                max(0, index - 2) if is_zt else 0,
                is_zt=is_zt, is_dt=is_dt,
                pct_chg=10.0 if is_zt else (-10.0 if is_dt else 0.0),
                close=10.0 + index * 0.1,
            )
        )
    regulation = pd.DataFrame(
        [{"date": DATES[4], "code": "600101", "reg_state": "严重异常",
          "is_severe": True, "is_black_room": False}]
    )

    stats = compute_cycle_stats(
        pd.DataFrame(features),
        _roles(["600101"]),
        regulation=regulation,
    )
    latest = _row(stats, DATES[13], "600101")
    assert latest["cycle_zt_count"] == 5
    assert latest["cycle_dt_count"] == 4       # 监管前 3 次 + 监管后 1 次
    assert latest["cycle_dt_pre_reg"] == 3     # 监管后跌停不计入套利判定
    assert bool(latest["is_arbitrage"]) is True


def test_theme_end_makes_retreat_phase():
    features: list[dict] = []
    for index, date in enumerate(DATES):
        features.append(
            _feature(
                date, "600201", index + 1 if index <= 5 else 0,
                is_zt=index <= 5, pct_chg=10.0 if index <= 5 else -2.0,
                close=10.0 + index,
            )
        )
        features.append(
            _feature(
                date, "600202", 5 if index == 11 else 0,
                is_zt=index == 11, pct_chg=10.0 if index == 11 else 0.0,
                close=8.0 + index * 0.1,
            )
        )
    theme_ends = pd.DataFrame(
        [{"theme_id": THEME_ID, "end_date": DATES[9], "exit_only_until": DATES[10]}]
    )
    stats = compute_cycle_stats(
        pd.DataFrame(features),
        _roles(["600201", "600202"]),
        theme_ends=theme_ends,
    )
    row = _row(stats, DATES[12], "600202")
    assert row["appear_phase"] == PHASE_RETREAT
    assert bool(row["is_supplement"]) is False


def test_carry_over_boards_cannot_take_seed():
    """带前周期板数（首次涨停 boards>1）的股票不得抢 fresh 首板的 seed。"""
    features: list[dict] = []
    for index, date in enumerate(DATES):
        # 600301 带着前周期 3 板进入窗口（首次涨停当日 boards=3）
        carry_zt = index <= 4
        features.append(
            _feature(
                date, "600301", index + 3 if carry_zt else 0,
                is_zt=carry_zt, pct_chg=10.0 if carry_zt else 0.0,
                close=10.0 + index,
            )
        )
        # 600302 在周期内 fresh 首板（首次涨停当日 boards=1）
        fresh_zt = index <= 1
        features.append(
            _feature(
                date, "600302", index + 1 if fresh_zt else 0,
                is_zt=fresh_zt, pct_chg=10.0 if fresh_zt else 0.0,
                close=9.0 + index * 0.2,
            )
        )
    feat = pd.DataFrame(features)

    stats = compute_cycle_stats(feat, _roles(["600301", "600302"]))
    fresh = _row(stats, DATES[12], "600302")
    assert fresh["incumbent_code"] == "600302"
    assert fresh["incumbent_peak_boards"] == 2
    assert bool(fresh["is_launch_leader"]) is True
    carry = _row(stats, DATES[12], "600301")
    assert bool(carry["is_launch_leader"]) is False
    assert carry["incumbent_code"] == "600302"

    # 窗口内没有 fresh 首板时，回退到原 boards 优先规则
    fallback_roles = _roles(["600301"])
    fallback = compute_cycle_stats(feat, fallback_roles)
    solo = _row(fallback, DATES[12], "600301")
    assert solo["incumbent_code"] == "600301"
    assert bool(solo["is_launch_leader"]) is True


def test_appear_date_uses_highest_segment_not_isolated_first_board():
    """闽发场景：10-26 孤立首板 + 11-02 起 5 连板 → appear_date 取 5 连板段起点。"""
    dates = pd.bdate_range(start="2024-06-03", periods=17).strftime("%Y-%m-%d").tolist()
    features: list[dict] = []
    for index, date in enumerate(dates):
        leader_zt = index <= 5
        features.append(
            _feature(
                date, "600402", index + 1 if leader_zt else 0,
                is_zt=leader_zt, pct_chg=10.0 if leader_zt else 0.0,
                close=10.0 + index,
            )
        )
        isolated = index == 0
        run = 11 <= index <= 15
        features.append(
            _feature(
                date, "600401",
                (index - 10) if run else (1 if isolated else 0),
                is_zt=isolated or run,
                pct_chg=10.0 if isolated or run else 0.0,
                close=8.0 + index * 0.1,
            )
        )
    roles = [
        {
            "date": date, "theme_id": THEME_ID, "code": code,
            "cycle_id": f"{THEME_ID}@{dates[0]}", "cycle_start_date": dates[0],
        }
        for date in dates
        for code in ("600401", "600402")
    ]
    stats = compute_cycle_stats(pd.DataFrame(features), pd.DataFrame(roles))

    latest = _row(stats, dates[15], "600401")
    assert latest["appear_date"] == dates[11]
    assert latest["appear_lag"] == 11
    assert latest["cycle_first_zt_date"] == dates[0]   # 首次涨停日仍作为证据保留
    assert latest["cycle_peak_boards"] == 5
    assert latest["appear_phase"] == PHASE_CONTINUE

    # 截至 11-02 之前只有孤立首板，不能提前泄露后续 5 连板
    before = _row(stats, dates[10], "600401")
    assert before["appear_date"] == dates[0]
    assert before["cycle_peak_boards"] == 1


def test_seed_dt_after_divergence_not_counted_before_regulation():
    """龙头监管表未触发时，以龙头分歧日作为监管锚点：分歧后跌停不计入套利。"""
    features: list[dict] = []
    for index, date in enumerate(DATES):
        is_zt = index <= 5
        is_dt = index in (8, 9, 10)
        features.append(
            _feature(
                date, "600501", index + 1 if is_zt else 0,
                is_zt=is_zt, is_dt=is_dt,
                pct_chg=10.0 if is_zt else (-10.0 if is_dt else 0.0),
                close=10.0 + index,
            )
        )
    stats = compute_cycle_stats(pd.DataFrame(features), _roles(["600501"]))
    latest = _row(stats, DATES[12], "600501")
    assert latest["leader_divergence_date"] == DATES[6]
    assert latest["cycle_dt_count"] == 3
    assert latest["cycle_dt_pre_reg"] == 0
    assert bool(latest["is_arbitrage"]) is False


def test_empty_input_returns_empty_frame():
    empty = compute_cycle_stats(pd.DataFrame(), pd.DataFrame())
    assert empty.empty
    assert list(empty.columns) == CYCLE_STATS_COLS
