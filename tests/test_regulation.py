"""监管状态引擎测试：事件计数、严重异常、监控期、停牌核查与幂等。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from qd.features.regulation import (
    compute_regulation,
    load_regulation_events,
    rebuild_stock_regulation,
    regulation_snapshot,
)


def _dates(periods: int, start: str = "2024-01-02") -> list[str]:
    return [day.strftime("%Y-%m-%d") for day in pd.bdate_range(start, periods=periods)]


def _frames(
    pcts: list[float], start: str = "2024-01-02"
) -> tuple[pd.DataFrame, pd.DataFrame, list[str]]:
    dates = _dates(len(pcts), start)
    close = 10.0 * (1 + pd.Series(pcts, dtype=float) / 100).cumprod()
    bars = pd.DataFrame({"date": dates, "close": close.to_numpy(), "pct_chg": pcts})
    index = pd.DataFrame({"date": dates, "pct_chg": 0.0})
    return bars, index, dates


def test_main_board_counts_independent_events_and_triggers_severe():
    # 主板连续 10 日 11%：重叠窗口有 8 天，但独立事件应为 4 次
    bars, index, _ = _frames([11.0] * 10)
    out = compute_regulation(bars, index, code="600000", name="甲")
    trigger = out.iloc[8]
    assert int(trigger["abn_up_count_10d"]) == 4
    assert int(trigger["abn_down_count_10d"]) == 0
    assert bool(trigger["is_severe"])
    assert not bool(trigger["is_severe_down"])
    assert trigger["severe_direction"] == "up"
    assert trigger["reg_state"] == "严重异常"
    assert bool(trigger["trade_forbidden"])
    # 触发日仍是严重异常，小黑屋从次一交易日开始
    assert not bool(trigger["is_black_room"])
    assert not bool(trigger["is_watch"])
    assert out.iloc[-1]["reg_state"] == "重点监控"
    assert int(out.iloc[-1]["abn_up_count_10d"]) == 4


def test_watch_is_warning_without_black_room():
    # 主板 3 次同向异动 + 10 日偏离 77%：只作接近异动预警，不得标记小黑屋
    bars, index, dates = _frames([11.0] * 7 + [0.0] * 10)
    out = compute_regulation(bars, index, code="600000", name="甲")
    trigger = out.iloc[6]
    assert trigger["reg_state"] == "异常波动"
    assert bool(trigger["is_watch"])
    assert not bool(trigger["is_severe"])
    assert not bool(trigger["is_black_room"])
    assert not bool(trigger["trade_forbidden"])
    assert trigger["monitor_start"] == ""
    assert trigger["monitor_until"] == ""
    assert trigger["black_room_start"] == ""
    assert trigger["black_room_until"] == ""
    assert trigger["reg_source"] == "watch"
    assert "绕异动失败近似" in trigger["reg_reason"]
    assert "3次同向异动" in trigger["reg_reason"]
    # watch 全程不进入小黑屋，条件消失后回到正常
    assert not bool(out["is_black_room"].any())
    assert not bool(out["trade_forbidden"].any())
    assert out.iloc[-1]["reg_state"] == "正常"


def test_watch_requires_dev10_threshold():
    # 主板 3 次同向异动，但 10 日偏离只有 49% < 50%，不触发 watch
    bars, index, _ = _frames([7.0] * 7)
    out = compute_regulation(bars, index, code="600000", name="甲")
    assert not bool(out["is_watch"].any())
    assert not bool(out["is_severe"].any())
    assert out.iloc[-1]["reg_state"] == "正常"


def test_watch_persists_while_condition_holds_without_monitor():
    bars, index, dates = _frames([11.0] * 7 + [0.0] * 10)
    out = compute_regulation(bars, index, code="600000", name="甲")

    # 条件仍满足的交易日继续标记预警，但不产生监控期
    tenth = out.iloc[10]
    assert bool(tenth["is_watch"])
    assert tenth["reg_state"] == "异常波动"
    assert not bool(tenth["is_black_room"])
    assert tenth["monitor_until"] == ""

    # 10 日偏离跌破 watch 阈值后回到正常
    released = out.iloc[16]
    assert released["reg_state"] == "正常"
    assert not bool(released["is_watch"])
    assert not bool(released["is_black_room"])


def test_gem_three_events_severe_but_main_three_not():
    bars, index, _ = _frames([11.0] * 7)
    gem = compute_regulation(bars, index, code="300001", name="乙")
    gem_last = gem.iloc[-1]
    assert int(gem_last["abn_up_count_10d"]) == 3
    assert bool(gem_last["is_severe"])
    assert gem_last["reg_state"] == "严重异常"

    main = compute_regulation(bars, index, code="600000", name="甲")
    main_last = main.iloc[-1]
    assert int(main_last["abn_up_count_10d"]) == 3
    assert not bool(main_last["is_severe"])
    # 主板 3 次 + 10 日偏离 77% 未达官方严重异常，只作异常波动预警
    assert bool(main_last["is_watch"])
    assert main_last["reg_state"] == "异常波动"
    assert not bool(main_last["is_black_room"])
    assert not bool(main_last["trade_forbidden"])


def test_dev30_positive_and_negative_boundaries():
    # 创业板 3 日偏离不足 30，仅触发 30 日严重异常阈值
    positive = np.full(30, 200.0 / 30.0)
    positive[-1] = 200.0 - positive[:-1].sum()
    bars, index, _ = _frames(positive.tolist())
    out = compute_regulation(bars, index, code="300001", name="乙")
    last = out.iloc[-1]
    assert abs(float(last["dev30"]) - 200.0) < 1e-6
    assert float(last["dev3"]) < 30.0
    assert bool(last["is_severe"])
    assert not bool(last["is_severe_down"])
    assert last["severe_direction"] == "up"
    assert last["reg_state"] == "严重异常"

    negative = np.full(30, -70.0 / 30.0)
    negative[-1] = -70.0 - negative[:-1].sum()
    bars, index, _ = _frames(negative.tolist())
    out = compute_regulation(bars, index, code="300001", name="乙")
    last = out.iloc[-1]
    assert abs(float(last["dev30"]) + 70.0) < 1e-6
    assert float(last["dev3"]) > -30.0
    # 下跌严重只标记异常波动，不标监管
    assert bool(last["is_severe_down"])
    assert not bool(last["is_severe"])
    assert last["severe_direction"] == "down"
    assert last["reg_state"] == "异常波动"
    assert last["reg_source"] == "official_down"
    assert "下跌严重异动，不标监管" in last["reg_reason"]
    assert not bool(last["is_black_room"])
    assert not bool(last["trade_forbidden"])


def test_down_severe_is_flag_only_without_regulation():
    # 002388 真实口径：10 日偏离 -50.41 触发下跌严重，但不应标监管/禁买
    bars, index, _ = _frames([-5.041] * 10, start="2026-10-16")
    out = compute_regulation(bars, index, code="002388", name="新亚制程")
    last = out.iloc[-1]
    assert abs(float(last["dev10"]) + 50.41) < 1e-6
    assert bool(last["is_severe_down"])
    assert not bool(last["is_severe"])
    assert last["severe_direction"] == "down"
    assert last["reg_state"] == "异常波动"
    assert last["reg_source"] == "official_down"
    assert "10日偏离 -50.41" in last["reg_reason"]
    assert "下跌严重异动，不标监管" in last["reg_reason"]
    assert not bool(last["is_black_room"])
    assert not bool(last["trade_forbidden"])
    assert last["monitor_start"] == ""
    assert last["monitor_until"] == ""
    assert last["black_room_start"] == ""
    assert last["black_room_until"] == ""
    # 次日涨停预计算只看上涨阈值，不受下跌严重影响
    assert not bool(last["next_zt_severe"])
    assert last["next_zt_reason"] == ""
    assert abs(float(last["next_zt_dev10"]) + 40.41) < 1e-6
    # 全程不进入监管，锚定健康度也不以 is_severe_down 作为监管起点
    assert not bool(out["is_black_room"].any())
    assert not bool(out["trade_forbidden"].any())
    assert out["anchor_health"].eq("健康").all()


def test_monitor_ten_trading_days_then_release():
    bars, index, dates = _frames([11.0] * 10 + [0.0] * 11)
    out = compute_regulation(bars, index, code="600000", name="甲")

    trigger = out.iloc[8]
    assert trigger["reg_state"] == "严重异常"
    assert trigger["monitor_start"] == dates[8]
    assert trigger["monitor_until"] == dates[18]

    # 自触发日起第 10 个交易日仍为重点监控（小黑屋）
    tenth = out.iloc[18]
    assert tenth["reg_state"] == "重点监控"
    assert bool(tenth["is_black_room"])
    assert bool(tenth["trade_forbidden"])

    # 第 11 个交易日解除
    released = out.iloc[19]
    assert released["reg_state"] == "解除"
    assert not bool(released["is_black_room"])
    assert not bool(released["trade_forbidden"])


def test_missing_bar_after_severe_marks_suspension():
    calendar = _dates(12)
    bar_dates = calendar[:10] + [calendar[11]]
    bar_pcts = [11.0] * 10 + [0.0]
    bars = pd.DataFrame(
        {
            "date": bar_dates,
            "close": 10.0 * (1 + pd.Series(bar_pcts, dtype=float) / 100).cumprod(),
            "pct_chg": bar_pcts,
        }
    )
    index = pd.DataFrame({"date": calendar, "pct_chg": 0.0})
    out = compute_regulation(
        bars, index, calendar=calendar, code="600000", name="甲"
    )
    by_date = {row["date"]: row for row in out.to_dict("records")}

    suspended = by_date[calendar[10]]
    assert bool(suspended["is_suspended"])
    assert suspended["reg_state"] == "停牌核查"
    assert bool(suspended["is_black_room"])
    assert bool(suspended["trade_forbidden"])

    # 复牌后继续剩余监控期
    resumed = by_date[calendar[11]]
    assert not bool(resumed["is_suspended"])
    assert resumed["reg_state"] == "重点监控"


def test_no_future_data_for_prefix():
    pcts = [0.0] * 5 + [7.0] * 5 + [0.0] * 20
    bars, index, _ = _frames(pcts)
    full = compute_regulation(bars, index, code="600000", name="甲")
    truncated = compute_regulation(bars.iloc[:15], index.iloc[:15], code="600000", name="甲")

    for column in ("dev3", "dev10", "dev30"):
        left = full.iloc[:15][column].to_numpy(dtype=float)
        right = truncated[column].to_numpy(dtype=float)
        assert np.allclose(left, right, equal_nan=True)
    assert full.iloc[:15]["reg_state"].tolist() == truncated["reg_state"].tolist()
    assert full.iloc[:15]["is_severe"].tolist() == truncated["is_severe"].tolist()
    assert (
        full.iloc[:15]["abn_up_count_10d"].tolist()
        == truncated["abn_up_count_10d"].tolist()
    )
    # 次日涨停预计算同样只使用当前及以前数据
    assert (
        full.iloc[:15]["next_zt_severe"].tolist()
        == truncated["next_zt_severe"].tolist()
    )
    assert (
        full.iloc[:15]["next_zt_reason"].tolist()
        == truncated["next_zt_reason"].tolist()
    )
    for column in ("next_zt_dev10", "next_zt_dev30"):
        left = full.iloc[:15][column].to_numpy(dtype=float)
        right = truncated[column].to_numpy(dtype=float)
        assert np.allclose(left, right, equal_nan=True)


def test_load_regulation_events_reads_config():
    events = load_regulation_events()
    by_code = {event["code"]: event for event in events}
    assert "603278" in by_code
    assert by_code["603278"]["start"] == "2026-10-26"
    assert by_code["603278"]["end"] == "2026-11-06"
    assert "人工确认" in by_code["603278"]["reason"]


def test_manual_event_marks_severe_then_monitor():
    dates = _dates(50, "2026-09-01")
    bars = pd.DataFrame(
        {
            "date": dates,
            "close": 10.0,
            "pct_chg": [0.0] * len(dates),
        }
    )
    index = pd.DataFrame({"date": dates, "pct_chg": 0.0})
    events = [
        {
            "code": "603278",
            "name": "大业股份",
            "start": "2026-10-26",
            "end": "2026-11-06",
            "type": "严重异常波动",
            "reason": "绕异动失败，交易所重点监控（人工确认）",
        }
    ]
    out = compute_regulation(bars, index, code="603278", name="大业股份", events=events)
    by_date = {row["date"]: row for row in out.to_dict("records")}

    start = by_date["2026-10-26"]
    assert bool(start["is_severe"])
    assert start["reg_state"] == "严重异常"
    assert bool(start["is_black_room"])
    assert bool(start["trade_forbidden"])
    assert start["reg_source"] == "manual"
    assert start["monitor_start"] == "2026-10-26"
    assert start["monitor_until"] == "2026-11-06"
    assert start["black_room_start"] == "2026-10-26"
    assert start["black_room_until"] == "2026-11-06"
    assert "绕异动失败" in start["reg_reason"]

    middle = by_date["2026-10-27"]
    assert not bool(middle["is_severe"])
    assert middle["reg_state"] == "重点监控"
    assert bool(middle["is_black_room"])
    assert bool(middle["trade_forbidden"])
    assert middle["reg_source"] == "manual"
    assert middle["monitor_start"] == "2026-10-26"

    end = by_date["2026-11-06"]
    assert end["reg_state"] == "重点监控"
    assert bool(end["is_black_room"])
    next_day = by_date["2026-11-09"]
    assert next_day["reg_state"] == "解除"
    assert not bool(next_day["is_black_room"])


def test_manual_event_overrides_watch_but_not_official_severe():
    dates = _dates(20)
    bars, index, _ = _frames([11.0] * 7 + [0.0] * 13)
    events = [
        {
            "code": "600000",
            "start": dates[6],
            "end": dates[8],
            "reason": "人工确认",
        }
    ]
    out = compute_regulation(bars, index, code="600000", name="甲", events=events)
    trigger = out.iloc[6]
    assert trigger["reg_state"] == "严重异常"
    assert trigger["reg_source"] == "manual"
    assert not bool(trigger["is_watch"])
    assert bool(trigger["is_black_room"])
    assert out.iloc[7]["reg_state"] == "重点监控"
    assert out.iloc[7]["reg_source"] == "manual"

    # 官方严重异常仍优先：902 行（4 次同向）不会被人工事件降级
    official_bars, official_index, official_dates = _frames([11.0] * 10)
    official_events = [
        {"code": "600000", "start": official_dates[8], "end": official_dates[9]}
    ]
    official = compute_regulation(
        official_bars, official_index, code="600000", name="甲", events=official_events
    )
    row = official.iloc[8]
    assert row["reg_state"] == "严重异常"
    assert row["reg_source"] == "official"
    assert bool(row["is_severe"])


def test_next_zt_severe_precomputation():
    # dev10=95、主板涨停 10%：明日涨停后 105 >= 100
    pcts = [0.0, 0.0, 19.0, 19.0, 19.0, 19.0, 19.0, 0.0, 0.0, 0.0]
    bars, index, _ = _frames(pcts)
    out = compute_regulation(bars, index, code="600000", name="甲")
    last = out.iloc[-1]
    assert abs(float(last["dev10"]) - 95.0) < 1e-6
    assert bool(last["next_zt_severe"])
    assert "10日偏离" in last["next_zt_reason"]
    assert abs(float(last["next_zt_dev10"]) - 105.0) < 1e-6

    # dev10=60：明日涨停后 70 < 100，不触发
    pcts = [0.0, 0.0, 12.0, 12.0, 12.0, 12.0, 12.0, 0.0, 0.0, 0.0]
    bars, index, _ = _frames(pcts)
    out = compute_regulation(bars, index, code="600000", name="甲")
    last = out.iloc[-1]
    assert abs(float(last["dev10"]) - 60.0) < 1e-6
    assert not bool(last["next_zt_severe"])
    assert last["next_zt_reason"] == ""

    # 主板已有 3 次同向，明日涨停形成第 4 次
    bars, index, _ = _frames([11.0] * 7 + [0.0] * 10)
    out = compute_regulation(bars, index, code="600000", name="甲")
    row = out.iloc[7]
    assert int(row["abn_up_count_10d"]) == 3
    assert bool(row["next_zt_severe"])
    assert "同向事件" in row["next_zt_reason"]
    assert int(row["next_zt_abn_count"]) == 4


def test_compute_is_deterministic_and_snapshot_reads_latest():
    bars, index, dates = _frames([0.0] * 5 + [7.0] * 5 + [0.0] * 5)
    first = compute_regulation(bars, index, code="600000", name="甲")
    second = compute_regulation(bars, index, code="600000", name="甲")
    pd.testing.assert_frame_equal(first, second)
    snapshot = regulation_snapshot(first)
    assert snapshot["date"] == dates[-1]
    assert snapshot["code"] == "600000"


def test_rebuild_stock_regulation_is_idempotent(tmp_db):
    dates = _dates(25)
    pcts = [11.0] * 10 + [0.0] * 15
    bars = pd.DataFrame(
        {
            "date": dates,
            "code": "600000",
            "close": 10.0 * (1 + pd.Series(pcts, dtype=float) / 100).cumprod(),
            "pct_chg": pcts,
        }
    )
    index = pd.DataFrame({"date": dates, "code": "sh000001", "pct_chg": 0.0})
    tmp_db.upsert("trade_calendar", pd.DataFrame({"date": dates}), ["date"])
    tmp_db.upsert("stock_basic", pd.DataFrame([{"code": "600000", "name": "甲"}]), ["code", "name"])
    tmp_db.upsert(
        "stock_daily_features", bars, ["date", "code", "close", "pct_chg"]
    )
    tmp_db.upsert("index_bars", index, ["date", "code", "pct_chg"])

    first = rebuild_stock_regulation(tmp_db, dates[10], dates[-1], warmup_days=20)
    second = rebuild_stock_regulation(tmp_db, dates[10], dates[-1], warmup_days=20)
    assert first == second
    assert first["rows"] == 15
    count = tmp_db.query("SELECT COUNT(*) AS n FROM stock_regulation_daily")
    assert int(count.iloc[0]["n"]) == 15

    released = tmp_db.query(
        "SELECT reg_state, is_black_room FROM stock_regulation_daily WHERE date = ?",
        (dates[19],),
    )
    assert str(released.iloc[0]["reg_state"]) == "解除"
    assert not bool(released.iloc[0]["is_black_room"])
