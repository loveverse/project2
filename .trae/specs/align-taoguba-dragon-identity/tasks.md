# Tasks

## Task 1: 定位数据底座与多标签定位引擎

- [x] SubTask 1.1: 新增表 `stock_identity_daily`
  - 字段：`date/theme_id/code/name/identities/primary_identity/is_early/is_cross/is_anomaly_ok/leader_state/confidence/evidence_json`
  - `identities` 存 JSON 数组；主键 `(date, theme_id, code)`；`schema.sql` 幂等建表，旧库自动补列
- [x] SubTask 1.2: 定位判定
  - 新增 `src/qd/features/stock_identity.py`
  - 实现 11 类定位的判定与排除项：先于（含 lead_days 分级）、总龙、穿越龙、板块龙、卡位（含 D+1 晋级确认）、情绪先锋、前排、中军、补涨、跟风、伴生
  - 多标签并存，`primary_identity` 按 spec 优先级取最高
  - 输入复用 `theme_role_daily`、`theme_strength_daily`、`theme_mainline_daily`、`stock_daily_features`，不引入未来数据
- [x] SubTask 1.3: 接入重建链
  - 新增 CLI `refresh-stock-identity`（start/end/warmup_days）
  - 加入 `scheduler._theme_v2_chain`，排在 `theme_roles` 之后，单步失败不阻断
- [x] SubTask 1.4: 测试
  - 多标签并存、先于成立/失败、卡位成立/失败、穿越龙、伴生与跟风区分、唯一排序、幂等重算、无未来数据

## Task 2: 总龙四要素与状态机

- [x] SubTask 2.1: 四要素打分
  - 在 `theme_roles.py` 新增 `score_dragon`：板高 25 + 强于板块 25 + 带动 20 + 抗跌 15 + 承接 15
  - 承接分：日线代理 10 分 + 分钟增强 5 分；无分钟数据按日线比例折算并标 `confidence=low`
- [x] SubTask 2.2: 加成
  - 持续性 `≥5` +3、`≥8` +6（终结题材不加）；主线 +3、确认 +2
- [x] SubTask 2.3: 状态机
  - 候选 / 确认 / 公认总龙 / 降级 / 结束；写入 `leader_state` 与 `role_event`
  - 断板 T+1、T+2 未涨停且未站回 MA5 → 降级
- [x] SubTask 2.4: 回归案例
  - 只强不带不当总龙、分歧日抗跌满分、连续 3 日确认为公认总龙、断板降级
- [x] SubTask 2.5: 测试
  - 四要素边界、加成叠加、降级、幂等

## Task 3: 题材终结判定与禁买

- [x] SubTask 3.1: 终结表
  - 新增 `theme_end_daily(date/theme_id/theme_name/end_date/end_reason/leader_code/exit_only_until/evidence_json)`
- [x] SubTask 3.2: 三项严格 AND
  - 条件一：原总龙/板块龙 3 日内 2 次跌停
  - 条件二：至少一次跌停封单/流通 ≥0.5%，或全天未撬板且缩量 ≥30%
  - 条件三：确认日题材涨停 ≤1 且无新首板
  - 三项全中才 `ended=1`；否则 `分歧延续`，次日重评
- [x] SubTask 3.3: 终结后禁买
  - `exit_only_until = end_date + 10 个交易日`
  - 策略层统一过滤该题材二波/补涨/高低切/1进2 候选
  - 反抽（涨停或 ≥5%）输出“反抽即离场”
- [x] SubTask 3.4: 测试
  - 标准终结、单次跌停、有撬板、有新首板、终结后候选为空、第 11 日恢复

## Task 4: 选强五镜头与新增策略

- [x] SubTask 4.1: 镜头字段
  - `Candidate` 增加 `setup/take_profit_mode/position_hint/identity_labels`，透传到 `/api/plan`
- [x] SubTask 4.2: 启动最强 / 先于
  - `mainline_swing`、`front_row` 按 spec 打标并落实排除项（一字、封单弱、尾盘首封）
- [x] SubTask 4.3: 低位 1 进 2
  - 新增 `src/qd/strategies/first_board_to_second.py`
  - 条件：首板、非一字、非 ST、非北交所、流值 ≤100 亿（20cm ≤150 亿）、首封 ≤10:30、封单/流通 ≥0.5%、炸板 ≤1
  - 次日买点过滤：高开 2%–7%，一字/低开 ≤-2% 放弃；止损首板日最低价
- [x] SubTask 4.4: 绕异动二波
  - 新增 `src/qd/strategies/anomaly_second_wave.py`
  - 条件：5/6/7 板后调整 2–6 日、不破 MA10、回撤 ≤25%、缩量 ≤60%、`headroom ≥10pp`、二波首板/2 板、量能 1.3 倍、承接分 ≥60
  - 止损平台低点；`take_profit_mode=trailing`
- [x] SubTask 4.5: 波段二波与补涨适配
  - `second_wave` 复用镜头/承接分；`catch_up`、`high_low_switch` 过滤终结题材
- [x] SubTask 4.6: 主线加成
  - 主线/确认题材候选 +8 分、仓位上限 +1 成；非主线五类镜头均可但仓位 ≤1 成
- [x] SubTask 4.7: 测试
  - 每个镜头“应出/不应出”两类用例；异动空间 0 不出；次日竞价过滤生效

## Task 5: 离场规则重写

- [x] SubTask 5.1: 分阶段减仓
  - `ExitDecision` 增加 `stage`，支持多次分批（去掉 TP1 一次性限制）
  - 爆天量：成交额 ≥ 5 日均额 ×2.5 且（换手 ≥20% 或成交额创 20 日新高）→ 卖 50%，止损上移至爆量日最低价
  - 次日断板：已爆量持仓次日未涨停 → 再卖剩余 50%；未爆量断板破 MA5 → 卖 50%
- [x] SubTask 5.2: 强势不止盈
  - `take_profit_mode=trailing` 时跳过 `target_price`
  - `headroom <10pp` 只减不加；`<=0` 清仓
  - 破 MA10 且 2 日未修复 → 清仓
  - 跌停且封单/流通 ≥0.5% → 次日竞价清仓
- [x] SubTask 5.3: 回测引擎接入
  - `backtest/engine.py` 透传爆量/断板/MA10/headroom 字段
  - 明细记录每次减仓的 stage、价格、比例、剩余仓位
- [x] SubTask 5.4: 测试
  - 爆量减半、断板再减半、强势不触目标、异动受限清仓、破 MA10 清仓、跌停清仓

## Task 6: 后端接口与前端展示

- [x] SubTask 6.1: 接口
  - `/api/research/mainline`：`mainlines` 增加 `ended/end_date/end_reason/persistence`；`core[]` 增加 `identities/primary_identity/is_early/is_cross/leader_state`
  - `/api/research/theme-groups`：`stocks[]` 增加同上字段
  - `/api/plan`：候选增加 `setup/identities/primary_identity/dragon_state/exit_hint/take_profit_mode`
- [x] SubTask 6.2: 股票库
  - `Stocks.vue` 多定位徽标、先于/穿越/绕异动标记、总龙状态
  - 组头显示持续天数与“持续性强/长周期”标签，按持续天数排序
- [x] SubTask 6.3: 驾驶舱
  - `Cockpit.vue` 主线表终结标识、已终结分区、持续天数排序
- [x] SubTask 6.4: 个股详情
  - 总龙四要素分项、异动剩余空间、离场提示
- [x] SubTask 6.5: 测试与构建
  - `npm run build` 通过，浏览器无 console 错误

## Task 7: 回测接入与验收

- [x] SubTask 7.1: as-of 数据
  - `backtest/data.py` 读取 `stock_identity_daily`、`theme_end_daily`，禁止未来信息
- [x] SubTask 7.2: 分层指标
  - 按 `setup` 分组统计收益/胜率/回撤/交易数
  - 总龙次日溢价 vs 同题材中位数
- [x] SubTask 7.3: 运行最近一年回测
- [x] SubTask 7.4: 验收
  - 终结后 10 日该题材买入交易数 = 0
  - 总龙次日溢价高于同题材涨停股中位数
  - 五个镜头均输出分层；本窗口无合格成交的镜头（先于、绕异动二波）记录候选供给原因
  - 最大回撤 0.70%，相对 v2 基线 1.05% 未劣化（门槛 ≤1.35%）
  - 不达标只调参数，不改数据口径

## Task 8: 全量验证

- [x] SubTask 8.1: 后端 `pytest -q` 全绿
- [x] SubTask 8.2: 前端 `npm run build` 通过
- [x] SubTask 8.3: 浏览器验证股票库、驾驶舱、个股详情、计划页
- [x] SubTask 8.4: 数据重算与验收记录归档

# Task Dependencies

- Task 2 depends on Task 1
- Task 3 depends on Task 2（需要总龙身份确定“龙头两次跌停”）
- Task 4 depends on Task 1、Task 3
- Task 5 可与 Task 4 并行（依赖镜头字段）
- Task 6 depends on Task 1、Task 2、Task 3、Task 4
- Task 7 depends on Task 4、Task 5
- Task 8 depends on 全部任务
