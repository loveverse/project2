"""市场情绪、regime、题材与锚定接口。"""

from __future__ import annotations

import re

import pandas as pd
from fastapi import APIRouter, Query

from qd.api.deps import get_database, resolve_date
from qd.api.serializers import loads, records, row_dict
from qd.learn.regime import compute_regime
from qd.store.repository import Repository
from qd.utils.symbols import board_of, normalize_code

router = APIRouter(prefix="/api", tags=["market"])

CYCLE_FIELDS = [
    "zt_count", "dt_count", "broken_count", "seal_rate", "broken_rate",
    "up_count", "down_count", "flat_count", "total_amount",
    "zt_1_count", "zt_2_count", "zt_3_count", "zt_4plus_count",
    "max_board", "avg_board", "high_board_count",
    "prev_zt_avg_ret", "prev_zt_median_ret", "prev_zt_up_ratio", "prev_zt_big_loss_ratio",
    "promotion_rate_all", "promotion_1to2", "promotion_2to3", "promotion_3to4plus",
    "first_board_premium", "high_board_promotion", "prev_broken_repair_rate",
    "index_ret", "index_amount", "limit_amount_ratio", "amount_chg_5d",
    "theme_top_concentration", "theme_hhi", "theme_count_ge3",
    "assist_score", "theme_leader_break_count",
]


@router.get("/market/cycle")
def market_cycle(date: str | None = Query(default=None)) -> dict:
    db = get_database()
    target = resolve_date(db, date)
    if not target:
        return {"date": "", "available": False, "stage": "混沌"}
    df = db.query("SELECT * FROM market_daily WHERE date = ?", (target,))
    if df.empty:
        return {"date": target, "available": False, "stage": "混沌"}
    market = row_dict(df.iloc[0])
    regime = _regime_row(db, target)
    return {
        "date": target,
        "available": True,
        "stage": market.get("stage") or "混沌",
        "raw_stage": market.get("raw_stage"),
        "stage_stable": market.get("stage_stable"),
        "stage_score": market.get("stage_score"),
        "heat": market.get("heat"),
        "confidence": market.get("confidence"),
        "position_suggestion": market.get("position_suggestion"),
        "metrics": {key: market.get(key) for key in CYCLE_FIELDS},
        "anchor": {
            "code": market.get("anchor_code"),
            "boards": market.get("anchor_boards"),
            "state": market.get("anchor_state"),
            "is_zt": market.get("anchor_is_zt"),
            "broken": market.get("anchor_broken"),
            "prev_code": market.get("prev_anchor_code"),
            "prev_state": market.get("prev_anchor_state"),
        },
        "evidence": loads(market.get("evidence_json"), []) or [],
        "regime": regime,
    }


@router.get("/market/overview")
def market_overview(date: str | None = Query(default=None)) -> dict:
    db = get_database()
    target = resolve_date(db, date)
    if not target:
        return {"date": "", "available": False}
    market = db.query("SELECT * FROM market_daily WHERE date = ?", (target,))
    if market.empty:
        return {"date": target, "available": False}
    index = db.query(
        "SELECT * FROM index_bars WHERE date <= ? ORDER BY date DESC LIMIT 1", (target,)
    )
    return {
        "date": target,
        "available": True,
        "market": row_dict(market.iloc[0]),
        "index": {} if index.empty else row_dict(index.iloc[0]),
    }


@router.get("/market/history")
def market_history(
    start: str = Query(default="1900-01-01"),
    end: str = Query(default="2999-12-31"),
) -> dict:
    db = get_database()
    cols = [
        "date", "stage", "raw_stage", "heat", "confidence", "position_suggestion",
        "zt_count", "dt_count", "broken_count", "seal_rate", "max_board",
        "prev_zt_median_ret", "promotion_rate_all", "total_amount",
    ]
    df = db.query(
        f"SELECT {', '.join(cols)} FROM market_daily WHERE date BETWEEN ? AND ? ORDER BY date",
        (str(start)[:10], str(end)[:10]),
    )
    return {"start": start, "end": end, "rows": records(df)}


@router.get("/regime")
def regime(date: str | None = Query(default=None)) -> dict:
    db = get_database()
    target = resolve_date(db, date)
    if not target:
        return {"date": "", "available": False}
    row = _regime_row(db, target)
    return {"date": target, "available": bool(row), **row}


def _regime_row(db, date: str) -> dict:
    df = db.query("SELECT * FROM regime_daily WHERE date = ?", (date,))
    if not df.empty:
        return row_dict(df.iloc[0])
    from qd.api.deps import get_config

    market = db.query("SELECT * FROM market_daily WHERE date <= ? ORDER BY date", (date,))
    if market.empty:
        return {}
    learn = (get_config().get("learn", {}) or {}).get("regime", {}) or {}
    thresholds = learn.get("height_ratio_threshold", [0.85, 1.15])
    computed = compute_regime(
        market,
        short=int(learn.get("short_window", 20)),
        long=int(learn.get("long_window", 60)),
        ewma_halflife=tuple(learn.get("ewma_halflife", [10, 20])),
        thresholds=(float(thresholds[0]), float(thresholds[1])),
    )
    if computed.empty:
        return {}
    tail = computed.tail(1)
    return row_dict(tail.iloc[0])


@router.get("/themes")
def themes(date: str | None = Query(default=None)) -> dict:
    db = get_database()
    target = resolve_date(db, date)
    repo = Repository(db)
    rows = records(repo.theme_daily(target)) if target else []
    return {"date": target, "themes": rows}


# 行业名去掉证监会代码前缀，并压成短线看得懂的题材名
_THEME_LABELS = {
    "互联网和相关服务": "互联网服务",
    "软件和信息技术服务业": "软件服务",
    "计算机、通信和其他电子设备制造业": "电子制造",
    "广播、电视、电影和录音制作业": "影视传媒",
    "新闻和出版业": "出版传媒",
    "电信、广播电视和卫星传输服务": "通信服务",
    "电气机械和器材制造业": "电气设备",
    "非金属矿物制品业": "非金属材料",
    "酒、饮料和精制茶制造业": "食品饮料",
    "商务服务业": "商务服务",
    "土木工程建筑业": "基建",
    "石油、煤炭及其他燃料加工业": "能源加工",
    "专业技术服务业": "专业服务",
    "医药制造业": "医药",
    "食品制造业": "食品",
    "汽车制造业": "汽车",
    "通用设备制造业": "通用设备",
    "专用设备制造业": "专用设备",
    "化学原料和化学制品制造业": "化工",
    "有色金属冶炼和压延加工业": "有色",
}
_20CM_PREFIXES = ("300", "301", "688", "689")
_20CM_CY_PREFIXES = ("300", "301")


def _theme_label(value) -> str:
    text = re.sub(r"^[A-Z]\d{2}", "", str(value or "").strip())
    text = _THEME_LABELS.get(text, text)
    return text or "未分类"


def _num(value) -> float | None:
    try:
        if value is None or pd.isna(value):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _int(value) -> int:
    try:
        if value is None or pd.isna(value):
            return 0
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def _flag(value) -> bool:
    return False if value is None or pd.isna(value) else bool(value)


def _theme_rows(db, target: str, recent_days: int) -> tuple[list[dict], set[str]]:
    themes_df = db.query("SELECT * FROM theme_daily WHERE date = ? ORDER BY heat DESC", (target,))
    if themes_df.empty:
        return [], set()

    recent_dates = db.query(
        "SELECT DISTINCT date FROM theme_daily WHERE date <= ? ORDER BY date DESC LIMIT ?",
        (target, int(max(1, recent_days))),
    )
    dates = [str(d)[:10] for d in recent_dates["date"].tolist()] if not recent_dates.empty else []
    recent: dict[str, dict] = {}
    if dates:
        ph = ",".join("?" for _ in dates)
        df = db.query(
            f"SELECT theme, SUM(zt_count) AS zt_sum, MAX(zt_count) AS zt_max "
            f"FROM theme_daily WHERE date IN ({ph}) GROUP BY theme",
            tuple(dates),
        )
        recent = {
            str(r["theme"]): {
                "recent_zt_sum": int(r["zt_sum"] or 0),
                "recent_max_zt": int(r["zt_max"] or 0),
            }
            for _, r in df.iterrows()
        }

    counts_df = db.query(
        """
        SELECT theme,
               COUNT(*) FILTER (
                   WHERE is_zt AND substr(code, 1, 3) IN ('300','301','688','689')
               ) AS zt_20cm,
               COUNT(*) FILTER (
                   WHERE is_zt AND substr(code, 1, 3) IN ('300','301')
               ) AS zt_cy20
        FROM stock_daily_features
        WHERE date = ?
        GROUP BY theme
        """,
        (target,),
    )
    zt20 = {
        str(r["theme"]): (int(r["zt_20cm"] or 0), int(r["zt_cy20"] or 0))
        for _, r in counts_df.iterrows()
    } if not counts_df.empty else {}

    rows: list[dict] = []
    active: set[str] = set()
    for _, r in themes_df.iterrows():
        theme = str(r["theme"] or "")
        zt_count = int(r["zt_count"] or 0)
        state = str(r["theme_state"] or "普通")
        theme_days = int(r["theme_days"] or 0)
        hist = recent.get(theme, {})
        recent_sum = int(hist.get("recent_zt_sum", zt_count))
        recent_max = int(hist.get("recent_max_zt", zt_count))
        count_20, count_cy20 = zt20.get(theme, (0, 0))
        # 只保留能看的强势题材：批量涨停、20cm、连续发酵，或近5日持续有涨停
        is_active = bool(
            zt_count >= 3
            or (count_20 >= 1 and zt_count >= 2)
            or (theme_days >= 2 and zt_count >= 2)
            or (recent_sum >= 5 and recent_max >= 2 and zt_count >= 1)
        )
        if state in ("退潮", "沉寂") and zt_count < 3:
            is_active = False
        item = {
            "theme": theme,
            "label": _theme_label(theme),
            "zt_count": zt_count,
            "zt_20cm": count_20,
            "zt_cy20": count_cy20,
            "max_board": int(r["max_board"] or 0),
            "leader_code": str(r["leader_code"] or ""),
            "leader_boards": int(r["leader_boards"] or 0),
            "assist_count": int(r["assist_count"] or 0),
            "heat": float(r["heat"] or 0),
            "theme_state": state,
            "theme_days": theme_days,
            "recent_zt_sum": recent_sum,
            "recent_max_zt": recent_max,
            "is_active": is_active,
        }
        if is_active:
            active.add(theme)
        rows.append(item)

    rows.sort(key=lambda x: (x["zt_count"], x["zt_20cm"], x["heat"]), reverse=True)
    return rows, active


def _theme_stocks(db, target: str, active: set[str], theme: str | None = None) -> list[dict]:
    if not active:
        return []
    params: list = [target]
    where = "date = ? AND is_zt = TRUE"
    if theme:
        where += " AND theme = ?"
        params.append(theme)
    df = db.query(
        f"SELECT code, name, close, pct_chg, boards, amount, turnover, is_one_word, "
        f"is_st, theme, industry, theme_source FROM stock_daily_features "
        f"WHERE {where} ORDER BY boards DESC, amount DESC",
        tuple(params),
    )
    if df.empty:
        return []
    rows: list[dict] = []
    for _, r in df.iterrows():
        code = str(r["code"]).zfill(6)
        raw_theme = str(r["theme"] or "")
        if not theme and raw_theme not in active:
            continue
        board = board_of(code)
        theme_label = _theme_label(raw_theme)
        industry_label = _theme_label(r["industry"])
        reason = theme_label if theme_label == industry_label else f"{theme_label}+{industry_label}"
        is_20cm = code[:3] in _20CM_PREFIXES
        rows.append({
            "code": code,
            "name": str(r["name"] or ""),
            "close": _num(r["close"]),
            "pct_chg": _num(r["pct_chg"]),
            "boards": _int(r["boards"]),
            "amount": _num(r["amount"]),
            "turnover": _num(r["turnover"]),
            "is_one_word": _flag(r["is_one_word"]),
            "is_st": _flag(r["is_st"]),
            "theme": raw_theme,
            "theme_label": theme_label,
            "industry_label": industry_label,
            "reason": reason,
            "board": board,
            "board_label": "20cm" if is_20cm else ("30cm" if board == "bj" else "10cm"),
            "is_20cm": is_20cm,
            "is_cy20": code[:3] in _20CM_CY_PREFIXES,
        })
    return rows


@router.get("/themes/ladder")
def theme_ladder(
    date: str | None = Query(default=None),
    theme: str | None = Query(default=None),
    recent_days: int = Query(default=5, ge=2, le=20),
) -> dict:
    """强势题材梯队：左侧题材分类，右侧涨停个股梯队。"""
    db = get_database()
    target = resolve_date(db, date)
    if not target:
        return {
            "date": "", "available": False, "total_zt": 0, "active_themes": 0,
            "themes": [], "stocks": [], "selected_theme": theme or "全部",
        }
    items, active = _theme_rows(db, target, recent_days)
    stocks = _theme_stocks(db, target, active, theme)
    return {
        "date": target,
        "available": bool(items),
        "total_zt": sum(int(x["zt_count"]) for x in items if x["is_active"]),
        "active_themes": sum(1 for x in items if x["is_active"]),
        "themes": [item for item in items if item["is_active"]],
        "stocks": stocks,
        "selected_theme": theme or "全部",
    }


@router.get("/anchors")
def anchors(date: str | None = Query(default=None)) -> dict:
    db = get_database()
    target = resolve_date(db, date)
    if not target:
        return {"date": "", "available": False}
    market = db.query("SELECT * FROM market_daily WHERE date = ?", (target,))
    market_row = {} if market.empty else row_dict(market.iloc[0])
    history = db.query("SELECT * FROM anchor_history WHERE date = ? ORDER BY role, boards DESC", (target,))
    items, _active = _theme_rows(db, target, 5)

    # 锚定股名称/题材/涨幅：避免前端只看到代码
    codes: set[str] = set()
    for key in ("anchor_code", "prev_anchor_code"):
        value = str(market_row.get(key) or "").strip()
        if value:
            codes.add(value.zfill(6))
    if not history.empty:
        codes |= {str(c).zfill(6) for c in history["code"].tolist() if str(c).strip()}
    codes |= {
        str(item["leader_code"]).zfill(6)
        for item in items
        if item["is_active"] and item["leader_code"]
    }
    detail_map: dict[str, dict] = {}
    if codes:
        ph = ",".join("?" for _ in codes)
        details = db.query(
            f"SELECT code, name, theme, industry, pct_chg, is_zt, is_one_word "
            f"FROM stock_daily_features WHERE date = ? AND code IN ({ph})",
            (target, *sorted(codes)),
        )
        detail_map = {
            str(r["code"]).zfill(6): {
                "name": str(r["name"] or ""),
                "theme": str(r["theme"] or ""),
                "theme_label": _theme_label(r["theme"]),
                "pct_chg": _num(r["pct_chg"]),
                "is_one_word": _flag(r["is_one_word"]),
            }
            for _, r in details.iterrows()
        } if not details.empty else {}

    leaders = [
        {
            **item,
            "leader_name": detail_map.get(item["leader_code"], {}).get("name", ""),
            "leader_pct_chg": detail_map.get(item["leader_code"], {}).get("pct_chg"),
            "leader_is_20cm": str(item["leader_code"])[:3] in _20CM_PREFIXES,
        }
        for item in items
        if item["is_active"] and item["leader_code"]
    ][:12]

    def _enrich(code_value) -> dict:
        code = str(code_value or "").strip().zfill(6)
        return detail_map.get(code, {})

    anchor_code = str(market_row.get("anchor_code") or "").strip().zfill(6) if market_row.get("anchor_code") else ""
    prev_code = str(market_row.get("prev_anchor_code") or "").strip().zfill(6) if market_row.get("prev_anchor_code") else ""
    market_anchor = {
        "code": anchor_code,
        "name": _enrich(anchor_code).get("name", ""),
        "theme": _enrich(anchor_code).get("theme_label", ""),
        "pct_chg": _enrich(anchor_code).get("pct_chg"),
        "is_20cm": anchor_code[:3] in _20CM_PREFIXES,
        "is_one_word": _enrich(anchor_code).get("is_one_word", False),
        "boards": market_row.get("anchor_boards"),
        "state": market_row.get("anchor_state"),
        "is_zt": market_row.get("anchor_is_zt"),
        "broken": market_row.get("anchor_broken"),
        "ret": market_row.get("anchor_ret"),
        "prev_code": prev_code,
        "prev_name": _enrich(prev_code).get("name", ""),
        "prev_theme": _enrich(prev_code).get("theme_label", ""),
        "prev_state": market_row.get("prev_anchor_state"),
        "max_board_drop": market_row.get("max_board_drop"),
    }
    anchor_rows = records(history)
    for row in anchor_rows:
        detail = _enrich(row.get("code"))
        row.update({
            "name": detail.get("name", ""),
            "theme_label": detail.get("theme_label", ""),
            "pct_chg": detail.get("pct_chg"),
            "is_one_word": detail.get("is_one_word", False),
            "is_20cm": str(row.get("code") or "")[:3] in _20CM_PREFIXES,
        })
    return {
        "date": target,
        "available": not market.empty,
        "market_anchor": market_anchor,
        "anchors": anchor_rows,
        "theme_leaders": leaders,
    }


@router.get("/stocks/{code}")
def stock_detail(code: str, date: str | None = Query(default=None)) -> dict:
    db = get_database()
    target = resolve_date(db, date)
    code = normalize_code(code)
    if not target:
        return {"code": code, "date": "", "available": False}
    feature = db.query(
        "SELECT * FROM stock_daily_features WHERE date = ? AND code = ?", (target, code)
    )
    history = db.query(
        "SELECT * FROM stock_daily_features WHERE code = ? AND date <= ? ORDER BY date DESC LIMIT 30",
        (code, target),
    ).sort_values("date")
    if history.empty and feature.empty:
        return {"code": code, "date": target, "available": False, "history": []}
    row = {} if feature.empty else row_dict(feature.iloc[0])
    theme = row.get("theme")
    theme_row = {}
    if theme:
        tdf = db.query("SELECT * FROM theme_daily WHERE date = ? AND theme = ?", (target, theme))
        theme_row = {} if tdf.empty else row_dict(tdf.iloc[0])
    return {
        "code": code,
        "date": target,
        "available": not feature.empty,
        "stock": row,
        "theme": theme_row,
        "history": records(history),
    }
