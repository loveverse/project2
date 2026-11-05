# Tasks

## Task 1: 数据表与配置扩展

- [x] SubTask 1.1: 新增数据表
  - `src/qd/store/schema.sql` 追加：
    - `stock_minute_bars(code, ts, period, open, high, low, close, volume, amount, avg_price, source)`，主键 `(code, period, ts)`
    - `stock_auction_bars(code, date, segment, ts, price, volume, amount, source)`，主键 `(code, date, segment, ts)`
    - `trade_records(trade_id, trade_date, ts, code, name, side, shares, price, amount, fee, note, created_at)`，主键 `trade_id`
    - `trade_settings(id, initial_cash, updated_at)`，主键 `id`
  - 新表随 `init_schema` 自动创建，不改 `_COLUMN_MIGRATIONS`
- [x] SubTask 1.2: 配置项
  - `config/settings.yaml` 增加 `trading.initial_cash: 100000`、`schedule.minute_retention_days: 10`
  - `src/qd/config.py` 的 `DEFAULT_CONFIG` 同步默认值
- [x] SubTask 1.3: 验证
  - `pytest -q tests/test_schema_v2.py` 通过；临时库 `init_schema()` 后四张表可写入

## Task 2: 分钟线与竞价数据服务

- [x] SubTask 2.1: 数据源适配 `src/qd/providers/minute.py`
  - `minute_bars(code, start_dt, end_dt, period)` 封装 `ak.stock_zh_a_hist_min_em`，支持 1/5/15/30/60 分钟
  - 统一列名：`ts/open/high/low/close/volume/amount/avg_price`；成交量由"手"换算为股；`open<=0` 时用同段上一根收盘价兜底
  - `premarket_path(code, start_time, end_time)` 封装 `ak.stock_zh_a_hist_pre_min_em`，空结果或异常返回空 DataFrame
- [x] SubTask 2.2: 缓存与降级 `src/qd/sync/minute_cache.py`
  - `load_minutes(db, code, date, period)`：先读 `stock_minute_bars`；当日交易时段强制刷新；缺失时拉取并 upsert；返回 `{available, rows, source, reason}`
  - `load_intraday(db, code, date)`：组装分时（09:30–11:30、13:00–15:00）、均价线、昨收、汇总
  - `load_auction(db, code, date)`：早盘竞价（当日走盘前接口，历史回退 `auction_snapshots`）+ 尾盘撮合（1 分钟数据 14:57–15:00）
  - 缓存超过 `minute_retention_days` 自动清理；数据源失败时返回 `available=false` 与中文原因
- [x] SubTask 2.3: 测试 `tests/test_minute_api.py`
  - 注入假 provider，覆盖 1 分钟归一化、成交量换算、缓存命中、当日强制刷新、超期清理、空数据降级、竞价区间截取

## Task 3: 行情、对比与选股 API

- [x] SubTask 3.1: 分时接口 `GET /api/stocks/{code}/intraday?date=`
  - 返回 `code/name/date/available/preclose/summary/bars/auction`
  - `bars` 元素：`{ts, price, avg_price, volume, amount, segment}`
  - `auction.open`、`auction.close` 各含 `label/start/end/available/reason/points`
- [x] SubTask 3.2: 分钟 K 接口 `GET /api/stocks/{code}/minutes?date=&period=5|15|30|60&days=`
  - `days` 默认 5、上限 10；返回 `{code,name,period,available,rows,source,reason}`
- [x] SubTask 3.3: 对比接口 `GET /api/stocks/compare?codes=&window=&end=`
  - 最多 5 只股票，自动去重；默认包含 `sh000001` 上证指数
  - 窗口默认 60 个交易日、上限 250；按窗口内首个有效收盘价归一化为 100，缺口保留 `null`
  - 返回 `{dates, base_date, window, series:[{key,code,name,points,last_ret}]}`
- [x] SubTask 3.4: 强势选股接口 `GET /api/stocks/picks`
  - 参数：`date`、`mode=intraday|daily`（默认自动）、`min_pct`（默认 3）、`min_amount`（默认 1e8）、`mainline_only`（默认 false）、`limit`（默认 20，上限 50）
  - 盘中口径使用 `intraday_quotes` 最新 tick + `intraday_snapshots`；盘后口径使用最新 `stock_daily_features`
  - 过滤 ST/退市；排序按 涨停 → 连板 → 主线层级 → 涨幅 → 成交额
  - 返回 `{date, mode, ts, criteria, items:[{code,name,price,pct_chg,amount,boards,is_zt,theme,theme_tier,role,score,reasons}]}`
- [x] SubTask 3.5: 路由注册与测试
  - `src/qd/api/routes_stocks.py` 新增端点（保持 `/api/stocks/search` 优先注册的顺序约束）
  - `tests/test_compare_api.py` 覆盖归一化、去重、缺数据；`tests/test_stocks_api.py` 增加选股接口的盘中/盘后/过滤用例

## Task 4: 交易流水与持仓账户后端

- [x] SubTask 4.1: 账本推导 `src/qd/portfolio/ledger.py`
  - 由 `trade_records` 推导持仓：买入移动平均成本、卖出扣减、已实现盈亏、现金余额
  - 可用股数 = 持仓股数 − 当日买入股数（T+1）
  - 最新价：盘中存在当日实时报价则用实时价，否则用日线最新收盘；昨收取日线 `preclose`
  - 今日盈亏：昨收基准，当日买入按成交价、当日卖出按成交价结算
  - 费用：佣金 `max(5, 成交额×0.00025)`、过户费 `成交额×0.00001`、卖出印花税 `成交额×0.0005`
- [x] SubTask 4.2: 交易接口 `src/qd/api/routes_trading.py`（prefix `/api/trading`）
  - `GET /account`：账户总览 + 持仓明细
  - `POST /orders`：买入/卖出校验与写入，返回 `{trade, account}`
  - `GET /trades?start=&end=&code=&limit=`、`DELETE /trades/{trade_id}`
  - `POST /import-snapshot`：仅在无流水时导入最近快照为底仓并设置初始资金，重复导入返回 409
  - `PUT /settings`：设置初始资金并重算
  - 在 `src/qd/api/app.py` 注册路由
- [x] SubTask 4.3: 测试 `tests/test_trades_api.py`
  - 买入资金不足、股数非 100 倍数、卖出超可用股、均价成本、已实现盈亏、删除重算、快照导入幂等

## Task 5: 前端主工作台导航与行情能力

- [x] SubTask 5.1: 路由与导航
  - `web/src/router.ts`：`/` 重定向到 `/stocks`；股票库 meta 更新为"主工作台"
  - 删除 `/auction` 路由与竞价页组件引用；删除 `/review` 独立路由并重定向到 `/cockpit?tab=review`
  - `web/src/App.vue`：导航调整为 股票库 → 驾驶舱（含复盘）→ 回测 → 学习，移除 竞价页/复盘页/持仓页入口
  - 回测、学习入口与页面不改动
- [x] SubTask 5.2: 驾驶舱与复盘合并
  - `Cockpit.vue` 顶部增加"当天驾驶舱 / 当天复盘"页签
  - "当天复盘"直接复用 `Review.vue` 内容（组件嵌入），数据独立加载
  - 读取 `route.query.tab` 初始化页签
- [x] SubTask 5.3: 市场概览条
  - `web/src/views/Stocks.vue` 顶部新增概览条，组合调用 `/api/market/cycle` 与 `/api/intraday/status`
  - 交易时段 20 秒刷新，失败降级显示
- [x] SubTask 5.4: 周期切换
  - 删除 `RANGE_OPTIONS`、`range` 及相关渲染
  - 日 K 固定按 2023 起加载，初始视窗最近 60 根
  - 新增 分时 / 5 分 / 15 分 / 30 分 / 60 分 标签，分时无数据回退盘中 3 分钟并标注来源
- [x] SubTask 5.5: 分时弹窗
  - `web/src/components/EChart.vue` 增加 `chart-click` 事件（`chart.on('click')` → `emit`）
  - 日 K 点击 candlestick 时按 `dataIndex` 取交易日，调用 `/api/stocks/{code}/intraday` 打开弹窗
  - 弹窗渲染价格线、均价线、昨收基准、成交量，标注早盘竞价/尾盘撮合区间，缺失时展示原因，交易中可刷新
- [x] SubTask 5.6: 对比面板
  - 底部对比区，支持增删标的（最多 5 只）、窗口 20/60/120 日、归一化含上证指数
  - 从驾驶舱 `Cockpit.vue` 删除旧叠加 K 面板、状态与样式
- [x] SubTask 5.7: 竞价页清理
  - 删除 `web/src/views/Auction.vue`，确认无其他引用
  - 后端 `/api/auction/*` 保留
- [x] SubTask 5.8: 构建验证
  - `cd web && npm run build` 成功，控制台无报错

## Task 6: 强势选股与一键买入

- [x] SubTask 6.1: "今日强势"面板
  - 股票库工具栏新增"一键选强势"按钮，打开右侧/中间结果面板
  - 展示代码、名称、现价、涨幅、成交额、板数/涨停、题材、主线层级、入选理由、数据时间
  - 支持调整涨幅下限、成交额下限、只看主线；盘中/盘后口径标注
- [x] SubTask 6.2: 结果联动
  - 点击结果行切换个股并加载 K 线
  - 每行提供"买入"按钮，复用 Task 7 的买入弹窗并预填代码、名称、最新价
- [x] SubTask 6.3: 刷新与降级
  - 交易时段结果 60 秒刷新；无数据时展示筛选条件与原因
- [x] SubTask 6.4: 构建验证
  - `npm run build` 成功

## Task 7: 股票库持仓面板与买卖

- [x] SubTask 7.1: 持仓面板
  - 右侧抽屉：总资产、可用现金、持仓市值、浮动盈亏、已实现盈亏、今日盈亏、总仓位
  - 持仓行：名称/股数/可用/成本/现价/市值/浮盈亏/今日盈亏/占比，点击行切换个股
  - 空状态提供"从最近持仓快照导入底仓"与"设置初始资金"
- [x] SubTask 7.2: 买卖弹窗
  - 行情条新增 买入 / 卖出 / 持仓 / 分时 / 对比 按钮
  - 价格默认最新价；快捷比例 1/4、1/3、1/2、全部；展示预估金额与费用
  - 提交后刷新账户与"持仓中"徽标；失败展示后端中文原因
- [x] SubTask 7.3: 成交记录与撤销
  - 持仓面板内展示最近成交，支持删除单笔并重算
- [x] SubTask 7.4: 自动刷新
  - 交易时段持仓面板展开时每 60 秒刷新账户，非交易时段不轮询
- [x] SubTask 7.5: 构建验证
  - `npm run build` 成功

## Task 8: 全量验证

- [x] SubTask 8.1: 后端测试 `pytest -q` 全绿
- [x] SubTask 8.2: 前端构建 `npm run build` 成功
- [x] SubTask 8.3: 浏览器验收
  - 默认入口、概览条、周期切换、点击 K 柱弹窗、竞价标注、对比增删
  - 一键选出强势股并直接买入、持仓收益、撤销成交
  - 驾驶舱/复盘页签切换、`/review` 跳转、竞价页与导航入口已移除
  - 回测页与学习页入口正常、功能未受影响
  - 控制台无报错
- [x] SubTask 8.4: 记录验收证据到 `checklist.md`

# Task Dependencies

- Task 2 depends on Task 1
- Task 3 depends on Task 2
- Task 4 depends on Task 1
- Task 5 depends on Task 3（分时/分钟/对比接口就绪后接前端）
- Task 6 depends on Task 3、Task 4
- Task 7 depends on Task 4
- Task 8 depends on Task 5、Task 6、Task 7
