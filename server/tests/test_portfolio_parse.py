"""券商持仓文本解析：3 种常见格式、列别名、合计校验与拒入库。"""

from __future__ import annotations

from qd.portfolio.text_parser import parse_text

HUTAI = """证券代码\t证券名称\t股票余额\t可用余额\t成本价\t当前价\t市值\t盈亏
600000\t浦发银行\t1000\t1000\t10.00\t11.00\t11000.00\t1000.00
600001\t华夏银行\t2000\t2000\t8.00\t8.50\t17000.00\t1000.00
总资产\t50000.00\t可用资金\t22000.00"""

EASTMONEY = """代码,名称,持仓,成本价,现价,市值,盈亏,盈亏比例
600000,浦发银行,1000,10.00,11.00,11000.00,1000.00,10.00%
600001,华夏银行,2000,8.00,8.50,17000.00,1000.00,6.25%"""

CITIC = """证券代码  证券名称  持仓数量  可卖数量  成本价  最新价  参考市值  浮动盈亏
600000    浦发银行   1000     1000     10.00   11.00   11000.00  1000.00
600001    华夏银行   2000     2000     8.00    8.50    17000.00  1000.00"""


def test_three_broker_formats():
    for raw in (HUTAI, EASTMONEY, CITIC):
        snap = parse_text(raw, "2024-01-05")
        assert [h.code for h in snap.holdings] == ["600000", "600001"]
        assert snap.holdings[0].shares == 1000
        assert snap.holdings[0].cost_price == 10.0
        assert snap.holdings[0].current_price == 11.0
        assert snap.confidence >= 0.85
        assert not snap.needs_confirm

    hutai = parse_text(HUTAI, "2024-01-05")
    assert hutai.cash == 22000.0
    assert hutai.total_equity == 50000.0
    assert hutai.holdings[0].available_shares == 1000

    east = parse_text(EASTMONEY, "2024-01-05")
    assert east.holdings[0].available_shares is None  # 东财格式无“可用”列，入库时推断


def test_total_mismatch_blocks_import():
    raw = """证券代码\t证券名称\t股票余额\t成本价\t当前价\t市值
600000\t浦发银行\t1000\t10.00\t11.00\t11000.00
总市值\t20000.00\t可用资金\t5000"""
    snap = parse_text(raw, "2024-01-05")
    assert snap.stated_market_value == 20000.0
    assert snap.needs_confirm is True
    assert snap.confidence < 0.85
    assert any("合计校验差异" in w for w in snap.warnings)


def test_invalid_or_empty_text_rejected():
    snap = parse_text("完全无法识别的文本", "2024-01-05")
    assert snap.holdings == []
    assert snap.needs_confirm is True
    assert snap.confidence == 0.0

    snap = parse_text("证券代码\t证券名称\t股票余额\t成本价\n600000\t浦发银行\t0\t10.00", "2024-01-05")
    assert snap.holdings == []
    assert snap.needs_confirm is True
    assert any("股数为 0" in e for e in snap.errors)


def test_missing_cost_is_flagged():
    raw = """证券代码\t证券名称\t股票余额\t可用余额\t当前价\t市值
600000\t浦发银行\t1000\t1000\t11.00\t11000.00"""
    snap = parse_text(raw, "2024-01-05")
    assert snap.holdings[0].cost_price is None
    assert snap.holdings[0].warnings
    assert snap.confidence < 1.0
