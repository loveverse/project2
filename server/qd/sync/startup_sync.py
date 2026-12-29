"""启动自检：扫描全链路数据缺口并按固定顺序后台回补。

设计要点：
- 检测只读：日线覆盖率复用 ``qd.api.routes_data._coverage_report`` 的口径（阈值 0.99、
  分母按上市/退市日过滤），复权因子按 ``(code, date)`` 缺失对统计，派生表按日历缺日统计；
- 回补固定顺序：日历 → 股票列表 → 日线 → 复权因子 → 指数 → 情绪池 → 派生特征 →
  题材链路 → 次日计划；涨停原因由题材链路第一步负责，避免同区间重复拉取；
  单步失败只落状态并继续，整轮标 ``partial``；
- 可中断：日线/复权因子/情绪的批次循环接受 ``should_stop``，在步骤内被停止时整轮标
  ``cancelled``，已写入数据保留；
- 长步骤的批次进度通过 ``progress`` 转成 ``{stage, done, total, message}`` 上报并落
  ``sync_state``，数据抽屉能看到“日线 批次 3/55”这类粒度；
- 单飞：``claim_startup_lock`` 用 ``sync_state['startup_sync']`` 的 ``running`` + 6 小时
  超时占位，运行中重复触发直接返回 False；
- 所有外部依赖（``daily_sync``/``history_sync``/``feature_build``/``scheduler``/
  ``planner``）都在函数内惰性导入并按模块属性调用，测试可整体打桩，
  自检本身不直接发起任何网络请求。
"""

from __future__ import annotations

import datetime as dt
import json
from typing import Any, Callable

from qd.logging import get_logger
from qd.store.db import Database
from qd.utils.calendar import now_cn

log = get_logger("sync.startup")

# 回补窗口默认起点；可被 cfg["startup_sync"]["start"] 覆盖
DEFAULT_START = "2023-01-01"
# 日历回补区间起点：覆盖 2023 窗口前的指数与池子回看
CALENDAR_START = "2020-01-01"
# 派生表：启动自检要求日历区间内每日都有行
FEATURE_TABLES = ("market_daily", "stock_daily_features", "theme_strength_daily")
STATE_KEY = "startup_sync"
LOCK_HOURS = 6


def _now_text() -> str:
    return now_cn().strftime("%Y-%m-%d %H:%M:%S")


def _parse_time(value: str) -> dt.datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    for pattern in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(text[:19], pattern)
        except ValueError:
            continue
    return None


def _section(cfg: dict | None) -> dict:
    value = (cfg or {}).get("startup_sync")
    return value if isinstance(value, dict) else {}


def _window_start(cfg: dict | None) -> str:
    return str(_section(cfg).get("start") or DEFAULT_START)[:10]


def _calendar_days(db: Database, start: str, end: str) -> list[str]:
    try:
        df = db.query(
            "SELECT date FROM trade_calendar WHERE date BETWEEN ? AND ? ORDER BY date",
            (start, end),
        )
    except Exception:  # noqa: BLE001 - 空库首次启动时日历表可能尚未创建
        return []
    return [] if df.empty else [str(d)[:10] for d in df["date"].tolist()]


def _table_days(
    db: Database, table: str, start: str | None = None, end: str | None = None
) -> set[str]:
    sql = f"SELECT DISTINCT date FROM {table}"
    params: tuple = ()
    if start and end:
        sql += " WHERE date BETWEEN ? AND ?"
        params = (start, end)
    try:
        df = db.query(sql, params)
    except Exception:  # noqa: BLE001 - 空库可能尚无该表，按无数据处理
        return set()
    return set() if df.empty else {str(d)[:10] for d in df["date"].tolist()}


def _missing_factor_stats(db: Database, start: str, end: str) -> tuple[int, str]:
    """复权因子缺失对计数与最早缺失日期；口径与 sync_adj_factors 的“已完成”一致。"""
    try:
        df = db.query(
            "SELECT COUNT(*) AS n, MIN(b.date) AS first_date "
            "FROM daily_bars b LEFT JOIN adj_factors a ON a.code = b.code AND a.date = b.date "
            "WHERE b.date BETWEEN ? AND ? "
            "AND (a.code IS NULL OR a.quality = 'failed' OR a.factor IS NULL)",
            (start, end),
        )
    except Exception:  # noqa: BLE001 - 空库或无因子表时不判因子缺口
        return 0, ""
    if df.empty:
        return 0, ""
    count = int(df.iloc[0]["n"] or 0)
    first = df.iloc[0]["first_date"]
    first_text = "" if first is None or first != first else str(first)[:10]
    return count, first_text


def _feature_missing_days(db: Database, calendar_days: list[str]) -> list[str]:
    missing: set[str] = set()
    for table in FEATURE_TABLES:
        have = _table_days(db, table)
        missing |= {day for day in calendar_days if day not in have}
    return sorted(missing)


def detect_gaps(db: Database, cfg: dict | None = None) -> dict:
    """只读扫描全链路缺口：日线覆盖、复权因子缺失对、派生表缺日。

    窗口为 ``cfg["startup_sync"]["start"]``（默认 2023-01-01）→ 最近已收盘交易日；
    空库或日历缺失时直接判有缺口，交给后续步骤建库补齐。
    """
    start = _window_start(cfg)
    from qd.sync import daily_sync as ds

    calendar = _calendar_days(db, "1900-01-01", "2999-12-31")
    target = str(ds.latest_trade_date(calendar))[:10]
    window_start = min(start, target)
    if not calendar or db.count("daily_bars") == 0:
        log.info("启动自检：无日线或交易日历，按全窗口 %s → %s 处理", window_start, target)
        return {
            "target": target,
            "daily_days": [],
            "factor_missing_pairs": 0,
            "feature_days": [],
            "min_date": window_start,
            "has_gap": True,
        }

    # 覆盖率口径统一复用数据抽屉的报表，避免两套阈值/分母
    from qd.api.routes_data import _coverage_report

    report = _coverage_report(db, window_start, target)
    calendar_days = _calendar_days(db, window_start, target)
    bar_days = _table_days(db, "daily_bars", window_start, target)
    # 整日缺失：日历内有该交易日但一行日线都没有，覆盖率报表分母可能为 0 而不报坏日
    daily_days = {day for day in calendar_days if day not in bar_days}
    daily_days |= {str(row["date"])[:10] for row in report.get("bad_days") or []}
    daily_days_sorted = sorted(daily_days)

    factor_pairs, factor_first = _missing_factor_stats(db, window_start, target)
    feature_days = _feature_missing_days(db, calendar_days)
    # 指数/池/特征/题材这些按区间回补的步骤只认日线与派生表缺口：
    # 复权因子是 (股票, 交易日) 级缺口，由因子步骤单独补齐，不能把区间起点拖回 2023 年
    span_firsts = [day for day in (*daily_days_sorted, *feature_days) if day]
    return {
        "target": target,
        "daily_days": daily_days_sorted,
        "factor_missing_pairs": factor_pairs,
        "factor_min_date": factor_first,
        "feature_days": feature_days,
        "min_date": min(span_firsts) if span_firsts else "",
        "has_gap": bool(daily_days_sorted or factor_pairs or feature_days),
    }


def _state(
    status: str,
    stage: str,
    done: int,
    total: int,
    message: str,
    started_at: str,
    finished_at: str = "",
    error: str = "",
) -> dict:
    return {
        "status": status,
        "stage": stage,
        "done": int(done),
        "total": int(total),
        "message": message,
        "started_at": started_at,
        "finished_at": finished_at,
        "error": error,
    }


def _save_state(db: Database, state: dict) -> None:
    db.set_state(
        STATE_KEY,
        json.dumps(state, ensure_ascii=False),
        state.get("finished_at") or _now_text(),
    )


def _emit(db: Database, progress: Callable[[dict], None] | None, state: dict) -> None:
    _save_state(db, state)
    if progress is not None:
        progress({
            "stage": state["stage"],
            "done": state["done"],
            "total": state["total"],
            "message": state["message"],
        })


def _step_calendar(db: Database, target: str) -> dict:
    """仅当目标日不在日历内时补齐，避免每次启动重复拉取整段日历。"""
    from qd.sync import history_sync as hs

    try:
        exists = db.query("SELECT date FROM trade_calendar WHERE date = ?", (target,))
    except Exception:  # noqa: BLE001 - 空库首次启动时日历表可能尚未创建
        exists = None
    if exists is not None and not exists.empty:
        return {"skipped": True, "reason": "目标日已在交易日历内"}
    end = f"{target[:4]}-12-31"
    return {"start": CALENDAR_START, "end": end, "written": hs.sync_calendar(db, CALENDAR_START, end)}


def _basic_stale(db: Database) -> bool:
    try:
        df = db.query("SELECT updated_at FROM sync_state WHERE key = 'basic_sync'")
    except Exception:  # noqa: BLE001 - 无状态表时按过期处理
        return True
    if df.empty or not df.iloc[0]["updated_at"]:
        return True
    stamp = _parse_time(str(df.iloc[0]["updated_at"]))
    if stamp is None:
        return True
    return (now_cn().replace(tzinfo=None) - stamp) > dt.timedelta(days=1)


def _step_basic(db: Database) -> dict:
    """股票列表为空或距上次同步超过 1 天时刷新。"""
    from qd.sync import history_sync as hs

    if db.count("stock_basic") and not _basic_stale(db):
        return {"skipped": True, "reason": "股票列表 1 天内已同步"}
    return {"written": hs.sync_basic(db)}


def _step_daily(
    db: Database,
    cfg: dict,
    start: str,
    target: str,
    progress: Callable[[dict], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> dict:
    """日线缺口回补；完成后按缺失代码把目标日再精修一次。

    批次间被停止时直接返回 ``{"stopped": True}``，不再触发目标日精修。
    """
    from qd.sync import daily_sync as ds
    from qd.sync import history_sync as hs

    section = _section(cfg)
    result = hs.sync_history(
        db, start, target,
        batch_codes=int(section.get("batch_codes") or 100),
        workers=int(section.get("workers") or 8),
        progress=progress,
        should_stop=should_stop,
    )
    if isinstance(result, dict):
        if result.get("stopped"):
            return {"written": int(result.get("written") or 0), "stopped": True}
        written = int(result.get("written") or 0)
    else:
        written = int(result or 0)
    repaired = ds.repair_day_gaps(db, target)
    return {"written": written, "repaired": repaired}


def _step_adj_factors(
    db: Database,
    cfg: dict,
    start: str,
    target: str,
    progress: Callable[[dict], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> dict:
    """复权因子按缺失对回补，与日线同轮完成“因子联动”。"""
    from qd.sync import history_sync as hs

    section = _section(cfg)
    return hs.sync_adj_factors(
        db, start, target,
        batch_codes=int(section.get("batch_codes") or 100),
        workers=int(section.get("workers") or 8),
        progress=progress,
        should_stop=should_stop,
    )


def _step_indices(db: Database, start: str, target: str) -> dict:
    from qd.sync import history_sync as hs

    return hs.sync_indices(db, start=start, end=target)


def _step_pools(
    db: Database,
    start: str,
    target: str,
    progress: Callable[[dict], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> dict:
    """逐日回补官方池；逐日循环内同样支持停止。"""
    from qd.sync import history_sync as hs

    return hs.sync_pools_range(db, start, target, progress=progress, should_stop=should_stop)


def _step_features(db: Database, cfg: dict, start: str, target: str) -> dict:
    """区间一次重算派生特征，内部自带 warmup。"""
    from qd.sync import feature_build as fb

    return fb.build_features(db, cfg, start=start, end=target)


def _step_theme_chain(db: Database, cfg: dict, start: str, target: str) -> dict:
    from qd import scheduler as scheduler_module

    return scheduler_module._theme_v2_chain(db, cfg, start, target)


def _step_plan(db: Database, cfg: dict, target: str) -> dict:
    from qd.predict import planner

    return planner.make_plan(db, cfg, target, write=True)


def _sub_progress(
    db: Database,
    progress: Callable[[dict], None] | None,
    stage: str,
    label: str,
    started_at: str,
) -> Callable[[dict], None]:
    """把批次级进度（日线/因子/池的内部 dict）转成自检进度并落 ``sync_state``。"""

    def _forward(payload: dict) -> None:
        inner = payload or {}
        _emit(
            db,
            progress,
            _state(
                "running",
                stage,
                int(inner.get("done") or 0),
                int(inner.get("total") or 0),
                f"{label} {inner.get('message') or '进行中'}",
                started_at,
            ),
        )

    return _forward


def run_startup_sync(
    db: Database,
    cfg: dict,
    progress: Callable[[dict], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> dict:
    """按固定顺序依次回补缺口；单步失败落状态并继续，任一步失败整轮标 ``partial``。

    共 9 步；涨停原因由题材链路第一步负责，不单独成步，避免同区间重复拉取。
    ``should_stop`` 在步骤之间与长步骤的批次之间检查，为真时返回 ``cancelled``，
    已写入数据保留。无缺口时直接落 ``done`` 并返回，不执行任何网络步骤。
    """
    cfg = cfg or {}
    started_at = _now_text()
    gap = detect_gaps(db, cfg)
    target = str(gap.get("target") or "")[:10]
    start = _window_start(cfg)
    # 只有复权因子缺口时，区间步骤退化到目标日单日，避免为几只缺因子重算三年特征
    first_gap = str(gap.get("min_date") or "")[:10] or target
    if target:
        start = min(start, target)
        first_gap = min(first_gap, target)

    if not gap.get("has_gap"):
        finished_at = _now_text()
        _save_state(db, _state("done", "done", 0, 0, "无缺口", started_at, finished_at))
        log.info("启动自检：%s → %s 无缺口，跳过回补", start, target)
        return {
            "status": "done",
            "target": target,
            "steps": {},
            "gap": gap,
            "started_at": started_at,
            "finished_at": finished_at,
        }

    steps: list[tuple[str, Callable[[], Any]]] = [
        ("calendar", lambda: _step_calendar(db, target)),
        ("basic", lambda: _step_basic(db)),
        ("daily", lambda: _step_daily(
            db, cfg, start, target,
            progress=_sub_progress(db, progress, "daily", "日线", started_at),
            should_stop=should_stop,
        )),
        ("adj_factors", lambda: _step_adj_factors(
            db, cfg, start, target,
            progress=_sub_progress(db, progress, "adj_factors", "复权因子", started_at),
            should_stop=should_stop,
        )),
        ("indices", lambda: _step_indices(db, first_gap, target)),
        ("pools", lambda: _step_pools(
            db, first_gap, target,
            progress=_sub_progress(db, progress, "pools", "情绪池", started_at),
            should_stop=should_stop,
        )),
        ("features", lambda: _step_features(db, cfg, first_gap, target)),
        ("theme_chain", lambda: _step_theme_chain(db, cfg, first_gap, target)),
        ("plan", lambda: _step_plan(db, cfg, target)),
    ]

    total = len(steps)
    results: dict[str, Any] = {}
    errors: list[str] = []
    stage = ""
    done = 0
    stopped = False
    cancel_message = ""
    log.info("启动自检开始：%s → %s，缺口最早 %s，共 %s 步", start, target, first_gap, total)
    for idx, (name, step) in enumerate(steps, 1):
        if should_stop is not None and should_stop():
            stage = name
            stopped = True
            cancel_message = f"已停止（{name} 前）"
            log.info("启动自检在步骤 %s 前停止", name)
            break
        _emit(db, progress, _state("running", name, idx - 1, total, f"开始 {name}", started_at))
        result: Any = None
        failed = False
        try:
            result = step()
        except Exception as exc:  # noqa: BLE001 - 单步失败只落状态，不阻断其余步骤
            log.warning("启动自检步骤 %s 失败: %s", name, exc)
            error = f"{type(exc).__name__}: {exc}"
            errors.append(f"{name}: {error}")
            results[name] = {"stage": name, "error": error}
            failed = True
        else:
            results[name] = result
        stage = name
        done = idx
        # 长步骤内部（日线/因子/池的批次间）被停止时同样结束整轮
        if not failed and isinstance(result, dict) and result.get("stopped"):
            stopped = True
            cancel_message = f"已停止（{name} 内）"
            log.info("启动自检在步骤 %s 内停止", name)
            break
        _emit(db, progress, _state("running", name, done, total, f"{name} 完成", started_at))

    finished_at = _now_text()
    if stopped:
        status = "cancelled"
        message = cancel_message or f"已停止（{stage} 前）"
    elif errors:
        status = "partial"
        message = f"{len(errors)} 个步骤失败"
    else:
        status = "done"
        message = "缺口回补完成"
    _save_state(
        db,
        _state(status, stage, done, total, message, started_at, finished_at, "; ".join(errors)[:1000]),
    )
    log.info("启动自检结束：status=%s stage=%s %s", status, stage, message)
    return {
        "status": status,
        "target": target,
        "steps": results,
        "gap": gap,
        "started_at": started_at,
        "finished_at": finished_at,
    }


def startup_sync_state(db: Database) -> dict:
    """读取当前自检状态；无记录或 JSON 损坏时返回 ``{"status": "idle"}``。"""
    raw = db.get_state(STATE_KEY)
    if not raw:
        return {"status": "idle"}
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        log.warning("启动自检状态 JSON 解析失败，按 idle 处理")
        return {"status": "idle"}
    return data if isinstance(data, dict) else {"status": "idle"}


def _within_hours(stamp: str, hours: int) -> bool:
    begin = _parse_time(stamp)
    if begin is None:
        return False
    return (now_cn().replace(tzinfo=None) - begin) <= dt.timedelta(hours=hours)


def claim_startup_lock(db: Database) -> bool:
    """单飞占位：6 小时内的 ``running`` 视为有效运行，重复触发返回 False。"""
    current = startup_sync_state(db)
    if current.get("status") == "running" and _within_hours(str(current.get("started_at") or ""), LOCK_HOURS):
        return False
    now = _now_text()
    _save_state(db, _state("running", "", 0, 0, "启动占位", now))
    return True
