"""补涨池：断板节点、正宗度、低位落后、跌停抑制与幂等。"""

from __future__ import annotations

import json

import pandas as pd

from qd.features.catchup_pool import CATCHUP_COLS, build_catchup_pool, rebuild_catchup_pool

DATES = pd.bdate_range(end="2024-06-28", periods=10).strftime("%Y-%m-%d").tolist()
THEME_ID, THEME_NAME = "BK1128", "机器人"
LEADER = "600001"


def _features() -> pd.DataFrame:
    rows = []
    for index, date in enumerate(DATES):
        # 龙头 4 板后断板；低位股在断板窗口内首板
        boards = [1, 2, 3, 4, 0, 0, 0, 0, 0, 0][index]
        is_zt = boards > 0
        is_broken = index == 4
        rows.append({
            "date": date, "code": LEADER, "name": "龙头", "close": 10.0 + index * 1.0,
            "amount": 3e8, "pct_chg": 10.0 if is_zt else -2.0, "boards": boards,
            "is_zt": is_zt, "is_broken": is_broken, "turnover": 3.0,
        })
        rows.append({
            "date": date, "code": "600002", "name": "低位甲", "close": 10.0,
            "amount": 1e8, "pct_chg": 10.0 if index == 5 else 0.5,
            "boards": 1 if index == 5 else 0, "is_zt": index == 5,
            "is_broken": False, "turnover": 2.0,
        })
        rows.append({
            "date": date, "code": "600003", "name": "低位乙", "close": 10.0,
            "amount": 0.5e8, "pct_chg": 3.0, "boards": 0, "is_zt": False,
            "is_broken": False, "turnover": 2.0,
        })
        rows.append({
            "date": date, "code": "600004", "name": "高位股", "close": 10.0 + index * 1.5,
            "amount": 2e8, "pct_chg": 10.0, "boards": 3 if index == 4 else 2,
            "is_zt": index >= 3, "is_broken": False, "turnover": 2.0,
        })
    return pd.DataFrame(rows)


def _reasons() -> pd.DataFrame:
    rows = []
    for date in DATES:
        rows.append({
            "date": date, "code": LEADER, "name": "龙头",
            "reason_raw": "机器人+减速器", "reason_tags": '["机器人", "减速器"]',
            "primary_theme_id": THEME_ID, "primary_theme_name": THEME_NAME,
            "seal_amount": 3e8, "float_market_cap": 4e9,
        })
        rows.append({
            "date": date, "code": "600002", "name": "低位甲",
            "reason_raw": "机器人+伺服", "reason_tags": '["机器人", "伺服"]',
            "primary_theme_id": THEME_ID, "primary_theme_name": THEME_NAME,
            "seal_amount": 1e8, "float_market_cap": 1e9,
        })
        rows.append({
            "date": date, "code": "600003", "name": "低位乙",
            "reason_raw": "生肖+地域", "reason_tags": '["生肖", "地域"]',
            "primary_theme_id": "R_X", "primary_theme_name": "生肖炒作",
            "seal_amount": 0.3e8, "float_market_cap": 8e8,
        })
    return pd.DataFrame(rows)


def _membership() -> pd.DataFrame:
    rows = []
    for index, date in enumerate(DATES):
        core = [LEADER] if index <= 3 else []
        rows += [
            {"date": date, "code": code, "theme_id": THEME_ID, "theme_name": THEME_NAME,
             "membership_type": "core", "confirmed": True}
            for code in core
        ]
        rows += [
            {"date": date, "code": code, "theme_id": THEME_ID, "theme_name": THEME_NAME,
             "membership_type": "extended", "confirmed": False}
            for code in ("600002", "600003", "600004")
        ]
    return pd.DataFrame(rows)


def _strength() -> pd.DataFrame:
    zt = [3, 3, 5, 6, 4, 3, 3, 3, 3, 3]
    return pd.DataFrame([
        {
            "date": date, "theme_id": THEME_ID, "theme_name": THEME_NAME,
            "leader_code": LEADER, "leader_boards": [1, 2, 3, 4, 4, 4, 4, 4, 4, 4][index],
            "zt_count": zt[index], "max_board": [1, 2, 3, 4, 2, 1, 1, 1, 1, 1][index],
            "persistence": index + 1, "leader_seal": 2e8, "leader_broken": index == 4,
            "rs_5d": 3.0, "confidence": "exact",
        }
        for index, date in enumerate(DATES)
    ])


def _roles() -> pd.DataFrame:
    rows = []
    for date in DATES:
        rows.append({
            "date": date, "theme_id": THEME_ID, "code": LEADER, "name": "龙头",
            "role": "前排/空间龙", "role_rank": 1, "proxy": False,
            "metrics_json": json.dumps({"money_score": 80.0}),
            "cycle_id": f"{THEME_ID}@{DATES[0]}", "cycle_start_date": DATES[0],
            "role_event": "",
        })
        for code, name, money in (("600002", "低位甲", 70.0), ("600003", "低位乙", 40.0)):
            rows.append({
                "date": date, "theme_id": THEME_ID, "code": code, "name": name,
                "role": "补涨", "role_rank": 1, "proxy": False,
                "metrics_json": json.dumps({"money_score": money}),
                "cycle_id": f"{THEME_ID}@{DATES[0]}", "cycle_start_date": DATES[0],
                "role_event": "补涨",
            })
    return pd.DataFrame(rows)


def _dragons() -> pd.DataFrame:
    rows = []
    for index, date in enumerate(DATES[:5]):
        rows.append({
            "date": date, "code": LEADER, "theme_id": THEME_ID,
            "dragon_type": "板块龙", "boards": [1, 2, 3, 4, 4][index],
            "cycle_id": f"{THEME_ID}@{DATES[0]}", "cycle_start_date": DATES[0],
        })
    return pd.DataFrame(rows)


def _build(dt_codes: set[tuple[str, str]] | None = None) -> pd.DataFrame:
    return build_catchup_pool(
        _features(), _reasons(), _membership(), _roles(), _strength(), _dragons(),
        dt_codes=dt_codes,
    )


def test_catchup_pool_builds_after_break():
    pool = _build()
    assert list(pool.columns) == CATCHUP_COLS
    assert not pool.empty
    assert pool["node_date"].unique().tolist() == [DATES[4]]
    assert pool["target_boards"].unique().tolist() == [2]

    low = pool[pool["code"] == "600002"]
    assert not low.empty
    assert float(low["authentic_score"].max()) == 100.0
    assert low["is_zt"].any()  # 窗口内首板
    assert set(low["batch"]) <= {"D-1", "D+0", "D+1", "D+2"}

    # 高位 3 板不进入补涨池
    assert not (pool["code"] == "600004").any()

    # 非正宗（生肖/地域）分数低于正宗候选
    misc = pool[pool["code"] == "600003"]
    assert not misc.empty
    assert float(misc["authentic_score"].max()) == 30.0
    assert float(misc["score"].max()) < float(low["score"].max())

    for evidence in pool["evidence_json"]:
        payload = json.loads(evidence)
        assert payload["node_date"] == DATES[4]
        assert payload["target_boards"] == 2
        assert payload["position_hint"] in (0.1, 0.15)


def test_catchup_suppressed_by_batch_limit_down():
    # 断板日同题材 3 家跌停 → 不生成补涨
    dt_codes = {(DATES[4], code) for code in ("600002", "600003", "600004")}
    pool = _build(dt_codes=dt_codes)
    assert pool.empty


def test_catchup_suppressed_when_zt_halves():
    strength = _strength()
    strength.loc[strength["date"] == DATES[4], "zt_count"] = 2  # 前一日 6 → 腰斩
    pool = build_catchup_pool(
        _features(), _reasons(), _membership(), _roles(), strength, _dragons()
    )
    assert pool.empty


# ---------------------------------------------------------------------------
# 临时 DuckDB：幂等
# ---------------------------------------------------------------------------
def _seed(db) -> None:
    db.upsert(
        "stock_daily_features",
        _features(),
        ["date", "code", "name", "close", "amount", "pct_chg", "boards",
         "is_zt", "is_broken", "turnover"],
    )
    db.upsert(
        "stock_limit_reason",
        _reasons(),
        ["date", "code", "name", "reason_raw", "reason_tags", "primary_theme_id",
         "primary_theme_name", "seal_amount", "float_market_cap"],
    )
    db.upsert(
        "theme_membership_daily",
        _membership(),
        ["date", "code", "theme_id", "theme_name", "membership_type", "confirmed"],
    )
    db.upsert(
        "theme_strength_daily",
        _strength(),
        ["date", "theme_id", "theme_name", "leader_code", "leader_boards", "zt_count",
         "max_board", "persistence", "leader_seal", "leader_broken", "rs_5d", "confidence"],
    )
    db.upsert(
        "theme_role_daily",
        _roles(),
        ["date", "theme_id", "code", "name", "role", "role_rank", "proxy", "metrics_json",
         "cycle_id", "cycle_start_date", "role_event"],
    )
    db.upsert(
        "theme_dragon_daily",
        _dragons(),
        ["date", "code", "theme_id", "dragon_type", "boards", "cycle_id", "cycle_start_date"],
    )
    db.upsert("trade_calendar", pd.DataFrame({"date": DATES}), ["date"])


def test_rebuild_catchup_pool_idempotent(tmp_db):
    _seed(tmp_db)
    start, end = DATES[0], DATES[-1]
    first = rebuild_catchup_pool(tmp_db, start, end, warmup_days=10)
    count_first = tmp_db.count("theme_catchup_daily")
    second = rebuild_catchup_pool(tmp_db, start, end, warmup_days=10)
    count_second = tmp_db.count("theme_catchup_daily")
    assert first == second
    assert count_first == count_second
    assert first["rows"] > 0


def test_rebuild_catchup_pool_empty(tmp_db):
    result = rebuild_catchup_pool(tmp_db, "2024-06-01", "2024-06-28")
    assert result == {"rows": 0, "dates": 0}
    assert tmp_db.count("theme_catchup_daily") == 0
