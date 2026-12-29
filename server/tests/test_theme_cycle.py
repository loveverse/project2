"""板块六阶段周期引擎测试：合成单板块序列覆盖六阶段与兜底。"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from qd.features.theme_cycle import (
    INSUFFICIENT,
    apply_theme_stability,
    classify_theme_sequence,
    enrich_theme_cycle,
)

BASE = {
    "zt_count": 2,
    "broken_count": 0,
    "max_board": 2,
    "zt_1": 2,
    "zt_2": 0,
    "zt_3": 0,
    "zt_4plus": 0,
    "zt_1_ratio": 1.0,
    "theme_days": 1,
    "heat": 30.0,
    "leader_state": "涨停",
    "divergence_flag": False,
    "index_close": 100.0,
    "index_pct": 0.0,
    "rs_5d": 0.0,
    "rs_10d": 0.0,
    "rs_20d": 0.0,
}


def make_board(
    n: int = 30,
    theme: str = "机器人",
    theme_code: str = "BK0490",
    overrides: dict | None = None,
    patches: dict[int, dict] | None = None,
) -> pd.DataFrame:
    """构造单板块日线；patches 的 key 为相对末尾的偏移（-1=最后一行）。"""
    dates = pd.bdate_range("2024-01-02", periods=n).strftime("%Y-%m-%d").tolist()
    base = dict(BASE)
    base.update(overrides or {})
    rows = []
    for i, date in enumerate(dates):
        row = dict(base)
        row["date"] = date
        row["theme"] = theme
        row["theme_code"] = theme_code
        patch = (patches or {}).get(i - n)
        if patch:
            row.update(patch)
        rows.append(row)
    return pd.DataFrame(rows)


def _last(frame: pd.DataFrame, column: str):
    return frame[column].iloc[-1]


# ---------------------------------------------------------------------------
# 六个阶段
# ---------------------------------------------------------------------------
def test_retreat_when_zt_halves_and_leader_broken():
    frame = make_board(
        overrides={"zt_count": 4, "max_board": 3, "heat_pct": 0.30},
        patches={
            -1: {
                "zt_count": 1, "leader_state": "断板", "broken_count": 1,
                "index_close": 95.0, "heat_pct": 0.30,
            }
        },
    )
    out = classify_theme_sequence(frame)
    assert _last(out, "raw_cycle_stage") == "退潮"
    assert _last(out, "cycle_stage") == "退潮"


def test_freeze_low_heat_and_flat_index():
    frame = make_board(overrides={"zt_count": 1, "leader_state": "无", "heat_pct": 0.15})
    out = classify_theme_sequence(frame)
    assert _last(out, "raw_cycle_stage") == "冰点"
    assert _last(out, "cycle_stage") == "冰点"


def test_climax_high_heat_and_height():
    frame = make_board(
        overrides={
            "zt_count": 6, "max_board": 5, "heat_pct": 0.90,
            "rs_5d": 3.0, "leader_state": "涨停",
        }
    )
    out = classify_theme_sequence(frame)
    assert _last(out, "raw_cycle_stage") == "高潮"
    assert _last(out, "cycle_stage") == "高潮"
    assert _last(out, "cycle_score") == pytest.approx(94.0)


def test_divergence_when_leader_broken_and_heat_still_high():
    frame = make_board(
        overrides={"zt_count": 4, "max_board": 3, "heat_pct": 0.70},
        patches={-1: {"leader_state": "断板", "broken_count": 1}},
    )
    out = classify_theme_sequence(frame)
    assert _last(out, "raw_cycle_stage") == "分歧"
    assert _last(out, "cycle_stage") == "分歧"


def test_expansion_ladder_and_leader_alive():
    frame = make_board(
        overrides={
            "zt_count": 4, "max_board": 3, "zt_2": 1, "theme_days": 3,
            "heat_pct": 0.50, "leader_state": "涨停", "broken_count": 0,
        }
    )
    out = classify_theme_sequence(frame)
    assert _last(out, "raw_cycle_stage") == "发酵"
    assert _last(out, "cycle_stage") == "发酵"


def test_start_requires_two_day_confirmation():
    frame = make_board(
        overrides={
            "zt_count": 1, "zt_1": 1, "heat_pct": 0.20,
            "index_pct": 0.0, "leader_state": "涨停", "broken_count": 0,
        },
        patches={
            -2: {"zt_count": 3, "zt_1": 3, "zt_1_ratio": 0.8, "heat_pct": 0.40, "index_pct": 1.0},
            -1: {"zt_count": 3, "zt_1": 3, "zt_1_ratio": 0.8, "heat_pct": 0.40, "index_pct": 1.0},
        },
    )
    out = classify_theme_sequence(frame)
    assert out["raw_cycle_stage"].iloc[-2] == "启动"
    # 高涨停（zt>=3）的启动首日不降级为冰点，避免“28 家涨停却显示冰点”
    assert out["cycle_stage"].iloc[-2] == "启动"
    assert out["raw_cycle_stage"].iloc[-1] == "启动"
    assert out["cycle_stage"].iloc[-1] == "启动"


def test_low_zt_start_still_requires_confirmation():
    frame = make_board(
        # 前面的底稿保持冰点，确保 -2 的“启动”是首日、尚未确认
        overrides={
            "zt_count": 1, "zt_1": 1, "heat_pct": 0.20,
            "index_pct": 0.0, "leader_state": "涨停", "broken_count": 0,
        },
        patches={
            -2: {"zt_count": 2, "zt_1": 2, "zt_1_ratio": 1.0, "heat_pct": 0.40, "index_pct": 1.0},
            -1: {"zt_count": 2, "zt_1": 2, "zt_1_ratio": 1.0, "heat_pct": 0.40, "index_pct": 1.0},
        },
    )
    out = classify_theme_sequence(frame)
    assert out["raw_cycle_stage"].iloc[-2] == "启动"
    # 低涨停（zt<3）首日未确认：仍落到保守的冰点
    assert out["cycle_stage"].iloc[-2] == "冰点"


def test_fallback_stage_uses_heat_and_theme_days():
    # 热度低但未到冰点阈值 → 兜底为冰点
    low = make_board(overrides={"zt_count": 1, "theme_days": 1, "heat_pct": 0.30, "leader_state": "无"})
    out = classify_theme_sequence(low)
    assert _last(out, "cycle_stage") == "冰点"

    # 热度中位、题材已延续但未形成梯队 → 兜底为发酵
    mid = make_board(overrides={"zt_count": 2, "theme_days": 3, "heat_pct": 0.40, "leader_state": "涨停"})
    out = classify_theme_sequence(mid)
    assert _last(out, "raw_cycle_stage") == "发酵"


def test_insufficient_history():
    frame = make_board(n=10)
    out = classify_theme_sequence(frame)
    assert set(out["cycle_stage"]) == {INSUFFICIENT}
    assert out["cycle_score"].tolist() == [50.0] * 10
    assert out["confidence"].tolist() == [0.3] * 10
    evidence = json.loads(out["evidence_json"].iloc[-1])
    assert evidence["reason"] == "insufficient_history"


def test_heat_pct_rolling_percentile_when_missing():
    frame = make_board(n=30)
    frame["heat"] = np.arange(10.0, 40.0)
    frame = frame.drop(columns=["heat_pct"], errors="ignore")
    out = classify_theme_sequence(frame)
    evidence = json.loads(out["evidence_json"].iloc[-1])
    assert evidence["heat_pct"] == pytest.approx(1.0)


def test_apply_theme_stability():
    assert apply_theme_stability(["启动", "启动", "冰点", "冰点", "高潮"]) == [
        "冰点", "启动", "冰点", "冰点", "高潮",
    ]


# ---------------------------------------------------------------------------
# enrich：分组、指数与退化
# ---------------------------------------------------------------------------
def _theme_index(dates: list[str], theme_code: str, pct: float = 1.0) -> pd.DataFrame:
    closes = 100.0 * np.cumprod(np.repeat(1.0 + pct / 100.0, len(dates)))
    return pd.DataFrame(
        {"theme_code": theme_code, "date": dates, "close": closes, "pct_chg": pct}
    )


def test_enrich_groups_themes_without_cross_contamination():
    dates = pd.bdate_range("2024-01-02", periods=30).strftime("%Y-%m-%d").tolist()
    a = make_board(overrides={"zt_count": 2, "max_board": 5}, theme="机器人", theme_code="BK0490")
    a["heat"] = np.linspace(10.0, 90.0, len(a))
    a.loc[a.index[-1], ["zt_count", "max_board", "zt_2"]] = [6, 5, 1]
    b = make_board(
        overrides={"zt_count": 1, "max_board": 1, "leader_state": "无"},
        theme="银行", theme_code="BK0800",
    )
    b["heat"] = np.linspace(90.0, 10.0, len(b))
    b.loc[b.index[-1], "zt_count"] = 1

    theme_daily = pd.concat([a, b], ignore_index=True)
    index = pd.concat(
        [_theme_index(dates, "BK0490", 1.0), _theme_index(dates, "BK0800", -1.0)],
        ignore_index=True,
    )
    market_index = pd.DataFrame({"date": dates, "close": 100.0, "pct_chg": 0.0})

    out = enrich_theme_cycle(theme_daily, index, market_index)
    assert len(out) == 60

    last_a = out[(out["theme_code"] == "BK0490")].sort_values("date").iloc[-1]
    last_b = out[(out["theme_code"] == "BK0800")].sort_values("date").iloc[-1]
    assert last_a["cycle_stage"] == "高潮"
    assert last_b["cycle_stage"] == "冰点"
    # 两个板块的 RS 与热度各自独立
    assert last_a["rs_5d"] > 0
    assert last_b["rs_5d"] < 0
    assert last_a["heat_pct"] > 0.85
    assert last_b["heat_pct"] < 0.2


def test_enrich_without_index_degrades_to_zt_strength():
    frame = make_board(overrides={"zt_count": 2})
    market = pd.DataFrame(
        {"date": frame["date"], "zt_count": 5}
    )
    out = enrich_theme_cycle(frame, theme_index=None, market_index=None, market=market)
    assert out["index_close"].isna().all()
    assert out["rs_5d"].notna().all()
    # 板块近 5 日涨停均值 2，市场 5 → 强度差 -3
    assert out["rs_5d"].iloc[-1] == pytest.approx(-3.0)
    assert out["cycle_stage"].iloc[-1] != INSUFFICIENT
