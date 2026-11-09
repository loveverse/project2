# Checklist

## 监管识别

- [x] `stock_regulation_daily` 已建表并落库，主键 `(date, code)`，字段包含 reg_state/is_black_room/trade_forbidden/monitor_until/black_room_until/anchor_health
- [x] 主板同向异动 10 个交易日内 4 次才判严重异常；创业板/科创板 3 次即判严重异常
- [x] 10 日累计偏离 +100%/-50%、30 日 +200%/-70% 可判严重异常
- [x] 同向异动按独立事件计数，同一轮 3 日窗口只计一次，不因重叠窗口重复计数
- [x] 严重异常后进入 10 个交易日重点监控，`is_black_room=1`
- [x] 监控期满或复牌次日起重置；第 11 个交易日 reg_state 为解除/正常
- [x] 触发严重异常后无行情且市场正常交易时，缺失日可识别为停牌核查
- [x] `trade_forbidden` 覆盖严重异常/停牌核查/重点监控三种状态
- [x] 监管状态重算幂等，重复运行不产生重复行

## 周期与出现时间

- [x] `theme_launch_date/appear_date/appear_lag/appear_phase/leader_divergence_date` 已计算并落库
- [x] 启动窗口默认 3 个交易日；`appear_lag <= 2` 为启动期
- [x] 龙头分歧日可识别断板/炸板/跌停/进监管
- [x] 分歧期为龙头分歧日起 3 个交易日内；之后为延续期；题材终结/退潮为退潮期
- [x] `is_launch_leader / is_supplement / height_exceeds_incumbent` 输出正确
- [x] 机器人案例：大业 lag 0、福莱 lag 1、闽发 lag 11
- [x] 闽发 `appear_phase=延续期`、`is_supplement=1`、`height_exceeds_incumbent=0`
- [x] 合成案例：延续期股票 7 板 > 原龙头 6 板 → `height_exceeds_incumbent=1`
- [x] 周期统计回读足够长历史，不复用截断周期；重算幂等且无未来数据

## 题材龙头结构

- [x] 启动期可识别 `题材龙` 与 `趋势龙`
- [x] 二者同时成立输出 `leader_mode=双龙头`；只有其一输出 `单龙头`；都不成立输出 `无龙头`
- [x] 启动窗口后不新增趋势龙；趋势票只能标记中军/趋势补涨
- [x] 机器人 `leader_mode=双龙头`：大业=题材龙/情绪龙，福莱=趋势龙
- [x] 合成单龙头题材不得为了凑数新增趋势龙

## 总龙与板块龙

- [x] 总龙每个交易日唯一，不允许同一日多只总龙
- [x] 总龙必须是启动期龙头，或延续期/分歧期但高度严格超过原龙头且当日封板确认
- [x] 补涨票不得进入总龙候选
- [x] 总龙排序以周期峰值连板为第一条件，五维分数不得覆盖周期高度与出现时间
- [x] 总龙在断板/炸板/非涨停日保持身份，不因当日未涨停被摘帽
- [x] 原总龙进入监管后仍保留总龙身份，并带 `reg_state/is_black_room/trade_forbidden` 标记
- [x] 挑战者需连续 2 日超过原峰值且封板，或原周期结束才接替；冲高断板不接替
- [x] 周期峰值最高的股票为非涨停日时，`theme_dragon_daily` 仍写入总龙行
- [x] 板块龙按题材内启动期龙头选取；补涨票不得成为板块龙
- [x] 仅 1 家涨停的弱题材不产生板块龙
- [x] 周期内监管前 2 次以上跌停且跌停/板数 ≥34% 的股票 `is_arbitrage=1`，不得晋升总龙/板块龙/题材龙/情绪龙/趋势龙
- [x] 原总龙监管后的跌停不计入 `cycle_dt_pre_reg`，不追溯摘帽
- [x] 2026-11-06 唯一总龙为 603278 大业股份（机器人 6 板锚定、监管）
- [x] 2026-11-06 002578 闽发铝业为机器人补涨龙，不是总龙
- [x] 大业股份 2026-10-26 至 11-06 保持总龙标签，不再只剩“情绪先锋”
- [x] `theme_role_daily.role` 对监管原总龙输出“锚定/监管”，不再降级为情绪先锋

## 情绪龙 / 趋势龙 / 补涨龙

- [x] 新增题材龙、情绪龙、趋势龙、补涨龙、补涨定位，主定位优先级按 spec 更新
- [x] 情绪龙要求启动期、峰值≥3、市值≤150 亿、换手≥8%、启动早/首封早、监管前跌停≤1
- [x] 趋势龙要求启动期、均线多头、回撤≤18%、5 日均额≥3 亿、流通≥80 亿、5 日均换手 3%–20%
- [x] 同一股票不会同时标记情绪龙与趋势龙；冲突时峰值≥3 优先情绪龙
- [x] 强题材下情绪龙与趋势龙可同时存在，且趋势龙可保留中军标签
- [x] 补涨定义为分歧期/延续期且高度未超过原龙头；同题材补涨最高者标记补涨龙
- [x] 补涨/补涨龙不会获得总龙/板块龙/题材龙/情绪龙/趋势龙标签
- [x] 高度严格超过原龙头且当日封板 → 可进入卡位/新龙头候选；次日断板回退补涨
- [x] 高波动套利票不会获得任何龙头标签
- [x] 趋势加速（5 日涨幅≥25% 且出现连板）输出赶顶风险提示

## 监管锚定与交易

- [x] 监管股不进入启动最强/先于/绕异动二波/低位1进2/波段二波/补涨/高低切任何买入候选
- [x] `/api/plan` 对监管股只输出锚定提示，不输出买入信号
- [x] 持仓中的监管股只允许卖出/减仓，不输出加仓/买入
- [x] 监管龙头 2-3 个跌停且板块仍有 ≥2 家涨停/新首板时 `anchor_health=监管观察`，不终结
- [x] 监管龙头连续 ≥3 跌停或封死无撬板，且题材涨停≤1、无新首板时 `anchor_health=强负反馈`
- [x] `theme_end` 仍保持“两次跌停 + 分时无承接 + 无小弟助攻”三项严格 AND
- [x] 监管观察期只影响仓位（≤1 成）与候选，不单独触发题材终结

## 短线知识库

- [x] `config/short_term_playbook.yaml` 已创建，包含 leader_types/emotion_cycle/nodes/ladder/board_types/entry_patterns/exit_patterns/position_rules/regulation/anti_patterns
- [x] 知识库规则 ID 唯一，`applies_to` 只允许 code/manual
- [x] `features/playbook.py` 可加载、校验并提供只读访问
- [x] 缺失必需分区、重复规则 ID、未知 `applies_to` 时加载失败
- [x] 龙头/监管/仓位关键阈值优先从知识库读取，减少重复硬编码
- [x] `GET /api/research/playbook` 返回版本号与全部必需分区
- [x] 前端 `/knowledge` 页面可分区浏览并搜索“总龙/补涨/重点监控/分歧低吸”
- [x] 知识页路由使用小写目录 + `index.vue`，样式 scoped

## 接口与前端

- [x] `/api/research/theme-groups` 返回监管、周期高度、出现时间、锚定健康度、leader_mode、补涨等字段
- [x] `/api/research/mainline` 的 `core[]` 返回同组字段
- [x] `/api/stocks/{code}/profile` 返回 regulation 与 cycle 对象
- [x] 主线分组展示“总龙·锚定 + 监管/重点监控”，并提供只锚定不交易提示
- [x] 股票库展示题材龙/情绪龙/趋势龙/补涨龙/监管/重点监控/高波动套利徽标
- [x] 驾驶舱题材组头展示 leader_mode 与 anchor_health，强负反馈题材有只卖不买提示
- [x] 个股详情展示监管状态、剩余监控天数、周期高度、出现阶段与跌停统计
- [x] 前端样式仍使用 scoped，Less 未使用 `&-`/`&__` 简写

## 回测与验收

- [x] 回测 as-of 读取监管、出现时间与周期字段，无未来数据泄漏
- [x] 最近一年回测中 `trade_forbidden=1` 的买入交易数为 0
- [x] 回测按 总龙/板块龙/题材龙/情绪龙/趋势龙/补涨龙/高波动套利 输出分层收益、胜率、回撤、交易数
- [x] 最近一年最大回撤 ≤1.35%，相对 v2 基线不劣化
- [x] 2026-11-06 回归：大业唯一总龙（监管锚定）、福莱趋势龙、闽发补涨龙
- [x] `pytest -q` 全绿
- [x] `npm run build` 通过
- [x] 浏览器验证股票库、驾驶舱、个股详情、计划页、知识页无 console 错误

## 补充修正（2026-11-06 晚）

- [x] watch（3 次同向 + 10 日偏离 ≥50%）只输出 `is_watch/reg_state=异常波动`，不设置 `is_black_room`/`trade_forbidden`/`reg_state=重点监控`
- [x] 605488 福莱新材 2026-11-06 不再显示“监管/重点监控”“仅锚定”，role=趋势龙
- [x] 603278 大业股份通过 `config/regulation_events.yaml` 保留 2026-10-26~11-06 人工严重事件，仍为总龙锚定/重点监控
- [x] `stock_regulation_daily` / `stock_identity_daily` 已落库 `next_zt_severe/next_zt_reason` 等次日异动预计算字段
- [x] `/api/research/theme-groups`、`/api/research/mainline`、`/api/stocks/{code}/profile` 返回次日异动提醒字段
- [x] 主线分组与个股状态栏可显示“次日涨停触异动”徽标及原因（688585 上纬新材已验证）
- [x] 一年重算一致性：`stock_identity_daily` / `theme_dragon_daily` 的 `trade_forbidden` 与监管表 mismatch=0；watch 记录中禁交易 0 行
- [x] 新口径回测：`max_drawdown=0.70%`、`regulated_buy_count=0`、`dragon_premium=+1.4633%`（191 天，命中率 60.21%）
- [x] 主线分组标签布局修复：首行代码/名称/板数/涨停，第二行角色/状态标签自动换行；侧栏 `scrollWidth=clientWidth`，51 行均无横向溢出，底部无横向滚动条；大业不再重复显示“监管/重点监控、仅锚定”
- [x] 严重异动按方向拆分：上涨严重才标监管/禁买；下跌严重只记 `is_severe_down`，不设黑屋/禁买/监控期
- [x] 002388 新亚制程 2026-11-06 不再显示“监管/仅锚定”，标签为前排、启动期
- [x] 界面不再出现“小黑屋”文案，统一为“监管/重点监控”；`appear_phase=未出现` 不再显示
- [x] 一年重算：下跌严重行 701 行，黑屋/禁买/监控期均为 0；`trade_forbidden` 与监管表 mismatch=0
- [x] 回测保持：`max_drawdown=0.70%`、`regulated_buy_count=0`、`dragon_premium=+1.4633%`
- [x] 分时图同花顺样式：左侧价格点位、右侧涨跌幅轴（含 0.00%）、昨收虚线 0 轴、tooltip 涨跌幅；价格轴不再从 0 起

## 验证记录（2026-11-06）

- 真实数据：603278 大业股份 = 唯一总龙（锚定/监管，周期 6 板，人工严重事件保留）；605488 福莱新材 = 趋势龙（不再标黑屋）；002578 闽发铝业 = 补涨龙（延续期，非总龙）。
- 机器人题材：`leader_mode=双龙头`、`cycle_leader_code=603278`、`cycle_leader_peak_boards=6`、`anchor_health=监管观察`。
- 监管链路：大业 10-26 人工确认严重异常，10-27~11-06 重点监控，`reg_source=manual`、`trade_forbidden=1`；监管后 3 次跌停计入 `cycle_dt_count`，不计入 `cycle_dt_pre_reg`。福莱 `reg_state=正常`、`is_black_room=0`、`trade_forbidden=0`。
- 次日异动：688585 上纬新材 `next_zt_severe=true`，原因“明日涨停形成第3次同向事件 >= 3”；机器人组三只股票当日均为 false。
- 回测 `bt_20261106_200400`：`max_drawdown=0.70%`（≤1.35%）、`regulated_buy_count=0`、`ended_theme_trades=0`、`dragon_premium=+1.4633%`。
- 后端 `pytest tests -q -p no:testmon` 全绿；前端 `npm run build` 通过。
- 浏览器：股票库主线分组（福莱无监管徽标、大业保留锚定、闽发补涨龙）PASS，688585 详情显示“次日涨停触异动”PASS，知识库分区与搜索 PASS，均无 console error。
- 布局：侧栏 `aside.scrollWidth=287=clientWidth`，`.theme-sidebar-body` `scrollWidth=272=clientWidth`；51 行个股中横向溢出 0 行；大业标签为“锚定/监管、总龙·锚定、题材龙、情绪龙、启动期”，无重复“监管、仅锚定”。
- 002388 新亚制程：2026-11-06 `reg_state=正常`、无监管/仅锚定，标签为“前排、启动期”；其下跌严重（dev10=-50.41）发生在 10-29~11-03，只记 `is_severe_down=1`、`severe_direction=down`、`reg_state=异常波动`，不进入监管。
- 界面文案：全页已无“小黑屋”“未出现”；统一使用“监管/重点监控”，只展示启动期/分歧期/延续期/退潮期。

