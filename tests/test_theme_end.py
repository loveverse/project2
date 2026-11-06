"""题材终结判定测试（不联网）。"""

from __future__ import annotations

import json

import pandas as pd

from qd.features.theme_end import (
    END_COLS,
    EXIT_DAYS,
    detect_theme_ends,
    is_exit_only,
    load_active_ends,
    rebuild_theme_end,
)

DATES = pd.bdate_range(end="2024-06-28", periods=20).strftime("%Y-%m-%d").tolist()
THEME_ID = "BK1"
THEME_NAME = "机器人"
LEADER = "600001"


def _features(dt_days: tuple[int, ...], amount: float = 1e8) -> pd.DataFrame:
    rows = []
    for index, date in enumerate(DATES):
        rows.append(
            {
                "date": date, "code": LEADER, "name": "龙", "close": 10.0,
                "pct_chg": -10.0 if index in dt_days else 0.0,
                "amount": amount, "boards": 3, "is_zt": False,
                "is_dt": index in dt_days, "is_broken": True,
            }
        )
        rows.append(
            {
                "date": date, "code": "600002", "name": "弟", "close": 10.0,
                "pct_chg": 10.0, "amount": amount, "boards": 1, "is_zt": True,
                "is_dt": False, "is_broken": False,
            }
        )
    return pd.DataFrame(rows)


def _reasons(
    dt_days: tuple[int, ...], *, seal: float = 1e7, cap: float = 1e9, open_count: float = 0.0
) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "date": DATES[index], "code": LEADER, "seal_amount": seal,
                "float_market_cap": cap, "open_count": open_count,
            }
            for index in dt_days
        ]
    )


def _roles() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "date": date, "theme_id": THEME_ID, "code": LEADER, "name": "龙",
                "role": "前排/空间龙",
                "metrics_json": json.dumps(
                    {"boards": 3, "seal_amount": 1e7, "float_market_cap": 1e9},
                    ensure_ascii=False,
                ),
            }
            for date in DATES
        ]
    )


def _strength(zt_count: int, zt_1: int = 0) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "date": date, "theme_id": THEME_ID, "theme_name": THEME_NAME,
                "zt_count": zt_count, "zt_1": zt_1, "max_board": 3, "leader_code": LEADER,
            }
            for date in DATES
        ]
    )


def _detect(
    *,
    dt_days: tuple[int, ...],
    zt_count: int,
    zt_1: int = 0,
    seal: float = 1e7,
    open_count: float = 0.0,
    prior_ends: pd.DataFrame | None = None,
) -> pd.DataFrame:
    return detect_theme_ends(
        _features(dt_days),
        _strength(zt_count, zt_1),
        _reasons(dt_days, seal=seal, open_count=open_count),
        _roles(),
        pd.DataFrame(),
        DATES,
        prior_ends,
    )


# ---------------------------------------------------------------------------
# 纯函数
# ---------------------------------------------------------------------------
def test_standard_theme_end():
    result = _detect(dt_days=(5, 6), zt_count=1)
    assert list(result.columns) == END_COLS
    assert len(result) == 1
    row = result.iloc[0]
    assert row["date"] == DATES[6]
    assert row["end_date"] == DATES[6]
    assert row["end_reason"] == "龙头双跌停"
    assert row["leader_code"] == LEADER
    assert row["exit_only_until"] == DATES[6 + EXIT_DAYS]
    evidence = json.loads(row["evidence_json"])
    assert evidence["dt_dates"] == [DATES[5], DATES[6]]
    assert evidence["zt_count"] == 1
    assert evidence["zt_1"] == 0


def test_single_dt_does_not_end_theme():
    result = _detect(dt_days=(5,), zt_count=1)
    assert result.empty


def test_rescued_dt_does_not_end_theme():
    result = _detect(dt_days=(5, 6), zt_count=1, seal=0.0, open_count=2.0)
    assert result.empty


def test_new_first_board_does_not_end_theme():
    result = _detect(dt_days=(5, 6), zt_count=2, zt_1=1)
    assert result.empty


def test_no_dedup_within_ten_days():
    prior = pd.DataFrame([{"theme_id": THEME_ID, "end_date": DATES[1]}])
    result = _detect(dt_days=(5, 6), zt_count=1, prior_ends=prior)
    assert result.empty


# ---------------------------------------------------------------------------
# DB：禁买窗口
# ---------------------------------------------------------------------------
def _seed_end_db(db) -> None:
    features = _features((5, 6))
    db.upsert(
        "stock_daily_features",
        features,
        ["date", "code", "name", "close", "pct_chg", "amount", "boards", "is_zt", "is_dt", "is_broken"],
    )
    db.upsert(
        "stock_limit_reason",
        _reasons((5, 6)),
        ["date", "code", "seal_amount", "float_market_cap", "open_count"],
    )
    db.upsert(
        "theme_role_daily",
        _roles(),
        ["date", "theme_id", "code", "name", "role", "metrics_json"],
    )
    db.upsert(
        "theme_strength_daily",
        _strength(1),
        ["date", "theme_id", "theme_name", "zt_count", "zt_1", "max_board", "leader_code"],
    )
    db.upsert("trade_calendar", pd.DataFrame({"date": DATES}), ["date"])


def test_rebuild_and_exit_only_window(tmp_db):
    _seed_end_db(tmp_db)
    result = rebuild_theme_end(tmp_db, DATES[0], DATES[-1], warmup_days=0)
    assert result["rows"] == 1
    assert result["dates"] == 1

    active = load_active_ends(tmp_db, DATES[6 + EXIT_DAYS])
    assert len(active) == 1
    assert active.iloc[0]["theme_id"] == THEME_ID

    assert load_active_ends(tmp_db, DATES[7 + EXIT_DAYS]).empty
    assert is_exit_only(tmp_db, THEME_ID, DATES[6 + EXIT_DAYS]) is True
    assert is_exit_only(tmp_db, THEME_NAME, DATES[6 + EXIT_DAYS]) is True
    assert is_exit_only(tmp_db, THEME_ID, DATES[7 + EXIT_DAYS]) is False


def test_rebuild_theme_end_idempotent(tmp_db):
    _seed_end_db(tmp_db)
    first = rebuild_theme_end(tmp_db, DATES[0], DATES[-1], warmup_days=0)
    count_first = tmp_db.count("theme_end_daily")
    second = rebuild_theme_end(tmp_db, DATES[0], DATES[-1], warmup_days=0)
    assert first == second
    assert tmp_db.count("theme_end_daily") == count_first
