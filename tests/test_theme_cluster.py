"""题材簇动态分组测试：同花顺复盘分类、家数折叠、周期与三种龙头。"""

from __future__ import annotations

import pandas as pd
import pytest

from qd.features.theme_cluster import build_theme_tree, theme_cycle
from qd.sync.intraday_sync import SNAPSHOT_COLS

FEATURE_COLS = [
    "date", "code", "name", "industry", "boards", "pct_chg", "amount",
    "is_zt", "is_broken", "is_one_word", "zt_5d", "zt_10d", "seal_quality",
]
REASON_COLS = [
    "date", "code", "name", "reason_raw", "primary_theme_name", "float_market_cap",
    "first_seal_time", "seal_amount", "boards",
]


def _feature(date: str, code: str, theme: str, boards: int = 1) -> dict:
    return {
        "date": date, "code": code, "name": code, "industry": theme,
        "boards": boards, "pct_chg": 10.0, "amount": 1e8,
        "is_zt": True, "is_broken": False, "is_one_word": False,
        "zt_5d": boards, "zt_10d": boards, "seal_quality": 0.8,
    }


def _reason(date: str, code: str, theme: str, boards: int = 1, reason_raw: str = "") -> dict:
    return {
        "date": date, "code": code, "name": code, "reason_raw": reason_raw,
        "primary_theme_name": theme, "float_market_cap": 5e9,
        "first_seal_time": "09:45:00", "seal_amount": 1e7, "boards": boards,
    }


def _seed(db, date: str, themes: dict[str, int], boards: dict[str, int] | None = None,
          with_reason: bool = True) -> None:
    features, reasons = [], []
    index = 0
    for theme, count in themes.items():
        for _ in range(count):
            code = f"60{index:04d}"
            board = (boards or {}).get(theme, 1)
            features.append(_feature(date, code, theme, board))
            reasons.append(_reason(date, code, theme, board))
            index += 1
    db.upsert("stock_daily_features", pd.DataFrame(features), FEATURE_COLS)
    if with_reason:
        db.upsert("stock_limit_reason", pd.DataFrame(reasons), REASON_COLS)


def test_dynamic_groups_have_no_hierarchy(tmp_db):
    _seed(tmp_db, "2026-11-04", {"机器人": 9, "商业航天": 2})
    tree = build_theme_tree(tmp_db, "2026-11-04")
    top = {node["theme"]: node for node in tree["nodes"]}
    assert set(top) == {"机器人", "军工/航天"}
    assert "高端制造" not in top and "科技" not in top
    assert top["机器人"]["level"] == "L1"
    assert top["机器人"]["parent"] == ""
    assert top["机器人"]["children"] == []
    assert top["机器人"]["synthetic"] is False
    assert top["机器人"]["zt_count"] == 9
    assert top["军工/航天"]["zt_count"] == 2


def test_new_reason_theme_forms_group(tmp_db):
    _seed(tmp_db, "2026-11-04", {"冰雪产业": 2, "机器人": 2})
    tree = build_theme_tree(tmp_db, "2026-11-04")
    top = {node["theme"]: node for node in tree["nodes"]}
    assert top["冰雪产业"]["zt_count"] == 2
    assert top["冰雪产业"]["level"] == "L1"


def test_single_stock_folded_then_regroups(tmp_db):
    _seed(tmp_db, "2026-11-03", {"机器人": 2, "固态电池": 1})
    day_one = build_theme_tree(tmp_db, "2026-11-03")
    top = {node["theme"]: node for node in day_one["nodes"]}
    assert "固态电池" not in top
    assert top["其他概念"]["zt_count"] == 1

    _seed(tmp_db, "2026-11-04", {"机器人": 2, "固态电池": 2})
    day_two = build_theme_tree(tmp_db, "2026-11-04")
    top = {node["theme"]: node for node in day_two["nodes"]}
    assert top["固态电池"]["zt_count"] == 2
    assert "其他概念" not in top


def test_fallback_node_sorted_last(tmp_db):
    _seed(tmp_db, "2026-11-04", {"机器人": 2, "PCB": 2, "固态电池": 1})
    tree = build_theme_tree(tmp_db, "2026-11-04")
    names = [node["theme"] for node in tree["nodes"]]
    assert names[-1] == "其他概念"
    fallback = tree["nodes"][-1]
    assert fallback["zt_count"] == 1
    assert fallback["state"] == "普通"
    assert fallback["cycle_days"] == 0
    assert fallback["cycle_start"] == ""


def test_small_mainline_state(tmp_db):
    _seed(tmp_db, "2026-11-03", {"机器人": 6}, {"机器人": 2})
    _seed(tmp_db, "2026-11-04", {"机器人": 6}, {"机器人": 2})
    tree = build_theme_tree(tmp_db, "2026-11-04")
    radar = {item["theme"]: item for item in tree["radar"]}
    assert radar["机器人"]["state"] == "小主线"
    assert radar["机器人"]["zt_count"] == 6


def test_fade_state(tmp_db):
    _seed(tmp_db, "2026-11-03", {"机器人": 6}, {"机器人": 2})
    _seed(tmp_db, "2026-11-04", {"机器人": 2}, {"机器人": 1})
    tree = build_theme_tree(tmp_db, "2026-11-04")
    radar = {item["theme"]: item for item in tree["radar"]}
    assert radar["机器人"]["state"] == "退潮"


def test_reason_missing_fallback(tmp_db):
    _seed(tmp_db, "2026-11-04", {"半导体": 6}, with_reason=False)
    tree = build_theme_tree(tmp_db, "2026-11-04")
    assert tree["available"] is True
    assert "兜底" in tree["data_note"]
    assert [node["theme"] for node in tree["nodes"]] == ["其他概念"]
    assert tree["nodes"][0]["zt_count"] == 6


def test_empty_day(tmp_db):
    tree = build_theme_tree(tmp_db, "2026-11-04")
    assert tree["available"] is False
    assert tree["nodes"] == []
    assert tree["live"] is False


def test_cycle_orders_by_duration(tmp_db):
    _seed(tmp_db, "2026-11-03", {"机器人": 6}, {"机器人": 2})
    _seed(tmp_db, "2026-11-04", {"机器人": 3, "固态电池": 9})
    tree = build_theme_tree(tmp_db, "2026-11-04")
    names = [node["theme"] for node in tree["nodes"]]
    assert names[0] == "机器人"
    robot = next(node for node in tree["nodes"] if node["theme"] == "机器人")
    assert robot["cycle_days"] == 2
    assert robot["cycle_start"] == "2026-11-03"
    assert robot["cycle_active"] is True
    battery = next(node for node in tree["nodes"] if node["theme"] == "固态电池")
    assert battery["cycle_days"] == 1


def test_cycle_ended_hidden(tmp_db):
    _seed(tmp_db, "2026-11-01", {"机器人": 6}, {"机器人": 2})
    _seed(tmp_db, "2026-11-02", {"固态电池": 3})
    _seed(tmp_db, "2026-11-03", {"固态电池": 3})
    _seed(tmp_db, "2026-11-04", {"固态电池": 4})
    tree = build_theme_tree(tmp_db, "2026-11-04")
    names = [node["theme"] for node in tree["nodes"]]
    assert "机器人" not in names
    battery = next(node for node in tree["nodes"] if node["theme"] == "固态电池")
    assert battery["cycle_start"] == "2026-11-02"
    assert battery["cycle_days"] == 3


def test_intraday_frame_marks_live(tmp_db):
    date = "2026-11-04"
    snapshots = pd.DataFrame([
        {
            "date": date, "ts": f"{date} 10:05:00", "code": "600001", "name": "甲",
            "price": 11.0, "pct_chg": 10.0, "open": 10.5, "high": 11.0, "low": 10.4,
            "preclose": 10.0, "volume": 1e6, "amount": 1e8, "turnover": 1.0,
            "is_zt": True, "is_broken": False, "is_dt": False, "boards": 1,
            "theme": "机器人", "theme_code": "",
        },
        {
            "date": date, "ts": f"{date} 10:05:00", "code": "600002", "name": "乙",
            "price": 22.0, "pct_chg": 10.0, "open": 21.0, "high": 22.0, "low": 20.8,
            "preclose": 20.0, "volume": 1e6, "amount": 1e8, "turnover": 1.0,
            "is_zt": True, "is_broken": False, "is_dt": False, "boards": 1,
            "theme": "机器人", "theme_code": "",
        },
    ])
    tmp_db.upsert("intraday_snapshots", snapshots, SNAPSHOT_COLS)
    tmp_db.upsert(
        "stock_limit_reason",
        pd.DataFrame([
            _reason(date, "600001", "机器人", reason_raw="机器人"),
            _reason(date, "600002", "机器人", reason_raw="机器人"),
        ]),
        REASON_COLS,
    )
    tree = build_theme_tree(tmp_db, date)
    assert tree["available"] is True
    assert tree["live"] is True
    assert tree["data_time"] == "10:05"
    assert "盘中数据，更新至 10:05" in tree["data_note"]
    assert tree["nodes"][0]["theme"] == "机器人"
    assert tree["nodes"][0]["zt_count"] == 2


CYCLE_FEATURE_COLS = [
    "date", "code", "name", "industry", "close", "preclose", "pct_chg", "amount",
    "boards", "is_zt", "is_broken", "is_one_word", "is_dt", "zt_5d", "zt_10d",
    "seal_quality",
]
CYCLE_REASON_COLS = [
    "date", "code", "name", "reason_raw", "primary_theme_name", "float_market_cap",
    "first_seal_time", "seal_amount", "boards",
]


def _seed_cycle(db, days: list[tuple[str, dict[str, dict]]]) -> None:
    """按日线维度灌入周期测试数据；未列出的个股按非涨停处理。"""
    features, reasons = [], []
    for date, rows in days:
        for code, spec in rows.items():
            boards = int(spec.get("boards", 0))
            close = float(spec.get("close", 10.0))
            preclose = float(spec.get("preclose", close))
            features.append({
                "date": date, "code": code, "name": spec.get("name", code),
                "industry": "机器人", "close": close, "preclose": preclose,
                "pct_chg": round((close / preclose - 1) * 100, 4) if preclose else 0.0,
                "amount": float(spec.get("amount", 1e8)),
                "boards": boards, "is_zt": boards > 0, "is_broken": False,
                "is_one_word": False, "is_dt": bool(spec.get("is_dt", False)),
                "zt_5d": boards, "zt_10d": boards, "seal_quality": 0.8,
            })
            if boards > 0:
                reasons.append({
                    "date": date, "code": code, "name": spec.get("name", code),
                    "reason_raw": "机器人", "primary_theme_name": "机器人",
                    "float_market_cap": 5e9, "first_seal_time": spec.get("seal", ""),
                    "seal_amount": 1e7, "boards": boards,
                })
    db.upsert("stock_daily_features", pd.DataFrame(features), CYCLE_FEATURE_COLS)
    if reasons:
        db.upsert("stock_limit_reason", pd.DataFrame(reasons), CYCLE_REASON_COLS)


def _day(*specs: tuple[str, int, str, float]) -> dict[str, dict]:
    """(code, boards, seal, close) → 个股当日规格。"""
    return {
        code: {"boards": boards, "seal": seal, "close": close, "name": code}
        for code, boards, seal, close in specs
    }


def test_cycle_backfills_launch_first_board_and_updates_gain_leader(tmp_db):
    dates = ["2026-10-09", "2026-10-12", "2026-10-13", "2026-10-14", "2026-10-15"]
    days = [
        ("2026-10-09", {
            "600001": {"close": 10.0, "preclose": 10.0},
            "600002": {"close": 10.0, "preclose": 10.0},
            "600003": {"close": 10.0, "preclose": 10.0},
            "600004": {"close": 10.0, "preclose": 10.0},
            "600005": {"close": 10.0, "preclose": 10.0},
        }),
        ("2026-10-12", _day(("600001", 1, "09:35:00", 11.0))),
        ("2026-10-13", {
            **_day(("600001", 2, "09:35:00", 12.1)),
            **_day(("600002", 1, "09:40:00", 11.0)),
            **_day(("600003", 1, "10:00:00", 10.5)),
        }),
        ("2026-10-14", {
            **_day(("600001", 3, "09:35:00", 14.0)),
            **_day(("600002", 2, "09:40:00", 12.1)),
            **_day(("600003", 1, "10:00:00", 10.5)),
            **_day(("600004", 1, "10:10:00", 10.5)),
            **_day(("600005", 1, "10:20:00", 10.5)),
        }),
        ("2026-10-15", {
            **_day(("600001", 0, "", 12.0)),
            **_day(("600002", 3, "09:40:00", 13.31)),
            **_day(("600003", 1, "10:00:00", 10.5)),
            **_day(("600004", 1, "10:10:00", 10.5)),
            **_day(("600005", 1, "10:20:00", 10.5)),
        }),
    ]
    _seed_cycle(tmp_db, days)

    cycle = theme_cycle(tmp_db, "机器人", "2026-10-14", dates=dates[:4], category="机器人")
    assert cycle["cycle_start"] == "2026-10-12"  # 回填到启动首板日
    assert cycle["cycle_days"] == 3
    assert cycle["cycle_launch_leader"]["code"] == "600001"
    assert cycle["cycle_launch_leader"]["date"] == "2026-10-12"
    assert cycle["cycle_launch_leader"]["boards"] == 1

    cycle = theme_cycle(tmp_db, "机器人", "2026-10-15", dates=dates, category="机器人")
    assert cycle["cycle_start"] == "2026-10-12"
    assert cycle["cycle_leader"]["code"] == "600001"
    assert cycle["cycle_launch_leader"]["code"] == "600001"
    # 涨幅龙被超过后更新：A 峰值 40% 但当前仅 20%，B 当前 33.1% 最高
    gain = cycle["cycle_gain_leader"]
    assert gain["code"] == "600002"
    assert gain["gain_now"] == pytest.approx(0.331, abs=1e-3)
    assert gain["gain_peak"] == pytest.approx(0.4, abs=1e-3)
    assert gain["peak_date"] == "2026-10-14"
    assert cycle["cycle_stages"][0]["leader"] == {"code": "600001", "name": "600001"}
    assert cycle["cycle_stages"][0]["leader_reason"] == "启动首板"


def _stage_days(seal_by_code: dict[str, str], extra: dict[str, dict[int, int]]) -> list[tuple[str, dict[str, dict]]]:
    """构造一阶段龙头 A 断板、B/E 接棒的阶段切换数据。

    ``extra`` 追加个股在各交易日的板数（key 为 dates 下标）。
    """
    dates = ["2026-10-09", "2026-10-12", "2026-10-13", "2026-10-14", "2026-10-15", "2026-10-16"]
    plan: dict[str, dict[int, int]] = {
        "600101": {1: 1, 2: 2, 3: 3, 4: 4},
        "600102": {3: 1, 4: 2, 5: 3},
        "600103": {1: 1, 2: 1, 3: 1, 4: 1, 5: 1},
        "600104": {1: 1, 2: 1, 3: 1, 4: 1, 5: 1},
    }
    plan.update(extra)
    days: list[tuple[str, dict[str, dict]]] = [(dates[0], {
        "600101": {"close": 10.0, "preclose": 10.0},
        "600102": {"close": 10.0, "preclose": 10.0},
        "600103": {"close": 10.0, "preclose": 10.0},
        "600104": {"close": 10.0, "preclose": 10.0},
        "600105": {"close": 10.0, "preclose": 10.0},
    })]
    for index, date in enumerate(dates[1:], start=1):
        rows: dict[str, dict] = {}
        for code, boards_map in plan.items():
            boards = boards_map.get(index, 0)
            rows[code] = {
                "boards": boards,
                "seal": seal_by_code.get(code, "") if boards else "",
                "close": 10.0 + index * 0.1,
                "name": code,
            }
        days.append((date, rows))
    return days


def test_cycle_stages_are_contiguous_and_backdate_to_new_leader(tmp_db):
    dates = ["2026-10-09", "2026-10-12", "2026-10-13", "2026-10-14", "2026-10-15", "2026-10-16"]
    _seed_cycle(tmp_db, _stage_days({"600101": "09:30:00", "600102": "09:50:00"}, {}))

    cycle = theme_cycle(tmp_db, "机器人", "2026-10-16", dates=dates, category="机器人")
    stages = cycle["cycle_stages"]
    assert [item["stage"] for item in stages] == [1, 2]
    assert stages[0]["start"] == "2026-10-12"
    assert stages[0]["end"] == "2026-10-13"
    assert stages[0]["leader"]["code"] == "600101"
    # 二阶段起点回溯到新龙头 B 本轮连续涨停首日（10-14），而非切换日 10-16
    assert stages[1]["start"] == "2026-10-14"
    assert stages[1]["end"] == "2026-10-16"
    assert stages[1]["leader"]["code"] == "600102"
    # 区间连续、不重叠
    for left, right in zip(stages, stages[1:]):
        assert dates.index(left["end"]) + 1 == dates.index(right["start"])
    assert cycle["stage"] == 2
    assert cycle["stage_label"] == "二阶段"
    assert cycle["stage_start"] == "2026-10-14"
    assert cycle["stage_leader"]["code"] == "600102"
    # 周期龙固定为启动首板 A
    assert cycle["cycle_launch_leader"]["code"] == "600101"


def test_stage_leader_prefers_earliest_first_seal(tmp_db):
    dates = ["2026-10-09", "2026-10-12", "2026-10-13", "2026-10-14", "2026-10-15", "2026-10-16"]
    _seed_cycle(tmp_db, _stage_days(
        {"600101": "09:30:00", "600102": "09:50:00", "600105": "09:31:00"},
        {"600105": {3: 1, 4: 2, 5: 3}},
    ))

    cycle = theme_cycle(tmp_db, "机器人", "2026-10-16", dates=dates, category="机器人")
    stage = cycle["cycle_stages"][-1]
    assert stage["start"] == "2026-10-14"
    # B 与 E 切换日同板高，E 在阶段起点当日首封更早
    assert stage["leader"]["code"] == "600105"
    assert stage["leader_reason"] == "首封最早"


def test_stage_leader_falls_back_to_earlier_first_zt(tmp_db):
    dates = ["2026-10-09", "2026-10-12", "2026-10-13", "2026-10-14", "2026-10-15", "2026-10-16"]
    _seed_cycle(tmp_db, _stage_days(
        {"600101": "09:30:00", "600102": "", "600105": ""},
        {"600105": {1: 1, 3: 1, 4: 2, 5: 3}},
    ))

    cycle = theme_cycle(tmp_db, "机器人", "2026-10-16", dates=dates, category="机器人")
    stage = cycle["cycle_stages"][-1]
    assert stage["start"] == "2026-10-14"
    # 阶段起点当日无首封时间，回退到周期内首次涨停更早的 E（10-12）
    assert stage["leader"]["code"] == "600105"
    assert stage["leader_reason"] == "周期内首次涨停更早"


MEMBERSHIP_COLS = ["code", "theme_code", "theme_name", "source", "is_primary", "quality", "as_of"]


def _seed_gain_case(db) -> list[str]:
    """A 涨幅 200% 但不在板块成员，B 涨幅 100% 且在机器人概念成员。"""
    dates = ["2026-10-09", "2026-10-12", "2026-10-13", "2026-10-14"]
    _seed_cycle(db, [
        ("2026-10-09", {
            "600001": {"close": 10.0, "preclose": 10.0},
            "600002": {"close": 10.0, "preclose": 10.0},
            "600003": {"close": 10.0, "preclose": 10.0},
        }),
        ("2026-10-12", {
            **_day(("600001", 1, "09:31:00", 11.0)),
            **_day(("600002", 1, "09:35:00", 11.0)),
            **_day(("600003", 1, "09:40:00", 10.2)),
        }),
        ("2026-10-13", {
            **_day(("600001", 1, "09:31:00", 20.0)),
            **_day(("600002", 1, "09:35:00", 15.0)),
            **_day(("600003", 1, "09:40:00", 10.2)),
        }),
        ("2026-10-14", {
            **_day(("600001", 1, "09:31:00", 30.0)),
            **_day(("600002", 1, "09:35:00", 20.0)),
            **_day(("600003", 1, "09:40:00", 10.2)),
        }),
    ])
    return dates


def _seed_membership(db, pairs: list[tuple[str, str, str]]) -> None:
    db.upsert("stock_theme_membership", pd.DataFrame([
        {
            "code": code, "theme_code": theme_code, "theme_name": theme_name,
            "source": "eastmoney", "is_primary": True, "quality": "ok",
            "as_of": "2026-10-14",
        }
        for code, theme_code, theme_name in pairs
    ]), MEMBERSHIP_COLS)


def test_gain_leader_restricted_to_category_members(tmp_db):
    dates = _seed_gain_case(tmp_db)
    _seed_membership(tmp_db, [
        ("600002", "BK1090", "机器人概念"),
        ("600099", "BK1184", "人形机器人"),
    ])

    cycle = theme_cycle(tmp_db, "机器人", "2026-10-14", dates=dates, category="机器人")
    gain = cycle["cycle_gain_leader"]
    assert gain["candidate_scope"] == "member"
    assert gain["code"] == "600002"
    assert gain["gain_now"] == pytest.approx(1.0, abs=1e-3)
    assert gain["gain_peak"] == pytest.approx(1.0, abs=1e-3)


def test_gain_leader_falls_back_to_all_cycle_members_without_board_rows(tmp_db):
    dates = _seed_gain_case(tmp_db)

    cycle = theme_cycle(tmp_db, "机器人", "2026-10-14", dates=dates, category="机器人")
    gain = cycle["cycle_gain_leader"]
    assert gain["candidate_scope"] == "cycle"
    assert gain["code"] == "600001"
    assert gain["gain_now"] == pytest.approx(2.0, abs=1e-3)
