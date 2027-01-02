"""市场情绪、regime、题材与锚定接口。"""

from __future__ import annotations

import re
from datetime import date as date_type, timedelta

import pandas as pd
from fastapi import APIRouter, HTTPException, Query

from qd.api.deps import get_database, resolve_date, resolve_live_date
from qd.api.serializers import loads, records, row_dict
from qd.chan import analyze_chan
from qd.features.theme_bars import build_theme_bars
from qd.learn.regime import compute_regime
from qd.store.repository import Repository
from qd.utils.calendar import now_cn
from qd.utils.symbols import board_of, normalize_code

router = APIRouter(prefix="/api", tags=["market"])

INDEX_NAMES = {
    "sh000001": "上证指数",
    "sz399001": "深证成指",
    "sz399006": "创业板指",
    "sh000688": "科创50",
    "sh000002": "上证A指",
    "sz399107": "深证A指",
    "sz399102": "创业板综指",
}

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


def _intraday_indices(db, target: str) -> list[dict]:
    """当日盘中指数最新 tick；非当日、缺表或查询失败返回空列表交给日线回退。"""
    if target != now_cn().date().isoformat():
        return []
    try:
        rows = db.query(
            "SELECT code, name, close, preclose, pct_chg FROM intraday_index "
            "WHERE date = ? AND ts = (SELECT MAX(ts) FROM intraday_index WHERE date = ?) "
            "AND code IN ('sh000001', 'sz399001', 'sz399006', 'sh000688')",
            (target, target),
        )
    except Exception:  # noqa: BLE001 - 缺表/查询失败静默回退 index_bars
        return []
    if rows is None or rows.empty:
        return []
    order = {code: index for index, code in enumerate(INDEX_NAMES)}
    items = []
    for _, row in rows.iterrows():
        code = str(row.get("code") or "")
        raw_name = row.get("name")
        name = "" if raw_name is None or pd.isna(raw_name) else str(raw_name).strip()
        items.append({
            "code": code,
            "name": name or INDEX_NAMES.get(code, ""),
            "close": row.get("close"),
            "pct_chg": row.get("pct_chg"),
            "amount": 0,
        })
    items.sort(key=lambda item: order.get(item["code"], len(order)))
    return items


def _bar_index_rows(frame) -> list[dict]:
    """把 index_bars 查询结果转成接口结构；日线无名称，统一用 INDEX_NAMES 兜底。"""
    return [
        {
            "code": str(row.get("code") or ""),
            "name": INDEX_NAMES.get(str(row.get("code") or ""), ""),
            "close": row.get("close"),
            "pct_chg": row.get("pct_chg"),
            "amount": row.get("amount"),
        }
        for _, row in frame.iterrows()
    ]


def _index_rows(db, target: str) -> list[dict]:
    """指数行：官方日线优先，其次当日盘中 tick，最后回退最近日线。"""
    bars = db.query(
        "SELECT date, code, close, preclose, pct_chg, amount FROM index_bars "
        "WHERE date = (SELECT max(date) FROM index_bars WHERE date <= ?) "
        "AND code IN ('sh000001', 'sz399001', 'sz399006', 'sh000688') "
        "ORDER BY CASE code WHEN 'sh000001' THEN 0 WHEN 'sz399001' THEN 1 "
        "WHEN 'sz399006' THEN 2 ELSE 3 END",
        (target,),
    )
    # 官方日线已覆盖 target 当天：以日线为准，收盘后不再显示盘中最后一条
    if not bars.empty and str(bars.iloc[0]["date"])[:10] == target:
        return _bar_index_rows(bars)
    rows = _intraday_indices(db, target)
    if rows:
        return rows
    return _bar_index_rows(bars)


_INDEX_CODE_RE = re.compile(r"^(sh|sz|bj)\d{6}$")


def _round4(value) -> float | None:
    number = _num(value)
    return None if number is None else round(number, 4)


def _max_index_date(db, table: str, code: str) -> str:
    """指定指数在某表的最大日期；缺表或无数据返回空串。"""
    try:
        frame = db.query(f"SELECT MAX(date) AS d FROM {table} WHERE code = ?", (code,))
    except Exception:  # noqa: BLE001 - 表缺失视为无数据
        return ""
    if frame is None or frame.empty:
        return ""
    value = frame.iloc[0]["d"]
    return "" if value is None or pd.isna(value) else str(value)[:10]


def _index_bar_row(
    day, open_value, high_value, low_value, close_value,
    preclose_value, pct_value, amount_value,
) -> dict:
    """单根指数 K 线；pct_chg 缺失时按 close/preclose 兜底，数值统一保留 4 位。"""
    close_num = _round4(close_value)
    preclose_num = _round4(preclose_value)
    pct_num = _round4(pct_value)
    if pct_num is None and close_num is not None and preclose_num:
        pct_num = round((close_num / preclose_num - 1) * 100, 4)
    return {
        "date": str(day)[:10],
        "open": _round4(open_value),
        "high": _round4(high_value),
        "low": _round4(low_value),
        "close": close_num,
        "preclose": preclose_num,
        "pct_chg": pct_num,
        "amount": _round4(amount_value),
    }


@router.get("/market/index/{code}/bars")
def index_bars_api(
    code: str,
    start: str | None = Query(default=None),
    end: str | None = Query(default=None),
    limit: int = Query(default=120, ge=1, le=500),
) -> dict:
    """单个指数日 K 序列；收盘前当日日线未落库时用盘中最新 tick 补一根。"""
    db = get_database()
    code = str(code or "").strip().lower()
    empty = {
        "code": code,
        "name": INDEX_NAMES.get(code, ""),
        "available": False,
        "start": "",
        "end": "",
        "source": "",
        "rows": [],
    }
    if not _INDEX_CODE_RE.match(code):
        return {**empty, "data_note": "指数代码格式应为 sh/sz/bj + 6 位数字"}

    if end:
        # 显式传入时严格按调用方区间，不被当日盘中数据替换
        end_day = _safe_day(end)
    else:
        # 默认取日线与盘中数据的最大日期，收盘前当日日线未落库也能看到盘中 K
        end_day = _safe_day(max(
            _max_index_date(db, "index_bars", code),
            _max_index_date(db, "intraday_index", code),
        ))
    if end and end_day is None:
        return {**empty, "data_note": "end 日期格式应为 YYYY-MM-DD"}
    if end_day is None:
        return {**empty, "data_note": "暂无该指数的日线或盘中数据"}
    end_text = end_day.isoformat()

    start_day = None
    if start:
        start_day = _safe_day(start)
        if start_day is None:
            return {**empty, "end": end_text, "data_note": "start 日期格式应为 YYYY-MM-DD"}

    cols = "date, open, high, low, close, preclose, pct_chg, amount"
    if start_day is not None:
        frame = db.query(
            f"SELECT {cols} FROM index_bars WHERE code = ? AND date BETWEEN ? AND ? "
            f"ORDER BY date",
            (code, start_day.isoformat(), end_text),
        )
    else:
        frame = db.query(
            f"SELECT {cols} FROM index_bars WHERE code = ? AND date <= ? "
            f"ORDER BY date DESC LIMIT ?",
            (code, end_text, int(limit)),
        )
        if not frame.empty:
            frame = frame.sort_values("date", kind="stable")

    rows = [
        _index_bar_row(
            r["date"], r["open"], r["high"], r["low"], r["close"],
            r["preclose"], r["pct_chg"], r["amount"],
        )
        for _, r in frame.iterrows()
    ]

    source = "official"
    today = now_cn().date().isoformat()
    if end_text == today and (start_day is None or start_day.isoformat() <= today):
        if not any(row["date"] == today for row in rows):
            tick = db.query(
                "SELECT open, close, preclose, pct_chg FROM intraday_index "
                "WHERE date = ? AND code = ? ORDER BY ts DESC LIMIT 1",
                (today, code),
            )
            if not tick.empty:
                last = tick.iloc[0]
                close_num = _num(last["close"])
                open_num = _num(last["open"])
                if open_num is None:
                    open_num = close_num
                if close_num is not None:
                    rows.append(_index_bar_row(
                        today, open_num,
                        max(open_num, close_num), min(open_num, close_num),
                        close_num, last["preclose"], last["pct_chg"], 0,
                    ))
                    source = "intraday"

    if not rows:
        return {
            **empty,
            "start": start_day.isoformat() if start_day else "",
            "end": end_text,
            "data_note": "该区间暂无指数日线数据",
        }

    return {
        "code": code,
        "name": INDEX_NAMES.get(code, ""),
        "available": True,
        "start": start_day.isoformat() if start_day else rows[0]["date"],
        "end": end_text,
        "source": source,
        "rows": rows,
    }


_INDEX_CHAN_SINCE = "2023-01-03"


@router.get("/market/index/{code}/chan")
def index_chan_api(
    code: str,
    end: str | None = Query(default=None),
) -> dict:
    """单个指数缠论全景：分型 → 笔 → 段 → 中枢/背驰/买卖点；异常统一降级。"""
    db = get_database()
    code = str(code or "").strip().lower()
    name = INDEX_NAMES.get(code, "")
    empty = {
        "code": code,
        "name": name,
        "start": "",
        "end": "",
        "available": False,
        "bar_count": 0,
        "algorithm": "chan_simplified",
        "version": "v2",
        "fractals": [],
        "strokes": [],
        "segments": [],
        "zhongshu": [],
        "trend": {},
        "divergences": [],
        "signals": [],
        "summary": {},
    }
    if not _INDEX_CODE_RE.match(code):
        return {**empty, "data_note": "指数代码格式应为 sh/sz/bj + 6 位数字"}

    try:
        if end:
            end_day = _safe_day(end)
            if end_day is None:
                return {**empty, "data_note": "end 日期格式应为 YYYY-MM-DD"}
        else:
            end_day = _safe_day(max(
                _max_index_date(db, "index_bars", code),
                _max_index_date(db, "intraday_index", code),
            ))
        if end_day is None:
            return {**empty, "data_note": "暂无该指数的日线或盘中数据"}
        end_text = end_day.isoformat()

        frame = db.query(
            "SELECT date, open, high, low, close FROM index_bars "
            "WHERE code = ? AND date >= ? AND date <= ? ORDER BY date",
            (code, _INDEX_CHAN_SINCE, end_text),
        )
        rows = [
            {
                "date": str(r["date"])[:10],
                "open": _num(r["open"]),
                "high": _num(r["high"]),
                "low": _num(r["low"]),
                "close": _num(r["close"]),
            }
            for _, r in frame.iterrows()
        ]

        # 收盘前当日日线未落库时，用盘中最新 tick 补一根，保证缠论看到当日
        today = now_cn().date().isoformat()
        if end_text == today and not any(row["date"] == today for row in rows):
            tick = db.query(
                "SELECT open, close FROM intraday_index "
                "WHERE date = ? AND code = ? ORDER BY ts DESC LIMIT 1",
                (today, code),
            )
            if not tick.empty:
                last = tick.iloc[0]
                close_num = _num(last["close"])
                open_num = _num(last["open"])
                if open_num is None:
                    open_num = close_num
                if close_num is not None and open_num is not None:
                    rows.append({
                        "date": today,
                        "open": open_num,
                        "high": max(open_num, close_num),
                        "low": min(open_num, close_num),
                        "close": close_num,
                    })

        if not rows:
            return {**empty, "end": end_text, "data_note": "该区间暂无指数日线数据"}

        analysis = analyze_chan(
            pd.DataFrame(rows),
            latest_context={"code": code, "name": name},
        )
        return {
            "code": code,
            "name": name,
            "start": rows[0]["date"],
            "end": rows[-1]["date"],
            "available": bool(analysis.get("available")),
            "bar_count": len(rows),
            "algorithm": "chan_simplified",
            "version": "v2",
            "fractals": analysis.get("fractals") or [],
            "strokes": analysis.get("strokes") or [],
            "segments": analysis.get("segments") or [],
            "zhongshu": analysis.get("zhongshu") or [],
            "trend": analysis.get("trend") or {},
            "divergences": analysis.get("divergences") or [],
            "signals": analysis.get("signals") or [],
            "summary": analysis.get("summary") or {},
        }
    except Exception:  # noqa: BLE001 - 接口约定：任何异常都降级为空结构
        return {**empty, "data_note": "指数缠论分析失败，暂不可用"}


@router.get("/market/cycle")
def market_cycle(date: str | None = Query(default=None)) -> dict:
    db = get_database()
    target = resolve_live_date(db, date)
    if not target:
        return {
            "date": "", "available": False, "stage": "混沌", "indices": _index_rows(db, ""),
        }
    df = db.query("SELECT * FROM market_daily WHERE date = ?", (target,))
    if df.empty:
        # 当日 market_daily 尚未生成（盘中 tick 场景）仍要返回指数，避免市场条空白
        return {
            "date": target,
            "available": False,
            "stage": "混沌",
            "indices": _index_rows(db, target),
        }
    market = row_dict(df.iloc[0])
    regime = _regime_row(db, target)
    index_rows = _index_rows(db, target)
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
        "indices": index_rows,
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


# ---------------------------------------------------------------------------
# 板块研究：六阶段周期 / 历史序列 / 轮动矩阵 / 龙头与补涨
# ---------------------------------------------------------------------------
# 阶段优先级：高潮 > 发酵 > 启动 > 分歧 > 退潮 > 冰点；数据不足仅在显式过滤时返回
_STAGE_PRIORITY = {"高潮": 0, "发酵": 1, "启动": 2, "分歧": 3, "退潮": 4, "冰点": 5, "数据不足": 6}
_ACTIVE_STAGES = ("发酵", "高潮", "分歧")
_INSUFFICIENT = "数据不足"


def _active_concept_codes(db) -> set[str]:
    """启用的概念板块代码；注册表缺失/为空时返回空集（表示不过滤）。"""
    try:
        rows = db.query("SELECT theme_code FROM theme_registry WHERE is_active = TRUE")
    except Exception:  # noqa: BLE001 - 注册表缺失时退回不过滤
        return set()
    if rows is None or rows.empty:
        return set()
    return {str(code).strip() for code in rows["theme_code"].tolist() if str(code).strip()}


@router.get("/themes/cycle")
def theme_cycle(
    date: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    stage: str | None = Query(default=None),
) -> dict:
    """活跃概念板块的六阶段周期列表。"""
    db = get_database()
    target = resolve_date(db, date)
    if not target:
        return {
            "date": "", "available": False, "themes": [], "stage_counts": {},
            "concept_regime": None, "concept_mainline_theme": None,
            "concept_rotation_flag": False,
        }

    market = db.query(
        "SELECT concept_regime, concept_mainline_theme, concept_rotation_flag "
        "FROM market_daily WHERE date = ?",
        (target,),
    )
    market_row = {} if market.empty else row_dict(market.iloc[0])

    def _empty() -> dict:
        return {
            "date": target,
            "available": False,
            "concept_regime": market_row.get("concept_regime"),
            "concept_mainline_theme": market_row.get("concept_mainline_theme"),
            "concept_rotation_flag": _flag(market_row.get("concept_rotation_flag")),
            "stage_counts": {},
            "themes": [],
        }

    df = db.query(
        "SELECT * FROM theme_daily WHERE date = ? AND theme_source = 'concept' "
        "ORDER BY heat DESC",
        (target,),
    )
    if df.empty:
        return _empty()
    active_codes = _active_concept_codes(db)
    if active_codes:
        df = df[df["theme_code"].fillna("").astype(str).isin(active_codes)].reset_index(drop=True)
    if df.empty:
        return _empty()

    wanted_stage = str(stage or "").strip()
    items: list[dict] = []
    for _, r in df.iterrows():
        theme = str(r["theme"] or "")
        if not theme:
            continue
        zt_count = _int(r["zt_count"])
        heat_pct = _num(r["heat_pct"])
        cycle_stage = str(r["cycle_stage"] or _INSUFFICIENT)
        # 只保留可研究/可交易的活跃板块；数据不足仅允许显式查询时返回
        is_active = bool(
            zt_count >= 2
            or (heat_pct is not None and heat_pct >= 0.6)
            or cycle_stage in _ACTIVE_STAGES
        )
        if not is_active:
            continue
        if cycle_stage == _INSUFFICIENT and wanted_stage != _INSUFFICIENT:
            continue
        code = str(r["theme_code"] or "")
        leader_code = normalize_code(r["leader_code"]) if r["leader_code"] else ""
        items.append({
            "theme": theme,
            "theme_code": code,
            "label": _theme_label(theme),
            "cycle_stage": cycle_stage,
            "raw_cycle_stage": str(r["raw_cycle_stage"] or cycle_stage)
            if "raw_cycle_stage" in r.index else cycle_stage,
            "cycle_score": _num(r["cycle_score"]),
            "cycle_days": _int(r["cycle_days"]),
            "confidence": _num(r["confidence"]),
            "heat": _num(r["heat"]),
            "heat_pct": heat_pct,
            "zt_count": zt_count,
            "max_board": _int(r["max_board"]),
            "zt_1_ratio": _num(r["zt_1_ratio"]),
            "theme_days": _int(r["theme_days"]),
            "theme_state": str(r["theme_state"] or ""),
            "leader_code": leader_code,
            "leader_boards": _int(r["leader_boards"]),
            "leader_state": str(r["leader_state"] or ""),
            "assist_count": _int(r["assist_count"]),
            "catch_up_count": _int(r["catch_up_count"]),
            "rs_5d": _num(r["rs_5d"]),
            "rs_10d": _num(r["rs_10d"]),
            "rs_20d": _num(r["rs_20d"]),
            "index_pct": _num(r["index_pct"]),
            "breadth_up": _int(r["breadth_up"]),
            "breadth_down": _int(r["breadth_down"]),
            "theme_amount": _num(r["theme_amount"]),
            "evidence": loads(r["evidence_json"], {}),
        })

    stage_counts: dict[str, int] = {}
    for item in items:
        name = item["cycle_stage"]
        stage_counts[name] = stage_counts.get(name, 0) + 1

    if wanted_stage:
        items = [item for item in items if item["cycle_stage"] == wanted_stage]

    items.sort(
        key=lambda item: (
            _STAGE_PRIORITY.get(item["cycle_stage"], 9),
            -(item["cycle_score"] or 0.0),
            -(item["heat"] or 0.0),
        )
    )
    items = items[:limit]

    # 只补充最终返回板块的龙头名称/涨幅，避免整表扫描
    leader_codes = {
        item["leader_code"].zfill(6) for item in items if item["leader_code"]
    }
    leader_map: dict[str, dict] = {}
    if leader_codes:
        ph = ",".join("?" for _ in leader_codes)
        details = db.query(
            f"SELECT code, name, pct_chg FROM stock_daily_features "
            f"WHERE date = ? AND code IN ({ph})",
            (target, *sorted(leader_codes)),
        )
        if not details.empty:
            leader_map = {
                str(r["code"]).zfill(6): {
                    "name": str(r["name"] or ""),
                    "pct_chg": _num(r["pct_chg"]),
                }
                for _, r in details.iterrows()
            }
    for item in items:
        detail = leader_map.get(item["leader_code"].zfill(6), {})
        item["leader_name"] = detail.get("name", "")
        item["leader_pct_chg"] = detail.get("pct_chg")

    return {
        "date": target,
        "available": bool(items),
        "concept_regime": market_row.get("concept_regime"),
        "concept_mainline_theme": market_row.get("concept_mainline_theme"),
        "concept_rotation_flag": _flag(market_row.get("concept_rotation_flag")),
        "stage_counts": stage_counts,
        "themes": items,
    }


@router.get("/themes/rotation")
def theme_rotation(
    date: str | None = Query(default=None),
    window: int = Query(default=20, ge=5, le=60),
    limit: int = Query(default=20, ge=5, le=40),
) -> dict:
    """Top 板块 × 最近 N 个交易日的阶段/热度/涨停矩阵。"""
    db = get_database()
    target = resolve_date(db, date)
    if not target:
        return {
            "date": "", "available": False, "window": window,
            "dates": [], "themes": [], "cells": [],
        }

    recent = db.query(
        "SELECT DISTINCT date FROM market_daily WHERE date <= ? "
        "ORDER BY date DESC LIMIT ?",
        (target, window),
    )
    dates = sorted(str(v)[:10] for v in recent["date"].tolist()) if not recent.empty else []
    if not dates:
        return {
            "date": target, "available": False, "window": window,
            "dates": [], "themes": [], "cells": [],
        }

    ph = ",".join("?" for _ in dates)
    df = db.query(
        f"SELECT date, theme, theme_code, cycle_stage, cycle_score, cycle_days, "
        f"heat, heat_pct, zt_count, max_board FROM theme_daily "
        f"WHERE theme_source = 'concept' AND date IN ({ph}) "
        f"ORDER BY date",
        tuple(dates),
    )
    if df.empty:
        return {
            "date": target, "available": False, "window": window,
            "dates": dates, "themes": [], "cells": [],
        }
    active_codes = _active_concept_codes(db)
    if active_codes:
        df = df[df["theme_code"].fillna("").astype(str).isin(active_codes)].reset_index(drop=True)
    if df.empty:
        return {
            "date": target, "available": False, "window": window,
            "dates": dates, "themes": [], "cells": [],
        }

    groups: dict[str, dict] = {}
    for _, r in df.iterrows():
        theme = str(r["theme"] or "")
        if not theme:
            continue
        code = str(r["theme_code"] or "")
        key = code or theme
        group = groups.get(key)
        if group is None:
            group = {
                "theme": theme,
                "theme_code": code,
                "zt_sum": 0,
                "max_heat": 0.0,
                "current": None,
            }
            groups[key] = group
        group["zt_sum"] += _int(r["zt_count"])
        group["max_heat"] = max(group["max_heat"], _num(r["heat"]) or 0.0)
        # df 已按日期升序，最后写入的即最新一日
        group["current"] = r
        group["label"] = _theme_label(theme)

    ranked = sorted(
        groups.items(),
        key=lambda pair: (
            0 if str(pair[1]["current"]["cycle_stage"] or "") in (
                "高潮", "发酵", "启动", "分歧"
            ) else 1,
            -(pair[1]["zt_sum"] + pair[1]["max_heat"]),
            -pair[1]["max_heat"],
        ),
    )[:limit]
    selected_keys = {key for key, _ in ranked}
    order = {key: index for index, (key, _) in enumerate(ranked)}

    themes = []
    for key, group in ranked:
        current = group["current"]
        themes.append({
            "theme": group["theme"],
            "theme_code": group["theme_code"],
            "label": group["label"],
            "current_stage": str(current["cycle_stage"] or _INSUFFICIENT),
            "current_heat": _num(current["heat"]),
            "current_zt": _int(current["zt_count"]),
            "stage_days": _int(current["cycle_days"]),
        })

    cells = []
    for _, r in df.iterrows():
        theme = str(r["theme"] or "")
        code = str(r["theme_code"] or "")
        key = code or theme
        if key not in selected_keys:
            continue
        cells.append({
            "date": str(r["date"])[:10],
            "theme": theme,
            "theme_code": code,
            "cycle_stage": str(r["cycle_stage"] or _INSUFFICIENT),
            "heat": _num(r["heat"]),
            "heat_pct": _num(r["heat_pct"]),
            "zt_count": _int(r["zt_count"]),
            "max_board": _int(r["max_board"]),
        })
    cells.sort(key=lambda item: (item["date"], order.get(item["theme_code"] or item["theme"], 0)))

    return {
        "date": target,
        "available": bool(themes),
        "window": window,
        "dates": dates,
        "themes": themes,
        "cells": cells,
    }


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


def _safe_day(value: str | None) -> date_type | None:
    text = str(value or "").strip()[:10]
    if not text:
        return None
    try:
        return date_type.fromisoformat(text)
    except ValueError:
        return None


def _clamp_calendar(db, start: str, end: str) -> tuple[str, str]:
    """用交易日历把区间夹到实际覆盖范围，日历为空时原样返回。"""
    try:
        cal = db.query("SELECT MIN(date) AS first, MAX(date) AS last FROM trade_calendar")
    except Exception:  # noqa: BLE001 - 表缺失时不做夹取
        return start, end
    if cal.empty:
        return start, end
    first = str(cal.iloc[0]["first"] or "")[:10]
    last = str(cal.iloc[0]["last"] or "")[:10]
    if first and start < first:
        start = first
    if last and end > last:
        end = last
    return start, end


def _resolve_concept_theme(db, theme: str) -> tuple[str, str] | None:
    """把板块名称或代码解析为 (名称, 代码)；未知板块返回 None。"""
    text = str(theme or "").strip()
    if not text:
        return None
    df = db.query(
        "SELECT theme, theme_code FROM theme_daily "
        "WHERE theme = ? OR theme_code = ? "
        "ORDER BY (theme_source = 'concept') DESC, date DESC LIMIT 1",
        (text, text),
    )
    if not df.empty:
        row = df.iloc[0]
        return _clean_theme_name(row["theme"] or text), str(row["theme_code"] or "")
    try:
        registry = db.query(
            "SELECT theme_name, theme_code FROM theme_registry "
            "WHERE theme_name = ? OR theme_code = ? LIMIT 1",
            (text, text),
        )
    except Exception:  # noqa: BLE001 - 注册表缺失时继续用 membership 兜底
        registry = pd.DataFrame()
    if not registry.empty:
        row = registry.iloc[0]
        return str(row["theme_name"] or text), str(row["theme_code"] or "")
    try:
        membership = db.query(
            "SELECT theme_name, theme_code FROM stock_theme_membership "
            "WHERE theme_name = ? OR theme_code = ? LIMIT 1",
            (text, text),
        )
    except Exception:  # noqa: BLE001 - 表缺失时视为未知板块
        membership = pd.DataFrame()
    if not membership.empty:
        row = membership.iloc[0]
        return str(row["theme_name"] or text), str(row["theme_code"] or "")
    return None


@router.get("/themes/{theme}/history")
def theme_history(
    theme: str,
    start: str | None = Query(default=None),
    end: str | None = Query(default=None),
    limit: int = Query(default=120, ge=1, le=500),
) -> dict:
    """单个概念板块的阶段/热度/指数/涨停序列。"""
    db = get_database()
    resolved = _resolve_concept_theme(db, theme)
    if resolved is None:
        raise HTTPException(status_code=404, detail=f"未知板块 {theme}")
    name, code = resolved

    target = resolve_date(db, None)
    end_day = _safe_day(end) if end else (_safe_day(target) or None)
    if end and end_day is None:
        raise HTTPException(status_code=400, detail="end 日期格式应为 YYYY-MM-DD")
    if end_day is None:
        return {
            "theme": name, "theme_code": code, "available": False,
            "start": "", "end": "", "rows": [], "market_index": [],
        }
    start_day = _safe_day(start) if start else None
    if start and start_day is None:
        raise HTTPException(status_code=400, detail="start 日期格式应为 YYYY-MM-DD")
    if start_day is None:
        start_day = end_day - timedelta(days=180)

    start_text, end_text = _clamp_calendar(db, start_day.isoformat(), end_day.isoformat())
    if start_text > end_text:
        return {
            "theme": name, "theme_code": code, "available": False,
            "start": start_text, "end": end_text, "rows": [], "market_index": [],
        }

    if code:
        df = db.query(
            "SELECT * FROM theme_daily WHERE (theme = ? OR theme_code = ?) "
            "AND theme_source = 'concept' AND date BETWEEN ? AND ? "
            "ORDER BY date DESC LIMIT ?",
            (name, code, start_text, end_text, limit),
        )
    else:
        df = db.query(
            "SELECT * FROM theme_daily WHERE theme = ? "
            "AND theme_source = 'concept' AND date BETWEEN ? AND ? "
            "ORDER BY date DESC LIMIT ?",
            (name, start_text, end_text, limit),
        )

    if df.empty:
        rows: list[dict] = []
    else:
        df = df.sort_values("date", kind="stable")
        rows = [
            {
                "date": str(r["date"])[:10],
                "cycle_stage": str(r["cycle_stage"] or _INSUFFICIENT),
                "cycle_score": _num(r["cycle_score"]),
                "cycle_days": _int(r["cycle_days"]),
                "heat": _num(r["heat"]),
                "heat_pct": _num(r["heat_pct"]),
                "zt_count": _int(r["zt_count"]),
                "max_board": _int(r["max_board"]),
                "leader_code": normalize_code(r["leader_code"]) if r["leader_code"] else "",
                "leader_boards": _int(r["leader_boards"]),
                "rs_5d": _num(r["rs_5d"]),
                "rs_10d": _num(r["rs_10d"]),
                "rs_20d": _num(r["rs_20d"]),
                "index_close": _num(r["index_close"]),
                "index_pct": _num(r["index_pct"]),
                "theme_state": str(r["theme_state"] or ""),
            }
            for _, r in df.iterrows()
        ]
        name = str(df.iloc[-1]["theme"] or name)
        code = str(df.iloc[-1]["theme_code"] or code)

    index_df = db.query(
        "SELECT date, close FROM index_bars WHERE code = 'sh000001' "
        "AND date BETWEEN ? AND ? ORDER BY date",
        (start_text, end_text),
    )
    market_index = [
        {"date": str(r["date"])[:10], "close": _num(r["close"])}
        for _, r in index_df.iterrows()
    ]

    return {
        "theme": name,
        "theme_code": code,
        "available": bool(rows),
        "start": start_text,
        "end": end_text,
        "rows": rows,
        "market_index": market_index,
    }


@router.get("/themes/{theme}/bars")
def theme_bars(
    theme: str,
    start: str | None = Query(default=None),
    end: str | None = Query(default=None),
) -> dict:
    """主线分组板块指数 K 线：官方指数优先，缺失时按复盘分类成员等权合成。"""
    return build_theme_bars(get_database(), theme, start, end)


def _theme_member_codes(db, name: str, code: str) -> list[str]:
    """优先取 membership 成员；无成员时返回空，由个股特征兜底。"""
    try:
        if code:
            mem = db.query(
                "SELECT DISTINCT code FROM stock_theme_membership "
                "WHERE theme_code = ? OR theme_name = ?",
                (code, name),
            )
        else:
            mem = db.query(
                "SELECT DISTINCT code FROM stock_theme_membership WHERE theme_name = ?",
                (name,),
            )
    except Exception:  # noqa: BLE001 - 表缺失时走个股特征兜底
        return []
    if mem.empty:
        return []
    codes = [str(v).strip() for v in mem["code"].tolist()]
    return sorted({c.zfill(6) if c.isdigit() else c for c in codes if c})


def _ret5_map(db, codes: list[str], target: str) -> dict[str, float | None]:
    """按最近 6 个交易日收盘价计算近 5 日涨幅（小数）。"""
    if not codes:
        return {}
    ph = ",".join("?" for _ in codes)
    df = db.query(
        f"SELECT code, date, close FROM stock_daily_features "
        f"WHERE code IN ({ph}) AND date <= ? ORDER BY code, date DESC",
        (*codes, target),
    )
    if df.empty:
        return {}
    out: dict[str, float | None] = {}
    for code, group in df.groupby("code", sort=False):
        closes = []
        for value in group["close"].tolist():
            number = _num(value)
            if number is not None and number > 0:
                closes.append(number)
            if len(closes) >= 6:
                break
        if len(closes) < 2:
            out[str(code)] = None
        else:
            out[str(code)] = closes[0] / closes[-1] - 1.0
    return out


def _chan_summary(db, code: str, target: str) -> dict | None:
    """个股基础缠论摘要；异常或数据不足时返回 None，不影响主接口。"""
    try:
        from qd.chan import analyze_chan

        bars = db.query(
            "SELECT date, open, high, low, close FROM daily_bars "
            "WHERE code = ? AND date >= '2023-01-01' AND date <= ? ORDER BY date",
            (code, target),
        )
        if bars.empty:
            return None
        analysis = analyze_chan(bars)
    except Exception:  # noqa: BLE001 - 缠论失败只降级为空
        return None
    summary = analysis.get("summary") if isinstance(analysis, dict) else None
    if not isinstance(summary, dict):
        return None
    return {
        "bias": summary.get("bias"),
        "label": summary.get("label"),
        "confidence": summary.get("confidence"),
        "reasons": summary.get("reasons") or [],
    }


@router.get("/themes/{theme}/stocks")
def theme_stocks(
    theme: str,
    date: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    with_chan: bool = Query(default=False),
) -> dict:
    """板块内龙头、连板梯队与低位补涨候选。"""
    db = get_database()
    target = resolve_date(db, date)
    resolved = _resolve_concept_theme(db, theme)
    if resolved is None:
        raise HTTPException(status_code=404, detail=f"未知板块 {theme}")
    name, code = resolved
    empty = {
        "date": target or "",
        "theme": name,
        "theme_code": code,
        "available": False,
        "leader": None,
        "ladder": [],
        "catch_up": [],
    }
    if not target:
        return empty

    codes = _theme_member_codes(db, name, code)
    columns = (
        "code, name, close, pct_chg, boards, amount, is_zt, is_one_word, is_st, "
        "theme, industry, theme_primary"
    )
    if codes:
        ph = ",".join("?" for _ in codes)
        features = db.query(
            f"SELECT {columns} FROM stock_daily_features "
            f"WHERE date = ? AND code IN ({ph}) ORDER BY boards DESC, amount DESC",
            (target, *codes),
        )
    else:
        features = db.query(
            f"SELECT {columns} FROM stock_daily_features "
            f"WHERE date = ? AND (theme_primary = ? OR theme = ?) "
            f"ORDER BY boards DESC, amount DESC",
            (target, name, name),
        )
    if features.empty:
        return empty

    rows: list[dict] = []
    for _, r in features.iterrows():
        stock_code = str(r["code"]).zfill(6)
        rows.append({
            "code": stock_code,
            "name": str(r["name"] or ""),
            "close": _num(r["close"]),
            "pct_chg": _num(r["pct_chg"]),
            "boards": _int(r["boards"]),
            "amount": _num(r["amount"]),
            "is_zt": _flag(r["is_zt"]),
            "is_one_word": _flag(r["is_one_word"]),
            "is_st": _flag(r["is_st"]),
            "theme": str(r["theme"] or ""),
            "industry": str(r["industry"] or ""),
            "theme_primary": str(r["theme_primary"] or ""),
            "is_20cm": stock_code[:3] in _20CM_PREFIXES,
        })
    by_code = {row["code"]: row for row in rows}

    # 龙头：优先 theme_daily 记录的龙头，其次第一只涨停（板数/成交额排序）
    theme_row = db.query(
        "SELECT leader_code, leader_boards, leader_state FROM theme_daily "
        "WHERE date = ? AND theme_source = 'concept' AND (theme = ? OR theme_code = ?) "
        "ORDER BY heat DESC LIMIT 1",
        (target, name, code),
    )
    leader_code = ""
    if not theme_row.empty and theme_row.iloc[0]["leader_code"]:
        leader_code = normalize_code(theme_row.iloc[0]["leader_code"])
    if leader_code and leader_code not in by_code:
        leader_code = ""
    if not leader_code:
        zt_rows = [row for row in rows if row["is_zt"]]
        if zt_rows:
            leader_code = zt_rows[0]["code"]

    ladder = [
        {
            "code": row["code"],
            "name": row["name"],
            "boards": row["boards"],
            "pct_chg": row["pct_chg"],
            "amount": row["amount"],
            "is_20cm": row["is_20cm"],
        }
        for row in sorted(
            (row for row in rows if row["is_zt"]),
            key=lambda row: (-row["boards"], -(row["amount"] or 0.0)),
        )[:30]
    ]

    candidates = [
        row for row in rows
        if row["boards"] <= 2
        and (row["pct_chg"] or 0.0) >= 3
        and row["code"] != leader_code
        and not row["is_st"]
        and not row["is_one_word"]
    ]
    ret5 = _ret5_map(
        db,
        sorted({row["code"] for row in candidates} | ({leader_code} if leader_code else set())),
        target,
    )
    leader_ret5 = ret5.get(leader_code) if leader_code else None
    catch_up: list[dict] = []
    for row in candidates:
        stock_ret5 = ret5.get(row["code"])
        gap = None
        if leader_ret5 is not None and stock_ret5 is not None:
            gap = leader_ret5 - stock_ret5
        catch_up.append({
            "code": row["code"],
            "name": row["name"],
            "boards": row["boards"],
            "pct_chg": row["pct_chg"],
            "gap": gap,
            "ret5": stock_ret5,
            "is_20cm": row["is_20cm"],
            "chan_summary": None,
        })
    catch_up.sort(key=lambda item: (item["gap"] is None, -(item["gap"] or 0.0)))
    catch_up = catch_up[:limit]

    leader = None
    if leader_code:
        base = by_code.get(leader_code, {})
        leader = {
            "code": leader_code,
            "name": base.get("name", ""),
            "boards": base.get("boards", 0),
            "pct_chg": base.get("pct_chg"),
            "amount": base.get("amount"),
            "chan_summary": None,
        }

    if with_chan:
        if leader is not None:
            leader["chan_summary"] = _chan_summary(db, leader["code"], target)
        for item in catch_up[:2]:
            item["chan_summary"] = _chan_summary(db, item["code"], target)

    return {
        "date": target,
        "theme": name,
        "theme_code": code,
        "available": True,
        "leader": leader,
        "ladder": ladder,
        "catch_up": catch_up,
    }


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


def _clean_theme_name(value) -> str:
    """概念题材使用“名称#板块代码”命名空间，展示/成员查询时去掉代码后缀。"""
    text = str(value or "").strip()
    return text.split("#", 1)[0] if "#" in text else text


def _theme_label(value) -> str:
    text = _clean_theme_name(value)
    text = re.sub(r"^[A-Z]\d{2}", "", text)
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
