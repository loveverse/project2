"""监管状态引擎：异常波动事件、严重异常、停牌核查与重点监控。

口径为可配置近似规则（见 ``config/anomaly_rules.yaml``）：
- 3 日累计偏离达到板块阈值记为一次同向异常波动事件；
- 同一轮 3 日窗口只计一次：事件后固定间隔 2 个交易日再起算，避免重叠窗口重复计数；
- 上涨方向 10 日同向独立事件次数达标（主板 4 次、创业板/科创板 3 次）或 10/30 日
  累计偏离达到正向严重阈值 → 严重异常；下跌方向的严重偏离/同向事件只标记
  ``is_severe_down``（异常波动），不进入监管、不设小黑屋与禁止交易；
- 严重异常后 10 个交易日重点监控，期满首个交易日为“解除”并重置计数；
- 绕异动近似（watch）：未达官方严重异常，但同向独立事件次数与 10 日偏离同时达到
  可配置 watch 阈值时，只标记为“异常波动”预警（``is_watch``/``reg_reason``），
  不设置小黑屋与禁止交易，避免把“接近异动”误判为监管；
- 人工确认的实际严重事件（``config/regulation_events.yaml``）按区间写入严重异常/
  重点监控，可覆盖 watch 与正常状态，但不降级官方严重异常；
- 交易日无行情且近 2 个交易日触发过严重异常 → 停牌核查，复牌后继续剩余监控期；
- 每日额外预计算“次日涨停”后的 10/30 日偏离与同向事件次数，判断是否触发严重异动
  （``next_zt_severe``/``next_zt_reason``），供分组提醒使用。

``compute_regulation`` 为纯函数，只使用 T 日及以前数据；``rebuild_stock_regulation``
负责读库、逐股计算并幂等写入 ``stock_regulation_daily``。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yaml

from qd.features.anomaly import board_key, load_rules
from qd.logging import get_logger
from qd.utils.calendar import to_date
from qd.utils.symbols import limit_percent, normalize_code

log = get_logger("features.regulation")

REGULATION_COLS = [
    "date", "code", "name", "board", "dev3", "dev10", "dev30",
    "abn_up_count_10d", "abn_down_count_10d", "abn_direction",
    "reg_state", "is_severe", "is_severe_down", "severe_direction",
    "is_suspended", "is_watch",
    "is_black_room", "trade_forbidden", "reg_reason", "reg_source",
    "monitor_start", "monitor_until", "black_room_start", "black_room_until",
    "anchor_health", "evidence_json",
    "next_zt_severe", "next_zt_reason", "next_zt_dev10", "next_zt_dev30",
    "next_zt_abn_count",
]

STATE_NORMAL = "正常"
STATE_ABNORMAL = "异常波动"
STATE_SEVERE = "严重异常"
STATE_SUSPENDED = "停牌核查"
STATE_MONITOR = "重点监控"
STATE_RELEASED = "解除"

HEALTH_HEALTHY = "健康"
HEALTH_WATCH = "监管观察"
HEALTH_NEGATIVE = "强负反馈"

_BAR_COLS = ["date", "code", "close", "pct_chg"]

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_EVENTS_PATH = ROOT / "config" / "regulation_events.yaml"


def load_regulation_events(path=None) -> list[dict]:
    """读取人工确认的实际严重事件；文件缺失或解析失败时返回空列表。"""
    file = Path(path) if path is not None else DEFAULT_EVENTS_PATH
    if not file.exists():
        return []
    try:
        with file.open("r", encoding="utf-8") as fh:
            loaded = yaml.safe_load(fh) or {}
    except (OSError, yaml.YAMLError):
        return []
    items = loaded.get("events") if isinstance(loaded, dict) else loaded
    if not isinstance(items, list):
        return []
    events: list[dict] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        code = normalize_code(_text(item.get("code")))
        start = _date_text(item.get("start"))
        if not code or not start:
            continue
        events.append(
            {
                "code": code,
                "name": _text(item.get("name")),
                "start": start,
                "end": _date_text(item.get("end")),
                "type": _text(item.get("type")),
                "reason": _text(item.get("reason")),
            }
        )
    return events


# ---------------------------------------------------------------------------
# 字段清洗
# ---------------------------------------------------------------------------
def _text(value) -> str:
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    return str(value).strip()


def _date_text(value) -> str:
    text = _text(value)
    return text[:10] if text else ""


def _num_or_nan(value) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return np.nan
    return np.nan if np.isnan(number) else number


def _json_number(value) -> float | None:
    number = _num_or_nan(value)
    return None if np.isnan(number) else round(float(number), 4)


def _empty() -> pd.DataFrame:
    return pd.DataFrame(columns=REGULATION_COLS)


def _board_rule(rules: dict[str, Any], board: str) -> dict[str, Any]:
    boards = rules.get("boards") or {}
    return boards.get(board) or boards.get("main") or {}


def _manual_windows(
    events: list[dict] | None,
    code: str,
    union: list[str],
    monitor_days: int,
) -> dict[int, dict[str, Any]]:
    """把人工事件映射到交易日下标区间；end 为空时按监控期兜底。"""
    windows: dict[int, dict[str, Any]] = {}
    if not events or not union:
        return windows
    for event in events:
        if not isinstance(event, dict):
            continue
        if normalize_code(_text(event.get("code"))) != code:
            continue
        start = _date_text(event.get("start"))
        if not start:
            continue
        start_pos = next((pos for pos, date in enumerate(union) if date >= start), None)
        if start_pos is None:
            continue
        end = _date_text(event.get("end"))
        if end and end >= start:
            end_pos = max(
                (pos for pos, date in enumerate(union) if start_pos <= pos and date <= end),
                default=start_pos,
            )
        else:
            end_pos = min(start_pos + max(1, int(monitor_days)) - 1, len(union) - 1)
        window = {
            "start": start,
            "end": end if end and end >= start else union[end_pos],
            "start_pos": start_pos,
            "end_pos": end_pos,
            "reason": _text(event.get("reason")),
        }
        for pos in range(start_pos, end_pos + 1):
            windows[pos] = window
    return windows


# ---------------------------------------------------------------------------
# 输入标准化
# ---------------------------------------------------------------------------
def _normalize_bars(bars: pd.DataFrame | None) -> pd.DataFrame:
    if bars is None or bars.empty or "date" not in bars.columns:
        return pd.DataFrame(columns=_BAR_COLS)
    df = bars.copy()
    if "code" not in df.columns:
        df["code"] = ""
    if "close" not in df.columns:
        df["close"] = np.nan
    df["date"] = df["date"].map(_date_text)
    df["code"] = df["code"].map(lambda value: normalize_code(_text(value)) if _text(value) else "")
    df["close"] = pd.to_numeric(df["close"], errors="coerce")
    if "pct_chg" in df.columns:
        df["pct_chg"] = pd.to_numeric(df["pct_chg"], errors="coerce")
        missing = df["pct_chg"].isna()
        if missing.any():
            calc = df["close"].pct_change() * 100
            df.loc[missing, "pct_chg"] = calc[missing]
    else:
        df["pct_chg"] = df["close"].pct_change() * 100
    df["pct_chg"] = df["pct_chg"].fillna(0.0)
    df = df[df["date"].ne("")].sort_values("date", kind="stable")
    df = df.drop_duplicates("date", keep="last").reset_index(drop=True)
    return df[_BAR_COLS]


def _index_map(index: pd.DataFrame | None) -> dict[str, float]:
    """指数收益按日索引；多指数时优先上证指数，避免同一日多值。"""
    if index is None or index.empty or "date" not in index.columns:
        return {}
    idx = index.copy()
    idx["date"] = idx["date"].map(_date_text)
    if "pct_chg" not in idx.columns:
        idx["pct_chg"] = 0.0
    idx["pct_chg"] = pd.to_numeric(idx["pct_chg"], errors="coerce").fillna(0.0)
    if "code" in idx.columns and idx["code"].astype(str).nunique() > 1:
        preferred = idx[idx["code"].astype(str) == "sh000001"]
        if not preferred.empty:
            idx = preferred
        else:
            first = str(idx["code"].astype(str).iloc[0])
            idx = idx[idx["code"].astype(str) == first]
    idx = idx.drop_duplicates("date", keep="last")
    return {str(row["date"]): float(row["pct_chg"]) for row in idx.to_dict("records")}


# ---------------------------------------------------------------------------
# 纯函数：监管状态
# ---------------------------------------------------------------------------
def compute_regulation(
    bars: pd.DataFrame,
    index: pd.DataFrame,
    calendar=None,
    code: str = "",
    name: str = "",
    rules: dict[str, Any] | None = None,
    events: list[dict] | None = None,
) -> pd.DataFrame:
    """按交易日计算单只股票的监管状态。

    ``bars`` 至少含 ``date/close/pct_chg``，``index`` 至少含 ``date/pct_chg``。
    ``calendar`` 为交易日列表；为空时退化为 ``bars`` 的日期。缺失行情的交易日仍会
    输出一行，用于识别停牌核查。``events`` 为人工确认的实际严重事件区间。
    """
    rule_set = rules if rules is not None else load_rules()
    df = _normalize_bars(bars)
    if df.empty:
        return _empty()

    if not _text(code):
        code = _text(df["code"].iloc[0])
    code = normalize_code(code) if code else ""
    name = _text(name)
    board = board_key(code, name)
    board_rule = _board_rule(rule_set, board)

    dev3_thr = float(board_rule.get("dev3", 20.0))
    dev10_thr = float(board_rule.get("dev10", 100.0))
    dev30_thr = float(board_rule.get("dev30", 200.0))
    same_dir_limit = int(board_rule.get("same_dir_10d", 4 if board == "main" else 3))
    sev10_neg = float(rule_set.get("severe_dev10_neg", -50.0))
    sev30_neg = float(rule_set.get("severe_dev30_neg", -70.0))
    abn_window = max(1, int(rule_set.get("abn_window", 3)))
    monitor_days = max(1, int(rule_set.get("monitor_days", 10)))
    suspend_days_max = max(1, int(rule_set.get("suspend_days_max", 5)))
    watch_same_dir_limit = int(
        board_rule.get(
            "watch_same_dir_10d", rule_set.get("watch_same_dir_10d", 3)
        )
    )
    watch_dev10 = float(
        board_rule.get("watch_dev10", rule_set.get("watch_dev10", 50.0))
    )

    bar_dates = df["date"].tolist()
    bar_idx = {date: pos for pos, date in enumerate(bar_dates)}
    pct_by_date = {
        date: float(value) for date, value in zip(bar_dates, df["pct_chg"].astype(float))
    }
    idx_map = _index_map(index)

    calendar_dates: list[str] = []
    if calendar is not None:
        calendar_dates = sorted({_date_text(value) for value in calendar if _date_text(value)})
    first_date = bar_dates[0]
    union = sorted({date for date in calendar_dates if date >= first_date} | set(bar_dates))
    if not union:
        return _empty()
    manual_by_pos = _manual_windows(events, code, union, monitor_days)
    is_st = board == "st"

    # 缺失行情的交易日按 0% 处理，仅用于滚动窗口连续性；输出时再还原为 NaN
    pct_union = np.array(
        [pct_by_date.get(date, 0.0) for date in union], dtype=float
    )
    idx_union = np.array([idx_map.get(date, 0.0) for date in union], dtype=float)
    dev_union = pct_union - idx_union
    dev_series = pd.Series(dev_union, dtype=float)
    dev3_arr = dev_series.rolling(abn_window, min_periods=abn_window).sum().to_numpy()
    dev10_arr = dev_series.rolling(10, min_periods=1).sum().to_numpy()
    dev30_arr = dev_series.rolling(30, min_periods=1).sum().to_numpy()

    rows: list[dict[str, Any]] = []
    evidences: list[dict[str, Any]] = []
    up_events: list[int] = []
    down_events: list[int] = []
    up_block = 0
    down_block = 0
    monitor_start = ""
    monitor_until = ""
    black_room_start = ""
    black_room_until = ""
    monitor_until_pos = -1
    severe_dates: set[str] = set()
    prev_suspended = False
    suspend_streak = 0
    last_abn_up = 0
    last_abn_down = 0
    monitor_kind = ""
    severe_reason_text = ""

    for pos, date in enumerate(union):
        has_bar = date in bar_idx
        release_today = monitor_until_pos >= 0 and pos == monitor_until_pos + 1
        if release_today:
            # 监控期满：重置全部异动计数
            up_events.clear()
            down_events.clear()
            up_block = pos
            down_block = pos
            last_abn_up = 0
            last_abn_down = 0

        up_event = False
        down_event = False
        dev3_value = float(dev3_arr[pos]) if pos < len(dev3_arr) else np.nan
        if has_bar and not np.isnan(dev3_value):
            if dev3_value >= dev3_thr and pos >= up_block:
                up_events.append(pos)
                up_block = pos + 2
                up_event = True
            if dev3_value <= -dev3_thr and pos >= down_block:
                down_events.append(pos)
                down_block = pos + 2
                down_event = True

        cutoff = pos - 9
        up_count = sum(1 for event_pos in up_events if event_pos >= cutoff)
        down_count = sum(1 for event_pos in down_events if event_pos >= cutoff)
        if has_bar:
            last_abn_up = up_count
            last_abn_down = down_count

        dev10_value = float(dev10_arr[pos]) if pos < len(dev10_arr) else np.nan
        dev30_value = float(dev30_arr[pos]) if pos < len(dev30_arr) else np.nan
        severe_up_reasons: list[str] = []
        severe_down_reasons: list[str] = []
        severe_up_extreme = False
        severe_down_extreme = False
        if has_bar:
            if not np.isnan(dev10_value):
                if dev10_value >= dev10_thr:
                    severe_up_extreme = True
                    severe_up_reasons.append(
                        f"10日偏离 {dev10_value:.2f} >= {dev10_thr:.2f}"
                    )
                elif dev10_value <= sev10_neg:
                    severe_down_extreme = True
                    severe_down_reasons.append(f"10日偏离 {dev10_value:.2f}")
            if not np.isnan(dev30_value):
                if dev30_value >= dev30_thr:
                    severe_up_extreme = True
                    severe_up_reasons.append(
                        f"30日偏离 {dev30_value:.2f} >= {dev30_thr:.2f}"
                    )
                elif dev30_value <= sev30_neg:
                    severe_down_extreme = True
                    severe_down_reasons.append(f"30日偏离 {dev30_value:.2f}")
        count_severe_up = up_count >= same_dir_limit
        count_severe_down = down_count >= same_dir_limit
        if count_severe_up:
            severe_up_reasons.append(
                f"10日同向事件 上涨{up_count}/下跌{down_count} 达到 {same_dir_limit}"
            )
        if count_severe_down:
            severe_down_reasons.append(
                f"10日同向事件 下跌{down_count} 达到 {same_dir_limit}"
            )

        in_monitor = monitor_until_pos >= pos
        # 官方严重异常只认上涨方向：watch/人工事件都不会阻止官方阈值升级
        severe_today = (
            has_bar and (severe_up_extreme or count_severe_up) and not in_monitor
        )
        # 下跌严重异动只作异常波动标记，不进入监管、不设小黑屋与禁止交易
        severe_down_today = (
            has_bar
            and not severe_today
            and not in_monitor
            and (severe_down_extreme or count_severe_down)
        )

        up_watch = (
            has_bar
            and not np.isnan(dev10_value)
            and up_count >= watch_same_dir_limit
            and dev10_value >= watch_dev10
        )
        down_watch = (
            has_bar
            and not np.isnan(dev10_value)
            and down_count >= watch_same_dir_limit
            and dev10_value <= -watch_dev10
        )
        watch_today = (up_watch or down_watch) and not severe_today and not in_monitor

        recent_severe = any(
            recent in severe_dates for recent in union[max(0, pos - 2):pos]
        )
        suspend_today = (
            (not has_bar)
            and not severe_today
            and suspend_streak < suspend_days_max
            and (recent_severe or (prev_suspended and monitor_until_pos >= pos))
        )
        manual = manual_by_pos.get(pos)
        # 官方严重异常的监控期优先；人工事件只覆盖 watch/正常与自身区间
        manual_today = manual is not None and (not in_monitor or monitor_kind == "manual")

        is_severe = False
        is_severe_down = False
        severe_direction = ""
        is_suspended = False
        is_watch = False
        manual_applied = False
        reg_reason = ""
        reg_source = ""
        if severe_today:
            is_severe = True
            severe_direction = "up"
            monitor_kind = "severe"
            severe_reason_text = "；".join(severe_up_reasons)
            reg_reason = severe_reason_text
            reg_state = STATE_SEVERE
            reg_source = "official"
            monitor_start = date
            monitor_until_pos = min(pos + monitor_days, len(union) - 1)
            monitor_until = union[monitor_until_pos]
            black_room_start = union[pos + 1] if pos + 1 < len(union) else ""
            black_room_until = monitor_until
            severe_dates.add(date)
        elif suspend_today:
            is_suspended = True
            reg_state = STATE_SUSPENDED
            reg_source = "official"
            if not monitor_start:
                monitor_start = date
                monitor_until_pos = min(pos + monitor_days, len(union) - 1)
                monitor_until = union[monitor_until_pos]
            if not black_room_start:
                black_room_start = date
            black_room_until = monitor_until
        elif manual_today:
            # 人工确认的实际严重事件：start 日严重异常，之后重点监控
            manual_applied = True
            is_severe = date == manual["start"]
            reg_state = STATE_SEVERE if is_severe else STATE_MONITOR
            reg_reason = manual["reason"]
            reg_source = "manual"
            monitor_start = manual["start"]
            monitor_until = manual["end"]
            black_room_start = manual["start"]
            black_room_until = manual["end"]
            monitor_until_pos = max(monitor_until_pos, manual["end_pos"])
            monitor_kind = "manual"
        elif severe_down_today:
            # 下跌严重异动：只记异常波动，不标监管、不设小黑屋与禁止交易
            is_severe_down = True
            severe_direction = "down"
            reg_state = STATE_ABNORMAL
            reg_source = "official_down"
            reg_reason = "；".join(severe_down_reasons) + "（下跌严重异动，不标监管）"
        elif watch_today:
            # watch 只作“接近异动”预警，不进小黑屋、不禁止交易
            is_watch = True
            watch_count = up_count if up_watch else down_count
            reg_reason = (
                f"绕异动失败近似（{watch_count}次同向异动"
                f"+10日偏离{dev10_value:.2f}%）"
            )
            reg_state = STATE_ABNORMAL
            reg_source = "watch"
        elif release_today:
            reg_state = STATE_RELEASED
            reg_source = "official"
        elif in_monitor:
            reg_state = STATE_MONITOR
            reg_source = "official"
            if monitor_kind == "severe":
                reg_reason = severe_reason_text
            if not black_room_start:
                black_room_start = date
            black_room_until = monitor_until
        else:
            reg_state = STATE_NORMAL

        is_black_room = (
            reg_state in (STATE_SUSPENDED, STATE_MONITOR) or manual_applied
        )
        trade_forbidden = reg_state in (STATE_SEVERE, STATE_SUSPENDED, STATE_MONITOR)

        # 次日涨停预计算：只用 T 日及以前指标推演，避免未来数据
        tomorrow_dev = limit_percent(code, is_st) * 100.0
        if has_bar and not np.isnan(dev10_value):
            next_zt_dev10 = dev10_value + tomorrow_dev
        else:
            next_zt_dev10 = np.nan
        if has_bar and not np.isnan(dev30_value):
            next_zt_dev30 = dev30_value + tomorrow_dev
        else:
            next_zt_dev30 = np.nan
        if has_bar and not np.isnan(dev3_value):
            dev3_next = dev3_value + tomorrow_dev
        else:
            dev3_next = np.nan
        if (
            has_bar
            and not np.isnan(dev3_next)
            and pos + 1 >= up_block
            and dev3_next >= dev3_thr
        ):
            up_count_next = up_count + 1
        else:
            up_count_next = up_count

        next_reasons: list[str] = []
        if has_bar:
            if not np.isnan(next_zt_dev10) and next_zt_dev10 >= dev10_thr:
                next_reasons.append(
                    f"明日涨停后10日偏离 {next_zt_dev10:.2f} >= {dev10_thr:.2f}"
                )
            if not np.isnan(next_zt_dev30) and next_zt_dev30 >= dev30_thr:
                next_reasons.append(
                    f"明日涨停后30日偏离 {next_zt_dev30:.2f} >= {dev30_thr:.2f}"
                )
            if up_count_next >= same_dir_limit:
                next_reasons.append(
                    f"明日涨停形成第{up_count_next}次同向事件 >= {same_dir_limit}"
                )
        # 已进入官方严重异常/停牌核查的行不再提醒
        if reg_state in (STATE_SEVERE, STATE_SUSPENDED):
            next_zt_severe = False
            next_zt_reason = ""
        else:
            next_zt_severe = bool(next_reasons)
            next_zt_reason = "；".join(next_reasons) if next_zt_severe else ""

        evidence = {
            "board": board,
            "dev3": _json_number(dev3_value) if has_bar else None,
            "dev10": _json_number(dev10_value) if has_bar else None,
            "dev30": _json_number(dev30_value) if has_bar else None,
            "dev3_threshold": dev3_thr,
            "dev10_threshold": dev10_thr,
            "dev30_threshold": dev30_thr,
            "same_dir_limit": same_dir_limit,
            "watch_same_dir_limit": watch_same_dir_limit,
            "watch_dev10": watch_dev10,
            "abn_up_count_10d": int(up_count),
            "abn_down_count_10d": int(down_count),
            "abn_up_event": bool(up_event),
            "abn_down_event": bool(down_event),
            "severe_reasons": severe_up_reasons + severe_down_reasons,
            "is_severe_down": bool(is_severe_down),
            "severe_direction": severe_direction,
            "is_watch": bool(is_watch),
            "reg_reason": reg_reason,
            "reg_source": reg_source,
            "next_zt_severe": bool(next_zt_severe),
            "next_zt_reason": next_zt_reason,
            "monitor_days": monitor_days,
            "anchor_health": HEALTH_HEALTHY,
        }
        evidences.append(evidence)

        rows.append(
            {
                "date": date,
                "code": code,
                "name": name,
                "board": board,
                "dev3": dev3_value if has_bar else np.nan,
                "dev10": dev10_value if has_bar else np.nan,
                "dev30": dev30_value if has_bar else np.nan,
                "abn_up_count_10d": int(last_abn_up if has_bar else up_count),
                "abn_down_count_10d": int(last_abn_down if has_bar else down_count),
                "abn_direction": "up" if up_event else ("down" if down_event else ""),
                "reg_state": reg_state,
                "is_severe": bool(is_severe),
                "is_severe_down": bool(is_severe_down),
                "severe_direction": severe_direction,
                "is_suspended": bool(is_suspended),
                "is_watch": bool(is_watch),
                "is_black_room": bool(is_black_room),
                "trade_forbidden": bool(trade_forbidden),
                "reg_reason": reg_reason,
                "reg_source": reg_source,
                "monitor_start": monitor_start,
                "monitor_until": monitor_until,
                "black_room_start": black_room_start,
                "black_room_until": black_room_until,
                "anchor_health": HEALTH_HEALTHY,
                "evidence_json": "",
                "next_zt_severe": bool(next_zt_severe),
                "next_zt_reason": next_zt_reason,
                "next_zt_dev10": next_zt_dev10,
                "next_zt_dev30": next_zt_dev30,
                "next_zt_abn_count": int(up_count_next) if has_bar else None,
            }
        )

        if release_today and not severe_today and not suspend_today and not manual_applied:
            monitor_start = ""
            monitor_until = ""
            black_room_start = ""
            black_room_until = ""
            monitor_until_pos = -1
            monitor_kind = ""
            severe_reason_text = ""
        prev_suspended = suspend_today
        suspend_streak = suspend_streak + 1 if suspend_today else 0

    # 股票级锚定健康度近似：监管后跌停次数与连续跌停（watch 不再作为监管起点）
    first_pos = next(
        (pos for pos, row in enumerate(rows) if row["is_severe"] or row["is_suspended"]),
        None,
    )
    dt_threshold = -(limit_percent(code, is_st) * 100.0 - 0.2)
    dt_total = 0
    dt_streak = 0
    max_dt_streak = 0
    for pos, row in enumerate(rows):
        date = str(row["date"])
        if first_pos is not None and pos > first_pos:
            pct = pct_by_date.get(date)
            if pct is not None:
                if pct <= dt_threshold:
                    dt_total += 1
                    dt_streak += 1
                    max_dt_streak = max(max_dt_streak, dt_streak)
                else:
                    dt_streak = 0
        if first_pos is None or pos <= first_pos:
            health = HEALTH_HEALTHY
        elif dt_total >= 4 or max_dt_streak >= 3:
            health = HEALTH_NEGATIVE
        elif dt_total >= 2:
            health = HEALTH_WATCH
        else:
            health = HEALTH_HEALTHY
        row["anchor_health"] = health
        evidences[pos]["anchor_health"] = health

    for row, evidence in zip(rows, evidences):
        row["evidence_json"] = json.dumps(evidence, ensure_ascii=False)

    out = pd.DataFrame(rows, columns=REGULATION_COLS)
    return out.sort_values("date", kind="stable").reset_index(drop=True)


def regulation_snapshot(df: pd.DataFrame, date=None) -> dict[str, Any]:
    """取指定日期（默认最后一行）的监管状态，供其他模块按 as-of 读取。"""
    if df is None or len(df) == 0:
        return {}
    target = str(date)[:10] if date is not None else str(df["date"].max())[:10]
    day = df[df["date"].astype(str).str[:10] == target]
    if day.empty:
        return {}
    row = day.iloc[-1]
    out: dict[str, Any] = {}
    for key, value in row.to_dict().items():
        if isinstance(value, np.generic):
            value = value.item()
        if isinstance(value, float) and pd.isna(value):
            value = None
        out[key] = value
    return out


# ---------------------------------------------------------------------------
# DB 入口
# ---------------------------------------------------------------------------
def _query(db, sql: str, params: tuple) -> pd.DataFrame:
    try:
        frame = db.query(sql, params)
        return pd.DataFrame() if frame is None else frame
    except Exception as exc:  # noqa: BLE001 - 空表/缺表时返回空结果
        log.warning("读取监管状态输入失败: %s", exc)
        return pd.DataFrame()


def _load_start(db, start_iso: str, warmup_days: int) -> str:
    """向前多读 warmup 个交易日，保证 10/30 日偏离与事件窗口不被截断。"""
    if warmup_days <= 0:
        return start_iso
    for sql in (
        "SELECT DISTINCT date FROM trade_calendar WHERE date < ? ORDER BY date DESC LIMIT ?",
        "SELECT DISTINCT date FROM stock_daily_features WHERE date < ? ORDER BY date DESC LIMIT ?",
        "SELECT DISTINCT date FROM daily_bars WHERE date < ? ORDER BY date DESC LIMIT ?",
    ):
        try:
            frame = db.query(sql, (start_iso, warmup_days))
            if frame is not None and not frame.empty:
                return min(str(value)[:10] for value in frame["date"].tolist())
        except Exception as exc:  # noqa: BLE001 - 辅助表缺失时退化
            log.warning("读取监管状态 warmup 日期失败: %s", exc)
    return start_iso


def rebuild_stock_regulation(
    db,
    start: str,
    end: str,
    warmup_days: int = 20,
) -> dict[str, Any]:
    """读取特征/指数/基础/日历重算监管状态，并幂等写入 ``stock_regulation_daily``。"""
    start_iso = to_date(start).isoformat()
    end_iso = to_date(end).isoformat()
    if start_iso > end_iso:
        start_iso, end_iso = end_iso, start_iso
    load_start = _load_start(db, start_iso, warmup_days)

    bars = _query(
        db,
        "SELECT date, code, close, pct_chg FROM stock_daily_features "
        "WHERE date BETWEEN ? AND ?",
        (load_start, end_iso),
    )
    index = _query(
        db,
        "SELECT date, code, pct_chg FROM index_bars WHERE date BETWEEN ? AND ?",
        (load_start, end_iso),
    )
    basic = _query(db, "SELECT code, name FROM stock_basic", ())
    calendar = _query(
        db,
        "SELECT date FROM trade_calendar WHERE date BETWEEN ? AND ? ORDER BY date",
        (load_start, end_iso),
    )

    db.execute(
        "DELETE FROM stock_regulation_daily WHERE date BETWEEN ? AND ?",
        (start_iso, end_iso),
    )
    if bars.empty:
        log.info("%s ~ %s 监管状态重建：行情为空，跳过写入", start_iso, end_iso)
        return {"rows": 0, "dates": 0, "codes": 0}

    if not index.empty and "code" in index.columns:
        codes_index = index["code"].astype(str)
        preferred = index[codes_index.eq("sh000001")]
        index = preferred if not preferred.empty else index[codes_index.eq(codes_index.iloc[0])]

    name_map: dict[str, str] = {}
    if not basic.empty:
        for row in basic.to_dict("records"):
            name_map[normalize_code(_text(row.get("code")))] = _text(row.get("name"))
    calendar_list = (
        [] if calendar.empty else [_date_text(value) for value in calendar["date"].tolist()]
    )

    frame = bars.copy()
    frame["code"] = frame["code"].map(lambda value: normalize_code(_text(value)))
    rules = load_rules()
    events = load_regulation_events()
    frames: list[pd.DataFrame] = []
    for code, group in frame.groupby("code", sort=False):
        if not code:
            continue
        out = compute_regulation(
            group,
            index,
            calendar=calendar_list,
            code=str(code),
            name=name_map.get(str(code), ""),
            rules=rules,
            events=[event for event in events if event["code"] == str(code)],
        )
        if out.empty:
            continue
        out = out[(out["date"] >= start_iso) & (out["date"] <= end_iso)]
        if not out.empty:
            frames.append(out)
    if not frames:
        log.info("%s ~ %s 监管状态重建：无输出", start_iso, end_iso)
        return {"rows": 0, "dates": 0, "codes": 0}

    result = pd.concat(frames, ignore_index=True)[REGULATION_COLS]
    written = db.upsert("stock_regulation_daily", result, REGULATION_COLS)
    dates = int(result["date"].nunique())
    codes = int(result["code"].nunique())
    log.info(
        "%s ~ %s 监管状态重建：%d 行，%d 个交易日，%d 只股票",
        start_iso, end_iso, written, dates, codes,
    )
    return {"rows": written, "dates": dates, "codes": codes}
