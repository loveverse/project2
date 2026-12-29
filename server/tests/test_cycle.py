"""情绪周期状态机测试。"""

from __future__ import annotations

from qd.features.cycle import apply_stability, classify, confidence_of, position_for_stage

CAPS = {"冰点": 0.10, "修复": 0.30, "启动": 0.50, "发酵": 0.70, "高潮": 0.40, "分歧": 0.20, "退潮": 0.0, "混沌": 0.20}
REGIME = {
    "zt_center_20": 50.0,
    "height_center_20": 5.0,
    "premium_center_20": 1.5,
    "dt_center_60": 12.0,
    "broken_center_60": 0.25,
}


def _row(**kw):
    base = {
        "heat": 50.0, "zt_count": 50, "dt_count": 10, "broken_rate": 0.25,
        "seal_rate": 0.6, "promotion_rate_all": 0.3, "prev_zt_median_ret": 1.0,
        "max_board": 5, "assist_score": 50, "anchor_broken": False,
        "max_board_drop": 0, "theme_leader_break_count": 0,
    }
    base.update(kw)
    return base


def test_classify_retreat():
    stage, _, _ = classify(_row(heat=30, anchor_broken=True, prev_zt_median_ret=-2), REGIME, 50, 1)
    assert stage == "退潮"


def test_classify_freeze():
    stage, _, _ = classify(_row(heat=20, zt_count=20, prev_zt_median_ret=-1, dt_count=15), REGIME, 30, 0)
    assert stage == "冰点"


def test_classify_climax():
    stage, _, _ = classify(_row(heat=85), REGIME, 50, 2)
    assert stage == "高潮"


def test_classify_divergence():
    stage, _, _ = classify(_row(heat=60, anchor_broken=True), REGIME, 50, 2)
    assert stage == "分歧"


def test_classify_expansion():
    stage, _, _ = classify(
        _row(heat=65, assist_score=70, promotion_rate_all=0.5, zt_count=45), REGIME, 40, 2
    )
    assert stage == "发酵"


def test_classify_start():
    stage, _, _ = classify(_row(heat=45, zt_count=60, seal_rate=0.7, max_board=4), REGIME, 40, 1.5)
    assert stage == "启动"


def test_classify_repair():
    stage, _, _ = classify(_row(heat=30, prev_zt_median_ret=0.5, seal_rate=0.55), REGIME, 30, 0.5)
    assert stage == "修复"


def test_classify_chaos():
    stage, _, _ = classify(_row(heat=50, seal_rate=0.5, prev_zt_median_ret=0.5), REGIME, 50, 1)
    assert stage == "混沌"


def test_stability_requires_two_days():
    stable = apply_stability(["修复", "修复", "冰点", "冰点"])
    assert stable == ["混沌", "修复", "混沌", "冰点"]


def test_confidence_and_position():
    ev = {"heat": 70, "zt_rel": 1.2, "height_rel": 1.1, "premium_delta": 1, "broken_rel": 0.8, "promotion_rate_all": 0.5}
    assert confidence_of(ev) == 1.0
    assert position_for_stage("发酵", CAPS) == 0.70
    assert position_for_stage("退潮", CAPS) == 0.0
