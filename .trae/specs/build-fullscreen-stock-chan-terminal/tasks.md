# Tasks

- [x] Task 1: 数据底座验收（只验收，不回补）
  - [x] SubTask 1.1: 查询 2023-01-03~最新交易日，确认 `trade_calendar`、`daily_bars`、`adj_factors`、`stock_daily_features`、`market_daily`、`theme_daily`、`index_bars`、五类情绪池均有对应交易日数据
  - [x] SubTask 1.2: 按 `stock_basic` 的 `list_date/out_date` 计算每日应覆盖数，输出最低覆盖率、平均覆盖率与坏交易日数
  - [x] SubTask 1.3: 确认最近一年 `market_daily`、`stock_daily_features`、`index_bars(sh000001)` 无缺口，可支撑回测
  - [x] SubTask 1.4: 若发现缺口，追加补数子任务；若未发现，把结论写入验收记录

- [x] Task 2: 实现简化缠论算法
  - [x] SubTask 2.1: 新建 `src/qd/chan/segments.py`，实现 K 线包含关系处理，输出合并 K 线与顶/底分型
  - [x] SubTask 2.2: 实现分型过滤与笔构建：同向分型取极值、顶底交替、相邻笔满足最小间隔
  - [x] SubTask 2.3: 实现段构建：以 3 笔为最小段，同向段合并延长，末尾不足 3 笔标记为未完成
  - [x] SubTask 2.4: 生成“段一、段二……”中文标签，并返回每段起止日期/价格、区间高低点、涨跌幅、笔数、是否未完成
  - [x] SubTask 2.5: 在 `src/qd/chan/__init__.py` 导出算法入口，不引入除 pandas 之外的新依赖

- [x] Task 3: 新增缠论接口
  - [x] SubTask 3.1: 在 `src/qd/api/routes_stocks.py` 抽出 K 线加载与复权换算公共函数，保证 `/bars` 与 `/chan` 使用同一价格口径
  - [x] SubTask 3.2: 新增 `GET /api/stocks/{code}/chan?start=&end=&adjust=none|qfq|hfq`，校验代码、日期与复权参数，复用最新日期上限
  - [x] SubTask 3.3: 接口返回 `code`、`name`、`start`、`end`、`adjust`、`available`、`algorithm`、`segments`
  - [x] SubTask 3.4: 数据不足或未形成段时返回空列表而不是 500；无复权因子时按不复权价计算

- [x] Task 4: 缠论历史数据与接口测试
  - [x] SubTask 4.1: 新增 `tests/test_chan_segments.py`，用可构造的上涨/下跌/震荡序列验证包含处理、分型、笔、段与标签
  - [x] SubTask 4.2: 在 `tests/test_stocks_api.py` 增加缠论接口用例：正常返回、空数据、非法参数、复权切换
  - [x] SubTask 4.3: 确认段端点日期都落在请求区间内，段顺序按时间递增，段方向交替

- [x] Task 5: 个股页改为全屏行情终端
  - [x] SubTask 5.1: 在 `web/src/router.ts` 为 `/stocks` 增加 `meta.fullscreen`，在 `web/src/App.vue` 按该标记隐藏侧边栏与全局顶栏
  - [x] SubTask 5.2: 重写 `web/src/views/Stocks.vue` 布局：顶部工具条 + 占满剩余高度的主图 + 底部状态条
  - [x] SubTask 5.3: 顶部股票选择器复用 `/api/stocks/search`，支持代码/名称/拼音、280ms 防抖、Enter 选中第一条、点击结果切换
  - [x] SubTask 5.4: 切换股票时保留当前区间、复权与缠论开关；首次进入显示空态提示
  - [x] SubTask 5.5: 将数据覆盖、坏交易日、情绪池/指数质量与“同步今日/补缺口”迁移到右侧“数据状态”抽屉
  - [x] SubTask 5.6: 补充 `web/src/styles/main.css` 的全屏布局、抽屉、搜索下拉与响应式样式

- [x] Task 6: 主图叠加缠论段线
  - [x] SubTask 6.1: 个股加载时并行请求 `/bars` 与 `/chan`，任一失败不影响另一份数据展示
  - [x] SubTask 6.2: 按段生成独立折线系列，向上段红色、向下段绿色，数据只在段起止日期有值，并在段末端显示“段一/段二”标签
  - [x] SubTask 6.3: 增加顶部“缠论”开关，默认开启；关闭后只隐藏段线与标签
  - [x] SubTask 6.4: 底部状态条显示当前区间、复权口径、K 线数量、段数量；无段时提示“当前区间未识别到有效波段”

- [x] Task 7: 回测默认最近一年
  - [x] SubTask 7.1: `web/src/views/Backtest.vue` 从 `/api/health` 读取最新行情日，默认开始日期 = 最新日 - 365 天，结束日期为最新交易日
  - [x] SubTask 7.2: 增加“默认最近一年；更长区间参考意义有限”的提示，并允许用户手动修改日期
  - [x] SubTask 7.3: 提交一次 2025-11-03~2026-11-02（或等价最近一年）回测，确认后台完成且写入运行、权益与成交表
  - [x] SubTask 7.4: 检查报告包含总收益、年化、Sharpe、最大回撤、胜率、盈亏比、期望、权益曲线与成交明细

- [x] Task 8: 验收
  - [x] SubTask 8.1: 运行 `pytest -q`，缠论、股票接口与原有测试全部通过
  - [x] SubTask 8.2: 运行 `cd web && npm run build`，构建通过
  - [x] SubTask 8.3: 浏览器验证：进入 `/stocks` 为全屏、顶部切换 `600519` 正常、区间/复权/缠论开关正常、数据状态抽屉可开合；名称/拼音搜索路径由 API 测试覆盖
  - [x] SubTask 8.4: 验证最近一年回测可提交并展示完整结果（实际回测落库 + 浏览器默认区间核验）
  - [x] SubTask 8.5: 把数据覆盖率、缠论段示例、回测结果与访问方式汇总到最终回复

# Task Dependencies

- Task 1 可独立执行，结论决定是否插入补数任务
- Task 2 依赖 Task 1（确认日线可用）
- Task 3 依赖 Task 2
- Task 4 依赖 Task 2 与 Task 3
- Task 5 依赖 Task 1，可与 Task 2/3/4 并行
- Task 6 依赖 Task 3、Task 4 与 Task 5
- Task 7 依赖 Task 1，可与 Task 2~6 并行
- Task 8 依赖 Task 3~7
