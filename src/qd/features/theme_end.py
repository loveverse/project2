"""题材终结判定。

口径（对齐 ``align-taoguba-dragon-identity`` spec）：
- 龙头在 ``[d-2, d]`` 三个交易日内至少 2 次跌停；
- 这两次跌停中至少一次「跌停封单/流通市值 ≥0.5%」或「全天未撬板且成交额较前
  5 日均额萎缩 ≥30%」；字段缺失时用缩量条件兜底，两者都无法判断时保守视为不成立；
- 当日题材涨停家数 ≤1 且无新增首板；
- 三项严格同时成立才写终结，``exit_only_until = d + 10 个交易日``；
- 同题材 10 个交易日内不重复写终结事件。

纯函数 ``detect_theme_ends`` 不读写库；``rebuild_theme_end`` 负责读库、向前
多读 warmup 交易日并幂等写入 ``theme_end_daily``。
"""

from __future__ import annotations

import json
from typing import Any

import numpy as np
import pandas as pd

from qd.features.regulation import HEALTH_NEGATIVE
from qd.features.theme_roles import (
    _date_text,
    _empty,
    _norm_code,
    _num,
    _parse_metrics,
    _text,
    _truthy,
)
from qd.logging import get_logger
from qd.utils.calendar import to_date

log = get_logger("features.theme_end")

END_COLS = [
    "date", "theme_id", "theme_name", "end_date", "end_reason",
    "leader_code", "leader_name", "exit_only_until", "evidence_json",
]

SEAL_RATIO_MIN = 0.005
SHRINK_RATIO = 0.7
DT_WINDOW = 2
EXIT_DAYS = 10
CONFIRM_WINDOW = 3
END_REASON_DOUBLE_DT = "龙头双跌停"
END_REASON_HALVED = "家数腰斩"
END_REASON_NO_REPAIR = "断板无修复A杀"

_FEATURE_COLS = [
    "date", "code", "name", "open", "high", "low", "close", "preclose", "pct_chg", "amount", "boards",
    "is_zt", "is_dt", "is_broken",
]
_STRENGTH_COLS = [
    "date", "theme_id", "theme_name", "zt_count", "zt_1", "max_board", "leader_code",
    "anchor_health",
]
_REASON_COLS = ["date", "code", "seal_amount", "float_market_cap", "open_count"]
_ROLE_COLS = ["date", "theme_id", "code", "name", "role", "metrics_json"]
_DRAGON_COLS = ["date", "theme_id", "theme_name", "dragon_type", "code", "name"]
_PRIOR_COLS = ["theme_id", "end_date"]


# ---------------------------------------------------------------------------
# 字段清洗
# ---------------------------------------------------------------------------
def _num_or_nan(value) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return np.nan
    return np.nan if np.isnan(number) else number


def _normalize_features(features: pd.DataFrame | None) -> pd.DataFrame:
    if features is None or features.empty or not {"date", "code"}.issubset(features.columns):
        return _empty(_FEATURE_COLS)
    df = features.copy()
    for col, default in (
        ("name", ""), ("open", np.nan), ("high", np.nan), ("low", np.nan),
        ("close", np.nan), ("preclose", np.nan), ("pct_chg", 0.0), ("amount", 0.0),
        ("boards", 0.0), ("is_zt", False), ("is_dt", False), ("is_broken", False),
    ):
        if col not in df.columns:
            df[col] = default
    df["date"] = df["date"].map(_date_text)
    df["code"] = df["code"].map(_norm_code)
    df["name"] = df["name"].map(_text)
    for col in ("open", "high", "low", "close", "preclose", "pct_chg", "amount", "boards"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    for col in ("is_zt", "is_dt", "is_broken"):
        df[col] = df[col].map(_truthy)
    df = df[df["date"].ne("") & df["code"].ne("")]
    return df.drop_duplicates(["date", "code"], keep="last").reset_index(drop=True)[_FEATURE_COLS]


def _normalize_strength(strength: pd.DataFrame | None) -> pd.DataFrame:
    if strength is None or strength.empty or not {"date", "theme_id"}.issubset(strength.columns):
        return _empty(_STRENGTH_COLS)
    df = strength.copy()
    for col, default in (
        ("theme_name", ""), ("zt_count", 0.0), ("zt_1", 0.0), ("max_board", 0.0),
        ("leader_code", ""), ("anchor_health", ""),
    ):
        if col not in df.columns:
            df[col] = default
    df["date"] = df["date"].map(_date_text)
    df["theme_id"] = df["theme_id"].map(_text)
    df["theme_name"] = df["theme_name"].map(_text)
    df["leader_code"] = df["leader_code"].map(_norm_code)
    df["anchor_health"] = df["anchor_health"].map(_text)
    for col in ("zt_count", "zt_1", "max_board"):
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0.0)
    df = df[df["date"].ne("") & df["theme_id"].ne("")]
    return df.drop_duplicates(["date", "theme_id"], keep="last").reset_index(drop=True)[
        _STRENGTH_COLS
    ]


def _normalize_reasons(reasons: pd.DataFrame | None) -> pd.DataFrame:
    if reasons is None or reasons.empty or not {"date", "code"}.issubset(reasons.columns):
        return _empty(_REASON_COLS)
    df = reasons.copy()
    for col in ("seal_amount", "float_market_cap", "open_count"):
        if col not in df.columns:
            df[col] = np.nan
    df["date"] = df["date"].map(_date_text)
    df["code"] = df["code"].map(_norm_code)
    for col in ("seal_amount", "float_market_cap", "open_count"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df[df["date"].ne("") & df["code"].ne("")]
    return df.drop_duplicates(["date", "code"], keep="last").reset_index(drop=True)[_REASON_COLS]


def _normalize_roles(roles: pd.DataFrame | None) -> pd.DataFrame:
    if roles is None or roles.empty or not {"date", "theme_id", "code"}.issubset(roles.columns):
        return _empty(_ROLE_COLS)
    df = roles.copy()
    for col, default in (("name", ""), ("role", ""), ("metrics_json", "")):
        if col not in df.columns:
            df[col] = default
    df["date"] = df["date"].map(_date_text)
    df["theme_id"] = df["theme_id"].map(_text)
    df["code"] = df["code"].map(_norm_code)
    df["name"] = df["name"].map(_text)
    df["role"] = df["role"].map(_text)
    df["metrics_json"] = df["metrics_json"].map(_text)
    df = df[df["date"].ne("") & df["theme_id"].ne("") & df["code"].ne("")]
    return df.drop_duplicates(["date", "theme_id", "code"], keep="last").reset_index(drop=True)[
        _ROLE_COLS
    ]


def _normalize_dragons(dragons: pd.DataFrame | None) -> pd.DataFrame:
    if dragons is None or dragons.empty or not {"date", "theme_id", "code"}.issubset(
        dragons.columns
    ):
        return _empty(_DRAGON_COLS)
    df = dragons.copy()
    for col, default in (("theme_name", ""), ("dragon_type", ""), ("name", "")):
        if col not in df.columns:
            df[col] = default
    df["date"] = df["date"].map(_date_text)
    df["theme_id"] = df["theme_id"].map(_text)
    df["theme_name"] = df["theme_name"].map(_text)
    df["dragon_type"] = df["dragon_type"].map(_text)
    df["code"] = df["code"].map(_norm_code)
    df["name"] = df["name"].map(_text)
    df = df[df["date"].ne("") & df["theme_id"].ne("") & df["code"].ne("")]
    return df.drop_duplicates(["date", "theme_id", "dragon_type", "code"], keep="last").reset_index(
        drop=True
    )[_DRAGON_COLS]


def _normalize_prior(prior_ends: pd.DataFrame | None) -> pd.DataFrame:
    if prior_ends is None or prior_ends.empty or "theme_id" not in prior_ends.columns:
        return _empty(_PRIOR_COLS)
    df = prior_ends.copy()
    if "end_date" not in df.columns:
        df["end_date"] = ""
    df["theme_id"] = df["theme_id"].map(_text)
    df["end_date"] = df["end_date"].map(_date_text)
    df = df[df["theme_id"].ne("") & df["end_date"].ne("")]
    return df.drop_duplicates(["theme_id", "end_date"], keep="last").reset_index(drop=True)[
        _PRIOR_COLS
    ]


def _calendar_list(calendar, frames: list[pd.DataFrame]) -> list[str]:
    if calendar is not None and len(calendar) > 0:
        dates = {_date_text(item) for item in calendar}
        return sorted(date for date in dates if date)
    dates: set[str] = set()
    for frame in frames:
        if frame is not None and not frame.empty and "date" in frame.columns:
            dates.update(_date_text(value) for value in frame["date"].tolist())
    dates.discard("")
    return sorted(dates)


def _role_boards(row: dict, feat_by_key: dict) -> float:
    metrics = _parse_metrics(row.get("metrics_json"))
    feature = feat_by_key.get((row["date"], row["code"]), {})
    return _num(feature.get("boards"), _num(metrics.get("boards")))


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def detect_theme_ends(
    features: pd.DataFrame | None,
    strength: pd.DataFrame | None,
    reasons: pd.DataFrame | None,
    roles: pd.DataFrame | None,
    dragons: pd.DataFrame | None,
    calendar,
    prior_ends: pd.DataFrame | None = None,
    anchor_health: dict[str, str] | None = None,
) -> pd.DataFrame:
    """逐题材逐日判定终结；三项严格同时成立才输出一行。

    ``anchor_health`` 可选映射（theme_id/theme_name → 健康/监管观察/强负反馈）：
    健康或监管观察时即使三项满足也记为“分歧延续”，不写终结；缺失时保持旧行为。
    """
    feat = _normalize_features(features)
    strength_df = _normalize_strength(strength)
    role_df = _normalize_roles(roles)
    if feat.empty or (strength_df.empty and role_df.empty):
        return _empty(END_COLS)

    reason_df = _normalize_reasons(reasons)
    dragon_df = _normalize_dragons(dragons)
    prior_df = _normalize_prior(prior_ends)
    health_map = {
        str(key): _text(value) for key, value in (anchor_health or {}).items() if _text(value)
    }

    dates = _calendar_list(calendar, [feat, strength_df, role_df, dragon_df])
    if not dates:
        return _empty(END_COLS)
    position = {date: index for index, date in enumerate(dates)}

    feat_by_key = {(row["date"], row["code"]): row for row in feat.to_dict("records")}
    reason_by_key = {
        (row["date"], row["code"]): row for row in reason_df.to_dict("records")
    }
    strength_by_key = {
        (row["date"], row["theme_id"]): row for row in strength_df.to_dict("records")
    }

    def _health_for(theme_id: str, theme_name: str, date: str) -> str:
        """锚定健康度：显式映射优先，其次取当日强度表；都缺失返回空串（旧行为）。"""
        explicit = health_map.get(theme_id) or health_map.get(theme_name)
        if explicit:
            return explicit
        return _text(strength_by_key.get((date, theme_id), {}).get("anchor_health"))
    role_by_date_theme: dict[tuple[str, str], list[dict]] = {}
    theme_dates: dict[str, set[str]] = {}
    for row in role_df.to_dict("records"):
        role_by_date_theme.setdefault((row["date"], row["theme_id"]), []).append(row)
        theme_dates.setdefault(row["theme_id"], set()).add(row["date"])
    dragon_by_theme: dict[str, list[dict]] = {}
    for row in dragon_df.to_dict("records"):
        dragon_by_theme.setdefault(row["theme_id"], []).append(row)
    for row in strength_df.to_dict("records"):
        theme_dates.setdefault(row["theme_id"], set()).add(row["date"])
    for theme_id in dragon_by_theme:
        theme_dates.setdefault(theme_id, set())

    last_end_pos: dict[str, int] = {}
    for row in prior_df.to_dict("records"):
        if row["end_date"] in position:
            last_end_pos[row["theme_id"]] = max(
                last_end_pos.get(row["theme_id"], 0), position[row["end_date"]]
            )

    def _leader_for(theme_id: str, date: str) -> dict:
        day_pos = position.get(date)
        if day_pos is None:
            return {}
        previous = dates[day_pos - 1] if day_pos > 0 else ""
        for source_date in (previous, date):
            row = strength_by_key.get((source_date, theme_id), {})
            code = _norm_code(row.get("leader_code")) if row else ""
            if code:
                return {"code": code, "name": _text(feat_by_key.get((source_date, code), {}).get("name"))}
        candidates = [
            row
            for row in dragon_by_theme.get(theme_id, [])
            if row["date"] <= date and row["dragon_type"] in ("总龙", "板块龙")
        ]
        if candidates:
            candidates.sort(key=lambda row: (row["date"], row["dragon_type"] == "总龙"))
            pick = candidates[-1]
            return {
                "code": pick["code"],
                "name": pick["name"] or _text(feat_by_key.get((date, pick["code"]), {}).get("name")),
            }
        rows = role_by_date_theme.get((date, theme_id), [])
        if rows:
            pick = max(rows, key=lambda row: (_role_boards(row, feat_by_key), row["code"]))
            return {
                "code": pick["code"],
                "name": pick["name"] or _text(feat_by_key.get((date, pick["code"]), {}).get("name")),
            }
        return {}

    def _no_support(leader_code: str, date: str) -> tuple[bool, float, bool]:
        """条件二：封单占比 ≥0.5%，或（未撬板且缩量 ≥30%）。

        跌停股通常不在涨停原因表里，缺失封单数据时用日线（一字/收盘封死 + 缩量）兜底。
        """
        reason = reason_by_key.get((date, leader_code), {})
        seal = _num_or_nan(reason.get("seal_amount"))
        cap = _num_or_nan(reason.get("float_market_cap"))
        ratio = seal / cap if not np.isnan(seal) and not np.isnan(cap) and cap > 0 else np.nan
        if not np.isnan(ratio) and ratio >= SEAL_RATIO_MIN:
            return True, ratio, False

        open_count = _num_or_nan(reason.get("open_count"))
        feature = feat_by_key.get((date, leader_code), {})
        amount = _num_or_nan(feature.get("amount"))
        high = _num_or_nan(feature.get("high"))
        low = _num_or_nan(feature.get("low"))
        close = _num_or_nan(feature.get("close"))
        day_pos = position.get(date)
        if day_pos is None or np.isnan(amount) or amount <= 0:
            return False, ratio, False
        history = dates[max(0, day_pos - 5) : day_pos]
        amounts = [
            _num_or_nan(feat_by_key.get((item, leader_code), {}).get("amount"))
            for item in history
        ]
        amounts = [value for value in amounts if not np.isnan(value) and value > 0]
        if not amounts:
            return False, ratio, False
        previous_avg = float(sum(amounts) / len(amounts))
        shrink = amount <= previous_avg * SHRINK_RATIO
        if not shrink:
            return False, ratio, False

        if not np.isnan(open_count):
            untouched = open_count == 0
        else:
            # 无撬板数据：一字跌停或收盘封死跌停视为无承接
            one_word = (
                not np.isnan(high)
                and not np.isnan(low)
                and high > 0
                and high <= low * 1.002
            )
            sealed_at_close = (
                not np.isnan(close)
                and not np.isnan(low)
                and close > 0
                and close <= low * 1.002
            )
            untouched = one_word or sealed_at_close
        if untouched:
            return True, ratio, True
        return False, ratio, False

    rows: list[dict] = []
    for theme_id in sorted(theme_dates):
        day_dates = sorted(theme_dates.get(theme_id, set()), key=lambda item: position.get(item, 10**9))
        for date in day_dates:
            day_pos = position.get(date)
            if day_pos is None:
                continue
            leader = _leader_for(theme_id, date)
            leader_code = leader.get("code", "")
            if not leader_code:
                continue

            window = dates[max(0, day_pos - DT_WINDOW) : day_pos + 1]
            dt_dates = [
                item
                for item in window
                if _truthy(feat_by_key.get((item, leader_code), {}).get("is_dt"))
            ]
            if len(dt_dates) < 2:
                continue

            support_ok = False
            support_ratio = np.nan
            shrink_used = False
            for item in dt_dates:
                ok, ratio, shrink = _no_support(leader_code, item)
                if ok:
                    support_ok = True
                    support_ratio = ratio
                    shrink_used = shrink
                    break
            if not support_ok:
                continue

            # 条件三允许在第二次跌停后 0~3 个交易日内确认：
            # 龙头双跌停当天板块可能仍有跟风，次日跟风消失才是“无小弟助攻”。
            end_date = ""
            end_zt = end_zt1 = 0
            end_strength: dict = {}
            for offset in range(0, CONFIRM_WINDOW + 1):
                confirm_pos = day_pos + offset
                if confirm_pos >= len(dates):
                    break
                confirm_date = dates[confirm_pos]
                if offset > 0 and _truthy(
                    feat_by_key.get((confirm_date, leader_code), {}).get("is_zt")
                ):
                    # 龙头在确认窗口内回封，视为修复，不终结
                    break
                confirm_row = strength_by_key.get((confirm_date, theme_id), {})
                if confirm_row:
                    zt_count = int(_num(confirm_row.get("zt_count")))
                    zt_1 = int(_num(confirm_row.get("zt_1")))
                else:
                    today_roles = role_by_date_theme.get((confirm_date, theme_id), [])
                    zt_rows = [
                        row for row in today_roles
                        if _truthy(feat_by_key.get((confirm_date, row["code"]), {}).get("is_zt"))
                    ]
                    zt_count = len(zt_rows)
                    zt_1 = sum(1 for row in zt_rows if _role_boards(row, feat_by_key) == 1)
                if zt_count <= 1 and zt_1 == 0:
                    end_date = confirm_date
                    end_zt, end_zt1 = zt_count, zt_1
                    end_strength = confirm_row
                    break

            if not end_date:
                continue
            theme_name = _text(end_strength.get("theme_name")) or _text(
                strength_by_key.get((end_date, theme_id), {}).get("theme_name")
            ) or theme_id
            health = _health_for(theme_id, theme_name, end_date)
            # 监管锚定健康度闸门：健康/监管观察视为分歧延续，不放行终结
            if health and health != HEALTH_NEGATIVE:
                log.info(
                    "%s ~ %s 三项满足但 anchor_health=%s，记为分歧延续（不终结）",
                    theme_id, end_date, health,
                )
                continue
            confirm_pos = position.get(end_date, day_pos)
            if theme_id in last_end_pos and 0 <= confirm_pos - last_end_pos[theme_id] <= EXIT_DAYS:
                continue
            last_end_pos[theme_id] = confirm_pos

            if len(dt_dates) >= 2:
                end_reason = END_REASON_DOUBLE_DT
            elif end_zt == 0:
                end_reason = END_REASON_HALVED
            else:
                end_reason = END_REASON_NO_REPAIR
            exit_only_until = dates[min(confirm_pos + EXIT_DAYS, len(dates) - 1)]
            evidence = {
                "leader_code": leader_code,
                "dt_dates": dt_dates,
                "confirm_date": end_date,
                "seal_ratio": None if np.isnan(support_ratio) else round(float(support_ratio), 4),
                "amount_shrink": bool(shrink_used),
                "zt_count": int(end_zt),
                "zt_1": int(end_zt1),
                "anchor_health": health,
            }
            rows.append(
                {
                    "date": end_date,
                    "theme_id": theme_id,
                    "theme_name": theme_name,
                    "end_date": end_date,
                    "end_reason": end_reason,
                    "leader_code": leader_code,
                    "leader_name": _text(leader.get("name")),
                    "exit_only_until": exit_only_until,
                    "evidence_json": json.dumps(evidence, ensure_ascii=False),
                }
            )

    if not rows:
        return _empty(END_COLS)
    return pd.DataFrame(rows, columns=END_COLS).sort_values(
        ["date", "theme_id"], kind="stable"
    ).reset_index(drop=True)


# ---------------------------------------------------------------------------
# DB 入口
# ---------------------------------------------------------------------------
def _load_start(db, start_iso: str, warmup_days: int) -> str:
    if warmup_days <= 0:
        return start_iso
    for sql in (
        "SELECT DISTINCT date FROM trade_calendar WHERE date < ? ORDER BY date DESC LIMIT ?",
        "SELECT DISTINCT date FROM stock_daily_features WHERE date < ? ORDER BY date DESC LIMIT ?",
        "SELECT DISTINCT date FROM theme_strength_daily WHERE date < ? ORDER BY date DESC LIMIT ?",
    ):
        try:
            frame = db.query(sql, (start_iso, warmup_days))
            if frame is not None and not frame.empty:
                return min(str(value)[:10] for value in frame["date"].tolist())
        except Exception as exc:  # noqa: BLE001 - 辅助表缺失时退化
            log.warning("读取题材终结 warmup 日期失败: %s", exc)
    return start_iso


def _query(db, sql: str, params: tuple) -> pd.DataFrame:
    try:
        frame = db.query(sql, params)
        return pd.DataFrame() if frame is None else frame
    except Exception as exc:  # noqa: BLE001 - 空表/缺表时返回空结果
        log.warning("读取题材终结输入失败: %s", exc)
        return pd.DataFrame()


def _crop(frame: pd.DataFrame, start_iso: str, end_iso: str) -> pd.DataFrame:
    if frame is None or frame.empty or "date" not in frame.columns:
        return frame
    dates = frame["date"].astype(str).str[:10]
    return frame[(dates >= start_iso) & (dates <= end_iso)].reset_index(drop=True)


def rebuild_theme_end(
    db,
    start: str,
    end: str,
    warmup_days: int = 10,
) -> dict[str, Any]:
    """读取 v2 表判定题材终结并幂等写入 ``theme_end_daily``。"""
    start_iso = to_date(start).isoformat()
    end_iso = to_date(end).isoformat()
    if start_iso > end_iso:
        start_iso, end_iso = end_iso, start_iso
    load_start = _load_start(db, start_iso, warmup_days)

    features = _query(
        db,
        "SELECT date, code, name, open, high, low, close, preclose, pct_chg, amount, boards, "
        "is_zt, is_dt, is_broken "
        "FROM stock_daily_features WHERE date BETWEEN ? AND ?",
        (load_start, end_iso),
    )
    strength = _query(
        db,
        "SELECT date, theme_id, theme_name, zt_count, zt_1, max_board, leader_code, "
        "anchor_health FROM theme_strength_daily WHERE date BETWEEN ? AND ?",
        (load_start, end_iso),
    )
    if strength.empty:
        # 旧库缺 anchor_health 列时退回基础字段；缺失健康度保持旧行为
        strength = _query(
            db,
            "SELECT date, theme_id, theme_name, zt_count, zt_1, max_board, leader_code "
            "FROM theme_strength_daily WHERE date BETWEEN ? AND ?",
            (load_start, end_iso),
        )
    reasons = _query(
        db,
        "SELECT date, code, seal_amount, float_market_cap, open_count "
        "FROM stock_limit_reason WHERE date BETWEEN ? AND ?",
        (load_start, end_iso),
    )
    roles = _query(
        db,
        "SELECT date, theme_id, code, name, role, metrics_json "
        "FROM theme_role_daily WHERE date BETWEEN ? AND ?",
        (load_start, end_iso),
    )
    dragons = _query(
        db,
        "SELECT date, theme_id, theme_name, dragon_type, code, name "
        "FROM theme_dragon_daily WHERE date BETWEEN ? AND ?",
        (load_start, end_iso),
    )
    calendar = _query(
        db,
        "SELECT date FROM trade_calendar WHERE date BETWEEN ? AND ? ORDER BY date",
        (load_start, end_iso),
    )
    prior = _query(
        db,
        "SELECT theme_id, MAX(end_date) AS end_date FROM theme_end_daily "
        "WHERE end_date < ? GROUP BY theme_id",
        (start_iso,),
    )

    db.execute("DELETE FROM theme_end_daily WHERE date BETWEEN ? AND ?", (start_iso, end_iso))
    if features.empty:
        log.info("%s ~ %s 题材终结重建：特征为空，跳过写入", start_iso, end_iso)
        return {"rows": 0, "dates": 0}

    calendar_list = [] if calendar.empty else [str(value)[:10] for value in calendar["date"].tolist()]
    health_map: dict[str, str] = {}
    if not strength.empty and "anchor_health" in strength.columns:
        ordered = strength.sort_values("date", kind="stable")
        for _, row in ordered.iterrows():
            health = _text(row.get("anchor_health"))
            if not health:
                continue
            for key in (row.get("theme_id"), row.get("theme_name")):
                name = _text(key)
                if name:
                    health_map[name] = health
    out = detect_theme_ends(
        features, strength, reasons, roles, dragons, calendar_list, prior, health_map
    )
    out = _crop(out, start_iso, end_iso)
    if out.empty:
        log.info("%s ~ %s 题材终结重建：无终结事件", start_iso, end_iso)
        return {"rows": 0, "dates": 0}

    written = db.upsert("theme_end_daily", out, END_COLS)
    dates = int(out["date"].nunique())
    log.info("%s ~ %s 题材终结重建：%d 行，%d 个交易日", start_iso, end_iso, written, dates)
    return {"rows": written, "dates": dates}


def load_active_ends(db, date) -> pd.DataFrame:
    """返回 ``end_date <= date <= exit_only_until`` 的终结事件（表缺失时为空）。"""
    target = str(to_date(date))
    try:
        frame = db.query(
            "SELECT date, theme_id, theme_name, end_date, end_reason, exit_only_until "
            "FROM theme_end_daily WHERE end_date <= ? AND exit_only_until >= ? "
            "ORDER BY theme_id",
            (target, target),
        )
        return pd.DataFrame() if frame is None else frame
    except Exception as exc:  # noqa: BLE001 - 表未建时降级为空
        log.warning("读取题材终结事件失败: %s", exc)
        return pd.DataFrame(columns=END_COLS[:6])


def is_exit_only(db, theme_id: str, date) -> bool:
    """题材是否处于终结后禁买窗口；theme_id / theme_name 均可命中。"""
    target = str(to_date(date))
    key = _text(theme_id)
    if not key:
        return False
    try:
        frame = db.query(
            "SELECT 1 FROM theme_end_daily WHERE (theme_id = ? OR theme_name = ?) "
            "AND end_date <= ? AND exit_only_until >= ? LIMIT 1",
            (key, key, target, target),
        )
        return frame is not None and not frame.empty
    except Exception as exc:  # noqa: BLE001 - 表未建时视为未终结
        log.warning("读取题材禁买窗口失败: %s", exc)
        return False
