# 策略校准统一进回测 Spec

## Why
当前「学习」是独立工作区，参数校准、版本、影子验证与回测割裂；选股只有一套短线连板口径，缺少策略维度；校准只看成交与 regime，没有纳入大盘情绪、微盘股情绪、连板高度突破、晋级率、绕异动等短线核心信号；高胜率参数版本也无法固化，后续校准可能把已经有效的版本改坏。

## What Changes
- 移除独立「学习」工作区、页面与 `/api/learn/*` 对外入口，校准/版本/影子/日报全部并入「回测」。
- 回测新增顶层「策略」字段 `strategy_profile`，默认 `short_term_limitup`（短线连板）；建立策略注册表，后续新增策略只增加配置与选股实现，不改回测主流程。
- 新增每日策略校准快照：大盘情绪、微盘股情绪、个股高度、连板晋级率、绕异动状态（10 日 100% / 30 日 200%）。
- 校准规则升级：高度突破、晋级率抬升、30 日绕异动后继续走强视为情绪高涨，提高进攻强度；大盘/微盘情绪转弱、晋级率下降则收缩仓位与评分门槛，所有变动受护栏限幅。
- 新增策略版本：保存策略 + 参数 + 绩效快照，支持锁定、启用、回滚，高胜率版本不会被后续自动校准覆盖。
- **BREAKING** `/api/learn/*` 迁移到 `/api/backtest/strategy/*`，`/learn` 路由重定向到回测工作区。

## Impact
- Affected specs：回测参数验证、自适应校准、选股策略、统一工作台导航
- Affected code：
  - 后端：`src/qd/api/routes_learn.py`、`routes_backtest.py`、`schemas.py`、`app.py`、`src/qd/backtest/engine.py`、`src/qd/predict/daily_selection.py`、`src/qd/learn/*`、`src/qd/config.py`、`src/qd/store/schema.sql`、`src/qd/scheduler.py`、`src/qd/cli.py`
  - 配置：`config/learn.yaml`、`config/strategies.yaml`、`config/settings.yaml`
  - 前端：`web/src/views/backtest/index.vue`、`web/src/views/learn/index.vue`（删除）、`web/src/views/stocks/index.vue`、`constants.ts`、`types.ts`、`web/src/router.ts`
  - 测试：`tests/test_api.py`、`tests/test_adaptive.py`、新增策略/校准/版本相关测试

## ADDED Requirements

### Requirement: 回测策略字段
系统 SHALL 在回测请求、回测运行记录和回测结果中提供 `strategy_profile` 字段，内置默认策略 `short_term_limitup`（短线连板）。

策略注册表放在 `config/strategies.yaml` 的 `strategy_profiles` 下，每个策略包含：
- `label`：展示名称
- `enabled_strategies`：该策略启用的选股子策略
- `selection`：选股条件（主线层级、是否只做小主线、分歧买入、Top N、评分权重等）
- `calibration`：该策略允许校准的开关与幅度

#### Scenario: 默认策略回测
- **WHEN** 用户未显式选择策略即提交回测
- **THEN** 系统使用短线连板策略执行，并在运行记录与结果中标注 `strategy_profile=short_term_limitup`

#### Scenario: 后续新增策略
- **WHEN** 配置中注册新的策略及其选股条件
- **THEN** 回测页可选中该策略并按对应条件选股，回测引擎主流程无需修改

### Requirement: 每日策略校准快照
系统 SHALL 为每个交易日生成策略校准快照，至少包含以下信号（全部只使用日期 ≤ T 的数据）：

| 维度 | 字段/来源 | 判定 |
| --- | --- | --- |
| 大盘情绪 | `market_daily.stage / index_ret / zt_count / dt_count / broken_rate / prev_zt_median_ret / total_amount` | 阶段、赚钱效应、量能相对 20 日中枢 |
| 微盘股情绪 | `features/market_style.compute_style` 的 `micro_score / small_cap_ratio / first_ratio / style` | 微盘抱团、科技主升或混沌 |
| 个股高度 | `market_daily.max_board` + 近 20 日最高板 | `height_break = 当日最高板 > 前 20 日最高板` |
| 连板晋级率 | `promotion_rate_all / promotion_1to2 / promotion_2to3 / promotion_3to4plus` | 相对近 5 日中位数的抬升或回落 |
| 绕异动 | `anomaly` 的 `dev10 / dev30 / headroom_10d / headroom_30d` | 10 日 100% 是否主流、30 日 200% 是否被突破并继续走强 |

#### Scenario: 连板高度突破
- **WHEN** 当日最高板严格高于近 20 个交易日的最高板
- **THEN** 标记 `height_break=true`，视为短线高度打开；校准提高进攻参数（阶段仓位上限上调、评分门槛下调），单次变动受 ±10% 护栏限制

#### Scenario: 晋级率同步抬升
- **WHEN** `height_break=true` 且当日晋级率高于近 5 日中位数
- **THEN** 额外提高连板/接力相关参数，并在快照中记录「高度突破带动晋级率」证据

#### Scenario: 30 日绕异动后继续走强
- **WHEN** 标的 30 日累计偏离已接近或达到 200%，但之后仍继续涨停/创新高
- **THEN** 标记情绪高涨信号，提高二波/接力策略权重与仓位，但不突破风险上限

#### Scenario: 情绪走弱
- **WHEN** 微盘股情绪转弱且连板晋级率同步下降
- **THEN** 校准收缩进攻阶段仓位上限并提高评分门槛，受护栏限幅

#### Scenario: 不使用未来数据
- **WHEN** 在回测第 T 日执行校准
- **THEN** 只使用日期 ≤ T 的行情与已实现成交

### Requirement: 策略版本管理
系统 SHALL 持久化策略版本，包含策略标识、参数快照、绩效指标（胜率、期望、笔数、最大回撤、总收益）、状态、来源与锁定标记，并支持启用、锁定、回滚。

版本状态：
- `candidate`：保存或校准生成的候选版本
- `active`：当前生效版本
- `archived`：历史版本
- `pinned`：用户锁定的高胜率版本，自动校准不得覆盖或停用

#### Scenario: 保存高胜率版本
- **WHEN** 用户对已完成回测点击「保存为版本」
- **THEN** 系统写入策略版本，记录策略、参数与绩效，状态为候选

#### Scenario: 锁定版本
- **WHEN** 用户锁定某个高胜率版本
- **THEN** 后续自动校准只能新建版本，不得覆盖或停用该锁定版本

#### Scenario: 版本回滚
- **WHEN** 用户选择历史版本回滚
- **THEN** 生效版本切回目标版本，并写入校准/变更记录

### Requirement: 回测内统一校准入口
系统 SHALL 在回测工作区提供策略选择、情绪快照、校准记录、影子验证、版本列表与日报，对外 API 统一挂在 `/api/backtest/strategy/*` 下：
- `GET /status`、`GET /profile`、`GET /params`、`GET /calibrations`、`GET /shadows`、`GET /report`
- `POST /recalibrate`、`POST /rollback`、`POST /lock`
- `GET /versions`、`POST /versions`、`POST /versions/{version}/activate`、`POST /versions/{version}/pin`

#### Scenario: 回测页查看与操作
- **WHEN** 用户打开回测工作区
- **THEN** 可以看到当前策略、当日情绪校准快照、版本列表与校准记录，并可触发校准、锁定与回滚

## MODIFIED Requirements

### Requirement: 自适应回测
自适应回测 SHALL 在现有 walk-forward 校准基础上，按所选 `strategy_profile` 执行，并把大盘情绪、微盘股情绪、连板高度突破、晋级率、绕异动信号纳入参数建议；所有参数变动仍受样本门槛、±10% 限幅、影子验证与回滚护栏约束。

## REMOVED Requirements

### Requirement: 独立学习工作区
**Reason**：校准与回测同源，独立入口造成功能割裂与重复维护。
**Migration**：`/learn` 重定向到 `/stocks?view=backtest`；`/api/learn/*` 迁移到 `/api/backtest/strategy/*`；底层 `qd.learn` 校准引擎保留，作为回测内部实现；历史数据表保留不做删除。
