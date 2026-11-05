"""龙头生命周期状态机测试（不联网）。"""

from __future__ import annotations

import json

import pandas as pd

from qd.features.leader_lifecycle import (
    ACTION_DIP_BUY,
    ACTION_EXIT,
    ACTION_LEADER,
    ACTION_ROTATE,
    ACTION_SECOND_WAVE,
    ACTION_WATCH,
    LIFECYCLE_COLS,
    STATE_ACCEL,
    STATE_CONFIRM,
    STATE_DIVERGENCE,
    STATE_DIVERGENCE_FIRST,
    STATE_RETREAT,
    STATE_SECOND_WAVE,
    STATE_START,
    build_lifecycle,
    lifecycle_snapshot,
    rebuild_leader_lifecycle,
)

DATES = pd.bdate_range(end="2024-06-28", periods=7).strftime("%Y-%m-%d").tolist()
T1, T1_NAME = "BK_OLD", "老题材"
T2, T2_NAME = "BK_NEW", "新题材"

PCT = {
    "600001": [10.0, 10.0, 10.0, -4.0, 1.0, 10.0, -2.0],
    "600002": [2.0, 10.0, 3.0, 10.0, 10.0, 10.0, -1.0],
    "600003": [1.0, 2.0, 1.0, 10.0, 1.0, 2.0, 10.0],
}
BOARDS = {
    "600001": [1, 2, 4, 0, 0, 1, 0],
    "600002": [0, 1, 0, 1, 2, 2, 0],
    "600003": [0, 0, 0, 1, 0, 0, 1],
}
IS_ZT = {
    "600001": [True, True, True, False, False, True, False],
    "600002": [False, True, False, True, True, True, False],
    "600003": [False, False, False, True, False, False, True],
}
IS_BROKEN = {
    "600001": [False, False, False, True, False, False, True],
    "600002": [False] * 7,
    "600003": [False] * 7,
}
NAMES = {"600001": "甲", "600002": "乙", "600003": "丙"}
THEME_OF = {"600001": T1, "600002": T1, "600003": T2}
MONEY = {
    "600001": [50.0, 55.0, 80.0, 65.0, 70.0, 65.0, 40.0],
    "600002": [50.0, 55.0, 50.0, 60.0, 55.0, 50.0, 40.0],
    "600003": [50.0, 50.0, 50.0, 60.0, 50.0, 50.0, 65.0],
}
SECTOR = {
    "600001": [40.0, 70.0, 80.0, 55.0, 55.0, 60.0, 30.0],
    "600002": [40.0, 60.0, 45.0, 50.0, 60.0, 55.0, 40.0],
    "600003": [40.0, 40.0, 40.0, 60.0, 40.0, 40.0, 60.0],
}

ZT_T1 = [1, 3, 6, 4, 3, 4, 2]
ZT_T2 = [1, 1, 1, 1, 1, 1, 1]
T2_PERSISTENCE = [1, 2, 3, 2, 2, 3, 3]
T2_TIER = ["观察", "观察", "观察", "主线", "轮动", "轮动", "主线"]


def _features() -> pd.DataFrame:
    rows = []
    for index, date in enumerate(DATES):
        for code, pcts in PCT.items():
            close = 10.0
            for value in pcts[: index + 1]:
                close *= 1.0 + value / 100.0
            rows.append(
                {
                    "date": date, "code": code, "name": NAMES[code], "close": close,
                    "amount": 1e8, "pct_chg": pcts[index], "boards": BOARDS[code][index],
                    "is_zt": IS_ZT[code][index], "is_broken": IS_BROKEN[code][index],
                    "turnover": 2.0,
                }
            )
    return pd.DataFrame(rows)


def _roles() -> pd.DataFrame:
    seals = {"600001": 2e8, "600002": 2e9, "600003": 5e7}
    role_names = {"600001": "前排/空间龙", "600002": "跟风", "600003": "前排/空间龙"}
    rows = []
    for index, date in enumerate(DATES):
        for code in ("600001", "600002", "600003"):
            metrics = {
                "boards": BOARDS[code][index],
                "seal_amount": seals[code],
                "float_market_cap": 2e9,
                "reason": "seed",
            }
            rows.append(
                {
                    "date": date, "theme_id": THEME_OF[code], "code": code,
                    "name": NAMES[code], "role": role_names[code], "role_rank": 1,
                    "metrics_json": json.dumps(metrics, ensure_ascii=False),
                }
            )
    return pd.DataFrame(rows)


def _strength() -> pd.DataFrame:
    rows = []
    for index, date in enumerate(DATES):
        rows.append(
            {
                "date": date, "theme_id": T1, "theme_name": T1_NAME, "zt_count": ZT_T1[index],
                "max_board": BOARDS["600001"][index] or 1, "persistence": index + 1,
                "leader_code": "600001", "leader_broken": IS_BROKEN["600001"][index],
                "rs_5d": [3.0, 5.0, 8.0, -1.0, 0.0, 4.0, -5.0][index],
            }
        )
        rows.append(
            {
                "date": date, "theme_id": T2, "theme_name": T2_NAME, "zt_count": ZT_T2[index],
                "max_board": 1, "persistence": T2_PERSISTENCE[index],
                "leader_code": "600003", "leader_broken": False, "rs_5d": 1.0,
            }
        )
    return pd.DataFrame(rows)


def _mainline(tiers: list[str] | None = None) -> pd.DataFrame:
    tiers = tiers or T2_TIER
    rows = []
    for index, date in enumerate(DATES):
        rows.append({"date": date, "theme_id": T1, "tier": "主线"})
        rows.append({"date": date, "theme_id": T2, "tier": tiers[index]})
    return pd.DataFrame(rows)


def _dual() -> pd.DataFrame:
    rows = []
    for index, date in enumerate(DATES):
        for code in ("600001", "600002", "600003"):
            rows.append(
                {
                    "date": date, "code": code, "theme_id": THEME_OF[code],
                    "money_score": MONEY[code][index],
                    "sector_score": SECTOR[code][index],
                    "quadrant": "",
                }
            )
    return pd.DataFrame(rows)


def _anomaly() -> dict[tuple[str, str], dict]:
    out: dict[tuple[str, str], dict] = {}
    for index, date in enumerate(DATES):
        for code in ("600001", "600002", "600003"):
            headroom = 15.0 if (code == "600001" and index == 5) else 10.0
            out[(date, code)] = {
                "state": "正常",
                "headroom_pct": headroom,
                "headroom_10d": 80.0,
                "headroom_30d": 180.0,
            }
    return out


def _build(**kwargs) -> pd.DataFrame:
    params = {
        "features": _features(),
        "roles": _roles(),
        "strength": _strength(),
        "mainline": _mainline(),
        "reasons": pd.DataFrame(columns=["date", "code", "open_count"]),
        "dual": _dual(),
        "anomaly_map": _anomaly(),
    }
    params.update(kwargs)
    return build_lifecycle(**params)


def _evidence(frame: pd.DataFrame) -> list[dict]:
    return [json.loads(value) for value in frame["evidence_json"].tolist()]


# ---------------------------------------------------------------------------
# 完整状态序列
# ---------------------------------------------------------------------------
def test_full_lifecycle_state_sequence():
    out = _build()
    assert list(out.columns) == LIFECYCLE_COLS
    assert not out.duplicated(["date", "code", "theme_id"]).any()

    dragon = out[out["code"] == "600001"].reset_index(drop=True)
    assert dragon["date"].tolist() == DATES
    assert dragon["state"].tolist() == [
        STATE_START, STATE_CONFIRM, STATE_ACCEL, STATE_DIVERGENCE_FIRST,
        STATE_DIVERGENCE, STATE_SECOND_WAVE, STATE_RETREAT,
    ]
    assert dragon["stage_days"].tolist() == [1] * 7
    assert dragon["money_score"].tolist() == MONEY["600001"]
    assert dragon["sector_score"].tolist() == SECTOR["600001"]
    assert dragon["anomaly_headroom"].tolist() == [10.0] * 5 + [15.0, 10.0]

    evidence = _evidence(dragon)
    assert [item["action"] for item in evidence] == [
        ACTION_WATCH, ACTION_LEADER, ACTION_LEADER, ACTION_DIP_BUY,
        ACTION_WATCH, ACTION_SECOND_WAVE, ACTION_EXIT,
    ]
    assert [item["catch_up_allowed"] for item in evidence] == [True] * 6 + [False]

    # 二波启动依赖上一日分歧与正 headroom
    assert evidence[5]["previous_state"] == STATE_DIVERGENCE
    assert evidence[6]["previous_state"] == STATE_SECOND_WAVE
    assert evidence[6]["zt_count"] == ZT_T1[6]
    assert evidence[6]["previous_zt_count"] == ZT_T1[5]


def test_stage_days_continue_on_repeated_state():
    out = _build()
    runner_up = out[out["code"] == "600002"].reset_index(drop=True)
    # 第 5、6 日连续确认 → stage_days 累加
    last_two = runner_up[runner_up["state"] == STATE_CONFIRM]["stage_days"].tolist()
    assert last_two == [1, 2]


def test_high_low_rotation_candidate_written():
    out = _build()
    day = out[out["date"] == DATES[3]]
    assert len(day) == 3  # 总龙 + 板块龙 + 新题材高低切候选
    rotation = day[day["code"] == "600003"]
    assert len(rotation) == 1
    row = rotation.iloc[0]
    assert row["state"] == STATE_START
    assert row["theme_id"] == T2
    assert json.loads(row["evidence_json"])["action"] == ACTION_ROTATE


def test_no_mainline_outputs_only_total_dragon():
    empty_mainline = pd.DataFrame(columns=["date", "theme_id", "tier"])
    out = _build(mainline=empty_mainline)
    # 题材涨停 <3 家的日期不产生总龙候选
    assert set(out.groupby("date").size().tolist()) == {1}
    assert out["date"].nunique() == 5
    for item in _evidence(out):
        assert item["action"] != ACTION_ROTATE
        assert item["dragon_type"] == "总龙"
        assert item["catch_up_allowed"] is False


def test_total_and_sector_dragon_deduped():
    out = _build()
    day = out[out["date"] == DATES[1]]
    assert len(day) == 1
    assert day.iloc[0]["code"] == "600001"
    assert json.loads(day.iloc[0]["evidence_json"])["dragon_type"] == "总龙"


def test_truncated_history_matches_full_run():
    full = _build()
    cut = _build(end=DATES[3])
    expected = full[full["date"] <= DATES[3]].reset_index(drop=True)
    pd.testing.assert_frame_equal(expected, cut)


def test_lifecycle_snapshot_returns_latest_focus():
    out = _build()
    snapshot = lifecycle_snapshot(out, DATES[-1])
    assert snapshot["date"] == DATES[-1]
    assert {item["code"] for item in snapshot["dragons"]} == {"600001", "600003"}
    latest = lifecycle_snapshot(out)
    assert latest["date"] == DATES[-1]


# ---------------------------------------------------------------------------
# 临时 DuckDB：幂等
# ---------------------------------------------------------------------------
def _seed_lifecycle_db(db) -> None:
    features = _features()
    roles = _roles()
    strength = _strength()
    mainline = _mainline()

    reasons = []
    for index, date in enumerate(DATES):
        for code in ("600001", "600002", "600003"):
            reasons.append(
                {
                    "date": date, "code": code, "seal_amount": 2e8,
                    "first_seal_time": "10:00:00",
                    "open_count": 2 if (code == "600001" and index == 3) else 0,
                    "float_market_cap": 2e9,
                }
            )

    bars = []
    for index, date in enumerate(DATES):
        for code, pcts in PCT.items():
            close = 10.0
            for value in pcts[: index + 1]:
                close *= 1.0 + value / 100.0
            bars.append(
                {"date": date, "code": code, "close": close, "pct_chg": pcts[index]}
            )
    index_bars = pd.DataFrame(
        [{"date": date, "code": "sh000001", "pct_chg": 0.0} for date in DATES]
    )
    market = pd.DataFrame([{"date": date, "total_amount": 1e10} for date in DATES])

    db.upsert(
        "stock_daily_features",
        features,
        ["date", "code", "name", "close", "amount", "pct_chg", "boards",
         "is_zt", "is_broken", "turnover"],
    )
    db.upsert(
        "theme_role_daily",
        roles,
        ["date", "theme_id", "code", "name", "role", "role_rank", "metrics_json"],
    )
    db.upsert(
        "theme_strength_daily",
        strength,
        ["date", "theme_id", "theme_name", "zt_count", "max_board", "persistence",
         "leader_code", "leader_broken", "rs_5d"],
    )
    db.upsert("theme_mainline_daily", mainline, ["date", "theme_id", "tier"])
    db.upsert(
        "stock_limit_reason",
        pd.DataFrame(reasons),
        ["date", "code", "seal_amount", "first_seal_time", "open_count",
         "float_market_cap"],
    )
    db.upsert("daily_bars", pd.DataFrame(bars), ["date", "code", "close", "pct_chg"])
    db.upsert("index_bars", index_bars, ["date", "code", "pct_chg"])
    db.upsert("market_daily", market, ["date", "total_amount"])
    db.upsert("trade_calendar", pd.DataFrame({"date": DATES}), ["date"])


def test_rebuild_leader_lifecycle_idempotent(tmp_db):
    _seed_lifecycle_db(tmp_db)
    start, end = DATES[0], DATES[-1]

    first = rebuild_leader_lifecycle(tmp_db, start, end)
    count_first = tmp_db.count("leader_lifecycle_daily")
    second = rebuild_leader_lifecycle(tmp_db, start, end)
    count_second = tmp_db.count("leader_lifecycle_daily")

    assert first == second
    assert count_first == count_second == first["rows"] == 12
    assert first["dates"] == 7
    assert len(first["dragons"]) == 2

    stored_dates = tmp_db.query(
        "SELECT DISTINCT date FROM leader_lifecycle_daily ORDER BY date"
    )
    assert stored_dates["date"].tolist() == DATES

    states = tmp_db.query(
        "SELECT date, state FROM leader_lifecycle_daily WHERE code = '600001' ORDER BY date"
    )
    assert states["state"].tolist() == [
        STATE_START, STATE_CONFIRM, STATE_ACCEL, STATE_DIVERGENCE_FIRST,
        STATE_DIVERGENCE, STATE_SECOND_WAVE, STATE_RETREAT,
    ]

    rotate = tmp_db.query(
        "SELECT state, evidence_json FROM leader_lifecycle_daily "
        "WHERE date = ? AND code = '600003'",
        (DATES[3],),
    )
    assert rotate["state"].tolist() == [STATE_START]
    assert json.loads(rotate.iloc[0]["evidence_json"])["action"] == ACTION_ROTATE


def test_rebuild_empty_inputs(tmp_db):
    result = rebuild_leader_lifecycle(tmp_db, "2024-06-01", "2024-06-28")
    assert result == {"rows": 0, "dates": 0, "dragons": []}
    assert tmp_db.count("leader_lifecycle_daily") == 0
