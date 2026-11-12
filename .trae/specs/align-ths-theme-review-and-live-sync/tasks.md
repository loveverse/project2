# Tasks

## Task 1: 动态复盘分类器与归并配置

- [x] 新增 `config/theme_review_category.yaml`
  - `aliases`：细题材 → 复盘分类（如 光模块/光纤光缆/空芯光纤 → 光通信；算力/半导体/存储芯片/半导体设备 → 算力/半导体；传媒/AI影视/AI游戏/AI漫剧 → AI应用；光伏组件/接线盒/玻璃 → 光伏；控制权变更/实控人变更/股权激励 → 并购重组）
  - `name_play_keywords`：东方系、字辈、生肖等名称炒作关键词
  - `min_zt`：成组阈值，默认 2
  - `fallback`：其他概念
  - 说明：不维护固定分类白名单，未配置的新题材只要有 ≥2 家涨停即可按自身归因名成组
- [x] 新增 `src/qd/features/theme_review.py`
  - 实现 `classify_frame(frame)`：按 `reason_raw` 标签从左到右归因，名称炒作 > 并购重组 > 普通题材
  - 细题材经 `aliases` 归并为复盘分类；未配置的细题材保留自身名称作为候选分类
  - 按候选分类统计涨停家数，低于 `min_zt` 的分类并入「其他概念」；无可并入个股时不生成其他概念
  - 纯计算、不联网、不写库；配置缺失时全部归「其他概念」并标注
- [x] 用 2026-11-11 / 2026-11-10 / 2026-11-12 收盘涨停数据核对
  - 2026-11-11：84 家，目标分类 机器人 26、光通信 12、算力/半导体 8、AI应用 7、并购重组 5、光伏 5、名称炒作 4、PCB产业链 4、燃气 3、端侧AI 2、大消费 2、军工/航天 2、其他概念 4
  - 2026-11-12：冰雪产业、煤炭等当日新题材能自然成组
  - 备注：库内 2026-11-10 的 stock_limit_reason 为 inferred 历史回填（非同花顺原因），该日无法按同花顺口径精确核对；以 11-11（exact）与 11-12（盘中 exact）为准
  - 误差：普通分类 ≤1 家，其他概念 ≤2 家，总数完全一致；调整 aliases/关键词直至达标

## Task 2: 主线分组改为动态复盘分类

- [x] `src/qd/features/theme_cluster.py`
  - `zt_frame` 输出每只涨停股的复盘分类字段，并保留细题材用于周期统计
  - `build_theme_tree` 一级节点取当日成组分类；删除合成父级、行业分组、子题材节点
  - 周期/阶段/龙头按分类的成员细题材逐日聚合，复用既有 `theme_cycle`、`_stage_of`
  - 当日涨停不足 2 家的分类不单独成组，其个股进入「其他概念」
  - 排序保持：周期未结束优先 → 周期天数降序 → 涨停家数降序，「其他概念」固定置底
  - 返回 `live`、`data_time`、`data_note`（缺失原因或兜底时说明）
- [x] `src/qd/features/core_roles.py` 适配动态分类
  - 核心个股矩阵按分类的成员题材范围计算，去掉父级作用域递归
  - 周期龙头、补涨龙、二波等角色规则不变

## Task 3: 当日盘中题材数据

- [x] `src/qd/sync/intraday_sync.py`
  - 盘中 tick 将当日同花顺涨停池（含 `reason_raw`、唯一主因）写入 `stock_limit_reason`，重复 tick 幂等覆盖
  - 写库时标记盘中来源，收盘链路强制刷新一次覆盖为最终口径
  - 新增 `intraday_zt_frame(db, date)`：从当日最新盘中快照还原涨停股清单（code/name/boards/pct_chg/amount/is_zt/is_broken/theme），行业等缺失字段从 `stock_basic` 补齐
  - `zt_frame(db, date)` 在当日日线特征为空且存在当日盘中快照时，自动回退到 `intraday_zt_frame`
- [x] `src/qd/features/theme_cluster.py` 盘中构建
  - 当日无日线特征时用盘中涨停帧参与分类、周期与核心个股计算
  - 返回 `live=true` 与 `data_time`（最近快照 `HH:MM`）

## Task 4: 盘中指数同步

- [x] `src/qd/store/schema.sql` 新增 `intraday_index` 表
  - 字段：`date, ts, code, name, open, preclose, close, pct_chg`，主键 `(date, ts, code)`
- [x] `src/qd/sync/intraday_sync.py`
  - 新增 `sync_intraday_indices(db, ts)`：复用 `sina_snapshot.index_quote` 拉取上证/深证/创业板/科创50
  - 盘中 tick 内调用，按 `(date, ts, code)` 幂等写入；失败仅记录，不影响涨停同步
- [x] `src/qd/api/routes_market.py`
  - `/api/market/cycle` 在目标日期为当天且存在当日盘中指数时，优先返回盘中指数；否则走 `index_bars`
- [x] `src/qd/scheduler.py`
  - 保持每 3 分钟 `intraday_tick`，指数同步并入该 tick，不新增高频重任务

## Task 5: 日期解析与接口

- [x] `src/qd/api/deps.py` 新增 `resolve_live_date(db, date)`
  - 未传日期时：当天为交易日且当日有 `intraday_market` 或 `market_daily` 数据 → 当天；否则最近交易日
  - 传日期时原样返回
- [x] `src/qd/api/routes_workbench.py`
  - `groups`、`snapshot` 改用 `resolve_live_date`，透传 `live`、`data_time`
  - `core` 接口按传入日期与复盘分类刷新核心个股
- [x] `src/qd/api/routes_market.py`
  - `market_cycle` 改用 `resolve_live_date`

## Task 6: 前端主线分组

- [x] `web/src/views/stocks/components/WorkbenchSidebar.vue`
  - 头部新增日期选择器，默认当天，切换后重新拉取分组与核心个股
  - 展示数据时间与盘中标识，例如「11-12 11:15 盘中」
  - 交易时段每 60 秒自动刷新分组，收盘后停止
  - 移除子题材标签与切换逻辑，分组直接展示动态分类与核心个股
  - 样式继续使用 `scoped`，不新增 `&-`、`&__` 简写
- [x] `web/src/views/stocks/index.vue`
  - 日期状态与新增日期选择器联动，首次加载回写当天日期时避免重复请求

## Task 7: 测试与回归

- [x] 更新 `tests/test_theme_cluster.py`
  - 断言动态分组、无合成父级、无行业分组、「其他概念」置底
  - 覆盖「某分类仅 1 家时并入其他」「次日 ≥2 家重新成组」「新题材自然成组」
  - 覆盖周期排序，以及弱分类不再因周期未结束而单独保留
- [x] 更新 `tests/test_core_roles.py`
  - 断言动态分类范围内角色矩阵正常，周期龙头置顶、补涨龙规则不变
- [x] 新增 `tests/test_theme_review.py`
  - 覆盖名称炒作优先、并购重组优先、aliases 归并、未配置新题材成组、低于阈值并入其他、配置缺失降级
- [x] 更新 `tests/test_intraday_sync.py`
  - 覆盖盘中涨停原因落库幂等、盘中涨停帧回退、盘中指数写入
- [x] 更新 `tests/test_workbench_api.py`
  - 覆盖默认日期为当天、`live/data_time` 字段、历史日期回看
- [x] 全量验证
  - `pytest -q --no-testmon` 通过
  - `web` 目录 `npm run build` 成功
  - 浏览器验收：动态分类、日期选择器、盘中数据时间、自动刷新、核心个股展开

# Task Dependencies

- Task 2 依赖 Task 1
- Task 3 依赖 Task 1、Task 2
- Task 4 可与 Task 3 并行
- Task 5 依赖 Task 3、Task 4
- Task 6 依赖 Task 5
- Task 7 依赖 Task 1–6
