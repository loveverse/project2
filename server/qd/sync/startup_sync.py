"""启动自检：扫描全链路数据缺口并按固定顺序后台回补。

设计要点：
- 检测只读：日线覆盖率复用 ``qd.api.routes_data._coverage_report`` 的口径（阈值 0.99、
  分母按上市/退市日过滤），复权因子按 ``(code, date)`` 缺失对统计，派生表按日历缺日统计；
- 回补固定顺序：日历 → 股票列表 → 日线 → 复权因子 → 指数 → 情绪池 → 涨停原因 →
  派生特征 → 题材链路 → 次日计划；日历步骤先于缺口判定（``detect_gaps`` 的候选日只来自
  ``trade_calendar``，日历本身没覆盖目标日时不会产生缺口信号），题材链路以
  ``with_reason=False`` 调用，涨停原因只由独立步骤拉取一次；
- 单步失败只落状态并继续；跑完所有步骤后重新扫缺口，仍有缺口或步骤返回值里带嵌套
  ``error``（题材链路会返回 ``{"theme_v2": {"error": ...}}``）整轮标 ``partial``；
- 可中断：日线/复权因子/情绪的批次循环接受 ``should_stop``，在步骤内被停止时整轮标
  ``cancelled``，已写入数据保留；
- 长步骤的批次进度通过 ``progress`` 转成 ``{stage, done, total, message}`` 上报并落
  ``sync_state``，数据抽屉能看到“日线 批次 3/55”这类粒度；步骤 key 保持英文，
  ``message`` 一律用中文标签；
- 单飞：``claim_startup_lock`` 用 ``sync_state['startup_sync']`` 的 ``running`` 占位，
  只有本进程存在同名活任务（``live_job=True``）才拒绝；进程重启遗留的 ``running``
  视为上次中断，直接覆盖为新的占位；
- 所有外部依赖（``daily_sync``/``history_sync``/``feature_build``/``scheduler``/
  ``planner``）都在函数内惰性导入并按模块属性调用，测试可整体打桩，
  自检本身不直接发起任何网络请求。
"""

from __future__ import annotations

import datetime as dt
import json
from typing import Any, Callable

import pandas as pd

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
# 步骤 key → 中文标签：落 sync_state 的 message 一律用中文，key 仅供程序识别
STEP_LABELS = {
    "calendar": "日历",
    "basic": "股票列表",
    "daily": "日线",
    "adj_factors": "复权因子",
    "indices": "指数",
    "pools": "情绪池",
    "limit_reason": "涨停原因",
    "features": "派生特征",
    "theme_chain": "题材链路",
    "plan": "次日计划",
}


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
    """复权因子缺失对计数与最早缺失日期；口径与 sync_adj_factors 的“已完成”一致。

    只统计交易日历内的日期：偶尔会有非交易日脏日线（如周末），上游不可能给出
    复权因子，若算作缺口会让每轮自检永远以 partial 收尾。
    """
    try:
        df = db.query(
            "SELECT COUNT(*) AS n, MIN(b.date) AS first_date "
            "FROM daily_bars b "
            "JOIN trade_calendar c ON c.date = b.date "
            "LEFT JOIN adj_factors a ON a.code = b.code AND a.date = b.date "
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
    first_text = "" if first is None or pd.isna(first) else str(first)[:10]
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


def _step_limit_reason(db: Database, cfg: dict, start: str, target: str) -> dict:
    """涨停原因独立成步；题材链路以 ``with_reason=False`` 调用，避免同区间拉两次 THS。"""
    from qd.sync.reason_sync import sync_limit_reason

    return sync_limit_reason(db, cfg, start=start, end=target, force=True)


def _step_theme_chain(db: Database, cfg: dict, start: str, target: str) -> dict:
    from qd import scheduler as scheduler_module

    return scheduler_module._theme_v2_chain(db, cfg, start, target, with_reason=False)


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
    """把批次级进度（日线/复权因子/池的内部 dict）转成自检进度并落 ``sync_state``。"""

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


def _label(name: str) -> str:
    """步骤 key 的中文标签；未登记时原样返回，避免文案出现空白步骤名。"""
    return STEP_LABELS.get(name, name)


def _collect_errors(name: str, value: Any) -> list[str]:
    """收集步骤返回值里嵌套的 ``error``：题材链路会返回 ``{"theme_v2": {"error": ...}}``。"""
    if not isinstance(value, dict):
        return []
    found: list[str] = []
    if value.get("error"):
        found.append(f"{name}: {value['error']}")
    for key, inner in value.items():
        if isinstance(inner, dict):
            found.extend(_collect_errors(f"{name}.{key}", inner))
    return found


def _remaining_gap_text(gap: dict) -> str:
    """把剩余缺口拼成中文文案；无缺口返回空串。"""
    parts: list[str] = []
    if gap.get("daily_days"):
        parts.append(f"{len(gap['daily_days'])} 个交易日缺口")
    if gap.get("factor_missing_pairs"):
        parts.append(f"{int(gap['factor_missing_pairs'])} 个复权因子缺口")
    if gap.get("feature_days"):
        parts.append(f"{len(gap['feature_days'])} 个派生缺日")
    return f"仍有{'、'.join(parts)}" if parts else ""


def run_startup_sync(
    db: Database,
    cfg: dict,
    progress: Callable[[dict], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> dict:
    """按固定顺序依次回补缺口；单步失败落状态并继续，仍有缺口或嵌套错误整轮标 ``partial``。

    共 10 步：日历、股票列表、日线、复权因子、指数、情绪池、涨停原因、派生特征、
    题材链路、次日计划。日历步骤先跑：``detect_gaps`` 的候选日只来自 ``trade_calendar``，
    日历没覆盖目标日时不会产生缺口信号，必须先补日历再判缺口，否则会以“无缺口”永久空转。
    ``should_stop`` 在步骤之间与长步骤的批次之间检查，为真时返回 ``cancelled``，
    已写入数据保留。补完日历后仍无缺口时落 ``done`` 并返回，不执行其余网络步骤。
    """
    from qd.sync.market_sync import automatic

    cfg = cfg or {}
    started_at = _now_text()
    if (cfg.get("market_git") or {}).get("enabled") and (not should_stop or not should_stop()):
        automatic(db, cfg, pull_only=True)
    gap = detect_gaps(db, cfg)
    target = str(gap.get("target") or "")[:10]
    # 只有复权因子缺口时，区间步骤退化到目标日单日，避免为几只缺复权因子重算三年特征
    first_gap = str(gap.get("min_date") or "")[:10] or target
    start = _window_start(cfg)
    if target:
        start = min(start, target)
        first_gap = min(first_gap, target)

    # 步骤按依赖顺序排列；start/first_gap 在日历步骤后重算，lambda 在调用时才取值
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
        ("limit_reason", lambda: _step_limit_reason(db, cfg, first_gap, target)),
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
            cancel_message = f"已停止（{_label(name)} 前）"
            log.info("启动自检在步骤 %s 前停止", name)
            break
        _emit(db, progress, _state("running", name, idx - 1, total, f"准备 {_label(name)}", started_at))
        result: Any = None
        failed = False
        error = ""
        try:
            result = step()
        except Exception as exc:  # noqa: BLE001 - 单步失败只落状态，不阻断其余步骤
            log.warning("启动自检步骤 %s 失败: %s", name, exc)
            error = f"{type(exc).__name__}: {exc}"
            result = {"stage": name, "error": error}
            failed = True
        results[name] = result
        if failed:
            errors.append(f"{name}: {error}")
        else:
            # 子步骤失败（题材链路）不会抛错，只在返回值里带 error
            nested = _collect_errors(name, result)
            if nested:
                log.warning("启动自检步骤 %s 的子步骤失败: %s", name, "; ".join(nested))
                errors.extend(nested)
        stage = name
        done = idx
        # 长步骤内部（日线/复权因子/池的批次间）被停止时同样结束整轮
        if not failed and isinstance(result, dict) and result.get("stopped"):
            stopped = True
            cancel_message = f"已停止（{_label(name)} 内）"
            log.info("启动自检在步骤 %s 内停止", name)
            break
        _emit(db, progress, _state("running", name, done, total, f"{_label(name)} 完成", started_at))

        if name == "calendar":
            # 日历补齐后重算缺口并刷新区间：无缺口早退必须放在日历步骤之后
            gap = detect_gaps(db, cfg)
            target = str(gap.get("target") or "")[:10]
            start = _window_start(cfg)
            first_gap = str(gap.get("min_date") or "")[:10] or target
            if target:
                start = min(start, target)
                first_gap = min(first_gap, target)
            if gap.get("factor_min_date"):
                log.info(
                    "复权因子缺口最早 %s，共 %s 对",
                    gap["factor_min_date"], gap.get("factor_missing_pairs") or 0,
                )
            if not gap.get("has_gap"):
                automatic(db, cfg)
                finished_at = _now_text()
                # 日历步骤本身失败时不能静默报 done：没有缺口但仍要留失败痕迹
                status = "partial" if errors else "done"
                message = f"{len(errors)} 个步骤失败" if errors else "无缺口"
                _save_state(
                    db,
                    _state(
                        status, "done", done, total, message, started_at, finished_at,
                        "; ".join(errors)[:1000],
                    ),
                )
                log.info("启动自检：%s → %s 无缺口，跳过回补", start, target)
                return {
                    "status": status,
                    "target": target,
                    "steps": results,
                    "gap": gap,
                    "started_at": started_at,
                    "finished_at": finished_at,
                }

    if not stopped:
        automatic(db, cfg)
    finished_at = _now_text()
    if stopped:
        status = "cancelled"
        message = cancel_message or f"已停止（{_label(stage)} 前）"
    else:
        # 步骤“成功”但没有真正落库（上游静默失败、打桩）时不能报 done：重扫缺口复核
        gap = detect_gaps(db, cfg)
        remaining = _remaining_gap_text(gap)
        if errors and remaining:
            status = "partial"
            message = f"{len(errors)} 个步骤失败，{remaining}"
        elif errors:
            status = "partial"
            message = f"{len(errors)} 个步骤失败"
        elif remaining:
            status = "partial"
            message = remaining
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


def claim_startup_lock(db: Database, live_job: bool = False) -> bool:
    """单飞占位：只有本进程存在同名活任务时才拒绝，重复触发返回 False。

    DB 状态为 ``running`` 但没有活任务时，说明是进程重启后被中断的残留（与
    ``backtest_runs`` 遗留 ``running`` 清理同源），直接覆盖为新的占位并继续自检。
    """
    current = startup_sync_state(db)
    message = "启动自检开始"
    if current.get("status") == "running":
        if live_job:
            return False
        log.info(
            "启动自检：上次自检中断（started_at=%s），重新开始",
            current.get("started_at") or "-",
        )
        message = "上次自检中断，重新开始"
    now = _now_text()
    _save_state(db, _state("running", "", 0, 0, message, now))
    return True


def release_startup_lock(
    db: Database, status: str = "failed", message: str = "启动自检提交失败"
) -> None:
    """回滚占位：后台任务提交失败时调用，避免 DB 永久卡在 ``running``。"""
    now = _now_text()
    _save_state(db, _state(status, "", 0, 0, message, now, now))
