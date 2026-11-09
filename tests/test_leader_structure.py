"""题材龙头结构测试：双龙头/单龙头、补涨、carry-over 与高波动套利（不联网）。"""

from __future__ import annotations

import json

import pandas as pd

from qd.features.cycle_stats import compute_cycle_stats
from qd.features.leader_structure import (
    LEADER_MODE_DOUBLE,
    LEADER_MODE_SINGLE,
    ROLE_ANCHOR,
    ROLE_SUPPLEMENT,
    ROLE_THEME,
    ROLE_THEME_EMOTION,
    ROLE_TREND,
    classify_leader_structure,
)

DATES = pd.bdate_range(end="2026-11-06", periods=45).strftime("%Y-%m-%d").tolist()
LAUNCH = 20
ROBOT = "BK_ROBOT"
ROBOT_NAME = "机器人"


def _feature(
    date: str,
    code: str,
    name: str,
    boards: int = 0,
    *,
    is_zt: bool = False,
    is_dt: bool = False,
    close: float = 10.0,
    amount: float = 1e8,
    turnover: float = 5.0,
    pct_chg: float = 0.0,
) -> dict:
    return {
        "date": date, "code": code, "name": name, "close": close,
        "open": close, "high": close, "low": close * 0.99, "amount": amount,
        "pct_chg": pct_chg, "boards": boards, "is_zt": is_zt, "is_dt": is_dt,
        "is_broken": False, "turnover": turnover,
    }


def _reason(
    date: str,
    code: str,
    *,
    cap: float = 0.0,
    first_seal_time: str = "09:30:00",
) -> dict:
    return {
        "date": date, "code": code, "seal_amount": 1e8,
        "first_seal_time": first_seal_time, "open_count": 0, "float_market_cap": cap,
    }


def _role(date: str, theme_id: str, code: str, start: str) -> dict:
    return {
        "date": date, "theme_id": theme_id, "code": code,
        "cycle_id": f"{theme_id}@{start}", "cycle_start_date": start,
    }


def _strength(dates: list[str], theme_id: str, name: str) -> pd.DataFrame:
    rows = []
    for index, date in enumerate(dates):
        rows.append(
            {
                "date": date, "theme_id": theme_id, "theme_name": name,
                "zt_count": 8 if date != DATES[-1] else 3,
                "max_board": 6,
            }
        )
    return pd.DataFrame(rows)


def _mainline(dates: list[str], theme_id: str) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "date": date,
                "theme_id": theme_id,
                "tier": "主线" if date != DATES[-1] else "观察",
            }
            for date in dates
        ]
    )


def _robot_case():
    """机器人双龙头：603278 6 板启动、605488 容量趋势、002578 延续期补涨。"""
    features: list[dict] = []
    reasons: list[dict] = []
    for index, date in enumerate(DATES):
        # 603278：启动期 1-6 连板，之后断板下跌；监管期从 LAUNCH+8 起
        leader_zt = LAUNCH <= index <= LAUNCH + 5
        features.append(
            _feature(
                date, "603278", "大业股份",
                index - LAUNCH + 1 if leader_zt else 0,
                is_zt=leader_zt,
                close=10.0 + max(0, index - LAUNCH) * 0.6
                if index <= LAUNCH + 5 else 13.6 - (index - LAUNCH - 5) * 0.2,
                amount=8e8,
                turnover=15.0,
                pct_chg=10.0 if leader_zt else -2.0,
            )
        )
        if leader_zt:
            reasons.append(_reason(date, "603278", cap=5.4e9))

        # 605488：启动窗口内 1-2 板，之后沿均线走趋势（不涨停）
        trend_zt = index in (LAUNCH + 1, LAUNCH + 2, LAUNCH + 10, LAUNCH + 15)
        features.append(
            _feature(
                date, "605488", "福莱新材",
                2 if index == LAUNCH + 2 else (1 if trend_zt else 0),
                is_zt=trend_zt,
                close=20.0 + index * 0.5,
                amount=1.8e9,
                turnover=12.0,
                pct_chg=10.0 if trend_zt else 1.0,
            )
        )
        reasons.append(_reason(date, "605488", cap=1.47e10))

        # 002578：延续期（龙头分歧后）首板，1-5 连板，高度不超过原龙头
        catchup_zt = DATES.index(DATES[-1]) - 4 <= index <= DATES.index(DATES[-1])
        boards = index - (len(DATES) - 5) + 1 if catchup_zt else 0
        features.append(
            _feature(
                date, "002578", "闽发铝业", boards,
                is_zt=catchup_zt,
                close=8.0 + index * 0.1,
                amount=3.5e8,
                turnover=9.0,
                pct_chg=10.0 if catchup_zt else 0.0,
            )
        )
        if catchup_zt:
            reasons.append(_reason(date, "002578", cap=4.3e9))

    regulation = pd.DataFrame(
        [
            {
                "date": date, "code": "603278",
                "reg_state": "重点监控" if index >= LAUNCH + 8 else "正常",
                "is_black_room": index >= LAUNCH + 8,
                "trade_forbidden": index >= LAUNCH + 8,
                "anchor_health": "监管观察" if index >= LAUNCH + 8 else "健康",
            }
            for index, date in enumerate(DATES)
        ]
    )
    roles = pd.DataFrame(
        [
            _role(DATES[-1], ROBOT, code, DATES[LAUNCH])
            for code in ("603278", "605488", "002578")
        ]
    )
    stats = compute_cycle_stats(
        pd.DataFrame(features), roles, regulation=regulation
    )
    leader = classify_leader_structure(
        roles,
        pd.DataFrame(features),
        None,
        _strength(DATES, ROBOT, ROBOT_NAME),
        _mainline(DATES, ROBOT),
        stats,
        pd.DataFrame(reasons),
        regulation=regulation,
    )
    return leader, stats


def _role_map(leader: pd.DataFrame, date: str) -> dict[str, pd.Series]:
    day = leader[leader["date"] == date]
    return {str(row["code"]): row for _, row in day.iterrows()}


def test_robot_double_dragon_structure():
    leader, stats = _robot_case()
    day = _role_map(leader, DATES[-1])
    assert set(day) == {"603278", "605488", "002578"}

    seed = day["603278"]
    assert seed["role"] == ROLE_ANCHOR
    assert int(seed["role_rank"]) == 0
    assert int(seed["cycle_peak_boards"]) == 6
    assert seed["appear_date"] == DATES[LAUNCH]
    assert seed["appear_phase"] == "启动期"
    assert bool(seed["trade_forbidden"]) is True

    trend = day["605488"]
    assert trend["role"] == ROLE_TREND
    assert int(trend["role_rank"]) == 2
    assert int(trend["cycle_peak_boards"]) == 2
    assert trend["appear_phase"] == "启动期"

    catchup = day["002578"]
    assert catchup["role"] == ROLE_SUPPLEMENT
    assert int(catchup["role_rank"]) == 3
    assert catchup["appear_phase"] == "延续期"
    assert bool(catchup["is_supplement"]) is True
    assert int(catchup["incumbent_peak_boards"]) == 6

    assert set(leader["leader_mode"]) == {LEADER_MODE_DOUBLE}
    evidence = json.loads(seed["evidence_json"])
    assert evidence["leader_mode"] == LEADER_MODE_DOUBLE
    assert evidence["seed"]["code"] == "603278"
    assert evidence["trend"]["qualified"] is True
    assert evidence["trend"]["code"] == "605488"
    assert evidence["supplement"]["leader"] == "002578"
    assert evidence["regulation"]["trade_forbidden"] is True

    # 闽发不是趋势龙/情绪龙/题材龙
    assert catchup["role"] not in (ROLE_TREND, ROLE_THEME, ROLE_THEME_EMOTION)


def test_robot_supplement_requires_divergence():
    """襄阳轴承 10-22 出现在龙头分歧前，不得算补涨；闽发分歧后才算。"""
    leader, _ = _robot_case()
    day = _role_map(leader, DATES[-1])
    assert "000678" not in day


def test_carry_over_boards_cannot_take_seed():
    features: list[dict] = []
    theme_id, name = "BK_CARRY", "算力"
    for index, date in enumerate(DATES):
        feature_301 = LAUNCH <= index <= LAUNCH + 4
        features.append(
            _feature(
                date, "600301", "带板",
                index - LAUNCH + 4 if feature_301 else 0,
                is_zt=feature_301,
                close=10.0 + index * 0.2,
                pct_chg=10.0 if feature_301 else 0.0,
            )
        )
        feature_302 = LAUNCH <= index <= LAUNCH + 1
        features.append(
            _feature(
                date, "600302", "新首板",
                index - LAUNCH + 1 if feature_302 else 0,
                is_zt=feature_302,
                close=9.0 + index * 0.1,
                pct_chg=10.0 if feature_302 else 0.0,
            )
        )
    roles = pd.DataFrame(
        [
            _role(DATES[-1], theme_id, code, DATES[LAUNCH])
            for code in ("600301", "600302")
        ]
    )
    feat = pd.DataFrame(features)
    stats = compute_cycle_stats(feat, roles)
    leader = classify_leader_structure(
        roles, feat, None, _strength(DATES, theme_id, name),
        _mainline(DATES, theme_id), stats, pd.DataFrame(),
    )
    day = _role_map(leader, DATES[-1])
    assert "600301" not in day
    assert day["600302"]["role"] == ROLE_THEME
    assert bool(day["600302"]["is_launch_leader"]) is True


def test_high_volatility_arbitrage_cannot_be_leader():
    theme_id, name = "BK_ARB", "高波动"
    features: list[dict] = []
    for index, date in enumerate(DATES):
        # 启动窗口内 2 次涨停 + 2 次跌停：监管前跌停占比过高 → 高波动套利
        zt = index in (LAUNCH, LAUNCH + 3)
        dt = index in (LAUNCH + 1, LAUNCH + 2)
        features.append(
            _feature(
                date, "600401", "套利票", 1 if zt else 0,
                is_zt=zt, is_dt=dt,
                close=10.0 + index * 0.1,
                pct_chg=10.0 if zt else (-10.0 if dt else 0.0),
            )
        )
    roles = pd.DataFrame([_role(DATES[-1], theme_id, "600401", DATES[LAUNCH])])
    feat = pd.DataFrame(features)
    stats = compute_cycle_stats(feat, roles)
    latest = stats[stats["code"] == "600401"].iloc[-1]
    assert bool(latest["is_arbitrage"]) is True

    leader = classify_leader_structure(
        roles, feat, None, _strength(DATES, theme_id, name),
        _mainline(DATES, theme_id), stats, pd.DataFrame(),
    )
    assert leader.empty  # 套利票不得成为任何龙头，也不强行造补涨


def test_single_dragon_theme_has_no_forced_trend():
    theme_id, name = "BK_SOLO", "单龙头"
    features: list[dict] = []
    for index, date in enumerate(DATES):
        zt = LAUNCH <= index <= LAUNCH + 2
        features.append(
            _feature(
                date, "600601", "独龙",
                index - LAUNCH + 1 if zt else 0,
                is_zt=zt,
                close=10.0 + index * 0.1,
                amount=5e8,
                turnover=10.0,
                pct_chg=10.0 if zt else 0.0,
            )
        )
    roles = pd.DataFrame([_role(DATES[-1], theme_id, "600601", DATES[LAUNCH])])
    feat = pd.DataFrame(features)
    reasons = pd.DataFrame(
        [
            _reason(DATES[index], "600601", cap=5e9)
            for index in range(LAUNCH, LAUNCH + 3)
        ]
    )
    stats = compute_cycle_stats(feat, roles)
    leader = classify_leader_structure(
        roles, feat, None, _strength(DATES, theme_id, name),
        _mainline(DATES, theme_id), stats, reasons,
    )
    day = leader[leader["date"] == DATES[-1]]
    assert len(day) == 1
    assert day.iloc[0]["code"] == "600601"
    assert day.iloc[0]["role"] == ROLE_THEME_EMOTION
    assert set(day["leader_mode"]) == {LEADER_MODE_SINGLE}
    assert not (day["role"] == ROLE_TREND).any()
