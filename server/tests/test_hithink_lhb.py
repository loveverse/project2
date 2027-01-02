"""同花顺龙虎榜契约，不使用真实密钥或网络。"""

import httpx
import pytest

from qd.providers import hithink_lhb as ths

DAY = "2026-07-01"
ROW = {"ticker": "000001", "thscode": "000001.SZ", "name": "示例", "range_days": 1,
       "net_value": 900, "org_net_value": -123, "net_rate": 0.08, "org_buy_num": 0}


def _data(kind="all"):
    return {"trade_date": DAY, "board_type": kind, "stock_items": [ROW], "hot_money_items": []}


def _fetch(monkeypatch, kind, payload, status=200):
    monkeypatch.setenv("HITHINK_FINANCE_API_KEY", "mock-value")
    calls = []

    def handler(request):
        calls.append(request)
        assert request.headers["X-api-key"] == "mock-value"
        assert request.url.path == "/api/a-share/special-data/dragon-tiger-list"
        assert dict(request.url.params) == {"date": DAY, "board_type": kind}
        return httpx.Response(status, json=payload)

    try:
        return ths.fetch_board(DAY, kind, transport=httpx.MockTransport(handler))
    finally:
        assert len(calls) == 1


def test_general_and_org_are_different_measures(monkeypatch):
    for kind, expected in [("all", 900), ("org", -123)]:
        data = _data(kind)
        data["stock_items"] += [dict(ROW, range_days=3, net_value=None, org_net_value=None),
                                dict(ROW, range_days=10), dict(ROW, thscode="000002.SZ")]
        result = _fetch(monkeypatch, kind, {"code": 0, "data": data})
        assert result["skipped"] == 2
        first, second = result["rows"]
        assert first["code"] == "000001" and first["period"] == "daily"
        assert first["net"] == expected and first["org_buy"] == 0 and first["net_rate"] == 0.08
        assert second["net"] is None and second["period"] == "multi"


def test_hot_money_keeps_traders_separate(monkeypatch):
    data = _data("hot_money")
    data["stock_items"] = []
    data["hot_money_items"] = [
        {"name": "甲", "buying": 9000, "rows": [dict(ROW, hot_money_item_net_value=50)]},
        {"name": "乙", "buying": -9000, "rows": [dict(ROW, hot_money_net_value=700)]},
    ]
    result = _fetch(monkeypatch, "hot_money", {"code": 0, "data": data})
    assert [(r["trader"], r["net"]) for r in result["rows"]] == [("甲", 50), ("乙", None)]


@pytest.mark.parametrize(("status", "payload", "reason"), [
    (200, {"code": 0, "data": dict(_data(), trade_date="2026-06-30")}, "日期"),
    (200, {"code": 0, "data": _data("org")}, "类型"),
    (200, {"code": 0, "data": {}}, "格式"),
    (200, {"code": 2004, "message": "mock-value"}, "权限"),
    (200, {"code": 3002}, "尚未就绪"),
    (429, {"code": 4001, "message": "daily_limited"}, "明日"),
    (429, {"code": 4001, "message": "rate_limited"}, "频繁"),
    (500, {"code": 0, "data": _data()}, "查询失败"),
])
def test_never_expose_error_payload_or_use_wrong_date(monkeypatch, status, payload, reason):
    with pytest.raises(ths.BoardError, match=reason) as err:
        _fetch(monkeypatch, "all", payload, status)
    assert "mock-value" not in str(err.value)
