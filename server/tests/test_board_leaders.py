"""行业和概念按同一批已收盘日线排短线强度。"""

import json

import pytest

from qd.features.board_category import classify_board
from qd.features.board_leaders import board_leaders
from qd.store.db import Database


DAY = "2025-02-10"


def test_old_membership_schema_keeps_existing_data_after_migration(tmp_path):
    database = Database(str(tmp_path / "old.duckdb"))
    database.execute("""
        CREATE TABLE stock_theme_membership (
            code VARCHAR, theme_code VARCHAR, theme_name VARCHAR, source VARCHAR,
            is_primary BOOLEAN, quality VARCHAR, as_of VARCHAR, PRIMARY KEY (code, theme_code)
        );
        INSERT INTO stock_theme_membership (code, theme_code) VALUES ('000001', 'BK1');
    """)
    database.init_schema()
    database.init_schema()
    assert database.query("SELECT code FROM active_theme_membership")["code"].tolist() == ["000001"]
    assert database.query("SELECT concept_reason FROM stock_theme_membership")["concept_reason"].isna().all()


@pytest.fixture
def db(tmp_path):
    database = Database(str(tmp_path / "leaders.duckdb"))
    database.init_schema()
    return database


def test_industry_without_features_and_concepts_use_all_memberships(db):
    db.execute("""
        INSERT INTO stock_basic (code, name, industry) VALUES
          ('000001','甲','C35设备'), ('000002','乙','C35设备'),
          ('000003','丙','C35设备'), ('000004','丁','C35设备'), ('300001','戊','软件');
        INSERT INTO daily_bars (code,date,close,preclose,pct_chg,amount) VALUES
          ('000002','2025-02-07',10,9.09,10.01,20),
          ('000001','2025-02-10',11,10,10,1000),
          ('000002','2025-02-10',11,10,10,10),
          ('000003','2025-02-10',10.5,10,5,40),
          ('000004','2025-02-10',10.5,10,5,40),
          ('300001','2025-02-10',12,10,20,2000),
          ('000001','2025-02-11',12.1,11,10,100);
    """)
    rows = board_leaders(db, DAY)
    assert [row["theme_name"] for row in rows] == ["设备", "软件"]
    assert rows[0]["theme_code"] == "IND_C35设备"
    assert rows[0]["member_count"] == 4 and rows[0]["zt_count"] == 2
    assert [(s["code"], s["boards"]) for s in rows[0]["leaders"]] == [
        ("000002", 2), ("000001", 1), ("000003", 0),
    ]
    db.execute("""
        INSERT INTO theme_registry (theme_code,theme_name,is_active) VALUES
          ('BK1','设备',TRUE), ('BK2','非活跃',FALSE);
        INSERT INTO stock_theme_membership (code,theme_code,theme_name,is_primary,as_of,concept_reason) VALUES
          ('000002','BK1','旧名',TRUE,'2025-02-12','生产设备'),
          ('000002','BK2','非活跃',FALSE,'2025-02-12','相关项目'),
          ('300001','BK1','旧名',FALSE,'2025-02-12',NULL);
    """)
    by_code = {row["theme_code"]: row for row in board_leaders(db, DAY)}
    assert len(by_code) == 4
    assert by_code["BK1"]["theme_name"] == "设备"
    assert by_code["BK1"]["kind"] == "concept"
    assert by_code["BK1"]["as_of"] == "2025-02-12"
    assert by_code["BK1"]["leaders"][0]["code"] == "000002"
    assert not by_code["BK2"]["is_active"]
    assert by_code["BK2"]["leaders"][0]["code"] == "000002"
    assert by_code["BK1"]["leaders"][0]["concept_reason"] == "生产设备"
    assert by_code["BK2"]["leaders"][0]["concept_reason"] == "相关项目"
    assert db.query("SELECT DISTINCT theme_code FROM active_theme_membership")["theme_code"].tolist() == ["BK1"]
    assert by_code["IND_C35设备"]["leaders"][0]["concept_reason"] == ""
    change = board_leaders(db, DAY, "change")
    assert [r["leaders"][0]["code"] for r in change] == ["300001", "300001", "000001", "000002"]
    assert not board_leaders(db, "2025-02-09")


def test_ladder_uses_seal_before_amount_and_gains_for_non_limit_stocks(db):
    db.execute("""
        INSERT INTO stock_daily_features (code,date,industry,is_zt,boards,official_seal_amount) VALUES
          ('000001','2025-02-10','行业',TRUE,2,50),
          ('000002','2025-02-10','行业',TRUE,2,100),
          ('300001','2025-02-10','行业',FALSE,0,NULL),
          ('300002','2025-02-10','行业',FALSE,0,NULL);
        INSERT INTO daily_bars (code,date,close,pct_chg,amount) VALUES
          ('000001','2025-02-10',11,10,200),
          ('000002','2025-02-10',11,10,100),
          ('300001','2025-02-10',11.2,12,30),
          ('300002','2025-02-10',11.1,11,500);
    """)
    row = board_leaders(db, DAY)[0]
    assert [s["code"] for s in row["leaders"]] == ["000002", "000001", "300001"]
    assert [s["seal_amount"] for s in row["leaders"]] == [100, 50, None]
    assert [s["code"] for s in board_leaders(db, DAY, "change")[0]["leaders"]] == [
        "300001", "300002", "000001", "000002",
    ]


def test_universe_and_missing_prices_do_not_create_false_leaders(db):
    db.execute("""
        INSERT INTO trade_calendar VALUES ('2025-02-06'), ('2025-02-07'), ('2025-02-10');
        INSERT INTO stock_basic (code,industry,list_date,out_date) VALUES
          ('000001','行业',NULL,NULL), ('000002','行业',NULL,NULL),
          ('000003','行业','2025-02-07',NULL), ('000004','行业',NULL,'2025-02-07'),
          ('000005','行业',NULL,NULL), ('000006','行业',NULL,NULL),
          ('000007','行业',NULL,NULL), ('920001','行业',NULL,NULL);
        INSERT INTO daily_bars (code,date,close,preclose,pct_chg,amount,is_st,trade_status) VALUES
          ('000001','2025-02-10',9,10,NULL,NULL,FALSE,'normal'),
          ('000002','2025-02-10',11,10,10,100,FALSE,'suspended'),
          ('000003','2025-02-10',11,10,10,100,FALSE,'normal'),
          ('000004','2025-02-10',11,10,10,100,FALSE,'normal'),
          ('000005','2025-02-10',11,10,10,100,TRUE,'normal'),
          ('000006','2025-02-10',11,NULL,'NaN',100,FALSE,'normal'),
          ('000007','2025-02-10',NULL,NULL,8,100,FALSE,'normal'),
          ('920001','2025-02-10',13,10,30,100,FALSE,'normal');
    """)
    row = board_leaders(db, DAY)[0]
    assert row["member_count"] == 1 and row["zt_count"] == 0
    assert row["leaders"][0]["pct_chg"] == pytest.approx(-10)
    assert row["leaders"][0]["amount"] is None
    json.dumps(row, allow_nan=False)
    assert board_leaders(db, DAY, min_list_days=1)[0]["member_count"] == 2


def test_missing_session_breaks_streak_even_if_every_available_bar_is_limit_up(db):
    db.execute("""
        INSERT INTO trade_calendar VALUES ('2025-02-06'), ('2025-02-07'), ('2025-02-10');
        INSERT INTO stock_basic (code,industry) VALUES ('000001','行业');
        INSERT INTO daily_bars (code,date,close,preclose,pct_chg) VALUES
          ('000001','2025-02-06',11,10,10), ('000001','2025-02-10',12.1,11,10);
    """)
    assert board_leaders(db, DAY)[0]["leaders"][0]["boards"] == 1


def test_limit_rounds_half_a_cent_up_and_name_fallback_filters_risk_stocks(db):
    db.execute("""
        INSERT INTO stock_basic (code, name, industry) VALUES
          ('000001','甲','行业'), ('000002','乙','行业'),
          ('000003','* ST风险','行业'), ('000004','某某退','行业');
        INSERT INTO daily_bars (code,date,close,preclose) VALUES
          ('000001','2025-02-10',1.16,1.0499999999999998),
          ('000002','2025-02-10',1.15,1.0499999999999998),
          ('000003','2025-02-10',1.16,1.05), ('000004','2025-02-10',1.16,1.05);
    """)
    row = board_leaders(db, DAY)[0]
    assert row["member_count"] == 2 and row["zt_count"] == 1
    assert row["leaders"][0]["code"] == "000001"


def test_daily_streak_is_not_clipped_to_a_fixed_lookback_and_pool_fills_missing_features(db):
    db.execute("""
        INSERT INTO stock_basic (code,industry) VALUES ('000001','行业'), ('000002','行业');
        INSERT INTO daily_bars (code,date,close,preclose,pct_chg)
            SELECT '000001',strftime(d,'%Y-%m-%d'),11,10,10
            FROM generate_series(DATE '2024-12-01', DATE '2025-02-10', INTERVAL 1 DAY) t(d)
            WHERE isodow(d) <= 5;
        INSERT INTO daily_bars (code,date,close,pct_chg) VALUES ('000002','2025-02-10',11,10);
        INSERT INTO zt_pool (code,date,boards,seal_amount,quality)
            VALUES ('000002','2025-02-10',3,200,'official');
    """)
    row = board_leaders(db, DAY)[0]
    assert row["leaders"][0]["boards"] == 51
    assert row["leaders"][1]["boards"] == 3 and row["leaders"][1]["seal_amount"] == 200


def test_seal_time_sorts_same_boards_cleans_dirty_values_and_keeps_all_zt(db):
    db.execute("""
        INSERT INTO stock_basic (code,name,industry) VALUES
          ('000001','甲','行业A'), ('000002','乙','行业A'),
          ('000003','丙','行业A'), ('000004','丁','行业A'), ('000005','戊','行业A');
        INSERT INTO daily_bars (code,date,close,pct_chg,amount) VALUES
          ('000001','2025-02-10',11,10,100),
          ('000002','2025-02-10',11,10,200),
          ('000003','2025-02-10',11,10,300),
          ('000004','2025-02-10',11,10,400),
          ('000005','2025-02-10',10.5,5,500);
        INSERT INTO stock_daily_features (code,date,industry,is_zt,boards,official_seal_amount,official_first_seal) VALUES
          ('000001','2025-02-10','行业A',TRUE,2,50,'093500'),
          ('000002','2025-02-10','行业A',TRUE,2,500,'094500'),
          ('000003','2025-02-10','行业A',TRUE,1,300,'000000'),
          ('000004','2025-02-10','行业A',TRUE,1,400,NULL),
          ('000005','2025-02-10','行业A',FALSE,0,NULL,'093000');
        INSERT INTO zt_pool (code,date,boards,seal_amount,first_seal_time,last_seal_time,quality) VALUES
          ('000001','2025-02-10',2,50,'093500','101205','official'),
          ('000002','2025-02-10',2,500,'094500','094500','official'),
          ('000003','2025-02-10',1,300,'000000','000000','official'),
          ('000005','2025-02-10',0,NULL,'093000','093000','official');
        INSERT INTO stock_limit_reason (date,code,first_seal_time,last_seal_time) VALUES
          ('2025-02-10','000003','09:30:12','09:50:00'),
          ('2025-02-10','000004','10:05:00','10:05:00');
    """)
    row = board_leaders(db, DAY)[0]
    assert [s["code"] for s in row["leaders"]] == ["000001", "000002", "000003", "000004"]
    assert [(s["first_seal_time"], s["last_seal_time"]) for s in row["leaders"]] == [
        ("09:35:00", "10:12:05"),
        ("09:45:00", "09:45:00"),
        ("09:30:12", "09:50:00"),
        ("10:05:00", "10:05:00"),
    ]


def test_tied_top_boards_sort_by_zt_count_desc(db):
    db.execute("""
        INSERT INTO stock_basic (code,name,industry) VALUES
          ('000001','龙头','行业A'), ('000002','跟风1','行业B'), ('000003','跟风2','行业B');
        INSERT INTO daily_bars (code,date,close,pct_chg,amount) VALUES
          ('000001','2025-02-10',11,10,100),
          ('000002','2025-02-10',11,10,80),
          ('000003','2025-02-10',11,10,70);
        INSERT INTO stock_daily_features (code,date,industry,is_zt,boards) VALUES
          ('000001','2025-02-10','行业A',TRUE,3),
          ('000002','2025-02-10','行业B',TRUE,1),
          ('000003','2025-02-10','行业B',TRUE,1);
        INSERT INTO theme_registry (theme_code,theme_name,is_active) VALUES
          ('BK1','概念少',TRUE), ('BK2','概念多',TRUE);
        INSERT INTO stock_theme_membership (code,theme_code,theme_name) VALUES
          ('000001','BK1','概念少'),
          ('000001','BK2','概念多'),
          ('000002','BK2','概念多'),
          ('000003','BK2','概念多');
    """)
    concepts = [r for r in board_leaders(db, DAY) if r["kind"] == "concept"]
    assert [r["theme_code"] for r in concepts] == ["BK2", "BK1"]
    assert [r["zt_count"] for r in concepts] == [3, 1]


def test_board_category_maps_csrc_and_tricky_concepts(db):
    assert classify_board("industry", "IND_A01农业", "农业") == "农林牧渔"
    assert classify_board("industry", "IND_C26化学原料", "化学原料") == "化工/材料"
    assert classify_board("industry", "IND_C36汽车制造业", "汽车制造业") == "汽车"
    assert classify_board("industry", "IND_I65软件", "软件") == "科技/AI"
    assert classify_board("industry", "IND_J66货币金融服务", "货币金融服务") == "金融"
    assert classify_board("concept", "BK1157", "飞行汽车(eVTOL)") == "高端制造/军工"
    assert classify_board("concept", "BK0853", "电子竞技") == "传媒/教育"
    assert classify_board("concept", "BK0865", "电子烟") == "大消费"
    assert classify_board("concept", "BK0914", "医废处理") == "公用/环保"
    assert classify_board("concept", "BK1170", "AI制药（医疗）") == "医药医疗"
    assert classify_board("concept", "BK1753", "光刻胶") == "科技/AI"
    assert classify_board("concept", "BK1713", "科技风格") == "市场风格"
    assert classify_board("concept", "BK0596", "融资融券") == "市场风格"
    assert classify_board("concept", "BK0815", "昨日涨停") == "市场风格"
    assert classify_board("concept", "BK9999", "完全未知新标签") == "其他"

    db.execute("""
        INSERT INTO stock_basic (code,name,industry) VALUES
          ('000001','甲','C35设备'), ('300001','乙','软件');
        INSERT INTO daily_bars (code,date,close,preclose,pct_chg,amount) VALUES
          ('000001','2025-02-10',11,10,10,100),
          ('300001','2025-02-10',12,10,20,200);
    """)
    by_code = {row["theme_code"]: row for row in board_leaders(db, DAY)}
    assert by_code["IND_C35设备"]["category"] == "高端制造/军工"
    assert by_code["IND_软件"]["category"] == "科技/AI"
