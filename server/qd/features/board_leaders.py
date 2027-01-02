"""按已收盘交易日的行情、当前成分快照，找出各行业和概念的前三名。"""

from __future__ import annotations

from typing import Literal

from qd.config import DEFAULT_CONFIG
from qd.features.board_category import classify_board
from qd.store.db import Database


# 与 ladder.compute_concept_theme_daily 一致，板数相同时依次看首封时间、封单额、成交额和代码。
# 未涨停的股票不比首封与封单，按当日涨幅、成交额、代码排。
_ORDER = {
    "ladder": """boards DESC,
                 first_seal_time ASC NULLS LAST,
                 seal_amount DESC NULLS LAST,
                 CASE WHEN NOT is_zt THEN pct_chg END DESC NULLS LAST,
                 amount DESC NULLS LAST, code""",
    "change": "pct_chg DESC, amount DESC NULLS LAST, code",
}


def _clock_sql(expr: str) -> str:
    """将 HHMMSS / HH:MM:SS 清洗为合法交易时段 HH:MM:SS，脏值返回 NULL。"""
    digits = f"lpad(regexp_replace(trim(coalesce({expr}, '')), ':', '', 'g'), 6, '0')"
    return (
        f"CASE WHEN regexp_matches({digits}, '^[0-9]{{2}}[0-5][0-9][0-5][0-9]$') "
        f"AND ({digits} BETWEEN '092500' AND '113000' OR {digits} BETWEEN '130000' AND '150000') "
        f"THEN substr({digits}, 1, 2) || ':' || substr({digits}, 3, 2) || ':' || substr({digits}, 5, 2) END"
    )

# 派生特征和涨停池均缺失时，按 features.limit 的非 ST 沪深股票规则推算。
# 昨收可能由收盘价减涨跌额得到。先还原为整数分，避免浮点误差使半分向下舍入。
_LIMIT_UP = """
    b.preclose > 0 AND isfinite(b.preclose) AND
    round(b.close * 100) = round(round(b.preclose * 100) *
        CASE WHEN left(b.code, 3) IN ('300','301','302','688','689') THEN 12 ELSE 11 END / 10)
"""


def board_leaders(
    db: Database, date: str, mode: Literal["ladder", "change"] = "ladder", *,
    min_list_days: int = DEFAULT_CONFIG["universe"]["min_list_days"],
) -> list[dict]:
    """只读一天的有效样本，未建派生特征时按日线补算连续涨停。

    先给个股排全市场顺序，再展开一股多概念；同一只股票可同时是多个板块的龙头。
    组内计数在截取前完成。返回板块内全部涨停股，不足 3 只时补足至前 3 名。
    概念使用现有成分，as_of 为成分快照日期。
    """
    first_seal_expr = (
        f"coalesce({_clock_sql('f.official_first_seal')}, "
        f"{_clock_sql('z.first_seal_time')}, "
        f"{_clock_sql('lr.first_seal_time')})"
    )
    last_seal_expr = f"coalesce({_clock_sql('z.last_seal_time')}, {_clock_sql('lr.last_seal_time')})"
    frame = db.query(
        f"""
        WITH sessions AS (
            SELECT date, row_number() OVER (ORDER BY date DESC) - 1 AS days_ago
            FROM (
                SELECT date FROM trade_calendar WHERE date <= ?
                UNION SELECT date FROM daily_bars WHERE date <= ?
            )
        ),
        quotes AS (
            SELECT b.code, coalesce(nullif(s.name,''), f.name, '') AS name,
                   coalesce(nullif(trim(s.industry),''),trim(f.industry),'') AS industry,
                   b.close, b.amount,
                   coalesce(b.pct_chg, f.pct_chg, CASE WHEN b.preclose > 0 AND isfinite(b.preclose)
                            THEN (b.close / b.preclose - 1) * 100 END) AS change_pct,
                   coalesce(f.is_zt, z.code IS NOT NULL OR ({_LIMIT_UP}), FALSE) AS is_zt,
                   coalesce(nullif(f.boards, 0), z.boards) AS known_boards,
                   coalesce(f.official_seal_amount, z.seal_amount) AS seal,
                   {first_seal_expr} AS first_seal_time,
                   {last_seal_expr} AS last_seal_time
            FROM daily_bars b
            LEFT JOIN stock_basic s USING(code)
            LEFT JOIN stock_daily_features f USING(code,date)
            LEFT JOIN zt_pool z USING(code,date)
            LEFT JOIN stock_limit_reason lr USING(code,date)
            LEFT JOIN sessions listed ON listed.date = s.list_date
            WHERE b.date = ? AND b.trade_status IS DISTINCT FROM 'suspended'
              AND b.close > 0 AND isfinite(b.close) AND isfinite(change_pct)
              AND (b.amount IS NULL OR (b.amount > 0 AND isfinite(b.amount)))
              AND (b.volume IS NULL OR b.volume > 0)
              AND NOT coalesce(b.is_st, f.is_st, coalesce(s.is_st, FALSE) OR
                    regexp_matches(upper(regexp_replace(coalesce(s.name,f.name,''), '[ 　]', '', 'g')),
                                   '^S?[*]?ST|退$'))
              AND regexp_matches(b.code, '^(00|30|60|68)[0-9]{{4}}$') AND s.board IS DISTINCT FROM 'bj'
              AND (s.out_date IS NULL OR s.out_date = '' OR s.out_date >= b.date)
              AND (s.list_date IS NULL OR s.list_date <= b.date)
              AND (listed.days_ago IS NULL OR listed.days_ago >= ?)
        ),
        -- 只追溯缺板数的当日涨停股。交易日倒序号与涨停日倒序号相等，才是连续涨停。
        past_limits AS (
            SELECT b.code, d.days_ago, row_number() OVER (PARTITION BY b.code ORDER BY b.date DESC) AS seq
            FROM daily_bars b JOIN sessions d USING(date)
            SEMI JOIN (SELECT code FROM quotes WHERE is_zt AND coalesce(known_boards,0) < 1) q USING(code)
            WHERE d.days_ago > 0 AND b.trade_status IS DISTINCT FROM 'suspended'
              AND NOT coalesce(b.is_st,FALSE) AND {_LIMIT_UP}
        ),
        streaks AS (
            SELECT code, count(*) + 1 AS boards FROM past_limits WHERE days_ago = seq GROUP BY code
        ),
        stocks AS (
            SELECT q.code, q.name, q.industry, q.close, q.amount, q.change_pct AS pct_chg, q.is_zt,
                   CASE WHEN q.is_zt THEN greatest(q.known_boards, s.boards, 1) ELSE 0 END AS boards,
                   CASE WHEN q.is_zt AND isfinite(q.seal) THEN q.seal END AS seal_amount,
                   CASE WHEN q.is_zt THEN q.first_seal_time END AS first_seal_time,
                   CASE WHEN q.is_zt THEN q.last_seal_time END AS last_seal_time
            FROM quotes q LEFT JOIN streaks s USING(code)
        ),
        ranked AS (
            SELECT *, row_number() OVER (ORDER BY {_ORDER[mode]}) AS strength_rank FROM stocks
        ),
        members AS (
            SELECT code, 'industry' AS kind, 'IND_' || industry AS theme_code,
                   regexp_replace(industry,'^[A-Z][0-9][0-9]','') AS theme_name,
                   TRUE AS is_active, '' AS as_of, '' AS concept_reason
            FROM ranked WHERE industry <> ''
            UNION ALL
            SELECT m.code, 'concept', m.theme_code,
                   coalesce(nullif(r.theme_name,''), nullif(m.theme_name,''), m.theme_code),
                   coalesce(r.is_active, TRUE), coalesce(m.as_of, ''), coalesce(m.concept_reason, '')
            FROM stock_theme_membership m LEFT JOIN theme_registry r USING(theme_code)
            WHERE m.theme_code <> '' AND m.source IS DISTINCT FROM 'industry'
        )
        SELECT m.kind, m.theme_code, m.theme_name, m.is_active, max(m.as_of) OVER grp AS as_of,
               count(*) OVER grp AS member_count, count(*) FILTER (WHERE r.is_zt) OVER grp AS zt_count,
               r.code, r.name, r.close, r.pct_chg, r.amount, r.boards, r.is_zt, r.seal_amount, FALSE AS is_st,
               r.first_seal_time, r.last_seal_time, m.concept_reason
        FROM ranked r JOIN members m USING(code)
        WINDOW grp AS (PARTITION BY m.kind, m.theme_code)
        QUALIFY r.is_zt OR row_number() OVER (grp ORDER BY r.strength_rank) <= 3
        ORDER BY r.strength_rank, zt_count DESC, m.kind DESC, m.is_active DESC, m.theme_code
        """,
        (date, date, date, min_list_days),
    )
    groups = {}
    for row in frame.astype(object).where(frame.notna(), None).to_dict("records"):
        key = row["kind"], row["theme_code"]
        stock = {field: row.pop(field) for field in (
            "code", "name", "close", "pct_chg", "amount", "boards", "is_zt", "seal_amount", "is_st",
            "first_seal_time", "last_seal_time", "concept_reason",
        )}
        groups.setdefault(
            key,
            {**row, "category": classify_board(row["kind"], row["theme_code"], row["theme_name"]), "leaders": []},
        )["leaders"].append(stock)
    return list(groups.values())
