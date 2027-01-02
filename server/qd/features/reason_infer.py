"""历史涨停原因规则回填：概念共现推断、唯一主因回填与数据质检。

推算口径（避免事后视角）：
- 仅对 ``is_zt`` 为真的股票生成原因；
- 行业标签永远可用，作为兜底；
- 概念标签只取当日同概念涨停股数 >= 2 的标签，单票独有概念不作为主因证据；
- 主因交给 :func:`qd.features.theme_taxonomy.select_primary`，保证每只股票每日唯一。

本模块的纯函数不联网、不写库；DB 入口负责读取特征/成分并回写
``stock_limit_reason``，用于同花顺免费接口覆盖不到的历史区间。
"""

from __future__ import annotations

import json
from collections import Counter
from typing import Any

import pandas as pd

from qd.features.theme_taxonomy import load_taxonomy, select_primary, split_reason_tags
from qd.logging import get_logger
from qd.utils.calendar import now_cn

log = get_logger("features.reason_infer")

REASON_COLS = [
    "date", "code", "name", "reason_raw", "reason_tags",
    "primary_theme_id", "primary_theme_name", "source", "confidence",
    "seal_amount", "first_seal_time", "last_seal_time", "open_count",
    "boards", "boards_desc", "limit_type", "seal_success_rate",
    "float_market_cap", "turnover_rate", "fetched_at", "event_bonus",
]
FEATURE_COLS = ["date", "code", "name", "is_zt", "industry", "theme", "boards"]
MIN_COOCCUR = 2
LOW_RATIO_WARN = 0.60
EVENT_CLUSTER_MIN = 3
EVENT_BONUS_BY_STAGE = {"启动": 5, "发酵": 8, "高潮": 10}
EVENT_BONUS_CAP = 10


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


def _concept_labels(tax, values) -> list[str]:
    """把原始标签映射为可参与计数的主板题材名，剔除风格与 L3 催化词。"""
    out: list[str] = []
    seen: set[str] = set()
    for value in values:
        if value is None:
            continue
        item = tax.resolve(value)
        name = _text(item.get("theme_name"))
        if not name or item.get("is_style") or item.get("level") == "L3":
            continue
        marker = name.casefold()
        if marker in seen:
            continue
        seen.add(marker)
        out.append(name)
    return out


def _membership_labels(membership: pd.DataFrame | None, tax) -> dict[str, dict[str, str]]:
    """``code -> 概念标签``；同一股票的重复标签与别名归并。"""
    out: dict[str, dict[str, str]] = {}
    if membership is None or membership.empty or "code" not in membership.columns:
        return out
    names = (
        membership["theme_name"]
        if "theme_name" in membership.columns
        else pd.Series("", index=membership.index)
    )
    dates = membership.get("as_of", pd.Series("", index=membership.index))
    for code, name, as_of in zip(membership["code"], names, dates):
        code_text = _norm_code(code)
        if not code_text:
            continue
        bucket = out.setdefault(code_text, {})
        for label in _concept_labels(tax, [name]):
            day = _date_text(as_of)
            bucket[label] = min(day, bucket.get(label, day))
    return out


def _empty_reasons() -> pd.DataFrame:
    return pd.DataFrame(columns=REASON_COLS)


def event_bonus_series(
    reasons: pd.DataFrame,
    tax,
    stages: dict[str, str] | None = None,
) -> pd.Series:
    """逐行事件催化加分（0 / 5 / 8 / 10）。

    口径：
    - 事件标签为孤狼（当日同事件题材不足 3 家）时 0 加分；
    - 事件题材成簇后，按当日市场阶段加分：启动 +5、发酵 +8、高潮 +10，封顶 10；
    - 只用 T 日及之前的信息，不引入“次日溢价/晋级”等未来数据。
    """
    if reasons is None or reasons.empty or not {"date", "code"}.issubset(reasons.columns):
        return pd.Series(dtype="int64")

    stages = stages or {}
    tags_column = (
        reasons["reason_tags"] if "reason_tags" in reasons.columns else pd.Series("", index=reasons.index)
    )
    row_events: list[list[str]] = []
    clusters: dict[str, dict[str, set[str]]] = {}
    for date, code, tags in zip(reasons["date"], reasons["code"], tags_column):
        day = _date_text(date)
        code_text = _norm_code(code)
        names: list[str] = []
        for raw in split_reason_tags(tags):
            item = tax.resolve(raw)
            name = _text(item.get("theme_name"))
            if not name or not item.get("is_event") or name in names:
                continue
            names.append(name)
        row_events.append(names)
        if not day:
            continue
        bucket = clusters.setdefault(day, {})
        for name in names:
            bucket.setdefault(name, set()).add(code_text)

    bonus: list[int] = []
    for date, names in zip(reasons["date"], row_events):
        day = _date_text(date)
        stage_bonus = EVENT_BONUS_BY_STAGE.get(_text(stages.get(day)), 0)
        day_clusters = clusters.get(day, {})
        pairs = [
            (len(day_clusters.get(name, ())), name)
            for name in names
            if len(day_clusters.get(name, ())) >= EVENT_CLUSTER_MIN
        ]
        bonus.append(min(EVENT_BONUS_CAP, stage_bonus) if pairs else 0)
    return pd.Series(bonus, index=reasons.index, dtype="int64")


def _market_stage_map(db, start: str, end: str) -> dict[str, str]:
    """读取区间内每日市场阶段，用于事件催化加分；缺表时返回空映射。"""
    try:
        frame = db.query(
            "SELECT date, stage FROM market_daily WHERE date BETWEEN ? AND ?", (start, end)
        )
    except Exception as exc:  # noqa: BLE001 - 缺表/旧库时事件不加分
        log.warning("读取市场阶段失败（事件加分降级为 0）: %s", exc)
        return {}
    if frame is None or frame.empty:
        return {}
    return {
        _date_text(row["date"]): _text(row.get("stage"))
        for _, row in frame.iterrows()
    }


# ---------------------------------------------------------------------------
# 纯函数：规则推断
# ---------------------------------------------------------------------------
def infer_reason_rows(
    features: pd.DataFrame,
    membership: pd.DataFrame,
    tax,
    start: str | None = None,
    end: str | None = None,
) -> pd.DataFrame:
    """按「行业 + 当日共现概念」推断涨停原因，输出与 ``stock_limit_reason`` 对齐。

    对每个交易日先统计概念在当日涨停股中的出现次数；某只股票的候选标签
    只包含行业名与出现次数 >= 2 的概念标签，单票独有概念不进入候选，
    避免用事后才补全的概念成分给历史涨停强行归因。
    """
    if features is None or features.empty or not {"date", "code", "is_zt"}.issubset(features.columns):
        return _empty_reasons()

    frame = features.copy()
    frame["date"] = frame["date"].map(_date_text)
    frame["code"] = frame["code"].map(_norm_code)
    frame = frame[frame["date"].ne("") & frame["code"].ne("")]
    if start:
        frame = frame[frame["date"] >= _date_text(start)]
    if end:
        frame = frame[frame["date"] <= _date_text(end)]

    zt = frame[frame["is_zt"].map(_truthy)].copy()
    if zt.empty:
        return _empty_reasons()
    zt = zt.drop_duplicates(["date", "code"], keep="last")

    zt["_name"] = (
        zt["name"].map(_text) if "name" in zt.columns else pd.Series("", index=zt.index)
    )
    zt["_industry"] = (
        zt["industry"].map(_text) if "industry" in zt.columns else pd.Series("", index=zt.index)
    )
    zt["_theme"] = (
        zt["theme"].map(_text) if "theme" in zt.columns else pd.Series("", index=zt.index)
    )
    zt["_boards"] = (
        pd.to_numeric(zt["boards"], errors="coerce").fillna(1).astype(int)
        if "boards" in zt.columns
        else pd.Series(1, index=zt.index)
    )

    mem_labels = _membership_labels(membership, tax)
    row_concepts: dict[tuple[str, str], list[str]] = {}
    for date, code, theme in zip(zt["date"], zt["code"], zt["_theme"]):
        labels = [name for name, since in mem_labels.get(code, {}).items() if since <= date]
        for label in _concept_labels(tax, [theme]):
            if label not in labels:
                labels.append(label)
        row_concepts[(date, code)] = labels

    counts: dict[str, Counter] = {}
    for (date, _code), labels in row_concepts.items():
        bucket = counts.setdefault(date, Counter())
        for label in labels:
            bucket[label] += 1

    tags_by_row: dict[tuple[str, str], list[str]] = {}
    for date, code, industry in zip(zt["date"], zt["code"], zt["_industry"]):
        industry_labels = _concept_labels(tax, [industry])
        industry_key = industry_labels[0].casefold() if industry_labels else industry.casefold()
        tags: list[str] = []
        seen: set[str] = set()
        if industry:
            tags.append(industry)
            seen.add(industry.casefold())
        day_counts = counts.get(date, Counter())
        qualified = sorted(
            ((label, day_counts.get(label, 0)) for label in row_concepts.get((date, code), [])),
            key=lambda pair: (-pair[1], pair[0]),
        )
        for label, count in qualified:
            if count < MIN_COOCCUR:
                continue
            if industry_key and label.casefold() == industry_key:
                continue
            if label.casefold() in seen:
                continue
            seen.add(label.casefold())
            tags.append(label)
        tags_by_row[(date, code)] = tags

    reasons = pd.DataFrame(
        {
            "date": zt["date"].tolist(),
            "code": zt["code"].tolist(),
            "name": zt["_name"].tolist(),
            "industry": zt["_industry"].tolist(),
            "reason_raw": ["+".join(tags_by_row[(d, c)]) for d, c in zip(zt["date"], zt["code"])],
            "reason_tags": [
                json.dumps(tags_by_row[(d, c)], ensure_ascii=False)
                for d, c in zip(zt["date"], zt["code"])
            ],
            "boards": zt["_boards"].tolist(),
        }
    )

    primary = select_primary(reasons[["date", "code", "reason_tags", "industry"]], tax)
    out = reasons.merge(
        primary[["date", "code", "primary_theme_id", "primary_theme_name"]],
        on=["date", "code"],
        how="left",
    )
    out["primary_theme_id"] = out["primary_theme_id"].fillna("").astype(str)
    out["primary_theme_name"] = out["primary_theme_name"].fillna("").astype(str)
    out["source"] = "inferred"
    out["confidence"] = "low"
    out["seal_amount"] = 0.0
    out["first_seal_time"] = ""
    out["last_seal_time"] = ""
    out["open_count"] = 0
    out["boards_desc"] = ""
    out["limit_type"] = ""
    out["seal_success_rate"] = 0.0
    out["float_market_cap"] = 0.0
    out["turnover_rate"] = 0.0
    out["fetched_at"] = now_cn().strftime("%Y-%m-%d %H:%M:%S")
    out["event_bonus"] = 0
    return (
        out.reindex(columns=REASON_COLS)
        .sort_values(["date", "code"], kind="stable")
        .reset_index(drop=True)
    )


# ---------------------------------------------------------------------------
# 数据库：主因回填与历史回填
# ---------------------------------------------------------------------------
def _industries(db, start: str, end: str) -> pd.DataFrame:
    try:
        frame = db.query(
            "SELECT date, code, industry FROM stock_daily_features WHERE date BETWEEN ? AND ?",
            (start, end),
        )
    except Exception as exc:  # noqa: BLE001 - 特征表缺失时仍可按原因标签选主因
        log.warning("读取个股行业失败（主因回填降级为无行业兜底）: %s", exc)
        return pd.DataFrame(columns=["date", "code", "industry"])
    if frame is None or frame.empty:
        return pd.DataFrame(columns=["date", "code", "industry"])
    frame["date"] = frame["date"].map(_date_text)
    frame["code"] = frame["code"].map(_norm_code)
    frame["industry"] = frame["industry"].map(_text)
    return frame.drop_duplicates(["date", "code"], keep="last")


def apply_primary_themes(db, start: str, end: str) -> int:
    """按日期为 ``stock_limit_reason`` 回填唯一主因，保留原有全部列并覆盖。

    返回写入（更新）行数；区间内没有记录时返回 0。
    """
    start_s = _date_text(start) or "0001-01-01"
    end_s = _date_text(end) or "9999-12-31"
    if start_s > end_s:
        start_s, end_s = end_s, start_s

    reasons = db.query(
        "SELECT * FROM stock_limit_reason WHERE date BETWEEN ? AND ?", (start_s, end_s)
    )
    if reasons is None or reasons.empty:
        return 0

    reasons["date"] = reasons["date"].map(_date_text)
    reasons["code"] = reasons["code"].map(_norm_code)
    industries = _industries(db, start_s, end_s)
    if not industries.empty:
        reasons = reasons.merge(industries, on=["date", "code"], how="left")
        reasons["industry"] = reasons["industry"].fillna("").map(_text)
    else:
        reasons["industry"] = ""
    reasons = reasons.drop(columns=["primary_theme_id", "primary_theme_name"], errors="ignore")

    tax = load_taxonomy()
    pieces: list[pd.DataFrame] = []
    for _day, group in reasons.groupby("date", sort=False):
        primary = select_primary(group[["date", "code", "reason_tags", "industry"]], tax)
        pieces.append(
            group.merge(
                primary[["date", "code", "primary_theme_id", "primary_theme_name"]],
                on=["date", "code"],
                how="left",
            )
        )

    out = pd.concat(pieces, ignore_index=True)
    out["primary_theme_id"] = out["primary_theme_id"].fillna("").astype(str)
    out["primary_theme_name"] = out["primary_theme_name"].fillna("").astype(str)
    out["event_bonus"] = event_bonus_series(out, tax, _market_stage_map(db, start_s, end_s))
    out["event_bonus"] = pd.to_numeric(out["event_bonus"], errors="coerce").fillna(0).astype(int)
    return db.upsert("stock_limit_reason", out[REASON_COLS], REASON_COLS)


def _date_set(db, sql: str, params: tuple) -> set[str]:
    try:
        frame = db.query(sql, params)
    except Exception as exc:  # noqa: BLE001 - 空库/旧库时视为无记录
        log.warning("读取日期集合失败: %s", exc)
        return set()
    if frame is None or frame.empty:
        return set()
    return {_date_text(value) for value in frame.iloc[:, 0].tolist() if _date_text(value)}


def backfill_reasons(
    db,
    cfg: dict[str, Any] | None,
    start: str | None,
    end: str | None,
    force: bool = False,
) -> dict:
    """只回填没有 exact 行的日期；重复执行幂等，不覆盖同花顺原始原因。

    - ``exact`` 日期永远跳过，``force`` 也不能用推断结果覆盖真实原因；
    - 未强制时，已有 inferred 行的日期也跳过，避免重复计算；
    - 写库前统计低置信度占比，超过 60% 仅告警，不中断。
    """
    result: dict[str, Any] = {"dates": [], "written": 0, "missing_reason": 0, "errors": []}
    start_s = _date_text(start) or "0001-01-01"
    end_s = _date_text(end) or "9999-12-31"
    if start_s > end_s:
        start_s, end_s = end_s, start_s

    exact_dates = _date_set(
        db,
        "SELECT DISTINCT date FROM stock_limit_reason "
        "WHERE confidence = 'exact' AND date BETWEEN ? AND ?",
        (start_s, end_s),
    )
    existing_dates = _date_set(
        db,
        "SELECT DISTINCT date FROM stock_limit_reason WHERE date BETWEEN ? AND ?",
        (start_s, end_s),
    )

    try:
        features = db.query(
            "SELECT date, code, name, is_zt, industry, theme, boards "
            "FROM stock_daily_features WHERE date BETWEEN ? AND ? AND is_zt = TRUE",
            (start_s, end_s),
        )
        membership = db.query(
            "SELECT code, theme_code, theme_name, source, is_primary, as_of FROM active_theme_membership"
        )
    except Exception as exc:  # noqa: BLE001 - 记录错误而不是让命令整体失败
        log.warning("读取特征/概念成分失败: %s", exc)
        result["errors"].append({"date": "*", "error": str(exc)})
        return result

    if features is None or features.empty:
        return result

    features = features.copy()
    features["date"] = features["date"].map(_date_text)
    candidate_dates = sorted(set(features["date"].tolist()))
    targets = [
        day
        for day in candidate_dates
        if day not in exact_dates and (force or day not in existing_dates)
    ]
    if not targets:
        return result

    selected = features[features["date"].isin(targets)]
    tax = load_taxonomy()
    out = infer_reason_rows(selected, membership, tax, start_s, end_s)
    if out.empty:
        return result
    out["event_bonus"] = event_bonus_series(out, tax, _market_stage_map(db, start_s, end_s))
    out["event_bonus"] = pd.to_numeric(out["event_bonus"], errors="coerce").fillna(0).astype(int)

    total = len(out)
    low = int(out["confidence"].astype(str).str.lower().eq("low").sum())
    ratio = low / total if total else 0.0
    if ratio > LOW_RATIO_WARN:
        log.warning(
            "涨停原因回填低置信度占比 %.1f%%（%d/%d），区间 %s ~ %s；继续写库",
            ratio * 100, low, total, start_s, end_s,
        )

    for day, group in out.groupby("date", sort=True):
        try:
            # 小范围删除推断行，绝不触碰同一天的 exact 行
            db.execute(
                "DELETE FROM stock_limit_reason WHERE date = ? AND source = 'inferred'",
                (day,),
            )
            result["written"] += db.upsert("stock_limit_reason", group, REASON_COLS)
            result["missing_reason"] += int(
                group["reason_raw"].fillna("").astype(str).str.strip().eq("").sum()
            )
            result["dates"].append(day)
        except Exception as exc:  # noqa: BLE001 - 单日失败继续其它日期
            log.warning("%s 涨停原因回填失败: %s", day, exc)
            result["errors"].append({"date": day, "error": str(exc)})

    return result
