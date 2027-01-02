"""用东财三张报表的字段形状验证配对、去重及不完整数据防护。"""

import httpx
import pandas as pd
import pytest

from qd.providers import lhb

DAY = "2025-12-29"
BASE = {"TRADE_DATE": DAY + " 00:00:00", "SECURITY_CODE": "000123"}


def _board(trade, reason, buy=210.25, sell=125):
    return {
        **BASE,
        "TRADE_ID": trade,
        "SECURITY_TYPE_CODE": "058001001",
        "SECURITY_NAME_ABBR": "测试",
        "EXPLANATION": reason,
        "CHANGE_RATE": -1.234,
        "CLOSE_PRICE": 5.1,
        "BILLBOARD_BUY_AMT": buy,
        "BILLBOARD_SELL_AMT": sell,
        "BILLBOARD_NET_AMT": buy - sell,
    }


def _seat(trade, name, buy, sell, dept="0"):
    return {
        **BASE,
        "TRADE_ID": str(trade),
        "OPERATEDEPT_CODE": dept,
        "OPERATEDEPT_NAME": name,
        "BUY": buy,
        "SELL": sell,
    }


def _mock(monkeypatch, boards, buys, sells):
    calls = []
    pages = {lhb._BOARD: boards, lhb._BUY: buys, lhb._SELL: sells}

    def request(client, params):
        assert params["filter"] == f"(TRADE_DATE='{DAY}')"
        report, page = params["reportName"], params["pageNumber"]
        calls.append((report, page))
        source = pages[report]
        return {
            "success": True,
            "result": {
                "pages": len(source),
                "data": source[page - 1],
                "count": sum(map(len, source)),
            },
        }

    monkeypatch.setattr(lhb, "_request", request)
    return calls


def test_fetch_pages_pair_ranks_and_merge_only_same_period(monkeypatch):
    boards = [
        [_board(11, "日振幅达到15%"), _board(12, "日换手率达到20%")],
        [_board(13, "连续三个交易日内，涨幅偏离值累计达到20%", 300, 190)],
    ]
    buys, sells = [], []
    for trade in (11, 12):
        buyer = _seat(trade, "甲营业部", 130.25, 60, "100")
        org = _seat(trade, "机构专用", 40, 50)
        buys.append([org, _seat(trade, "机构专用", 40, 15), buyer])
        sells.append([buyer, org])
    buys.append([_seat(13, "乙营业部", 300, 190, "200")])
    sells.append(buys[-1])
    calls = _mock(monkeypatch, boards, buys, sells)
    board, seats = lhb.fetch_lhb(DAY)
    assert len(calls) == 8
    assert board["code"].tolist() == ["000123", "000123"]
    assert board["period"].tolist() == ["daily", "multi"]
    assert board["reason"].iloc[0] == "日振幅达到15%；日换手率达到20%"
    assert board["pct_chg"].iloc[0] == -1.234
    assert board["net"].tolist() == [85.25, 110]
    assert len(seats) == 4
    assert seats.iloc[0].to_dict() == {
        "date": DAY,
        "code": "000123",
        "period": "daily",
        "seat": "甲营业部",
        "buy_rank": 1,
        "sell_rank": 1,
        "buy": 130.25,
        "sell": 60,
        "net": 70.25,
    }
    assert seats.iloc[1]["sell_rank"] == 2
    assert pd.isna(seats.iloc[2]["sell_rank"])


def test_single_side_amounts_merge_named_seat_only(monkeypatch):
    buys = [[_seat(7, "机构专用", 10, None), _seat(7, "甲营业部", 500, None, "100")]]
    sells = [[_seat(7, "机构专用", None, 35), _seat(7, "甲营业部", None, 200, "100")]]
    _mock(monkeypatch, [[_board(7, "日涨幅", 510, 235)]], buys, sells)
    _, seats = lhb.fetch_lhb(DAY)
    assert seats["net"].tolist() == [300, 10, -35]
    assert seats.iloc[0]["buy_rank"] == seats.iloc[0]["sell_rank"] == 1
    assert pd.isna(seats.iloc[1]["sell_rank"]) and pd.isna(seats.iloc[2]["buy_rank"])


def test_exclude_non_a_shares_and_non_seat_disclosures(monkeypatch):
    boards = [
        [
            {**_board(1, "日涨幅"), "SECURITY_TYPE_CODE": "060"},
            {**_board(2, "日涨幅"), "SECURITY_TYPE_CODE": "058001002"},
            _board(3, "连续10个交易日内3次出现同负向异常波动的证券"),
            _board(4, "严重异常期间日收盘价格涨幅偏离值累计达到100%的证券"),
            _board(5, "单只标的证券的当日融资买入数量达到当日该证券总交易量的50%以上"),
            _board(6, "北交所股票最近3个有成交的交易日以内收盘价涨跌幅偏离值累计达到+40%(-40%)"),
        ]
    ]
    seats = [[_seat(6, "乙营业部", 210.25, 125)]]
    _mock(monkeypatch, boards, seats, seats)
    board, seats = lhb.fetch_lhb(DAY)
    assert board["period"].tolist() == ["multi"]
    assert len(seats) == 1


@pytest.mark.parametrize("error", ["席位缺失", "金额不符", "日期不符"])
def test_reject_partial_or_mismatched_data(monkeypatch, error):
    board = _board(1, "日涨幅")
    if error == "日期不符":
        board["TRADE_DATE"] = "2024-02-01"
    buyer = _seat(1, "甲营业部", 210.25, 125)
    seller = _seat(2 if error == "席位缺失" else 1, "乙营业部", 30, 150)
    _mock(monkeypatch, [[board]], [[buyer]], [[seller]])
    with pytest.raises(ValueError, match=error):
        lhb.fetch_lhb(DAY)


def test_only_explicit_no_data_returns_empty(monkeypatch):
    replies = iter(
        [
            {"code": 9201, "message": "返回数据为空", "result": None, "success": False},
            {"code": 100, "message": "源错误", "result": None, "success": False},
            {"success": True, "result": {"data": [_board(1, "日涨幅")], "pages": 1, "count": 2}},
        ]
    )
    monkeypatch.setattr(lhb, "_request", lambda *_: next(replies))
    assert all(frame.empty for frame in lhb.fetch_lhb(DAY))
    with pytest.raises(ValueError, match="源错误"):
        lhb.fetch_lhb(DAY)
    with pytest.raises(ValueError, match="不完整"):
        lhb.fetch_lhb(DAY)


def test_timeout_retry_is_bounded(monkeypatch):
    attempts = []

    def timeout(*args, **kwargs):
        attempts.append(True)
        raise httpx.ReadTimeout("timeout")

    monkeypatch.setattr(httpx.Client, "get", timeout)
    monkeypatch.setattr(lhb.time, "sleep", lambda _: None)
    with pytest.raises(httpx.ReadTimeout):
        lhb.fetch_lhb(DAY)
    assert len(attempts) == 2
