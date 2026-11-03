-- DuckDB schema：日期统一用 VARCHAR(ISO)，便于跨源写入与字符串范围查询。
CREATE TABLE IF NOT EXISTS trade_calendar (date VARCHAR PRIMARY KEY);
CREATE TABLE IF NOT EXISTS stock_basic (
  code VARCHAR PRIMARY KEY, name VARCHAR, board VARCHAR, industry VARCHAR,
  list_date VARCHAR, out_date VARCHAR, is_st BOOLEAN, source VARCHAR
);
CREATE TABLE IF NOT EXISTS daily_bars (
  code VARCHAR, date VARCHAR, open DOUBLE, high DOUBLE, low DOUBLE, close DOUBLE,
  preclose DOUBLE, volume DOUBLE, amount DOUBLE, turnover DOUBLE, pct_chg DOUBLE,
  is_st BOOLEAN, trade_status VARCHAR, source VARCHAR,
  PRIMARY KEY (code, date)
);
CREATE TABLE IF NOT EXISTS index_bars (
  code VARCHAR, date VARCHAR, open DOUBLE, high DOUBLE, low DOUBLE, close DOUBLE,
  preclose DOUBLE, amount DOUBLE, pct_chg DOUBLE, PRIMARY KEY (code, date)
);
CREATE TABLE IF NOT EXISTS zt_pool (
  date VARCHAR, code VARCHAR, name VARCHAR, boards INTEGER, seal_amount DOUBLE,
  first_seal_time VARCHAR, last_seal_time VARCHAR, broken_times INTEGER,
  zt_stat VARCHAR, industry VARCHAR, quality VARCHAR, PRIMARY KEY (date, code)
);
CREATE TABLE IF NOT EXISTS zb_pool (
  date VARCHAR, code VARCHAR, name VARCHAR, industry VARCHAR, quality VARCHAR, PRIMARY KEY (date, code)
);
CREATE TABLE IF NOT EXISTS dt_pool (
  date VARCHAR, code VARCHAR, name VARCHAR, industry VARCHAR, quality VARCHAR, PRIMARY KEY (date, code)
);
CREATE TABLE IF NOT EXISTS prev_zt_pool (
  date VARCHAR, code VARCHAR, name VARCHAR, pct_chg DOUBLE, industry VARCHAR, quality VARCHAR,
  PRIMARY KEY (date, code)
);
CREATE TABLE IF NOT EXISTS strong_pool (
  date VARCHAR, code VARCHAR, name VARCHAR, pct_chg DOUBLE, industry VARCHAR, quality VARCHAR,
  PRIMARY KEY (date, code)
);
-- 后复权累计因子：hfq_price = raw_price * factor；qfq = raw * factor / latest_factor
CREATE TABLE IF NOT EXISTS adj_factors (
  code VARCHAR, date VARCHAR, factor DOUBLE, source VARCHAR, quality VARCHAR,
  PRIMARY KEY (code, date)
);
CREATE TABLE IF NOT EXISTS auction_snapshots (
  date VARCHAR, ts VARCHAR, code VARCHAR, price DOUBLE, volume DOUBLE, amount DOUBLE, source VARCHAR
);
CREATE TABLE IF NOT EXISTS auction_daily (
  date VARCHAR, code VARCHAR, auction_price DOUBLE, auction_pct DOUBLE, auction_amount DOUBLE,
  prev_amount_ratio DOUBLE, path_slope DOUBLE, path_drawdown DOUBLE, theme_strength DOUBLE,
  quality VARCHAR, PRIMARY KEY (date, code)
);
CREATE TABLE IF NOT EXISTS market_daily (
  date VARCHAR PRIMARY KEY,
  zt_count INTEGER, dt_count INTEGER, broken_count INTEGER, seal_rate DOUBLE, broken_rate DOUBLE,
  up_count INTEGER, down_count INTEGER, flat_count INTEGER, total_amount DOUBLE,
  zt_1_count INTEGER, zt_2_count INTEGER, zt_3_count INTEGER, zt_4plus_count INTEGER,
  max_board INTEGER, avg_board DOUBLE, high_board_count INTEGER,
  prev_zt_avg_ret DOUBLE, prev_zt_median_ret DOUBLE, prev_zt_up_ratio DOUBLE,
  prev_zt_big_loss_ratio DOUBLE,
  promotion_rate_all DOUBLE, promotion_1to2 DOUBLE, promotion_2to3 DOUBLE, promotion_3to4plus DOUBLE,
  first_board_premium DOUBLE, high_board_promotion DOUBLE,
  prev_broken_repair_rate DOUBLE,
  index_ret DOUBLE, index_amount DOUBLE, limit_amount_ratio DOUBLE, amount_chg_5d DOUBLE,
  theme_top_concentration DOUBLE, theme_hhi DOUBLE, theme_count_ge3 INTEGER,
  theme_regime VARCHAR, mainline_theme VARCHAR, mainline_state VARCHAR,
  first_board_ratio DOUBLE, rotation_flag BOOLEAN,
  assist_score DOUBLE, theme_leader_break_count INTEGER,
  anchor_code VARCHAR, anchor_boards INTEGER, anchor_is_zt BOOLEAN, anchor_broken BOOLEAN,
  anchor_state VARCHAR, anchor_ret DOUBLE, anchor_amount_chg DOUBLE, max_board_drop INTEGER,
  prev_anchor_code VARCHAR, prev_anchor_state VARCHAR,
  heat DOUBLE, stage VARCHAR, raw_stage VARCHAR, stage_stable VARCHAR, stage_score DOUBLE,
  confidence DOUBLE, position_suggestion DOUBLE, evidence_json VARCHAR
);
CREATE TABLE IF NOT EXISTS theme_daily (
  date VARCHAR, theme VARCHAR, zt_count INTEGER, broken_count INTEGER,
  max_board INTEGER, avg_board DOUBLE, zt_1 INTEGER, zt_2 INTEGER, zt_3 INTEGER, zt_4plus INTEGER,
  zt_1_ratio DOUBLE, theme_days INTEGER, theme_state VARCHAR,
  breadth_score DOUBLE, persistence_score DOUBLE,
  leader_code VARCHAR, leader_boards INTEGER,
  assist_count INTEGER, assist_avg_ret DOUBLE, assist_score DOUBLE, ladder_score DOUBLE,
  heat DOUBLE, divergence_flag BOOLEAN, prev_zt_count INTEGER, PRIMARY KEY (date, theme)
);
CREATE TABLE IF NOT EXISTS stock_daily_features (
  date VARCHAR, code VARCHAR, name VARCHAR, close DOUBLE, open DOUBLE, high DOUBLE, low DOUBLE,
  preclose DOUBLE, pct_chg DOUBLE, amount DOUBLE, turnover DOUBLE,
  boards INTEGER, is_zt BOOLEAN, is_dt BOOLEAN, is_broken BOOLEAN, is_one_word BOOLEAN,
  zt_5d INTEGER, zt_10d INTEGER, theme VARCHAR, industry VARCHAR, theme_source VARCHAR,
  anchor_relation VARCHAR, anchor_alignment VARCHAR, anchor_risk DOUBLE, seal_quality DOUBLE,
  auction_pct DOUBLE, auction_amount_ratio DOUBLE, is_st BOOLEAN,
  official_seal_amount DOUBLE, official_first_seal VARCHAR, official_boards INTEGER,
  official_broken_times INTEGER, pool_quality VARCHAR,
  PRIMARY KEY (date, code)
);
CREATE TABLE IF NOT EXISTS anchor_history (
  date VARCHAR, code VARCHAR, role VARCHAR, boards INTEGER, state VARCHAR,
  ret DOUBLE, is_zt BOOLEAN, broken BOOLEAN, PRIMARY KEY (date, code, role)
);
CREATE TABLE IF NOT EXISTS cycle_forecast (
  date VARCHAR PRIMARY KEY, stage_up_prob DOUBLE, stage_flat_prob DOUBLE, stage_down_prob DOUBLE,
  zt_p25 DOUBLE, zt_p50 DOUBLE, zt_p75 DOUBLE,
  premium_p25 DOUBLE, premium_p50 DOUBLE, premium_p75 DOUBLE, samples INTEGER
);
CREATE TABLE IF NOT EXISTS signals (
  date VARCHAR, strategy VARCHAR, code VARCHAR, name VARCHAR, score DOUBLE, grade VARCHAR,
  buy_condition VARCHAR, ref_price DOUBLE, stop_price DOUBLE, target_price DOUBLE,
  max_hold INTEGER, priority INTEGER, reasons_json VARCHAR, risks_json VARCHAR,
  theme VARCHAR, anchor_relation VARCHAR, auction_state VARCHAR,
  entry_mode VARCHAR, trigger_low DOUBLE, trigger_high DOUBLE, shares INTEGER,
  risk_amount DOUBLE, invalidation_json VARCHAR, capital_source VARCHAR, position_hint DOUBLE,
  boards INTEGER, theme_state VARCHAR, fallback_json VARCHAR,
  PRIMARY KEY (date, strategy, code)
);
CREATE TABLE IF NOT EXISTS auction_decisions (
  date VARCHAR, code VARCHAR, score DOUBLE, pct_amount_ratio DOUBLE, path_slope DOUBLE,
  path_drawdown DOUBLE, theme_strength DOUBLE, action VARCHAR, reason VARCHAR,
  fallback_json VARCHAR, PRIMARY KEY (date, code)
);
CREATE TABLE IF NOT EXISTS portfolio_snapshots (
  snapshot_id VARCHAR PRIMARY KEY, trade_date VARCHAR, source VARCHAR, confidence DOUBLE,
  raw_path VARCHAR, cash DOUBLE, total_equity DOUBLE, is_complete BOOLEAN, created_at VARCHAR
);
CREATE TABLE IF NOT EXISTS positions (
  snapshot_id VARCHAR, code VARCHAR, name VARCHAR, shares INTEGER, available_shares INTEGER,
  cost_price DOUBLE, buy_date VARCHAR, stop_price DOUBLE, current_price DOUBLE,
  market_value DOUBLE, pnl DOUBLE, theme VARCHAR, PRIMARY KEY (snapshot_id, code)
);
CREATE TABLE IF NOT EXISTS inferred_trades (
  trade_id VARCHAR PRIMARY KEY, trade_date VARCHAR, code VARCHAR, side VARCHAR,
  shares INTEGER, price DOUBLE, amount_estimated BOOLEAN
);
CREATE TABLE IF NOT EXISTS portfolio_daily (
  date VARCHAR PRIMARY KEY, total_market_value DOUBLE, cash DOUBLE, total_equity DOUBLE,
  daily_ret DOUBLE, cum_ret DOUBLE, drawdown DOUBLE, gross_exposure DOUBLE,
  single_max DOUBLE, theme_max DOUBLE, partial BOOLEAN
);
CREATE TABLE IF NOT EXISTS recommendation_outcomes (
  date VARCHAR, code VARCHAR, action VARCHAR, planned_shares INTEGER, actual_shares INTEGER,
  executed BOOLEAN, slippage DOUBLE, actual_ret DOUBLE,
  violated_stop BOOLEAN, violated_cap BOOLEAN, PRIMARY KEY (date, code)
);
CREATE TABLE IF NOT EXISTS regime_daily (
  date VARCHAR PRIMARY KEY,
  height_center_20 DOUBLE, height_center_60 DOUBLE, height_ratio DOUBLE,
  zt_center_20 DOUBLE, zt_center_60 DOUBLE, zt_ratio DOUBLE,
  premium_center_20 DOUBLE, premium_center_60 DOUBLE, premium_ratio DOUBLE,
  dt_center_60 DOUBLE, broken_center_60 DOUBLE,
  height_state VARCHAR, amount_state VARCHAR, premium_state VARCHAR,
  ewma_height DOUBLE, ewma_zt DOUBLE, ewma_premium DOUBLE
);
CREATE TABLE IF NOT EXISTS stage_profile (
  version VARCHAR, stage VARCHAR, metrics_json VARCHAR, weights_json VARCHAR,
  samples INTEGER, effective_date VARCHAR, PRIMARY KEY (version, stage)
);
CREATE TABLE IF NOT EXISTS model_params (
  version VARCHAR PRIMARY KEY, params_json VARCHAR, scope VARCHAR, status VARCHAR, created_at VARCHAR
);
CREATE TABLE IF NOT EXISTS calibration_log (
  calib_id VARCHAR PRIMARY KEY, version VARCHAR, created_at VARCHAR, old_json VARCHAR,
  new_json VARCHAR, basis VARCHAR, samples INTEGER, shadow_json VARCHAR, mode VARCHAR,
  rollback_version VARCHAR
);
CREATE TABLE IF NOT EXISTS shadow_runs (
  shadow_id VARCHAR PRIMARY KEY, version VARCHAR, start_date VARCHAR, end_date VARCHAR,
  trades_json VARCHAR, metrics_json VARCHAR, passed BOOLEAN
);
CREATE TABLE IF NOT EXISTS risk_events (
  event_id VARCHAR PRIMARY KEY, date VARCHAR, kind VARCHAR, value DOUBLE, action VARCHAR, detail VARCHAR
);
CREATE TABLE IF NOT EXISTS backtest_runs (
  run_id VARCHAR PRIMARY KEY, created_at VARCHAR, start_date VARCHAR, end_date VARCHAR,
  capital DOUBLE, adaptive BOOLEAN, params_json VARCHAR, status VARCHAR,
  metrics_json VARCHAR, param_versions_json VARCHAR
);
CREATE TABLE IF NOT EXISTS backtest_trades (
  run_id VARCHAR, seq INTEGER, code VARCHAR, name VARCHAR, strategy VARCHAR, stage VARCHAR,
  buy_date VARCHAR, sell_date VARCHAR, buy_price DOUBLE, sell_price DOUBLE, shares INTEGER,
  ret DOUBLE, hold_days INTEGER, auction_quality VARCHAR, param_version VARCHAR,
  risk_amount DOUBLE, reason VARCHAR, PRIMARY KEY (run_id, seq)
);
CREATE TABLE IF NOT EXISTS backtest_equity (
  run_id VARCHAR, date VARCHAR, equity DOUBLE, cash DOUBLE, market_value DOUBLE,
  gross_exposure DOUBLE, drawdown DOUBLE, PRIMARY KEY (run_id, date)
);
CREATE TABLE IF NOT EXISTS sync_state (key VARCHAR PRIMARY KEY, value VARCHAR, updated_at VARCHAR);
