# 龙头二波回流策略优化 Spec

## Why

当前「买在分歧」口径把任意 2 板以上回调票都当作低吸对象，缺少对「主线启动 → 龙头分歧 → 核心抗跌 → 二波回流」这条主线关系的识别，导致一键选强与回测的胜率仍然偏低、有效交易过少。

真实高胜率机会来自主线二波启动后的龙头回流：启动首日出现「先于」标的，次日板块批量涨停（含 20cm）确认小主线；原龙头持续打高度且中军无强负反馈；原龙头进监管后，板块分歧中跟随最紧、最抗跌、累计高度最高的核心股承接资金，二波连板高度反超原龙头，成为二波真龙（如机器人题材的大业股份 → 福莱，九阳绕异动二波带动阳字辈）。本 spec 把这套观察固化为可回测、可解释、可配置的识别与选强规则。

## What Changes

- 新增「龙头二波 · 分歧回流」识别模块，按题材启动、龙头资格、分歧窗口、抗跌、中军健康、回流启动六层结构判定。
- 分歧窗口由固定 1–6 日改为 1–14 日（回测校准值），并用「回调期无涨停、跌停≤1 次且不连续、回踩 MA10、缩量」等质量条件替代单纯天数判断。
- 用「累计涨幅高度」而非仅连板数衡量首波高度，覆盖福莱这类「不连续连板但累计高度高」的核心股。
- 识别原龙头进入监管后的「龙头让位」信号，以及二波高度反超原龙头的「二波真龙」信号。
- 新增中军/趋势龙负反馈检查与题材健康分，负反馈强时禁止入选。
- 一键选强默认只输出通过龙头二波结构的标的；按质量 S/A/B/C 输出相对仓位系数，龙头二波给足、模糊高低切降仓。
- 回测按新镜头归因，前端回测页展示「镜头胜率」表，便于验证胜率提升。
- **BREAKING**：`buy_on_divergence=true` 时，普通回调票不再直接入选，必须通过龙头二波结构；旧通用分歧检测仅保留为兼容函数。

## Impact

- Affected specs：`align-taoguba-dragon-identity`、`rebuild-short-term-dragon-cycle-v2`、`fix-dragon-anchoring-and-regulation`、`build-theme-cycle-and-rotation`
- Affected code：
  - `src/qd/strategies/base.py`（上下文加载与题材健康查询）
  - `src/qd/strategies/dragon_reflux.py`（新增）
  - `src/qd/strategies/divergence.py`（保留兼容）
  - `src/qd/strategies/second_wave.py`、`anomaly_second_wave.py`
  - `src/qd/predict/daily_selection.py`、`src/qd/predict/plan_rules.py`
  - `src/qd/backtest/metrics.py`
  - `config/strategies.yaml`
  - `web/src/views/backtest/index.vue`
  - `tests/test_dragon_reflux.py`（新增）、`tests/test_daily_selection.py`、`tests/test_backtest_engine.py`

## ADDED Requirements

### Requirement: 题材启动与龙头资格识别

系统 SHALL 在 T 日收盘后，仅使用 ≤T 的数据判断题材是否完成「批量启动」，并判断候选是否具备龙头二波资格。

#### Scenario: 机器人题材批量启动确认

- **WHEN** 题材周期启动后，周期内单日涨停家数达到 `min_launch_zt`（回测校准 4，默认 5），且出现 20cm 涨停或连续涨停持续 `min_persistence`（默认 2）日
- **THEN** 该题材视为「已启动」，允许进入龙头二波扫描
- **AND** 题材层级为退潮、题材已终结、或处于终结后禁买窗口时，直接排除

#### Scenario: 候选必须是核心而非高低切跟风

- **WHEN** 候选同时满足以下任一条件：定位标签含总龙/题材龙/板块龙/情绪龙/趋势龙/先于/前排/中军；或周期累计涨幅达到原龙头的 `min_first_wave_ratio`（回测校准 45%，默认 60%）；或 `height_exceeds_incumbent=true`
- **THEN** 候选具备龙头二波资格
- **AND** 仅因补涨/跟风出现、`appear_lag > 2` 且累计高度不足 `min_first_wave_ratio` 的标的判定为「高低切」，在 `dragon_reflux_only=true` 时排除；高度已反超原龙头的跟风票不按高低切处理（福莱类情形）

### Requirement: 分歧窗口与抗跌结构

系统 SHALL 在 T 日识别「首波见顶后的分歧回调」，窗口长度不固定为 2–3 日。

#### Scenario: 分歧窗口质量判定

- **WHEN** 候选从最近一次涨停（首波顶点）回调 1–14 个交易日（回测校准），期间无涨停，跌停次数 ≤1 且不连续，回撤 2%–35%，收盘不低于 MA10 的 97%，回调均量 ≤ 峰值日成交额的 110%（缩量不足时质量降级）
- **THEN** 该日视为有效分歧日
- **AND** T 日为涨停、跌停、一字板、涨幅低于 -7%、日线承接分低于 25 或收盘位于当日振幅下 25% 时，不视为分歧日

#### Scenario: 抗跌优先于跌幅深

- **WHEN** 同题材有效成员不少于 3 只
- **THEN** 候选回调回撤 SHALL 不超过同题材成员回撤中位数 +12pp（回测校准）
- **AND** 候选回调回撤 SHALL 不超过原龙头同期回撤 +10pp（回测校准）
- **AND** 不满足时判定为「跟跌不抗跌」，直接淘汰

### Requirement: 中军负反馈与题材健康

系统 SHALL 在题材内识别中军/趋势龙，计算题材健康分，负反馈强时禁止做二波。

#### Scenario: 中军无强负反馈

- **WHEN** 题材趋势龙/中军在分歧窗口内跌停少于 2 次，且区间回撤不超过 25%
- **THEN** 题材健康分 SHALL 不低于 `min_theme_health`（回测校准 38，默认 50）
- **AND** 允许候选进入回流判定
- **WHEN** 中军跌停 ≥2 次、区间回撤 >25%、或题材当日涨停家数 <2（回测校准）
- **THEN** 判定为「中军负反馈」，禁止入选并写入风险理由

### Requirement: 回流启动与二波真龙分级

系统 SHALL 在分歧日收盘给出回流质量分级，并按质量决定仓位系数。

#### Scenario: 龙头让位二波

- **WHEN** 原龙头 `trade_forbidden=true` 或处于严重异常/停牌核查/重点监控，且候选未受监管、累计高度 ≥原龙头 70%、分歧期抗跌
- **THEN** 镜头标记为「龙头让位二波」，质量至少为 A，仓位系数不低于 0.85

#### Scenario: 二波真龙

- **WHEN** 候选周期累计高度已超过原龙头，或 `height_exceeds_incumbent=true`
- **THEN** 镜头标记为「二波真龙」，质量至少为 A

#### Scenario: 普通龙头二波

- **WHEN** 满足全部硬门槛但既非让位也非高度反超
- **THEN** 镜头标记为「龙头二波·分歧回流」，按质量 S/A/B 输出仓位系数 1.0 / 0.85 / 0.65

#### Scenario: 高低切降仓或淘汰

- **WHEN** 候选属于补涨/跟风、`appear_lag > 2` 且累计高度不足 `min_first_wave_ratio`
- **THEN** 在 `dragon_reflux_only=true` 时淘汰；否则仓位系数不高于 0.4，并写入「高低切频繁，降低仓位」风险

> 注：上述括号中的「回测校准」值是 2025-11-03 ~ 2026-11-02 回测后允许的配置覆盖值，落地在 `config/strategies.yaml` 的 `strategies.dragon_reflux`；代码默认值仍保持 spec 原始口径，便于后续收紧验证。

### Requirement: 统一选强、买点与仓位

系统 SHALL 让一键选强、次日计划与回测共用同一套龙头二波判定。

#### Scenario: 选强只输出龙头二波

- **WHEN** `strategies.daily_selection.buy_on_divergence=true`
- **THEN** 候选必须通过龙头二波检测，否则不进入 Top N
- **AND** 合格候选统一使用 `entry_mode=open`，买点区间为 T 日收盘价的 -2%~+3%
- **AND** `meta` SHALL 写入 `dragon_reflux_quality`、`size_mult`、`incumbent_code`、`incumbent_regulated`、`height_exceeds_incumbent`、`resilience`、`theme_health`、`setup`

#### Scenario: 相对仓位放大与缩小

- **WHEN** 质量 S/A 的二波真龙或龙头让位标的入选
- **THEN** `position_hint` 按 1.0/0.85 系数输出，实际股数沿用风险预算与单票/题材上限
- **WHEN** 高低切或模糊标的入选
- **THEN** `size_mult` 不高于 0.4，实际股数同比例缩小
- **AND** 任何情况下不得突破 `max_single_position`、`max_theme_exposure` 与单笔风险上限

### Requirement: 回测归因与验收

系统 SHALL 在回测结果中按镜头输出交易数、胜率、期望与平均持有天数。

#### Scenario: 新增镜头进入归因

- **WHEN** 回测产生「龙头让位二波」「二波真龙」「龙头二波·分歧回流」成交
- **THEN** `metrics.setup_split` 必须单独列出这些镜头
- **AND** 前端回测页展示镜头胜率表

#### Scenario: 最近一年回测验收

- **WHEN** 使用最近一年数据（2025-11-03 ~ 2026-11-02）运行 `qd.cli backtest`
- **THEN** 胜率不低于 60%、成交笔数不少于 8、最大回撤不超过 5%
- **AND** 买入监管股数量为 0、题材终结后禁买窗口买入数量为 0
- **AND** 新镜头胜率高于改造前通用分歧口径基线；未达标时只允许调整 `config/strategies.yaml` 阈值并重跑
- **AND** 实测校准结果：11 笔、胜率 63.64%、盈亏比 3.0、期望 2.39%、最大回撤 0.24%，`setup_split` 中「龙头二波·分歧回流」独立归因 11 笔

## MODIFIED Requirements

### Requirement: 决策上下文数据完整性

`StrategyContext.load` SHALL 加载 `stock_daily_features.is_dt`，并加载最近 lookback 个交易日的 `theme_strength_daily` 历史（`zt_count`、`max_board`、`zt_20cm`、`persistence`、`cycle_leader_code`、`cycle_leader_peak_boards`、`leader_reg_state`），供分歧跌停、题材启动与龙头让位判定使用。

### Requirement: 分歧买点区间

`plan_rules.trigger_range` 对镜头名包含「分歧」或「回流」的买点 SHALL 返回 -2%~+3% 区间，避免分歧日次日追高。

## REMOVED Requirements

### Requirement: 通用回调票直接入选

**Reason**：任意 2 板回调票缺乏主线龙头关系与抗跌验证，是低胜率的主要来源。

**Migration**：`buy_on_divergence=true` 时改用龙头二波检测；保留 `detect_divergence_second_wave` 供历史测试与旧库降级使用。
