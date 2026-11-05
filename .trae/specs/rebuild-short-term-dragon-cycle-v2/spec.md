# 短线龙头周期系统 v2 重构 Spec

## Why

当前系统能识别题材和龙头，但在实盘口径上存在四处系统性偏差：

1. 事件型题材（业绩预增、并购重组、政策区域）抢占了唯一主因，导致黄金、医药、船舶等真实行业被拆散，主线排名失真；
2. 主线判定依赖“连续 3 日 + 20 日历史 + 绝对涨停家数”，错过启动段和小主线，状态日间抖动；
3. 角色按日重算，先锋/前排/中军每天换人，中军还会选中 confirmed=false 的扩散成员；
4. 盘中调度从未真正运行，没有分钟 K，历史首封时间与竞价数据大面积缺失。

本 spec 把这四块收敛成一套可回测、可展示、可执行的短线龙头周期系统。

## What Changes

- **主因规则重写**：事件标签降为 L3 加分，不再参与唯一主因；产业题材按“成簇优先 + 原串顺序”选择。
- **主线改为三阶段结构确认**：启动（自适应爆发或 20cm 小主线）→ 确认（持续 + 高标）→ 分歧/二波；取消新题材 20 日历史硬否决。
- **角色绑定本轮周期**：先锋、空间龙、中军、跟风、补涨按 `cycle_id` 计算，中军必须 core 且启动窗口量价同步。
- **新增总龙/板块龙/补涨龙与关系链**：总龙按板高 + 题材强度 + 资金/板块分裁决；补涨按断板节点 + 题材正宗 + 低位小盘 + 资金认可。
- **高低切与二波按淘股吧口径重写**：高低切只做真切换，候选 2–4 板，目标高度为旧龙 0.6–0.7 倍；二波覆盖首阴反包与 3–5 日调整后二波，绕异动要求 `headroom > 0`。
- **数据与盘中底座补齐**：`serve --scheduler` 单进程常驻、行情源降级、分层落库、池内 3 分钟 K、历史低置信度标记。
- **驾驶舱重构**：大盘状态条 + 赚钱效应 + 主线梯队/核心强度 + 龙头关系链 + 增强叠加 K；旧六阶段面板合并进 v2 主线表。
- **BREAKING**：事件题材不再计入主线与唯一主因；角色由“按日”改为“按周期”；旧“板块周期与轮动”面板移除，阶段统一使用 v2 口径。

## Impact

- 影响 specs：
  - `rebuild-theme-mainline-and-dragon-system`（主因、主线、角色、补涨规则被本 spec 取代）
  - `build-theme-cycle-and-rotation`（旧六阶段面板合并）
  - `build-ashare-data-foundation`（调度、盘中存储、数据质量）
  - `build-fullscreen-stock-chan-terminal`（股票库左栏分组）
- 影响代码：
  - `src/qd/features/theme_taxonomy.py`、`theme_rebuild.py`、`mainline.py`、`theme_roles.py`、`dual_axis.py`、`leader_lifecycle.py`、`anomaly.py`
  - `src/qd/sync/intraday_sync.py`、`scheduler.py`、`providers/sina_snapshot.py`、`store/schema.sql`
  - `src/qd/strategies/mainline_swing.py`、`dragon_capture.py`、`high_low_switch.py`、`second_wave.py`、`catch_up.py`、`resonance.py`
  - `src/qd/backtest/data.py`、`engine.py`、`metrics.py`
  - `src/qd/api/routes_research.py`、`routes_market.py`、`routes_intraday.py`、`routes_stocks.py`
  - `web/src/views/Cockpit.vue`、`Stocks.vue`

## ADDED Requirements

### Requirement: 唯一主因只允许产业题材

系统 SHALL 在生成 `stock_limit_reason` 主因时排除事件标签，并按“当日同题材 ≥2 家的产业簇优先、原串顺序次之”选择唯一主因。

#### Scenario: 业绩预增不再吞并行业
- **WHEN** 涨停原因为 `机器人电池+智能眼镜电池+三季报增长`
- **THEN** 主因为 `机器人`，不是 `业绩预增`

#### Scenario: 首尾标签顺序
- **WHEN** 同一股票同时属于两个 ≥2 家的产业簇
- **THEN** 取 `reason_raw` 中出现更早的产业标签

#### Scenario: 无产业簇
- **WHEN** 所有产业标签当日都不成簇
- **THEN** 取原串第一个产业标签；没有产业标签时回落到行业分类

#### Scenario: 事件题材加分
- **WHEN** 事件标签为孤狼
- **THEN** 0 加分，不进入主线排名
- **WHEN** 同事件标签 ≥3 家且次日有溢价/晋级
- **THEN** 按启动 +5、发酵 +8、高潮 +10 加分，封顶 10

### Requirement: 主线三阶段确认

系统 SHALL 用启动、确认、分歧/二波三阶段判定题材，不再要求新题材具备 20 日历史。

#### Scenario: 自适应启动
- **WHEN** 当日题材涨停 ≥5 家，且 ≥ 自身前 5 日均值 2 倍（或自身 20 日分位 ≥80%）
- **THEN** 标记为启动

#### Scenario: 小主线启动
- **WHEN** 题材涨停 ≥3 家，其中 ≥1 家 20cm 涨停，且出现 ≥2 板
- **THEN** 标记为启动，样本不足只降置信度不降级

#### Scenario: 确认
- **WHEN** 涨停 ≥ 启动日 60%，出现 ≥3 板高标（核心题材 ≥5 板），RS > 0，龙头未断
- **THEN** 标记为确认/主线

#### Scenario: 分歧与二波
- **WHEN** 高标断板或首阴，同题材低位 1–2 板新增 ≥2 家且高标 T+1 修复
- **THEN** 主线延续，允许二波/高低切候选
- **WHEN** 高标不修复且补涨不接力
- **THEN** 转退潮，相关候选失效

### Requirement: 角色绑定本轮周期

系统 SHALL 以 `cycle_id = theme_id + 周期起始日` 计算角色，角色在周期内保持稳定，被超越时记录切换事件。

#### Scenario: 周期先锋
- **WHEN** 题材启动
- **THEN** 先锋为本轮首个涨停日首封最早的核心股，周期内不变

#### Scenario: 空间龙
- **WHEN** 周期内出现更高板
- **THEN** 空间龙切换，并写入 `role_event=晋级/切换`

#### Scenario: 中军
- **WHEN** 候选来自 extended 或 confirmed=false
- **THEN** 不允许作为中军
- **WHEN** 容量核心不在涨停名单
- **THEN** 必须在启动窗口内成交额分位 ≥70% 且板块 RS 同步走强才可作为中军

#### Scenario: 跟风与补涨
- **WHEN** 核心股启动顺序靠后、板高落后 ≥2 板、封单弱
- **THEN** 标记跟风
- **WHEN** 同题材低位首板/2 板且 5 日涨幅落后前排 ≥5pp
- **THEN** 进入补涨池（包含当日涨停）

### Requirement: 总龙、板块龙与补涨龙

系统 SHALL 输出总龙、板块龙、补涨龙及关系链，并落库以支持历史回溯。

#### Scenario: 总龙裁决
- **WHEN** 多只股票同板高
- **THEN** 依次比较题材涨停家数/RS、资金分、板块分、成交额
- **WHEN** 所属题材为退潮或题材涨停 <3 家
- **THEN** 不作为总龙候选

#### Scenario: 补涨节点与正宗度
- **WHEN** 板块龙首次断板日 D
- **THEN** 只在 D-1 ~ D+2 生成补涨候选，首板优先
- **WHEN** 候选涨停原因与龙头主因标签重合、或为 confirmed 概念成分
- **THEN** 正宗度加分；纯名字/地域/生肖标签剔除
- **WHEN** 断板日题材批量跌停或涨停腰斩
- **THEN** 当日不生成补涨

#### Scenario: 补涨高度与仓位
- **WHEN** 补涨候选成立
- **THEN** 目标高度 = 龙头最高板 - 2，仓位 1–2 成，断板即走

### Requirement: 高低切只做真切换

系统 SHALL 只在不同题材之间做高低切，同题材内部高低切归入补涨。

#### Scenario: 触发与候选
- **WHEN** 旧主线退潮且龙头断板，新题材处于启动/确认、≥3 板高标、20cm ≥1
- **THEN** 新题材内 2–4 板最高标成为候选
- **THEN** 目标高度 = 旧龙最高板 × 0.6–0.7

#### Scenario: 次日验证
- **WHEN** 新题材核心股次日平均高开 <5%
- **THEN** 取消执行

### Requirement: 二波覆盖首阴反包与调整二波

系统 SHALL 支持首阴次日反包与 3–5 日调整后二波两种买点，并要求异动安全垫为正。

#### Scenario: 首阴
- **WHEN** 主线龙头连续 ≥4 阳/涨停加速后首次收阴，缩量、跌幅 ≤5%、收盘在 MA5 上
- **THEN** 进入首阴观察

#### Scenario: 反包
- **WHEN** 首阴次日放量阳包阴，收复阴线实体一半以上
- **THEN** 产生反包候选

#### Scenario: 调整二波
- **WHEN** 首阴后 3–5 日平台/MA10 企稳，出现临近前高的首板/2 板且情绪共振
- **THEN** 产生二波候选

#### Scenario: 绕异动
- **WHEN** `anomaly_headroom <= 0` 或触发停牌核查条件
- **THEN** 二波候选失效

### Requirement: 股市数据与盘中同步

系统 SHALL 以单进程调度常驻，分层落库盘中数据，并为候选/龙头池提供当日 3 分钟 K。

#### Scenario: 调度常驻
- **WHEN** 后端以 `serve --scheduler` 启动
- **THEN** 盘中每 3 分钟抓取，收盘 15:10 同步日线/特征/指数，失败写 `sync_state`

#### Scenario: 行情源降级
- **WHEN** 新浪快照失败或整轮超过 60 秒
- **THEN** 切换到腾讯/东财备用源，不阻塞下一轮

#### Scenario: 分层存储
- **WHEN** 盘中 tick
- **THEN** 池内股票存全字段，全市场存轻量字段；4 个全量时点保留全市场全字段

#### Scenario: 3 分钟 K
- **WHEN** 前端请求池内股票当日 K
- **THEN** 返回 tick 聚合的 3 分钟 OHLC

#### Scenario: 历史置信度
- **WHEN** 日期在 2023-01 ~ 2025-10
- **THEN** 首封/原因标记 `low`，页面显示“代理数据”，策略只在 2025-11 后使用正式角色与补涨信号

### Requirement: 驾驶舱与股票库

系统 SHALL 以“大盘状态 / 赚钱效应 / 主线梯队与核心强度 / 龙头关系链 / 叠加 K”重构驾驶舱。

#### Scenario: 面板合并
- **WHEN** 打开驾驶舱
- **THEN** 只保留 v2 主线阶段，旧六阶段面板不再单独展示

#### Scenario: 个股强于板块
- **WHEN** 打开某题材的核心股
- **THEN** 显示“个股/板块比值线”和“强于板块/弱于板块”徽标

#### Scenario: 叠加基线
- **WHEN** 默认打开叠加 K
- **THEN** 以题材启动日为基准，支持切换到窗口起点/龙头首板日

#### Scenario: 关系链
- **WHEN** 当日有主线
- **THEN** 只展示主线内总龙→板块龙→补涨龙→跟风/卡位/伴生

#### Scenario: 股票库左栏
- **WHEN** 打开股票库
- **THEN** 左栏按阶段分组，组头显示阶段/家数/最高板/20cm/周期天数，组内展示当日涨停与最近 3 日连板路径及角色

## MODIFIED Requirements

### Requirement: 回测口径

回测 SHALL 使用 v3 唯一主因、三阶段主线、周期角色与补涨/高低切/二波规则，仍以 T 日收盘信号、T+1 开盘价成交并计滑点。

#### Scenario: 确认日追前排
- **WHEN** 题材处于启动/确认日
- **THEN** 允许前排/先锋候选，不再只接受 -2.5%~+3% 回踩

#### Scenario: 共振闸门
- **WHEN** 启动/确认日
- **THEN** 豁免指数 0.8% 限制，题材家数改用横截面分位

#### Scenario: 指标口径
- **WHEN** 输出回测报告
- **THEN** 主线命中率按“核心票（core，前排/先锋/真中军）落在真主线”统计，并输出高/低置信度分段

## REMOVED Requirements

### Requirement: 旧六阶段板块周期面板

**Reason**: 与新 v2 主线阶段重复，同一板块会出现两个阶段。
**Migration**: 阶段并入主线表；旧接口保留只读，不再在驾驶舱展示。

### Requirement: 事件题材参与主线排名

**Reason**: 业绩预增/并购重组跨行业吞并真实题材，导致主线失真。
**Migration**: 事件标签保留为 L3 加分；历史回测按新口径重算。

### Requirement: 按日重算角色

**Reason**: 先锋/前排/中军每日换人，无法形成周期定位。
**Migration**: 角色表新增 `cycle_id` 与切换事件，按周期重建；旧行保留只读。
