"""强势题材梯队：批量涨停过滤、20cm 统计与题材个股过滤。"""

from __future__ import annotations

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from qd.api import deps
from qd.api.app import create_app
from qd.config import load_config

DAY = "2024-12-31"
THEME_COLS = [
    "date", "theme", "zt_count", "broken_count", "max_board", "avg_board",
    "zt_1", "zt_2", "zt_3", "zt_4plus", "zt_1_ratio", "theme_days", "theme_state",
    "breadth_score", "persistence_score", "leader_code", "leader_boards",
    "assist_count", "assist_avg_ret", "assist_score", "ladder_score", "heat",
    "divergence_flag", "prev_zt_count",
]
STOCK_COLS = [
    "date", "code", "name", "close", "pct_chg", "amount", "turnover", "boards",
    "is_zt", "is_dt", "is_broken", "is_one_word", "is_st", "theme", "industry",
    "theme_source",
]


@pytest.fixture()
def client(tmp_path, monkeypatch):
    cfg = load_config()
    cfg["app"]["db_path"] = str(tmp_path / "theme.duckdb")
    monkeypatch.setattr("qd.api.deps.load_config", lambda: cfg)
    deps.get_config.cache_clear()
    deps._READY.clear()
    try:
        yield TestClient(create_app())
    finally:
        deps.get_config.cache_clear()
        deps._READY.clear()


def _seed():
    db = deps.get_database()
    themes = pd.DataFrame(
        [
            {
                "date": DAY, "theme": "机器人", "zt_count": 5, "broken_count": 2,
                "max_board": 2, "avg_board": 1.2, "zt_1": 4, "zt_2": 1, "zt_3": 0,
                "zt_4plus": 0, "zt_1_ratio": 0.8, "theme_days": 3, "theme_state": "小主线",
                "breadth_score": 80, "persistence_score": 70, "leader_code": "600001",
                "leader_boards": 2, "assist_count": 4, "assist_avg_ret": 8.0,
                "assist_score": 70, "ladder_score": 50, "heat": 90,
                "divergence_flag": False, "prev_zt_count": 4,
            },
            {
                "date": DAY, "theme": "I65软件和信息技术服务业", "zt_count": 3,
                "broken_count": 1, "max_board": 1, "avg_board": 1.0, "zt_1": 3,
                "zt_2": 0, "zt_3": 0, "zt_4plus": 0, "zt_1_ratio": 1.0,
                "theme_days": 1, "theme_state": "首板潮", "breadth_score": 60,
                "persistence_score": 50, "leader_code": "688001", "leader_boards": 1,
                "assist_count": 2, "assist_avg_ret": 9.0, "assist_score": 55,
                "ladder_score": 25, "heat": 60, "divergence_flag": False,
                "prev_zt_count": 1,
            },
            {
                "date": DAY, "theme": "弱轮动", "zt_count": 1, "broken_count": 1,
                "max_board": 1, "avg_board": 1.0, "zt_1": 1, "zt_2": 0, "zt_3": 0,
                "zt_4plus": 0, "zt_1_ratio": 1.0, "theme_days": 1,
                "theme_state": "普通", "breadth_score": 20, "persistence_score": 10,
                "leader_code": "600007", "leader_boards": 1, "assist_count": 0,
                "assist_avg_ret": 0, "assist_score": 0, "ladder_score": 0, "heat": 10,
                "divergence_flag": False, "prev_zt_count": 1,
            },
        ],
        columns=THEME_COLS,
    )
    stocks = []
    for code, name, boards, theme, industry, pct in (
        ("600001", "机器龙头", 2, "机器人", "通用设备", 10.0),
        ("600002", "机器跟风", 1, "机器人", "通用设备", 10.0),
        ("300001", "创业机器", 1, "机器人", "专用设备", 20.0),
        ("600003", "机器助攻", 1, "机器人", "仪器仪表制造业", 10.0),
        ("600004", "机器补涨", 1, "机器人", "通用设备", 10.0),
        ("688001", "科创软件", 1, "I65软件和信息技术服务业", "软件开发", 20.0),
        ("600005", "软件一", 1, "I65软件和信息技术服务业", "软件开发", 10.0),
        ("600006", "软件二", 1, "I65软件和信息技术服务业", "软件开发", 10.0),
        ("600007", "弱轮动股", 1, "弱轮动", "商务服务", 10.0),
    ):
        stocks.append({
            "date": DAY, "code": code, "name": name, "close": 10.0,
            "pct_chg": pct, "amount": 1e8, "turnover": 2.0, "boards": boards,
            "is_zt": True, "is_dt": False, "is_broken": False, "is_one_word": False,
            "is_st": False, "theme": theme, "industry": industry, "theme_source": "industry",
        })
    db.upsert("theme_daily", themes, THEME_COLS)
    db.upsert("stock_daily_features", pd.DataFrame(stocks), STOCK_COLS)


def test_ladder_filters_weak_theme_and_counts_20cm(client):
    _seed()
    body = client.get(f"/api/themes/ladder?date={DAY}").json()
    assert body["available"] is True
    assert body["total_zt"] == 8  # 机器人 5 + 软件 3，弱轮动 1 被过滤
    assert body["active_themes"] == 2
    labels = {t["theme"]: t for t in body["themes"]}
    assert "弱轮动" not in labels
    assert labels["机器人"]["zt_20cm"] == 1
    assert labels["I65软件和信息技术服务业"]["label"] == "软件服务"
    assert labels["I65软件和信息技术服务业"]["zt_cy20"] == 0
    assert len(body["stocks"]) == 8
    twenty = [s for s in body["stocks"] if s["is_20cm"]]
    assert {s["code"] for s in twenty} == {"300001", "688001"}
    assert all(s["board_label"] == "20cm" for s in twenty)


def test_ladder_theme_filter_and_reason(client):
    _seed()
    body = client.get(f"/api/themes/ladder?date={DAY}&theme=机器人").json()
    assert len(body["stocks"]) == 5
    assert body["stocks"][0]["code"] == "600001"  # 2 板优先
    assert body["stocks"][0]["reason"] == "机器人+通用设备"
    assert all(s["theme"] == "机器人" for s in body["stocks"])


def test_ladder_empty_date(client):
    body = client.get("/api/themes/ladder?date=2020-01-02").json()
    assert body["available"] is False
    assert body["themes"] == []
    assert body["stocks"] == []


def test_ladder_accepts_new_theme_columns(client):
    """新增概念/周期字段不影响旧字段与排序。"""
    _seed()
    db = deps.get_database()
    db.execute(
        "UPDATE theme_daily SET theme_code = 'IND_机器人', theme_source = 'industry', "
        "quality = 'industry', leader_state = '涨停', catch_up_count = 4, "
        "cycle_stage = '发酵', cycle_score = 80, heat_pct = 0.8 WHERE theme = '机器人'"
    )
    body = client.get(f"/api/themes/ladder?date={DAY}").json()
    assert body["available"] is True
    assert body["total_zt"] == 8
    assert body["active_themes"] == 2
    labels = {t["theme"]: t for t in body["themes"]}
    assert labels["机器人"]["zt_count"] == 5
    assert labels["机器人"]["leader_code"] == "600001"
    assert body["stocks"][0]["code"] == "600001"
