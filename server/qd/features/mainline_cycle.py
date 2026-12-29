"""父题材主升周期识别。

口径：
- 以「最近的非伞形父题材」为主升组聚合 L2 子题材，避免按子题材逐日切碎排名，
  也避免伞形父题材（科技/高端制造/消费/新能源）因覆盖过宽而长期霸榜；
- 主升组当日指标为子题材涨停合计、最高板、最大持续性与强势子题材数；
- 主升分由「当日强度 + 窗口强度」混合：当日最高板 30%、当日涨停合计 30%、
  10 日最高板 15%、10 日涨停合计 15%、持续性 10%，每个交易日横截面归一化到 0–100；
- 排名前先做广度过滤：当日涨停不足且 3 日涨停不足的主升组不参与排名；
- 锁定后持续有效，连续弱势 ``end_days`` 日结束，另一主升组连续 ``switch_days``
  日超过当前 ``switch_ratio`` 倍时切换；
- 所有计算只使用 ``date<=T`` 的数据，同一输入重复运行结果稳定。

纯函数为主：``load_theme_taxonomy`` 读库/配置，其余函数只做计算，回测与实盘共用。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

from qd.config import CONFIG_DIR
from qd.features.theme_taxonomy import theme_id_for

THEME_PARENT_PATH = CONFIG_DIR / "theme_parent.yaml"

TAXONOMY_COLS = ["theme_id", "theme_name", "level", "parent_id", "parent_name"]
PARENT_DAILY_COLS = [
    "date", "parent", "zt_sum", "max_board", "max_persistence",
    "strong_subs", "sub_count", "subthemes_json",
]
RANKED_COLS = [
    "date", "parent", "zt_sum", "max_board", "max_persistence",
    "strong_subs", "sub_count", "subthemes_json",
    "zt10", "max_board10", "strong_days10", "persistence10", "zt3",
    "height_score", "breadth_score", "window_height_score",
    "window_breadth_score", "persistence_score",
    "breadth_ok", "score", "rank", "evidence_json",
]
CYCLE_COLS = [
    "date", "primary_parent", "locked_parents", "primary_score",
    "secondary_parent", "secondary_score", "status", "evidence_json",
]
CYCLE_OUTPUT_COLS = CYCLE_COLS + ["eligible_themes_json", "theme_parent_json"]

DEFAULT_UMBRELLA_PARENTS = ["科技", "高端制造", "消费", "新能源"]
DEFAULT_WEIGHTS = {
    "day_height": 0.30,
    "day_breadth": 0.30,
    "window_height": 0.15,
    "window_breadth": 0.15,
    "persistence": 0.10,
}
DEFAULTS: dict[str, Any] = {
    "window_days": 10,
    "weights": DEFAULT_WEIGHTS,
    "umbrella_parents": DEFAULT_UMBRELLA_PARENTS,
    "min_breadth_zt": 3,
    "min_breadth_zt3": 8,
    "second_ratio": 0.85,
    "min_score": 40.0,
    "end_days": 5,
    "switch_days": 3,
    "switch_ratio": 1.20,
    "subtheme_top_k": 2,
}

STATUS_LOCK = "锁定"
STATUS_HOLD = "持续"
STATUS_SWITCH = "切换"
STATUS_END = "结束"
STATUS_EMPTY = "空仓"

_EXCLUDED_LEVELS = ("L1", "STYLE", "INDUSTRY")


# ---------------------------------------------------------------------------
# 基础清洗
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
    return _text(value)[:10]


def _json_value(value):
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(value, bool):
        return bool(value)
    if isinstance(value, (int,)):
        return int(value)
    if isinstance(value, float):
        return round(float(value), 4)
    return value


def _empty(cols: list[str]) -> pd.DataFrame:
    return pd.DataFrame(columns=cols)


def _options(cfg: dict[str, Any] | None) -> dict[str, Any]:
    """合并 ``config strategies.mainline_cycle`` 与内置默认值。"""
    section = ((cfg or {}).get("strategies") or {}).get("mainline_cycle") or {}
    if not isinstance(section, dict):
        section = {}

    def _as_int(key: str) -> int:
        try:
            return max(1, int(float(section.get(key, DEFAULTS[key]))))
        except (TypeError, ValueError):
            return int(DEFAULTS[key])

    def _as_float(key: str) -> float:
        try:
            return float(section.get(key, DEFAULTS[key]))
        except (TypeError, ValueError):
            return float(DEFAULTS[key])

    weights = dict(DEFAULT_WEIGHTS)
    incoming = section.get("weights")
    if isinstance(incoming, dict):
        for key in DEFAULT_WEIGHTS:
            if key in incoming:
                try:
                    weights[key] = float(incoming[key])
                except (TypeError, ValueError):
                    pass
    umbrella = section.get("umbrella_parents", DEFAULT_UMBRELLA_PARENTS)
    if isinstance(umbrella, str):
        umbrella = [umbrella]
    if not isinstance(umbrella, (list, tuple)):
        umbrella = DEFAULT_UMBRELLA_PARENTS
    umbrella_parents = [_text(item) for item in umbrella if _text(item)]
    return {
        "window_days": _as_int("window_days"),
        "weights": weights,
        "umbrella_parents": umbrella_parents,
        "min_breadth_zt": _as_int("min_breadth_zt"),
        "min_breadth_zt3": _as_int("min_breadth_zt3"),
        "second_ratio": _as_float("second_ratio"),
        "min_score": _as_float("min_score"),
        "end_days": _as_int("end_days"),
        "switch_days": _as_int("switch_days"),
        "switch_ratio": _as_float("switch_ratio"),
        "subtheme_top_k": _as_int("subtheme_top_k"),
    }


# ---------------------------------------------------------------------------
# 题材分类表
# ---------------------------------------------------------------------------
def _taxonomy_rows_from_db(db) -> list[dict[str, str]]:
    if db is None:
        return []
    try:
        frame = db.query("SELECT theme_id, theme_name, level, parent_id FROM theme_taxonomy")
    except Exception:  # noqa: BLE001 - 表未建时退回配置兜底
        return []
    if frame is None or frame.empty:
        return []
    rows: list[dict[str, str]] = []
    for record in frame.to_dict("records"):
        name = _text(record.get("theme_name"))
        theme_id = _text(record.get("theme_id"))
        if not name and not theme_id:
            continue
        rows.append(
            {
                "theme_id": theme_id or theme_id_for(name),
                "theme_name": name,
                "level": _text(record.get("level")).upper(),
                "parent_id": _text(record.get("parent_id")),
            }
        )
    return rows


def _taxonomy_rows_from_yaml() -> list[dict[str, str]]:
    """``server/config/theme_parent.yaml`` 的 ``parents`` 兜底：自身与父级都建行。"""
    try:
        data = yaml.safe_load(THEME_PARENT_PATH.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        data = {}
    parents = data.get("parents") if isinstance(data, dict) else {}
    if not isinstance(parents, dict):
        return []

    links: dict[str, str] = {}
    for child, parent in parents.items():
        child_text, parent_text = _text(child), _text(parent)
        if child_text and parent_text:
            links[child_text] = parent_text

    rows: list[dict[str, str]] = []
    for name in sorted(set(links) | set(links.values())):
        parent = links.get(name, "")
        rows.append(
            {
                "theme_id": theme_id_for(name),
                "theme_name": name,
                # 有上级的按 L2 处理，纯父级按 L1 处理；根父题材由 parent_id 链解析
                "level": "L2" if parent else "L1",
                "parent_id": theme_id_for(parent) if parent else "",
            }
        )
    return rows


def _group_parent_maps(
    frame: pd.DataFrame,
    umbrella_parents: list[str] | None = None,
) -> tuple[dict[str, str], dict[str, str]]:
    """返回 ``theme_id/theme_name -> 主升组``。

    主升组取「沿 ``parent_id`` 向上第一个不在伞形父题材集合中的父题材」；
    若一路都是伞形父题材，则用该 L2 自身作为主升组。
    """
    if frame is None or frame.empty:
        return {}, {}
    umbrella = {_text(name) for name in (umbrella_parents or []) if _text(name)}
    by_id: dict[str, dict[str, str]] = {}
    by_name: dict[str, dict[str, str]] = {}
    for record in frame.to_dict("records"):
        theme_id = _text(record.get("theme_id"))
        name = _text(record.get("theme_name"))
        item = {
            "theme_id": theme_id,
            "theme_name": name,
            "parent_id": _text(record.get("parent_id")),
        }
        if theme_id:
            by_id[theme_id] = item
        if name:
            by_name[name] = item

    def group_of(theme_id: str) -> str:
        record = by_id.get(theme_id)
        if record is None:
            return ""
        seen = {theme_id}
        parent_id = record["parent_id"]
        while parent_id and parent_id not in seen:
            seen.add(parent_id)
            parent = by_id.get(parent_id)
            if parent is None:
                break
            parent_name = parent["theme_name"]
            if parent_name and parent_name not in umbrella:
                return parent_name
            parent_id = parent["parent_id"]
        return record["theme_name"]

    group_by_id = {theme_id: group_of(theme_id) for theme_id in by_id}
    group_by_name = {
        name: group_by_id.get(item["theme_id"], "") or name for name, item in by_name.items()
    }
    return group_by_id, group_by_name


def load_theme_taxonomy(db, cfg: dict[str, Any] | None = None) -> pd.DataFrame:
    """读取题材父子关系：优先 ``theme_taxonomy`` 表，空表/缺表时用配置兜底。

    返回 ``theme_id/theme_name/level/parent_id/parent_name``，其中 ``parent_name``
    是沿 ``parent_id`` 链找到的「最近的非伞形父题材」（主升组）；一路都是伞形
    父题材时保持题材自身。
    """
    umbrella_parents = _options(cfg)["umbrella_parents"]
    rows = _taxonomy_rows_from_db(db)
    if not rows:
        rows = _taxonomy_rows_from_yaml()
    frame = pd.DataFrame(rows, columns=["theme_id", "theme_name", "level", "parent_id"])
    if frame.empty:
        return _empty(TAXONOMY_COLS)
    group_by_id, group_by_name = _group_parent_maps(frame, umbrella_parents)
    frame["parent_name"] = [
        group_by_id.get(_text(theme_id)) or group_by_name.get(_text(name)) or _text(name)
        for theme_id, name in zip(frame["theme_id"], frame["theme_name"])
    ]
    return frame[TAXONOMY_COLS].reset_index(drop=True)


# ---------------------------------------------------------------------------
# L2 强度标准化
# ---------------------------------------------------------------------------
def _normalize_strength(strength: pd.DataFrame | None) -> pd.DataFrame:
    if strength is None or strength.empty or "date" not in strength.columns:
        return _empty(["date", "theme_id", "theme_name", "theme_level", "zt_count",
                       "max_board", "persistence"])
    df = strength.copy()
    for col, default in (
        ("theme_id", ""), ("theme_name", ""), ("theme_level", ""),
        ("zt_count", 0.0), ("max_board", 0.0), ("persistence", 0.0),
    ):
        if col not in df.columns:
            df[col] = default
    df["date"] = df["date"].map(_date_text)
    df["theme_id"] = df["theme_id"].map(_text)
    df["theme_name"] = df["theme_name"].map(_text)
    df["theme_level"] = df["theme_level"].map(lambda value: _text(value).upper())
    for col in ("zt_count", "max_board", "persistence"):
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0.0)
    df = df[df["date"].ne("") & (df["theme_id"].ne("") | df["theme_name"].ne(""))]
    # L1 只作为大方向背景；风格/行业口径不参与父题材聚合
    df = df[~df["theme_level"].isin(_EXCLUDED_LEVELS)]
    df = df[~df["theme_id"].str.upper().str.startswith("IND_")]
    return df.drop_duplicates(["date", "theme_id", "theme_name"], keep="last").reset_index(drop=True)


def _attach_parent(
    strength: pd.DataFrame,
    taxonomy: pd.DataFrame | None,
    cfg: dict[str, Any] | None = None,
) -> pd.DataFrame:
    """给每个 L2 行补主升组；分类表缺失时题材自身独立成主升组。"""
    if strength.empty:
        return strength.assign(parent=pd.Series(dtype="object"))
    frame = taxonomy if taxonomy is not None else _empty(TAXONOMY_COLS)
    umbrella_parents = _options(cfg)["umbrella_parents"]
    group_by_id, group_by_name = _group_parent_maps(frame, umbrella_parents)
    parents: list[str] = []
    for theme_id, name in zip(strength["theme_id"], strength["theme_name"]):
        parent = group_by_id.get(_text(theme_id)) or group_by_name.get(_text(name)) or _text(name)
        parents.append(parent)
    out = strength.copy()
    out["parent"] = parents
    return out[out["parent"].ne("")].reset_index(drop=True)


# ---------------------------------------------------------------------------
# 父题材日聚合
# ---------------------------------------------------------------------------
def build_parent_daily(
    strength: pd.DataFrame,
    taxonomy: pd.DataFrame | None,
    cfg: dict[str, Any] | None = None,
) -> pd.DataFrame:
    """把 L2 子题材按日聚合到主升组（最近的非伞形父题材）。

    只用 ``theme_level != 'L1'`` 的 L2 行（``theme_level`` 为空按 L2 处理）；
    主升组指标含涨停合计、最高板、最大持续性、强势子题材数与子题材明细。
    """
    sub = _normalize_strength(strength)
    if sub.empty:
        return _empty(PARENT_DAILY_COLS)
    sub = _attach_parent(sub, taxonomy, cfg)
    if sub.empty:
        return _empty(PARENT_DAILY_COLS)

    rows: list[dict[str, Any]] = []
    for (date, parent), group in sub.groupby(["date", "parent"], sort=True):
        zt = pd.to_numeric(group["zt_count"], errors="coerce").fillna(0.0)
        boards = pd.to_numeric(group["max_board"], errors="coerce").fillna(0.0)
        persistence = pd.to_numeric(group["persistence"], errors="coerce").fillna(0.0)
        strong_subs = int(((zt >= 5) | (boards >= 3)).sum())

        hot = group[zt > 0].copy()
        hot["_zt"] = zt[zt > 0]
        hot["_board"] = boards[zt > 0]
        hot = hot.sort_values(
            ["_zt", "_board", "theme_name"], ascending=[False, False, True], kind="stable"
        )
        subthemes = [
            {
                "theme_name": _text(record.get("theme_name")),
                "theme_id": _text(record.get("theme_id")),
                "zt_count": int(record.get("_zt") or 0),
                "max_board": int(record.get("_board") or 0),
            }
            for record in hot.to_dict("records")
        ]
        rows.append(
            {
                "date": date,
                "parent": parent,
                "zt_sum": int(zt.sum()),
                "max_board": int(boards.max()),
                "max_persistence": int(persistence.max()),
                "strong_subs": strong_subs,
                "sub_count": int(len(group)),
                "subthemes_json": json.dumps(subthemes, ensure_ascii=False),
            }
        )
    return pd.DataFrame(rows, columns=PARENT_DAILY_COLS).sort_values(
        ["date", "parent"], kind="stable"
    ).reset_index(drop=True)


# ---------------------------------------------------------------------------
# 主升分
# ---------------------------------------------------------------------------
def _normalize_xsec(
    values: pd.Series,
    dates: pd.Series,
    mask: pd.Series | None = None,
) -> pd.Series:
    """按交易日横截面压缩到 0–100；全相同且为 0 时给 0，其余相同给 50。

    ``mask`` 为 False 的行不参与归一化，直接给 0（用于广度过滤）。
    """
    numeric = pd.to_numeric(values, errors="coerce").fillna(0.0)
    out = pd.Series(0.0, index=numeric.index, dtype="float64")
    allowed = mask if mask is not None else pd.Series(True, index=numeric.index)
    frame = pd.DataFrame({"v": numeric, "d": dates, "m": allowed.astype(bool)})
    for _, group in frame.groupby("d", sort=False):
        index = group.index[group["m"]]
        if len(index) == 0:
            continue
        values_in = numeric.loc[index]
        low, high = float(values_in.min()), float(values_in.max())
        if high <= low:
            out.loc[index] = 0.0 if high <= 0 else 50.0
            continue
        out.loc[index] = (values_in - low) / (high - low) * 100.0
    return out


def rank_parents(
    parent_daily: pd.DataFrame,
    cfg: dict[str, Any] | None = None,
) -> pd.DataFrame:
    """计算主升组当日/窗口强度、广度过滤、主升分与当日排名。"""
    opts = _options(cfg)
    window = int(opts["window_days"])
    min_breadth_zt = float(opts["min_breadth_zt"])
    min_breadth_zt3 = float(opts["min_breadth_zt3"])
    if parent_daily is None or parent_daily.empty:
        return _empty(RANKED_COLS)

    df = parent_daily.copy()
    for col, default in (
        ("zt_sum", 0.0), ("max_board", 0.0), ("max_persistence", 0.0),
        ("strong_subs", 0.0), ("sub_count", 0.0), ("subthemes_json", "[]"),
    ):
        if col not in df.columns:
            df[col] = default
    df["date"] = df["date"].map(_date_text)
    for col in ("zt_sum", "max_board", "max_persistence", "strong_subs", "sub_count"):
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0.0)
    df = df[df["date"].ne("")].sort_values(["parent", "date"], kind="stable").reset_index(drop=True)
    if df.empty:
        return _empty(RANKED_COLS)

    strong_day = (df["zt_sum"] >= 5) | (df["max_board"] >= 3)
    df["_strong_day"] = strong_day.astype(float)
    grouped = df.groupby("parent", sort=False)
    df["zt10"] = grouped["zt_sum"].transform(lambda s: s.rolling(window, min_periods=1).sum())
    df["max_board10"] = grouped["max_board"].transform(
        lambda s: s.rolling(window, min_periods=1).max()
    )
    df["strong_days10"] = grouped["_strong_day"].transform(
        lambda s: s.rolling(window, min_periods=1).sum()
    )
    df["persistence10"] = grouped["max_persistence"].transform(
        lambda s: s.rolling(window, min_periods=1).max()
    )
    df["zt3"] = grouped["zt_sum"].transform(lambda s: s.rolling(3, min_periods=1).sum())

    # 广度过滤：当日涨停不足且 3 日涨停不足的主升组不参与当日排名
    df["breadth_ok"] = ~(
        (df["zt_sum"] < min_breadth_zt) & (df["zt3"] < min_breadth_zt3)
    )

    df["height_score"] = _normalize_xsec(df["max_board"], df["date"], df["breadth_ok"])
    df["breadth_score"] = _normalize_xsec(df["zt_sum"], df["date"], df["breadth_ok"])
    df["window_height_score"] = _normalize_xsec(
        df["max_board10"], df["date"], df["breadth_ok"]
    )
    df["window_breadth_score"] = _normalize_xsec(df["zt10"], df["date"], df["breadth_ok"])
    df["persistence_score"] = _normalize_xsec(
        df["persistence10"], df["date"], df["breadth_ok"]
    )

    weights = opts["weights"]
    df["score"] = (
        weights["day_height"] * df["height_score"]
        + weights["day_breadth"] * df["breadth_score"]
        + weights["window_height"] * df["window_height_score"]
        + weights["window_breadth"] * df["window_breadth_score"]
        + weights["persistence"] * df["persistence_score"]
    ).round(2)
    df.loc[~df["breadth_ok"], "score"] = 0.0
    ranks = (
        df[df["breadth_ok"]]
        .groupby("date")["score"]
        .rank(ascending=False, method="dense")
    )
    df["rank"] = ranks.reindex(df.index).fillna(len(df) + 1).astype(int)

    evidence: list[str] = []
    for record in df.to_dict("records"):
        evidence.append(
            json.dumps(
                {
                    "zt_sum": _json_value(record.get("zt_sum")),
                    "max_board": _json_value(record.get("max_board")),
                    "max_persistence": _json_value(record.get("max_persistence")),
                    "strong_subs": _json_value(record.get("strong_subs")),
                    "zt3": _json_value(record.get("zt3")),
                    "zt10": _json_value(record.get("zt10")),
                    "max_board10": _json_value(record.get("max_board10")),
                    "strong_days10": _json_value(record.get("strong_days10")),
                    "persistence10": _json_value(record.get("persistence10")),
                    "height_score": _json_value(record.get("height_score")),
                    "breadth_score": _json_value(record.get("breadth_score")),
                    "window_height_score": _json_value(record.get("window_height_score")),
                    "window_breadth_score": _json_value(record.get("window_breadth_score")),
                    "persistence_score": _json_value(record.get("persistence_score")),
                    "breadth_ok": bool(record.get("breadth_ok")),
                    "score": _json_value(record.get("score")),
                    "window": int(window),
                },
                ensure_ascii=False,
            )
        )
    df["evidence_json"] = evidence
    df["strong_days10"] = df["strong_days10"].astype(int)
    df["zt10"] = df["zt10"].astype(int)
    df["zt3"] = df["zt3"].astype(int)
    df["persistence10"] = df["persistence10"].astype(int)
    df["max_board10"] = df["max_board10"].astype(int)
    df["zt_sum"] = df["zt_sum"].astype(int)
    df["max_board"] = df["max_board"].astype(int)
    df["max_persistence"] = df["max_persistence"].astype(int)
    df["breadth_ok"] = df["breadth_ok"].astype(bool)
    return df[RANKED_COLS].sort_values(
        ["date", "rank", "parent"], kind="stable"
    ).reset_index(drop=True)


# ---------------------------------------------------------------------------
# 主升周期状态机
# ---------------------------------------------------------------------------
def _is_weak(record: dict[str, Any] | None) -> bool:
    if record is None:
        return True
    return bool(_num(record.get("zt_sum")) < 2 and _num(record.get("max_board")) < 2)


def _num(value) -> float:
    try:
        if value is None or pd.isna(value):
            return 0.0
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _is_eligible(record: dict[str, Any] | None) -> bool:
    """广度过滤：当日涨停不足且 3 日涨停不足的主升组不参与排名。"""
    if record is None:
        return False
    return bool(record.get("breadth_ok", True))


def _best_parent(locked: dict[str, dict], scores: dict[str, float]) -> str:
    ranked = sorted(locked, key=lambda parent: (-scores.get(parent, 0.0), parent))
    return ranked[0] if ranked else ""


def select_cycles(
    ranked: pd.DataFrame,
    cfg: dict[str, Any] | None = None,
) -> pd.DataFrame:
    """逐日有状态推进，锁定/维持/结束/切换主升父题材。

    只读取当日和更早的排名结果，因此不存在未来数据；同一输入结果稳定。
    """
    opts = _options(cfg)
    min_score = float(opts["min_score"])
    second_ratio = float(opts["second_ratio"])
    end_days = int(opts["end_days"])
    switch_days = int(opts["switch_days"])
    switch_ratio = float(opts["switch_ratio"])

    if ranked is None or ranked.empty:
        return _empty(CYCLE_COLS)

    df = ranked.copy()
    if "score" not in df.columns:
        return _empty(CYCLE_COLS)
    df["date"] = df["date"].map(_date_text)
    df["parent"] = df["parent"].map(_text)
    df["score"] = pd.to_numeric(df["score"], errors="coerce").fillna(0.0)
    df = df[df["date"].ne("") & df["parent"].ne("")]

    day_rows: dict[str, list[dict[str, Any]]] = {}
    for record in df.to_dict("records"):
        day_rows.setdefault(record["date"], []).append(record)
    for rows in day_rows.values():
        rows.sort(key=lambda record: (-_num(record.get("score")), _text(record.get("parent"))))

    locked: dict[str, dict[str, Any]] = {}
    switch_streak: dict[str, int] = {}
    # 主升周期结束后先冷却：只有重新出现强势日（涨停≥2 或最高板≥2）才允许再次锁定
    cooldown: set[str] = set()
    primary = ""
    secondary = ""
    output: list[dict[str, Any]] = []

    for date in sorted(day_rows):
        rows = day_rows[date]
        by_parent = {_text(record.get("parent")): record for record in rows}
        scores = {parent: _num(record.get("score")) for parent, record in by_parent.items()}
        prior_locked = set(locked)
        prior_secondary = secondary

        for parent in list(cooldown):
            if not _is_weak(by_parent.get(parent)):
                cooldown.discard(parent)

        # 1) 更新锁定父题材的弱势计数，连续弱势 end_days 日则结束
        ended: list[str] = []
        for parent in list(locked):
            info = locked[parent]
            if _is_weak(by_parent.get(parent)):
                info["weak_streak"] = int(info.get("weak_streak", 0)) + 1
            else:
                info["weak_streak"] = 0
            if info["weak_streak"] >= end_days:
                del locked[parent]
                switch_streak.pop(parent, None)
                cooldown.add(parent)
                ended.append(parent)
        if primary and primary not in locked:
            primary = ""
        if secondary and secondary not in locked:
            secondary = ""

        status = STATUS_HOLD if primary else ""
        switch_to = ""

        # 2) 切换：另一父题材连续 switch_days 日主升分超过当前 1.2 倍
        if primary:
            primary_score = scores.get(primary, 0.0)
            candidates: list[str] = []
            for parent, score in scores.items():
                if parent == primary:
                    continue
                if parent in cooldown:
                    switch_streak[parent] = 0
                    continue
                if not _is_eligible(by_parent.get(parent)):
                    switch_streak[parent] = 0
                    continue
                if score > primary_score * switch_ratio:
                    switch_streak[parent] = switch_streak.get(parent, 0) + 1
                else:
                    switch_streak[parent] = 0
                if switch_streak[parent] >= switch_days:
                    candidates.append(parent)
            if candidates:
                switch_to = sorted(
                    candidates, key=lambda parent: (-scores.get(parent, 0.0), parent)
                )[0]
                old_primary = primary
                locked.pop(old_primary, None)
                switch_streak.pop(old_primary, None)
                locked[switch_to] = {"lock_date": date, "weak_streak": 0}
                switch_streak[switch_to] = 0
                primary = switch_to
                if secondary == primary:
                    secondary = ""
                status = STATUS_SWITCH

        # 3) 无主升父题材时：优先提升已锁定的次强，其次按当日最高分重新锁定
        if not primary:
            if locked:
                primary = _best_parent(locked, scores)
                remaining = [parent for parent in locked if parent != primary]
                secondary = _best_parent({parent: locked[parent] for parent in remaining}, scores)
                status = STATUS_HOLD
            else:
                candidates = [
                    record for record in rows
                    if _text(record.get("parent")) not in cooldown
                    and _is_eligible(record)
                ]
                top = candidates[0] if candidates else None
                top_score = _num(top.get("score")) if top is not None else 0.0
                if top is not None and top_score >= min_score:
                    primary = _text(top.get("parent"))
                    locked[primary] = {"lock_date": date, "weak_streak": 0}
                    status = STATUS_LOCK
                    if len(candidates) >= 2:
                        second = candidates[1]
                        second_parent = _text(second.get("parent"))
                        if _num(second.get("score")) >= top_score * second_ratio:
                            locked[second_parent] = {"lock_date": date, "weak_streak": 0}
                            secondary = second_parent
                        else:
                            secondary = ""
                    else:
                        secondary = ""
                else:
                    status = STATUS_END if ended else STATUS_EMPTY
                    secondary = ""

        # 当前第一当日完全掉出排名时，用已锁定主升组中分数最高者接棒
        if primary and scores.get(primary, 0.0) <= 0:
            others = {key: value for key, value in locked.items() if key != primary}
            replacement = _best_parent(others, scores) if others else ""
            if replacement and scores.get(replacement, 0.0) >= min_score:
                primary = replacement
                secondary = ""

        # 4) 并行锁定：每个交易日最多保留 primary + 1 个 secondary
        if not primary:
            locked.clear()
            secondary = ""
        else:
            primary_score = scores.get(primary, 0.0)
            threshold = max(min_score, primary_score * second_ratio)
            candidates: list[tuple[float, str]] = []
            for record in rows:
                parent = _text(record.get("parent"))
                if not parent or parent == primary or parent in cooldown:
                    continue
                if not _is_eligible(record):
                    continue
                score = _num(record.get("score"))
                if score >= threshold:
                    candidates.append((score, parent))
            best_secondary = (
                sorted(candidates, key=lambda item: (-item[0], item[1]))[0][1]
                if candidates else ""
            )
            # 昨日 secondary 当日仍达标时继续锁定，避免单日波动被新面孔顶替
            incumbent = prior_secondary
            if (
                incumbent
                and incumbent != primary
                and incumbent in prior_locked
                and incumbent not in cooldown
                and _is_eligible(by_parent.get(incumbent))
                and scores.get(incumbent, 0.0) >= threshold
            ):
                best_secondary = incumbent
            keep: dict[str, dict[str, Any]] = {}
            if primary:
                keep[primary] = locked.get(primary) or {"lock_date": date, "weak_streak": 0}
            if best_secondary:
                keep[best_secondary] = locked.get(best_secondary) or {
                    "lock_date": date, "weak_streak": 0,
                }
            for parent in list(locked):
                if parent not in keep:
                    switch_streak.pop(parent, None)
            locked = keep
            secondary = best_secondary

        ordered_locked = []
        if primary in locked:
            ordered_locked.append(primary)
        ordered_locked.extend(
            sorted(
                [parent for parent in locked if parent != primary],
                key=lambda parent: (-scores.get(parent, 0.0), parent),
            )
        )
        primary_row = by_parent.get(primary) if primary else None
        evidence = {
            "primary_zt_sum": _json_value((primary_row or {}).get("zt_sum")),
            "primary_max_board": _json_value((primary_row or {}).get("max_board")),
            "primary_zt10": _json_value((primary_row or {}).get("zt10")),
            "primary_max_board10": _json_value((primary_row or {}).get("max_board10")),
            "primary_zt3": _json_value((primary_row or {}).get("zt3")),
            "primary_breadth_ok": bool((primary_row or {}).get("breadth_ok", True)),
            "primary_weak_streak": int((locked.get(primary) or {}).get("weak_streak", 0))
            if primary else 0,
            "ended": ended,
            "switch_streak": {key: int(value) for key, value in sorted(switch_streak.items())},
        }
        output.append(
            {
                "date": date,
                "primary_parent": primary,
                "locked_parents": json.dumps(ordered_locked, ensure_ascii=False),
                "primary_score": round(scores.get(primary, 0.0), 2) if primary else 0.0,
                "secondary_parent": secondary,
                "secondary_score": round(scores.get(secondary, 0.0), 2) if secondary else 0.0,
                "status": status,
                "evidence_json": json.dumps(evidence, ensure_ascii=False),
            }
        )

    return pd.DataFrame(output, columns=CYCLE_COLS).reset_index(drop=True)


# ---------------------------------------------------------------------------
# 串联入口
# ---------------------------------------------------------------------------
def _subtheme_rolling(strength: pd.DataFrame, taxonomy: pd.DataFrame | None, cfg) -> pd.DataFrame:
    """L2 子题材的滚动强度：窗口内涨停合计与最高板，用于可交易子题材排序。"""
    opts = _options(cfg)
    window = int(opts["window_days"])
    sub = _normalize_strength(strength)
    if sub.empty:
        return _empty(["date", "theme_id", "theme_name", "parent", "zt10", "board10"])
    sub = _attach_parent(sub, taxonomy, cfg)
    sub = sub.sort_values(["theme_id", "date"], kind="stable").reset_index(drop=True)
    grouped = sub.groupby("theme_id", sort=False)
    sub["zt10"] = grouped["zt_count"].transform(lambda s: s.rolling(window, min_periods=1).sum())
    sub["board10"] = grouped["max_board"].transform(
        lambda s: s.rolling(window, min_periods=1).max()
    )
    return sub[["date", "theme_id", "theme_name", "parent", "zt10", "board10"]]


def _theme_parent_map(
    taxonomy: pd.DataFrame | None,
    cfg: dict[str, Any] | None = None,
) -> dict[str, str]:
    if taxonomy is None or taxonomy.empty:
        return {}
    umbrella_parents = _options(cfg)["umbrella_parents"]
    group_by_id, group_by_name = _group_parent_maps(taxonomy, umbrella_parents)
    mapping: dict[str, str] = {}
    for record in taxonomy.to_dict("records"):
        theme_id = _text(record.get("theme_id"))
        name = _text(record.get("theme_name"))
        parent = group_by_id.get(theme_id) or group_by_name.get(name) or name
        if not parent:
            continue
        if name:
            mapping[name] = parent
        if theme_id:
            mapping[theme_id] = parent
    return mapping


def build_mainline_cycle(
    strength: pd.DataFrame,
    taxonomy: pd.DataFrame | None,
    cfg: dict[str, Any] | None = None,
) -> pd.DataFrame:
    """串联聚合、排名与状态机，输出每日主升周期、可交易子题材与主升组映射。"""
    opts = _options(cfg)
    top_k = int(opts["subtheme_top_k"])

    ranked = rank_parents(build_parent_daily(strength, taxonomy, cfg), cfg)
    cycles = select_cycles(ranked, cfg)
    if cycles.empty:
        return _empty(CYCLE_OUTPUT_COLS)

    sub_strength = _subtheme_rolling(strength, taxonomy, cfg)
    day_sub: dict[str, list[dict[str, Any]]] = {}
    if not sub_strength.empty:
        for record in sub_strength.to_dict("records"):
            day_sub.setdefault(_date_text(record.get("date")), []).append(record)
        for records in day_sub.values():
            records.sort(
                key=lambda record: (
                    -_num(record.get("zt10")),
                    -_num(record.get("board10")),
                    _text(record.get("theme_name")),
                )
            )

    base_map = _theme_parent_map(taxonomy, cfg)
    rows: list[dict[str, Any]] = []
    for record in cycles.to_dict("records"):
        date = _text(record.get("date"))
        try:
            locked = json.loads(_text(record.get("locked_parents")) or "[]")
        except (TypeError, ValueError):
            locked = []
        locked = [_text(item) for item in locked if _text(item)]

        entries = day_sub.get(date, [])
        eligible: list[str] = []
        for item in entries:
            if _text(item.get("parent")) not in locked:
                continue
            name = _text(item.get("theme_name"))
            if name and name not in eligible:
                eligible.append(name)
            if len(eligible) >= top_k:
                break

        mapping = dict(base_map)
        for item in entries:
            name = _text(item.get("theme_name"))
            parent = _text(item.get("parent"))
            theme_id = _text(item.get("theme_id"))
            if not parent:
                continue
            if name:
                mapping[name] = parent
            if theme_id:
                mapping[theme_id] = parent

        rows.append(
            {
                **record,
                "eligible_themes_json": json.dumps(eligible, ensure_ascii=False),
                "theme_parent_json": json.dumps(mapping, ensure_ascii=False, sort_keys=True),
            }
        )

    out = pd.DataFrame(rows, columns=CYCLE_OUTPUT_COLS)
    return out.sort_values("date", kind="stable").reset_index(drop=True)
