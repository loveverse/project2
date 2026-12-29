"""父题材主升周期：根父题材聚合、主升分、锁定/结束/切换与无未来数据。"""

from __future__ import annotations

import json

import pandas as pd

from qd.features.mainline_cycle import (
    build_mainline_cycle,
    build_parent_daily,
    load_theme_taxonomy,
    rank_parents,
    select_cycles,
)
from qd.features.theme_taxonomy import load_taxonomy, theme_id_for, theme_rows
from qd.strategies.base import StrategyContext

TAXONOMY = theme_rows(load_taxonomy())


def _row(date: str, name: str, *, zt: int = 0, board: int = 0, persistence: int = 1,
         level: str = "L2") -> dict:
    return {
        "date": date,
        "theme_id": theme_id_for(name),
        "theme_name": name,
        "theme_level": level,
        "zt_count": zt,
        "max_board": board,
        "persistence": persistence,
    }


def _at(frame: pd.DataFrame, date: str) -> pd.Series:
    hit = frame[frame["date"] == date]
    assert len(hit) == 1, f"{date} 缺失或重复"
    return hit.iloc[0]


def _three_phase_strength() -> pd.DataFrame:
    """合成 7-8 月医药、8-9 月农业、10-11 月高端制造三段主升。"""
    dates = pd.bdate_range("2026-06-01", "2026-11-12").strftime("%Y-%m-%d").tolist()
    rows: list[dict] = []
    for date in dates:
        if "2026-06-23" <= date <= "2026-08-05":
            rows.append(_row(date, "创新药", zt=7, board=5, persistence=4))
            rows.append(_row(date, "CRO", zt=4, board=3, persistence=3))
        else:
            rows.append(_row(date, "创新药", zt=0, board=0, persistence=0))
            rows.append(_row(date, "CRO", zt=0, board=0, persistence=0))

        if "2026-08-20" <= date <= "2026-09-18":
            rows.append(_row(date, "种业", zt=7, board=5, persistence=4))
            rows.append(_row(date, "养殖", zt=5, board=3, persistence=3))
        else:
            rows.append(_row(date, "种业", zt=0, board=0, persistence=0))
            rows.append(_row(date, "养殖", zt=0, board=0, persistence=0))

        if "2026-10-16" <= date <= "2026-11-12":
            rows.append(_row(date, "机器人执行器", zt=8, board=6, persistence=4))
            rows.append(_row(date, "低空经济", zt=5, board=3, persistence=3))
        else:
            rows.append(_row(date, "机器人执行器", zt=0, board=0, persistence=0))
            rows.append(_row(date, "低空经济", zt=0, board=0, persistence=0))
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# 主升组（最近的非伞形父题材）与聚合
# ---------------------------------------------------------------------------
def _group_of(name: str, taxonomy: pd.DataFrame) -> str:
    strength = pd.DataFrame([_row("2026-10-16", name, zt=1, board=1)])
    return str(build_parent_daily(strength, taxonomy, {}).iloc[0]["parent"])


def test_umbrella_parent_is_not_used_as_group_root():
    groups = {
        # 伞形父题材不下钻：机器人/半导体/算力各自成组
        "机器人": "机器人",
        "半导体": "半导体",
        "算力": "算力",
        # 最近的非伞形父题材
        "机器人执行器": "机器人",
        "半导体设备": "半导体",
        "传媒": "传媒",       # 父级消费是伞形
        "创新药": "医药",
        "种业": "农业",
    }
    for name, expected in groups.items():
        assert _group_of(name, TAXONOMY) == expected

    # 配置兜底同样遵守伞形规则
    fallback = load_theme_taxonomy(None, {})
    fallback_groups = dict(zip(fallback["theme_name"], fallback["parent_name"]))
    assert fallback_groups["AI漫剧"] == "人工智能"
    assert fallback_groups["机器人执行器"] == "机器人"
    assert fallback_groups["机器人"] == "机器人"


def test_parent_daily_aggregates_into_non_umbrella_group():
    strength = pd.DataFrame(
        [
            _row("2026-10-16", "机器人执行器", zt=8, board=6, persistence=4),
            _row("2026-10-16", "高端制造", zt=100, board=9, persistence=9, level="L1"),
            _row("2026-10-16", "半导体", zt=2, board=3),
            _row("2026-10-16", "半导体设备", zt=2, board=2),
            _row("2026-10-16", "PCB", zt=1, board=1),
        ]
    )
    parent_daily = build_parent_daily(strength, TAXONOMY, {})
    by_parent = parent_daily.set_index("parent")

    assert set(by_parent.index) == {"机器人", "半导体"}
    robot = by_parent.loc["机器人"]
    assert robot["zt_sum"] == 8
    assert robot["max_board"] == 6
    assert robot["strong_subs"] == 1
    subthemes = json.loads(robot["subthemes_json"])
    assert [item["theme_name"] for item in subthemes] == ["机器人执行器"]

    # 科技是伞形父题材，不再把半导体/设备/PCB 全部吸走
    semi = by_parent.loc["半导体"]
    assert semi["zt_sum"] == 5
    assert "科技" not in by_parent.index


def test_rank_parents_scores_and_ranks_within_day():
    strength = pd.DataFrame(
        [
            # 医药：高度 5、涨停合计 11
            _row("2026-07-01", "创新药", zt=7, board=5, persistence=4),
            _row("2026-07-01", "CRO", zt=4, board=3, persistence=3),
            # 农业：高度 4、涨停合计 5
            _row("2026-07-01", "种业", zt=4, board=4, persistence=4),
            _row("2026-07-01", "养殖", zt=1, board=1, persistence=2),
        ]
    )
    ranked = rank_parents(build_parent_daily(strength, TAXONOMY, {}), {})

    medicine = ranked[ranked["parent"] == "医药"].iloc[0]
    agriculture = ranked[ranked["parent"] == "农业"].iloc[0]
    assert medicine["score"] > agriculture["score"]
    assert medicine["rank"] == 1
    assert agriculture["rank"] == 2
    assert medicine["zt10"] == 11
    assert medicine["zt3"] == 11
    assert medicine["max_board10"] == 5


def test_single_high_board_noise_is_filtered():
    dates = ["2026-10-19", "2026-10-20"]
    rows = [
        # 只有 1 只票靠高板刷分，涨停广度不足
        _row(date, "磁选装备", zt=1, board=6, persistence=4)
        for date in dates
    ]
    cycle = build_mainline_cycle(pd.DataFrame(rows), TAXONOMY, {})
    assert set(cycle["primary_parent"]) == {""}
    assert set(cycle["status"]) == {"空仓"}

    ranked = rank_parents(build_parent_daily(pd.DataFrame(rows), TAXONOMY, {}), {})
    noise = ranked[ranked["parent"] == "磁选装备"].iloc[0]
    assert bool(noise["breadth_ok"]) is False
    assert noise["score"] == 0.0
    assert noise["rank"] > 1

    # 有真实广度的医药同时存在时，噪声不能抢走主线
    mixed = pd.DataFrame(
        rows
        + [
            _row(date, "创新药", zt=6, board=4, persistence=4)
            for date in dates
        ]
    )
    mixed_cycle = build_mainline_cycle(mixed, TAXONOMY, {})
    assert _at(mixed_cycle, dates[-1])["primary_parent"] == "医药"


# ---------------------------------------------------------------------------
# 三段主升周期
# ---------------------------------------------------------------------------
def test_three_mainline_phases_lock_expected_parents():
    strength = _three_phase_strength()
    cycle = build_mainline_cycle(strength, TAXONOMY, {})

    assert list(cycle.columns) == [
        "date", "primary_parent", "locked_parents", "primary_score",
        "secondary_parent", "secondary_score", "status",
        "evidence_json", "eligible_themes_json", "theme_parent_json",
    ]
    assert _at(cycle, "2026-07-15")["primary_parent"] == "医药"
    assert _at(cycle, "2026-09-01")["primary_parent"] == "农业"
    manufacturing = _at(cycle, "2026-11-02")
    # 高端制造是伞形父题材，机器人执行器归到「机器人」主升组
    assert manufacturing["primary_parent"] == "机器人"
    assert json.loads(manufacturing["locked_parents"]) == ["机器人"]

    eligible = json.loads(manufacturing["eligible_themes_json"])
    assert eligible == ["机器人执行器"]
    parent_map = json.loads(manufacturing["theme_parent_json"])
    assert parent_map["机器人执行器"] == "机器人"
    assert parent_map["低空经济"] == "军工"


def test_single_day_tier_fluctuation_keeps_lock():
    dates = pd.bdate_range("2026-06-01", "2026-07-20").strftime("%Y-%m-%d").tolist()
    rows = [
        _row(date, "创新药", zt=0 if date == "2026-07-08" else 7,
             board=0 if date == "2026-07-08" else 5,
             persistence=0 if date == "2026-07-08" else 4)
        for date in dates
    ]
    cycle = build_mainline_cycle(pd.DataFrame(rows), TAXONOMY, {})

    assert _at(cycle, "2026-07-07")["primary_parent"] == "医药"
    # 单日弱势不丢失锁定，次日恢复后继续保持
    assert _at(cycle, "2026-07-08")["primary_parent"] == "医药"
    assert _at(cycle, "2026-07-09")["primary_parent"] == "医药"


def test_cycle_ends_after_five_weak_days():
    dates = pd.bdate_range("2026-06-01", "2026-07-31").strftime("%Y-%m-%d").tolist()
    rows = [
        _row(date, "创新药", zt=7 if index < 15 else 0,
             board=5 if index < 15 else 0,
             persistence=4 if index < 15 else 0)
        for index, date in enumerate(dates)
    ]
    cycle = build_mainline_cycle(pd.DataFrame(rows), TAXONOMY, {})

    # 15 个强势日后连续弱势：第 5 个弱势日结束
    assert cycle.iloc[14]["primary_parent"] == "医药"
    assert cycle.iloc[19]["status"] == "结束"
    assert cycle.iloc[19]["primary_parent"] == ""
    assert json.loads(cycle.iloc[19]["locked_parents"]) == []


def _ranked_rows(scores: dict[str, list[tuple[float, int, int]]]) -> pd.DataFrame:
    """手工排名表：parent -> [(score, zt_sum, max_board), ...]。"""
    dates = ["2026-07-01", "2026-07-02", "2026-07-03", "2026-07-06",
             "2026-07-07", "2026-07-08", "2026-07-09"]
    rows: list[dict] = []
    for parent, series in scores.items():
        for date, (score, zt_sum, max_board) in zip(dates, series):
            rows.append(
                {
                    "date": date, "parent": parent, "score": score,
                    "zt_sum": zt_sum, "max_board": max_board,
                }
            )
    return pd.DataFrame(rows)


def test_locked_parents_capped_at_two_consecutive_days():
    dates = pd.bdate_range("2026-06-01", "2026-07-31").strftime("%Y-%m-%d").tolist()
    rows: list[dict] = []
    for date in dates:
        for name, zt, board in (
            ("创新药", 6, 4),
            ("种业", 6, 4),
            ("机器人执行器", 6, 4),
            ("算力", 6, 4),
        ):
            rows.append(_row(date, name, zt=zt, board=board, persistence=3))
    cycle = build_mainline_cycle(pd.DataFrame(rows), TAXONOMY, {})

    sizes = cycle["locked_parents"].map(lambda value: len(json.loads(value)))
    assert int(sizes.max()) <= 2
    for record in cycle.to_dict("records"):
        locked = json.loads(record["locked_parents"])
        assert len(locked) <= 2
        if record["primary_parent"]:
            assert record["primary_parent"] in locked


def test_switch_after_three_days_of_outperformance():
    ranked = _ranked_rows(
        {
            "医药": [(80, 8, 5)] * 4 + [(60, 1, 1)] * 3,
            "科技": [(20, 1, 1)] * 4 + [(100, 9, 6)] * 3,
        }
    )
    cycle = select_cycles(ranked, {})
    cycle = cycle.sort_values("date").reset_index(drop=True)

    assert cycle.iloc[0]["primary_parent"] == "医药"
    assert cycle.iloc[4]["primary_parent"] == "医药"   # 切换计数 1
    assert cycle.iloc[5]["primary_parent"] == "医药"   # 切换计数 2
    switched = cycle.iloc[6]
    assert switched["primary_parent"] == "科技"
    assert switched["status"] == "切换"
    assert json.loads(switched["locked_parents"]) == ["科技"]


# ---------------------------------------------------------------------------
# 无未来数据与上下文接口
# ---------------------------------------------------------------------------
def test_cycle_only_uses_data_up_to_cutoff():
    strength = _three_phase_strength()
    cutoff = "2026-09-10"
    full = build_mainline_cycle(strength, TAXONOMY, {})

    # T 之后追加极端强势日（医药 + 高端制造同时爆发）
    future = pd.DataFrame(
        [
            _row("2026-11-13", "创新药", zt=50, board=20, persistence=20),
            _row("2026-11-13", "机器人执行器", zt=50, board=20, persistence=20),
        ]
    )
    extended = build_mainline_cycle(
        pd.concat([strength, future], ignore_index=True), TAXONOMY, {}
    )
    truncated = build_mainline_cycle(
        strength[strength["date"] <= cutoff], TAXONOMY, {}
    )

    before = full[full["date"] <= cutoff].reset_index(drop=True)
    extended_before = extended[extended["date"] <= cutoff].reset_index(drop=True)
    pd.testing.assert_frame_equal(before, extended_before)
    pd.testing.assert_frame_equal(before, truncated.reset_index(drop=True))


def test_context_mainline_helpers():
    actuator_id = theme_id_for("机器人执行器")
    history = pd.DataFrame(
        [
            {"date": "2026-11-02", "theme_id": actuator_id,
             "theme_name": "机器人执行器"},
        ]
    )
    ctx = StrategyContext(
        date="2026-11-02",
        market={},
        regime={},
        themes=pd.DataFrame(),
        features=pd.DataFrame(),
        history={},
        anchor_codes=set(),
        config={},
        theme_strength_history=history,
        mainline_cycle={
            "date": "2026-11-02",
            "primary_parent": "机器人",
            "locked_parents": json.dumps(["机器人"], ensure_ascii=False),
            "eligible_themes_json": json.dumps(["机器人执行器"], ensure_ascii=False),
            "theme_parent_json": json.dumps(
                {"机器人执行器": "机器人", "低空经济": "军工", actuator_id: "机器人"},
                ensure_ascii=False,
            ),
        },
    )

    assert ctx.mainline_row()["primary_parent"] == "机器人"
    assert ctx.locked_parents() == ["机器人"]
    assert ctx.mainline_parent_of("机器人执行器") == "机器人"
    assert ctx.mainline_parent_of(actuator_id) == "机器人"
    assert ctx.is_theme_in_mainline("机器人执行器") is True
    assert ctx.is_theme_in_mainline(actuator_id) is True
    # 同属伞形大方向但不在锁定主升组内
    assert ctx.is_theme_in_mainline("低空经济") is False
    assert ctx.is_theme_in_mainline("创新药") is False

    empty = StrategyContext(
        date="2026-11-02", market={}, regime={}, themes=pd.DataFrame(),
        features=pd.DataFrame(), history={}, anchor_codes=set(), config={},
    )
    assert empty.mainline_row() == {}
    assert empty.locked_parents() == []
    assert empty.is_theme_in_mainline("机器人执行器") is False
    assert empty.mainline_parent_of("机器人执行器") == ""
