"""题材梯队、题材热度与小弟助攻。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from qd.utils.numbers import clamp, safe_div


THEME_BASE_COLS = [
    "date", "theme", "zt_count", "broken_count", "max_board", "avg_board",
    "zt_1", "zt_2", "zt_3", "zt_4plus", "zt_1_ratio", "theme_days", "theme_state",
    "breadth_score", "persistence_score", "leader_code", "leader_boards",
    "assist_count", "assist_avg_ret", "assist_score", "ladder_score", "heat",
    "divergence_flag", "prev_zt_count",
]
THEME_EXTRA_COLS = [
    "theme_code", "theme_source", "quality", "theme_amount", "breadth_up", "breadth_down",
    "leader_state", "catch_up_count", "index_close", "index_pct",
    "rs_5d", "rs_10d", "rs_20d", "heat_pct",
    "cycle_stage", "cycle_score", "cycle_days", "confidence", "evidence_json",
]
# theme_daily 的可写库列（不含 raw_cycle_stage，该列只用于计算中间结果）
THEME_COLS = THEME_BASE_COLS + THEME_EXTRA_COLS
# 概念题材聚合的完整输出列
THEME_OUTPUT_COLS = THEME_COLS + ["theme_name", "raw_cycle_stage"]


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


def ladder_score(levels) -> int:
    """梯队分档：1 板≥3 家、2 板≥2 家、3 板≥1 家、4 板+≥1 家，各 25 分。"""
    return (
        (25 if levels.get(1, 0) >= 3 else 0)
        + (25 if levels.get(2, 0) >= 2 else 0)
        + (25 if levels.get(3, 0) >= 1 else 0)
        + (25 if levels.get(4, 0) >= 1 else 0)
    )


def assist_score(
    *,
    assist_count: int,
    ladder: int,
    assist_avg: float,
    assist_seal: float,
    zt_count: int,
    last_zt: float,
) -> float:
    """小弟助攻分：助攻家数、梯队、平均收益、封板质量与相对前值放量。"""
    return clamp(
        0.35 * min(1.0, assist_count / 5)
        + 0.20 * (ladder / 100)
        + 0.20 * clamp(assist_avg / 10, 0, 1)
        + 0.15 * clamp(assist_seal, 0, 1)
        + 0.10 * clamp(safe_div(zt_count, max(1.0, last_zt)), 0, 1.5) / 1.5
    ) * 100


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
            ladder = ladder_score(levels)
            assist_value = assist_score(
                assist_count=assist_count,
                ladder=ladder,
                assist_avg=assist_avg,
                assist_seal=assist_seal,
                zt_count=zt_count,
                last_zt=theme_hist.get(theme, [zt_count])[-1],
            )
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
                    "assist_score": assist_value,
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


def _stock_code(value) -> str:
    """个股代码统一为 6 位数字；空值/非数字代码返回空串或原值。"""
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    text = str(value).strip()
    if text.endswith(".0"):
        text = text[:-2]
    if text.isdigit() and text:
        return text.zfill(6)
    return text


def _empty_theme_daily() -> pd.DataFrame:
    return pd.DataFrame(columns=THEME_OUTPUT_COLS)


def compute_concept_theme_daily(
    features: pd.DataFrame,
    membership: pd.DataFrame,
    active_codes=None,
) -> pd.DataFrame:
    """按日按概念题材计算梯队、龙头、助攻与连续天数。

    口径：
    - 只使用 ``membership`` 中 ``source=eastmoney`` 的概念（当前成分快照）行；
      ``active_codes`` 非空时只保留其中的板块代码；
    - 同一股票属于多个概念板块时，在每个板块中都计入一次（多标签口径），
      因此各板块的涨停数之和可能大于全市场涨停数，这不是重复数据；
    - 逐日 merge + groupby，避免一次性 explode 全历史；板块历史只在该板块
      当日有成分股行情时才追加，缺失日期不算连续。

    输出列见 ``THEME_OUTPUT_COLS``；周期相关字段（``index_close`` / ``heat_pct`` /
    ``cycle_*`` 等）先留空，由 ``enrich_theme_cycle`` 统一回填。
    """
    if features is None or features.empty or membership is None or membership.empty:
        return _empty_theme_daily()

    mem = membership.copy()
    for col, default in (("theme_code", ""), ("theme_name", ""), ("source", "")):
        if col not in mem.columns:
            mem[col] = default
    mem["code"] = mem["code"].map(_stock_code)
    mem["theme_code"] = mem["theme_code"].fillna("").astype(str).str.strip()
    mem["theme_name"] = mem["theme_name"].fillna("").astype(str).str.strip()
    mem["source"] = mem["source"].fillna("").astype(str).str.strip().str.lower()
    mem = mem[(mem["source"].eq("eastmoney")) & mem["theme_code"].ne("") & mem["code"].ne("")]
    if active_codes:
        active = {str(code).strip() for code in active_codes}
        mem = mem[mem["theme_code"].isin(active)]
    mem = mem.drop_duplicates(["code", "theme_code"], keep="first")
    if mem.empty:
        return _empty_theme_daily()

    df = features.copy()
    df["date"] = df["date"].astype(str).str[:10]
    df["code"] = df["code"].map(_stock_code)
    for col in ("is_zt", "is_broken"):
        if col in df.columns:
            df[col] = df[col].astype("boolean").fillna(False).astype(bool)
        else:
            df[col] = False
    df["boards"] = pd.to_numeric(df.get("boards"), errors="coerce").fillna(0.0) if "boards" in df.columns else 0.0
    df["amount"] = pd.to_numeric(df.get("amount"), errors="coerce").fillna(0.0) if "amount" in df.columns else 0.0
    df["pct_chg"] = pd.to_numeric(df.get("pct_chg"), errors="coerce").fillna(0.0) if "pct_chg" in df.columns else 0.0
    if "seal_quality" not in df.columns:
        df["seal_quality"] = 0.0

    mem_cols = mem[["code", "theme_code", "theme_name"]]
    theme_hist: dict[str, list[float]] = {}
    theme_streak: dict[str, dict[str, int]] = {}
    theme_last: dict[str, str] = {}
    rows: list[dict] = []
    prev_date: str | None = None

    for date, g in df.groupby("date", sort=True):
        merged = g.merge(mem_cols, on="code", how="inner")
        if merged.empty:
            prev_date = date
            continue
        for theme_code, tg in merged.groupby("theme_code", sort=True):
            names = tg["theme_name"].dropna().astype(str)
            theme_name = next((name for name in names if name), str(theme_code))
            tz = tg[tg["is_zt"]].copy()

            zt_count = int(len(tz))
            broken = int(tg["is_broken"].sum())
            theme_amount = float(tg["amount"].sum())
            breadth_up = int((tg["pct_chg"] > 0).sum())
            breadth_down = int((tg["pct_chg"] < 0).sum())
            max_board = int(tz["boards"].max()) if zt_count else 0
            avg_board = float(tz["boards"].mean()) if zt_count else 0.0
            levels = tz["boards"].clip(upper=4).astype(int).value_counts() if zt_count else pd.Series(dtype="int64")

            leader = None
            if zt_count:
                tz["_boards"] = pd.to_numeric(tz["boards"], errors="coerce").fillna(0.0)
                tz["_seal"] = (
                    pd.to_numeric(tz["official_seal_amount"], errors="coerce")
                    if "official_seal_amount" in tz.columns
                    else np.nan
                )
                tz["_amount"] = pd.to_numeric(tz["amount"], errors="coerce").fillna(0.0)
                tz["code"] = tz["code"].astype(str)
                ranked = tz.sort_values(
                    ["_boards", "_seal", "_amount", "code"],
                    ascending=[False, False, False, True],
                    na_position="last",
                    kind="stable",
                )
                leader = ranked.iloc[0]

            if zt_count:
                assist = tz[tz["code"].ne(str(leader["code"]))]
            else:
                assist = tz
            assist_count = int(len(assist))
            assist_avg = float(assist["pct_chg"].mean()) if assist_count else 0.0
            assist_seal = (
                float(assist["seal_quality"].mean())
                if assist_count and "seal_quality" in assist.columns
                else 0.0
            )
            ladder = ladder_score(levels)

            history = theme_hist.get(theme_code, [])
            contiguous = theme_last.get(theme_code) == prev_date
            prev_day_zt = float(history[-1]) if contiguous and history else 0.0

            prior = theme_streak.get(theme_code, {"zt3": 0, "zt5": 0, "zt8": 0})
            if contiguous:
                zt3 = prior["zt3"] + 1 if zt_count >= 3 else 0
                zt5 = prior["zt5"] + 1 if zt_count >= SMALL_MIN_ZT else 0
                zt8 = prior["zt8"] + 1 if zt_count >= BIG_MIN_ZT else 0
            else:
                zt3 = 1 if zt_count >= 3 else 0
                zt5 = 1 if zt_count >= SMALL_MIN_ZT else 0
                zt8 = 1 if zt_count >= BIG_MIN_ZT else 0

            assist_value = assist_score(
                assist_count=assist_count,
                ladder=ladder,
                assist_avg=assist_avg,
                assist_seal=assist_seal,
                zt_count=zt_count,
                last_zt=history[-1] if history else zt_count,
            )
            heat = zt_count * 10 + ladder * 0.3 + max(0.0, assist_avg) * 2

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
            prev_zt = float(sum(prev3) / len(prev3)) if prev3 else float(zt_count)
            divergence = bool(
                (zt_count and assist_count <= 1) or (prev_zt >= 3 and zt_count <= prev_zt * 0.7)
            )

            if zt_count > 0 and leader is not None:
                leader_state = "涨停"
            elif prev_zt > 0:
                leader_state = "断板"
            elif broken > 0:
                leader_state = "炸板"
            elif divergence:
                leader_state = "分歧"
            else:
                leader_state = "无"

            catch_up_count = max(0, zt_count - 1)
            rows.append(
                {
                    "date": date,
                    # 概念题材使用“名称#代码”命名空间，避免与行业题材同名时
                    # 覆盖 theme_daily 的行业行，影响旧策略与回测。
                    "theme": f"{theme_name}#{theme_code}",
                    "theme_name": theme_name,
                    "theme_code": theme_code,
                    "theme_source": "concept",
                    "quality": "current_approx",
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
                    "leader_code": str(leader["code"]) if leader is not None else "",
                    "leader_boards": int(leader["boards"]) if leader is not None else 0,
                    "assist_count": assist_count,
                    "assist_avg_ret": assist_avg,
                    "assist_score": assist_value,
                    "ladder_score": ladder,
                    "heat": heat,
                    "divergence_flag": divergence,
                    "prev_zt_count": int(prev_zt),
                    "theme_amount": theme_amount,
                    "breadth_up": breadth_up,
                    "breadth_down": breadth_down,
                    "leader_state": leader_state,
                    "catch_up_count": catch_up_count,
                    "index_close": np.nan,
                    "index_pct": np.nan,
                    "rs_5d": np.nan,
                    "rs_10d": np.nan,
                    "rs_20d": np.nan,
                    "heat_pct": np.nan,
                    "cycle_stage": None,
                    "cycle_score": np.nan,
                    "cycle_days": np.nan,
                    "confidence": np.nan,
                    "evidence_json": None,
                    "raw_cycle_stage": None,
                }
            )

            theme_hist.setdefault(theme_code, []).append(float(zt_count))
            theme_streak[theme_code] = {"zt3": zt3, "zt5": zt5, "zt8": zt8}
            theme_last[theme_code] = date
        prev_date = date

    out = pd.DataFrame(rows)
    for col in THEME_OUTPUT_COLS:
        if col not in out.columns:
            out[col] = np.nan
    return out[THEME_OUTPUT_COLS]
