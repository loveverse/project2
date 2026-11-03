# 短线情绪周期系统：数据修复与可执行每日计划 Spec

## Why

当前系统无法支撑“本周回测 + 每日收盘计划 + 竞价微调 + 开盘/竞价买入”的稳定盈利目标：

- 数据底座严重不足：`daily_bars` 仅 25,478 行、242 个交易日、**108 只股票**，且只覆盖 2024 年；`trade_calendar` 止于 2025-12-31，没有 2026 年交易日。
- 官方涨停/炸板/跌停/昨涨停/强势池、竞价快照与决策、signals、持仓与净值表全部为空。
- 2024 回测总收益 **-5.7%**、11 笔、平均暴露 1.41%、PF 0.53、单笔最大亏损 **-21.9%**，基准 +12.67%，超额 -18.36%，无统计意义且实际亏损远超止损。
- 每日收盘调度只调用 `build_features(start=target, end=target)` 构建**单日特征**，连板、60 日分位、regime、情绪阶段全部失真。
- 次日计划只有优先级和买入条件文本，没有入场模式、触发价、股数、失效条件，无法直接执行。
- 真实竞价要求涨幅 ≥3%，回测代理却允许 ≥0%，同一计划在实盘与回测中会得到不同决策；同题材竞价强度仍取 T 日静态助攻分。
- `is_st_name('*ST美丽')` 返回 False；影子回测 0 成交仍标记通过；止损按 T 日收盘计算，无法覆盖 T+1 买入日大跌与隔夜跳空。

本 Spec 的目标不是承诺盈利，而是把系统修到“数据可信、每日可执行、回测可复现、风险可约束”的状态，再以 **2026-10-26 至 2026-10-30** 最近完整交易周和 **2026-07-01 至 2026-10-30** 稳定性区间做验收。

## What Changes

- **数据底座**：补齐 2020-01-01~2026-12-31 交易日历；同步 2026-04-01~2026-10-30 全 A 日线与指数；补齐 2026-04-01~2026-10-30 官方涨停/炸板/跌停/昨涨停/强势池；修复历史快照写入语义与断点续传。
- **每日滚动特征**：收盘后以目标日为锚、至少 120 个交易日回看窗口重建特征，调度器与 API 走同一路径，保证连板、分位、regime、阶段可用。
- **可执行次日计划**：计划输出 `entry_mode`（竞价/开盘）、触发价区间、参考股数、止损、止盈、失效条件、仓位与优先级。
- **竞价微调统一口径**：真实竞价与回测代理共用一套阈值；使用候选同伴的实时竞价强度；输出 direct_buy / wait / cancel 及最终价格与股数，支持竞价买入与开盘买入。
- **龙头战法增强**：市场总龙头、题材龙头、助攻、梯队识别；优先使用官方封单额与首封时间；排除 ST、退市、一字板、开盘涨停等不可买标的；阶段权重可解释。
- **风险与回撤**：按买入日跌停/次日跳空等压力情景计算最坏损失，确保单笔实际亏损在风险预算内；刹车接入计划与竞价；影子回测设置最少成交门槛；修复 ST 识别。
- **回测验收**：输出周切片与稳定性区间报告，包含信号漏斗、无未来函数、T+1、现金非负、仓位与回撤检查；未达标必须给出归因，不得静默通过。
- **BREAKING**：旧 2024 年 108 只股票的负收益回测结果与“0 成交影子通过”状态不再作为验收依据，统一以修复后的 2026 数据与口径重新评估。
- 不自动下单，只生成可人工执行的计划与竞价决策。

## Impact

- Affected specs：数据同步、特征构建、每日计划、竞价决策、龙头策略、风险预算、回测与学习校准。
- Affected code：
  - `src/qd/sync/history_sync.py`、`src/qd/sync/daily_sync.py`、`src/qd/sync/feature_build.py`
  - `src/qd/sync/auction_capture.py`、`src/qd/providers/auction.py`、`src/qd/providers/akshare_pool.py`
  - `src/qd/features/cycle.py`、`src/qd/features/ladder.py`、`src/qd/features/stock.py`、`src/qd/features/limit.py`
  - `src/qd/strategies/dragon_capture.py`、`src/qd/strategies/registry.py`、`src/qd/strategies/base.py`
  - `src/qd/predict/planner.py`、`src/qd/predict/auction_adjust.py`
  - `src/qd/backtest/engine.py`、`src/qd/backtest/data.py`、`src/qd/backtest/broker.py`
  - `src/qd/risk/sizing.py`、`src/qd/risk/exits.py`、`src/qd/risk/budget.py`
  - `src/qd/learn/guardrails.py`、`src/qd/scheduler.py`、`src/qd/utils/symbols.py`
  - `src/qd/api/routes_data.py`、`src/qd/api/routes_plan.py`、`src/qd/api/routes_auction.py`
  - `config/settings.yaml`、`config/risk.yaml`、`config/strategies.yaml`
  - `tests/`

## ADDED Requirements

### Requirement: 交易日历与全市场数据覆盖

系统 SHALL 提供可支撑 2026 年运行的交易日历、全 A 日线、指数与官方情绪池数据，且缺数可被显式检测。

#### Scenario: 日历覆盖 2026

- **WHEN** 执行 `sync-calendar` 后查询 `trade_calendar`
- **THEN** 日历覆盖 2020-01-01 至 2026-12-31，且 2026-11-02 被标记为交易日

#### Scenario: 全 A 近期历史覆盖

- **WHEN** 同步 2026-04-01 至 2026-10-30 的全 A 日线
- **THEN** 覆盖不少于 5,000 只股票，每个交易日覆盖当日可交易股票数的 90% 以上，`/api/data/status` 最近 120 天无缺口

#### Scenario: 官方情绪池可用

- **WHEN** 查询 2026-10-26 至 2026-10-30 的 `zt_pool`、`zb_pool`、`dt_pool`、`prev_zt_pool`、`strong_pool`
- **THEN** 每个交易日存在记录，且带 `quality=official`；若上游历史数据不可得，则用日线计算并标记 `quality=derived`，不得伪造官方口径

#### Scenario: 历史补数不污染当日快照

- **WHEN** 对历史日期执行快照同步
- **THEN** 不得把当前实时快照写入过去日期；实时快照仅允许写入当天

### Requirement: 每日滚动特征重建

系统 SHALL 在每个交易日收盘后，以至少 120 个交易日回看窗口重建截至当日的特征，使连板、分位、regime 与情绪阶段可信。

#### Scenario: 收盘任务滚动构建

- **WHEN** 调度器在 15:10 执行收盘同步
- **THEN** 特征构建窗口为 `target 前至少 120 个交易日 ~ target`，不得只构建 `target` 单日

#### Scenario: 手工与 API 一致

- **WHEN** 通过 CLI `build-features` 或 `/api/data/sync` 的 `daily` 触发
- **THEN** 使用与调度器相同的滚动窗口与幂等写入逻辑

#### Scenario: 阶段结果可信

- **WHEN** 重建 2026-04-01 至 2026-10-30 特征后查看 `market_daily`
- **THEN** 最近一周 `zt_count`、`max_board`、`heat`、`stage` 来自全市场统计，且与官方池数量偏差可解释

#### Scenario: 无未来函数

- **WHEN** 生成 T 日特征与 T+1 计划
- **THEN** T 日特征只使用 ≤T 日收盘数据，T+1 计划不得引用 T+1 盘中或收盘数据

### Requirement: 可执行次日交易计划

系统 SHALL 在每日收盘后输出可直接执行的次日计划，包含入场方式、价格触发、股数、止损止盈与失效条件。

#### Scenario: 计划字段完整

- **WHEN** 查询 `/api/plan?date=2026-10-30`
- **THEN** 每个候选包含 `entry_mode`（auction/open）、`trigger_low`、`trigger_high`、`shares`、`risk_amount`、`stop_price`、`target_price`、`max_hold`、`invalidation`、`priority`、`grade`

#### Scenario: 参考资金与真实净值

- **WHEN** 存在持仓净值
- **THEN** 股数按真实可用资金与风险预算计算；不存在时按配置参考资金计算并显式标注 `capital_source=reference`

#### Scenario: 计划可执行

- **WHEN** 用户次日开盘前查看计划
- **THEN** 能明确看到“竞价买入/开盘买入/等回踩/不买”及对应触发价与股数，无需再次计算

#### Scenario: 失效条件明确

- **WHEN** 竞价低开超阈值、题材转弱、锚定股断板或炸板
- **THEN** 计划给出取消或降级的明确条件，而不只是一句“谨慎参与”

### Requirement: 竞价微调统一口径

系统 SHALL 在 9:15–9:26 对候选池做竞价微调，并与回测使用完全一致的决策阈值。

#### Scenario: 阈值一致

- **WHEN** 同一候选、同一竞价涨幅分别进入实盘与回测决策
- **THEN** 得到相同 action；默认强买下限 3%，上限按板块（10% 板 7%、20% 板 12%、30% 板 18%）

#### Scenario: 同题材实时强度

- **WHEN** 多个候选属于同一题材
- **THEN** 题材强度由候选同伴的实时竞价涨幅/量能计算，不得使用 T 日静态 `assist_score`

#### Scenario: 决策可执行

- **WHEN** 9:26 生成最终决策
- **THEN** 输出 `direct_buy`、`wait`、`cancel` 及最终触发价、股数、理由；`direct_buy` 同时标注竞价买入或开盘买入

#### Scenario: 竞价数据缺失

- **WHEN** 真实竞价数据不可得
- **THEN** 明确标记 `quality=proxy` 并使用与真实口径相同的阈值，不得放宽为 0% 涨幅即可买

### Requirement: 龙头战法增强

系统 SHALL 以市场总龙头、题材龙头、助攻与梯队为核心选股，并优先使用官方封板质量数据，排除不可买标的。

#### Scenario: 龙头识别

- **WHEN** 某题材当日有多只涨停
- **THEN** 龙头排序综合考虑连板高度、封单额、首封时间、成交额与助攻数量，而非仅 `boards + amount`

#### Scenario: 不可买标的排除

- **WHEN** 标的为 ST、退市、一字板、开盘接近涨停或流动性不足
- **THEN** 不进入可执行计划，并在观察区标注原因

#### Scenario: 阶段约束

- **WHEN** 阶段为冰点或退潮
- **THEN** 禁止新开仓；修复/启动/发酵按阶段权重进攻；高潮/分歧降仓并提示兑现

#### Scenario: 可解释

- **WHEN** 输出候选
- **THEN** 给出市场锚、题材锚、助攻、梯队位置、风险点与策略触发理由

### Requirement: 风险预算覆盖真实亏损

系统 SHALL 用压力情景约束仓位，确保单笔实际亏损（含买入日大跌与隔夜跳空）不超过风险预算上限。

#### Scenario: 跳空压力测试

- **WHEN** 计算股数
- **THEN** 按“买入日跌停 + 次日跳空 -5%”情景估算最坏亏损，默认不超过账户净值 2%，硬上限 3%；超限则降股数或放弃

#### Scenario: T+1 约束

- **WHEN** T+1 买入当日无法卖出且盘中大跌
- **THEN** 仓位必须已覆盖该风险，不得依赖当日止损

#### Scenario: 刹车接入

- **WHEN** 触发日亏损、连亏或回撤刹车
- **THEN** 计划与竞价决策同步降仓/暂停，不只影响回测

#### Scenario: 历史极端样本

- **WHEN** 复现 000010 *ST美丽、000045 深纺织A 交易
- **THEN** 修复后的系统应通过 ST 排除或压力仓位避免出现 -21.9%、-11.8% 的账户级超预算亏损

### Requirement: 回测可复现与验收

系统 SHALL 输出可复现的回测报告，覆盖本周切片与稳定性区间，并包含信号漏斗与约束检查。

#### Scenario: 本周回测

- **WHEN** 运行 2026-10-26 至 2026-10-30 回测
- **THEN** 报告包含每日计划数、候选数、竞价 direct_buy/wait/cancel、成交数、收益、最大回撤，并解释 0 成交原因（若有）

#### Scenario: 稳定性区间

- **WHEN** 运行 2026-07-01 至 2026-10-30 回测
- **THEN** 报告包含总收益、年化、夏普、PF、期望、胜率、最大回撤、平均暴露、单笔最大亏损与基准对比

#### Scenario: 约束检查

- **WHEN** 回测完成
- **THEN** 自动校验无未来函数、严格遵守 T+1、现金非负、股数为 100 股整数倍、停牌不可成交、跌停不可卖、开盘涨停不买

#### Scenario: 达标线与归因

- **WHEN** 稳定性区间结果未达到期望 >0、PF ≥1.2、最大回撤 ≤25%
- **THEN** 不得标记验收通过；必须输出归因（数据、阶段、策略、竞价、风险）与下一步参数调整建议

### Requirement: 学习与影子回测有效性

系统 SHALL 只在影子回测具备统计意义时允许参数生效。

#### Scenario: 零成交不通过

- **WHEN** 新旧参数影子回测成交数为 0 或少于 5 笔
- **THEN** `passed=false`，不得写入生效参数

#### Scenario: 回滚可用

- **WHEN** 影子未通过或实盘回撤超阈值
- **THEN** 可回滚到上一版本参数并记录原因

## MODIFIED Requirements

### Requirement: 历史同步断点与日期语义

历史同步 SHALL 以“最早缺失日/股票覆盖”为准续传，而不是以旧的 `sync_state` 200 只完成状态判定全量完成；对指定日期区间的显式同步必须覆盖该区间内全部在市股票。

### Requirement: 竞价决策口径

竞价决策 SHALL 统一真实与代理阈值、统一题材强度来源，并在决策中给出最终价格与股数；旧“代理 ≥0% 即 direct_buy”规则失效。

### Requirement: 止损与风险预算

止损 SHALL 与买入日风险压力测试联动：止损价基于计划入场价与结构位，仓位按最坏情景反推；旧“仅按 T 日收盘价计算 -5%/-6% 止损”不再作为唯一保护。

### Requirement: ST 与涨跌停判定

ST 识别 SHALL 使用名称前缀/包含匹配，覆盖 `ST`、`*ST`、`SST`、`S*ST`、`退`；涨跌停价按板块与 ST 状态计算并用于成交约束。

## REMOVED Requirements

### Requirement: 单日增量特征构建

**Reason**：仅构建目标日会使连板、分位、regime、阶段全部失真，无法支撑计划与回测。

**Migration**：统一改为至少 120 个交易日滚动窗口重建；历史数据一次性回补后，每日只增量更新窗口内数据。

### Requirement: 影子回测空样本通过

**Reason**：0 成交影子被判定通过会污染参数校准。

**Migration**：改为最少 5 笔成交且新旧参数均有成交，才允许通过。
