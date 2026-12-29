"""板块研究 API：周期列表、历史序列、轮动矩阵与龙头/补涨。"""

from __future__ import annotations

import json
from urllib.parse import quote

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from qd.api import deps
from qd.api.app import create_app
from qd.config import load_config

DATES = [
    "2024-12-24", "2024-12-25", "2024-12-26",
    "2024-12-27", "2024-12-30", "2024-12-31",
]
DAY = DATES[-1]
INSUFFICIENT = "数据不足"

THEME_COLS = [
    "date", "theme", "theme_code", "theme_source", "quality",
    "zt_count", "broken_count", "max_board", "avg_board",
    "zt_1", "zt_2", "zt_3", "zt_4plus", "zt_1_ratio",
    "theme_days", "theme_state", "leader_code", "leader_boards",
    "assist_count", "heat", "divergence_flag", "prev_zt_count",
    "cycle_stage", "cycle_score", "cycle_days", "confidence",
    "heat_pct", "rs_5d", "rs_10d", "rs_20d", "leader_state",
    "catch_up_count", "theme_amount", "breadth_up", "breadth_down",
    "index_close", "index_pct", "evidence_json",
]
STOCK_COLS = [
    "date", "code", "name", "close", "pct_chg", "amount", "turnover", "boards",
    "is_zt", "is_dt", "is_broken", "is_one_word", "is_st",
    "theme", "theme_primary", "industry", "theme_source",
]
MEMBER_COLS = ["code", "theme_code", "theme_name", "source", "is_primary", "quality", "as_of"]
MARKET_COLS = ["date", "concept_regime", "concept_mainline_theme", "concept_rotation_flag"]

STAGE_SEQ = {
    "机器人概念": ["启动", "启动", "发酵", "发酵", "高潮", "高潮"],
    "人工智能": ["冰点", "启动", "发酵", "发酵", "发酵", "发酵"],
    "半导体概念": ["高潮", "分歧", "退潮", "退潮", "退潮", "退潮"],
    "新概念": [INSUFFICIENT] * 6,
}
ZT_SEQ = {
    "机器人概念": [2, 3, 5, 6, 8, 8],
    "人工智能": [1, 2, 3, 4, 5, 5],
    "半导体概念": [7, 6, 5, 4, 4, 4],
    "新概念": [2, 2, 2, 2, 3, 3],
}
HEAT_SEQ = {
    "机器人概念": [50, 60, 75, 85, 92, 95],
    "人工智能": [20, 35, 55, 68, 76, 80],
    "半导体概念": [96, 80, 62, 52, 48, 46],
    "新概念": [15, 15, 15, 15, 18, 18],
}
HEAT_PCT_SEQ = {
    "机器人概念": [0.3, 0.4, 0.6, 0.75, 0.9, 0.92],
    "人工智能": [0.1, 0.2, 0.4, 0.55, 0.7, 0.7],
    "半导体概念": [0.85, 0.7, 0.5, 0.4, 0.4, 0.4],
    "新概念": [0.1, 0.1, 0.1, 0.1, 0.12, 0.12],
}
CODES = {
    "机器人概念": ("BK1090", "600001", 5),
    "人工智能": ("BK0800", "600010", 3),
    "半导体概念": ("BK1030", "600020", 1),
    "新概念": ("BK9999", "", 0),
}

PRICE_PATHS = {
    "600001": [10.0, 10.5, 11.0, 12.0, 13.0, 14.0],
    "600002": [10.0, 10.0, 10.0, 10.0, 10.0, 11.0],
    "600003": [11.0, 11.0, 11.0, 11.0, 11.0, 12.0],
    "600004": [9.0, 9.0, 9.0, 9.0, 9.0, 9.9],
    "300009": [12.0, 12.0, 12.0, 12.0, 12.0, 13.2],
    "600010": [8.0, 8.0, 8.0, 8.0, 8.0, 9.0],
    "600020": [7.0, 7.0, 7.0, 7.0, 7.0, 7.7],
}


@pytest.fixture()
def client(tmp_path, monkeypatch):
    cfg = load_config()
    cfg["app"]["db_path"] = str(tmp_path / "theme_cycle.duckdb")
    monkeypatch.setattr("qd.api.deps.load_config", lambda: cfg)
    deps.get_config.cache_clear()
    deps._READY.clear()
    try:
        yield TestClient(create_app())
    finally:
        deps.get_config.cache_clear()
        deps._READY.clear()


def _cycle_days(stages: list[str], index: int) -> int:
    count = 1
    for i in range(index - 1, -1, -1):
        if stages[i] == stages[index]:
            count += 1
        else:
            break
    return count


def _seed():
    db = deps.get_database()

    market = pd.DataFrame(
        [
            {
                "date": day,
                "concept_regime": "轮动",
                "concept_mainline_theme": "机器人概念",
                "concept_rotation_flag": True,
            }
            for day in DATES
        ],
        columns=MARKET_COLS,
    )

    themes = []
    for name, (code, leader, leader_boards) in CODES.items():
        stages = STAGE_SEQ[name]
        for i, day in enumerate(DATES):
            zt = ZT_SEQ[name][i]
            themes.append({
                "date": day,
                "theme": name,
                "theme_code": code,
                "theme_source": "concept",
                "quality": "current_approx",
                "zt_count": zt,
                "broken_count": 1 if stages[i] in ("分歧", "退潮") else 0,
                "max_board": leader_boards if i >= 4 else max(1, leader_boards - 1),
                "avg_board": 1.5,
                "zt_1": max(0, zt - 1),
                "zt_2": 1,
                "zt_3": 1 if leader_boards >= 3 else 0,
                "zt_4plus": 1 if leader_boards >= 4 else 0,
                "zt_1_ratio": 0.5,
                "theme_days": 5,
                "theme_state": "大主线" if name == "机器人概念" else "普通",
                "leader_code": leader,
                "leader_boards": leader_boards,
                "assist_count": max(0, zt - 2),
                "heat": HEAT_SEQ[name][i],
                "divergence_flag": stages[i] == "分歧",
                "prev_zt_count": ZT_SEQ[name][max(0, i - 1)],
                "cycle_stage": stages[i],
                "cycle_score": 90 if name == "机器人概念" else 80,
                "cycle_days": _cycle_days(stages, i),
                "confidence": 0.8,
                "heat_pct": HEAT_PCT_SEQ[name][i],
                "rs_5d": 4.2 if name == "机器人概念" else 1.0,
                "rs_10d": 6.1 if name == "机器人概念" else 2.0,
                "rs_20d": 9.3 if name == "机器人概念" else 3.0,
                "leader_state": "涨停",
                "catch_up_count": max(0, zt - 1),
                "theme_amount": 1.2e10,
                "breadth_up": max(1, zt * 4),
                "breadth_down": 3,
                "index_close": 100 + i * (2 if name == "机器人概念" else 1),
                "index_pct": 2.1 if name == "机器人概念" else 0.8,
                "evidence_json": json.dumps({"zt_count": zt, "max_board": leader_boards}, ensure_ascii=False),
            })
    # 行业兜底行：不应出现在概念周期列表
    themes.append({
        "date": DAY, "theme": "机器人", "theme_code": "IND_机器人",
        "theme_source": "industry", "quality": "industry", "zt_count": 3,
        "broken_count": 1, "max_board": 2, "avg_board": 1.2, "zt_1": 2,
        "zt_2": 1, "zt_3": 0, "zt_4plus": 0, "zt_1_ratio": 0.67,
        "theme_days": 2, "theme_state": "小主线", "leader_code": "600001",
        "leader_boards": 2, "assist_count": 2, "heat": 60,
        "divergence_flag": False, "prev_zt_count": 2,
        "cycle_stage": "发酵", "cycle_score": 80, "cycle_days": 2,
        "confidence": 0.7, "heat_pct": 0.5, "rs_5d": 1.0, "rs_10d": 1.5,
        "rs_20d": 2.0, "leader_state": "涨停", "catch_up_count": 2,
        "theme_amount": 5e9, "breadth_up": 9, "breadth_down": 3,
        "index_close": 100, "index_pct": 1.0,
        "evidence_json": json.dumps({"source": "industry"}, ensure_ascii=False),
    })
    theme_frame = pd.DataFrame(themes, columns=THEME_COLS)

    stocks = []
    meta = {
        "600001": ("机器人龙头", "机器人", "机器人概念", 5, 10.0),
        "600002": ("机器人跟风", "机器人", "机器人概念", 1, 10.0),
        "600003": ("机器人二板", "机器人", "机器人概念", 2, 10.0),
        "600004": ("机器人补涨", "机器人", "机器人概念", 1, 6.0),
        "300009": ("创业机器人", "机器人", "机器人概念", 2, 20.0),
        "600010": ("智能龙头", "软件", "人工智能", 3, 10.0),
        "600020": ("半导体跟风", "半导体", "半导体概念", 1, 10.0),
    }
    for code, path in PRICE_PATHS.items():
        name, theme, primary, boards, pct = meta[code]
        for i, day in enumerate(DATES):
            stocks.append({
                "date": day,
                "code": code,
                "name": name,
                "close": path[i],
                "pct_chg": pct if day == DAY else 0.0,
                "amount": 2e8,
                "turnover": 3.0,
                "boards": boards if day == DAY else 0,
                "is_zt": (code != "600004") if day == DAY else False,
                "is_dt": False,
                "is_broken": False,
                "is_one_word": False,
                "is_st": False,
                "theme": theme,
                "theme_primary": primary,
                "industry": "通用设备",
                "theme_source": "industry",
            })
    stock_frame = pd.DataFrame(stocks, columns=STOCK_COLS)

    members = [
        {"code": code, "theme_code": CODES[primary][0], "theme_name": primary,
         "source": "eastmoney", "is_primary": code == CODES[primary][1],
         "quality": "snapshot", "as_of": DAY}
        for code, (_name, _theme, primary, _b, _p) in meta.items()
    ]
    member_frame = pd.DataFrame(members, columns=MEMBER_COLS)

    index = pd.DataFrame(
        [{"code": "sh000001", "date": day, "close": 3300.0 + i * 3.0} for i, day in enumerate(DATES)]
    )
    calendar = pd.DataFrame({"date": DATES})

    db.upsert("market_daily", market, MARKET_COLS)
    db.upsert("theme_daily", theme_frame, THEME_COLS)
    db.upsert("stock_daily_features", stock_frame, STOCK_COLS)
    db.upsert("stock_theme_membership", member_frame, MEMBER_COLS)
    db.upsert("index_bars", index, ["code", "date", "close"])
    db.upsert("trade_calendar", calendar, ["date"])


def _theme_path(name: str) -> str:
    return quote(name, safe="")


def test_cycle_stage_order_leader_and_counts(client):
    _seed()
    body = client.get(f"/api/themes/cycle?date={DAY}").json()
    assert body["available"] is True
    assert body["concept_regime"] == "轮动"
    assert body["concept_mainline_theme"] == "机器人概念"
    assert body["concept_rotation_flag"] is True

    stages = [item["cycle_stage"] for item in body["themes"]]
    assert stages == ["高潮", "发酵", "退潮"]
    first = body["themes"][0]
    assert first["theme"] == "机器人概念"
    assert first["theme_code"] == "BK1090"
    assert first["leader_name"] == "机器人龙头"
    assert first["leader_pct_chg"] == 10.0
    assert first["cycle_score"] == 90.0
    assert first["cycle_days"] == 2
    assert first["rs_5d"] == 4.2
    assert first["evidence"]["zt_count"] == 8
    assert body["stage_counts"] == {"高潮": 1, "发酵": 1, "退潮": 1}
    # 数据不足板块默认不返回
    assert all(item["cycle_stage"] != INSUFFICIENT for item in body["themes"])


def test_cycle_stage_filter_and_limit(client):
    _seed()
    body = client.get(f"/api/themes/cycle?date={DAY}&stage={quote('发酵')}").json()
    assert body["available"] is True
    assert [item["theme"] for item in body["themes"]] == ["人工智能"]
    # stage_counts 统计活跃板块全量，不受 stage 过滤影响
    assert body["stage_counts"]["高潮"] == 1

    limited = client.get(f"/api/themes/cycle?date={DAY}&limit=1").json()
    assert len(limited["themes"]) == 1
    assert limited["themes"][0]["theme"] == "机器人概念"

    insufficient = client.get(
        f"/api/themes/cycle?date={DAY}&stage={quote(INSUFFICIENT)}"
    ).json()
    assert [item["theme"] for item in insufficient["themes"]] == ["新概念"]


def test_cycle_empty_date(client):
    body = client.get("/api/themes/cycle?date=2020-01-02").json()
    assert body["date"] == "2020-01-02"
    assert body["available"] is False
    assert body["themes"] == []
    assert body["stage_counts"] == {}

    # 非法日期不抛 500，按空数据处理
    bad = client.get("/api/themes/cycle?date=not-a-date")
    assert bad.status_code == 200
    assert bad.json()["available"] is False


def test_history_by_name_and_code(client):
    _seed()
    name_body = client.get(
        f"/api/themes/{_theme_path('机器人概念')}/history?end={DAY}"
    ).json()
    assert name_body["available"] is True
    assert name_body["theme"] == "机器人概念"
    assert name_body["theme_code"] == "BK1090"
    assert len(name_body["rows"]) == len(DATES)
    assert name_body["rows"][0]["date"] == DATES[0]
    assert name_body["rows"][-1]["cycle_stage"] == "高潮"
    assert name_body["rows"][-1]["index_close"] is not None
    assert len(name_body["market_index"]) == len(DATES)
    assert name_body["market_index"][0]["close"] == 3300.0

    code_body = client.get("/api/themes/BK1090/history?end=" + DAY).json()
    assert code_body["theme"] == "机器人概念"
    assert len(code_body["rows"]) == len(DATES)

    limited = client.get(
        f"/api/themes/{_theme_path('机器人概念')}/history?end={DAY}&limit=3"
    ).json()
    assert len(limited["rows"]) == 3
    assert limited["rows"][-1]["date"] == DAY


def test_history_unknown_theme_404(client):
    _seed()
    resp = client.get(f"/api/themes/{_theme_path('不存在板块')}/history")
    assert resp.status_code == 404

    bad = client.get(f"/api/themes/{_theme_path('机器人概念')}/history?start=bad-date")
    assert bad.status_code == 400


def test_rotation_matrix_structure(client):
    _seed()
    body = client.get(f"/api/themes/rotation?date={DAY}&window=20").json()
    assert body["available"] is True
    assert body["window"] == 20
    assert len(body["dates"]) == len(DATES)
    assert body["dates"][-1] == DAY

    assert len(body["themes"]) == 4
    top = body["themes"][0]
    assert top["theme"] == "机器人概念"
    assert top["current_stage"] == "高潮"
    assert top["current_heat"] == 95.0
    assert top["current_zt"] == 8
    assert top["stage_days"] == 2

    assert len(body["cells"]) == len(body["themes"]) * len(DATES)
    cell = next(
        item for item in body["cells"]
        if item["date"] == DAY and item["theme"] == "机器人概念"
    )
    assert cell["cycle_stage"] == "高潮"
    assert cell["zt_count"] == 8
    assert cell["max_board"] == 5
    assert cell["heat_pct"] == 0.92


def test_stocks_leader_ladder_and_catch_up(client):
    _seed()
    body = client.get(
        f"/api/themes/{_theme_path('机器人概念')}/stocks?date={DAY}"
    ).json()
    assert body["available"] is True
    assert body["theme"] == "机器人概念"
    assert body["theme_code"] == "BK1090"
    assert body["leader"]["code"] == "600001"
    assert body["leader"]["name"] == "机器人龙头"
    assert body["leader"]["boards"] == 5

    ladder = body["ladder"]
    assert ladder[0]["code"] == "600001"
    assert ladder[0]["boards"] == 5
    assert {item["code"] for item in ladder} >= {"600001", "600002", "600003"}
    assert any(item["is_20cm"] for item in ladder)

    catch_up = body["catch_up"]
    assert {item["code"] for item in catch_up} >= {"600004", "600002"}
    lag = next(item for item in catch_up if item["code"] == "600004")
    # 龙头 5 日 +40%，补涨股 +10%，落后约 0.30
    assert lag["gap"] == pytest.approx(0.30, abs=0.02)
    assert lag["ret5"] == pytest.approx(0.10, abs=0.02)
    assert lag["is_20cm"] is False
    # 补涨按落后幅度降序
    gaps = [item["gap"] for item in catch_up if item["gap"] is not None]
    assert gaps == sorted(gaps, reverse=True)

    alias = client.get(f"/api/themes/BK1090/stocks?date={DAY}").json()
    assert alias["leader"]["code"] == "600001"


def test_stocks_no_members_and_unknown(client):
    _seed()
    body = client.get(f"/api/themes/{_theme_path('新概念')}/stocks?date={DAY}").json()
    assert body["available"] is False
    assert body["leader"] is None
    assert body["ladder"] == []
    assert body["catch_up"] == []

    resp = client.get(f"/api/themes/{_theme_path('不存在板块')}/stocks?date={DAY}")
    assert resp.status_code == 404


def test_legacy_themes_and_ladder_unchanged(client):
    _seed()
    legacy = client.get(f"/api/themes?date={DAY}").json()
    assert legacy["date"] == DAY
    assert len(legacy["themes"]) >= 5
    assert {"theme", "zt_count", "max_board", "heat", "theme_state"} <= set(legacy["themes"][0])
    assert any(item["theme_source"] == "industry" for item in legacy["themes"])

    ladder = client.get(f"/api/themes/ladder?date={DAY}").json()
    assert ladder["available"] is True
    assert ladder["total_zt"] > 0
    assert ladder["active_themes"] >= 1
    assert len(ladder["stocks"]) > 0
    assert {"theme", "label", "zt_count", "leader_code"} <= set(ladder["themes"][0])
    assert any(item["code"] == "600001" for item in ladder["stocks"])
