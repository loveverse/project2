"""三层题材分类、风格标签剔除、别名合并与唯一主因测试。"""

from __future__ import annotations

import json

import pandas as pd

from qd.features.theme_taxonomy import (
    PRIMARY_COLS,
    THEME_ROW_COLS,
    load_taxonomy,
    normalize_tag,
    select_primary,
    split_reason_tags,
    theme_id_for,
    theme_rows,
)

TAX = load_taxonomy()


def _reasons() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "date": "2024-01-02", "code": "600001",
                "reason_tags": ["光模块", "PCB"], "industry": "通信设备",
            },
            {
                "date": "2024-01-02", "code": "600002",
                "reason_tags": "光模块+液冷", "industry": "通信设备",
            },
            {
                "date": "2024-01-02", "code": "600003",
                "reason_tags": ["创新药"], "industry": "化学制药",
            },
        ]
    )


def test_split_reason_tags_keeps_original_words():
    tags = split_reason_tags("拟收购存储公司+建筑幕墙+跨界转型")
    assert tags == ["拟收购存储公司", "建筑幕墙", "跨界转型"]
    # 其他分隔符、去空与去重
    assert split_reason_tags("光模块/CPO、液冷｜PCB；算力,并购重组") == [
        "光模块", "CPO", "液冷", "PCB", "算力", "并购重组",
    ]
    assert split_reason_tags(json.dumps(["光模块", "光模块", "PCB"])) == ["光模块", "PCB"]


def test_style_tags_are_not_l2():
    for tag in ("融资融券", "HS300_", "基金重仓", "百元股"):
        item = TAX.resolve(tag)
        assert item["is_style"] is True
        assert item["level"] == "STYLE"
        assert item["known"] is True


def test_style_only_falls_back_to_industry_as_l2():
    frame = pd.DataFrame(
        [{
            "date": "2024-01-02", "code": "600001",
            "reason_tags": "融资融券+HS300_+基金重仓", "industry": "半导体",
        }]
    )
    out = select_primary(frame, TAX)
    row = out.iloc[0]
    assert row["primary_level"] == "L2"
    assert row["primary_theme_name"] == "半导体"
    assert row["primary_specificity"] == 0.4
    matched = json.loads(row["matched_themes_json"])
    # 风格标签保留在展示字段中，但都标记为 STYLE；兜底行业是唯一的 L2
    assert {item["theme_name"] for item in matched} == {
        "融资融券", "HS300_", "基金重仓", "半导体",
    }
    assert {item["theme_name"] for item in matched if item["is_style"]} == {
        "融资融券", "HS300_", "基金重仓",
    }
    fallback = [item for item in matched if not item["is_style"]]
    assert len(fallback) == 1
    assert fallback[0]["theme_name"] == "半导体"
    assert fallback[0]["level"] == "L2"


def test_alias_merges_into_same_theme_id():
    names = ("光模块", "光通信模块", "CPO", "光模块(CPO)")
    items = [TAX.resolve(name) for name in names]
    assert {item["theme_id"] for item in items} == {TAX.resolve("光模块")["theme_id"]}
    assert {item["theme_name"] for item in items} == {"光模块"}
    assert {item["level"] for item in items} == {"L2"}
    assert theme_id_for("CPO") == theme_id_for("光模块")
    assert normalize_tag("光模块（CPO）") == "光模块"


def test_broad_theme_is_l1():
    item = TAX.resolve("化工")
    assert item["level"] == "L1"
    assert item["theme_name"] == "化工"
    assert item["specificity"] == 0.3


def test_select_primary_is_unique_and_not_double_counted():
    out = select_primary(_reasons(), TAX)
    assert list(out.columns) == PRIMARY_COLS
    assert len(out) == 3
    assert not out.duplicated(["date", "code"]).any()

    # 每只股票只进入一个主因，按主因聚合后的家数总和等于股票数
    counts = out.groupby("primary_theme_name")["code"].nunique()
    assert int(counts.sum()) == len(out)
    assert int(counts.max()) == 2
    assert set(counts.index) == {"光模块", "创新药"}

    # 多标签仍保留在 matched_themes_json，只是不参与主因计数
    row = out.set_index("code").loc["600001"]
    matched = {item["theme_name"] for item in json.loads(row["matched_themes_json"])}
    assert matched == {"光模块", "PCB"}


def test_unknown_tag_is_kept_as_pending():
    unknown = "未收录的测试题材"
    item = TAX.resolve(unknown)
    assert item["known"] is False
    assert item["level"] == "L2"
    assert item["theme_id"].startswith("R_")

    frame = pd.DataFrame(
        [{"date": "2024-01-02", "code": "600001", "reason_tags": unknown, "industry": ""}]
    )
    out = select_primary(frame, TAX)
    assert out.iloc[0]["primary_theme_name"] == unknown
    assert bool(out.iloc[0]["primary_known"]) is False


def test_event_tags_do_not_take_primary():
    frame = pd.DataFrame(
        [
            {"date": "2026-10-23", "code": "001283", "reason_tags": "机器人电池+智能眼镜电池+三季报增长", "industry": "电池"},
            {"date": "2026-10-23", "code": "002241", "reason_tags": "机器人+智能眼镜+精密零组件", "industry": "消费电子"},
        ]
    )
    out = select_primary(frame, TAX).set_index("code")
    assert out.loc["001283", "primary_theme_name"] == "机器人"
    assert out.loc["002241", "primary_theme_name"] == "机器人"


def test_cluster_beats_raw_order():
    frame = pd.DataFrame(
        [
            {"date": "2026-10-23", "code": "600001", "reason_tags": "PCB+光模块", "industry": "通信设备"},
            {"date": "2026-10-23", "code": "600002", "reason_tags": "光模块+液冷", "industry": "通信设备"},
        ]
    )
    out = select_primary(frame, TAX).set_index("code")
    # 光模块成簇（2 家），PCB 只有 1 家，因此优先成簇
    assert out.loc["600001", "primary_theme_name"] == "光模块"


def test_first_l2_when_no_cluster():
    frame = pd.DataFrame(
        [{"date": "2026-10-23", "code": "600001", "reason_tags": "PCB+液冷", "industry": "通信设备"}]
    )
    out = select_primary(frame, TAX)
    assert out.iloc[0]["primary_theme_name"] == "PCB"


def test_l1_policy_tag_falls_back_to_l2():
    frame = pd.DataFrame(
        [{"date": "2026-10-23", "code": "600001", "reason_tags": "政策区域+黄金+一季报扭亏", "industry": "有色金属矿采选业"}]
    )
    out = select_primary(frame, TAX)
    assert out.iloc[0]["primary_theme_name"] == "黄金"


def test_primary_is_stable_across_repeated_runs():
    frame = _reasons()
    first = select_primary(frame, TAX)
    second = select_primary(frame.copy(), TAX)
    pd.testing.assert_frame_equal(first, second)

    shuffled = frame.sample(frac=1.0, random_state=7)
    reordered = select_primary(shuffled, TAX)
    pd.testing.assert_frame_equal(first, reordered)


def test_theme_rows_contract():
    rows = theme_rows(TAX)
    assert list(rows.columns) == THEME_ROW_COLS
    assert rows["theme_id"].str.startswith("R_").all()

    light = rows[rows["theme_name"] == "光模块"].iloc[0]
    assert light["level"] == "L2"
    assert light["parent_id"] == theme_id_for("通信")
    assert "光通信模块" in light["aliases"]

    style = rows[rows["is_style"]]
    assert not style.empty
    assert style["level"].eq("STYLE").all()
