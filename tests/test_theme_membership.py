"""多标签题材归属、行业兜底与板块强度聚合测试。"""

from __future__ import annotations

import pandas as pd

from qd.features.theme_membership import (
    aggregate_theme_strength,
    explode_features,
    industry_fallback,
    load_membership,
    primary_theme_map,
    theme_key,
)

MEMBERSHIP_COLS = ["code", "theme_code", "theme_name", "source", "is_primary", "quality"]


def _membership() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "code": "600001", "theme_code": "BK0490", "theme_name": "机器人概念",
                "source": "eastmoney", "is_primary": False, "quality": "snapshot",
            },
            {
                "code": "600001", "theme_code": "BK0800", "theme_name": "人工智能",
                "source": "eastmoney", "is_primary": True, "quality": "snapshot",
            },
            # 重复行：应被 (code, theme_code) 去重
            {
                "code": "600001", "theme_code": "BK0490", "theme_name": "机器人概念",
                "source": "eastmoney", "is_primary": False, "quality": "snapshot",
            },
            {
                "code": "600002", "theme_code": "", "theme_name": "半导体",
                "source": "industry", "is_primary": False, "quality": "industry",
            },
        ],
        columns=MEMBERSHIP_COLS,
    )


def _features() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "date": "2024-01-02", "code": "600001", "industry": "通用设备", "theme": "机器人",
                "theme_source": "map", "is_zt": True, "is_broken": False, "boards": 2,
                "amount": 2e8, "pct_chg": 10.0,
            },
            {
                "date": "2024-01-02", "code": "600002", "industry": "半导体", "theme": "半导体",
                "theme_source": "industry", "is_zt": True, "is_broken": False, "boards": 1,
                "amount": 1e8, "pct_chg": 9.9,
            },
            {
                "date": "2024-01-02", "code": "600003", "industry": "软件开发", "theme": "算力",
                "theme_source": "map", "is_zt": False, "is_broken": False, "boards": 0,
                "amount": 5e7, "pct_chg": -3.0,
            },
        ]
    )


def test_theme_key_stable():
    assert theme_key("BK0490", "机器人概念") == "BK0490"
    assert theme_key("", "机器人") == "IND_机器人"
    assert theme_key(None, None) == ""


def test_primary_theme_prefers_primary_then_concept_then_industry():
    mapping = primary_theme_map(_membership())
    assert mapping["600001"]["theme"] == "人工智能"
    assert mapping["600001"]["theme_code"] == "BK0800"
    assert mapping["600001"]["theme_source"] == "eastmoney"
    assert mapping["600002"]["theme"] == "半导体"
    assert mapping["600002"]["theme_source"] == "industry"


def test_primary_theme_prefers_eastmoney_when_no_primary():
    membership = pd.DataFrame(
        [
            {"code": "000001", "theme_code": "BK0001", "theme_name": "概念甲", "source": "ths", "is_primary": False},
            {"code": "000001", "theme_code": "BK0002", "theme_name": "概念乙", "source": "eastmoney", "is_primary": False},
            {"code": "000001", "theme_code": "", "theme_name": "行业", "source": "industry", "is_primary": False},
        ]
    )
    mapping = primary_theme_map(membership)
    assert mapping["000001"]["theme"] == "概念乙"
    assert mapping["000001"]["theme_source"] == "eastmoney"


def test_explode_features_multi_label_and_fallback():
    out = explode_features(_features(), _membership())
    assert len(out) == 4  # 600001 两题材 + 600002 + 600003
    assert not out.duplicated(["date", "code", "theme_code"]).any()

    row = out[(out["code"] == "600001") & (out["theme_code"] == "BK0800")].iloc[0]
    assert row["theme"] == "人工智能"
    assert row["theme_source"] == "eastmoney"
    assert bool(row["is_primary"]) is True
    assert row["industry"] == "通用设备"

    fallback = out[out["code"] == "600003"].iloc[0]
    assert fallback["theme"] == "算力"
    assert fallback["theme_source"] == "industry"
    assert fallback["theme_code"] == ""


def test_explode_features_industry_only_when_membership_empty():
    out = explode_features(_features(), pd.DataFrame(columns=MEMBERSHIP_COLS))
    assert len(out) == 3
    assert set(out["theme"]) == {"机器人", "半导体", "算力"}
    assert (out["theme_source"] == "industry").all()


def test_aggregate_theme_strength_counts_and_breadth():
    out = aggregate_theme_strength(_features(), _membership()).set_index("theme")
    robot = out.loc["机器人概念"]
    # 同一股票 600001 同时计入“机器人概念”和“人工智能”
    assert int(robot["zt_count"]) == 1
    assert int(robot["max_board"]) == 2
    assert int(robot["zt_2"]) == 1
    assert float(robot["theme_amount"]) == 2e8
    assert int(robot["breadth_up"]) == 1
    assert int(robot["breadth_down"]) == 0

    ai = out.loc["人工智能"]
    assert int(ai["zt_count"]) == 1

    semi = out.loc["半导体"]
    assert int(semi["zt_1"]) == 1
    assert float(semi["zt_1_ratio"]) == 1.0

    software = out.loc["算力"]
    assert int(software["zt_count"]) == 0
    assert int(software["breadth_down"]) == 1
    assert float(software["theme_amount"]) == 5e7


def test_industry_fallback_from_stock_basic(tmp_db):
    basic = pd.DataFrame(
        [
            {"code": "600001", "industry": "通用设备"},
            {"code": "600002", "industry": "半导体"},
            {"code": "600003", "industry": "陌生行业"},
        ]
    )
    tmp_db.upsert("stock_basic", basic, ["code", "industry"])
    cfg = {"themes": {"机器人": ["通用设备"], "半导体": ["半导体"]}}
    out = industry_fallback(tmp_db, cfg)
    assert list(out.columns) == MEMBERSHIP_COLS
    assert set(out["source"]) == {"industry"}
    assert set(out["quality"]) == {"industry"}
    assert not out["is_primary"].any()
    names = dict(zip(out["code"], out["theme_name"]))
    assert names["600001"] == "机器人"
    assert names["600002"] == "半导体"
    assert names["600003"] == "陌生行业"


def test_load_membership_zfill_and_fallback(tmp_db):
    raw = pd.DataFrame(
        [{"code": "1", "theme_code": "BK0490", "theme_name": "机器人概念",
          "source": "eastmoney", "is_primary": False, "quality": "snapshot"}]
    )
    tmp_db.upsert("stock_theme_membership", raw, MEMBERSHIP_COLS)
    out = load_membership(tmp_db, {})
    assert out["code"].tolist() == ["000001"]

    # 清空后回退行业映射
    tmp_db.execute("DELETE FROM stock_theme_membership")
    tmp_db.upsert("stock_basic", pd.DataFrame([{"code": "600001", "industry": "通用设备"}]), ["code", "industry"])
    fallback = load_membership(tmp_db, {"themes": {"机器人": ["通用设备"]}})
    assert fallback["theme_name"].tolist() == ["机器人"]
    assert fallback["source"].tolist() == ["industry"]
