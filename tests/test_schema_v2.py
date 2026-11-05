"""v2 数据模型建表、幂等升级与主键覆盖测试。"""

from __future__ import annotations

import duckdb
import pandas as pd
import pytest

from qd.store.db import Database

# 每张新表：主键列、首行（非主键字段）、第二行的主键、覆盖时修改的字段
CASES = [
    {
        "table": "stock_limit_reason",
        "pk": {"date": "2024-01-02", "code": "600001"},
        "extra": {
            "name": "甲",
            "reason_raw": "机器人+首板",
            "reason_tags": "机器人,首板",
            "primary_theme_id": "BK0001",
            "primary_theme_name": "机器人概念",
            "source": "test",
            "confidence": "high",
            "seal_amount": 1.2e8,
            "first_seal_time": "09:35:00",
            "last_seal_time": "14:55:00",
            "open_count": 1,
            "boards": 1,
            "boards_desc": "首板",
            "limit_type": "涨停",
            "seal_success_rate": 0.8,
            "float_market_cap": 5e9,
            "turnover_rate": 8.5,
            "fetched_at": "2024-01-02T16:00:00",
        },
        "other_pk": {"date": "2024-01-02", "code": "600002"},
        "change": {"name": "甲改", "boards": 2},
    },
    {
        "table": "theme_taxonomy",
        "pk": {"theme_id": "BK0001"},
        "extra": {
            "theme_name": "机器人概念",
            "level": "concept",
            "parent_id": "",
            "is_style": False,
            "specificity": 0.9,
            "aliases": "机器人,人形机器人",
            "updated_at": "2024-01-02T16:00:00",
        },
        "other_pk": {"theme_id": "BK0002"},
        "change": {"theme_name": "机器人概念(改)"},
    },
    {
        "table": "theme_strength_daily",
        "pk": {"date": "2024-01-02", "theme_id": "BK0001"},
        "extra": {
            "theme_name": "机器人概念",
            "theme_level": "concept",
            "zt_count": 3,
            "broken_count": 1,
            "max_board": 2,
            "zt_1": 2,
            "zt_2": 1,
            "zt_3": 0,
            "zt_4plus": 0,
            "zt_1_ratio": 0.667,
            "theme_amount": 3.5e8,
            "breadth_up": 10,
            "breadth_down": 2,
            "index_close": 1234.5,
            "index_pct": 1.25,
            "rs_5d": 2.1,
            "rs_10d": 3.2,
            "rs_20d": 4.3,
            "heat": 88.5,
            "heat_pct": 0.92,
            "leader_code": "600001",
            "leader_boards": 2,
            "leader_seal": 1.5e8,
            "leader_broken": False,
            "divergence_flag": False,
            "persistence": 2,
            "confidence": "high",
            "evidence_json": '{"zt":3}',
        },
        "other_pk": {"date": "2024-01-02", "theme_id": "BK0002"},
        "change": {"zt_count": 5, "heat": 91.0},
    },
    {
        "table": "theme_membership_daily",
        "pk": {"date": "2024-01-02", "code": "600001", "theme_id": "BK0001"},
        "extra": {
            "theme_name": "机器人概念",
            "membership_type": "concept",
            "confirmed": True,
            "role": "leader",
            "confidence": "high",
        },
        "other_pk": {"date": "2024-01-02", "code": "600002", "theme_id": "BK0001"},
        "change": {"role": "follower", "confirmed": False},
    },
    {
        "table": "theme_role_daily",
        "pk": {"date": "2024-01-02", "theme_id": "BK0001", "code": "600001"},
        "extra": {
            "name": "甲",
            "role": "leader",
            "role_rank": 1,
            "proxy": False,
            "metrics_json": '{"money":0.8}',
        },
        "other_pk": {"date": "2024-01-02", "theme_id": "BK0001", "code": "600002"},
        "change": {"role_rank": 2, "proxy": True},
    },
    {
        "table": "theme_mainline_daily",
        "pk": {"date": "2024-01-02", "theme_id": "BK0001"},
        "extra": {
            "theme_name": "机器人概念",
            "tier": "mainline",
            "score": 82.5,
            "percentile": 0.95,
            "one_day_flag": False,
            "zt_count": 3,
            "max_board": 2,
            "rs_5d": 2.1,
            "confidence": "high",
            "evidence_json": '{"score":82.5}',
        },
        "other_pk": {"date": "2024-01-02", "theme_id": "BK0002"},
        "change": {"tier": "secondary", "score": 60.0},
    },
    {
        "table": "leader_lifecycle_daily",
        "pk": {"date": "2024-01-02", "code": "600001", "theme_id": "BK0001"},
        "extra": {
            "name": "甲",
            "theme_name": "机器人概念",
            "role": "leader",
            "state": "climax",
            "stage_days": 3,
            "money_score": 0.85,
            "sector_score": 0.7,
            "quadrant": "money_strong_sector_strong",
            "anomaly_headroom": 0.4,
            "anomaly_state": "normal",
            "evidence_json": '{"state":"climax"}',
        },
        "other_pk": {"date": "2024-01-02", "code": "600002", "theme_id": "BK0001"},
        "change": {"state": "divergence", "stage_days": 4},
    },
]

V2_TABLES = [case["table"] for case in CASES]

REASON_COLUMNS = ["reason_mainline_theme", "reason_regime", "reason_confidence"]


def _frame(pk: dict, extra: dict) -> pd.DataFrame:
    return pd.DataFrame([{**pk, **extra}])


def test_init_schema_idempotent_and_creates_v2_tables(tmp_path):
    db = Database(str(tmp_path / "v2.duckdb"))
    db.init_schema()
    db.init_schema()

    tables = set(db.query("SELECT table_name FROM duckdb_tables()")["table_name"].astype(str))
    for table in V2_TABLES:
        assert table in tables
        assert db.count(table) == 0


def test_market_daily_fresh_schema_has_reason_columns(tmp_path):
    db = Database(str(tmp_path / "fresh.duckdb"))
    db.init_schema()
    columns = set(
        db.query("SELECT column_name FROM duckdb_columns() WHERE table_name = 'market_daily'")[
            "column_name"
        ].astype(str)
    )
    for column in REASON_COLUMNS:
        assert column in columns


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["table"])
def test_upsert_overrides_on_primary_key(tmp_path, case):
    db = Database(str(tmp_path / f"{case['table']}.duckdb"))
    db.init_schema()

    first = {**case["pk"], **case["extra"]}
    db.upsert(case["table"], _frame(case["pk"], case["extra"]))
    assert db.count(case["table"]) == 1

    db.upsert(case["table"], _frame(case["other_pk"], case["extra"]))
    assert db.count(case["table"]) == 2

    changed = {**first, **case["change"]}
    db.upsert(case["table"], pd.DataFrame([changed]))
    assert db.count(case["table"]) == 2

    pk_cols = list(case["pk"])
    condition = " AND ".join(f"{column} = ?" for column in pk_cols)
    rows = db.query(
        f"SELECT * FROM {case['table']} WHERE {condition}", list(case["pk"].values())
    )
    assert len(rows) == 1
    for column, expected in case["change"].items():
        assert rows.iloc[0][column] == expected


def test_market_daily_legacy_upgrade_adds_reason_columns(tmp_path):
    path = str(tmp_path / "legacy.duckdb")
    with duckdb.connect(path) as conn:
        conn.execute("CREATE TABLE market_daily (date VARCHAR PRIMARY KEY)")

    db = Database(path)
    db.init_schema()

    columns = set(
        db.query("SELECT column_name FROM duckdb_columns() WHERE table_name = 'market_daily'")[
            "column_name"
        ].astype(str)
    )
    for column in REASON_COLUMNS:
        assert column in columns

    db.init_schema()
    columns_again = set(
        db.query("SELECT column_name FROM duckdb_columns() WHERE table_name = 'market_daily'")[
            "column_name"
        ].astype(str)
    )
    assert columns_again == columns
