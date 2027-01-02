"""命令行入口：qd init-db / sync-basic / sync-history / sync-daily / build-features / daily / validate."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer

from qd.config import ROOT, load_config
from qd.logging import get_logger
from qd.store.db import get_db

app = typer.Typer(add_completion=False, help="短线情绪周期选股系统")
log = get_logger("cli")
_DAILY_ROOT = ROOT.parent / "pc_stock_data"


@app.command("five-sample")
def five_sample(
    root: Annotated[Path, typer.Option(help="已核验的日 K 数据目录")] = _DAILY_ROOT,
    report: Annotated[Path | None, typer.Option(help="本地样本和报告目录")] = None,
    codes: str = typer.Option("", help="逗号分隔的六位沪深代码，默认 2026 年分层样本"),
    offline: bool = typer.Option(False, "--offline", help="复核已下载的原始样本"),
) -> None:
    """串行核对 BaoStock 五分钟样本，待复核返回 2，下载失败返回 1。"""
    from qd.sync.five_sample import SAMPLE, run_sample

    report = report or Path(load_config()["app"]["reports_dir"]) / "hs-5m" / "verified-sample"
    symbols = tuple(s.strip() for s in codes.split(",")) if codes else SAMPLE
    result = run_sample(root, report, symbols, offline=offline)
    typer.echo(json.dumps({"report": str(report), **result}, ensure_ascii=False))
    if not result["verified"]:
        raise typer.Exit(code=1 if result["failures"] else 2)


@app.command("five-compare")
def five_compare(
    root: Annotated[Path, typer.Option(help="已核验的日 K 数据目录")] = _DAILY_ROOT,
    report: Annotated[Path | None, typer.Option(help="包含 verified-sample 的对照目录")] = None,
    offline: bool = typer.Option(False, "--offline", help="仅复核本机缓存"),
) -> None:
    """对照 2026 年八只样本的公开月包、BaoStock、新浪与腾讯。仅生成报告。"""
    from qd.sync.five_compare import run_compare

    report = report or Path(load_config()["app"]["reports_dir"]) / "hs-5m"
    result = run_compare(root, report, offline=offline)
    typer.echo(json.dumps({"report": str(report), **result}, ensure_ascii=False))


@app.command("five-backfill")
def five_backfill(
    root: Annotated[Path, typer.Option(help="已核验的日 K 数据目录")] = _DAILY_ROOT,
    out: Annotated[Path | None, typer.Option(help="本机候选目录，独立于日线仓")] = None,
    offline: bool = typer.Option(False, "--offline", help="仅核对已生成的候选分区"),
    recheck: str = typer.Option("", help="指定重建日期，多个 YYYY-MM-DD 用逗号分隔"),
) -> None:
    """逐月处理固定快照、按交易日续跑并对账。不发布正式数据。"""
    from qd.sync.five_backfill import run

    out = out or Path(load_config()["app"]["reports_dir"]) / "hs-5m" / "backfill-2026"
    days = tuple(day.strip() for day in recheck.split(",") if day.strip())
    result = run(root, out, offline=offline, recheck=days, notify=typer.echo)
    typer.echo(json.dumps({"out": str(out), **result}, ensure_ascii=False))
    if not result["summary"]["coverage_complete"]:
        raise typer.Exit(code=2)


@app.command("five-review")
def five_review(
    root: Annotated[Path, typer.Option(help="已核验的日 K 数据目录")] = _DAILY_ROOT,
    out: Annotated[Path | None, typer.Option(help="five-backfill 候选目录")] = None,
    offline: bool = typer.Option(False, "--offline", help="只使用已有的辅助日线"),
) -> None:
    """使用 BaoStock 不复权日线复查候选差异。仍有待核查记录返回 2。"""
    from qd.sync.five_review import cross_check

    out = out or Path(load_config()["app"]["reports_dir"]) / "hs-5m" / "backfill-2026"
    result = cross_check(root, out, offline=offline)
    typer.echo(json.dumps({"out": str(out), **result}, ensure_ascii=False))
    if {"unresolved", "missing_reference"} & result["exceptions"].keys():
        raise typer.Exit(code=2)


@app.command("market-sync")
def market_sync(
    pull_only: bool = typer.Option(False, "--pull-only", help="只校验和补缺，不提交"),
    five: bool = typer.Option(False, "--five", help="包含已复核的五分钟候选目录"),
    store: Annotated[Path | None, typer.Option(help="独立行情仓")] = None,
) -> None:
    """手动同步行情，未配置远端时只在本机建立快照。"""
    from qd.store.db import Database
    from qd.sync.market_sync import synchronize

    cfg = load_config()
    if five:
        cfg["market_git"]["five"] = True
    if store:
        cfg["market_git"]["store"] = str(store)
    db = Database(cfg["app"]["db_path"])
    try:
        if (pull_only or cfg["market_git"]["repo"]) and not Path(db.path).exists():
            db.init_schema()
        result = synchronize(db, cfg, pull_only=pull_only)
    except Exception as exc:
        from qd.store.market_git import TransportError

        message = str(exc) if isinstance(exc, (ValueError, TransportError)) else type(exc).__name__
        typer.echo(json.dumps({"status": "pending", "error": message}, ensure_ascii=False))
        raise typer.Exit(code=1) from None
    typer.echo(json.dumps(result, ensure_ascii=False))
    if result["status"] in ("pending", "empty", "conflict"):
        raise typer.Exit(code=2)


@app.command("daily-audit")
def daily_audit(
    start: str | None = typer.Option(None, help="起始日，默认回看 12 个自然月"),
    end: str | None = typer.Option(None, help="截至日期，默认最近已收盘交易日"),
    report: Annotated[Path | None, typer.Option(help="核验结果目录")] = None,
) -> None:
    """只读核对沪深日线和复权因子，输出 summary.json 与 details.csv。"""
    import duckdb

    from qd.store.daily_audit import audit, window

    cfg = load_config()["app"]
    report = report or Path(cfg["reports_dir"]) / "hs-daily"
    with duckdb.connect(cfg["db_path"], read_only=True) as conn:
        conn.execute("SET threads=4")
        conn.begin()
        result = audit(conn, *window(conn, start, end), report)
    typer.echo(json.dumps({"report": str(report), **result}, ensure_ascii=False))
    if not result["complete"]:
        raise typer.Exit(code=1)


@app.command("daily-export")
def daily_export(
    root: Annotated[Path, typer.Option(help="独立数据目录")] = _DAILY_ROOT,
    start: str | None = typer.Option(None, help="起始日，默认回看 12 个自然月"),
    end: str | None = typer.Option(None, help="截至日期，默认最近已收盘交易日"),
    report: Annotated[Path | None, typer.Option(help="核验结果目录")] = None,
) -> None:
    """核验通过后发布沪深日线、复权因子和基础表到本地数据目录。"""
    from qd.store.daily_archive import export_daily

    cfg = load_config()["app"]
    report = report or Path(cfg["reports_dir"]) / "hs-daily"
    result = export_daily(Path(cfg["db_path"]), root, start, end, report)
    typer.echo(json.dumps(result, ensure_ascii=False))


@app.command("daily-restore")
def daily_restore(
    target: Annotated[Path, typer.Option(help="待新建的 DuckDB 文件，不覆盖已有库")],
    root: Annotated[Path, typer.Option(help="含 manifest.json 的数据目录")] = _DAILY_ROOT,
) -> None:
    """将验证过的行情分区恢复到全新数据库。"""
    from qd.store.daily_archive import restore_daily

    result = restore_daily(root, target)
    typer.echo(json.dumps({"target": str(target), **result}, ensure_ascii=False))


def _db():
    cfg = load_config()
    db = get_db(cfg["app"]["db_path"])
    db.init_schema()
    return cfg, db


@app.command("init-db")
def init_db() -> None:
    """初始化 DuckDB 表结构。"""
    cfg, db = _db()
    typer.echo(f"数据库已初始化: {db.path}")


@app.command("sync-basic")
def sync_basic() -> None:
    """同步股票列表与基础信息。"""
    from qd.sync.history_sync import sync_basic as run

    cfg, db = _db()
    n = run(db)
    typer.echo(f"股票列表: {n} 条")


@app.command("sync-calendar")
def sync_calendar(
    start: str = typer.Option("2020-01-01", help="开始日期"),
    end: str = typer.Option("2026-12-31", help="结束日期"),
) -> None:
    """同步交易日历。"""
    from qd.sync.history_sync import sync_calendar as run

    cfg, db = _db()
    n = run(db, start, end)
    typer.echo(f"交易日历: {n} 条")


@app.command("sync-index")
def sync_index(code: str = typer.Option("sh000001", help="指数代码")) -> None:
    """同步指数日线（用于指数收益/成交额）。"""
    from qd.sync.history_sync import sync_index as run

    cfg, db = _db()
    n = run(db, code)
    typer.echo(f"指数日线: {n} 条")


@app.command("sync-history")
def sync_history(
    start: str = typer.Option("2023-01-01", help="开始日期"),
    end: str = typer.Option("latest", help="结束日期，latest=最近已收盘交易日"),
    limit: int = typer.Option(0, help="仅同步前 N 只股票（调试用，0=全部）"),
    batch_codes: int = typer.Option(200, help="每批股票数"),
    workers: int = typer.Option(4, help="并发股票数"),
    timeout: float = typer.Option(10.0, help="单只请求超时秒数"),
) -> None:
    """回补全 A 日线（AkShare 优先，可断点续跑）。"""
    from qd.sync.history_sync import sync_history as run

    cfg, db = _db()
    if end == "latest":
        from qd.sync.history_sync import default_history_range

        _, end = default_history_range(db)
    n = run(
        db, start, end, limit=limit or None, batch_codes=batch_codes,
        workers=workers, timeout=timeout,
    )
    typer.echo(f"历史日线写入: {n} 行")


@app.command("sync-adj-factors")
def sync_adj_factors(
    start: str = typer.Option("2023-01-01", help="开始日期"),
    end: str = typer.Option("latest", help="结束日期"),
    recent_days: int = typer.Option(0, help="仅更新最近 N 个自然日，0=全区间"),
) -> None:
    """补后复权累计因子（hfq=raw*factor，qfq=factor/latest_factor）。"""
    from qd.sync.history_sync import default_history_range, sync_adj_factors as run

    cfg, db = _db()
    if end == "latest":
        _, end = default_history_range(db)
    result = run(db, start, end, recent_days=recent_days or None)
    typer.echo(json.dumps(result, ensure_ascii=False))


@app.command("sync-pools")
def sync_pools_range(
    start: str = typer.Option("2023-01-01", help="开始日期"),
    end: str = typer.Option("latest", help="结束日期"),
) -> None:
    """逐日回补涨停/炸板/跌停池；官方池不可用时用日线派生。"""
    from qd.sync.history_sync import default_history_range, sync_pools_range as run

    cfg, db = _db()
    if end == "latest":
        _, end = default_history_range(db)
    result = run(db, start, end)
    typer.echo(json.dumps(result, ensure_ascii=False))


@app.command("sync-limit-reason")
def sync_limit_reason(
    date: str = typer.Option("", help="交易日 YYYY-MM-DD，默认今天"),
    start: str = typer.Option("", help="区间开始日期 YYYY-MM-DD"),
    end: str = typer.Option("", help="区间结束日期 YYYY-MM-DD"),
    force: bool = typer.Option(False, help="已有数据也重新拉取覆盖"),
) -> None:
    """同步同花顺涨停原因到 stock_limit_reason。"""
    from qd.sync.reason_sync import sync_limit_reason as run

    cfg, db = _db()
    result = run(db, cfg, date=date or None, start=start or None, end=end or None, force=force)
    typer.echo(json.dumps(result, ensure_ascii=False))


@app.command("limit-reason-stats")
def limit_reason_stats(
    start: str = typer.Option("", help="开始日期 YYYY-MM-DD，默认不限"),
    end: str = typer.Option("", help="结束日期 YYYY-MM-DD，默认不限"),
) -> None:
    """输出每日涨停原因覆盖与低置信度占比。"""
    from qd.sync.reason_sync import reason_stats as run

    cfg, db = _db()
    result = run(db, start=start or None, end=end or None)
    typer.echo(json.dumps(result, ensure_ascii=False))


@app.command("backfill-limit-reason")
def backfill_limit_reason(
    start: str = typer.Option("2023-01-03", help="开始日期 YYYY-MM-DD"),
    end: str = typer.Option("latest", help="结束日期，latest=最近已收盘交易日"),
    force: bool = typer.Option(False, help="已有推断行也重新计算（不会覆盖 exact 行）"),
) -> None:
    """按行业+概念共现规则回填历史涨停原因（exact 日期自动跳过）。"""
    from qd.features.reason_infer import backfill_reasons as run

    cfg, db = _db()
    if end == "latest":
        from qd.sync.history_sync import default_history_range

        _, end = default_history_range(db)
    result = run(db, cfg, start, end, force=force)
    typer.echo(json.dumps(result, ensure_ascii=False))


@app.command("sync-daily")
def sync_daily(
    date: str = typer.Option("", help="交易日 YYYY-MM-DD，默认最近已收盘交易日"),
    no_pools: bool = typer.Option(False, help="跳过官方涨停池"),
) -> None:
    """同步当日收盘快照与官方池。"""
    from qd.sync.daily_sync import sync_daily as run

    cfg, db = _db()
    counts = run(db, date or None, with_pools=not no_pools)
    typer.echo(json.dumps(counts, ensure_ascii=False))


@app.command("build-features")
def build_features(
    start: str = typer.Option("2023-01-01", help="开始日期"),
    end: str = typer.Option("latest", help="结束日期"),
    theme_v2: bool = typer.Option(
        False, "--theme-v2/--no-theme-v2", help="同时重建 v2 题材强度与归属（默认关闭）"
    ),
) -> None:
    """构建涨停/题材/锚定/情绪/阶段特征。"""
    from qd.sync.feature_build import build_features as run

    cfg, db = _db()
    if end == "latest":
        from qd.utils.calendar import now_cn

        end = now_cn().date().isoformat()
    counts = run(db, cfg, start=start, end=end, theme_v2=theme_v2)
    typer.echo(json.dumps(counts, ensure_ascii=False))


@app.command("refresh-theme-v2")
def refresh_theme_v2(
    start: str = typer.Option("2023-01-01", help="开始日期"),
    end: str = typer.Option("latest", help="结束日期，latest=最新特征日"),
    warmup_days: int = typer.Option(60, help="向前多读的交易日数（滚动分位/连续天数）"),
) -> None:
    """只重算 v2 题材归属与强度，不重跑个股特征。"""
    from qd.features.theme_rebuild import rebuild_theme_v2 as run

    cfg, db = _db()
    if end == "latest":
        latest = db.query("SELECT MAX(date) AS date FROM stock_daily_features")
        end = "" if latest.empty else str(latest.iloc[0]["date"])[:10]
        if not end:
            latest = db.query("SELECT MAX(date) AS date FROM market_daily")
            end = "" if latest.empty else str(latest.iloc[0]["date"])[:10]
        if not end:
            from qd.utils.calendar import now_cn

            end = now_cn().date().isoformat()
    result = run(db, cfg, start, end, warmup_days=warmup_days)
    typer.echo(json.dumps(result, ensure_ascii=False))


@app.command("refresh-mainline")
def refresh_mainline(
    start: str = typer.Option("2023-01-01", help="开始日期"),
    end: str = typer.Option("latest", help="结束日期，latest=最新题材强度日"),
    warmup_days: int = typer.Option(60, help="向前多读的交易日数（滚动分位）"),
) -> None:
    """只重算相对分位主线，并刷新 market_daily 的 reason_* 三列。"""
    from qd.features.mainline import rebuild_mainline as run

    cfg, db = _db()
    if end == "latest":
        latest = db.query("SELECT MAX(date) AS date FROM theme_strength_daily")
        end = "" if latest.empty else str(latest.iloc[0]["date"])[:10]
        if not end:
            latest = db.query("SELECT MAX(date) AS date FROM market_daily")
            end = "" if latest.empty else str(latest.iloc[0]["date"])[:10]
        if not end:
            from qd.utils.calendar import now_cn

            end = now_cn().date().isoformat()
    result = run(db, start, end, warmup_days=warmup_days)
    typer.echo(json.dumps(result, ensure_ascii=False))


@app.command("refresh-theme-roles")
def refresh_theme_roles(
    start: str = typer.Option("2023-01-01", help="开始日期"),
    end: str = typer.Option("latest", help="结束日期，latest=最新特征日"),
    warmup_days: int = typer.Option(10, help="向前多读的交易日数（5 日涨幅/周期起点）"),
) -> None:
    """只重算板块内角色与总龙/板块龙双轨，不重跑个股特征。"""
    from qd.features.theme_roles import rebuild_theme_roles as run

    cfg, db = _db()
    if end == "latest":
        latest = db.query("SELECT MAX(date) AS date FROM stock_daily_features")
        end = "" if latest.empty else str(latest.iloc[0]["date"])[:10]
        if not end:
            latest = db.query("SELECT MAX(date) AS date FROM theme_strength_daily")
            end = "" if latest.empty else str(latest.iloc[0]["date"])[:10]
        if not end:
            latest = db.query("SELECT MAX(date) AS date FROM market_daily")
            end = "" if latest.empty else str(latest.iloc[0]["date"])[:10]
        if not end:
            from qd.utils.calendar import now_cn

            end = now_cn().date().isoformat()
    result = run(db, start, end, warmup_days=warmup_days)
    typer.echo(json.dumps(result, ensure_ascii=False, default=str))


@app.command("refresh-catchup")
def refresh_catchup(
    start: str = typer.Option("2023-01-01", help="开始日期"),
    end: str = typer.Option("latest", help="结束日期，latest=最新特征日"),
    warmup_days: int = typer.Option(10, help="向前多读的交易日数（5 日涨幅/周期起点）"),
) -> None:
    """按断板节点重建补涨池与打分。"""
    from qd.features.catchup_pool import rebuild_catchup_pool as run

    cfg, db = _db()
    if end == "latest":
        latest = db.query("SELECT MAX(date) AS date FROM stock_daily_features")
        end = "" if latest.empty else str(latest.iloc[0]["date"])[:10]
        if not end:
            latest = db.query("SELECT MAX(date) AS date FROM theme_strength_daily")
            end = "" if latest.empty else str(latest.iloc[0]["date"])[:10]
        if not end:
            from qd.utils.calendar import now_cn

            end = now_cn().date().isoformat()
    result = run(db, start, end, warmup_days=warmup_days)
    typer.echo(json.dumps(result, ensure_ascii=False, default=str))


@app.command("refresh-dual-axis")
def refresh_dual_axis(
    start: str = typer.Option("2023-01-01", help="开始日期"),
    end: str = typer.Option("latest", help="结束日期，latest=最新特征日"),
) -> None:
    """只重算资金认可 × 板块跟进双轴，并合入角色 metrics_json。"""
    from qd.features.dual_axis import rebuild_dual_axis as run

    cfg, db = _db()
    if end == "latest":
        latest = db.query("SELECT MAX(date) AS date FROM stock_daily_features")
        end = "" if latest.empty else str(latest.iloc[0]["date"])[:10]
        if not end:
            latest = db.query("SELECT MAX(date) AS date FROM theme_role_daily")
            end = "" if latest.empty else str(latest.iloc[0]["date"])[:10]
        if not end:
            from qd.utils.calendar import now_cn

            end = now_cn().date().isoformat()
    result = run(db, start, end)
    typer.echo(json.dumps(result, ensure_ascii=False, default=str))


@app.command("refresh-leader-lifecycle")
def refresh_leader_lifecycle(
    start: str = typer.Option("2023-01-01", help="开始日期"),
    end: str = typer.Option("latest", help="结束日期，latest=最新特征日"),
    warmup_days: int = typer.Option(40, help="向前多读的交易日数（异动/涨幅窗口）"),
) -> None:
    """只重算龙头生命周期状态机，不重跑个股特征。"""
    from qd.features.leader_lifecycle import rebuild_leader_lifecycle as run

    cfg, db = _db()
    if end == "latest":
        latest = db.query("SELECT MAX(date) AS date FROM stock_daily_features")
        end = "" if latest.empty else str(latest.iloc[0]["date"])[:10]
        if not end:
            latest = db.query("SELECT MAX(date) AS date FROM theme_role_daily")
            end = "" if latest.empty else str(latest.iloc[0]["date"])[:10]
        if not end:
            from qd.utils.calendar import now_cn

            end = now_cn().date().isoformat()
    result = run(db, start, end, warmup_days=warmup_days)
    typer.echo(json.dumps(result, ensure_ascii=False, default=str))


@app.command("refresh-stock-identity")
def refresh_stock_identity(
    start: str = typer.Option("2023-01-01", help="开始日期"),
    end: str = typer.Option("latest", help="结束日期，latest=最新特征日"),
    warmup_days: int = typer.Option(30, help="向前多读的交易日数（首板起点/历史行数）"),
) -> None:
    """只重算多标签个股定位，不重跑个股特征。"""
    from qd.features.stock_identity import rebuild_stock_identity as run

    cfg, db = _db()
    if end == "latest":
        latest = db.query("SELECT MAX(date) AS date FROM stock_daily_features")
        end = "" if latest.empty else str(latest.iloc[0]["date"])[:10]
        if not end:
            latest = db.query("SELECT MAX(date) AS date FROM theme_role_daily")
            end = "" if latest.empty else str(latest.iloc[0]["date"])[:10]
        if not end:
            from qd.utils.calendar import now_cn

            end = now_cn().date().isoformat()
    result = run(db, start, end, warmup_days=warmup_days)
    typer.echo(json.dumps(result, ensure_ascii=False, default=str))


@app.command("refresh-stock-regulation")
def refresh_stock_regulation(
    start: str = typer.Option("2023-01-01", help="开始日期"),
    end: str = typer.Option("latest", help="结束日期，latest=最新特征日"),
    warmup_days: int = typer.Option(20, help="向前多读的交易日数（10/30 日偏离与事件窗口）"),
) -> None:
    """只重算监管状态（异动事件/严重异常/停牌核查/重点监控），不重跑个股特征。"""
    from qd.features.regulation import rebuild_stock_regulation as run

    cfg, db = _db()
    if end == "latest":
        latest = db.query("SELECT MAX(date) AS date FROM stock_daily_features")
        end = "" if latest.empty else str(latest.iloc[0]["date"])[:10]
        if not end:
            latest = db.query("SELECT MAX(date) AS date FROM trade_calendar")
            end = "" if latest.empty else str(latest.iloc[0]["date"])[:10]
        if not end:
            from qd.utils.calendar import now_cn

            end = now_cn().date().isoformat()
    result = run(db, start, end, warmup_days=warmup_days)
    typer.echo(json.dumps(result, ensure_ascii=False, default=str))


@app.command("refresh-theme-end")
def refresh_theme_end(
    start: str = typer.Option("2023-01-01", help="开始日期"),
    end: str = typer.Option("latest", help="结束日期，latest=最新特征日"),
    warmup_days: int = typer.Option(10, help="向前多读的交易日数（3 日跌停窗口/5 日均额）"),
) -> None:
    """只重算题材终结事件，不重跑个股特征。"""
    from qd.features.theme_end import rebuild_theme_end as run

    cfg, db = _db()
    if end == "latest":
        latest = db.query("SELECT MAX(date) AS date FROM stock_daily_features")
        end = "" if latest.empty else str(latest.iloc[0]["date"])[:10]
        if not end:
            latest = db.query("SELECT MAX(date) AS date FROM theme_strength_daily")
            end = "" if latest.empty else str(latest.iloc[0]["date"])[:10]
        if not end:
            from qd.utils.calendar import now_cn

            end = now_cn().date().isoformat()
    result = run(db, start, end, warmup_days=warmup_days)
    typer.echo(json.dumps(result, ensure_ascii=False, default=str))


@app.command("sync-themes")
def sync_themes(
    limit: int = typer.Option(0, help="仅同步前 N 个板块成分（0=全部）"),
    members_only: bool = typer.Option(False, help="仅同步成分，跳过板块列表"),
) -> None:
    """同步东财概念板块注册表与当前成分。"""
    from qd.sync.theme_sync import sync_theme_members, sync_theme_registry

    cfg, db = _db()
    registry = 0 if members_only else sync_theme_registry(db, cfg)
    members = sync_theme_members(db, cfg, limit=limit)
    typer.echo(json.dumps({"registry": registry, "members": members}, ensure_ascii=False))


@app.command("refresh-theme-cycle")
def refresh_theme_cycle(
    start: str = typer.Option("2023-01-01", help="开始日期"),
    end: str = typer.Option("latest", help="结束日期，latest=最新交易日"),
) -> None:
    """只重算板块指数/RS/热度分位/六阶段，不重跑个股特征。"""
    from qd.sync.theme_sync import refresh_theme_cycle as run

    cfg, db = _db()
    if end == "latest":
        latest = db.query("SELECT MAX(date) AS date FROM market_daily")
        end = "" if latest.empty else str(latest.iloc[0]["date"])[:10]
    n = run(db, cfg, start=start, end=end)
    typer.echo(json.dumps({"theme_daily": n, "start": start, "end": end}, ensure_ascii=False))


@app.command("sync-theme-index")
def sync_theme_index(
    start: str = typer.Option("2023-01-01", help="开始日期"),
    end: str = typer.Option("latest", help="结束日期，latest=今天"),
    max_boards: int = typer.Option(0, help="最多同步板块数，0=使用配置"),
    only_active: bool = typer.Option(True, help="仅同步启用板块（默认，避免无意义请求）"),
) -> None:
    """同步概念板块指数日线到 theme_index_daily。"""
    from qd.sync.theme_sync import sync_theme_index as run

    cfg, db = _db()
    result = run(
        db, cfg, start=start, end=end, max_boards=max_boards, only_active=only_active
    )
    typer.echo(json.dumps(result, ensure_ascii=False))


@app.command("build-theme-index")
def build_theme_index(
    start: str = typer.Option("2023-01-01", help="开始日期"),
    end: str = typer.Option("latest", help="结束日期，latest=今天"),
) -> None:
    """用成分股等权收益回补缺失的板块指数。"""
    from qd.sync.theme_index import fill_equal_weight_index

    cfg, db = _db()
    if end == "latest":
        from qd.utils.calendar import now_cn

        end = now_cn().date().isoformat()
    n = fill_equal_weight_index(db, cfg, start, end)
    typer.echo(json.dumps({"theme_index": n}, ensure_ascii=False))


@app.command("daily")
def daily(
    date: str = typer.Option("", help="交易日 YYYY-MM-DD"),
    no_pools: bool = typer.Option(False, help="跳过官方涨停池"),
) -> None:
    """收盘后一键流程：同步收盘数据 → 构建特征。"""
    from qd.sync.daily_sync import sync_daily as run_daily
    from qd.sync.feature_build import build_features as run_features

    cfg, db = _db()
    counts = run_daily(db, date or None, with_pools=not no_pools)
    target = counts["date"]
    built = run_features(db, cfg, start=target, end=target)
    from qd.predict.planner import make_plan

    plan = make_plan(db, cfg, target)
    typer.echo(
        json.dumps(
            {
                "sync": counts,
                "features": built,
                "date": target,
                "stage": plan["stage"],
                "forbidden": plan["forbidden"],
                "forecast": plan["forecast"],
                "summary": plan["summary"],
            },
            ensure_ascii=False,
            default=str,
        )
    )


@app.command("backtest")
def backtest(
    start: str = typer.Option("", help="开始日期，默认取 settings.yaml"),
    end: str = typer.Option("", help="结束日期，默认取 settings.yaml"),
    capital: float = typer.Option(0, help="初始资金，0=使用配置"),
    write: bool = typer.Option(True, help="是否落库并导出报告"),
    adaptive: bool = typer.Option(False, "--adaptive/--no-adaptive", help="自适应 walk-forward（周五收盘校准）"),
) -> None:
    """T+1 日频回测（固定参数或自适应）。"""
    from qd.backtest import run_backtest

    cfg, db = _db()
    if capital > 0:
        cfg["backtest"]["capital"] = capital
    result = run_backtest(db, cfg, start or None, end or None, write=write, adaptive=adaptive)
    typer.echo(
        json.dumps(
            {
                "run_id": result["run_id"],
                "start": result["start"],
                "end": result["end"],
                "adaptive": result.get("adaptive"),
                "param_version": result.get("param_version"),
                "param_changes": len(result.get("param_changes") or []),
                "metrics": result["metrics"],
            },
            ensure_ascii=False,
            default=str,
        )
    )


@app.command("plan")
def plan(
    date: str = typer.Option("", help="交易日 YYYY-MM-DD，默认最新"),
    write: bool = typer.Option(True, help="是否写入 signals/cycle_forecast"),
) -> None:
    """生成 T+1 次日计划（候选 + 情绪情景预测）。"""
    from qd.predict.planner import make_plan as run

    cfg, db = _db()
    result = run(db, cfg, date or None, write=write)
    typer.echo(json.dumps(result, ensure_ascii=False, indent=2, default=str))


@app.command("forecast")
def forecast(date: str = typer.Option("", help="交易日 YYYY-MM-DD，默认最新")) -> None:
    """查看次日情绪情景预测。"""
    from qd.predict.forecast import compute_forecast
    from qd.store.repository import Repository

    cfg, db = _db()
    repo = Repository(db)
    market = repo.market_daily()
    if not date:
        date = str(market.iloc[-1]["date"]) if not market.empty else ""
    fc = compute_forecast(market, date, int(cfg.get("holdout", {}).get("forecast_min_samples", 20)))
    typer.echo(json.dumps(fc, ensure_ascii=False, default=str))


@app.command("validate")
def validate() -> None:
    """检查数据完整性与最新情绪阶段。"""
    cfg, db = _db()
    tables = [
        "stock_basic", "trade_calendar", "daily_bars", "index_bars",
        "market_daily", "theme_daily", "anchor_history", "regime_daily",
        "stock_daily_features",
    ]
    info = {t: db.count(t) for t in tables}
    latest = db.query(
        "SELECT date, stage, raw_stage, heat, confidence, position_suggestion FROM market_daily ORDER BY date DESC LIMIT 1"
    )
    typer.echo(json.dumps(info, ensure_ascii=False))
    if not latest.empty:
        typer.echo(latest.to_string(index=False))


# ---------------------------------------------------------------------------
# 实盘持仓
# ---------------------------------------------------------------------------
portfolio_app = typer.Typer(add_completion=False, help="实盘持仓导入、对账与建议")
app.add_typer(portfolio_app, name="portfolio")


def _prev_trade_date(db, date: str) -> str:
    df = db.query("SELECT date FROM trade_calendar WHERE date < ? ORDER BY date DESC LIMIT 1", (str(date)[:10],))
    return "" if df.empty else str(df.iloc[0]["date"])


def _latest_date(db) -> str:
    df = db.query("SELECT date FROM market_daily ORDER BY date DESC LIMIT 1")
    return "" if df.empty else str(df.iloc[0]["date"])


@portfolio_app.command("import")
def portfolio_import(
    date: str = typer.Option("", help="持仓日期 YYYY-MM-DD，默认最新交易日"),
    file: str = typer.Option("", "--file", "-f", help="券商持仓文本/截图路径"),
    text: str = typer.Option("", "--text", "-t", help="直接粘贴持仓文本"),
    image: str = typer.Option("", "--image", help="持仓截图路径（OCR）"),
    cash: float = typer.Option(-1, help="可用资金，-1=不覆盖"),
    total_equity: float = typer.Option(-1, help="总资产，-1=不覆盖"),
    force: bool = typer.Option(False, help="低置信度仍强制入库"),
    save: bool = typer.Option(True, help="是否入库，--no-save 仅预览"),
) -> None:
    """解析券商持仓（文本优先，截图 OCR 可选）→ 预览 → 确认入库 → 自动对账。"""
    import shutil
    from pathlib import Path

    from qd.ocr.table import image_to_snapshot
    from qd.portfolio.reconcile import reconcile
    from qd.portfolio.text_parser import parse_file, parse_text
    from qd.portfolio.valuation import enrich, persist_snapshot

    cfg, db = _db()
    date = date or _latest_date(db)
    if not date:
        typer.echo("缺少日期且无 market_daily，请先构建特征")
        raise typer.Exit(code=2)

    if image:
        snapshot = image_to_snapshot(image, date)
        raw_source = Path(image)
    elif file:
        path = Path(file)
        if path.suffix.lower() in (".png", ".jpg", ".jpeg", ".bmp", ".webp"):
            snapshot = image_to_snapshot(path, date)
        else:
            snapshot = parse_file(path, date)
        raw_source = path
    elif text:
        snapshot = parse_text(text, date)
        raw_source = None
    else:
        typer.echo("请提供 --file、--text 或 --image")
        raise typer.Exit(code=2)

    if cash >= 0:
        snapshot.cash = cash
    if total_equity >= 0:
        snapshot.total_equity = total_equity
    enrich(db, snapshot)

    preview = snapshot.to_dict()
    typer.echo(json.dumps(preview, ensure_ascii=False, indent=2, default=str))
    if snapshot.needs_confirm and not force:
        typer.echo(
            "\n解析置信度不足或合计差异 >1%：已阻止入库。请修正文本后重试，或加 --force 强制保存。"
        )
        raise typer.Exit(code=2)
    if not save:
        return

    portfolio_dir = Path(cfg["app"]["portfolio_dir"]) / date
    portfolio_dir.mkdir(parents=True, exist_ok=True)
    if raw_source is not None and Path(raw_source).exists():
        archived = portfolio_dir / f"{snapshot.source}_{Path(raw_source).name}"
        shutil.copyfile(raw_source, archived)
        snapshot.raw_path = str(archived)
    elif text:
        archived = portfolio_dir / f"{snapshot.source}_holdings.txt"
        archived.write_text(text, encoding="utf-8")
        snapshot.raw_path = str(archived)

    saved = persist_snapshot(db, snapshot)
    plan_date = _prev_trade_date(db, date)
    rec = reconcile(db, snapshot, cfg, plan_date or None) if plan_date else {"trades": [], "summary": {}}
    typer.echo(json.dumps({"saved": saved, "reconcile": rec}, ensure_ascii=False, default=str))


@portfolio_app.command("reconcile")
def portfolio_reconcile(
    date: str = typer.Option("", help="持仓日期 YYYY-MM-DD，默认最新快照"),
    plan_date: str = typer.Option("", help="计划日（默认上一交易日）"),
) -> None:
    """与上一快照对账，推断买卖，并对比昨日计划执行偏差。"""
    from qd.portfolio.reconcile import reconcile
    from qd.portfolio.valuation import load_snapshot

    cfg, db = _db()
    if not date:
        df = db.query("SELECT trade_date FROM portfolio_snapshots ORDER BY trade_date DESC LIMIT 1")
        date = "" if df.empty else str(df.iloc[0]["trade_date"])
    snapshot = load_snapshot(db, date)
    if snapshot is None:
        typer.echo(f"{date} 没有持仓快照，请先 portfolio import")
        raise typer.Exit(code=2)
    result = reconcile(db, snapshot, cfg, plan_date or _prev_trade_date(db, date) or None)
    typer.echo(json.dumps(result, ensure_ascii=False, indent=2, default=str))


@portfolio_app.command("analyze")
def portfolio_analyze(
    date: str = typer.Option("", help="持仓日期 YYYY-MM-DD，默认最新快照"),
    plan_date: str = typer.Option("", help="计划日（默认上一交易日）"),
) -> None:
    """生成 HOLD/ADD/REDUCE/EXIT/STOP 建议与目标股数。"""
    from qd.portfolio.advice import build_advice
    from qd.portfolio.valuation import load_snapshot

    cfg, db = _db()
    if not date:
        df = db.query("SELECT trade_date FROM portfolio_snapshots ORDER BY trade_date DESC LIMIT 1")
        date = "" if df.empty else str(df.iloc[0]["trade_date"])
    snapshot = load_snapshot(db, date)
    if snapshot is None:
        typer.echo(f"{date} 没有持仓快照，请先 portfolio import")
        raise typer.Exit(code=2)
    result = build_advice(db, cfg, snapshot, plan_date or _prev_trade_date(db, date) or None)
    typer.echo(json.dumps(result, ensure_ascii=False, indent=2, default=str))


@portfolio_app.command("equity")
def portfolio_equity(
    start: str = typer.Option("1900-01-01", help="开始日期"),
    end: str = typer.Option("2999-12-31", help="结束日期"),
) -> None:
    """实际收益曲线与回撤。"""
    from qd.portfolio.valuation import equity_curve

    cfg, db = _db()
    curve = equity_curve(db, start, end)
    typer.echo(curve.to_string(index=False) if not curve.empty else "暂无持仓收益记录")


# ---------------------------------------------------------------------------
# 自适应校准、影子回测与回测日报
# ---------------------------------------------------------------------------
@app.command("calibrate")
def calibrate_cmd(
    date: str = typer.Option("", help="校准日 YYYY-MM-DD，默认最新交易日"),
    mode: str = typer.Option("weekly", help="weekly / manual / trigger"),
    shadow: bool = typer.Option(True, "--shadow/--no-shadow", help="是否先用影子回测验证"),
    apply: bool = typer.Option(True, help="是否应用（--no-apply 仅预演）"),
    force: bool = typer.Option(False, help="样本不足时仍强制校准（仅手动）"),
) -> None:
    """每周校准：阶段画像 → 参数建议 → 影子验证 → 生效。"""
    from qd.learn.calibrate import calibrate

    cfg, db = _db()
    date = date or _latest_date(db)
    if not date:
        typer.echo("market_daily 为空，请先 build-features")
        raise typer.Exit(code=2)
    result = calibrate(db, cfg, date, mode=mode, apply=apply, shadow_verify=shadow, force=force)
    typer.echo(json.dumps(result, ensure_ascii=False, indent=2, default=str))


@app.command("learn-report")
def learn_report(
    date: str = typer.Option("", help="报告日期 YYYY-MM-DD，默认最新交易日"),
    write: bool = typer.Option(True, help="是否写入 data/reports"),
) -> None:
    """生成中文回测日报：情绪、regime、生效参数、策略表现与校准记录。"""
    from qd.learn.report import build_learning_report

    cfg, db = _db()
    date = date or _latest_date(db)
    if not date:
        typer.echo("market_daily 为空，请先 build-features")
        raise typer.Exit(code=2)
    result = build_learning_report(db, cfg, date, write=write)
    typer.echo(result["text"])
    if result.get("path"):
        typer.echo(f"\n已写入 {result['path']}")


@app.command("backtest-report")
def backtest_report(
    date: str = typer.Option("", help="报告日期 YYYY-MM-DD，默认最新交易日"),
    write: bool = typer.Option(True, help="是否写入 data/reports"),
) -> None:
    """回测日报别名：与 learn-report 等价。"""
    learn_report(date=date, write=write)


@app.command("shadow")
def shadow_cmd(
    end: str = typer.Option("", help="影子窗口结束日，默认最新交易日"),
    window: int = typer.Option(20, help="影子回测窗口交易日数"),
    base_version: str = typer.Option("", help="旧参数版本，默认当前生效版本"),
    candidate_version: str = typer.Option("", help="新参数版本，默认上一版本"),
) -> None:
    """影子回测：同一窗口对比新旧参数的收益与回撤。"""
    from qd.learn.params import active_params, load_params, params_from_config
    from qd.shadow.runner import run_shadow

    cfg, db = _db()
    end = end or _latest_date(db)
    if not end:
        typer.echo("market_daily 为空，请先 build-features")
        raise typer.Exit(code=2)
    if base_version:
        base_ver, base = base_version, load_params(db, base_version)
    else:
        base_ver, base = active_params(db, cfg)
    if candidate_version:
        new_ver, new = candidate_version, load_params(db, candidate_version)
    else:
        df = db.query(
            "SELECT version FROM model_params WHERE version <> ? ORDER BY created_at DESC, version DESC LIMIT 1",
            (base_ver,),
        )
        if df.empty:
            new_ver, new = "config", params_from_config(cfg)
        else:
            new_ver = str(df.iloc[0]["version"])
            new = load_params(db, new_ver)
    if base is None or new is None:
        typer.echo("参数版本不存在")
        raise typer.Exit(code=2)
    result = run_shadow(db, cfg, base, new, end, window=window, version=new_ver)
    payload = {
        "shadow_id": result["shadow_id"],
        "passed": result["passed"],
        "comparison": result["comparison"],
        "old_metrics": result["old"]["metrics"],
        "new_metrics": result["new"]["metrics"],
    }
    typer.echo(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


@app.command("rollback")
def rollback_cmd(
    to_version: str = typer.Option("", help="目标版本，默认上一版本"),
    reason: str = typer.Option("manual", help="回滚原因"),
) -> None:
    """回滚参数版本，并写入 calibration_log。"""
    from qd.learn.calibrate import rollback

    cfg, db = _db()
    result = rollback(db, cfg, to_version or None, reason=reason)
    typer.echo(json.dumps(result, ensure_ascii=False, indent=2, default=str))


# ---------------------------------------------------------------------------
# 竞价采集与微调
# ---------------------------------------------------------------------------
@app.command("capture-auction")
def capture_auction_cmd(
    date: str = typer.Option("", help="交易日 YYYY-MM-DD，默认今天"),
    plan_date: str = typer.Option("", help="计划日（T 日），默认最近一次 signals 日期"),
    codes: str = typer.Option("", help="指定候选代码，逗号分隔；默认取 signals 前 N 只"),
    finalize: bool = typer.Option(False, "--finalize/--no-finalize", help="抓取后立即生成最终买入清单"),
    write: bool = typer.Option(True, help="是否归档到 auction_snapshots/auction_daily"),
) -> None:
    """9:15–9:26 抓取候选竞价路径（只抓候选池，不扫全市场）。"""
    from qd.sync.auction_capture import capture_auction, finalize_auction

    cfg, db = _db()
    code_list = [c.strip() for c in codes.split(",") if c.strip()] or None
    if finalize:
        result = finalize_auction(db, cfg, date or None, plan_date or None, provider=None, write=write)
    else:
        result = capture_auction(db, cfg, date or None, plan_date or None, codes=code_list, write=write)
    typer.echo(json.dumps(result, ensure_ascii=False, indent=2, default=str))


@app.command("auction-decisions")
def auction_decisions_cmd(
    date: str = typer.Option("", help="交易日 YYYY-MM-DD，默认今天"),
    plan_date: str = typer.Option("", help="计划日（T 日），默认最近一次 signals 日期"),
) -> None:
    """查看竞价最终清单（direct_buy/wait/cancel）。"""
    from qd.predict.auction_adjust import build_decisions
    from qd.sync.auction_capture import latest_signals_date
    from qd.utils.calendar import now_cn

    cfg, db = _db()
    date = date or now_cn().date().isoformat()
    plan = plan_date or latest_signals_date(db, date)
    result = build_decisions(db, cfg, date, plan_date=plan, write=False)
    typer.echo(json.dumps(result, ensure_ascii=False, indent=2, default=str))


@app.command("archive-minutes")
def archive_minutes_cmd(
    date: str = typer.Option("", help="交易日 YYYY-MM-DD，默认今天"),
    limit: int = typer.Option(0, help="只归档前 N 只（联调用，0=全市场）"),
    interval: float = typer.Option(-1.0, help="逐只请求间隔秒；<0 用配置值"),
    force: bool = typer.Option(False, help="忽略已完成标记，强制重拉"),
) -> None:
    """收盘后全市场 1 分钟分时 + 竞价归档；运行前请先停止 serve，避免 DuckDB 写入锁冲突。"""
    from qd.sync.minute_archive import archive_minute_day

    cfg, db = _db()
    cfg_interval = (cfg.get("schedule", {}) or {}).get("minute_archive_interval", 0.2)
    result = archive_minute_day(
        db, cfg, date or None, limit=limit or None,
        interval=cfg_interval if interval < 0 else interval, force=force,
    )
    typer.echo(json.dumps(result, ensure_ascii=False, indent=2, default=str))


# ---------------------------------------------------------------------------
# Web API 与调度器
# ---------------------------------------------------------------------------
@app.command("serve")
def serve(
    host: str = typer.Option("127.0.0.1", help="监听地址"),
    port: int = typer.Option(8000, help="端口"),
    reload: bool = typer.Option(False, "--reload/--no-reload", help="开发热重载"),
    scheduler: bool = typer.Option(False, "--scheduler/--no-scheduler", help="随 API 启动调度器"),
) -> None:
    """启动 FastAPI（默认同时托管 admin/dist）。"""
    import os

    import uvicorn

    if scheduler:
        os.environ["QD_SCHEDULER"] = "1"
    typer.echo(f"API: http://{host}:{port}  文档: http://{host}:{port}/docs")
    uvicorn.run("qd.api.app:app", host=host, port=port, reload=reload)


@app.command("schedule")
def schedule_cmd() -> None:
    """独立运行 APScheduler（收盘同步、竞价抓取、日报、周度校准）。"""
    import threading

    from qd.scheduler import start_scheduler

    # 独立调度没有 API 的启动流程，也需要在首轮写入前补齐旧库字段。
    cfg, _ = _db()
    scheduler = start_scheduler(cfg)
    for job in scheduler.get_jobs():
        typer.echo(f"{job.id}: {job.name} 下次 {job.next_run_time}")
    typer.echo("调度器运行中，Ctrl+C 退出")
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        scheduler.shutdown(wait=False)


if __name__ == "__main__":
    app()
