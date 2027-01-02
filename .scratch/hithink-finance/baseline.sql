-- 只读检查。以 (date, code) 对齐，每一行代表一只股票在一个交易日的记录。
-- 1. 日线和派生特征的已有覆盖范围。不同表服务不同流程，不能据此断定任务失败。
SELECT dataset, min(date) AS first_date, max(date) AS last_date, count(*) AS days
FROM (
    SELECT DISTINCT 'daily_bars' AS dataset, date FROM daily_bars
    UNION ALL SELECT DISTINCT 'market_daily', date FROM market_daily
    UNION ALL SELECT DISTINCT 'stock_daily_features', date FROM stock_daily_features
    UNION ALL SELECT DISTINCT 'stock_limit_reason', date FROM stock_limit_reason
    UNION ALL SELECT DISTINCT 'stock_auction_bars', date FROM stock_auction_bars
) GROUP BY dataset ORDER BY dataset;

-- 2. 按本库标签统计，不把池内没有行的日期记成零家。
SELECT pool, quality, min(date) AS first_date, max(date) AS last_date,
       count(DISTINCT date) AS days, count(*) AS records
FROM (
    SELECT 'zt_pool' AS pool, date, quality FROM zt_pool
    UNION ALL SELECT 'zb_pool', date, quality FROM zb_pool
    UNION ALL SELECT 'dt_pool', date, quality FROM dt_pool
) GROUP BY pool, quality ORDER BY pool, quality;

-- 3. 左侧为涨停池，右侧是原有同花顺网页来源。此处不涉及新 API。
SELECT z.quality, count(*) AS pool_rows, count(r.code) AS matched,
       count(*) FILTER (WHERE z.boards <> r.boards) AS board_diff,
       count(*) FILTER (WHERE z.boards <> r.boards
         AND regexp_matches(r.boards_desc, '[0-9]+天[0-9]+板')) AS window_text_diff,
       count(*) FILTER (WHERE z.seal_amount IS NULL) AS no_seal,
       count(*) FILTER (WHERE z.seal_amount IS NULL AND r.seal_amount > 0
         AND length(trim(r.first_seal_time)) > 0) AS possible_local_supplement
FROM zt_pool z LEFT JOIN stock_limit_reason r USING (date, code)
GROUP BY z.quality ORDER BY z.quality;

-- 4. 只看已生成个股特征且命中涨停池的记录，区分原始池缺值和已有值未体现到特征两种情况。
SELECT z.quality, count(*) AS matched_features,
       count(*) FILTER (WHERE f.official_seal_amount IS NULL AND z.seal_amount > 0) AS pool_has_amount,
       count(*) FILTER (WHERE f.official_seal_amount IS NULL AND z.seal_amount IS NULL
         AND r.seal_amount > 0 AND length(trim(r.first_seal_time)) > 0) AS reason_has_details
FROM stock_daily_features f JOIN zt_pool z USING (date, code)
LEFT JOIN stock_limit_reason r USING (date, code)
WHERE f.is_zt GROUP BY z.quality ORDER BY z.quality;

-- 5. 观察几天几板与连续板数的具体差异，避免把不同定义当成数据错误。
SELECT z.boards AS pool_boards, r.boards_desc, r.boards AS reason_boards, count(*) AS records
FROM zt_pool z JOIN stock_limit_reason r USING (date, code)
WHERE z.quality = 'official' AND z.boards <> r.boards
GROUP BY ALL ORDER BY records DESC, pool_boards, boards_desc, reason_boards LIMIT 10;
