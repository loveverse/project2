"""龙虎榜复盘。金额为披露口径的元，涨跌幅为百分点。"""

from __future__ import annotations

from collections import defaultdict
from functools import lru_cache
from typing import Literal

import pandas as pd
import yaml

from qd.config import CONFIG_DIR
from qd.store.db import Database

Kind = Literal["alias", "seat", "stock"]
Period = Literal["daily", "multi"]
Direction = Literal["all", "buy", "sell"]


@lru_cache(maxsize=1)
def _defaults() -> dict[tuple[str, str], dict]:
    rows = yaml.safe_load((CONFIG_DIR / "lhb_seats.yaml").read_text(encoding="utf-8"))
    return {
        (row["seat"], row["alias"]): {
            "valid_from": None, "valid_to": None, **row,
            "enabled": True, "builtin": True, "edited": False,
        }
        for row in rows
    }


def mappings(db: Database) -> list[dict]:
    """本地修订覆盖同名预置关联，不修改原始成交。"""
    result = _defaults().copy()
    for row in db.query("SELECT * FROM lhb_mapping").to_dict("records"):
        key = row["seat"], row["alias"]
        result[key] = {**row, "builtin": key in result, "edited": True}
    return sorted(result.values(), key=lambda row: (row["alias"], row["seat"]))


def board(db: Database, day: str, links: list[dict]) -> list[dict]:
    by_seat = defaultdict(list)
    for link in links:
        if not link["enabled"] or (link["valid_from"] and day < link["valid_from"]):
            continue
        if not link["valid_to"] or day <= link["valid_to"]:
            by_seat[link["seat"]].append(link["alias"])

    # 一次 JOIN 读取同一批次的榜单和席位，避免强制刷新时出现新旧混合。
    frame = db.query(
        """
        SELECT b.*, s.seat, s.buy_rank, s.sell_rank, s.buy seat_buy, s.sell seat_sell, s.net seat_net
        FROM lhb_board b LEFT JOIN lhb_seat s USING (date,code,period) WHERE b.date = ?
        ORDER BY b.net DESC, b.code, b.period, s.buy_rank NULLS LAST, s.sell_rank
        """,
        (day,),
    )
    result = {}
    for row in frame.astype(object).where(frame.notna(), None).to_dict("records"):
        seat = {key: row.pop(key) for key in ("seat", "buy_rank", "sell_rank")}
        for key in ("buy", "sell", "net"):
            seat[key] = row.pop("seat_" + key)
        entry = result.setdefault((row["code"], row["period"]), {**row, "seats": []})
        if seat["seat"]:
            seat["aliases"] = by_seat[seat["seat"]]
            entry["seats"].append(seat)
    return list(result.values())


def _events(db: Database, kind: Kind, period: Period, start: str, end: str) -> tuple[str, list]:
    """一个样本对应一个对象、交易日、股票和榜期。榜单金额不由席位相加推算。"""
    params = [period, start, end]
    if kind == "stock":
        return """
            SELECT code AS subject, date, code, name, buy, sell, net
            FROM lhb_board WHERE period = ? AND date BETWEEN ? AND ?
        """, params

    join = ""
    subject = "s.seat"
    if kind == "alias":
        # 有效期边界均包含当日；一席多标签时按各自标签分别研究。
        links = [link for link in mappings(db) if link["enabled"]]
        params = [[link[col] for link in links] for col in ("alias", "seat", "valid_from", "valid_to")] + params
        join = """
            JOIN (SELECT unnest(?::VARCHAR[]) tag, unnest(?::VARCHAR[]) seat,
                         unnest(?::VARCHAR[]) since_day, unnest(?::VARCHAR[]) until_day) m
              ON s.seat = m.seat AND (m.since_day IS NULL OR s.date >= m.since_day)
             AND (m.until_day IS NULL OR s.date <= m.until_day)
        """
        subject = "m.tag"
    return f"""
        SELECT {subject} AS subject, s.date, s.code, b.name,
               round(SUM(s.buy), 2) AS buy, round(SUM(s.sell), 2) AS sell, round(SUM(s.net), 2) AS net
        FROM lhb_seat s JOIN lhb_board b USING(date, code, period) {join}
        WHERE s.period = ? AND s.date BETWEEN ? AND ?
        GROUP BY 1, 2, 3, 4
    """, params


def ranking(db: Database, kind: Kind, period: Period, start: str, end: str) -> pd.DataFrame:
    events, params = _events(db, kind, period, start, end)
    label = "arg_max(name, date)" if kind == "stock" else "subject"
    return db.query(
        f"""
        WITH events AS ({events})
        SELECT subject, {label} AS label, COUNT(*) AS appearances, round(SUM(net), 2) AS net, MAX(date) AS last_day
        FROM events GROUP BY subject ORDER BY appearances DESC, net DESC, subject
        """,
        params,
    )


def history(
    db: Database, kind: Kind, subject: str, period: Period, start: str, end: str,
    direction: Direction, as_of: str,
) -> pd.DataFrame:
    """用交易日历定位 T+n，不将停牌、缺失行情、缺失复权因子或未到期样本算作零收益。"""
    events, params = _events(db, kind, period, start, end)
    condition = {"all": "TRUE", "buy": "net > 0", "sell": "net < 0"}[direction]
    # 区间仅约束上榜日，后续表现观测至最近已收盘交易日。各期独立取样。
    return db.query(
        f"""
        WITH events AS ({events}),
        selected AS (
            SELECT * FROM events WHERE subject = ? AND {condition}
        ),
        calendar AS (
            SELECT date, row_number() OVER (ORDER BY date) AS idx
            FROM trade_calendar WHERE date BETWEEN ? AND ?
        ),
        prices AS (
            SELECT p.code, c.idx, p.close * a.factor AS price, a.source
            FROM daily_bars p JOIN adj_factors a USING (date, code)
            JOIN calendar c USING (date)
            WHERE p.code IN (SELECT code FROM selected) AND p.date BETWEEN ? AND ?
              AND p.close > 0 AND a.factor > 0 AND coalesce(a.quality,'') <> 'failed'
              AND coalesce(p.trade_status,'normal') <> 'suspended'
        ),
        observed AS (
            SELECT e.*, c.idx, p.price, p.source
            FROM selected e LEFT JOIN calendar c USING (date)
            LEFT JOIN prices p ON p.code = e.code AND p.idx = c.idx
        )
        SELECT o.date, o.code, o.name, o.buy, o.sell, o.net,
               100 * (d1.price / o.price - 1) AS ret1,
               100 * (d3.price / o.price - 1) AS ret3,
               100 * (d5.price / o.price - 1) AS ret5
        FROM observed o
        LEFT JOIN prices d1 ON d1.code = o.code AND d1.idx = o.idx + 1 AND d1.source IS NOT DISTINCT FROM o.source
        LEFT JOIN prices d3 ON d3.code = o.code AND d3.idx = o.idx + 3 AND d3.source IS NOT DISTINCT FROM o.source
        LEFT JOIN prices d5 ON d5.code = o.code AND d5.idx = o.idx + 5 AND d5.source IS NOT DISTINCT FROM o.source
        ORDER BY o.date DESC, o.net DESC, o.code
        """,
        [*params, subject, start, as_of, start, as_of],
    )


def summarize(frame: pd.DataFrame) -> dict:
    result = {
        "appearances": len(frame), "days": int(frame["date"].nunique()), "stocks": int(frame["code"].nunique()),
        **{field: round(float(frame[field].sum()), 2) for field in ("buy", "sell", "net")},
    }
    for field in ("ret1", "ret3", "ret5"):
        values = frame[field].dropna().round(8)
        result[field] = {
            "count": len(values),
            "mean": float(values.mean()) if len(values) else None,
            "positive_pct": float((values > 0).mean() * 100) if len(values) else None,
        }
    return result
