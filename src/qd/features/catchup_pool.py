"""补涨池：断板节点 + 题材正宗度 + 低位小盘 + 资金/板块承接打分。

口径：
- 断板节点：周期内空间龙首次断板日 D，候选窗口 D-1 ~ D+2；
- 断板日题材涨停腰斩（≤前一日 50%）或同题材跌停 ≥3 家时，当日不生成补涨；
- 候选：同题材低位 0-2 板，5 日涨幅落后龙头 ≥5 个百分点，首板优先；
- 正宗度：主因题材与龙头一致 > 标签重合 ≥50% > confirmed 概念成分 > 仅扩散成员；
- 目标高度 = 龙头最高板 - 2，仓位 1-2 成，断板即走。

纯函数 ``build_catchup_pool`` 不读写库；``rebuild_catchup_pool`` 负责读库、
向前多读 warmup 交易日并幂等写入 ``theme_catchup_daily``。
"""

from __future__ import annotations

import json
from typing import Any

import numpy as np
import pandas as pd

from qd.features.theme_roles import (
    _crop,
    _date_text,
    _empty,
    _norm_code,
    _normalize_features,
    _normalize_membership,
    _normalize_roles,
    _normalize_strength,
    _num,
    _parse_metrics,
    _records,
    _ret5_map,
    _text,
    _truthy,
)
from qd.logging import get_logger
from qd.utils.calendar import to_date

log = get_logger("features.catchup_pool")

CATCHUP_COLS = [
    "date", "theme_id", "theme_name", "cycle_id",
    "leader_code", "leader_name", "leader_boards",
    "node_date", "batch", "code", "name",
    "boards", "is_zt", "score",
    "authentic_score", "money_score", "low_position_score", "support_score",
    "target_boards", "evidence_json",
]
DRAGON_COLS = ["date", "code", "theme_id", "dragon_type", "boards", "cycle_id", "cycle_start_date"]
_REASON_COLS = [
    "date", "code", "reason_tags", "primary_theme_id", "primary_theme_name",
    "seal_amount", "float_market_cap",
]

MIN_LAG = 5.0
MAX_ROWS_PER_THEME_DAY = 5
DT_SUPPRESS = 3

WEIGHT_AUTHENTIC = 0.35
WEIGHT_MONEY = 0.30
WEIGHT_LOW = 0.20
WEIGHT_SUPPORT = 0.15


# ---------------------------------------------------------------------------
# 输入标准化
# ---------------------------------------------------------------------------
def _normalize_reasons(reasons: pd.DataFrame | None) -> pd.DataFrame:
    if reasons is None or reasons.empty or not {"date", "code"}.issubset(reasons.columns):
        return _empty(_REASON_COLS)
    df = reasons.copy()
    for col, default in (
        ("reason_tags", ""), ("primary_theme_id", ""), ("primary_theme_name", ""),
        ("seal_amount", 0.0), ("float_market_cap", 0.0),
    ):
        if col not in df.columns:
            df[col] = default
    df["date"] = df["date"].map(_date_text)
    df["code"] = df["code"].map(_norm_code)
    df["reason_tags"] = df["reason_tags"].map(_text)
    df["primary_theme_id"] = df["primary_theme_id"].map(_text)
    df["primary_theme_name"] = df["primary_theme_name"].map(_text)
    for col in ("seal_amount", "float_market_cap"):
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0.0)
    df = df[df["date"].ne("") & df["code"].ne("")]
    return df.drop_duplicates(["date", "code"], keep="last").reset_index(drop=True)


def _normalize_dragons(dragons: pd.DataFrame | None) -> pd.DataFrame:
    if dragons is None or dragons.empty or not {"date", "code", "theme_id"}.issubset(dragons.columns):
        return _empty(DRAGON_COLS)
    df = dragons.copy()
    for col, default in (("dragon_type", ""), ("boards", 0.0), ("cycle_id", ""), ("cycle_start_date", "")):
        if col not in df.columns:
            df[col] = default
    df["date"] = df["date"].map(_date_text)
    df["code"] = df["code"].map(_norm_code)
    df["theme_id"] = df["theme_id"].map(_text)
    df["dragon_type"] = df["dragon_type"].map(_text)
    df["cycle_id"] = df["cycle_id"].map(_text)
    df["cycle_start_date"] = df["cycle_start_date"].map(_date_text)
    df["boards"] = pd.to_numeric(df["boards"], errors="coerce").fillna(0.0)
    df = df[df["date"].ne("") & df["code"].ne("") & df["theme_id"].ne("")]
    return df.drop_duplicates(["date", "theme_id", "dragon_type", "code"], keep="last")[
        DRAGON_COLS
    ].reset_index(drop=True)


def _tags(value) -> set[str]:
    text = _text(value)
    if not text:
        return set()
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError):
        return {part.strip() for part in text.replace("+", ",").split(",") if part.strip()}
    if isinstance(parsed, list):
        return {str(item).strip() for item in parsed if str(item).strip()}
    return set()


# ---------------------------------------------------------------------------
# 纯计算
# ---------------------------------------------------------------------------
def build_catchup_pool(
    features: pd.DataFrame | None,
    reasons: pd.DataFrame | None,
    membership: pd.DataFrame | None,
    roles: pd.DataFrame | None,
    strength: pd.DataFrame | None,
    dragons: pd.DataFrame | None,
    dt_codes: set[tuple[str, str]] | None = None,
    history: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """按断板节点生成补涨候选并按四维打分。"""
    feat = _normalize_features(features)
    mem = _normalize_membership(membership)
    dragon_df = _normalize_dragons(dragons)
    if feat.empty or mem.empty or dragon_df.empty:
        return _empty(CATCHUP_COLS)

    reason_df = _normalize_reasons(reasons)
    role_df = _normalize_roles(roles)
    strength_df = _normalize_strength(strength)
    dt_codes = dt_codes or set()

    dates = sorted({_date_text(value) for value in feat["date"].tolist()})
    position = {date: index for index, date in enumerate(dates)}

    reason_by_key = {
        (row["date"], row["code"]): row for row in reason_df.to_dict("records")
    }
    feat_by_date: dict[str, dict[str, dict]] = {}
    for date, group in feat.groupby("date", sort=False):
        feat_by_date[str(date)] = {str(row["code"]): row for row in group.to_dict("records")}

    strength_by_key = {
        (row["date"], row["theme_id"]): row for row in strength_df.to_dict("records")
    }
    role_metrics = {
        (row["date"], row["theme_id"], row["code"]): _parse_metrics(row.get("metrics_json"))
        for row in role_df.to_dict("records")
    }
    member_by_date: dict[str, dict[str, dict[str, dict]]] = {}
    for (date, theme_id), group in mem.groupby(["date", "theme_id"], sort=False):
        entry = member_by_date.setdefault(str(date), {})[str(theme_id)] = {}
        for row in group.to_dict("records"):
            entry[str(row["code"])] = row

    theme_names = {
        str(row["theme_id"]): _text(row.get("theme_name"))
        for row in strength_df.to_dict("records")
    }

    ret5_map = _ret5_map(feat, history)

    # 每个周期取板高最高的板块龙/总龙作为周期龙头
    leader_by_cycle: dict[tuple[str, str], dict] = {}
    for row in dragon_df.to_dict("records"):
        if _num(row["boards"]) <= 0:
            continue
        key = (str(row["theme_id"]), str(row["cycle_id"]))
        current = leader_by_cycle.get(key)
        if current is None or _num(row["boards"]) > _num(current["boards"]):
            leader_by_cycle[key] = row
        elif _num(row["boards"]) == _num(current["boards"]) and str(row["date"]) < str(current["date"]):
            leader_by_cycle[key] = row

    zt_by_theme_date: dict[tuple[str, str], float] = {}
    for row in strength_df.to_dict("records"):
        zt_by_theme_date[(str(row["date"]), str(row["theme_id"]))] = _num(row.get("zt_count"))

    rows: list[dict] = []
    for (theme_id, cycle_id), leader in sorted(leader_by_cycle.items()):
        leader_code = str(leader["code"])
        leader_boards = int(_num(leader["boards"]))
        if leader_boards < 3:
            continue
        cycle_dates = [
            date for date in dates
            if (date, theme_id) in strength_by_key
            and _text(strength_by_key[(date, theme_id)].get("cycle_id"))
        ]
        if not cycle_dates:
            cycle_dates = [date for date in dates if (date, theme_id) in strength_by_key]
        cycle_start = _date_text(leader.get("cycle_start_date")) or (
            cycle_id.split("@")[-1] if "@" in cycle_id else ""
        )
        if cycle_start:
            cycle_dates = [date for date in cycle_dates if date >= cycle_start]
        if not cycle_dates:
            continue

        # 断板节点：前一日龙头涨停、当日断板/未涨停
        node_date = ""
        for date in sorted(cycle_dates):
            index = position.get(date)
            if index is None or index == 0:
                continue
            previous = dates[index - 1]
            prev_feat = feat_by_date.get(previous, {}).get(leader_code)
            today_feat = feat_by_date.get(date, {}).get(leader_code)
            if prev_feat is None or today_feat is None:
                continue
            if bool(prev_feat.get("is_zt")) and (
                not bool(today_feat.get("is_zt")) or bool(today_feat.get("is_broken"))
            ):
                node_date = date
                break
        if not node_date:
            continue

        node_index = position[node_date]
        prev_date = dates[node_index - 1] if node_index > 0 else ""
        zt_node = zt_by_theme_date.get((node_date, theme_id), 0.0)
        zt_prev = zt_by_theme_date.get((prev_date, theme_id), 0.0)
        dt_count = sum(
            1 for code in member_by_date.get(node_date, {}).get(theme_id, {})
            if (node_date, code) in dt_codes
        )
        if (zt_prev > 0 and zt_node <= zt_prev * 0.5) or dt_count >= DT_SUPPRESS:
            continue

        window_dates = dates[max(0, node_index - 1): min(len(dates), node_index + 3)]
        leader_feat_node = feat_by_date.get(node_date, {}).get(leader_code, {})
        leader_tags = _tags(reason_by_key.get((node_date, leader_code), {}).get("reason_tags"))
        front_ret5_values = [
            ret5_map.get((date, leader_code), np.nan) for date in window_dates
        ]
        valid_leader_ret5 = [value for value in front_ret5_values if pd.notna(value)]
        leader_ret5 = max(valid_leader_ret5) if valid_leader_ret5 else np.nan
        if pd.isna(leader_ret5):
            continue
        target_boards = max(1, leader_boards - 2)
        node_records = [
            record for record in strength_by_key.values()
            if _date_text(record.get("date")) == node_date
        ]
        node_records.sort(key=lambda item: _num(item.get("zt_count")), reverse=True)
        support_by_theme: dict[str, float] = {}
        for index, record in enumerate(node_records, start=1):
            support_by_theme[str(record["theme_id"])] = (
                1.0 - (index - 1) / len(node_records) if node_records else 0.0
            )

        candidates: list[dict] = []
        for date in window_dates:
            member_map = member_by_date.get(date, {}).get(theme_id, {})
            for code, member in member_map.items():
                if code == leader_code:
                    continue
                record = feat_by_date.get(date, {}).get(code)
                if record is None:
                    continue
                boards = int(_num(record.get("boards")))
                if boards > 2:
                    continue
                if not bool(record.get("is_zt")) and _num(record.get("pct_chg")) <= 0:
                    continue
                ret5 = ret5_map.get((date, code), np.nan)
                if pd.isna(ret5):
                    continue
                gap = leader_ret5 - ret5
                if gap < MIN_LAG:
                    continue
                reason = reason_by_key.get((date, code), {})
                primary = _text(reason.get("primary_theme_id"))
                cand_tags = _tags(reason.get("reason_tags"))
                overlap = len(cand_tags & leader_tags) / max(1, len(leader_tags))
                confirmed = _truthy(member.get("confirmed"))
                if primary == theme_id:
                    authentic, authentic_reason = 100.0, "主因题材一致"
                elif overlap >= 0.5:
                    authentic, authentic_reason = 80.0, f"标签重合 {overlap:.0%}"
                elif confirmed:
                    authentic, authentic_reason = 70.0, "confirmed 概念成分"
                else:
                    authentic, authentic_reason = 30.0, "仅在扩散名单"
                metrics = role_metrics.get((date, theme_id, code), {})
                money = _num(metrics.get("money_score"), 50.0)
                low = 100.0 - max(0.0, ret5) * 200.0 - (boards - 1) * 10.0
                low = max(0.0, min(100.0, low))
                rs_5d = _num(strength_by_key.get((date, theme_id), {}).get("rs_5d"))
                support = support_by_theme.get(theme_id, 0.0) * 100.0
                if rs_5d > 0:
                    support = min(100.0, support + 10.0)
                score = (
                    WEIGHT_AUTHENTIC * authentic
                    + WEIGHT_MONEY * money
                    + WEIGHT_LOW * low
                    + WEIGHT_SUPPORT * support
                )
                offset = position[date] - node_index
                candidates.append(
                    {
                        "date": date,
                        "theme_id": theme_id,
                        "theme_name": theme_names.get(theme_id, theme_id),
                        "cycle_id": cycle_id,
                        "leader_code": leader_code,
                        "leader_name": _text(reason_by_key.get((node_date, leader_code), {}).get("name"))
                        or _text(leader_feat_node.get("name")),
                        "leader_boards": leader_boards,
                        "node_date": node_date,
                        "batch": f"D{offset:+d}",
                        "code": code,
                        "name": _text(record.get("name")),
                        "boards": boards,
                        "is_zt": bool(record.get("is_zt")),
                        "score": round(score, 2),
                        "authentic_score": round(authentic, 2),
                        "money_score": round(money, 2),
                        "low_position_score": round(low, 2),
                        "support_score": round(support, 2),
                        "target_boards": target_boards,
                        "evidence_json": json.dumps(
                            {
                                "node_date": node_date,
                                "batch": f"D{offset:+d}",
                                "leader_ret5": round(leader_ret5, 2),
                                "ret5": round(ret5, 2),
                                "lag": round(gap, 2),
                                "authentic_reason": authentic_reason,
                                "tag_overlap": round(overlap, 4),
                                "zt_node": zt_node,
                                "zt_prev": zt_prev,
                                "target_boards": target_boards,
                                "position_hint": 0.1 if boards <= 1 else 0.15,
                                "dt_count": dt_count,
                            },
                            ensure_ascii=False,
                        ),
                    }
                )
        candidates.sort(
            key=lambda item: (
                item["date"], -_num(item["is_zt"]), item["boards"], -item["score"], item["code"]
            )
        )
        per_day: dict[str, int] = {}
        for item in candidates:
            used = per_day.get(item["date"], 0)
            if used >= MAX_ROWS_PER_THEME_DAY:
                continue
            per_day[item["date"]] = used + 1
            rows.append(item)

    if not rows:
        return _empty(CATCHUP_COLS)
    out = pd.DataFrame(rows, columns=CATCHUP_COLS)
    out["is_zt"] = out["is_zt"].map(lambda value: bool(value))
    return out.sort_values(
        ["date", "theme_id", "score", "code"], ascending=[True, True, False, True], kind="stable"
    ).reset_index(drop=True)


# ---------------------------------------------------------------------------
# DB 入口
# ---------------------------------------------------------------------------
def _query(db, sql: str, params: tuple) -> pd.DataFrame:
    try:
        frame = db.query(sql, params)
        return pd.DataFrame() if frame is None else frame
    except Exception as exc:  # noqa: BLE001 - 缺表时返回空
        log.warning("读取补涨输入失败: %s", exc)
        return pd.DataFrame()


def _load_start(db, start_iso: str, warmup_days: int) -> str:
    if warmup_days <= 0:
        return start_iso
    for sql in (
        "SELECT DISTINCT date FROM trade_calendar WHERE date < ? ORDER BY date DESC LIMIT ?",
        "SELECT DISTINCT date FROM stock_daily_features WHERE date < ? ORDER BY date DESC LIMIT ?",
    ):
        try:
            frame = db.query(sql, (start_iso, warmup_days))
            if frame is not None and not frame.empty:
                return min(str(value)[:10] for value in frame["date"].tolist())
        except Exception as exc:  # noqa: BLE001
            log.warning("读取补涨 warmup 日期失败: %s", exc)
    return start_iso


def rebuild_catchup_pool(db, start: str, end: str, warmup_days: int = 10) -> dict[str, Any]:
    """读取 v2 表与断板节点，重建补涨池并幂等写入 ``theme_catchup_daily``。"""
    start_iso = to_date(start).isoformat()
    end_iso = to_date(end).isoformat()
    if start_iso > end_iso:
        start_iso, end_iso = end_iso, start_iso
    load_start = _load_start(db, start_iso, warmup_days)

    features = _query(
        db,
        "SELECT date, code, name, close, amount, pct_chg, boards, is_zt, is_broken, turnover "
        "FROM stock_daily_features WHERE date BETWEEN ? AND ?",
        (load_start, end_iso),
    )
    db.execute("DELETE FROM theme_catchup_daily WHERE date BETWEEN ? AND ?", (start_iso, end_iso))
    if features.empty:
        log.info("%s ~ %s 补涨池重建：特征表为空，跳过写入", start_iso, end_iso)
        return {"rows": 0, "dates": 0}

    reasons = _query(
        db,
        "SELECT date, code, name, reason_tags, primary_theme_id, primary_theme_name, "
        "seal_amount, float_market_cap FROM stock_limit_reason WHERE date BETWEEN ? AND ?",
        (load_start, end_iso),
    )
    membership = _query(
        db,
        "SELECT date, code, theme_id, theme_name, membership_type, confirmed "
        "FROM theme_membership_daily WHERE date BETWEEN ? AND ?",
        (load_start, end_iso),
    )
    roles = _query(
        db,
        "SELECT date, theme_id, code, name, role, role_rank, proxy, metrics_json, "
        "cycle_id, cycle_start_date, role_event "
        "FROM theme_role_daily WHERE date BETWEEN ? AND ?",
        (load_start, end_iso),
    )
    strength = _query(
        db,
        "SELECT date, theme_id, theme_name, leader_code, leader_boards, zt_count, max_board, "
        "persistence, leader_seal, leader_broken, rs_5d, confidence "
        "FROM theme_strength_daily WHERE date BETWEEN ? AND ?",
        (load_start, end_iso),
    )
    dragons = _query(
        db,
        "SELECT date, code, theme_id, dragon_type, boards, cycle_id, cycle_start_date "
        "FROM theme_dragon_daily WHERE date BETWEEN ? AND ?",
        (load_start, end_iso),
    )
    dt_frame = _query(
        db,
        "SELECT date, code FROM dt_pool WHERE date BETWEEN ? AND ?",
        (load_start, end_iso),
    )
    dt_codes = {
        (str(row["date"])[:10], str(row["code"]))
        for row in dt_frame.to_dict("records")
    } if not dt_frame.empty else set()

    pool_all = build_catchup_pool(
        features, reasons, membership, roles, strength, dragons, dt_codes
    )
    pool = _crop(pool_all, start_iso, end_iso)
    written = db.upsert("theme_catchup_daily", pool, CATCHUP_COLS) if not pool.empty else 0
    dates = int(pool["date"].nunique()) if not pool.empty else 0
    log.info("%s ~ %s 补涨池重建：%d 行，%d 个交易日", start_iso, end_iso, written, dates)
    return {"rows": written, "dates": dates}
