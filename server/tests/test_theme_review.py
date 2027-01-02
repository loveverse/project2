"""同花顺复盘题材分类器：名称炒作、并购重组、别名归并、新题材与阈值折叠测试。"""

from __future__ import annotations

import pandas as pd
import pytest

from qd.features import theme_review
from qd.features.theme_review import (
    FALLBACK,
    NAME_PLAY,
    classify_frame,
    classify_row,
    fold_categories,
    is_review_category,
    load_review_config,
)


@pytest.fixture(autouse=True)
def _clear_config_cache():
    """每个用例前后清空配置缓存，避免临时改写 CONFIG_PATH 污染其它测试。"""
    theme_review.reset_config_cache()
    yield
    theme_review.reset_config_cache()


def test_name_play_by_name_prefix() -> None:
    assert classify_row("东方通信", ["专网通信", "卫星互联网"], "商业航天") == NAME_PLAY
    assert classify_row("东方环宇", ["寒潮供暖", "天然气"], "天然气") == NAME_PLAY


def test_name_play_by_name_contains() -> None:
    # 大东方 / 日出东方 不以「东方」开头，但同花顺按「东方系」名称炒作处理。
    assert classify_row("大东方", ["百货零售", "儿科医疗"], "百货零售") == NAME_PLAY
    assert classify_row("日出东方", ["空气能热泵", "储能"], "空气能热泵") == NAME_PLAY


@pytest.mark.parametrize("tag", ["“东方系”", "“羊”字辈", "生肖概念"])
def test_name_play_by_tag_keywords(tag: str) -> None:
    assert classify_row("测试股份", [tag], tag) == NAME_PLAY


def test_acquisition_by_primary_reason() -> None:
    tags = ["复牌", "控制权变更", "光伏玻璃", "玻璃基板"]
    assert classify_row("亚玛顿", tags, "控制权变更") == "并购重组"


def test_acquisition_event_alias_when_tag_reached() -> None:
    # 首个有效标签即事件标签时，按 aliases 归入并购重组。
    tags = ["复牌", "控制权变更", "光伏玻璃"]
    assert classify_row("亚玛顿", tags, "复牌") == "并购重组"
    tags = ["股权收购", "精密传动", "滚珠丝杠", "房地产"]
    assert classify_row("粤宏远Ａ", tags, "精密传动") == "并购重组"


def test_acquisition_does_not_hijack_real_theme() -> None:
    # 主因是机器人，收购只是后置蹭概念标签，应按主因后的首个有效标签归光通信。
    tags = ["光通信", "拟收购嘉万光", "机器人皮肤"]
    assert classify_row("天安新材", tags, "机器人") == "光通信"


@pytest.mark.parametrize(
    ("tag", "expected"),
    [
        ("光模块", "光通信"),
        ("光纤光缆", "光通信"),
        ("空芯光纤", "光通信"),
        ("算力", "算力/半导体"),
        ("半导体设备", "算力/半导体"),
        ("存储芯片", "算力/半导体"),
        ("传媒", "AI应用"),
        ("AI影视", "AI应用"),
        ("光伏组件", "光伏"),
        ("光伏玻璃", "光伏"),
    ],
)
def test_aliases_merge(tag: str, expected: str) -> None:
    assert classify_row("测试股份", [tag], tag) == expected


def test_new_theme_kept_and_folded() -> None:
    icy = pd.DataFrame(
        [
            {"name": "龙江交通", "reason_raw": "冰雪经济", "primary_theme_name": "冰雪经济"},
            {"name": "龙建股份", "reason_raw": "冰雪经济", "primary_theme_name": "冰雪经济"},
        ]
    )
    assert classify_frame(icy).tolist() == ["冰雪产业", "冰雪产业"]

    new_theme = pd.DataFrame(
        [
            {"name": "甲", "reason_raw": "太空观光", "primary_theme_name": "太空观光"},
            {"name": "乙", "reason_raw": "太空观光", "primary_theme_name": "太空观光"},
        ]
    )
    categories = classify_frame(new_theme)
    assert categories.tolist() == ["太空观光", "太空观光"]
    # 当日 2 家，达到 min_zt，保留自身分类成组。
    assert fold_categories(categories).tolist() == ["太空观光", "太空观光"]


def test_tourism_keyword_maps_to_consumer() -> None:
    # 「太空旅游」命中大消费的「旅游」关键词，因此不能作为未配置新题材的样例。
    assert classify_row("测试股份", ["太空旅游"], "太空旅游") == "大消费"


def test_fold_below_threshold() -> None:
    assert fold_categories(pd.Series(["太空观光"])).tolist() == [FALLBACK]
    mixed = pd.Series(["机器人", "机器人", "太空观光"])
    assert fold_categories(mixed).tolist() == ["机器人", "机器人", FALLBACK]
    # min_zt=1 时不折叠。
    assert fold_categories(pd.Series(["太空观光"]), 1).tolist() == ["太空观光"]


def test_fold_fallback_not_thresholded() -> None:
    fallback = pd.Series([FALLBACK, FALLBACK])
    assert fold_categories(fallback).tolist() == [FALLBACK, FALLBACK]
    assert is_review_category(FALLBACK)


def test_missing_config_falls_back(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(theme_review, "CONFIG_PATH", tmp_path / "missing.yaml")
    theme_review.reset_config_cache()
    assert load_review_config().get("_loaded") is False
    assert classify_row("东方通信", ["光模块"], "光模块") == FALLBACK
    assert classify_frame(pd.DataFrame([{"name": "甲", "reason_raw": "机器人"}])).tolist() == [FALLBACK]


def test_classify_frame_uses_primary_theme() -> None:
    frame = pd.DataFrame(
        [
            {"name": "某股", "primary_theme_name": "光模块"},
            {"name": "某股2", "primary_theme_name": ""},
        ]
    )
    assert classify_frame(frame).tolist() == ["光通信", FALLBACK]


def test_classify_frame_industry_fallback() -> None:
    frame = pd.DataFrame(
        [
            {"name": "某股", "reason_raw": "", "primary_theme_name": "", "industry_fallback": True},
            {"name": "某股2", "reason_raw": "Q84卫生", "primary_theme_name": "Q84卫生"},
        ]
    )
    assert classify_frame(frame).tolist() == [FALLBACK, FALLBACK]


def test_empty_frame() -> None:
    assert classify_frame(pd.DataFrame()).empty


@pytest.mark.parametrize(
    "tag",
    ["网络安全", "AI安全", "数据安全", "抗量子密码", "后量子密码", "抗量子密评", "商用密码"],
)
def test_cybersecurity_category(tag: str) -> None:
    assert classify_row("测试股份", [tag], tag) == "网络安全"
    assert is_review_category("网络安全")


def test_cybersecurity_does_not_match_food_safety() -> None:
    assert classify_row("测试股份", ["食品安全"], "食品安全") != "网络安全"


def test_classify_frame_rescues_singleton_but_preserves_new_group() -> None:
    frame = pd.DataFrame(
        [
            {"name": "奇安信", "reason_raw": "AI攻击风险雷达+AI安全+网络安全", "primary_theme_name": "AI安全"},
            {"name": "优刻得", "reason_raw": "海光天曦上线+AI智算+国产算力", "primary_theme_name": "国产算力"},
            {"name": "王子新材", "reason_raw": "可控核聚变+薄膜电容+军工电子", "primary_theme_name": "可控核聚变"},
            {"name": "国机通用", "reason_raw": "可控核聚变+机器人+流体机械", "primary_theme_name": "可控核聚变"},
        ]
    )
    assert classify_frame(frame).tolist() == ["网络安全", "算力/半导体", "可控核聚变", "可控核聚变"]
