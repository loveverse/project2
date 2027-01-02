"""概念级核心个股角色。

在题材簇周期成员上重算周期龙、阶段龙、涨幅龙，以及板块龙、补涨龙、二波、先于、
卡位、中军、补涨、跟风，不复用行业级 ``stock_identity_daily`` / ``theme_role_daily`` 的角色。

成员口径：
- 当日该题材簇的涨停股；
- 周期内最高板 ≥2 的连板股（即使当日未涨停）；
- 周期龙、阶段龙、涨幅龙（即使当日未涨停）；
- 按 code 去重，最多 30 只，三龙优先保留。

「其他概念」只取当日被折叠个股，不计算周期与三龙。
"""

from __future__ import annotations

from datetime import date as date_type, timedelta
from typing import Any

import numpy as np
import pandas as pd

from qd.features import theme_review
from qd.store.intraday import latest_prices
from qd.features.theme_cluster import _recent_dates, parent_of, theme_cycle, zt_frame

STANDARD_COLUMNS = [
    "code", "name", "boards", "pct_chg", "amount", "float_market_cap",
    "zt_5d", "zt_10d", "is_zt", "is_one_word", "seal_quality",
    "first_seal_time", "seal_amount", "auction_pct",
]
LEADER_ROLES = ("周期龙", "阶段龙", "涨幅龙")
LEGACY_ROLE_TAGS = ("板块龙", "补涨龙", "二波", "先于", "卡位", "中军", "补涨", "跟风")
MAX_STOCKS = 30


def _num(value: Any, default: float = 0.0) -> float:
    try:
        if value is None or pd.isna(value):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _int(value: Any, default: int = 0) -> int:
    try:
        if value is None or pd.isna(value):
            return default
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _effective_pct(row: dict) -> float:
    """涨停股按 5% 档归一化涨幅，避免 10cm 涨停四舍五入差异压过板高与成交额。"""
    pct = _num(row.get("pct_chg"))
    if row.get("is_zt"):
        return round(pct / 5.0) * 5.0
    return pct


def _flag(value: Any) -> bool:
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


def _regulation_map(db, date: str) -> dict[str, dict]:
    try:
        frame = db.query(
            "SELECT code, reg_state, trade_forbidden FROM stock_regulation_daily WHERE date = ?",
            (str(date)[:10],),
        )
    except Exception:  # noqa: BLE001 - 缺表降级
        return {}
    if frame is None or frame.empty:
        return {}
    return {
        str(row["code"]).zfill(6): {
            "reg_state": str(row.get("reg_state") or ""),
            "trade_forbidden": bool(row.get("trade_forbidden")),
        }
        for _, row in frame.iterrows()
    }


def _ret5_map(db, codes: list[str], date: str) -> dict[str, float | None]:
    if not codes:
        return {}
    placeholders = ",".join("?" for _ in codes)
    try:
        frame = db.query(
            f"SELECT code, date, close FROM stock_daily_features WHERE code IN ({placeholders}) "
            "AND date <= ? ORDER BY code, date DESC",
            (*codes, str(date)[:10]),
        )
    except Exception:  # noqa: BLE001 - 缺表降级
        return {}
    if frame is None or frame.empty:
        return {}
    out: dict[str, float | None] = {}
    for code, group in frame.groupby("code"):
        closes = [float(value) for value in group["close"].tolist() if pd.notna(value) and float(value) > 0]
        closes = closes[:6]
        out[str(code)] = None if len(closes) < 2 else closes[0] / closes[-1] - 1.0
    return out


def _first_zt_map(db, codes: list[str], date: str) -> dict[str, str]:
    if not codes:
        return {}
    start = (date_type.fromisoformat(str(date)[:10]) - timedelta(days=20)).isoformat()
    placeholders = ",".join("?" for _ in codes)
    try:
        frame = db.query(
            f"SELECT code, MIN(date) AS first_zt FROM stock_daily_features "
            f"WHERE code IN ({placeholders}) AND date BETWEEN ? AND ? AND is_zt GROUP BY code",
            (*codes, start, str(date)[:10]),
        )
    except Exception:  # noqa: BLE001 - 缺表降级
        return {}
    if frame is None or frame.empty:
        return {}
    return {str(row["code"]): str(row["first_zt"])[:10] for _, row in frame.iterrows()}


def _theme_scope(db, theme: str, zt: pd.DataFrame) -> set[str]:
    """选中题材的作用域：自身 + 归属它的所有当日子题材。"""
    themes = {str(value) for value in zt["theme"].tolist() if str(value)}
    parents = {name: parent_of(name) for name in themes}
    scope: set[str] = {theme} if theme in themes else set()
    for name in themes:
        current = name
        seen = {name}
        while current:
            if current == theme:
                scope.add(name)
                break
            parent = parents.get(current, "")
            if not parent or parent in seen:
                break
            seen.add(parent)
            current = parent
    return scope or {theme}


def _launch_date(
    db, theme: str, date: str, scope: set[str] | None = None, category: str | None = None
) -> str:
    dates = _recent_dates(db, date, 10)
    targets = scope or {theme}
    category_name = str(category or "").strip()
    counts: list[int] = []
    for day in dates:
        frame = zt_frame(db, day)
        if frame.empty:
            counts.append(0)
        elif category_name and "review_category" in frame.columns:
            counts.append(int((frame["review_category"] == category_name).sum()))
        else:
            counts.append(int(frame["theme"].isin(targets).sum()))
    if not counts or counts[-1] < 3:
        return str(date)[:10]
    index = len(dates) - 1
    while index > 0 and counts[index - 1] >= 3:
        index -= 1
    return dates[index]


def _phase(role: str, boards: int, pct_chg: float, is_zt: bool) -> str:
    if role == "二波":
        return "二波启动"
    if role in LEADER_ROLES and not is_zt:
        return "断板"
    if boards >= 3:
        return "加速"
    if is_zt and pct_chg > 0:
        return "晋级"
    if not is_zt and pct_chg < 0:
        return "分歧"
    return "观察"


def _today_feature_rows(db, targets: list[str], target: str) -> dict[str, dict]:
    """当日日线特征。"""
    placeholders = ",".join("?" for _ in targets)
    try:
        frame = db.query(
            "SELECT f.code, f.name, f.date, f.close, f.boards, f.pct_chg, f.amount, "
            "f.zt_5d, f.zt_10d, f.seal_quality, f.is_one_word, f.is_zt, f.is_broken, "
            "COALESCE(r.float_market_cap, 0) AS float_market_cap "
            "FROM stock_daily_features f "
            "LEFT JOIN stock_limit_reason r ON r.date = f.date AND r.code = f.code "
            f"WHERE f.code IN ({placeholders}) AND f.date = ?",
            (*targets, target),
        )
    except Exception:  # noqa: BLE001 - 缺表/缺列时退回基础字段
        try:
            frame = db.query(
                "SELECT code, name, date, close, boards, pct_chg, amount, zt_5d, zt_10d, "
                "seal_quality, is_one_word, is_zt, is_broken FROM stock_daily_features "
                f"WHERE code IN ({placeholders}) AND date = ?",
                (*targets, target),
            )
        except Exception:  # noqa: BLE001 - 缺表时按无数据处理
            return {}
        frame["float_market_cap"] = 0.0
    if frame is None or frame.empty:
        return {}
    out: dict[str, dict] = {}
    for _, row in frame.iterrows():
        code = str(row.get("code") or "")
        if not code:
            continue
        out[code] = {
            "code": code,
            "name": str(row.get("name") or ""),
            "close": _num(row.get("close")),
            "boards": _int(row.get("boards")),
            "pct_chg": _num(row.get("pct_chg")),
            "amount": _num(row.get("amount")),
            "float_market_cap": _num(row.get("float_market_cap")),
            "zt_5d": _int(row.get("zt_5d")),
            "zt_10d": _int(row.get("zt_10d")),
            "seal_quality": _num(row.get("seal_quality")),
            "is_one_word": _flag(row.get("is_one_word")),
            "is_zt": _flag(row.get("is_zt")),
            "is_broken": _flag(row.get("is_broken")),
            "stale": False,
            "live": False,
            "data_source": "features",
        }
    return out


def _static_feature_rows(db, targets: list[str], target: str) -> dict[str, dict]:
    """最近一日特征中只取静态字段，避免把旧行情当成当日数据。"""
    placeholders = ",".join("?" for _ in targets)
    try:
        frame = db.query(
            "SELECT code, name, is_one_word, float_market_cap FROM ("
            "SELECT f.code, f.name, f.is_one_word, "
            "COALESCE(r.float_market_cap, 0) AS float_market_cap, "
            "ROW_NUMBER() OVER (PARTITION BY f.code ORDER BY f.date DESC) AS rn "
            "FROM stock_daily_features f "
            "LEFT JOIN stock_limit_reason r ON r.date = f.date AND r.code = f.code "
            f"WHERE f.code IN ({placeholders}) AND f.date <= ?"
            ") WHERE rn = 1",
            (*targets, target),
        )
    except Exception:  # noqa: BLE001 - 缺表/缺列时退回基础字段
        try:
            frame = db.query(
                "SELECT code, name, is_one_word, 0.0 AS float_market_cap FROM ("
                "SELECT code, name, is_one_word, "
                "ROW_NUMBER() OVER (PARTITION BY code ORDER BY date DESC) AS rn "
                f"FROM stock_daily_features WHERE code IN ({placeholders}) AND date <= ?"
                ") WHERE rn = 1",
                (*targets, target),
            )
        except Exception:  # noqa: BLE001 - 缺表时按无数据处理
            return {}
    if frame is None or frame.empty:
        return {}
    return {
        str(row.get("code")): {
            "name": str(row.get("name") or ""),
            "is_one_word": _flag(row.get("is_one_word")),
            "float_market_cap": _num(row.get("float_market_cap")),
        }
        for _, row in frame.iterrows()
    }


def _intraday_feature_rows(db, targets: list[str], target: str) -> dict[str, dict]:
    """当日最新盘中快照，``price`` 即当日价格。"""
    try:
        frame = latest_prices(db, target, targets)
    except Exception:  # noqa: BLE001 - 缺表/无盘中数据时按无数据处理
        return {}
    if frame is None or frame.empty:
        return {}
    return {
        str(row.get("code")): {
            "code": str(row.get("code")),
            "name": str(row.get("name") or ""),
            "close": _num(row.get("price")),
            "open": _num(row.get("open")),
            "high": _num(row.get("high")),
            "low": _num(row.get("low")),
            "preclose": _num(row.get("preclose")),
            "boards": _int(row.get("boards")),
            "pct_chg": _num(row.get("pct_chg")),
            "amount": _num(row.get("amount")),
            "is_zt": _flag(row.get("is_zt")),
            "is_broken": _flag(row.get("is_broken")),
            "stale": False,
            "live": True,
            "data_source": "intraday",
        }
        for _, row in frame.iterrows()
    }


def _feature_rows(db, codes: list[str], date: str) -> dict[str, dict]:
    """批量补个股当日行情。

    优先级：当日日线特征 → 当日最新盘中快照（``data_source=intraday``）→
    仅回退最近一日的静态字段（``data_source=none``，当日行情归零）。
    """
    targets = [str(code) for code in codes if str(code)]
    if not targets:
        return {}
    target = str(date)[:10]
    out = _today_feature_rows(db, targets, target)
    missing = [code for code in targets if code not in out]
    if not missing:
        return out
    static = _static_feature_rows(db, missing, target)
    intraday = _intraday_feature_rows(db, missing, target)
    for code in missing:
        base = static.get(code, {})
        quote = intraday.get(code)
        if quote is not None:
            out[code] = {
                **quote,
                "is_one_word": base.get("is_one_word", False),
                "float_market_cap": base.get("float_market_cap", 0.0),
                "zt_5d": 0,
                "zt_10d": 0,
                "seal_quality": 0.0,
            }
            continue
        out[code] = {
            "code": code,
            "name": str(base.get("name") or ""),
            "close": 0.0,
            "open": 0.0,
            "high": 0.0,
            "low": 0.0,
            "preclose": 0.0,
            "boards": 0,
            "pct_chg": 0.0,
            "amount": 0.0,
            "float_market_cap": base.get("float_market_cap", 0.0),
            "zt_5d": 0,
            "zt_10d": 0,
            "seal_quality": 0.0,
            "is_one_word": base.get("is_one_word", False),
            "is_zt": False,
            "is_broken": False,
            "stale": True,
            "live": False,
            "data_source": "none",
            "data_note": "今日无行情",
        }
    return out


def build_core_matrix(db, date: str, theme: str) -> dict:
    """构建某题材簇的概念级核心个股矩阵。

    周期口径：
    - 周期龙固定为周期启动首板，阶段龙、涨幅龙随周期推进更新；
    - 周期内最高板 ≥2 的连板股即使当日未涨停也保留；
    - 三龙固定优先排序，其余按当日板数、涨幅、成交额排序，最多 30 只。
    """
    target = str(date)[:10]
    name = str(theme or "").strip()
    empty = {"date": target, "theme": name, "available": False, "stocks": [], "launch_date": ""}
    if not name:
        return {**empty, "data_note": "未选择题材"}

    zt = zt_frame(db, target)
    if zt.empty:
        return {**empty, "data_note": "当日无涨停数据"}

    is_fallback = name == theme_review.FALLBACK
    has_review_rows = "review_category" in zt.columns and bool((zt["review_category"] == name).any())
    is_category = theme_review.is_review_category(name) or is_fallback or has_review_rows
    category: str | None = None
    scope: set[str] | None = None
    cycle: dict = {}
    if is_category:
        category = name
        if is_fallback:
            # 「其他概念」只取当日被折叠个股，不计算周期与三龙。
            folded = theme_review.fold_categories(zt["review_category"])
            zt = zt[folded == name].copy()
        else:
            zt = zt[zt["review_category"] == name].copy()
            cycle = theme_cycle(db, name, target, category=name)
    else:
        scope = _theme_scope(db, name, zt)
        zt = zt[zt["theme"].isin(scope)].copy()
        cycle = theme_cycle(db, name, target, scope=scope)
    if not zt.empty:
        zt["is_zt"] = True

    for column in STANDARD_COLUMNS:
        if column not in zt.columns:
            zt[column] = "" if column in ("first_seal_time", "name") else 0
    zt = zt.drop_duplicates("code")

    cycle_leader = cycle.get("cycle_leader") or {}
    launch_leader = cycle.get("cycle_launch_leader") or cycle_leader
    stage_leader = cycle.get("stage_leader") or {}
    gain_leader = cycle.get("cycle_gain_leader") or {}
    launch_code = str(launch_leader.get("code") or "")
    stage_code = str(stage_leader.get("code") or "")
    gain_code = str(gain_leader.get("code") or "")
    stage = 0 if is_fallback else int(cycle.get("stage") or 1)
    members = {
        str(item.get("code") or ""): item
        for item in (cycle.get("cycle_members") or [])
        if item.get("code")
    }

    rows: dict[str, dict] = {}
    for _, row in zt.iterrows():
        code = str(row.get("code") or "")
        if not code:
            continue
        live = str(row.get("frame_source") or "") == "intraday"
        rows[code] = {
            "code": code,
            "name": str(row.get("name") or ""),
            "boards": _int(row.get("boards")),
            "pct_chg": round(_num(row.get("pct_chg")), 2),
            "amount": _num(row.get("amount")),
            "float_market_cap": _num(row.get("float_market_cap")),
            "zt_5d": _int(row.get("zt_5d")),
            "zt_10d": _int(row.get("zt_10d")),
            "is_zt": True,
            "is_one_word": _flag(row.get("is_one_word")),
            "first_seal_time": str(row.get("first_seal_time") or ""),
            "seal_amount": _num(row.get("seal_amount")),
            "auction_pct": round(_num(row.get("auction_pct")), 2),
            "role": "观察",
            "phase": "观察",
            "stale": False,
            "live": live,
            "data_source": "intraday" if live else "features",
            "data_note": "",
        }

    # 非当日涨停的周期连板股与三龙用一次批量查询补当日行情。
    extra: list[str] = []
    for code, item in members.items():
        if _int(item.get("max_boards")) >= 2 and code not in rows and code not in extra:
            extra.append(code)
    for code in (launch_code, stage_code, gain_code):
        if code and code not in rows and code not in extra:
            extra.append(code)
    features = _feature_rows(db, extra, target)
    for code in extra:
        member = members.get(code, {})
        feature = features.get(code)
        if feature is None:
            feature = {
                "name": "", "boards": 0, "pct_chg": 0.0, "amount": 0.0,
                "float_market_cap": 0.0, "zt_5d": 0, "zt_10d": 0,
                "is_one_word": False, "is_zt": False, "stale": True,
                "live": False, "data_source": "none", "data_note": "今日无行情",
            }
        rows[code] = {
            "code": code,
            "name": str(feature.get("name") or member.get("name") or ""),
            "boards": _int(feature.get("boards")),
            "pct_chg": round(_num(feature.get("pct_chg")), 2),
            "amount": _num(feature.get("amount")),
            "float_market_cap": _num(feature.get("float_market_cap")),
            "zt_5d": _int(feature.get("zt_5d")),
            "zt_10d": _int(feature.get("zt_10d")),
            "is_zt": _flag(feature.get("is_zt")),
            "is_one_word": bool(feature.get("is_one_word")),
            "first_seal_time": "",
            "seal_amount": 0.0,
            "auction_pct": 0.0,
            "role": "观察",
            "phase": "观察",
            "stale": bool(feature.get("stale")),
            "live": bool(feature.get("live")),
            "data_source": str(feature.get("data_source") or "none"),
            "data_note": str(feature.get("data_note") or ""),
        }

    if not rows:
        return {
            **empty,
            "cycle": cycle,
            "stage": stage,
            "stage_label": cycle.get("stage_label", ""),
            "cycle_leader": cycle_leader,
            "cycle_launch_leader": launch_leader,
            "cycle_gain_leader": gain_leader,
            "stage_leader": stage_leader,
            "cycle_stages": cycle.get("cycle_stages") or [],
            "data_note": f"{name} 当日无涨停股",
        }

    gain_now = gain_leader.get("gain_now")
    for code, row in rows.items():
        member = members.get(code)
        row["is_cycle_member"] = member is not None
        row["cycle_max_boards"] = _int(member.get("max_boards")) if member else 0
        row["cycle_zt_days"] = _int(member.get("zt_days")) if member else 0
        if code == gain_code and gain_now is not None:
            row["cycle_gain"] = round(float(gain_now), 4)
        elif member is not None:
            row["cycle_gain"] = round(_num(member.get("pct_sum")) / 100.0, 4)
        else:
            row["cycle_gain"] = None

    # 三龙优先，再按周期最高板 / 当日板数 / 近期涨停活跃度 / 涨停档位涨幅 / 成交额截断。
    rank: dict[str, int] = {}
    for position, code in enumerate((launch_code, stage_code, gain_code)):
        if code:
            rank[code] = min(rank.get(code, position), position)
    ordered = sorted(
        rows.values(),
        key=lambda row: (
            rank.get(row["code"], len(LEADER_ROLES)),
            -max(row["cycle_max_boards"], row["boards"]),
            -row["boards"],
            -row["zt_10d"],
            -_effective_pct(row),
            -row["amount"],
            -row["pct_chg"],
            row["code"],
        ),
    )[:MAX_STOCKS]

    codes = [row["code"] for row in ordered]
    reg = _regulation_map(db, target)
    ret5 = _ret5_map(db, codes, target)
    first_zt = _first_zt_map(db, codes, target)
    launch = target if is_fallback else _launch_date(db, name, target, scope, category=category)

    by_code = {row["code"]: row for row in ordered}
    leader_codes = {code for code in (launch_code, stage_code, gain_code) if code}
    zt_rows = sorted(
        [row for row in ordered if row["is_zt"] and row["code"] not in leader_codes],
        key=lambda row: (
            -row["boards"],
            -_effective_pct(row),
            -row["cycle_max_boards"],
            -row["zt_10d"],
            -row["amount"],
            -row["pct_chg"],
            row["code"],
        ),
    )
    if zt_rows:
        second = zt_rows[0]
        if stage >= 2:
            second["role"] = "补涨龙" if second["boards"] >= 2 else "补涨"
        else:
            second["role"] = "板块龙" if second["boards"] >= 2 else "前排"

    amounts = [row["amount"] for row in ordered if row["amount"] > 0]
    p80 = float(np.percentile(amounts, 80)) if amounts else 0.0
    market_caps = [row["float_market_cap"] for row in ordered if row["float_market_cap"] > 0]
    mv_median = float(np.median(market_caps)) if market_caps else 0.0
    leader_ret5 = ret5.get(launch_code) if launch_code else None

    for row in ordered:
        if row["role"] == "观察" and row["code"] not in leader_codes:
            code = row["code"]
            boards = row["boards"]
            first = first_zt.get(code)
            gap = None
            if leader_ret5 is not None and ret5.get(code) is not None:
                gap = float(leader_ret5) - float(ret5[code])
            if boards >= 2 and (row["zt_5d"] >= 2 or row["zt_10d"] >= 3):
                row["role"] = "二波"
            elif first and launch and first < launch:
                row["role"] = "先于"
            elif first and first == launch and row["first_seal_time"][:5] and row["first_seal_time"][:5] <= "10:00" and not row["is_one_word"]:
                row["role"] = "卡位"
            elif row["amount"] >= p80 and mv_median > 0 and row["float_market_cap"] >= mv_median:
                row["role"] = "中军"
            elif boards <= 2 and row["pct_chg"] >= 3 and gap is not None and gap >= 0.10:
                row["role"] = "补涨"
            elif row["is_zt"]:
                row["role"] = "跟风"

    for row in ordered:
        tags: list[str] = []
        if row["code"] == launch_code:
            tags.append("周期龙")
        if row["code"] == stage_code:
            tags.append("阶段龙")
        if row["code"] == gain_code:
            tags.append("涨幅龙")
        if not tags and row["role"] in LEGACY_ROLE_TAGS:
            tags.append(row["role"])
        row["tags"] = tags
        if tags:
            # 同一行多标签时 role 取优先级 周期龙 > 阶段龙 > 涨幅龙。
            row["role"] = tags[0]
        row["phase"] = _phase(row["role"], row["boards"], row["pct_chg"], row["is_zt"])

    ordered.sort(
        key=lambda row: (
            rank.get(row["code"], len(LEADER_ROLES)),
            -row["boards"],
            -_effective_pct(row),
            -row["cycle_max_boards"],
            -row["zt_10d"],
            -row["amount"],
            -row["pct_chg"],
            row["code"],
        )
    )

    leader_row = by_code.get(launch_code) if launch_code else None
    leader_info = None
    if leader_row is not None:
        leader_info = {
            "code": leader_row["code"],
            "name": leader_row["name"],
            "boards": leader_row["boards"],
            "pct_chg": leader_row["pct_chg"],
            "role": "周期龙",
        }
    return {
        "date": target,
        "theme": name,
        "available": True,
        "launch_date": launch,
        "leader": leader_info,
        "cycle": cycle,
        "stage": stage,
        "stage_label": cycle.get("stage_label", ""),
        "cycle_leader": cycle_leader,
        "cycle_launch_leader": launch_leader,
        "cycle_gain_leader": gain_leader,
        "stage_leader": stage_leader,
        "cycle_stages": cycle.get("cycle_stages") or [],
        "stocks": ordered,
        "data_note": "" if not zt.get("theme_fallback", pd.Series(dtype=bool)).any() else "部分个股缺少同花顺涨停原因",
    }
