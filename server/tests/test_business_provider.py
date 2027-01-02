"""东财经营分析和利润表的单位、报告期及异常边界。"""

import httpx
import pytest

from qd.providers.business import business_url, fetch_business

# 宁德时代 2025 年报第 24 页，原表单位千元，东财两表均换算为元。
_BASE = {"SECURITY_CODE": "300750", "REPORT_DATE": "2025-12-31 00:00:00"}
_PRODUCT = {
    **_BASE,
    "MAINOP_TYPE": "2",
    "ITEM_NAME": "动力电池系统",
    "MAIN_BUSINESS_INCOME": 316_506_369_000,
    "MBI_RATIO": 0.747003,
}
_INCOME = {
    **_BASE,
    "NOTICE_DATE": "2026-03-10 00:00:00",
    "OPERATE_INCOME": 423_701_834_000,
    "CURRENCY": "CNY",
}


def _mock(monkeypatch, rows, income):
    def get(client, url, params):
        request = httpx.Request("GET", url, params=params)
        assert 0 < client.timeout.read <= 5
        if url.endswith("/PageAjax"):
            assert params["code"] == "SZ300750"
            return httpx.Response(200, request=request, json={"zygcfx": rows})
        assert params["reportName"] == "RPT_F10_FINANCE_GINCOME"
        assert params["filter"] == '(SECURITY_CODE="300750")'
        if isinstance(income, Exception):
            raise income
        payload = {"success": True, "result": {"data": income}}
        return httpx.Response(200, request=request, json=payload)

    monkeypatch.setattr(httpx.Client, "get", get)


def test_business_joins_same_period_and_separates_dimensions(monkeypatch):
    _mock(
        monkeypatch,
        [
            {**_PRODUCT, "REPORT_DATE": "2024-12-31"},
            _PRODUCT,
            {
                **_PRODUCT,
                "MAINOP_TYPE": "1",
                "ITEM_NAME": "电气机械及器材制造业",
                "MAIN_BUSINESS_INCOME": 417_723_738_000,
                "MBI_RATIO": 0.985891,
            },
            {**_PRODUCT, "MAINOP_TYPE": "3", "ITEM_NAME": "境内"},
        ],
        [
            {**_INCOME, "REPORT_DATE": "2026-03-31", "OPERATE_INCOME": 129_131_041_000},
            _INCOME,
        ],
    )
    product, industry, missing = fetch_business("300750")
    assert product == {
        "report_date": "2025-12-31",
        "announced_at": "2026-03-10",
        "dimension": "product",
        "name": "动力电池系统",
        "revenue": 316_506_369_000,
        "total_revenue": 423_701_834_000,
        "revenue_pct": pytest.approx(74.700259),
        "source_url": business_url("300750"),
    }
    assert industry["dimension"] == "industry"
    assert round(industry["revenue_pct"], 2) == 98.59
    assert missing["announced_at"] is missing["total_revenue"] is missing["revenue_pct"] is None


@pytest.mark.parametrize(
    "amount,ratio,expected",
    [
        (0, 0, 0),
        (25, None, 25),
        (None, 0.5, None),
        ("NaN", 0.5, None),
        (-5, -0.05, None),
        (120, 1.20, None),
        (30, 0.4, None),
        (30, 30, None),
    ],
)
def test_pct_requires_consistent_income_not_sum_of_segments(monkeypatch, amount, ratio, expected):
    _mock(
        monkeypatch,
        [{**_PRODUCT, "MAIN_BUSINESS_INCOME": amount, "MBI_RATIO": ratio}],
        [{**_INCOME, "OPERATE_INCOME": 100, "TOTAL_OPERATE_INCOME": 200}],
    )
    assert fetch_business("300750")[0]["revenue_pct"] == expected


@pytest.mark.parametrize("change", [{"CURRENCY": "USD"}, {"OPERATE_INCOME": 0}, {"OPERATE_INCOME": None}])
def test_missing_denominator_does_not_fall_back_to_ratio(monkeypatch, change):
    _mock(monkeypatch, [_PRODUCT], [{**_INCOME, **change}])
    row = fetch_business("300750")[0]
    assert row["revenue_pct"] is None
    if "CURRENCY" in change:
        assert row["revenue"] is row["total_revenue"] is None


def test_no_disclosure_distinct_from_bad_response_or_timeout(monkeypatch):
    _mock(monkeypatch, [], AssertionError("不应发起第二次请求"))
    assert fetch_business("300750") == []
    _mock(monkeypatch, None, [])
    with pytest.raises(ValueError, match="主营构成"):
        fetch_business("300750")
    _mock(monkeypatch, [_PRODUCT], [])
    with pytest.raises(ValueError, match="合并利润表"):
        fetch_business("300750")
    _mock(monkeypatch, [_PRODUCT], httpx.ReadTimeout("network error"))
    with pytest.raises(httpx.ReadTimeout):
        fetch_business("300750")
    _mock(monkeypatch, [_PRODUCT], [{**_INCOME, "SECURITY_CODE": "600519"}])
    with pytest.raises(ValueError, match="股票代码"):
        fetch_business("300750")


def test_business_link_uses_stock_market():
    for code, market in [("600519", "SH"), ("688981", "SH"), ("000001", "SZ"), ("920002", "BJ")]:
        assert business_url(code).endswith(f"code={market}{code}")
    with pytest.raises(ValueError):
        business_url("300750&x")
