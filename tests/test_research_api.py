"""研究接口：赚钱效应、叠加序列、主线/双龙与题材分组。"""

from __future__ import annotations

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from qd.api.app import create_app
from qd.store.db import Database

DATES = ["2024-06-24", "2024-06-25", "2024-06-26", "2024-06-27", "2024-06-28"]
LATEST = DATES[-1]
THEME_NAME = "光模块"
THEME_ID = "BK1128"


def _seed(db: Database) -> None:
    market_rows = []
    for index, day in enumerate(DATES):
        market_rows.append({
            "date": day,
            "zt_count": 20 + index,
            "dt_count": 3,
            "prev_zt_avg_ret": 0.01 + index * 0.001,
            "prev_zt_median_ret": 0.008,
            "promotion_rate_all": 0.3,
            # 首日无样本，验证 NULL → null
            "promotion_1to2": None if index == 0 else 0.4,
            "promotion_2to3": 0.25,
            "promotion_3to4plus": 0.1,
            "first_board_premium": 0.02,
            "prev_broken_repair_rate": 0.15,
            "limit_amount_ratio": 0.12,
            "index_ret": 0.005 * index,
            "reason_regime": "主升",
            "reason_mainline_theme": THEME_NAME,
        })
    db.upsert("market_daily", pd.DataFrame(market_rows), list(market_rows[0]))

    bars = []
    for index, day in enumerate(DATES):
        bars.append({"code": "sh000001", "date": day, "close": 3000.0 + index * 30.0})
    db.upsert("index_bars", pd.DataFrame(bars), ["code", "date", "close"])

    strength = [
        {
            "date": day,
            "theme_id": THEME_ID,
            "theme_name": THEME_NAME,
            "zt_count": 3 + index,
            "max_board": 2 + index,
            "index_close": 1000.0 + index * 10.0,
            "leader_code": "600001",
            "confidence": "exact",
            "persistence": 8 if day == LATEST else 3,
            "leader_mode": "双龙头",
            "cycle_leader_code": "600001",
            "cycle_leader_name": "甲",
            "cycle_leader_peak_boards": 4,
            "leader_reg_state": "重点监控" if day == LATEST else "正常",
            "anchor_health": "监管观察",
        }
        for index, day in enumerate(DATES)
    ]
    db.upsert(
        "theme_strength_daily",
        pd.DataFrame(strength),
        ["date", "theme_id", "theme_name", "zt_count", "max_board", "index_close",
         "leader_code", "confidence", "persistence", "leader_mode", "cycle_leader_code",
         "cycle_leader_name", "cycle_leader_peak_boards", "leader_reg_state", "anchor_health"],
    )

    closes = {
        "600001": [10.0, 10.5, 11.0, 11.5, 12.0],
        "600002": [20.0, 20.2, 20.4, 20.6, 20.8],
        "600003": [8.0, 8.1, 8.2, 8.3, 8.4],
    }
    daily = [
        {"code": code, "date": day, "close": values[index]}
        for code, values in closes.items()
        for index, day in enumerate(DATES)
    ]
    db.upsert("daily_bars", pd.DataFrame(daily), ["code", "date", "close"])

    features = []
    boards_by_day = {
        "2024-06-26": {"600001": (2, True, False), "600002": (0, False, True),
                       "600003": (1, True, False)},
        "2024-06-27": {"600001": (3, True, False), "600002": (0, False, False),
                       "600003": (1, True, False)},
        "2024-06-28": {"600001": (4, True, False), "600002": (2, True, False),
                       "600003": (1, True, False)},
    }
    names = {"600001": "甲", "600002": "乙", "600003": "丙"}
    for day, mapping in boards_by_day.items():
        for code, (boards, is_zt, is_broken) in mapping.items():
            features.append({
                "date": day, "code": code, "name": names[code],
                "boards": boards, "is_zt": is_zt, "is_broken": is_broken,
            })
    db.upsert(
        "stock_daily_features",
        pd.DataFrame(features),
        ["date", "code", "name", "boards", "is_zt", "is_broken"],
    )

    roles = [
        {"date": "2024-06-27", "theme_id": THEME_ID, "code": "600001", "name": "甲",
         "role": "前排/空间龙", "role_rank": 1},
        {"date": "2024-06-27", "theme_id": THEME_ID, "code": "600002", "name": "乙",
         "role": "补涨", "role_rank": 1},
        {"date": "2024-06-28", "theme_id": THEME_ID, "code": "600001", "name": "甲",
         "role": "前排/空间龙", "role_rank": 1},
        {"date": "2024-06-28", "theme_id": THEME_ID, "code": "600002", "name": "乙",
         "role": "补涨", "role_rank": 1},
        {"date": "2024-06-28", "theme_id": THEME_ID, "code": "600003", "name": "丙",
         "role": "情绪先锋", "role_rank": 1},
    ]
    db.upsert(
        "theme_role_daily",
        pd.DataFrame(roles),
        ["date", "theme_id", "code", "name", "role", "role_rank"],
    )

    lifecycle = [
        {"date": "2024-06-27", "code": "600001", "name": "甲", "theme_id": THEME_ID,
         "theme_name": THEME_NAME, "role": "前排/空间龙", "state": "二波启动",
         "money_score": 0.8, "sector_score": 0.7,
         "quadrant": "money_strong_sector_strong", "anomaly_headroom": 0.4,
         "anomaly_state": "normal"},
        {"date": LATEST, "code": "600001", "name": "甲", "theme_id": THEME_ID,
         "theme_name": THEME_NAME, "role": "前排/空间龙", "state": "加速",
         "money_score": 0.9, "sector_score": 0.8,
         "quadrant": "money_strong_sector_strong", "anomaly_headroom": 0.3,
         "anomaly_state": "normal"},
        {"date": LATEST, "code": "600002", "name": "乙", "theme_id": THEME_ID,
         "theme_name": THEME_NAME, "role": "补涨", "state": "确认",
         "money_score": 0.5, "sector_score": 0.6,
         "quadrant": "money_weak_sector_strong", "anomaly_headroom": 0.2,
         "anomaly_state": "cooling"},
    ]
    db.upsert(
        "leader_lifecycle_daily",
        pd.DataFrame(lifecycle),
        ["date", "code", "name", "theme_id", "theme_name", "role", "state",
         "money_score", "sector_score", "quadrant", "anomaly_headroom", "anomaly_state"],
    )

    mainline = [
        {"date": LATEST, "theme_id": THEME_ID, "theme_name": THEME_NAME, "tier": "主线",
         "score": 92.0, "percentile": 0.98, "zt_count": 5, "max_board": 4,
         "rs_5d": 3.2, "confidence": "high"},
        {"date": LATEST, "theme_id": "BK1130", "theme_name": "算力", "tier": "轮动",
         "score": 70.0, "percentile": 0.85, "zt_count": 3, "max_board": 2,
         "rs_5d": 1.5, "confidence": "medium"},
        {"date": LATEST, "theme_id": "BK1140", "theme_name": "机器人", "tier": "一日游",
         "score": 55.0, "percentile": 0.6, "zt_count": 2, "max_board": 1,
         "rs_5d": 0.5, "confidence": "low"},
    ]
    db.upsert(
        "theme_mainline_daily",
        pd.DataFrame(mainline),
        ["date", "theme_id", "theme_name", "tier", "score", "percentile", "zt_count",
         "max_board", "rs_5d", "confidence"],
    )

    identities = [
        {"date": LATEST, "theme_id": THEME_ID, "theme_name": THEME_NAME, "code": "600001",
         "name": "甲", "identities": '["总龙", "先于", "绕异动"]', "primary_identity": "总龙",
         "is_early": True, "is_cross": False, "is_anomaly_ok": True, "leader_state": "确认",
         "reg_state": "重点监控", "is_black_room": True, "black_room_until": "2024-07-05",
         "trade_forbidden": True, "cycle_peak_boards": 4, "cycle_zt_count": 4,
         "cycle_dt_count": 1, "cycle_dt_pre_reg": 0, "is_arbitrage": False,
         "appear_date": "2024-06-24", "appear_phase": "启动期", "is_supplement": False,
         "is_launch_leader": True, "anchor_health": "监管观察",
         "next_zt_severe": True, "next_zt_reason": "明日涨停将触发第3次同向异动"},
        {"date": LATEST, "theme_id": THEME_ID, "theme_name": THEME_NAME, "code": "600002",
         "name": "乙", "identities": '["补涨龙"]', "primary_identity": "补涨龙",
         "is_early": False, "is_cross": False, "is_anomaly_ok": False, "leader_state": "候选",
         "reg_state": "正常", "is_black_room": False, "black_room_until": "",
         "trade_forbidden": False, "cycle_peak_boards": 2, "cycle_zt_count": 2,
         "cycle_dt_count": 0, "cycle_dt_pre_reg": 0, "is_arbitrage": False,
         "appear_date": "2024-06-27", "appear_phase": "延续期", "is_supplement": True,
         "is_launch_leader": False, "anchor_health": "监管观察",
         "next_zt_severe": False, "next_zt_reason": ""},
        {"date": LATEST, "theme_id": THEME_ID, "theme_name": THEME_NAME, "code": "600003",
         "name": "丙", "identities": '["情绪先锋", "伴生"]', "primary_identity": "情绪先锋",
         "is_early": False, "is_cross": False, "is_anomaly_ok": False, "leader_state": "",
         "reg_state": "正常", "is_black_room": False, "black_room_until": "",
         "trade_forbidden": False, "cycle_peak_boards": 1, "cycle_zt_count": 1,
         "cycle_dt_count": 0, "cycle_dt_pre_reg": 0, "is_arbitrage": False,
         "appear_date": "2024-06-24", "appear_phase": "启动期", "is_supplement": False,
         "is_launch_leader": False, "anchor_health": "",
         "next_zt_severe": False, "next_zt_reason": ""},
    ]
    db.upsert(
        "stock_identity_daily",
        pd.DataFrame(identities),
        ["date", "theme_id", "theme_name", "code", "name", "identities", "primary_identity",
         "is_early", "is_cross", "is_anomaly_ok", "leader_state", "reg_state", "is_black_room",
         "black_room_until", "trade_forbidden", "cycle_peak_boards", "cycle_zt_count",
         "cycle_dt_count", "cycle_dt_pre_reg", "is_arbitrage", "appear_date", "appear_phase",
         "is_supplement", "is_launch_leader", "anchor_health", "next_zt_severe",
         "next_zt_reason"],
    )

    ends = [{
        "date": LATEST, "theme_id": "BK1130", "theme_name": "算力",
        "end_date": LATEST, "end_reason": "龙头双跌停", "exit_only_until": "2024-07-05",
    }]
    db.upsert(
        "theme_end_daily",
        pd.DataFrame(ends),
        ["date", "theme_id", "theme_name", "end_date", "end_reason", "exit_only_until"],
    )

    dragons = [
        {"date": LATEST, "theme_id": THEME_ID, "theme_name": THEME_NAME, "dragon_type": "总龙",
         "code": "600001", "name": "甲", "role": "前排/空间龙", "boards": 4,
         "score": 88.5, "leader_state": "确认",
         "score_json": '{"boards": 25, "rs": 20, "drive": 15, "defense": 8, "support": 12}'},
        {"date": LATEST, "theme_id": THEME_ID, "theme_name": THEME_NAME, "dragon_type": "板块龙",
         "code": "600002", "name": "乙", "role": "补涨", "boards": 2,
         "score": 61.0, "leader_state": "候选", "score_json": "{}"},
    ]
    db.upsert(
        "theme_dragon_daily",
        pd.DataFrame(dragons),
        ["date", "theme_id", "theme_name", "dragon_type", "code", "name", "role", "boards",
         "score", "leader_state", "score_json"],
    )


def _client(tmp_path, monkeypatch, *, seed: bool) -> TestClient:
    db = Database(str(tmp_path / "research.duckdb"))
    db.init_schema()
    if seed:
        _seed(db)
    monkeypatch.setattr("qd.api.routes_research.get_database", lambda: db)
    monkeypatch.setattr("qd.api.deps.get_database", lambda: db)
    return TestClient(create_app())


@pytest.fixture()
def seeded_client(tmp_path, monkeypatch):
    return _client(tmp_path, monkeypatch, seed=True)


@pytest.fixture()
def empty_client(tmp_path, monkeypatch):
    return _client(tmp_path, monkeypatch, seed=False)


# ---------------------------------------------------------------------------
# Task 14：赚钱效应
# ---------------------------------------------------------------------------
def test_money_effect_returns_recent_ascending(seeded_client):
    resp = seeded_client.get("/api/research/money-effect")
    assert resp.status_code == 200
    body = resp.json()
    assert body["date"] == LATEST
    assert len(body["items"]) == 5
    assert [item["date"] for item in body["items"]] == DATES

    first = body["items"][0]
    for field in (
        "date", "prev_zt_avg_ret", "prev_zt_median_ret", "promotion_rate_all",
        "promotion_1to2", "promotion_2to3", "promotion_3to4plus", "first_board_premium",
        "prev_broken_repair_rate", "limit_amount_ratio", "index_ret", "zt_count", "dt_count",
    ):
        assert field in first
    assert first["promotion_1to2"] is None  # 无样本 → null
    assert body["items"][-1]["promotion_1to2"] == 0.4


def test_money_effect_empty_degrades(empty_client):
    resp = empty_client.get("/api/research/money-effect")
    assert resp.status_code == 200
    assert resp.json() == {"items": [], "date": None}


# ---------------------------------------------------------------------------
# Task 15：叠加 K 线
# ---------------------------------------------------------------------------
def test_overlay_normalized_and_events(seeded_client):
    resp = seeded_client.get(
        "/api/research/overlay",
        params={"date": LATEST, "theme": THEME_NAME,
                "codes": "600002,600003", "window": 3},
    )
    assert resp.status_code == 200
    body = resp.json()
    window_dates = DATES[-3:]
    assert body["base_date"] == window_dates[0]
    assert body["window"] == 3

    keys = [series["key"] for series in body["series"]]
    assert keys == ["index", "theme", "leader", "candidate", "candidate"]

    for series in body["series"]:
        assert [point["date"] for point in series["points"]] == window_dates
        assert series["points"][0]["value"] == pytest.approx(100.0, abs=1e-6)

    event_types = {(event["date"], event["code"], event["type"]) for event in body["events"]}
    assert ("2024-06-26", "600003", "首板") in event_types
    assert ("2024-06-26", "600002", "断板") in event_types
    assert ("2024-06-27", "600002", "补涨") in event_types
    assert ("2024-06-27", "600001", "二波") in event_types

    for event in body["events"]:
        for field in ("date", "code", "type", "label", "role", "lifecycle_state",
                      "money_score", "sector_score"):
            assert field in event


def test_overlay_missing_gaps_are_null_not_zero(seeded_client):
    resp = seeded_client.get(
        "/api/research/overlay",
        params={"date": LATEST, "theme": "不存在的题材", "codes": "999999", "window": 3},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["events"] == []
    for series in body["series"]:
        if series["key"] == "index":
            continue
        assert all(point["value"] is None for point in series["points"])


def test_overlay_empty_db_degrades(empty_client):
    resp = empty_client.get("/api/research/overlay")
    assert resp.status_code == 200
    body = resp.json()
    assert body["base_date"] == ""
    assert body["events"] == []
    assert all(series["points"] == [] for series in body["series"])


# ---------------------------------------------------------------------------
# Task 16：主线与双龙
# ---------------------------------------------------------------------------
def test_mainline_default_filters_weak(seeded_client):
    resp = seeded_client.get("/api/research/mainline", params={"date": LATEST})
    assert resp.status_code == 200
    body = resp.json()
    assert body["date"] == LATEST
    assert body["regime"] == "主升"
    assert body["mainline_theme"] == THEME_NAME
    assert [item["theme_name"] for item in body["mainlines"]] == [THEME_NAME, "算力"]
    assert body["mainlines"][0]["tier"] == "主线"
    for field in ("theme_name", "tier", "score", "percentile", "zt_count", "max_board",
                  "rs_5d", "confidence", "leader_mode", "cycle_leader_code",
                  "cycle_leader_name", "anchor_health"):
        assert field in body["mainlines"][0]
    assert body["mainlines"][0]["leader_mode"] == "双龙头"
    assert body["mainlines"][0]["anchor_health"] == "监管观察"

    types = {item["dragon_type"] for item in body["dragons"]}
    assert types == {"总龙", "板块龙"}
    assert body["dragons"][0]["code"] == "600001"
    assert body["dragons"][0]["dragon_type"] == "总龙"
    for field in ("code", "name", "theme_name", "role", "dragon_type", "state", "boards",
                  "money_score", "sector_score", "quadrant", "anomaly_headroom",
                  "anomaly_state"):
        assert field in body["dragons"][0]


def test_mainline_include_weak_returns_all(seeded_client):
    resp = seeded_client.get(
        "/api/research/mainline", params={"date": LATEST, "include_weak": "true"}
    )
    assert resp.status_code == 200
    names = [item["theme_name"] for item in resp.json()["mainlines"]]
    # 已终结题材排在最后，其余仍按分数降序
    assert names == [THEME_NAME, "机器人", "算力"]


def test_mainline_empty_degrades(empty_client):
    resp = empty_client.get("/api/research/mainline")
    assert resp.status_code == 200
    body = resp.json()
    assert body["date"] is None
    assert body["mainlines"] == []
    assert body["dragons"] == []


# ---------------------------------------------------------------------------
# Task 17：题材分组
# ---------------------------------------------------------------------------
def test_theme_groups_default_and_include_weak(seeded_client):
    resp = seeded_client.get("/api/research/theme-groups", params={"date": LATEST})
    assert resp.status_code == 200
    body = resp.json()
    assert body["date"] == LATEST
    assert [group["theme_name"] for group in body["groups"]] == [THEME_NAME]

    theme_group = body["groups"][0]
    for field in ("theme_name", "tier", "score", "zt_count", "max_board", "stocks",
                  "leader_mode", "cycle_leader_code", "cycle_leader_name",
                  "cycle_leader_peak_boards", "leader_reg_state", "anchor_health"):
        assert field in theme_group
    assert theme_group["leader_mode"] == "双龙头"
    assert theme_group["cycle_leader_code"] == "600001"
    assert theme_group["cycle_leader_peak_boards"] == 4
    assert theme_group["anchor_health"] == "监管观察"
    assert [stock["code"] for stock in theme_group["stocks"]] == ["600003", "600001", "600002"]
    leader = next(stock for stock in theme_group["stocks"] if stock["code"] == "600001")
    for field in ("code", "name", "role", "boards", "money_score", "sector_score",
                  "quadrant", "lifecycle_state", "reg_state", "is_black_room",
                  "cycle_peak_boards", "appear_phase", "is_supplement",
                  "next_zt_severe", "next_zt_reason"):
        assert field in leader
    assert leader["boards"] == 4
    assert leader["lifecycle_state"] == "加速"
    assert leader["reg_state"] == "重点监控"
    assert leader["is_black_room"] is True
    assert leader["cycle_peak_boards"] == 4
    assert leader["appear_phase"] == "启动期"
    assert leader["is_supplement"] is False
    assert leader["next_zt_severe"] is True
    assert "同向异动" in leader["next_zt_reason"]

    supplement = next(stock for stock in theme_group["stocks"] if stock["code"] == "600002")
    assert supplement["appear_phase"] == "延续期"
    assert supplement["is_supplement"] is True

    weak = seeded_client.get(
        "/api/research/theme-groups", params={"date": LATEST, "include_weak": "true"}
    )
    assert [group["theme_name"] for group in weak.json()["groups"]] == [
        THEME_NAME, "机器人", "算力",
    ]


def test_theme_groups_empty_degrades(empty_client):
    resp = empty_client.get("/api/research/theme-groups")
    assert resp.status_code == 200
    assert resp.json() == {"date": None, "groups": []}


# ---------------------------------------------------------------------------
# Task 6：定位、持续性与题材终结展示
# ---------------------------------------------------------------------------
def test_mainline_identity_persistence_and_end_fields(seeded_client):
    resp = seeded_client.get(
        "/api/research/mainline", params={"date": LATEST, "include_weak": "true"}
    )
    assert resp.status_code == 200
    body = resp.json()

    lead = body["mainlines"][0]
    assert lead["theme_name"] == THEME_NAME
    assert lead["persistence"] == 8
    assert lead["ended"] is False
    assert lead["end_date"] == ""
    assert lead["end_reason"] == ""

    core = next(stock for stock in lead["core"] if stock["code"] == "600001")
    assert core["identities"] == ["总龙", "先于", "绕异动"]
    assert core["primary_identity"] == "总龙"
    assert core["is_early"] is True
    assert core["is_cross"] is False
    assert core["is_anomaly_ok"] is True
    assert core["leader_state"] == "确认"
    assert core["next_zt_severe"] is True
    assert "同向异动" in core["next_zt_reason"]

    ended = next(item for item in body["mainlines"] if item["theme_name"] == "算力")
    assert ended["ended"] is True
    assert ended["end_date"] == LATEST
    assert ended["end_reason"] == "龙头双跌停"

    dragon = next(item for item in body["dragons"] if item["dragon_type"] == "总龙")
    assert dragon["score"] == pytest.approx(88.5)
    assert dragon["leader_state"] == "确认"
    assert dragon["score_parts"]["boards"] == 25
    assert dragon["score_parts"]["support"] == 12
    assert dragon["identities"] == ["总龙", "先于", "绕异动"]
    assert dragon["primary_identity"] == "总龙"

    assert body["relations"], "主线内应输出关系链"
    chain = body["relations"][0]["chain"]
    assert any(item.get("primary_identity") for item in chain)


def test_theme_groups_persistence_identity_and_end_fields(seeded_client):
    resp = seeded_client.get(
        "/api/research/theme-groups", params={"date": LATEST, "include_weak": "true"}
    )
    assert resp.status_code == 200
    groups = resp.json()["groups"]
    assert [group["theme_name"] for group in groups] == [THEME_NAME, "机器人", "算力"]

    lead = groups[0]
    assert lead["persistence"] == 8
    assert lead["persistence_label"] == "长周期"
    assert lead["ended"] is False

    leader = next(stock for stock in lead["stocks"] if stock["code"] == "600001")
    assert leader["identities"] == ["总龙", "先于", "绕异动"]
    assert leader["primary_identity"] == "总龙"
    assert leader["is_early"] is True
    assert leader["is_anomaly_ok"] is True
    assert leader["leader_state"] == "确认"

    ended = groups[-1]
    assert ended["theme_name"] == "算力"
    assert ended["ended"] is True
    assert ended["end_date"] == LATEST
