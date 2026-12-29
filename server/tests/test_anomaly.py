"""异动规则库与绕异动空间测试（不依赖网络）。"""

from __future__ import annotations

import pandas as pd

from qd.features.anomaly import (
    anomaly_snapshot,
    board_key,
    compute_anomaly,
    load_rules,
)


def _frames(pcts: list[float], start: str = "2024-01-02") -> tuple[pd.DataFrame, pd.DataFrame]:
    dates = [d.strftime("%Y-%m-%d") for d in pd.bdate_range(start, periods=len(pcts))]
    close = 10.0 * (1 + pd.Series(pcts, dtype=float) / 100).cumprod()
    bars = pd.DataFrame({"date": dates, "close": close.to_numpy(), "pct_chg": pcts})
    index = pd.DataFrame({"date": dates, "pct_chg": 0.0})
    return bars, index


def test_board_key_mapping():
    assert board_key("600000", "甲") == "main"
    assert board_key("300001", "乙") == "gem"
    assert board_key("688001", "丙") == "star"
    assert board_key("830001", "丁") == "main"
    assert board_key("600000", "*ST甲") == "st"
    assert board_key("300001", "ST乙") == "st"


def test_main_board_dev3_anomaly_and_snapshot():
    bars, index = _frames([0.0] * 9 + [5.0, 10.0, 10.0])
    out = compute_anomaly(bars, index, load_rules(), "600000", "甲")
    last = out.iloc[-1]
    assert abs(last["dev3"] - 25.0) < 1e-9
    assert abs(last["dev10"] - 25.0) < 1e-9
    assert int(last["same_dir_count_10d"]) == 1
    assert last["state"] == "异常波动"
    # dev3 已触发、dev10 未触发 → 距 dev10 阈值还剩 75 个百分点
    assert abs(last["headroom_pct"] - 75.0) < 1e-9
    assert abs(last["headroom_10d"] - 75.0) < 1e-9
    assert abs(last["headroom_30d"] - 175.0) < 1e-9
    assert last["rule_version"] == "2026.1"
    assert last["board"] == "main"

    snap = anomaly_snapshot(out)
    assert snap["state"] == "异常波动"
    assert snap["rule_version"] == "2026.1"


def test_main_board_dev10_severe_and_halt():
    bars, index = _frames([11.0] * 10)
    out = compute_anomaly(bars, index, load_rules(), "600000", "甲")
    last = out.iloc[-1]
    assert abs(last["dev10"] - 110.0) < 1e-9
    assert int(last["same_dir_count_10d"]) >= 3
    assert last["state"] == "停牌风险"
    # 已越过 dev10 阈值 → 剩余空间为负
    assert abs(last["headroom_pct"] - (-10.0)) < 1e-9
    assert abs(last["headroom_10d"] - (-10.0)) < 1e-9
    assert abs(last["headroom_30d"] - 90.0) < 1e-9


def test_headroom_positive_before_trigger():
    bars, index = _frames([0.0] * 9 + [3.0, 3.0, 4.0])
    out = compute_anomaly(bars, index, load_rules(), "600000", "甲")
    last = out.iloc[-1]
    assert abs(last["dev3"] - 10.0) < 1e-9
    assert last["state"] == "正常"
    assert abs(last["headroom_pct"] - 10.0) < 1e-9
    assert abs(last["headroom_10d"] - 90.0) < 1e-9


def test_gem_board_thresholds():
    # 创业板 dev3 阈值 30：3 日累计 25 正常
    bars, index = _frames([0.0] * 9 + [5.0, 10.0, 10.0])
    out = compute_anomaly(bars, index, load_rules(), "300001", "乙")
    last = out.iloc[-1]
    assert last["board"] == "gem"
    assert last["state"] == "正常"

    # 3 日累计 32 → 异常波动
    bars, index = _frames([0.0] * 9 + [10.0, 10.0, 12.0])
    out = compute_anomaly(bars, index, load_rules(), "300001", "乙")
    last = out.iloc[-1]
    assert abs(last["dev3"] - 32.0) < 1e-9
    assert last["state"] == "异常波动"


def test_st_board_threshold():
    bars, index = _frames([0.0] * 9 + [4.0, 6.0, 6.0])
    out = compute_anomaly(bars, index, load_rules(), "600000", "*ST甲")
    last = out.iloc[-1]
    assert last["board"] == "st"
    assert abs(last["dev3"] - 16.0) < 1e-9
    assert last["state"] == "异常波动"
    assert abs(last["headroom_pct"] - 84.0) < 1e-9


def test_same_dir_count_triggers_severe():
    # 6 个连续 7% 偏离，10 日窗口内有 4 个区间累计 21 的窗口；
    # 末日 dev3 回到 0、dev10 仅 42，但窗口次数达到主板 4 次 → 严重异常
    pcts = [0.0] * 5 + [7.0] * 6 + [0.0] * 4
    bars, index = _frames(pcts)
    out = compute_anomaly(bars, index, load_rules(), "600000", "甲")
    last = out.iloc[-1]
    assert abs(last["dev3"]) < 1e-9
    assert abs(last["dev10"] - 42.0) < 1e-9
    assert int(last["same_dir_count_10d"]) == 4
    assert last["state"] == "严重异常"


def test_load_rules_missing_file_uses_default(tmp_path):
    rules = load_rules(tmp_path / "no_such_rules.yaml")
    assert rules["version"] == "2026.1"
    assert rules["effective_from"] == "2026-01-01"
    assert rules["boards"]["main"]["dev3"] == 20.0
    assert rules["boards"]["gem"]["dev3"] == 30.0

    bars, index = _frames([0.0] * 9 + [5.0, 10.0, 10.0])
    out = compute_anomaly(bars, index, rules, "300001", "乙")
    assert out["rule_version"].iloc[-1] == "2026.1"
    assert out["board"].iloc[-1] == "gem"


def test_load_rules_reads_custom_version(tmp_path):
    path = tmp_path / "rules.yaml"
    path.write_text(
        'version: "2025.2"\n'
        'effective_from: "2025-01-01"\n'
        "boards:\n"
        "  main: {dev3: 30.0, same_dir_10d: 3, dev10: 100.0, dev30: 200.0}\n",
        encoding="utf-8",
    )
    rules = load_rules(path)
    assert rules["version"] == "2025.2"

    bars, index = _frames([0.0] * 9 + [5.0, 10.0, 10.0])
    out = compute_anomaly(bars, index, rules, "600000", "甲")
    last = out.iloc[-1]
    assert last["rule_version"] == "2025.2"
    # 自定义主板阈值 30：3 日累计 25 → 正常
    assert last["state"] == "正常"
