"""板块六阶段情绪周期引擎。

阶段定义：``冰点 / 启动 / 发酵 / 高潮 / 分歧 / 退潮``，数据不足输出``数据不足``。
本模块只做纯计算，不写库；特征流水线负责落库。

判定顺序（当日先命中者生效）：
1. 退潮：涨停数较近 5 日峰值腰斩、龙头断板、指数 5 日转负、热度仍在低位；
2. 冰点：涨停数 ≤1、热度处于自身 60 日低分位、指数 5 日不涨；
3. 高潮：热度处于自身高分位、涨停数或最高板显著抬升、板块强于市场且龙头未断；
4. 分歧：热度仍高，但龙头断板 / 炸板，或涨停数自峰值回落；
5. 发酵：连续 2 日以上有涨停、出现 2 板以上梯队、龙头未断；
6. 启动：涨停数低位回升（相对前 5 日放大）、首板占比高、指数转正、热度仍低于中位；
7. 兜底：热度低 → 冰点；否则题材已延续 → 发酵；否则启动。

稳定性：``冰点 / 启动``需要连续 2 日确认，未确认时 ``raw_cycle_stage`` 保留原始判定，
``cycle_stage`` 落到更保守的``冰点``；其他阶段当日生效。
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd

from qd.features.theme_membership import theme_key
from qd.utils.numbers import clamp

THEME_STAGES = ["冰点", "启动", "发酵", "高潮", "分歧", "退潮"]
INSUFFICIENT = "数据不足"
STAGE_BASE_SCORE = {"冰点": 60.0, "启动": 70.0, "发酵": 80.0, "高潮": 85.0, "分歧": 75.0, "退潮": 70.0}
BROKEN_STATES = {"断板", "炸板", "补跌"}
CYCLE_COLS = [
    "raw_cycle_stage", "cycle_stage", "cycle_score",
    "cycle_days", "confidence", "evidence_json",
]
THRESHOLDS = {
    "retreat_peak_ratio": 0.5,
    "freeze_heat": 0.20,
    "climax_heat": 0.85,
    "divergence_heat": 0.55,
    "expansion_zt": 3,
    "start_zt_rel": 1.2,
    "start_first_ratio": 0.60,
    "start_heat": 0.65,
    "fallback_heat": 0.35,
}


def _num_col(frame: pd.DataFrame, name: str, default: float = 0.0) -> pd.Series:
    if name in frame.columns:
        return pd.to_numeric(frame[name], errors="coerce")
    return pd.Series(float(default), index=frame.index, dtype="float64")


def _round(value, digits: int = 3):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if np.isnan(number):
        return None
    return round(number, digits)


def _rolling_percentile(series: pd.Series, window: int = 60, min_samples: int = 20) -> pd.Series:
    """含当日的滚动分位（0–1）；样本不足返回 NaN。

    与 ``qd.utils.numbers.rolling_percentile`` 的区别：这里包含当日样本且输出 0–1。
    """
    values = pd.to_numeric(series, errors="coerce").to_numpy(dtype="float64")
    out = np.full(values.shape, np.nan)
    for i, value in enumerate(values):
        if np.isnan(value):
            continue
        history = values[max(0, i - window + 1): i + 1]
        history = history[~np.isnan(history)]
        if history.size >= min_samples:
            out[i] = float((history <= value).mean())
    return pd.Series(out, index=series.index)


def _infer_leader_state(frame: pd.DataFrame) -> pd.Series:
    """缺少 leader_state 时由 divergence_flag / broken_count 推断。"""
    zt = _num_col(frame, "zt_count").fillna(0.0)
    broken = _num_col(frame, "broken_count").fillna(0.0)
    if "divergence_flag" in frame.columns:
        divergence = frame["divergence_flag"].fillna(False).astype(bool)
    else:
        divergence = pd.Series(False, index=frame.index)
    states = np.select(
        [divergence.to_numpy(), ((zt > 0) & (broken > 0)).to_numpy(), (zt > 0).to_numpy()],
        ["断板", "炸板", "涨停"],
        default="无",
    )
    return pd.Series(states, index=frame.index)


def apply_theme_stability(raw_stages: list[str]) -> list[str]:
    """冰点/启动需连续 2 日确认，未确认统一落到更保守的``冰点``。"""
    stable: list[str] = []
    for i, stage in enumerate(raw_stages):
        if stage in ("冰点", "启动"):
            stable.append(stage if i > 0 and raw_stages[i - 1] == stage else "冰点")
        else:
            stable.append(stage)
    return stable


def theme_confidence(checks: list[bool]) -> float:
    """关键检查通过比例，截断 0.3–1.0。"""
    if not checks:
        return 0.3
    return round(clamp(sum(1 for x in checks if bool(x)) / len(checks), 0.3, 1.0), 2)


def classify_theme_sequence(frame: pd.DataFrame) -> pd.DataFrame:
    """单个板块（按日期升序）的六阶段判定。

    输入至少包含 ``zt_count``；``index_close``、``heat``、``leader_state``、
    ``divergence_flag``、``rs_5d`` 等缺失时按默认值降级计算。
    输出列：``raw_cycle_stage / cycle_stage / cycle_score / cycle_days /
    confidence / evidence_json``，索引与输入一致。
    """
    if frame is None or frame.empty:
        return pd.DataFrame(columns=CYCLE_COLS)

    df = frame
    n = len(df)
    zt = _num_col(df, "zt_count").fillna(0.0).clip(lower=0.0)
    index_close = _num_col(df, "index_close", np.nan)
    theme_index_missing = bool(index_close.isna().all())

    if n < 20 or (theme_index_missing and bool(zt.le(0).all())):
        reason = "insufficient_history" if n < 20 else "no_theme_index_and_no_zt"
        evidence = json.dumps(
            {"reason": reason, "rows": n, "zt_count_total": int(zt.sum())},
            ensure_ascii=False,
        )
        return pd.DataFrame(
            {
                "raw_cycle_stage": [INSUFFICIENT] * n,
                "cycle_stage": [INSUFFICIENT] * n,
                "cycle_score": [50.0] * n,
                "cycle_days": list(range(1, n + 1)),
                "confidence": [0.3] * n,
                "evidence_json": [evidence] * n,
            },
            index=df.index,
        )

    heat = _num_col(df, "heat").fillna(0.0)
    if "heat_pct" in df.columns:
        heat_pct = _num_col(df, "heat_pct", np.nan)
    else:
        heat_pct = _rolling_percentile(heat)

    peak5 = zt.rolling(5, min_periods=1).max()
    prev_mean = zt.shift(1).rolling(5, min_periods=1).mean()
    denom = prev_mean.where(prev_mean.gt(0), zt)
    # denom 可能为 0，先替换成 NaN 再除，避免 RuntimeWarning 与 inf
    zt_rel = (zt / denom.replace(0.0, np.nan)).fillna(0.0)

    idx5 = ((index_close / index_close.shift(5) - 1.0) * 100.0).fillna(0.0)
    index_pct = _num_col(df, "index_pct").fillna(0.0)
    rs5 = _num_col(df, "rs_5d").fillna(0.0)

    max_board = _num_col(df, "max_board").fillna(0.0)
    height_prior = max_board.shift(1).rolling(5, min_periods=1).mean()
    height_rel = (max_board / height_prior.where(height_prior >= 1.0)).fillna(1.0)

    first_ratio = _num_col(df, "zt_1_ratio").fillna(0.0)
    ladder = (
        _num_col(df, "zt_2").fillna(0.0)
        + _num_col(df, "zt_3").fillna(0.0)
        + _num_col(df, "zt_4plus").fillna(0.0)
    )
    theme_days = _num_col(df, "theme_days").fillna(0.0)
    broken = _num_col(df, "broken_count").fillna(0.0)

    if "leader_state" in df.columns:
        leader_state = df["leader_state"].fillna("").astype(str)
    else:
        leader_state = pd.Series("", index=df.index)
    inferred = _infer_leader_state(df)
    leader_state = leader_state.where(leader_state.ne(""), inferred)
    if "divergence_flag" in df.columns:
        divergence = df["divergence_flag"].fillna(False).astype(bool)
    else:
        divergence = pd.Series(False, index=df.index)
    leader_broken = leader_state.isin(BROKEN_STATES) | divergence

    arrays = {
        "zt": zt.to_numpy(dtype="float64"),
        "peak5": peak5.to_numpy(dtype="float64"),
        "zt_rel": zt_rel.to_numpy(dtype="float64"),
        "heat_pct": heat_pct.to_numpy(dtype="float64"),
        "idx5": idx5.to_numpy(dtype="float64"),
        "index_pct": index_pct.to_numpy(dtype="float64"),
        "rs5": rs5.to_numpy(dtype="float64"),
        "max_board": max_board.to_numpy(dtype="float64"),
        "height_rel": height_rel.to_numpy(dtype="float64"),
        "first_ratio": first_ratio.to_numpy(dtype="float64"),
        "ladder": ladder.to_numpy(dtype="float64"),
        "theme_days": theme_days.to_numpy(dtype="float64"),
        "broken": broken.to_numpy(dtype="float64"),
        "leader_broken": leader_broken.to_numpy(dtype=bool),
        "leader_state": leader_state.to_numpy(),
    }

    raw_stages: list[str] = []
    scores: list[float] = []
    confidences: list[float] = []
    evidences: list[str] = []

    for i in range(n):
        z = arrays["zt"][i]
        peak = arrays["peak5"][i]
        zrel = arrays["zt_rel"][i]
        hp = arrays["heat_pct"][i]
        idx5 = arrays["idx5"][i]
        pct = arrays["index_pct"][i]
        rs5 = arrays["rs5"][i]
        mb = arrays["max_board"][i]
        hrel = arrays["height_rel"][i]
        ratio = arrays["first_ratio"][i]
        ladder_count = arrays["ladder"][i]
        days = arrays["theme_days"][i]
        broken_count = arrays["broken"][i]
        leader_broken_flag = bool(arrays["leader_broken"][i])
        leader_state_value = str(arrays["leader_state"][i] or "无")
        hp_ok = not np.isnan(hp)

        if (
            z <= max(1.0, peak * THRESHOLDS["retreat_peak_ratio"])
            and leader_broken_flag
            and (idx5 < 0 or rs5 < 0)
            and hp_ok
            and hp < 0.55
        ):
            stage = "退潮"
        elif z <= 1 and hp_ok and hp <= THRESHOLDS["freeze_heat"] and idx5 <= 0:
            stage = "冰点"
        elif (
            hp_ok
            and hp >= THRESHOLDS["climax_heat"]
            and (z >= 5 or mb >= 4)
            and rs5 > 0
            and not leader_broken_flag
        ):
            stage = "高潮"
        elif hp_ok and hp >= THRESHOLDS["divergence_heat"] and (
            leader_broken_flag
            or broken_count >= max(2.0, z * 0.5)
            or z < peak * 0.8
        ):
            stage = "分歧"
        elif days >= 2 and z >= 3 and ladder_count >= 1 and not leader_broken_flag:
            stage = "发酵"
        elif z >= 2 and zrel >= THRESHOLDS["start_zt_rel"] and ratio >= THRESHOLDS["start_first_ratio"] \
                and hp_ok and hp < THRESHOLDS["start_heat"] and pct > 0:
            stage = "启动"
        elif not hp_ok or hp <= THRESHOLDS["fallback_heat"]:
            stage = "冰点"
        elif days >= 2:
            stage = "发酵"
        else:
            stage = "启动"

        raw_stages.append(stage)
        base = STAGE_BASE_SCORE.get(stage, 50.0)
        scores.append(round(clamp(base + 10.0 * (hp if hp_ok else 0.0), 0.0, 100.0), 2))
        confidences.append(
            theme_confidence([
                hp_ok,
                zrel >= 1.0,
                hrel >= 0.8,
                rs5 > 0,
                ladder_count >= 1,
                ratio >= 0.5,
            ])
        )
        evidences.append(
            json.dumps(
                {
                    "zt_count": int(z),
                    "peak5": int(peak),
                    "zt_rel": _round(zrel),
                    "zt_1_ratio": _round(ratio, 4),
                    "max_board": int(mb),
                    "height_rel": _round(hrel),
                    "broken_count": int(broken_count),
                    "leader_state": leader_state_value,
                    "heat_pct": _round(hp),
                    "rs5": _round(rs5),
                    "index_5d": _round(idx5),
                    "thresholds": THRESHOLDS,
                },
                ensure_ascii=False,
            )
        )

    stable = apply_theme_stability(raw_stages)
    # 高涨停板块的“启动”即使首日未确认，也不应被降级成“冰点”：
    # 冰点是低涨停/低热度状态，与 zt_count>=3 的事实冲突。
    for i, stage in enumerate(stable):
        if stage == "冰点" and raw_stages[i] == "启动" and arrays["zt"][i] >= 3:
            stable[i] = "启动"
    cycle_days: list[int] = []
    previous: str | None = None
    count = 0
    for stage in stable:
        if stage == previous:
            count += 1
        else:
            count = 1
        cycle_days.append(count)
        previous = stage

    return pd.DataFrame(
        {
            "raw_cycle_stage": raw_stages,
            "cycle_stage": stable,
            "cycle_score": scores,
            "cycle_days": cycle_days,
            "confidence": confidences,
            "evidence_json": evidences,
        },
        index=df.index,
    )


# ---------------------------------------------------------------------------
# 板块级富化：指数、RS、热度分位、补涨数量 + 阶段
# ---------------------------------------------------------------------------
def _prepare_theme_index(theme_index: pd.DataFrame | None) -> pd.DataFrame:
    if theme_index is None or theme_index.empty:
        return pd.DataFrame(columns=["theme_code", "date", "index_close", "index_pct"])

    df = theme_index.copy()
    df["date"] = df["date"].astype(str).str[:10]
    if "theme_code" not in df.columns:
        name_col = None
        for candidate in ("theme_name", "theme"):
            if candidate in df.columns:
                name_col = candidate
                break
        names = df[name_col].fillna("").astype(str) if name_col else pd.Series("", index=df.index)
        df["theme_code"] = [theme_key("", name) for name in names]
    else:
        df["theme_code"] = df["theme_code"].fillna("").astype(str)

    close = (
        pd.to_numeric(df["close"], errors="coerce")
        if "close" in df.columns
        else pd.Series(np.nan, index=df.index)
    )
    pct = (
        pd.to_numeric(df["pct_chg"], errors="coerce")
        if "pct_chg" in df.columns
        else pd.Series(np.nan, index=df.index)
    )
    out = pd.DataFrame(
        {
            "theme_code": df["theme_code"],
            "date": df["date"],
            "index_close": close,
            "index_pct": pct,
        }
    ).sort_values(["theme_code", "date"], kind="stable")
    out = out.drop_duplicates(["theme_code", "date"], keep="last").reset_index(drop=True)

    # 只有涨跌幅时按累计收益补收盘
    need_close = out["index_close"].isna() & out["index_pct"].notna()
    if bool(need_close.any()):
        derived = out.groupby("theme_code")["index_pct"].transform(
            lambda s: 100.0 * (1.0 + s / 100.0).cumprod()
        )
        out["index_close"] = out["index_close"].where(~need_close, derived)
    return out


def _market_returns(market_index: pd.DataFrame | None) -> dict[int, pd.Series]:
    if market_index is None or market_index.empty or "date" not in market_index.columns:
        return {}
    df = market_index.copy()
    df["date"] = df["date"].astype(str).str[:10]
    close = (
        pd.to_numeric(df["close"], errors="coerce")
        if "close" in df.columns
        else pd.Series(np.nan, index=df.index)
    )
    if close.isna().all() and "pct_chg" in df.columns:
        pct = pd.to_numeric(df["pct_chg"], errors="coerce").fillna(0.0)
        close = 100.0 * (1.0 + pct / 100.0).cumprod()
    series = pd.Series(close.to_numpy(), index=df["date"].to_numpy())
    series = series[~series.index.duplicated(keep="last")].sort_index()
    returns: dict[int, pd.Series] = {}
    for window in (5, 10, 20):
        returns[window] = (series / series.shift(window) - 1.0) * 100.0
    return returns


def _market_zt_series(market: pd.DataFrame | None) -> pd.Series | None:
    if market is None or market.empty or "date" not in market.columns or "zt_count" not in market.columns:
        return None
    df = market[["date", "zt_count"]].copy()
    df["date"] = df["date"].astype(str).str[:10]
    df["zt_count"] = pd.to_numeric(df["zt_count"], errors="coerce").fillna(0.0)
    series = pd.Series(df["zt_count"].to_numpy(), index=df["date"].to_numpy())
    return series[~series.index.duplicated(keep="last")].sort_index()


def _attach_index(frame: pd.DataFrame, theme_index: pd.DataFrame, key: str) -> pd.DataFrame:
    out = frame.drop(columns=[c for c in ("index_close", "index_pct") if c in frame.columns])
    if theme_index.empty:
        out["index_close"] = np.nan
        out["index_pct"] = np.nan
        return out
    subset = theme_index[theme_index["theme_code"].eq(key)][["date", "index_close", "index_pct"]]
    if subset.empty:
        out["index_close"] = np.nan
        out["index_pct"] = np.nan
        return out
    merged = out.merge(subset, on="date", how="left")
    if merged["index_pct"].isna().all() and merged["index_close"].notna().any():
        merged["index_pct"] = pd.to_numeric(merged["index_close"], errors="coerce").pct_change() * 100.0
    return merged


def _compute_rs(
    frame: pd.DataFrame,
    market_returns: dict[int, pd.Series],
    market_zt: pd.Series | None,
) -> pd.DataFrame:
    """写入 rs_5d/10d/20d：优先指数累计收益差，无指数时退化为涨停强度差。"""
    close = pd.to_numeric(frame["index_close"], errors="coerce").ffill()
    has_index = bool(close.notna().any())
    zt = _num_col(frame, "zt_count").fillna(0.0)
    dates = pd.Index(frame["date"].astype(str).str[:10])

    for window in (5, 10, 20):
        board_mean = zt.rolling(window, min_periods=1).mean()
        if market_zt is None or market_zt.empty:
            market_mean = pd.Series(0.0, index=frame.index)
        else:
            aligned_zt = market_zt.reindex(dates).ffill().fillna(0.0)
            market_mean = pd.Series(
                aligned_zt.to_numpy(), index=frame.index
            ).rolling(window, min_periods=1).mean()
        fallback = board_mean.to_numpy(dtype="float64") - market_mean.to_numpy(dtype="float64")

        market_ret = market_returns.get(window) if market_returns else None
        if has_index and market_ret is not None and not market_ret.empty:
            theme_ret = (close / close.shift(window) - 1.0) * 100.0
            aligned_ret = market_ret.reindex(dates).to_numpy(dtype="float64")
            frame[f"rs_{window}d"] = theme_ret.to_numpy(dtype="float64") - aligned_ret
        else:
            frame[f"rs_{window}d"] = fallback
    return frame


def _fill_leader_state(frame: pd.DataFrame) -> pd.DataFrame:
    inferred = _infer_leader_state(frame)
    if "leader_state" in frame.columns:
        current = frame["leader_state"].fillna("").astype(str)
        frame["leader_state"] = current.where(current.ne(""), inferred)
    else:
        frame["leader_state"] = inferred
    return frame


def enrich_theme_cycle(
    theme_daily: pd.DataFrame,
    theme_index: pd.DataFrame | None = None,
    market_index: pd.DataFrame | None = None,
    market: pd.DataFrame | None = None,
    caps: dict | None = None,
) -> pd.DataFrame:
    """为板块日线补全指数、RS、热度分位与六阶段周期字段。

    输入 ``theme_daily`` 需含基础强度字段（Task 2/4 产出）；本函数按
    ``theme_code``（为空时按 ``IND_<theme>``）分组、按日期排序独立计算，
    板块之间不共享峰值/分位。
    ``theme_index``/``market_index`` 可为空，此时 ``rs_*`` 退化为
    板块涨停强度相对市场涨停强度；``caps`` 预留给仓位映射，暂未使用。
    """
    if theme_daily is None or theme_daily.empty:
        return pd.DataFrame() if theme_daily is None else theme_daily.copy()

    df = theme_daily.copy().reset_index(drop=True)
    df["date"] = df["date"].astype(str).str[:10]
    df["theme"] = df["theme"].fillna("").astype(str) if "theme" in df.columns else ""
    df["theme_code"] = df["theme_code"].fillna("").astype(str) if "theme_code" in df.columns else ""
    df["_key"] = [theme_key(code, name) for code, name in zip(df["theme_code"], df["theme"])]
    df["_orig"] = np.arange(len(df))

    theme_index_frame = _prepare_theme_index(theme_index)
    market_returns = _market_returns(market_index)
    market_zt = _market_zt_series(market)

    frames: list[pd.DataFrame] = []
    for key, group in df.groupby("_key", sort=False):
        frame = group.sort_values("date", kind="stable").copy()
        frame = _attach_index(frame, theme_index_frame, str(key))
        frame = _compute_rs(frame, market_returns, market_zt)

        if "heat_pct" not in frame.columns or frame["heat_pct"].isna().all():
            frame["heat_pct"] = (
                _rolling_percentile(_num_col(frame, "heat").fillna(0.0))
                if "heat" in frame.columns
                else np.nan
            )
        catch_up = (
            _num_col(frame, "zt_count").fillna(0.0).clip(lower=0.0).sub(1).clip(lower=0).astype(int)
        )
        frame["catch_up_count"] = catch_up
        frame = _fill_leader_state(frame)

        frame = frame.drop(columns=[c for c in CYCLE_COLS if c in frame.columns])
        classified = classify_theme_sequence(frame)
        frame = pd.concat([frame, classified], axis=1)
        frames.append(frame)

    out = pd.concat(frames, ignore_index=True).sort_values("_orig", kind="stable")
    return out.drop(columns=["_key", "_orig"]).reset_index(drop=True)
