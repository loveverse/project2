# Tasks

## Task 1: 同花顺涨停原因数据源

- [x] SubTask 1.1: 新增 `src/qd/providers/ths_limit_pool.py`
  - 封装 `https://data.10jqka.com.cn/dataapi/limit_up/limit_up_pool`
  - 支持 `date/page/limit/filter` 参数，自动翻页，单页上限 200
  - 统一列名：`code/name/reason_type/first_limit_up_time/last_limit_up_time/seal_amount/open_count/boards_desc/limit_type/seal_success_rate/float_market_cap/turnover_rate`
  - 首封时间从 epoch 秒转换为东八区 `HH:MM:SS`
  - 复用 `qd.providers.base.retry`，失败不抛全局异常
- [x] SubTask 1.2: 新增 `src/qd/sync/reason_sync.py`
  - 写入新表 `stock_limit_reason`，主键 `(date, code)`
  - 字段含 `reason_raw/reason_tags/source/confidence/fetched_at`
  - 幂等覆盖，同日重复执行先删后写
- [x] SubTask 1.3: CLI 命令 `sync-limit-reason`
  - 支持 `--date/--start/--end/--force`
  - 输出成功日数、失败日数、缺失原因数
- [x] SubTask 1.4: 测试 `tests/test_ths_limit_pool.py`
  - 用注入的假响应覆盖正常、空结果、分页、字段缺失、时间转换
  - 不依赖真实网络

## Task 2: 历史原因规则回填与置信度

- [x] SubTask 2.1: 新增 `src/qd/features/reason_infer.py`
  - 对免费窗口外日期，用「当日涨停股共现簇 → 行业 → 概念快照」顺序推断主因
  - 概念标签只有在当日同概念出现 ≥2 只涨停股时才可作为主因证据
  - 输出 `source=inferred`、`confidence=low`，并记录推断依据
- [x] SubTask 2.2: 回填命令 `backfill-limit-reason`
  - 覆盖 2023-01-03 至同花顺免费窗口起点前一日
  - 分段执行、断点续跑、失败重试
- [x] SubTask 2.3: 数据质检
  - 输出每日「有原因 / 无原因 / 低置信度」占比
  - 低置信度占比超过阈值时打印告警，不阻断

## Task 3: 三层题材分类与清洗

- [x] SubTask 3.1: 新增 `config/theme_taxonomy.yaml`
  - L1 大方向、L2 炒作题材、L3 催化标签
  - 风格/指数/资金属性黑名单（`HS300_`、`融资融券`、`基金重仓`、`百元股`、`大盘股`、`深股通`、`MSCI中国`、`行业龙头`、`科技风格` 等）
  - 别名表（光模块 / 光通信模块 / CPO 等）
- [x] SubTask 3.2: 新增 `src/qd/features/theme_taxonomy.py`
  - 标签拆分（`+`、`、`、`/`）
  - 标签归一化、别名映射、黑名单过滤、层级判定
  - 输出 `theme_id/theme_name/level/specificity/is_style`
- [x] SubTask 3.3: 唯一主因选择
  - 按「当日同标签涨停数 → L2 优先 → 细分优先 → 稳定排序」选出唯一主因
  - 保证一只股票每日只进入一个 L2 题材
- [x] SubTask 3.4: 测试 `tests/test_theme_taxonomy.py`
  - 覆盖多标签拆分、风格标签剔除、别名合并、同股唯一归属、未识别标签入待审

## Task 4: v2 数据模型与迁移

- [x] SubTask 4.1: 扩展 `schema.sql` 与 `db.py`
  - `stock_limit_reason(date, code, reason_raw, reason_tags, primary_theme_id, source, confidence)`
  - `theme_strength_daily(date, theme_id, zt_count, ...)`，主键 `(date, theme_id)`
  - `theme_membership_daily(date, code, theme_id, membership_type, confirmed, role, confidence)`
  - `theme_role_daily(date, theme_id, code, role, rank, metrics_json)`
  - `theme_mainline_daily(date, theme_id, tier, score, percentile, one_day_flag, evidence_json)`
  - `leader_lifecycle_daily(date, code, theme_id, state, stage_days, money_score, sector_score, anomaly_headroom, evidence_json)`
- [x] SubTask 4.2: 迁移策略
  - 旧 `theme_daily`、`market_daily` 字段保持不变
  - 新表按日期分区写入，支持按年重算
- [x] SubTask 4.3: 测试 `tests/test_schema_v2.py`
  - 主键幂等、重复写入覆盖、空表读取

## Task 5: 逐日重建题材归属与强度 v2

- [x] SubTask 5.1: 新增 `src/qd/features/theme_rebuild.py`
  - 核心成员：当日同主因涨停股
  - 扩散成员：概念成分，标记 `confirmed=false`
  - 行业兜底：无主因时使用，标记 `industry`
  - 按日期逐日生成 `theme_membership_daily`
- [x] SubTask 5.2: 强度 v2
  - 唯一涨停家数、梯队、最高板、炸板、成交额、宽度、板块指数、RS
  - 写入 `theme_strength_daily`
- [x] SubTask 5.3: 接入特征流水线
  - `build-features` 支持 `--theme-v2`
  - 新增 `refresh-theme-v2` 命令，仅重算题材 v2，不重跑个股特征
- [x] SubTask 5.4: 测试 `tests/test_theme_rebuild.py`
  - 覆盖核心/扩散/兜底、无未来成分、跨日题材延续、未识别题材

## Task 6: 相对分位主线引擎

- [x] SubTask 6.1: 新增 `src/qd/features/mainline.py`
  - 综合分：持续性、高度、唯一家数分位、集中度、龙头强度、板块 RS、成交占比
  - 自身 60 日分位 + 当日横截面分位
  - 新题材样本不足时使用横截面 + 绝对下限，置信度降低
- [x] SubTask 6.2: 状态判定
  - `主线 / 轮动 / 一日游 / 退潮 / 观察`
  - 一日游只用当日可见信息，禁止次日溢价
- [x] SubTask 6.3: 写入 `theme_mainline_daily`，并刷新 `market_daily` 新增字段
  - 新增 `reason_mainline_theme/reason_regime/reason_confidence`
  - 旧 `mainline_theme/theme_regime` 保持不变
- [x] SubTask 6.4: 测试 `tests/test_mainline.py`
  - 构造主线、轮动、一日游、退潮、新题材样本不足五类序列

## Task 7: 双龙与角色引擎

- [x] SubTask 7.1: 新增 `src/qd/features/theme_roles.py`
  - 按 `date × theme` 联合计算四类角色
  - 输出角色、排名、证据与 `proxy` 标记
- [x] SubTask 7.2: 角色规则
  - 先锋：首封最早；无首封用周期首个涨停日代理
  - 前排：板高 → 封单/流通市值 → 首封时间 → 成交额
  - 中军：流通市值 + 成交额，可不在涨停名单
  - 跟风/补涨：启动顺序、板高差、5 日涨幅差、题材未退潮
- [x] SubTask 7.3: 双龙
  - 市场总龙：全市场最高板 + 资金分
  - 板块龙：每个主线题材内角色第一
  - 聚焦列表上限 2 只，同一只去重
- [x] SubTask 7.4: 测试 `tests/test_theme_roles.py`
  - 覆盖同日多角色、同分并列、无首封时间、龙头切换

## Task 8: 资金认可 × 板块跟进双轴

- [x] SubTask 8.1: 新增 `src/qd/features/dual_axis.py`
  - 资金分：封单/流通市值、封单/成交额、首封时间、开盘秒板、打开次数、竞价溢价、承接
  - 板块分：唯一家数分位、梯队、RS、成交占比、炸板率、扩散新增涨停
- [x] SubTask 8.2: 四象限输出
  - 真龙头/主升、孤军独苗、跟风/补涨、放弃
  - 缺失数据时降级并降低置信度，不直接判弱
- [x] SubTask 8.3: 测试 `tests/test_dual_axis.py`
  - 覆盖四象限、缺竞价、缺封单、板块分极端值

## Task 9: 龙头生命周期状态机

- [x] SubTask 9.1: 新增 `src/qd/features/leader_lifecycle.py`
  - 状态：启动、确认、加速、分歧/首阴、二波启动、退潮
  - 每个状态记录进入日、持续天数、证据
- [x] SubTask 9.2: 状态转移
  - 确认需板块跟进分转强 + 跟风出现
  - 首阴需资金分仍高 + 板块未退才产生反包候选
  - 二波需异动安全垫为正 + 放量涨停
  - 退潮后补涨/二波信号失效
- [x] SubTask 9.3: 写入 `leader_lifecycle_daily`
- [x] SubTask 9.4: 测试 `tests/test_leader_lifecycle.py`
  - 构造完整生命周期序列与断板、炸板、二波、退潮分支

## Task 10: 异动规则库与绕异动空间

- [x] SubTask 10.1: 新增 `config/anomaly_rules.yaml`
  - 主板 / 创业板 / 科创板 / ST 的 3 日、10 日、30 日阈值
  - 规则版本号与生效日期
- [x] SubTask 10.2: 新增 `src/qd/features/anomaly.py`
  - 计算 3 日偏离、10 日同向次数、10 日/30 日累计偏离
  - 输出异动状态、距下一档阈值剩余涨幅、触发日期窗口
- [x] SubTask 10.3: 接入生命周期
  - 二波候选必须 `headroom > 0` 且未触发停牌核查条件
- [x] SubTask 10.4: 测试 `tests/test_anomaly.py`
  - 覆盖各板块阈值、临界值、规则版本切换

## Task 11: 策略接入状态机

- [x] SubTask 11.1: 扩展 `StrategyContext`
  - 注入 v2 题材、角色、主线、双轴、生命周期
  - 保留旧字段读取，避免旧策略报错
- [x] SubTask 11.2: 改造四个策略入口
  - `dragon_capture`：确认/加速阶段龙头，资金强 + 板块强
  - `second_wave`：二波启动 + 异动安全垫
  - `high_low_switch`：高位分歧 + 低位新主线确认
  - `catch_up`：主线发酵/加速 + 低位补涨
- [x] SubTask 11.3: 共振闸门升级
  - 使用板块跟进分与主线状态，不再只用绝对涨停家数
- [x] SubTask 11.4: 测试 `tests/test_strategies_v2.py`
  - 每个策略至少覆盖「应出信号 / 不应出信号」两类场景

## Task 12: 回测口径改造

- [x] SubTask 12.1: 修改 `src/qd/backtest/data.py`
  - 默认读取 v2 逐日题材与角色
  - 移除 `theme_source <> 'concept'` 硬编码
  - 保留 `legacy_industry` 开关用于对照
- [x] SubTask 12.2: 回测信号接入生命周期与双轴
- [x] SubTask 12.3: 指标扩展
  - 主线命中率、一日游误判率、平均持仓天数、按生命周期状态归因
- [x] SubTask 12.4: 测试 `tests/test_backtest_v2.py`
  - 覆盖 as-of 读取、旧开关、指标计算、空题材

## Task 13: 回测验收与基线对比

- [x] SubTask 13.1: 运行最近一年回测（2025-11-03 ~ 2026-11-02）
- [x] SubTask 13.2: 输出对比报告
  - 收益、最大回撤、Sharpe、胜率、盈亏比、交易数
  - 主线命中率、一日游误判率
  - 分段统计：高置信区间（2025-11 起）与低置信区间（2023-2025）
- [x] SubTask 13.3: 验收（用户确认「v2 质量优先」口径）
  - 最大回撤 1.04% ≤ 旧行业口径 1.54%，满足回撤不劣于基线
  - 主线命中率 70%（旧口径 0%），满足提升 ≥20 个百分点
  - 交易数 10 笔：按质量优先接受，不强制 25 笔；收益 +1.0%，低于旧口径 +3.2%，记录为后续策略调优项
  - 实盘/回测仍默认 v2 口径，旧行业口径仅保留 `legacy_industry` 对照开关

## Task 14: 驾驶舱赚钱效应面板

- [x] SubTask 14.1: 新增 `src/qd/api/routes_market.py` 赚钱效应接口
  - 昨日涨停溢价、连板晋级率、首板溢价、炸板修复率、涨停成交占比
- [x] SubTask 14.2: 替换 `Cockpit.vue` 温度曲线
  - 展示当前值与近 20 日趋势
  - 无样本显示「无样本」
- [x] SubTask 14.3: 测试与构建
  - 接口空数据、正常数据
  - `npm run build`

## Task 15: 叠加 K 线

- [x] SubTask 15.1: 新增 `/api/research/overlay` 接口
  - 输入日期、题材、龙头、候选股、窗口
  - 输出归一化序列与事件标记
- [x] SubTask 15.2: 前端叠加图
  - 大盘/板块/龙头/候选股四线
  - 20/60/120 日切换
  - 涨停/断板/首板/补涨/二波标记与 tooltip
- [x] SubTask 15.3: 测试与构建
  - 缺数据断点、基准日为 100、窗口切换
  - `npm run build`

## Task 16: 驾驶舱主线与双龙面板

- [x] SubTask 16.1: 新增 `/api/research/mainline` 接口
  - 主线列表、双龙卡片、角色摘要、异动安全垫
- [x] SubTask 16.2: 前端面板
  - 默认隐藏一日游与风格标签
  - 点击龙头跳转全屏终端
- [x] SubTask 16.3: 测试与构建

## Task 17: 股票库主线分组

- [x] SubTask 17.1: 新增 `/api/research/theme-groups` 接口
  - 按主线分返回分组与组内涨停股、角色、资金分
- [x] SubTask 17.2: `Stocks.vue` 左侧分组
  - 强题材优先，一日游/弱轮动折叠
  - 点击联动右侧终端与叠加图
- [x] SubTask 17.3: 测试与构建

## Task 18: 盘中 3 分钟富化

- [x] SubTask 18.1: 改造 `intraday_sync.py`
  - 盘中题材聚合使用唯一主因与 v2 强度
  - 可用时补同花顺封单/首封/打开次数，标注 `intraday_estimate=true`
- [x] SubTask 18.2: 降级路径
  - 同花顺失败回退新浪快照聚合，页面标注「盘中估算」
- [x] SubTask 18.3: 测试 `tests/test_intraday_v2.py`
  - 覆盖正常、降级、缺原因、幂等

## Task 20: 修复股票库入口选中（验收回归）

- [x] SubTask 20.1: `Stocks.vue` 支持 `?code=` 自动选中
  - 读取路由 query 中的 `code`，进入页面后自动拉取详情并渲染 K 线
  - 选中后同步 URL，避免刷新/分享丢失上下文
- [x] SubTask 20.2: 搜索建议 Enter 可选
  - 输入框 Enter 时等待搜索完成并选中第一条结果
  - 搜索在途或结果为空时给出明确反馈，不静默失败
- [x] SubTask 20.3: 验证
  - 浏览器复验 `#/stocks?code=603278` 与搜索 Enter
  - `npm run build` 通过

## Task 19: 全量验证

- [x] SubTask 19.1: 后端测试 `pytest -q` 全绿
- [x] SubTask 19.2: 前端构建 `npm run build` 通过
- [x] SubTask 19.3: 数据质检
  - 唯一主因覆盖率、低置信度占比、题材未识别清单
- [x] SubTask 19.4: 回测验收报告归档

# Task Dependencies

- Task 2 depends on Task 1
- Task 3 depends on Task 1
- Task 4 depends on Task 3
- Task 5 depends on Task 2、Task 3、Task 4
- Task 6 depends on Task 5
- Task 7 depends on Task 5、Task 6
- Task 8 depends on Task 5、Task 7
- Task 9 depends on Task 7、Task 8
- Task 10 depends on Task 9
- Task 11 depends on Task 9、Task 10
- Task 12 depends on Task 11
- Task 13 depends on Task 12
- Task 14、Task 15、Task 16、Task 17 可与 Task 12 并行（依赖 Task 6、Task 7 的接口）
- Task 18 depends on Task 5、Task 7
- Task 19 depends on 全部任务

