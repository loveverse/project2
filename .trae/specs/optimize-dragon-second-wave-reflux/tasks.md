# Tasks

- [x] Task 1: 扩展策略上下文的数据底座
  - [x] SubTask 1.1: 在 `StrategyContext.load` 的历史行情查询中补上 `is_dt`，确保分歧窗口跌停判定和 T 日跌停过滤生效
  - [x] SubTask 1.2: 新增 `theme_strength_history` 字段，加载 lookback 区间内 `theme_strength_daily` 的 `zt_count/max_board/zt_20cm/persistence/cycle_leader_code/cycle_leader_peak_boards/leader_reg_state`
  - [x] SubTask 1.3: 新增 `theme_strength_row(theme)`、`theme_launch_info(theme)`、`theme_member_codes(theme)`、`theme_pullback_stats(theme, window)`、`theme_health(theme)` 查询方法，并用字段级缓存避免回测逐票重复计算
  - [x] SubTask 1.4: 补充 `tests/test_strategy_context_reflux.py`，覆盖题材启动识别、成员回撤中位数、中军负反馈和缺失表降级

- [x] Task 2: 新增龙头二波识别模块
  - [x] SubTask 2.1: 新建 `src/qd/strategies/dragon_reflux.py`，实现 `detect_dragon_reflux(ctx, row, code, theme, params)`，返回结构包含首波高度、回调天数、回撤、缩量比、抗跌差值、原龙头代码/高度/监管状态、题材健康分、质量等级与镜头名
  - [x] SubTask 2.2: 实现硬门槛：题材已启动且非退潮/非终结、候选为核心或累计高度 ≥60%、回调 1–10 日、无涨停、跌停 ≤1 且不连续、回撤 4%–35%、MA10 97% 容差、缩量 ≤90%、T 日非涨跌停且涨幅 ≥-7%
  - [x] SubTask 2.3: 实现抗跌校验：与同题材成员回撤中位数、原龙头同期回撤分别比较，容忍 +5pp；有效成员不足 3 只时跳过但记录降级标记
  - [x] SubTask 2.4: 实现「龙头让位二波」「二波真龙」「龙头二波·分歧回流」「高低切」分级及 S/A/B/C 质量与 `size_mult` 映射
  - [x] SubTask 2.5: 新增 `tests/test_dragon_reflux.py`，用合成行情复现「首日先于 → 次日批量启动 → 原龙头监管 → 抗跌核心二波」与「跟跌弱二波」「连续跌停」「回调过长」四类场景

- [x] Task 3: 一键选强接入龙头二波
  - [x] SubTask 3.1: `daily_selection._score_one` 在 `buy_on_divergence=true` 时改用 `detect_dragon_reflux`；`dragon_reflux_only=true` 时未通过检测直接淘汰
  - [x] SubTask 3.2: 新增评分加减项：让位 +10、真龙 +10、抗跌 +6、题材健康 +4、小主线 +10；高低切 -12、中军负反馈 -10、模糊结构 -6；保留一致加速惩罚
  - [x] SubTask 3.3: 输出镜头名、`entry_mode=open`、买点区间、`take_profit_mode=trailing`，并把质量、`size_mult`、原龙头与健康分写入 `meta`
  - [x] SubTask 3.4: `position_hint` 按 `size_mult` 缩放；弱市仓位上限与单票/题材上限保持不变
  - [x] SubTask 3.5: `plan_rules.trigger_range` 对含「分歧」「回流」的镜头返回 -2%~+3%
  - [x] SubTask 3.6: 扩展 `tests/test_daily_selection.py`：覆盖龙头二波入选、高低切淘汰、仓位系数、买点区间，以及 `buy_on_divergence=false` 旧路径不回归

- [x] Task 4: 对齐二波策略候选
  - [x] SubTask 4.1: `second_wave.py` 回调分支改用 `detect_dragon_reflux`，移除对通用分歧检测的依赖
  - [x] SubTask 4.2: `anomaly_second_wave.py` 回调分支改用 `detect_dragon_reflux`，保留绕异动空间 ≥10pp 与承接分 ≥60 的额外门槛
  - [x] SubTask 4.3: 保持行情/题材表缺失时的降级路径，避免旧库直接空仓；补充对应测试

- [x] Task 5: 回测镜头归因与前端展示
  - [x] SubTask 5.1: `backtest/metrics.py` 的 `SETUP_ORDER` 纳入「龙头让位二波」「二波真龙」「龙头二波·分歧回流」「高低切」「分歧低吸」
  - [x] SubTask 5.2: 确认 `Position.setup` 与 `backtest_trades.setup` 完整落库新镜头名
  - [x] SubTask 5.3: 在 `web/src/views/backtest/index.vue` 增加「镜头胜率」表，字段为镜头、笔数、胜率、期望
  - [x] SubTask 5.4: 补充 `tests/test_backtest_engine.py` 断言新镜头进入 `metrics.setup_split`

- [x] Task 6: 参数配置与最近一年回测验证
  - [x] SubTask 6.1: 在 `config/strategies.yaml` 新增 `strategies.dragon_reflux` 配置块，包含所有硬门槛、质量仓位映射和评分权重
  - [x] SubTask 6.2: 运行 `.\.venv\Scripts\python.exe -m qd.cli backtest --start 2025-11-03 --end 2026-11-02`，记录改造前基线（7 笔 / 57.1% / 回撤 0.52%）与改造后指标
  - [x] SubTask 6.3: 若胜率 <60% 或笔数 <8，仅在配置内调整 `min_launch_zt`、`max_pullback_days`、`min_first_wave_ratio`、`max_dt_in_window`、`min_theme_health` 后重跑，禁止硬编码特例
  - [x] SubTask 6.4: 校验买入监管股为 0、题材终结后禁买窗口买入为 0，并确认 `setup_split` 新镜头有独立统计

- [x] Task 7: 全量回归与前端构建
  - [x] SubTask 7.1: 运行 `.\.venv\Scripts\python.exe -m pytest -q --no-testmon`，全部通过
  - [x] SubTask 7.2: 运行 `cd web; npm run build`，构建通过
  - [x] SubTask 7.3: 汇总改造前后胜率、笔数、回撤与新镜头归因，向用户报告

# Task Dependencies

- Task 2 依赖 Task 1
- Task 3 依赖 Task 2
- Task 4 依赖 Task 2
- Task 5 依赖 Task 3
- Task 6 依赖 Task 3、Task 4、Task 5
- Task 7 依赖 Task 6
