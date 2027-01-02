"""只读核对沪深日线。以交易日历和历史上市区间为准，不触发启动自检或联网。"""

from __future__ import annotations

import csv
import datetime as dt
import json
from collections import Counter
from pathlib import Path

import duckdb

from qd.utils.calendar import now_cn

# 固定列白名单，数据仓不随业务库新增列自动扩展。
COLUMNS = {
    "trade_calendar": "date",
    "stock_basic": "code,name,board,industry,list_date,out_date,is_st,source",
    "daily_bars": "code,date,open,high,low,close,preclose,volume,amount,turnover,pct_chg,is_st,trade_status,source",
    "adj_factors": "code,date,factor,source,quality",
}
# 与 stock_basic 沪深板块一致，含创业板、科创板，不按当前在市或 ST 状态过滤。
CODE = "regexp_full_match(code, '(000|001|002|003|300|301|302|600|601|603|605|688|689)[0-9]{3}')"
NON_BLOCKING = {"suspended", "normal_zero_volume"}


def window(conn: duckdb.DuckDBPyConnection, start=None, end=None, *, now=None) -> tuple[str, str]:
    """默认 (最近已收盘交易日 - 12 个月, 最近已收盘交易日]。不猜测未覆盖的日期。"""
    now = now or now_cn()
    cutoff = now.date() - dt.timedelta(days=int(now.hour < 15))
    latest = conn.execute("SELECT max(date) FROM trade_calendar WHERE date <= ?", [cutoff.isoformat()]).fetchall()[0][0]
    if not latest:
        raise ValueError("交易日历中没有已收盘交易日")
    last = dt.date.fromisoformat(end or latest)
    if last.isoformat() > latest:
        raise ValueError(f"结束日期超过最近已收盘交易日 {latest}")
    if start:
        first = dt.date.fromisoformat(start)
    else:
        first = conn.execute("SELECT CAST(?::DATE - INTERVAL 1 YEAR AS DATE) + 1", [last]).fetchall()[0][0]
    if first > last:
        raise ValueError("开始日期晚于结束日期")
    return first.isoformat(), last.isoformat()


def _prepare(conn, start, end):
    # 仅创建连接内临时视图。日期先转换为规范的 ISO 日期再拼入视图定义。
    start, end = (dt.date.fromisoformat(d).isoformat() for d in (start, end))
    period = f"date BETWEEN '{start}' AND '{end}'"
    filters = {
        "trade_calendar": period,
        "stock_basic": f"""{CODE} AND board IN ('sh','sz','cy','kc')
            AND coalesce(nullif(list_date,''), '0000-01-01') <= '{end}'
            AND coalesce(nullif(out_date,''), '9999-12-31') > '{start}'""",
        "daily_bars": f"{period} AND {CODE}",
        "adj_factors": f"{period} AND {CODE}",
    }
    for name, cols in COLUMNS.items():
        conn.execute(f"CREATE OR REPLACE TEMP VIEW hs_{name} AS SELECT {cols} FROM {name} WHERE {filters[name]}")
    conn.execute("""
        CREATE OR REPLACE TEMP VIEW hs_expected AS
        SELECT code, date FROM hs_stock_basic CROSS JOIN hs_trade_calendar
        WHERE date >= coalesce(nullif(list_date,''), '0000-01-01')
          AND date < coalesce(nullif(out_date,''), '9999-12-31')
    """)


def audit(conn, start, end, report_dir: Path | None = None) -> dict:
    """返回覆盖摘要，可将逐项差异流式写入 CSV。停牌和正常零量不改写原始行情。"""
    _prepare(conn, start, end)
    totals = {name: conn.execute(f"SELECT count(*) FROM hs_{name}").fetchall()[0][0] for name in COLUMNS}
    expected, stocks = conn.execute("SELECT count(*), count(DISTINCT code) FROM hs_expected").fetchone()
    if not expected:
        raise ValueError("区间内无可核验的沪深股票日，请检查交易日历与股票基础信息")

    checks = {
        "unknown_list_date": "SELECT code, '' AS date FROM hs_stock_basic WHERE try_cast(list_date AS DATE) IS NULL",
        "missing_day": """SELECT '' AS code, date FROM hs_trade_calendar
                          ANTI JOIN hs_daily_bars USING(date)""",
        "suspended": "SELECT code,date FROM hs_daily_bars WHERE trade_status='suspended'",
        "normal_zero_volume": "SELECT code,date FROM hs_daily_bars WHERE trade_status='normal' AND volume=0",
        "invalid_bar": """SELECT code,date FROM hs_daily_bars WHERE
            NOT coalesce(isfinite(open) AND isfinite(high) AND isfinite(low) AND isfinite(close)
                AND isfinite(volume) AND isfinite(amount) AND volume>=0 AND amount>=0
                AND low>0 AND low<=least(open,close) AND high>=greatest(open,close), false)""",
        "invalid_factor": """SELECT code,date FROM hs_adj_factors
            WHERE factor IS NULL OR NOT isfinite(factor) OR factor<=0""",
        "failed_factor": "SELECT code,date FROM hs_adj_factors WHERE lower(trim(quality))='failed'",
    }
    for kind, table in (("bar", "hs_daily_bars"), ("factor", "hs_adj_factors")):
        checks[f"missing_{kind}"] = f"SELECT code,date FROM hs_expected ANTI JOIN {table} USING(code,date)"
        checks[f"extra_{kind}"] = f"SELECT code,date FROM {table} ANTI JOIN hs_expected USING(code,date)"
        checks[f"duplicate_{kind}"] = f"SELECT code,date FROM {table} GROUP BY code,date HAVING count(*)>1"

    counts = Counter()
    if report_dir is not None:
        report_dir.mkdir(parents=True, exist_ok=True)
    out = (report_dir / "details.csv").open("w", encoding="utf-8", newline="") if report_dir else None
    try:
        if out:
            writer = csv.writer(out)
            writer.writerow(["issue", "code", "date"])
        for issue, query in checks.items():
            if not out:
                counts[issue] = conn.execute(f"SELECT count(*) FROM ({query})").fetchall()[0][0]
                continue
            cursor = conn.execute(query + " ORDER BY date,code")
            while rows := cursor.fetchmany(4096):
                writer.writerows((issue, code, date) for code, date in rows)
                counts[issue] += len(rows)
    finally:
        if out:
            out.close()

    summary = {
        "start": start, "end": end, "rows": totals, "expected_stock_days": expected, "stocks": stocks,
        "issues": {name: counts[name] for name in checks},
        "complete": not any(counts[name] for name in checks if name not in NON_BLOCKING),
    }
    if report_dir:
        (report_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary
