# Tasks

## Task 1: 监管状态引擎与新表

- [x] SubTask 1.1: 更新异动规则配置
  - `config/anomaly_rules.yaml`：主板同向异动 4 次、创业板/科创板 3 次；ST 3 日偏离 12%；补充 `monitor_days: 10`、`suspend_days_max: 5`、`abn_window: 3`、`severe_dev10_neg: -50`、`severe_dev30_neg: -70`
  - 保持“可配置近似口径”注释，不宣称与交易所完全一致
- [x] SubTask 1.2: 新增 `src/qd/features/regulation.py`
  - 按板块计算 dev3/dev10/dev30 与同向异动事件（同一轮 3 日窗口只计一次）
  - 输出 `reg_state / is_severe / is_suspended / is_black_room / trade_forbidden / monitor_start / monitor_until / black_room_start / black_room_until / anchor_health`
  - 严重异常后 10 个交易日重点监控；期满或复牌次日起重置；缺失行情 + 近 2 日严重异常判 `停牌核查`
  - `is_black_room` = 停牌核查/重点监控；`trade_forbidden` = 严重异常/停牌核查/重点监控
- [x] SubTask 1.3: 建表与接入链路
  - `schema.sql` 新增 `stock_regulation_daily`（主键 `date, code`）
  - `db.py` 的 `_COLUMN_MIGRATIONS` 为 `stock_identity_daily` / `theme_dragon_daily` / `theme_strength_daily` 补周期与监管字段
  - 新增 CLI `refresh-stock-regulation`（start/end/warmup_days）
  - `scheduler._theme_v2_chain` 在 `theme_v2` 后、`mainline/theme_roles` 前插入 `regulation`，单步失败不阻断
- [x] SubTask 1.4: 测试
  - 主板 4 次 / 创业板 3 次同向异动
  - 10 日 +100%、30 日 +200% 与负向 -50%/-70%
  - 重点监控 10 个交易日、第 11 日解除、复牌次日重置
  - 停牌核查缺失行情识别、幂等重算

## Task 2: 周期与出现时间统计

- [x] SubTask 2.1: 周期统计
  - 新增纯函数 `compute_cycle_stats`：按 `cycle_start_date` 统计 `cycle_peak_boards / cycle_zt_count / cycle_dt_count / cycle_dt_pre_reg / cycle_first_zt_date / cycle_start_date / cycle_max_drawdown / is_arbitrage`
  - `cycle_dt_pre_reg` 只统计首次严重异常/停牌核查前的跌停；监管后跌停计入 `cycle_dt_count`，不计入套利判定
  - 回读足够长的历史（覆盖当前最长周期，默认 ≥120 个交易日）避免周期截断
- [x] SubTask 2.2: 出现时间字段
  - `theme_launch_date` = `cycle_start_date`
  - `appear_date` = 该股在本周期内首次涨停日
  - `appear_lag` = 交易日差
  - 启动窗口默认 3 个交易日（`appear_lag <= 2`）
  - `leader_divergence_date` = 原龙头启动后首次断板/炸板/跌停/进监管日
  - `appear_phase`：启动期 / 分歧期（龙头分歧日起 3 个交易日内）/ 延续期 / 退潮期
  - `is_launch_leader`、`height_exceeds_incumbent`、`is_supplement`
- [x] SubTask 2.3: 写入与展示字段
  - `stock_identity_daily` / `theme_dragon_daily` / `theme_strength_daily` 补齐 `appear_date/appear_lag/appear_phase/is_supplement/cycle_*`
  - `leader_mode`（双龙头/单龙头/无龙头）写入 `theme_strength_daily` 证据
- [x] SubTask 2.4: 测试
  - 机器人案例：大业 lag 0、福莱 lag 1、闽发 lag 11
  - 闽发 `appear_phase=延续期`、`is_supplement=1`、`height_exceeds_incumbent=0`
  - 合成案例：延续期股票 7 板 > 原龙头 6 板 → `height_exceeds_incumbent=1`
  - 周期截断、幂等重算、无未来数据

## Task 3: 题材龙头结构与情绪龙/趋势龙/补涨龙

- [x] SubTask 3.1: 题材龙头结构
  - 启动窗口内识别 `题材龙` 与 `趋势龙`
  - 二者同时成立 → `leader_mode=双龙头`；只有其一 → `单龙头`；都不成立 → `无龙头`
  - 启动窗口后不新增趋势龙；趋势票只能标记中军/趋势补涨
- [x] SubTask 3.2: 题材龙/情绪龙
  - 题材龙：启动期高度最高/启动最早、带动性最强、分歧最抗跌
  - 情绪龙：题材龙的小中盘、游资连板子类型；条件按 spec（峰值≥3、市值≤150亿、换手≥8%、首封早、监管前跌停≤1）
- [x] SubTask 3.3: 趋势龙
  - 启动窗口内，大市值/大成交额/均线多头/回撤≤18%/5日均额≥3亿/流通≥80亿/5日均换手 3%–20%
  - 5 日涨幅≥25% 且出现连板 → `trend_accelerating=1` 风险提示
- [x] SubTask 3.4: 补涨/补涨龙
  - `appear_phase` 为分歧期/延续期且 `height_exceeds_incumbent=0` → 补涨
  - 同题材补涨中高度最高者 → 补涨龙
  - 补涨/补涨龙不得成为总龙/板块龙/题材龙/情绪龙/趋势龙
  - 高度严格超过原龙头且当日封板 → 卡位/新龙头候选；次日断板回退补涨
- [x] SubTask 3.5: 互斥与测试
  - 情绪龙与趋势龙互斥；强题材可同时存在
  - 机器人：大业=题材龙/情绪龙，福莱=趋势龙，`leader_mode=双龙头`
  - 闽发=补涨龙，不是题材龙/趋势龙/情绪龙
  - 单龙头题材不得为了凑数新增趋势龙
  - 高波动套利票不得获得任何龙头标签

## Task 4: 总龙与板块龙重写

- [x] SubTask 4.1: 总龙候选
  - 未终结题材、`zt_count>=3` 或主线/轮动、非 `is_arbitrage`
  - 必须是启动期龙头，或延续期/分歧期但 `height_exceeds_incumbent=1` 且当日封板确认
  - 补涨票不得进入总龙候选
- [x] SubTask 4.2: 总龙排序与唯一性
  - 排序：`cycle_peak_boards` → `cycle_zt_count` → `cycle_dt_pre_reg` 升序 → `appear_date` → `cycle_start_date` → 成交额
  - 每个交易日仅一个总龙；断板/炸板/非涨停保持身份
  - 挑战者需连续 2 日超过原峰值且封板，或原周期结束才接替
  - 总龙可为监管股，写 `reg_state/is_black_room/trade_forbidden`，展示“总龙·监管锚定”
  - 五维评分保留为质量分/同高度排序，不得覆盖周期高度与出现时间
  - 周期峰值股票为非涨停日时，也要写入 `theme_dragon_daily` 总龙行
- [x] SubTask 4.3: 板块龙
  - 每个未终结题材 `zt_count>=2` 或主线产生一个板块龙
  - 板块龙必须是启动期龙头或高度严格超过原龙头的挑战者
  - 弱题材（仅 1 家涨停）不产生板块龙；补涨票不得成为板块龙
- [x] SubTask 4.4: 角色与定位同步
  - 原总龙监管后 `role="锚定/监管"`，不再降级为“情绪先锋”
  - `stock_identity` 写入周期、出现时间、监管、`is_arbitrage`
  - 优先级：总龙 > 题材龙/板块龙 > 情绪龙 > 趋势龙 > 补涨龙 > 穿越龙 > 先于 > 卡位 > 情绪先锋 > 前排 > 中军 > 补涨 > 跟风 > 伴生 > 绕异动
- [x] SubTask 4.5: 测试
  - 2026-11-06 唯一总龙 = 603278 大业股份（机器人 6 板锚定，监管）
  - 002578 为机器人补涨龙，不是总龙
  - 大业 10-26 至 11-06 保持总龙 + 监管
  - 延续期 5 板不接替；7 板且封板可接替，次日断板回退
  - 5 涨停 3 跌停的套利票不得晋升
  - 弱题材不产生板块龙

## Task 5: 监管锚定与交易约束

- [x] SubTask 5.1: 锚定健康度
  - 按监管龙头监管后跌停次数、是否封死、是否跌破周期平台、题材涨停/新首板数计算 `anchor_health`（健康/监管观察/强负反馈）
  - 2-3 个跌停 + 板块仍有 ≥2 家涨停或新首板 → `监管观察`，不终结
  - 连续 ≥3 跌停或封死无撬板 + 题材涨停 ≤1 且无新首板 → `强负反馈`
- [x] SubTask 5.2: 策略过滤
  - `strategies/base.py` 统一暴露 `is_trade_forbidden(code, theme)`；所有策略候选过滤 `trade_forbidden=1`
  - 持仓中的监管股只输出卖出/减仓，不输出加仓/买入
- [x] SubTask 5.3: 计划与终结
  - `/api/plan` 对监管股只输出锚定提示、不输出买入信号
  - `theme_end` 保持三项严格 AND；仅在 `anchor_health=强负反馈` 且三项满足时写入终结
  - 监管观察期允许低位 1进2/补涨，仓位 ≤1 成，不追高
- [x] SubTask 5.4: 测试
  - 监管股在所有策略中买入候选数为 0
  - 重点监控 2 次跌停 + 板块有助攻 → 不终结、`监管观察`
  - 连续 3 跌停 + 无助攻 → 强负反馈/终结
  - 原有三项 AND 用例保持通过

## Task 6: 短线知识库

- [x] SubTask 6.1: 知识库配置
  - 新增 `config/short_term_playbook.yaml`，包含 `version/updated_at` 与 `leader_types/emotion_cycle/nodes/ladder/board_types/entry_patterns/exit_patterns/position_rules/regulation/anti_patterns`
  - 每条规则含 `id/name/definition/identification/operation/applies_to/tags`（按类型裁剪）
  - `applies_to` 只允许 `code` / `manual`；`code` 规则必须有实现或测试引用
- [x] SubTask 6.2: 加载与校验
  - 新增 `src/qd/features/playbook.py`：加载 YAML、校验必需分区、规则 ID 唯一、未知 `applies_to` 报错
  - 提供 `leader_rules()/position_caps()/regulation_rules()/all_sections()` 等只读访问
  - 代码中的龙头阈值、监管阈值、仓位上限优先从知识库读取，减少硬编码
- [x] SubTask 6.3: 接口与页面
  - 新增 `GET /api/research/playbook` 返回版本号与全部分区
  - 新增 `web/src/views/knowledge/index.vue`，按分区浏览、关键词过滤
  - `router.ts` 增加 `/knowledge` 路由，使用小写目录 + `index.vue`
- [x] SubTask 6.4: 测试
  - 配置缺失分区/重复 ID/未知 `applies_to` 时加载失败
  - API 返回 200 与全部必需分区
  - 前端构建通过，知识页可搜索“总龙/补涨/重点监控/分歧低吸”

## Task 7: 接口与前端

- [x] SubTask 7.1: 研究接口
  - `/api/research/theme-groups`：`stocks[]` 增加 `reg_state/is_black_room/black_room_until/trade_forbidden/cycle_peak_boards/cycle_zt_count/cycle_dt_pre_reg/is_arbitrage/appear_date/appear_phase/is_supplement/anchor_health`；`groups[]` 增加 `leader_mode/cycle_leader_code/cycle_leader_name/cycle_leader_peak_boards/leader_reg_state/anchor_health`
  - `/api/research/mainline`：`core[]` 增加同组字段
- [x] SubTask 7.2: 个股详情
  - `/api/stocks/{code}/profile` 增加 `regulation` 与 `cycle` 对象
- [x] SubTask 7.3: 股票库侧栏
  - `themeRoles.ts` 增加题材龙/情绪龙/趋势龙/补涨龙/监管/重点监控/高波动套利标签与样式
  - `types.ts`、`ThemeSidebar.vue` 展示“总龙·锚定”、监管徽标、出现阶段、锚定提示 tooltip
  - `Stocks.vue` 多定位徽标补齐
- [x] SubTask 7.4: 驾驶舱与个股详情
  - 题材组头展示 `leader_mode` 与 `anchor_health`；强负反馈题材置灰/提示只卖不买
  - 个股详情展示监管状态、剩余监控天数、周期高度、出现阶段与跌停统计
  - 保持 scoped 样式与 Less 完整类名规范
- [x] SubTask 7.5: 构建与浏览器验证
  - `npm run build` 通过；浏览器验证分组、股票库、驾驶舱、个股详情、知识页无 console 错误

## Task 8: 回测、数据重算与全量验证

- [x] SubTask 8.1: as-of 数据
  - `backtest/data.py` 读取 `stock_regulation_daily` 与 `stock_identity_daily` 周期/出现时间/监管字段，禁止未来数据
- [x] SubTask 8.2: 交易约束
  - `backtest/engine.py` 过滤 `trade_forbidden=1`；统计并断言监管期买入交易数 = 0
- [x] SubTask 8.3: 分层指标
  - 按 总龙/板块龙/题材龙/情绪龙/趋势龙/补涨龙/高波动套利 分层统计收益、胜率、回撤、交易数
  - 总龙锚定次日溢价 vs 同题材涨停股中位数
- [x] SubTask 8.4: 数据重算
  - 重跑最近一年 `limit_reason → theme_v2 → regulation → mainline → theme_roles → dual_axis → leader_lifecycle → stock_identity → catchup → theme_end`
  - 回归检查 2026-11-06 大业/福莱/闽发案例
- [x] SubTask 8.5: 验收
  - 监管期买入 = 0；最大回撤 ≤1.35%，相对 v2 基线不劣化
  - 分层结果与候选供给原因写入验收记录
- [x] SubTask 8.6: 全量验证
  - 后端 `pytest -q` 全绿（含增量与全量）
  - 前端 `npm run build` 通过
  - 浏览器验证股票库、驾驶舱、个股详情、计划页、知识页
  - 确认 spec/checklist 全部勾选

# Task Dependencies

- Task 2 depends on Task 1（监管字段用于 `cycle_dt_pre_reg` 与套利判定）
- Task 3 depends on Task 2（需要出现时间、周期统计、龙头分歧）
- Task 4 depends on Task 2、Task 3（总龙/板块龙依赖题材结构与出现时间）
- Task 5 depends on Task 1、Task 4
- Task 6 可与 Task 1–Task 5 并行（知识库配置/加载/页面独立）
- Task 7 depends on Task 1–Task 6
- Task 8 depends on Task 3、Task 4、Task 5、Task 7

## 补充修正（2026-11-06 晚）

- [x] 修正监管口径：watch 只作“接近异动”预警，不再设置 `is_black_room`/`trade_forbidden`/`reg_state=重点监控`
- [x] 新增 `config/regulation_events.yaml` 实际严重事件表：603278 大业股份 2026-10-26~11-06 人工确认重点监控
- [x] 新增 `next_zt_severe/next_zt_reason` 次日涨停严重异动预计算，并落库到 `stock_regulation_daily` / `stock_identity_daily`
- [x] `/api/research/theme-groups`、`/api/research/mainline`、`/api/stocks/{code}/profile` 返回次日异动提醒字段
- [x] 主线分组与个股状态栏展示“次日涨停触异动”徽标及原因
- [x] 重算一年数据并回归：`trade_forbidden` 与监管表 mismatch=0，watch 禁交易 0 行
- [x] 回测回归：`max_drawdown=0.70%`、`regulated_buy_count=0`、`dragon_premium=+1.4633%`
- [x] 浏览器复验：福莱不再标黑屋，大业保留锚定，688585 显示次日涨停触异动提醒
- [x] ThemeSidebar 标签布局修复：首行代码/名称/板数/涨停，第二行角色与状态标签自动换行；侧栏 `overflow-x: hidden`，无横向滚动条；大业去重“监管、仅锚定”
- [x] 严重异动按方向拆分：上涨严重才标监管/禁买，下跌严重只记 `is_severe_down`，002388 新亚制程不再误标
- [x] 界面移除“小黑屋”文案，统一为“监管/重点监控”；隐藏 `appear_phase=未出现`
- [x] 一年重算与回测回归：下跌严重行 701 行且黑屋/禁买/监控期均为 0；回测 `max_drawdown=0.70%`、`regulated_buy_count=0`、`dragon_premium=+1.4633%`
- [x] 分时图同花顺样式：左侧价格点位、右侧涨跌幅轴（含 0.00%）、昨收虚线 0 轴、tooltip 涨跌幅；修正 null/0 导致的 0 轴起点问题
