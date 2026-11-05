# Tasks

- [x] Task 1: 复核数据层审计结论（只读，不回补）
  - [x] SubTask 1.1: 查询 2023-01-03 ~ 最新交易日，确认 `daily_bars`、`adj_factors`、`market_daily`、`theme_daily`、`stock_daily_features`、`index_bars` 与五类情绪池均有对应交易日记录
  - [x] SubTask 1.2: 复核每日覆盖数、严格覆盖率、坏交易日、复权因子缺失、OHLC 非法与 `pct_chg` 不一致
  - [x] SubTask 1.3: 复核零成交量行均为 `suspended`；无日线股票均为 2023 年前退市；跌停池空日与昨涨停首日空数据为合理空集
  - [x] SubTask 1.4: 把审计数值与结论写入 `checklist.md`；若发现真实缺口，追加补数任务，否则明确“无需回补”

- [x] Task 2: 实现缠论全景结构（分型 / 笔 / 段 / 中枢 / 走势 / 背驰）
  - [x] SubTask 2.1: 在 `src/qd/chan/segments.py` 抽出可复用原语：标准化、包含合并、分型识别、笔构建、段构建；保持 `compute_segments` 输出与现有测试兼容
  - [x] SubTask 2.2: 新增 `src/qd/chan/analysis.py`，返回分型列表、笔列表（序号/方向/起止日期价格/涨跌幅/根数）与段列表
  - [x] SubTask 2.3: 实现中枢识别：连续至少 3 笔重叠生成 `zg/zd/gg/dd`，支持延伸与未完成标记；无法形成中枢时返回空列表
  - [x] SubTask 2.4: 实现走势类型：按最新收盘价与最近中枢 `zg/zd` 位置判定上涨、下跌、盘整，并给出中文理由
  - [x] SubTask 2.5: 用收盘价计算 MACD（12/26/9），按同向段比较价格极值与 MACD 同向面积，输出顶背驰/底背驰、面积比与是否确认
  - [x] SubTask 2.6: 在 `src/qd/chan/__init__.py` 导出全景分析入口，保持 `compute_segments` 仍可单独调用

- [x] Task 3: 实现买卖点候选与当日研判
  - [x] SubTask 3.1: 实现一类买卖点候选：已完成下跌段底背驰创新低、上涨段顶背驰创新高
  - [x] SubTask 3.2: 实现二类买卖点候选：一买后回踩低点抬高、一卖后反抽高点降低
  - [x] SubTask 3.3: 实现三类买卖点候选：向上离开中枢后回踩不破 `zg`、向下跌破中枢后反抽不破 `zd`
  - [x] SubTask 3.4: 生成 `summary`：以最新交易日为锚，输出 `bias=opportunity/risk/neutral`、中文标签、置信度、原因列表与免责声明；最近 20 个交易日内买卖信号冲突时判为中性
  - [x] SubTask 3.5: 把最新交易日停牌、ST、复权因子缺失作为数据风险追加到原因列表，不改写缠论信号

- [x] Task 4: 扩展股票接口与 2023 起默认口径
  - [x] SubTask 4.1: `GET /api/stocks/{code}/bars` 默认 `start` 改为 `max(2023-01-03, 该股票首根 K 线)`；显式早于 2023-01-03 的 `start` 夹取到 2023-01-03
  - [x] SubTask 4.2: `GET /api/stocks/{code}/chan` 计算窗口固定从 `max(2023-01-03, 首根 K 线)` 开始，`start` 与 `bar_count` 表示计算窗口，不再随展示区间缩短
  - [x] SubTask 4.3: `/chan` 响应增加 `version=v2`、`fractals`、`strokes`、`zhongshu`、`trend`、`divergences`、`signals`、`summary`，保留原有字段与除权口径
  - [x] SubTask 4.4: 无数据、样本不足、无中枢、无 MACD 结构时返回空列表与明确字段，不抛 500；非法参数仍返回 400

- [x] Task 5: 个股终端 2023 区间、缠论分层与当日研判
  - [x] SubTask 5.1: `web/src/views/Stocks.vue` 区间选项改为“3 个月 / 1 年 / 2023 至今”，默认“2023 至今”，起点按 `max(2023-01-03, 上市日)` 计算
  - [x] SubTask 5.2: 缠论总开关拆为“笔 / 段 / 中枢 / 信号”子开关，默认全开；关闭任一子开关只隐藏对应图层
  - [x] SubTask 5.3: 绘制笔细线、段粗红绿线与段标签、中枢半透明矩形与 `中枢N` 标注、分型/背驰/买卖点标记点；跨越可视区间边界的结构按起点截断
  - [x] SubTask 5.4: 在主图上方新增“当日研判”条：日期、机会/风险/中性、置信度、原因列表、免责声明；窄屏折叠为单行摘要
  - [x] SubTask 5.5: 在最新一根 K 线绘制“机会 / 风险 / 中性”标记，颜色与文字同时可辨，且不与买卖点标记重叠
  - [x] SubTask 5.6: 底部状态条展示 2023 起 K 线数、段数、中枢数、信号数；缠论接口失败时 K 线与均线仍正常展示
  - [x] SubTask 5.7: 补充 `web/src/styles/main.css` 研判条、子开关、标记点、中枢区间与响应式样式

- [x] Task 6: 测试、构建与验收
  - [x] SubTask 6.1: 新增 `tests/test_chan_analysis.py`，覆盖中枢重叠/延伸/未完成、走势类型、背驰、三类买卖点、样本不足与空输入
  - [x] SubTask 6.2: 更新 `tests/test_stocks_api.py`，覆盖 `/bars` 默认 2023 起、`/chan` 计算窗口固定 2023、响应新增字段与空结构
  - [x] SubTask 6.3: 保持 `tests/test_chan_segments.py` 原有段测试通过，确认 `compute_segments` 行为未回退
  - [x] SubTask 6.4: 运行 `pytest -q` 与 `cd web && npm run build`，全部通过
  - [x] SubTask 6.5: 浏览器验证：默认 2023 区间、笔/段/中枢/信号子开关、当日研判条、最新 K 线标记、区间切换与窄屏布局
  - [x] SubTask 6.6: 抽查 2~3 只股票（含 1 只上市晚于 2023 的股票与 1 只 ST/停牌股票），确认结构、研判与数据风险提示符合预期

# Task Dependencies

- Task 1 独立执行，结论决定是否插入补数任务
- Task 2 依赖 Task 1（确认 2023 起日线可用）
- Task 3 依赖 Task 2
- Task 4 依赖 Task 2 与 Task 3
- Task 5 依赖 Task 4
- Task 6 依赖 Task 1~5
