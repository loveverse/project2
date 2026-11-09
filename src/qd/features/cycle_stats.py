"""周期与出现时间统计（纯函数）。

口径（对齐 ``fix-dragon-anchoring-and-regulation`` spec 「周期与出现时间统计」）：
- ``theme_launch_date`` = 题材周期启动日（``cycle_start_date``）；
- ``appear_date`` = 截至 T 周期内「最高连板段」的起点（同高取最早起点），
  ``cycle_first_zt_date`` 保留周期内首次涨停日作为证据；
- ``appear_lag`` 为 appear_date 与启动日的交易日差；启动窗口默认 3 个交易日；
- 启动窗口内逐日选 seed：优先周期内 fresh 首板（首次涨停当日 boards == 1）且
  appear 在窗口内的股票，按 appear 早 → 峰值高 → code；没有 fresh 首板再回退
  到绝对 boards 优先，避免带前周期板数的股票抢 seed；窗口结束后冻结；
- ``leader_divergence_date`` = seed 冻结后首次非涨停/断板/跌停/进入监管的交易日；
- ``appear_phase`` 按启动期 → 分歧期 → 退潮期 → 延续期顺序判定；
- 周期统计（峰值板数、涨停数、跌停数、监管前跌停、最大回撤）全部 as-of T，
  只使用 T 日及以前数据。

``compute_cycle_stats`` 不读写库，``rebuild_theme_roles`` 负责读库调用。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

CYCLE_STATS_COLS = [
    "date", "theme_id", "code",
    "theme_launch_date", "appear_date", "appear_lag", "appear_phase",
    "leader_divergence_date", "is_launch_leader", "is_supplement",
    "height_exceeds_incumbent",
    "cycle_peak_boards", "cycle_zt_count", "cycle_dt_count", "cycle_dt_pre_reg",
    "cycle_first_zt_date", "cycle_max_drawdown", "is_arbitrage",
    "incumbent_code", "incumbent_peak_boards",
]

PHASE_NOT_APPEARED = "未出现"
PHASE_LAUNCH = "启动期"
PHASE_DIVERGENCE = "分歧期"
PHASE_CONTINUE = "延续期"
PHASE_RETREAT = "退潮期"

# 龙头分歧日起 3 个交易日内出现算分歧期
DIVERGENCE_WINDOW = 3
# 进入监管（只锚定、不交易）的监管状态
REG_SEVERE_STATES = ("严重异常", "停牌核查", "重点监控")

_FEATURE_COLS = [
    "date", "code", "close", "high", "low", "pct_chg", "boards",
    "is_zt", "is_broken", "is_dt",
]
_ROLE_COLS = ["date", "theme_id", "code", "cycle_id", "cycle_start_date"]
_REG_COLS = ["date", "code", "reg_state", "is_severe", "is_black_room"]
_END_COLS = ["theme_id", "end_date", "exit_only_until"]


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


def _norm_code(value) -> str:
    text = _text(value)
    if text.endswith(".0"):
        text = text[:-2]
    if text.isdigit() and text:
        return text.zfill(6)
    return text


def _num(value, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return default if np.isnan(number) else number


def _truthy(value) -> bool:
    if value is None:
        return False
    try:
        if pd.isna(value):
            return False
    except (TypeError, ValueError):
        pass
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "y", "t")
    return bool(value)


def _empty() -> pd.DataFrame:
    return pd.DataFrame(columns=CYCLE_STATS_COLS)


# ---------------------------------------------------------------------------
# 输入标准化
# ---------------------------------------------------------------------------
def _normalize_features(features: pd.DataFrame | None) -> pd.DataFrame:
    if features is None or features.empty or not {"date", "code"}.issubset(features.columns):
        return pd.DataFrame(columns=_FEATURE_COLS)
    df = features.copy()
    for col, default in (
        ("close", np.nan), ("high", np.nan), ("low", np.nan), ("pct_chg", 0.0),
        ("boards", 0.0), ("is_zt", False), ("is_broken", False), ("is_dt", False),
    ):
        if col not in df.columns:
            df[col] = default
    df["date"] = df["date"].map(_date_text)
    df["code"] = df["code"].map(_norm_code)
    for col in ("close", "high", "low", "pct_chg", "boards"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    for col in ("is_zt", "is_broken", "is_dt"):
        df[col] = df[col].map(_truthy)
    df = df[df["date"].ne("") & df["code"].ne("")]
    return df.drop_duplicates(["date", "code"], keep="last").reset_index(drop=True)[
        _FEATURE_COLS
    ]


def _normalize_roles(roles: pd.DataFrame | None) -> pd.DataFrame:
    if roles is None or roles.empty or not {"date", "theme_id", "code"}.issubset(roles.columns):
        return pd.DataFrame(columns=_ROLE_COLS)
    df = roles.copy()
    for col, default in (("cycle_id", ""), ("cycle_start_date", "")):
        if col not in df.columns:
            df[col] = default
    df["date"] = df["date"].map(_date_text)
    df["code"] = df["code"].map(_norm_code)
    df["theme_id"] = df["theme_id"].map(_text)
    df["cycle_id"] = df["cycle_id"].map(_text)
    df["cycle_start_date"] = df["cycle_start_date"].map(_date_text)
    df = df[df["date"].ne("") & df["code"].ne("") & df["theme_id"].ne("")]
    if df.empty:
        return pd.DataFrame(columns=_ROLE_COLS)
    # cycle_start_date 缺失时，用该题材在输入中的最早日期兜底
    theme_first = df.groupby("theme_id")["date"].transform("min")
    missing = df["cycle_start_date"].eq("")
    df.loc[missing, "cycle_start_date"] = theme_first[missing]
    # 周期启动日晚于当日时按当日处理，避免负 lag
    late = df["cycle_start_date"].gt(df["date"])
    df.loc[late, "cycle_start_date"] = df.loc[late, "date"]
    return df.drop_duplicates(["date", "theme_id", "code"], keep="last").reset_index(drop=True)[
        _ROLE_COLS
    ]


def _normalize_regulation(regulation: pd.DataFrame | None) -> pd.DataFrame:
    if regulation is None or regulation.empty or not {"date", "code"}.issubset(regulation.columns):
        return pd.DataFrame(columns=_REG_COLS)
    df = regulation.copy()
    for col, default in (("reg_state", ""), ("is_severe", False), ("is_black_room", False)):
        if col not in df.columns:
            df[col] = default
    df["date"] = df["date"].map(_date_text)
    df["code"] = df["code"].map(_norm_code)
    df["reg_state"] = df["reg_state"].map(_text)
    df["is_severe"] = df["is_severe"].map(_truthy)
    df["is_black_room"] = df["is_black_room"].map(_truthy)
    df = df[df["date"].ne("") & df["code"].ne("")]
    return df.drop_duplicates(["date", "code"], keep="last").reset_index(drop=True)[_REG_COLS]


def _normalize_theme_ends(theme_ends: pd.DataFrame | None) -> pd.DataFrame:
    if theme_ends is None or theme_ends.empty or not {"theme_id", "end_date"}.issubset(
        theme_ends.columns
    ):
        return pd.DataFrame(columns=_END_COLS)
    df = theme_ends.copy()
    if "exit_only_until" not in df.columns:
        df["exit_only_until"] = ""
    df["theme_id"] = df["theme_id"].map(_text)
    df["end_date"] = df["end_date"].map(_date_text)
    df["exit_only_until"] = df["exit_only_until"].map(_date_text)
    df = df[df["theme_id"].ne("") & df["end_date"].ne("")]
    return df.drop_duplicates(["theme_id", "end_date"], keep="last").reset_index(drop=True)[
        _END_COLS
    ]


def _feature_map(feat: pd.DataFrame) -> dict[str, dict[str, dict]]:
    out: dict[str, dict[str, dict]] = {}
    for row in feat.to_dict("records"):
        out.setdefault(str(row["code"]), {})[str(row["date"])] = row
    return out


def _reg_meta(reg: pd.DataFrame) -> tuple[dict[tuple[str, str], str], dict[str, str]]:
    """返回 (date, code) 监管状态表，以及每只股票首次进入监管的日期。"""
    state_by_key: dict[tuple[str, str], str] = {}
    first_by_code: dict[str, str] = {}
    if reg.empty:
        return state_by_key, first_by_code
    for row in reg.sort_values("date", kind="stable").to_dict("records"):
        key = (str(row["date"]), str(row["code"]))
        state = _text(row.get("reg_state"))
        state_by_key[key] = state
        if state in REG_SEVERE_STATES and str(row["code"]) not in first_by_code:
            first_by_code[str(row["code"])] = str(row["date"])
    return state_by_key, first_by_code


def _ended_map(ends: pd.DataFrame) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    if ends.empty:
        return out
    for row in ends.to_dict("records"):
        out.setdefault(str(row["theme_id"]), []).append(str(row["end_date"]))
    return out


def _theme_ended(ends: dict[str, list[str]], theme_id: str, date: str) -> bool:
    return any(end_date <= date for end_date in ends.get(theme_id, []))


def _code_series(
    code: str,
    cycle_dates: list[str],
    feat_by_code: dict[str, dict[str, dict]],
    reg_first: str,
) -> dict:
    """按周期交易日序列计算该股的 as-of 累计指标。"""
    by_date = feat_by_code.get(code, {})
    size = len(cycle_dates)
    boards = np.zeros(size, dtype=float)
    is_zt = np.zeros(size, dtype=bool)
    is_dt = np.zeros(size, dtype=bool)
    close = np.full(size, np.nan, dtype=float)
    for index, date in enumerate(cycle_dates):
        rec = by_date.get(date)
        if rec is None:
            continue
        boards[index] = _num(rec.get("boards"))
        is_zt[index] = _truthy(rec.get("is_zt"))
        is_dt[index] = _truthy(rec.get("is_dt"))
        close[index] = _num(rec.get("close"), np.nan)

    first_zt = cycle_dates[int(np.argmax(is_zt))] if bool(is_zt.any()) else ""
    first_zt_boards = (
        float(boards[int(np.argmax(is_zt))]) if first_zt else np.nan
    )
    # 连续涨停段（含 boards）：appear_date 取最高连板段的起点，同高取最早起点
    segments: list[tuple[int, int]] = []
    cursor = 0
    while cursor < size:
        if not is_zt[cursor]:
            cursor += 1
            continue
        segment_start = cursor
        while cursor + 1 < size and is_zt[cursor + 1]:
            cursor += 1
        segments.append((segment_start, cursor))
        cursor += 1

    close_series = pd.Series(close, dtype="float64")
    peak_close = close_series.cummax()
    drawdown = ((peak_close - close_series) / peak_close).replace(
        [np.inf, -np.inf], np.nan
    )
    drawdown = drawdown.fillna(0.0).clip(lower=0.0)

    return {
        "boards": boards,
        "is_dt": is_dt,
        "segments": segments,
        "cum_peak": np.maximum.accumulate(boards),
        "cum_zt": np.cumsum(is_zt),
        "cum_dt": np.cumsum(is_dt),
        "cum_dt_pre": _cum_dt_pre(is_dt, cycle_dates, reg_first),
        "cum_drawdown": drawdown.cummax().fillna(0.0).to_numpy(dtype=float),
        "first_zt": first_zt,
        "first_zt_boards": first_zt_boards,
    }


def _cum_dt_pre(is_dt: np.ndarray, cycle_dates: list[str], cutoff: str) -> np.ndarray:
    """截至各日的「监管前」跌停累计；cutoff 为空视为全部计入。"""
    mask = (
        np.array([date < cutoff for date in cycle_dates], dtype=bool)
        if cutoff
        else np.ones(len(cycle_dates), dtype=bool)
    )
    return np.cumsum(is_dt & mask)


def _appear_index_asof(series: dict, index: int) -> int:
    """as-of 最高连板段起点下标：只取 index 之前已发生（含当前段）的涨停段。"""
    best_start = -1
    best_peak = -1.0
    boards = series["boards"]
    for segment_start, segment_end in series["segments"]:
        if segment_start > index:
            break
        upto = min(segment_end, index)
        peak = float(np.max(boards[segment_start : upto + 1]))
        # 段按起点升序遍历，严格更高才替换 → 同高保留最早起点
        if peak > best_peak:
            best_peak = peak
            best_start = segment_start
    return best_start


# ---------------------------------------------------------------------------
# 主函数
# ---------------------------------------------------------------------------
def compute_cycle_stats(
    features: pd.DataFrame | None,
    roles: pd.DataFrame | None,
    strength: pd.DataFrame | None = None,
    regulation: pd.DataFrame | None = None,
    theme_ends: pd.DataFrame | None = None,
    launch_window: int = 3,
    seed_map: dict[tuple[str, str], str] | None = None,
) -> pd.DataFrame:
    """按 ``date × theme × code`` 输出周期与出现时间字段（全部 as-of）。

    ``features`` 至少含 ``date/code/close/high/low/pct_chg/boards/is_zt/is_broken/is_dt``；
    ``roles`` 至少含 ``date/theme_id/code/cycle_start_date``；``regulation`` 提供
    ``reg_state`` 用于判分歧与监管前跌停；``theme_ends`` 提供题材终结日。
    ``strength`` 暂不参与计算，保留参数用于与角色引擎同批调用。
    ``seed_map`` 为 ``{(theme_id, cycle_start_date): code}`` 的预设 seed：用于把
    扩展成员并入统计时，仍以基础角色算出的启动期龙头为准，避免容量核心抢 seed。
    """
    del strength  # 当前口径不依赖题材强度，仅保留签名兼容
    feat = _normalize_features(features)
    role_df = _normalize_roles(roles)
    if feat.empty or role_df.empty:
        return _empty()

    reg = _normalize_regulation(regulation)
    state_by_key, reg_first_by_code = _reg_meta(reg)
    ends = _ended_map(_normalize_theme_ends(theme_ends))
    window = max(1, int(launch_window))

    feat_by_code = _feature_map(feat)
    calendar = sorted(
        set(feat["date"].astype(str))
        | set(role_df["date"].astype(str))
        | set(role_df["cycle_start_date"].astype(str))
    )
    position = {date: index for index, date in enumerate(calendar)}

    records: list[dict] = []
    for (theme_id, start), group in role_df.groupby(
        ["theme_id", "cycle_start_date"], sort=True
    ):
        theme_id = str(theme_id)
        start = str(start)
        group = group[group["date"] >= start]
        if group.empty:
            continue
        out_dates = sorted(set(group["date"].astype(str)))
        cycle_end = out_dates[-1]
        cycle_dates = [date for date in calendar if start <= date <= cycle_end]
        if not cycle_dates:
            continue
        cycle_index = {date: index for index, date in enumerate(cycle_dates)}
        preset_seed = (seed_map or {}).get((theme_id, start), "") if seed_map else ""
        members = sorted(set(group["code"].astype(str)) | ({preset_seed} if preset_seed else set()))

        stats = {
            code: _code_series(code, cycle_dates, feat_by_code, reg_first_by_code.get(code, ""))
            for code in members
        }

        window_dates = cycle_dates[:window]
        seed_by_date: dict[str, str] = {}
        if preset_seed:
            # 预设 seed：用于扩展成员并入统计时保持原启动期龙头，不由代理成员重选
            for window_date in window_dates:
                seed_by_date[window_date] = preset_seed
            frozen_code = preset_seed
            frozen_date = window_dates[-1] if window_dates else start
        else:
            # 启动窗口内逐日选 seed；窗口结束后冻结。
            # 优先 fresh 首板（周期内首次涨停当日 boards == 1）且 appear 在窗口内，
            # 按 appear_date 早 → 截至窗口日周期峰值高 → code；没有 fresh 首板再回退
            # 到原「绝对 boards 优先」规则，避免带前周期板数的股票抢 seed。
            for window_date in window_dates:
                window_position = cycle_index[window_date]
                fresh: list[tuple[str, float, str]] = []
                fallback: list[tuple[float, str, str]] = []
                for code in members:
                    series = stats[code]
                    appear_index = _appear_index_asof(series, window_position)
                    if appear_index < 0:
                        continue
                    appear = cycle_dates[appear_index]
                    appear_lag_days = position.get(appear, 0) - position.get(start, 0)
                    if appear_lag_days > window - 1:
                        continue
                    peak = float(series["cum_peak"][window_position])
                    fallback.append((-peak, appear, code))
                    if series["first_zt"] and series["first_zt_boards"] == 1:
                        fresh.append((appear, -peak, code))
                if fresh:
                    best_code = min(fresh)[2]
                elif fallback:
                    best_code = min(fallback)[2]
                else:
                    best_code = ""
                if best_code:
                    seed_by_date[window_date] = best_code

            frozen_code = seed_by_date.get(window_dates[-1], "") if window_dates else ""
            frozen_date = window_dates[-1] if frozen_code else ""
            if not frozen_code:
                for window_date in reversed(window_dates):
                    if window_date in seed_by_date:
                        frozen_code = seed_by_date[window_date]
                        frozen_date = window_date
                        break
        window_end_index = len(window_dates) - 1

        # 龙头首次分歧：冻结后首次非涨停/断板/跌停/进监管
        divergence = ""
        if frozen_code:
            for index in range(window_end_index + 1, len(cycle_dates)):
                date = cycle_dates[index]
                if state_by_key.get((date, frozen_code), "") in REG_SEVERE_STATES:
                    divergence = date
                    break
                rec = feat_by_code.get(frozen_code, {}).get(date)
                if rec is None:
                    continue
                if (
                    not _truthy(rec.get("is_zt"))
                    or _truthy(rec.get("is_broken"))
                    or _truthy(rec.get("is_dt"))
                ):
                    divergence = date
                    break

        # 监管前跌停截止：以 seed 自身首次监管日为界；若监管表尚未触发但龙头已分歧
        #（spec 中大业 10-26 绕异动失败进监管），用龙头分歧日兜底，避免把监管后
        # 的跌停误计入套利判定。非 seed 股票仍按自身监管状态统计。
        if frozen_code and divergence:
            own_cutoff = reg_first_by_code.get(frozen_code, "")
            if not own_cutoff or divergence < own_cutoff:
                stats[frozen_code]["cum_dt_pre"] = _cum_dt_pre(
                    stats[frozen_code]["is_dt"], cycle_dates, divergence
                )

        def _seed_asof(date: str, index: int) -> str:
            if not frozen_code:
                return seed_by_date.get(date, "")
            if index > window_end_index or (frozen_date and date >= frozen_date):
                return frozen_code
            return seed_by_date.get(date, "")

        pairs = group[["date", "code"]].drop_duplicates().sort_values(["date", "code"])
        for pair in pairs.to_dict("records"):
            date = str(pair["date"])
            code = str(pair["code"])
            if date not in cycle_index:
                continue
            index = cycle_index[date]
            series = stats.get(code)
            if series is None:
                continue

            appear_index = _appear_index_asof(series, index)
            appear = cycle_dates[appear_index] if appear_index >= 0 else ""
            appeared = bool(appear) and appear <= date
            appear_lag = (
                position.get(appear, 0) - position.get(start, 0) if appeared else np.nan
            )
            first_zt = series["first_zt"]
            first_zt_asof = first_zt if first_zt and first_zt <= date else ""
            divergence_asof = divergence if divergence and divergence <= date else ""

            if not appeared:
                phase = PHASE_NOT_APPEARED
            elif appear_lag <= window - 1:
                phase = PHASE_LAUNCH
            elif (
                divergence_asof
                and position.get(divergence_asof, -1)
                <= position.get(appear, -1)
                <= position.get(divergence_asof, -1) + DIVERGENCE_WINDOW
            ):
                phase = PHASE_DIVERGENCE
            elif _theme_ended(ends, theme_id, date):
                phase = PHASE_RETREAT
            else:
                phase = PHASE_CONTINUE

            seed_today = _seed_asof(date, index)
            incumbent_peak = (
                int(stats[seed_today]["cum_peak"][index]) if seed_today in stats else 0
            )
            peak_boards = int(series["cum_peak"][index])
            zt_count = int(series["cum_zt"][index])
            dt_count = int(series["cum_dt"][index])
            dt_pre_reg = int(series["cum_dt_pre"][index])
            height_exceeds = bool(seed_today) and peak_boards > incumbent_peak
            is_arbitrage = bool(
                dt_pre_reg >= 2 and dt_pre_reg / max(zt_count, 1) >= 0.34
            )

            records.append(
                {
                    "date": date,
                    "theme_id": theme_id,
                    "code": code,
                    "theme_launch_date": start,
                    "appear_date": appear if appeared else "",
                    "appear_lag": appear_lag,
                    "appear_phase": phase,
                    "leader_divergence_date": divergence_asof,
                    "is_launch_leader": bool(seed_today == code and phase == PHASE_LAUNCH),
                    "is_supplement": bool(
                        phase in (PHASE_DIVERGENCE, PHASE_CONTINUE) and not height_exceeds
                    ),
                    "height_exceeds_incumbent": height_exceeds,
                    "cycle_peak_boards": peak_boards,
                    "cycle_zt_count": zt_count,
                    "cycle_dt_count": dt_count,
                    "cycle_dt_pre_reg": dt_pre_reg,
                    "cycle_first_zt_date": first_zt_asof,
                    "cycle_max_drawdown": round(float(series["cum_drawdown"][index]), 4),
                    "is_arbitrage": is_arbitrage,
                    "incumbent_code": seed_today,
                    "incumbent_peak_boards": incumbent_peak,
                }
            )

    if not records:
        return _empty()
    out = pd.DataFrame(records, columns=CYCLE_STATS_COLS)
    return out.sort_values(["date", "theme_id", "code"], kind="stable").reset_index(drop=True)
