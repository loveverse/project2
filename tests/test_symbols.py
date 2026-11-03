"""ST/退市名称识别。"""

from __future__ import annotations

import pytest

from qd.utils.symbols import is_st_name


@pytest.mark.parametrize(
    "name",
    [
        "ST康美",
        "*ST美丽",
        "SST天海",
        "S*ST前锋",
        " st 康美 ",
        "*st美丽",
        "金泰退",
        "退",
        "ST",
        "STAR科技",  # 规则为“以 ST 开头”，不做额外排除
    ],
)
def test_is_st_name_true(name: str) -> None:
    assert is_st_name(name) is True


@pytest.mark.parametrize(
    "name",
    ["贵州茅台", "中国ST", "美丽生态", "", None, "平安银行"],
)
def test_is_st_name_false(name) -> None:
    assert is_st_name(name) is False
