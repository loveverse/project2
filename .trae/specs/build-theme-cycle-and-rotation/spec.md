# 板块情绪周期与轮动研究底座 Spec

## Why

当前系统只能判断「全市场」情绪阶段（冰点/修复/启动/发酵/高潮/分歧/退潮/混沌），无法回答交易真正需要的三个问题：**这个板块现在处于周期哪一段、板块内谁是龙头、谁是可做的补涨/二波**。

根因在数据层：`stock_daily_features.theme` 是单一行业标签，5,020 只股票中仅 1,236 只（24.6%）映射到 11 个可读题材，其余仍是 `C39计算机、通信和其他电子设备制造业` 这类证监会行业名；`theme_daily.theme_state` 只有 `大主线/小主线/首板潮/退潮/普通/沉寂`，描述的是「结构类型」而不是「周期位置」。因此驾驶舱看到的只是当日静态梯队，无法形成板块周期、轮动、龙头/补涨的可视化研究闭环。

本 spec 先补齐**题材多标签底座**与**板块六阶段周期引擎**，并在驾驶舱提供可用的板块周期/轮动视图。盘中实时快照、策略与缠论接入作为后续独立 spec，避免一次改动过大。

## What Changes

- 新增东财概念板块数据源：板块注册表、当前成分、板块指数日线；行业映射保留为兜底。
- 新增多标签题材归属：一只股票可同时属于多个概念板块，并记录主题材，供现有策略兼容读取。
- 新增板块指数与强度指标：板块日线、成交额、涨跌家数、板块内涨停/炸板/连板高度、相对全市场强弱（RS 5/10/20 日）。
- 新增板块六阶段周期引擎：`冰点 / 启动 / 发酵 / 高潮 / 分歧 / 退潮`，按板块自身历史分位与市场中枢判定，输出阶段分、阶段持续天数、置信度与证据。
- 新增板块轮动/主线判定：基于概念题材生成 `concept_regime / concept_mainline_theme / concept_rotation_flag`，并提供板块×日期轮动矩阵；原 `theme_regime` 等字段保持不变以兼容现有策略。
- 新增只读 API：板块周期列表、板块历史序列、轮动矩阵、板块内龙头/补涨清单。
- 驾驶舱新增「板块周期与轮动」面板：阶段徽标、周期位置条、板块×日期热力图、选中板块的指数/涨停叠加图、龙头/补涨列表。
- 现有 `theme_daily`、`/api/themes`、`/api/themes/ladder`、策略读取字段保持向后兼容；新增字段不破坏旧调用。
- **BREAKING（数据口径）**：历史题材归属使用「当前概念成分近似回算」，字段标注 `quality=current_approx`；重建 2023 至今特征后，回测结果可能变化，需重新记录基线。

## Impact

- Affected specs: `build-ashare-data-foundation`、`fix-data-and-daily-execution`、`enhance-chan-analysis-and-2023-history`
- Affected code:
  - `config/settings.yaml`、`config/theme_map.yaml`
  - `src/qd/providers/`（新增概念板块 provider）
  - `src/qd/store/schema.sql`、`src/qd/store/db.py`（新增表与迁移）
  - `src/qd/sync/`（题材同步、特征流水线）
  - `src/qd/features/ladder.py`、`src/qd/features/sentiment.py`（多标签聚合与轮动）
  - `src/qd/features/`（新增板块周期引擎）
  - `src/qd/api/routes_market.py`
  - `src/qd/cli.py`
  - `web/src/views/Cockpit.vue`、`web/src/format.ts`、`web/src/styles/main.css`
  - `tests/`（新增板块周期/多标签/API 用例，更新题材梯队用例）

## 后续阶段（不在本次范围）

- 盘中当日实时快照与板块强度：关键时点全市场快照 + 候选池/板块龙头轮询，新增盘中机会清单。
- 策略与缠论融合：用板块周期门控 `catch_up / second_wave / dragon_capture / high_low_switch`，把缠论二买/三买与二波结构接入信号理由。
- 分板块阶段回测归因：按板块周期阶段统计胜率、期望、回撤，验证周期信号是否真正创造 alpha。

## ADDED Requirements

### Requirement: 概念题材注册与多标签归属

系统 SHALL 维护概念板块注册表与股票-题材多标签关系，并保留行业映射作为兜底。

#### Scenario: 同步概念板块

- **WHEN** 执行题材同步任务且东财概念接口可用
- **THEN** 系统写入 `theme_registry`（板块代码、名称、来源、是否启用），并写入每个板块的当前成分到 `stock_theme_membership`
- **AND** 同一股票可拥有多条题材记录，`is_primary=TRUE` 的主题材用于兼容现有策略与个股特征
- **AND** 记录 `quality=snapshot` 与抓取时间 `as_of`

#### Scenario: 概念接口失败

- **WHEN** 概念板块接口超时、返回空或字段异常
- **THEN** 题材同步任务记录失败原因并继续执行，不阻塞收盘同步、特征构建与次日计划
- **AND** 未覆盖股票回退到 `theme_map.yaml` 行业映射，`theme_source=industry`

#### Scenario: 历史题材归属

- **WHEN** 重建 2023 至今的板块历史特征
- **THEN** 使用当前概念成分近似回算，`quality=current_approx`，并在 API 与页面中明确标注口径
- **AND** 系统不把当前成分伪装成历史真实成分

### Requirement: 板块指数与板块强度

系统 SHALL 为每个启用题材维护日线指数与强度指标。

#### Scenario: 板块指数落库

- **WHEN** 同步某板块的日线历史
- **THEN** `theme_index_daily` 写入日期、开高低收、涨跌幅、成交额、换手率与来源
- **AND** 概念指数缺失时，可用成分股等权收益回退，`source=equal_weight`

#### Scenario: 板块强度计算

- **WHEN** 构建某交易日板块特征
- **THEN** 系统输出板块内涨停数、炸板数、跌停数、上涨/下跌家数、最高板、首板占比、板块成交额
- **AND** 输出板块相对全市场指数与相对全市场涨停强度的 RS5 / RS10 / RS20

### Requirement: 板块六阶段情绪周期

系统 SHALL 为每个板块独立判定 `冰点 / 启动 / 发酵 / 高潮 / 分歧 / 退潮` 六阶段，并输出可解释证据。

#### Scenario: 启动

- **WHEN** 板块涨停数从低位回升、首板占比高、板块指数转强且热度分位仍低于中位
- **THEN** 判定为「启动」，并输出 `cycle_score`、`cycle_days`、`confidence` 与触发证据

#### Scenario: 发酵

- **WHEN** 板块连续 2 日以上有涨停、出现 2 板以上梯队、助攻家数扩张、龙头未断板
- **THEN** 判定为「发酵」

#### Scenario: 高潮

- **WHEN** 板块涨停数与热度处于自身 60 日高分位、最高板抬升、板块指数显著强于市场
- **THEN** 判定为「高潮」，并给出拥挤度/兑现风险提示

#### Scenario: 分歧

- **WHEN** 板块热度仍高但龙头断板/炸板、晋级率下降、涨停数从峰值回落
- **THEN** 判定为「分歧」，并标记龙头状态与断板数量

#### Scenario: 退潮

- **WHEN** 板块涨停数较近 5 日峰值腰斩、龙头断板、板块指数 5 日转负、宽度明显收缩
- **THEN** 判定为「退潮」，并禁止将该板块的补涨/二波作为首选方向

#### Scenario: 冰点

- **WHEN** 板块涨停数接近 0、热度处于自身 60 日低分位、板块指数接近 20 日低位
- **THEN** 判定为「冰点」，只保留观察，不输出进攻候选

#### Scenario: 数据不足

- **WHEN** 板块历史不足 20 个交易日或成分/指数缺失
- **THEN** 阶段输出「数据不足」或中性状态，不伪造周期结论

### Requirement: 板块轮动与主线判定

系统 SHALL 基于概念题材重算市场级主线/轮动状态，并提供轮动矩阵。

#### Scenario: 轮动判定

- **WHEN** 多个板块同时活跃、最强板块相对次强板块没有明显涨停优势、近 3 日领涨板块频繁切换
- **THEN** `theme_regime=轮动`，`rotation_flag=TRUE`

#### Scenario: 主线判定

- **WHEN** 单一板块连续多日涨停数领先且优势显著（涨停数 ≥ 次强板块 1.5 倍）
- **THEN** `theme_regime=小主线/大主线`，并输出 `mainline_theme`

#### Scenario: 轮动矩阵

- **WHEN** 请求最近 N 个交易日的板块轮动数据
- **THEN** 返回 Top 板块 × 日期的阶段/热度/涨停数矩阵，供热力图与强弱切换分析

### Requirement: 板块研究 API

系统 SHALL 提供只读 API，供驾驶舱与后续复盘页使用。

#### Scenario: 板块周期列表

- **WHEN** 请求 `GET /api/themes/cycle?date=`
- **THEN** 返回当日活跃板块的阶段、阶段分、持续天数、热度、RS、涨停结构、龙头、补涨数量与证据摘要

#### Scenario: 板块历史序列

- **WHEN** 请求 `GET /api/themes/{theme}/history?start=&end=`
- **THEN** 返回该板块每日阶段、热度、指数、涨停数、最高板、龙头与 RS 序列

#### Scenario: 板块内龙头与补涨

- **WHEN** 请求 `GET /api/themes/{theme}/stocks?date=`
- **THEN** 返回板块龙头、连板梯队、低位补涨候选（近 5 日相对龙头落后幅度、板位、是否一字/ST）与基础缠论摘要
- **AND** 不输出可执行买卖指令，只作为研究清单

#### Scenario: 兼容旧接口

- **WHEN** 旧客户端仍请求 `GET /api/themes` 或 `GET /api/themes/ladder`
- **THEN** 响应保留原字段与排序，新增字段只能追加，不能删除或改名

### Requirement: 驾驶舱板块周期可视化

系统 SHALL 在驾驶舱提供板块周期与轮动的可视化面板。

#### Scenario: 板块周期列表

- **WHEN** 用户打开驾驶舱
- **THEN** 面板展示活跃板块的阶段徽标、周期位置条、涨停数、最高板、RS、龙头与阶段持续天数
- **AND** 按阶段分/热度排序，默认只展示强势与活跃板块

#### Scenario: 板块轮动热力图

- **WHEN** 用户查看板块轮动面板
- **THEN** 展示 Top 板块 × 最近 20 个交易日的热力图，颜色表达阶段或热度
- **AND** 悬停可看到当日涨停数、最高板与阶段

#### Scenario: 选中板块详情

- **WHEN** 用户点击某个板块
- **THEN** 展示板块指数与全市场指数的归一化叠加、板块涨停数柱、最高板高度线与当前阶段标记
- **AND** 右侧展示龙头、连板梯队与补涨候选

#### Scenario: 空数据与失败

- **WHEN** 板块周期接口失败或当日无活跃板块
- **THEN** 面板显示明确空态，驾驶舱其余模块正常工作，不出现整页崩溃

## MODIFIED Requirements

### Requirement: 题材梯队

原 `theme_daily` 与 `/api/themes/ladder` 基于单一行业标签。修改后 SHALL 支持概念题材多标签聚合，同一股票可贡献到多个板块；`theme_daily` 新增 `theme_code`、`theme_source`、`quality`、`cycle_stage`、`cycle_score`、`cycle_days`、`heat_pct`、`rs_5d/10d/20d`、`leader_state` 等字段，原字段保持兼容。

### Requirement: 市场情绪与主线

原 `market_daily.theme_regime / mainline_theme / rotation_flag` 基于行业标签，本次保持不变以兼容现有策略与回测。系统 SHALL 新增 `concept_regime / concept_mainline_theme / concept_rotation_flag`，优先使用概念题材的涨停聚合与板块指数强度计算，行业题材仅作兜底；市场级八阶段逻辑保持不变。

## REMOVED Requirements

无。本 spec 不移除现有能力，只新增与扩展。
