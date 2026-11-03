"""题材梯队、题材热度与小弟助攻。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from qd.utils.numbers import clamp, safe_div


def map_theme(industry: str, theme_map: dict[str, list[str]]) -> str:
    industry = str(industry or "")
    for theme, keys in (theme_map or {}).items():
        if industry == theme or industry in keys:
            return theme
    for theme, keys in (theme_map or {}).items():
        if any(k and k in industry for k in keys):
            return theme
    return industry or "未分类"


def first_seal_minutes(value) -> float | None:
    """把官方首封时间（HHMMSS / HH:MM:SS / 数字）转成当日分钟数。"""
    if value is None:
        return None
    try:
        if isinstance(value, (int, np.integer)) and not isinstance(value, bool):
            digits = str(int(value))
        elif isinstance(value, (float, np.floating)):
            if np.isnan(value):
                return None
            digits = str(int(value))
        else:
            if pd.isna(value):
                return None
            text = str(value).strip()
            if not text:
                return None
            digits = "".join(ch for ch in text if ch.isdigit())
    except (TypeError, ValueError):
        return None
    if not digits:
        return None
    digits = digits.zfill(6)[-6:]
    hour, minute = int(digits[:2]), int(digits[2:4])
    if hour > 24 or minute > 59:
        return None
    return float(hour * 60 + minute)


def _official_series(df: pd.DataFrame, col: str) -> pd.Series:
    if col not in df.columns:
        return pd.Series(np.nan, index=df.index, dtype="float64")
    return pd.to_numeric(df[col], errors="coerce")


def _seal_percentile(df: pd.DataFrame) -> pd.Series:
    """官方封单额在当日同题材涨停股中的分位；无官方值时为 NaN。"""
    amount = _official_series(df, "official_seal_amount")
    if amount.notna().sum() == 0:
        return pd.Series(np.nan, index=df.index, dtype="float64")
    return amount.groupby([df["date"], df["theme"]]).rank(pct=True)


def _first_seal_score(df: pd.DataFrame) -> pd.Series:
    """首封时间越早越高（09:30 前视为满分，15:00 视为 0）。"""
    if "official_first_seal" not in df.columns:
        return pd.Series(np.nan, index=df.index, dtype="float64")
    minutes = pd.to_numeric(df["official_first_seal"].map(first_seal_minutes), errors="coerce")
    early = 1.0 - (minutes - 570.0).clip(lower=0.0, upper=330.0) / 330.0
    return early.where(minutes.notna())


BURST_MIN_ZT = 5
BURST_FIRST_RATIO = 0.70
SMALL_MIN_ZT = 5
SMALL_STREAK_DAYS = 2
BIG_MIN_ZT = 8
BIG_STREAK_DAYS = 3
FADE_RATIO = 0.50


def classify_theme_state(
    *,
    zt_count: int,
    zt_1: int,
    zt_2: int,
    zt_3: int,
    zt_4plus: int,
    max_board: int,
    assist_count: int,
    prev_day_zt: float,
    zt5_streak: int,
    broken_count: int = 0,
) -> str:
    """题材结构状态：大主线 > 小主线 > 首板潮 > 退潮 > 普通/沉寂。

    - 大主线：涨停≥5 家连续 3 日、当日≥8 家，且有 4 板以上高度与≥5 家助攻；
    - 小主线：涨停≥5 家连续 2 日，且有 2 板以上梯队；
    - 首板潮：当日涨停≥5、首板占比≥70%、最高板≤2，且封板数不少于炸板数
      （批量首板爆发；theme_days≥2 表示老题材回流再爆发，不是全新题材）；
    - 退潮：昨日≥5 家而当日腰斩，或昨日≥3 家而当日归零。
    """
    if zt_count <= 0:
        return "退潮" if prev_day_zt >= 3 else "沉寂"
    if (
        zt5_streak >= BIG_STREAK_DAYS
        and zt_count >= BIG_MIN_ZT
        and zt_4plus >= 1
        and assist_count >= 5
    ):
        return "大主线"
    if (
        zt5_streak >= SMALL_STREAK_DAYS
        and (zt_2 + zt_3 + zt_4plus) >= 1
        and max_board >= 2
    ):
        return "小主线"
    if (
        zt_count >= BURST_MIN_ZT
        and safe_div(zt_1, zt_count) >= BURST_FIRST_RATIO
        and max_board <= 2
        and broken_count <= zt_count
    ):
        return "首板潮"
    if prev_day_zt >= 5 and zt_count <= prev_day_zt * FADE_RATIO:
        return "退潮"
    return "普通"


def leader_score(tz: pd.DataFrame) -> pd.Series:
    """题材龙头综合分：连板高度优先，其次封单分位、首封时间，最后成交额。

    连板项权重远大于其余项（1 板 = 1000 分），保证高度优先；
    同高度时再比较官方封单额分位、首封时间与成交额。
    """
    boards = pd.to_numeric(tz["boards"], errors="coerce").fillna(0.0).clip(lower=0.0)
    amount = pd.to_numeric(tz["amount"], errors="coerce").fillna(0.0)
    amount_rank = amount.rank(pct=True).fillna(0.0)
    seal_pct = _seal_percentile(tz).fillna(0.0)
    first = _first_seal_score(tz).fillna(0.0)
    return boards * 1000.0 + seal_pct * 300.0 + first * 200.0 + amount_rank * 100.0


def compute_theme_daily(features: pd.DataFrame, theme_map: dict[str, list[str]] | None = None) -> pd.DataFrame:
    """按日按题材计算梯队、龙头、助攻。features 需含 date/code/name/boards/is_zt/is_broken/pct_chg/industry。"""
    if features.empty:
        return pd.DataFrame()
    df = features.copy()
    df["theme"] = df["industry"].map(lambda x: map_theme(x, theme_map or {}))
    df["date"] = df["date"].astype(str).str[:10]
    dates = sorted(df["date"].unique().tolist())
    pos = {d: i for i, d in enumerate(dates)}
    theme_hist: dict[str, list[float]] = {}
    theme_streak: dict[str, dict[str, int]] = {}
    theme_last: dict[str, str] = {}
    rows = []
    prev_date: str | None = None
    for date, g in df.groupby("date", sort=True):
        zt = g[g["is_zt"]].copy()
        for theme, tg in g.groupby("theme"):
            tz = zt[zt["theme"] == theme]
            zt_count = int(len(tz))
            broken = int(tg["is_broken"].fillna(False).sum()) if "is_broken" in tg else 0
            max_board = int(tz["boards"].max()) if zt_count else 0
            avg_board = float(tz["boards"].mean()) if zt_count else 0.0
            levels = tz["boards"].clip(upper=4).value_counts()
            leader = None
            if zt_count:
                ranked = tz.assign(_leader_score=leader_score(tz))
                ranked = ranked.sort_values(["_leader_score", "code"], ascending=[False, True])
                leader = ranked.iloc[0]
            assist = tz[tz["code"] != (leader["code"] if leader is not None else "")] if zt_count else tz
            assist_count = int(len(assist))
            assist_avg = float(assist["pct_chg"].mean()) if assist_count else 0.0
            assist_seal = float(assist["seal_quality"].mean()) if assist_count and "seal_quality" in assist else 0.0
            ladder = (
                (25 if levels.get(1, 0) >= 3 else 0)
                + (25 if levels.get(2, 0) >= 2 else 0)
                + (25 if levels.get(3, 0) >= 1 else 0)
                + (25 if levels.get(4, 0) >= 1 else 0)
            )
            assist_score = clamp(
                0.35 * min(1.0, assist_count / 5)
                + 0.20 * (ladder / 100)
                + 0.20 * clamp(assist_avg / 10, 0, 1)
                + 0.15 * clamp(assist_seal, 0, 1)
                + 0.10 * clamp(safe_div(zt_count, max(1.0, theme_hist.get(theme, [zt_count])[-1])), 0, 1.5) / 1.5
            ) * 100
            heat = zt_count * 10 + ladder * 0.3 + max(0.0, assist_avg) * 2
            history = theme_hist.get(theme, [])
            contiguous = theme_last.get(theme) == prev_date
            prev_day_zt = float(history[-1]) if contiguous and history else 0.0

            prior = theme_streak.get(theme, {"zt3": 0, "zt5": 0, "zt8": 0})
            if contiguous:
                zt3 = prior["zt3"] + 1 if zt_count >= 3 else 0
                zt5 = prior["zt5"] + 1 if zt_count >= SMALL_MIN_ZT else 0
                zt8 = prior["zt8"] + 1 if zt_count >= BIG_MIN_ZT else 0
            else:
                zt3 = 1 if zt_count >= 3 else 0
                zt5 = 1 if zt_count >= SMALL_MIN_ZT else 0
                zt8 = 1 if zt_count >= BIG_MIN_ZT else 0

            zt_1_ratio = safe_div(float(levels.get(1, 0)), float(zt_count)) if zt_count else 0.0
            theme_state = classify_theme_state(
                zt_count=zt_count,
                zt_1=int(levels.get(1, 0)),
                zt_2=int(levels.get(2, 0)),
                zt_3=int(levels.get(3, 0)),
                zt_4plus=int(levels.get(4, 0)),
                max_board=max_board,
                assist_count=assist_count,
                prev_day_zt=prev_day_zt,
                zt5_streak=zt5,
                broken_count=broken,
            )
            breadth_score = clamp(
                0.55 * min(1.0, zt_count / 10.0)
                + 0.25 * min(1.0, (levels.get(2, 0) + levels.get(3, 0) + levels.get(4, 0)) / 4.0)
                + 0.20 * min(1.0, levels.get(1, 0) / 8.0),
                0,
                1,
            ) * 100.0
            ratio = safe_div(zt_count, max(1.0, prev_day_zt)) if prev_day_zt > 0 else 1.0
            persistence_score = clamp(
                0.60 * min(1.0, zt5 / float(BIG_STREAK_DAYS)) + 0.40 * min(1.0, ratio),
                0,
                1,
            ) * 100.0

            prev3 = history[-3:]
            prev_zt = float(sum(prev3) / len(prev3)) if prev3 else zt_count
            divergence = bool((zt_count and assist_count <= 1) or (prev_zt >= 3 and zt_count <= prev_zt * 0.7))
            rows.append(
                {
                    "date": date,
                    "theme": theme,
                    "zt_count": zt_count,
                    "broken_count": broken,
                    "max_board": max_board,
                    "avg_board": avg_board,
                    "zt_1": int(levels.get(1, 0)),
                    "zt_2": int(levels.get(2, 0)),
                    "zt_3": int(levels.get(3, 0)),
                    "zt_4plus": int(levels.get(4, 0)),
                    "zt_1_ratio": round(float(zt_1_ratio), 4),
                    "theme_days": int(zt3),
                    "theme_state": theme_state,
                    "breadth_score": round(float(breadth_score), 2),
                    "persistence_score": round(float(persistence_score), 2),
                    "leader_code": leader["code"] if leader is not None else "",
                    "leader_boards": int(leader["boards"]) if leader is not None else 0,
                    "assist_count": assist_count,
                    "assist_avg_ret": assist_avg,
                    "assist_score": assist_score,
                    "ladder_score": ladder,
                    "heat": heat,
                    "divergence_flag": divergence,
                    "prev_zt_count": int(prev_zt),
                }
            )
            theme_hist.setdefault(theme, []).append(float(zt_count))
            theme_streak[theme] = {"zt3": zt3, "zt5": zt5, "zt8": zt8}
            theme_last[theme] = date
        prev_date = date
    return pd.DataFrame(rows)
