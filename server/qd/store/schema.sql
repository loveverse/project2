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
-- 龙虎榜：同日同股多次触发合并原因，单日榜和多日榜分别记录。金额为元，涨跌幅为百分点。
CREATE TABLE IF NOT EXISTS lhb_board (
  date VARCHAR, code VARCHAR, name VARCHAR, period VARCHAR, reason VARCHAR,
  close DOUBLE, pct_chg DOUBLE, buy DOUBLE NOT NULL, sell DOUBLE NOT NULL, net DOUBLE NOT NULL,
  PRIMARY KEY (date, code, period)
);
-- 匿名席位（如机构专用）可能同名，保留披露的每一行，按交易日整体替换。
CREATE TABLE IF NOT EXISTS lhb_seat (
  date VARCHAR NOT NULL, code VARCHAR NOT NULL, period VARCHAR NOT NULL, seat VARCHAR NOT NULL,
  buy_rank INTEGER, sell_rank INTEGER, buy DOUBLE NOT NULL, sell DOUBLE NOT NULL, net DOUBLE NOT NULL
);
CREATE TABLE IF NOT EXISTS lhb_mapping (
  seat VARCHAR, alias VARCHAR, source VARCHAR, note VARCHAR,
  valid_from VARCHAR, valid_to VARCHAR, enabled BOOLEAN, PRIMARY KEY (seat, alias)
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
  concept_regime VARCHAR, concept_mainline_theme VARCHAR, concept_rotation_flag BOOLEAN,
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
  heat DOUBLE, divergence_flag BOOLEAN, prev_zt_count INTEGER,
  theme_code VARCHAR, theme_source VARCHAR, quality VARCHAR,
  cycle_stage VARCHAR, cycle_score DOUBLE, cycle_days INTEGER, heat_pct DOUBLE,
  rs_5d DOUBLE, rs_10d DOUBLE, rs_20d DOUBLE, leader_state VARCHAR, catch_up_count INTEGER,
  theme_amount DOUBLE, breadth_up INTEGER, breadth_down INTEGER,
  index_close DOUBLE, index_pct DOUBLE, confidence DOUBLE, evidence_json VARCHAR,
  PRIMARY KEY (date, theme)
);
CREATE TABLE IF NOT EXISTS theme_registry (
  theme_code VARCHAR PRIMARY KEY, theme_name VARCHAR, source VARCHAR,
  is_active BOOLEAN, member_count INTEGER, updated_at VARCHAR
);
CREATE TABLE IF NOT EXISTS stock_theme_membership (
  code VARCHAR, theme_code VARCHAR, theme_name VARCHAR, source VARCHAR,
  is_primary BOOLEAN, quality VARCHAR, as_of VARCHAR, concept_reason VARCHAR,
  PRIMARY KEY (code, theme_code)
);
-- 找龙头可查看全部概念，选股和涨停归因只使用未被停用的概念。
CREATE VIEW IF NOT EXISTS active_theme_membership AS
  SELECT m.code, m.theme_code, m.theme_name, m.source, m.is_primary, m.quality, m.as_of
  FROM stock_theme_membership m LEFT JOIN theme_registry r USING (theme_code)
  WHERE r.is_active IS DISTINCT FROM FALSE;
CREATE TABLE IF NOT EXISTS theme_index_daily (
  theme_code VARCHAR, date VARCHAR, open DOUBLE, high DOUBLE, low DOUBLE, close DOUBLE,
  pct_chg DOUBLE, amount DOUBLE, turnover DOUBLE, source VARCHAR, quality VARCHAR,
  PRIMARY KEY (theme_code, date)
);
CREATE TABLE IF NOT EXISTS stock_daily_features (
  date VARCHAR, code VARCHAR, name VARCHAR, close DOUBLE, open DOUBLE, high DOUBLE, low DOUBLE,
  preclose DOUBLE, pct_chg DOUBLE, amount DOUBLE, turnover DOUBLE,
  boards INTEGER, is_zt BOOLEAN, is_dt BOOLEAN, is_broken BOOLEAN, is_one_word BOOLEAN,
  zt_5d INTEGER, zt_10d INTEGER, theme VARCHAR, theme_primary VARCHAR, industry VARCHAR,
  theme_source VARCHAR,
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
  setup VARCHAR, identities VARCHAR, primary_identity VARCHAR,
  dragon_state VARCHAR, exit_hint VARCHAR, take_profit_mode VARCHAR,
  reg_state VARCHAR, is_black_room BOOLEAN, anchor_warning VARCHAR, anchor_health VARCHAR,
  score_json VARCHAR,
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
-- 策略版本：策略 + 参数 + 绩效快照，支持启用、锁定、回滚
CREATE TABLE IF NOT EXISTS strategy_versions (
  version VARCHAR PRIMARY KEY, profile VARCHAR, label VARCHAR,
  params_json VARCHAR, metrics_json VARCHAR, source VARCHAR,
  status VARCHAR, pinned BOOLEAN, note VARCHAR, created_at VARCHAR
);
CREATE TABLE IF NOT EXISTS risk_events (
  event_id VARCHAR PRIMARY KEY, date VARCHAR, kind VARCHAR, value DOUBLE, action VARCHAR, detail VARCHAR
);
CREATE TABLE IF NOT EXISTS backtest_runs (
  run_id VARCHAR PRIMARY KEY, created_at VARCHAR, start_date VARCHAR, end_date VARCHAR,
  capital DOUBLE, adaptive BOOLEAN, params_json VARCHAR, status VARCHAR,
  metrics_json VARCHAR, param_versions_json VARCHAR, strategy_profile VARCHAR,
  strategy_version VARCHAR
);
-- 每日情绪校准快照：高度突破、晋级率、微盘情绪、绕异动与大盘情绪
CREATE TABLE IF NOT EXISTS strategy_sentiment_daily (
  date VARCHAR PRIMARY KEY,
  max_board INTEGER, height_ceiling_20 INTEGER, height_break BOOLEAN,
  promotion_rate DOUBLE, promotion_median_5 DOUBLE, promotion_break BOOLEAN,
  micro_score DOUBLE, small_cap_ratio DOUBLE, first_ratio DOUBLE, style VARCHAR, micro_weak BOOLEAN,
  anomaly_10d_count INTEGER, anomaly_30d_count INTEGER, anomaly_30d_break BOOLEAN,
  market_stage VARCHAR, index_ret DOUBLE, evidence_json VARCHAR
);
CREATE TABLE IF NOT EXISTS backtest_trades (
  run_id VARCHAR, seq INTEGER, code VARCHAR, name VARCHAR, strategy VARCHAR, stage VARCHAR,
  buy_date VARCHAR, sell_date VARCHAR, buy_price DOUBLE, sell_price DOUBLE, shares INTEGER,
  ret DOUBLE, hold_days INTEGER, auction_quality VARCHAR, param_version VARCHAR,
  risk_amount DOUBLE, reason VARCHAR, theme_tier VARCHAR, role VARCHAR,
  theme_confidence VARCHAR, setup VARCHAR, setup_family VARCHAR, mainline_locked BOOLEAN,
  identities VARCHAR,
  dragon_state VARCHAR, exit_hint VARCHAR, buy_reason VARCHAR, PRIMARY KEY (run_id, seq)
);
CREATE TABLE IF NOT EXISTS backtest_equity (
  run_id VARCHAR, date VARCHAR, equity DOUBLE, cash DOUBLE, market_value DOUBLE,
  gross_exposure DOUBLE, drawdown DOUBLE, PRIMARY KEY (run_id, date)
);
CREATE TABLE IF NOT EXISTS sync_state (key VARCHAR PRIMARY KEY, value VARCHAR, updated_at VARCHAR);
-- 盘中实时快照：同一 (date, ts, code) 幂等覆盖
CREATE TABLE IF NOT EXISTS intraday_snapshots (
  date VARCHAR, ts VARCHAR, code VARCHAR, name VARCHAR, price DOUBLE, pct_chg DOUBLE,
  open DOUBLE, high DOUBLE, low DOUBLE, preclose DOUBLE, volume DOUBLE, amount DOUBLE,
  turnover DOUBLE, is_zt BOOLEAN, is_broken BOOLEAN, is_dt BOOLEAN, boards INTEGER,
  theme VARCHAR, theme_code VARCHAR,
  PRIMARY KEY (date, ts, code)
);
-- 盘中轻量全市场报价：每个 tick 全市场写入，供当日 3 分钟 K 与横截面统计
CREATE TABLE IF NOT EXISTS intraday_quotes (
  date VARCHAR, ts VARCHAR, code VARCHAR, price DOUBLE, pct_chg DOUBLE, amount DOUBLE,
  is_zt BOOLEAN, is_broken BOOLEAN, is_dt BOOLEAN, boards INTEGER, theme_code VARCHAR,
  open DOUBLE, high DOUBLE, low DOUBLE, preclose DOUBLE, volume DOUBLE,
  PRIMARY KEY (date, ts, code)
);
CREATE TABLE IF NOT EXISTS intraday_market (
  date VARCHAR, ts VARCHAR, zt_count INTEGER, dt_count INTEGER, broken_count INTEGER,
  up_count INTEGER, down_count INTEGER, flat_count INTEGER, total_amount DOUBLE,
  seal_rate DOUBLE, broken_rate DOUBLE, max_board INTEGER, heat DOUBLE,
  stage_est VARCHAR, prev_zt_count INTEGER, zt_ratio DOUBLE,
  source VARCHAR, expected INTEGER, repaired INTEGER, missing INTEGER, quote_count INTEGER,
  PRIMARY KEY (date, ts)
);
CREATE TABLE IF NOT EXISTS intraday_theme (
  date VARCHAR, ts VARCHAR, theme_code VARCHAR, theme_name VARCHAR,
  zt_count INTEGER, broken_count INTEGER, max_board INTEGER, leader_code VARCHAR,
  leader_pct DOUBLE, strength DOUBLE, momentum INTEGER, theme_state VARCHAR,
  intraday_estimate BOOLEAN, confidence VARCHAR,
  PRIMARY KEY (date, ts, theme_code)
);
-- 盘中指数实时报价：收盘后仍由 index_bars 官方日线覆盖，此处只保留当日观察值
CREATE TABLE IF NOT EXISTS intraday_index (
  date VARCHAR, ts VARCHAR, code VARCHAR, name VARCHAR,
  open DOUBLE, preclose DOUBLE, close DOUBLE, pct_chg DOUBLE,
  PRIMARY KEY (date, ts, code)
);
-- v2 数据模型：涨停原因、题材分类、题材强度、归属、角色、主线与龙头生命周期
CREATE TABLE IF NOT EXISTS stock_limit_reason (
  date VARCHAR, code VARCHAR, name VARCHAR, reason_raw VARCHAR, reason_tags VARCHAR,
  primary_theme_id VARCHAR, primary_theme_name VARCHAR, source VARCHAR, confidence VARCHAR,
  seal_amount DOUBLE, first_seal_time VARCHAR, last_seal_time VARCHAR, open_count INTEGER,
  boards INTEGER, boards_desc VARCHAR, limit_type VARCHAR, seal_success_rate DOUBLE,
  float_market_cap DOUBLE, turnover_rate DOUBLE, fetched_at VARCHAR,
  event_bonus INTEGER,
  PRIMARY KEY (date, code)
);
CREATE TABLE IF NOT EXISTS theme_taxonomy (
  theme_id VARCHAR PRIMARY KEY, theme_name VARCHAR, level VARCHAR, parent_id VARCHAR,
  is_style BOOLEAN, specificity DOUBLE, aliases VARCHAR, updated_at VARCHAR
);
CREATE TABLE IF NOT EXISTS theme_strength_daily (
  date VARCHAR, theme_id VARCHAR, theme_name VARCHAR, theme_level VARCHAR,
  zt_count INTEGER, broken_count INTEGER, max_board INTEGER,
  zt_1 INTEGER, zt_2 INTEGER, zt_3 INTEGER, zt_4plus INTEGER, zt_1_ratio DOUBLE,
  zt_20cm INTEGER DEFAULT 0,
  theme_amount DOUBLE, breadth_up INTEGER, breadth_down INTEGER,
  index_close DOUBLE, index_pct DOUBLE, rs_5d DOUBLE, rs_10d DOUBLE, rs_20d DOUBLE,
  heat DOUBLE, heat_pct DOUBLE,
  leader_code VARCHAR, leader_boards INTEGER, leader_seal DOUBLE, leader_broken BOOLEAN,
  divergence_flag BOOLEAN, persistence INTEGER, confidence VARCHAR, evidence_json VARCHAR,
  leader_mode VARCHAR, cycle_leader_code VARCHAR, cycle_leader_name VARCHAR,
  cycle_leader_peak_boards INTEGER, leader_reg_state VARCHAR, anchor_health VARCHAR,
  PRIMARY KEY (date, theme_id)
);
CREATE TABLE IF NOT EXISTS theme_membership_daily (
  date VARCHAR, code VARCHAR, theme_id VARCHAR, theme_name VARCHAR, membership_type VARCHAR,
  confirmed BOOLEAN, role VARCHAR, confidence VARCHAR,
  PRIMARY KEY (date, code, theme_id)
);
CREATE TABLE IF NOT EXISTS theme_role_daily (
  date VARCHAR, theme_id VARCHAR, code VARCHAR, name VARCHAR, role VARCHAR, role_rank INTEGER,
  proxy BOOLEAN, metrics_json VARCHAR,
  cycle_id VARCHAR, cycle_start_date VARCHAR, role_event VARCHAR,
  theme_launch_date VARCHAR, appear_date VARCHAR, appear_lag INTEGER, appear_phase VARCHAR,
  leader_divergence_date VARCHAR, is_launch_leader BOOLEAN, is_supplement BOOLEAN,
  height_exceeds_incumbent BOOLEAN,
  cycle_peak_boards INTEGER, cycle_zt_count INTEGER, cycle_dt_count INTEGER,
  cycle_dt_pre_reg INTEGER, cycle_first_zt_date VARCHAR, cycle_max_drawdown DOUBLE,
  is_arbitrage BOOLEAN, incumbent_code VARCHAR, incumbent_peak_boards INTEGER,
  PRIMARY KEY (date, theme_id, code)
);
CREATE TABLE IF NOT EXISTS theme_dragon_daily (
  date VARCHAR, theme_id VARCHAR, theme_name VARCHAR, dragon_type VARCHAR,
  code VARCHAR, name VARCHAR, role VARCHAR, cycle_id VARCHAR, cycle_start_date VARCHAR,
  boards INTEGER, seal_amount DOUBLE, first_seal_time VARCHAR,
  relation_json VARCHAR, evidence_json VARCHAR,
  score DOUBLE, leader_state VARCHAR, score_json VARCHAR,
  appear_date VARCHAR, appear_phase VARCHAR, cycle_peak_boards INTEGER,
  cycle_zt_count INTEGER, cycle_dt_pre_reg INTEGER,
  reg_state VARCHAR, is_black_room BOOLEAN, trade_forbidden BOOLEAN,
  PRIMARY KEY (date, theme_id, dragon_type, code)
);
CREATE TABLE IF NOT EXISTS theme_catchup_daily (
  date VARCHAR, theme_id VARCHAR, theme_name VARCHAR, cycle_id VARCHAR,
  leader_code VARCHAR, leader_name VARCHAR, leader_boards INTEGER,
  node_date VARCHAR, batch VARCHAR, code VARCHAR, name VARCHAR,
  boards INTEGER, is_zt BOOLEAN, score DOUBLE,
  authentic_score DOUBLE, money_score DOUBLE, low_position_score DOUBLE,
  support_score DOUBLE, target_boards INTEGER, evidence_json VARCHAR,
  PRIMARY KEY (date, theme_id, code)
);
CREATE TABLE IF NOT EXISTS theme_mainline_daily (
  date VARCHAR, theme_id VARCHAR, theme_name VARCHAR, tier VARCHAR,
  score DOUBLE, percentile DOUBLE, one_day_flag BOOLEAN,
  zt_count INTEGER, max_board INTEGER, rs_5d DOUBLE, confidence VARCHAR, evidence_json VARCHAR,
  PRIMARY KEY (date, theme_id)
);
CREATE TABLE IF NOT EXISTS leader_lifecycle_daily (
  date VARCHAR, code VARCHAR, name VARCHAR, theme_id VARCHAR, theme_name VARCHAR,
  role VARCHAR, state VARCHAR, stage_days INTEGER, money_score DOUBLE, sector_score DOUBLE,
  quadrant VARCHAR, anomaly_headroom DOUBLE, anomaly_state VARCHAR, evidence_json VARCHAR,
  identities VARCHAR, dragon_state VARCHAR, theme_ended BOOLEAN, exit_hint VARCHAR,
  PRIMARY KEY (date, code, theme_id)
);
-- 个股分钟线：按周期(period 分钟)归档盘中行情，供盘中形态与技术指标计算
CREATE TABLE IF NOT EXISTS stock_minute_bars (
  code VARCHAR, ts VARCHAR, period INTEGER, open DOUBLE, high DOUBLE, low DOUBLE, close DOUBLE,
  volume DOUBLE, amount DOUBLE, avg_price DOUBLE, source VARCHAR,
  PRIMARY KEY (code, period, ts)
);
-- 集合竞价分段明细：按 date + 竞价段(segment)记录逐 tick 价格与量额
CREATE TABLE IF NOT EXISTS stock_auction_bars (
  code VARCHAR, date VARCHAR, segment VARCHAR, ts VARCHAR, price DOUBLE, volume DOUBLE,
  amount DOUBLE, source VARCHAR,
  PRIMARY KEY (code, date, segment, ts)
);
-- 交易流水：手工/外部录入的成交流水，含手续费与备注
CREATE TABLE IF NOT EXISTS trade_records (
  trade_id VARCHAR PRIMARY KEY, trade_date VARCHAR, ts VARCHAR, code VARCHAR, name VARCHAR,
  side VARCHAR, shares INTEGER, price DOUBLE, amount DOUBLE, fee DOUBLE, note VARCHAR,
  created_at VARCHAR
);
-- 交易账户设置：记录初始资金等账户参数
CREATE TABLE IF NOT EXISTS trade_settings (
  id VARCHAR PRIMARY KEY, initial_cash DOUBLE, updated_at VARCHAR
);
-- 多标签个股定位：identities 为 JSON 数组，primary_identity 用于排序
CREATE TABLE IF NOT EXISTS stock_identity_daily (
  date VARCHAR, theme_id VARCHAR, theme_name VARCHAR, code VARCHAR, name VARCHAR,
  identities VARCHAR, primary_identity VARCHAR,
  is_early BOOLEAN, is_cross BOOLEAN, is_anomaly_ok BOOLEAN,
  leader_state VARCHAR, confidence VARCHAR, evidence_json VARCHAR,
  reg_state VARCHAR, is_black_room BOOLEAN, black_room_until VARCHAR,
  trade_forbidden BOOLEAN, cycle_peak_boards INTEGER, cycle_zt_count INTEGER,
  cycle_dt_count INTEGER, cycle_dt_pre_reg INTEGER, is_arbitrage BOOLEAN,
  appear_date VARCHAR, appear_phase VARCHAR, is_supplement BOOLEAN,
  is_launch_leader BOOLEAN, leader_divergence_date VARCHAR,
  anchor_health VARCHAR,
  next_zt_severe BOOLEAN, next_zt_reason VARCHAR,
  PRIMARY KEY (date, theme_id, code)
);
-- 题材终结：龙头双跌停 + 无承接 + 无小弟助攻三项同时成立才写入；exit_only_until 前禁止买入
CREATE TABLE IF NOT EXISTS theme_end_daily (
  date VARCHAR, theme_id VARCHAR, theme_name VARCHAR,
  end_date VARCHAR, end_reason VARCHAR, leader_code VARCHAR, leader_name VARCHAR,
  exit_only_until VARCHAR, evidence_json VARCHAR,
  PRIMARY KEY (date, theme_id)
);
-- 监管状态日表：异常波动事件计数、严重异常、停牌核查、10 个交易日重点监控与解除
CREATE TABLE IF NOT EXISTS stock_regulation_daily (
  date VARCHAR, code VARCHAR, name VARCHAR, board VARCHAR,
  dev3 DOUBLE, dev10 DOUBLE, dev30 DOUBLE,
  abn_up_count_10d INTEGER, abn_down_count_10d INTEGER, abn_direction VARCHAR,
  reg_state VARCHAR, is_severe BOOLEAN, is_severe_down BOOLEAN,
  severe_direction VARCHAR, is_suspended BOOLEAN,
  is_watch BOOLEAN, is_black_room BOOLEAN, trade_forbidden BOOLEAN,
  reg_reason VARCHAR, reg_source VARCHAR,
  monitor_start VARCHAR, monitor_until VARCHAR,
  black_room_start VARCHAR, black_room_until VARCHAR,
  anchor_health VARCHAR, evidence_json VARCHAR,
  next_zt_severe BOOLEAN, next_zt_reason VARCHAR, next_zt_dev10 DOUBLE,
  next_zt_dev30 DOUBLE, next_zt_abn_count INTEGER,
  PRIMARY KEY (date, code)
);
