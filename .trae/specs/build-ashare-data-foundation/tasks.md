# Tasks

## Task 1: 数据模型与股票范围

- [x] 扩展 `stock_basic` 与同步口径，覆盖沪深主板、创业板、科创板、北交所、ST、区间内退市股票
  - [x] SubTask 1.1: 新增复权因子表 `adj_factors(code, date, factor, source, quality)`，主键 `(code, date)`，并补充旧库迁移
  - [x] SubTask 1.2: 将历史同步的股票池从“仅沪深”拆分为“全市场同步池”与“策略可用池”，避免北交所/退市股票改变现有策略行为
  - [x] SubTask 1.3: 补齐北交所股票基础信息；基础信息同步失败时禁止删除已有 `daily_bars`
  - [x] SubTask 1.4: 增加单元测试：北交所代码、区间内退市股票、ST 标识与策略过滤隔离

## Task 2: 2023 年以来历史回补

- [x] 按 2023-01-01 至最新已收盘交易日补齐全 A 日线、指数、复权因子与情绪池
  - [x] SubTask 2.1: 交易日历覆盖 2023-01-01 至 2026-12-31，并校验最新已收盘交易日
  - [x] SubTask 2.2: 按“应覆盖股票 × 交易日”识别缺口，补 2023 全年、2024 全市场及 2025-2026 缺口，支持断点续跑
  - [x] SubTask 2.3: 用 AkShare 补北交所日线，Baostock 作为沪深兜底；记录 `source` 与缺失原因
  - [x] SubTask 2.4: 补齐上证综指、深证成指、创业板指、科创 50 日线；北证 50 尝试拉取并标记质量
  - [x] SubTask 2.5: 为 2023-01-01 以来全量日线生成复权因子；对缺失因子标记并可查询
  - [x] SubTask 2.6: 回补 2023-01-01 以来情绪池；最近官方窗口使用 `official`，更早使用 `derived`，派生连板数按连续涨停历史计算
  - [x] SubTask 2.7: 执行回补后输出覆盖报告，确认覆盖率 ≥99%、坏交易日 ≤2

## Task 3: 数据质量与覆盖接口

- [x] 建立严格覆盖口径与质量检查
  - [x] SubTask 3.1: 实现每日应覆盖股票数与覆盖率计算，排除未上市、已退市及无法解释的停牌
  - [x] SubTask 3.2: 扩展 `/api/data/status`，返回每日覆盖率、坏交易日、复权因子缺失、情绪池质量分布、重复主键与 OHLC/pct 异常
  - [x] SubTask 3.3: 新增坏交易日缺口列表与补数入口所需字段
  - [x] SubTask 3.4: 增加单元测试：合成数据下覆盖率 99% 边界、退市/未上市口径、坏日统计

## Task 4: 增量同步与后台任务

- [x] 支持手动与每日增量同步
  - [x] SubTask 4.1: 收盘调度器增量同步当日全 A 日线、主要指数、情绪池与复权因子，失败写 `sync_state`
  - [x] SubTask 4.2: `POST /api/data/sync` 扩展 `history`、`daily`、`pools_range`、`adj_factors` 范围
  - [x] SubTask 4.3: 历史补数与长区间补缺口复用后台 job，返回 `job_id`，暴露进度、失败数、写入行数和结果
  - [x] SubTask 4.4: 保证重复同步幂等、断点续跑，且基础信息失败不删除已有日线
  - [x] SubTask 4.5: 增加测试：同日重复同步、断点恢复、后台任务状态与失败记录

## Task 5: 股票查询 API

- [x] 提供搜索、个股资料与 K 线接口
  - [x] SubTask 5.1: 新增 `GET /api/stocks/search?q=&limit=&include_delisted=`，支持代码、名称模糊与拼音首字母，返回匹配度、板块、ST/退市状态与最新行情
  - [x] SubTask 5.2: 新增 `GET /api/stocks/{code}/profile`，返回基础信息、最新价、区间涨跌、数据覆盖与复权因子状态
  - [x] SubTask 5.3: 新增 `GET /api/stocks/{code}/bars?start=&end=&adjust=none|qfq|hfq`，返回 OHLCV、成交量、成交额、涨跌幅与因子
  - [x] SubTask 5.4: 增加拼音依赖与测试，至少覆盖 20 个常见股票；搜索无结果、退市股票、北交所股票均返回正确结构
  - [x] SubTask 5.5: 增加 API 测试：三档复权换算、日期范围缺省、非法代码与空数据

## Task 6: Web 股票库

- [x] 新增“股票库”页面并接入导航
  - [x] SubTask 6.1: 搜索框支持代码/名称/拼音首字母，展示结果列表、加载/空态/错误态与退市/ST 标识
  - [x] SubTask 6.2: 个股详情展示 ECharts 蜡烛图、成交量、MA5/10/20、日期范围切换、复权切换与区间涨跌
  - [x] SubTask 6.3: 展示数据覆盖状态：日期范围、股票总数、每日覆盖率、坏交易日、缺口补数入口
  - [x] SubTask 6.4: 接入手动同步与 job 进度轮询，完成后刷新覆盖状态
  - [x] SubTask 6.5: 前端构建通过，并在浏览器验证 `600519`、`贵州茅台`、`GZMT` 三条搜索路径与复权切换

## Task 7: 阶段验收

- [x] 完成第一阶段端到端验收
  - [x] SubTask 7.1: 运行数据回补并生成覆盖报告，确认 2023-01-01 以来覆盖率 ≥99%、坏交易日 ≤2
  - [x] SubTask 7.2: 抽查 5 只沪深股票、2 只北交所股票、2 只退市股票、1 只 ST 股票，核对日线与复权换算
  - [x] SubTask 7.3: 抽查 3 个历史日期的情绪池与派生连板，官方/派生质量标记正确
  - [x] SubTask 7.4: 运行 `pytest -q` 与 `cd web && npm run build`
  - [x] SubTask 7.5: 输出阶段报告：数据范围、覆盖结果、缺口原因、Web 截图/访问方式与下一阶段准入条件

# Task Dependencies

- Task 2 依赖 Task 1
- Task 3 依赖 Task 1 与 Task 2 的同步实现
- Task 4 依赖 Task 2 与 Task 3
- Task 5 依赖 Task 1 与 Task 2
- Task 6 依赖 Task 4 与 Task 5
- Task 7 依赖 Task 1~6
- Task 2.7 与 Task 7.1 可在首次回补后先执行一次，最终验收以 Task 7 为准
