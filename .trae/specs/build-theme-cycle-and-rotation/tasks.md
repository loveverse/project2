# Tasks

## Task 1: 概念题材数据源与注册表

- [x] SubTask 1.1: 新增 `src/qd/providers/concept_boards.py`
  - 封装 `stock_board_concept_name_em`（板块列表）、`stock_board_concept_cons_em`（当前成分）、`stock_board_concept_hist_em`（板块指数日线）
  - 统一列名：`theme_code/theme_name/code/name/date/open/high/low/close/pct_chg/amount/turnover`
  - 复用 `qd.providers.base.retry`，单板块失败不抛出全局异常
  - 本地缓存 `data/cache/concept_boards/`，同日重复调用命中缓存
- [x] SubTask 1.2: 扩展 `config/settings.yaml` 与 `config.py`
  - 新增 `themes.concept` 配置：是否启用、最大板块数、历史起点（默认 2023-01-01）、请求间隔、失败重试次数、是否只同步活跃板块
  - 保留 `theme_map.yaml` 作为行业兜底
- [x] SubTask 1.3: 扩展 `src/qd/store/schema.sql` 与 `db.py` 迁移
  - `theme_registry(theme_code PK, theme_name, source, is_active, member_count, updated_at)`
  - `stock_theme_membership(code, theme_code, theme_name, source, is_primary, quality, as_of, PK(code, theme_code))`
  - `theme_index_daily(theme_code, date, open, high, low, close, pct_chg, amount, turnover, source, quality, PK(theme_code, date))`
  - 为 `theme_daily` 增加 `theme_code/theme_source/quality/cycle_stage/cycle_score/cycle_days/heat_pct/rs_5d/rs_10d/rs_20d/leader_state/catch_up_count` 列迁移
- [x] SubTask 1.4: CLI 同步命令
  - `sync-themes`：拉取板块列表与当前成分，写入 `theme_registry` / `stock_theme_membership`
  - `sync-theme-index`：按板块拉取指数日线并写入 `theme_index_daily`，支持 `--start/--end/--max-boards/--only-active`
  - 两个命令均幂等，可重复执行；失败板块汇总打印，不中断其余板块
- [x] SubTask 1.5: 测试 `tests/test_concept_boards.py`
  - 用注入的假 provider 覆盖列名归一化、空结果、单板块异常、幂等覆盖
  - 不依赖真实网络

## Task 2: 多标签题材归属与板块指数

- [x] SubTask 2.1: 新增 `src/qd/features/theme_membership.py`
  - 优先读取 `stock_theme_membership`；缺失时用 `theme_map.yaml` 行业映射兜底
  - 为每只股票选择 `is_primary` 主题材：优先概念板块，其次行业映射
  - 一只股票可输出多条题材关系，供板块聚合使用
  - 写出 `themes_json` 或 membership 查询辅助函数，不破坏现有 `theme` 单字段
- [x] SubTask 2.2: 板块指数构建 `src/qd/sync/theme_index.py`
  - 优先使用概念板块日线；缺失日期用成分股等权收益回补，`source=equal_weight`
  - 校验日期覆盖与重复主键；输出每板块覆盖天数与缺失日期
- [x] SubTask 2.3: 板块强度聚合
  - 按 `date × theme` 聚合成分股：涨停/炸板/跌停、上涨/下跌家数、最高板、首板数、首板占比、成交额
  - 计算 `rs_5d/rs_10d/rs_20d`（板块指数收益减全市场指数收益）
  - 计算 `heat_pct`（板块热度相对自身 60 日分位）
- [x] SubTask 2.4: `theme_daily` 多标签重算
  - 改造 `compute_theme_daily` 接受 membership 映射，同一股票可进入多个板块
  - 保留现有 `theme` 名称字段；新增 `theme_code/theme_source/quality`
  - 对活跃板块做过滤：近 5 日涨停合计 ≥ 3 或当日涨停 ≥ 2 或板块指数 RS 排名前列
- [x] SubTask 2.5: 测试 `tests/test_theme_membership.py`
  - 覆盖一只股票多题材、主题材选择、行业兜底、等权指数回补、重复日期幂等

## Task 3: 板块强度与六阶段周期引擎

- [x] SubTask 3.1: 新增 `src/qd/features/theme_cycle.py`
  - 输入：板块指数序列、板块日度涨停结构、板块宽度、龙头状态、市场基准
  - 输出：`cycle_stage/cycle_score/cycle_days/confidence/evidence_json`
  - 六阶段：`冰点/启动/发酵/高潮/分歧/退潮`；数据不足输出 `数据不足`
- [x] SubTask 3.2: 实现阶段判定规则
  - 冰点：涨停数 ≤ 1 且 `heat_pct` 低分位且指数接近 20 日低位
  - 启动：涨停数低位回升、首板占比高、指数转强、`heat_pct` 仍低于中位
  - 发酵：连续 ≥2 日涨停、2 板以上梯队、助攻扩张、龙头未断板
  - 高潮：涨停数/热度处于自身 60 日高分位、最高板抬升、指数显著强于市场
  - 分歧：热度仍高但龙头断板/炸板、晋级率下降、涨停数较峰值回落
  - 退潮：涨停数较近 5 日峰值腰斩、龙头断板、指数 5 日转负、宽度收缩
- [x] SubTask 3.3: 阶段稳定性与证据
  - 冰点/启动需连续 2 日确认，其余当日生效；未确认落到中性状态
  - `evidence_json` 包含涨停数、首板占比、最高板、龙头状态、断板数、RS、heat_pct、阈值
- [x] SubTask 3.4: 测试 `tests/test_theme_cycle.py`
  - 合成 6 种典型板块序列，逐一断言阶段
  - 覆盖数据不足、阶段确认、龙头断板、涨停腰斩与边界值

## Task 4: 特征流水线接入与市场主线重算

- [x] SubTask 4.1: `src/qd/sync/feature_build.py` 接入多标签与周期引擎
  - 构建 membership → 聚合 `theme_daily` → 计算板块周期 → 写库
  - `THEME_COLS` 增加新字段；保持现有 `_write_table` 区间替换语义
  - 特征构建失败时回退到行业单标签口径，不阻塞 `market_daily`
- [x] SubTask 4.2: `src/qd/features/sentiment.py` 新增概念主线/轮动
  - 新增 `concept_regime / concept_mainline_theme / concept_rotation_flag`，优先使用概念题材的涨停聚合与板块指数强度
  - 原 `theme_regime / mainline_theme / rotation_flag` 保持不变，避免影响现有策略与回测
  - 无概念数据时新字段为空/中性，不影响旧字段
- [x] SubTask 4.3: `src/qd/features/ladder.py` 兼容
  - 龙头评分、助攻、梯队统计改为按 membership 聚合
  - 新增 `leader_state`（涨停/断板/炸板/分歧）与 `catch_up_count`
  - 保持 `theme_state` 旧字段语义不变
- [x] SubTask 4.4: 更新现有测试
  - `tests/test_theme_ladder.py` 保持旧断言通过；新增多标签断言
  - `tests/test_resonance.py`、`tests/test_dragon_leader.py` 如有字段依赖，确保兼容
- [x] SubTask 4.5: 2023 至今板块特征重建
  - 执行 membership/index 同步与 `build-features` 全量重建
  - 记录重建前后 `theme_daily` 行数、板块数、空值数、覆盖天数

## Task 5: 板块研究 API

- [x] SubTask 5.1: `GET /api/themes/cycle?date=&limit=`
  - 返回活跃板块：阶段、阶段分、持续天数、热度、heat_pct、RS、涨停结构、龙头、补涨数量、证据摘要
  - 默认按阶段优先级与热度排序；支持 `stage` 过滤
- [x] SubTask 5.2: `GET /api/themes/{theme}/history?start=&end=`
  - 返回每日阶段、热度、指数收盘/涨跌幅、涨停数、最高板、龙头、RS
- [x] SubTask 5.3: `GET /api/themes/rotation?date=&window=20`
  - 返回 Top N 板块 × 日期矩阵（阶段/热度/涨停数）与主线/轮动状态
- [x] SubTask 5.4: `GET /api/themes/{theme}/stocks?date=`
  - 返回龙头、连板梯队、补涨候选（近 5 日落后龙头幅度、板位、一字/ST、成交额）
  - 返回基础缠论摘要字段（有则带，无则空），不生成买卖指令
- [x] SubTask 5.5: 兼容与测试 `tests/test_theme_cycle_api.py`
  - 旧 `/api/themes`、`/api/themes/ladder` 字段不回归
  - 新接口空数据返回 `available=false`，不抛 500
  - 非法日期、未知板块返回 400/404

## Task 6: 驾驶舱板块周期可视化

- [x] SubTask 6.1: `web/src/views/Cockpit.vue` 新增「板块周期与轮动」面板
  - 左侧板块周期列表：阶段徽标、周期位置条、涨停数、最高板、RS、龙头、持续天数
  - 中部板块×日期热力图：Top 板块 × 最近 20 日，颜色表达阶段/热度
  - 右侧选中板块详情：板块指数 vs 全市场指数归一化叠加、涨停柱、最高板线、阶段标记
- [x] SubTask 6.2: 龙头/补涨清单
  - 选中板块后展示龙头、连板梯队、补涨候选
  - 补涨候选显示近 5 日落后幅度、板位、一字/ST 标记与基础缠论摘要
- [x] SubTask 6.3: `web/src/format.ts` 增加板块六阶段颜色与标签映射
- [x] SubTask 6.4: `web/src/styles/main.css` 增加周期列表、位置条、热力图、详情叠加图样式与响应式规则
- [x] SubTask 6.5: 空态与失败处理
  - 接口失败/无活跃板块时显示空态，驾驶舱其他模块不受影响

## Task 7: 回归与验收

- [x] SubTask 7.1: `pytest -q` 全量通过
- [x] SubTask 7.2: `cd web && npm run build` 通过
- [x] SubTask 7.3: 2023 至今特征重建后，抽查 3 个板块（含 1 个主线、1 个轮动、1 个退潮）确认阶段与证据合理
- [x] SubTask 7.4: 运行最近一年回测，记录新基线（总收益、最大回撤、Sharpe、交易数），与旧基线对比并说明变化原因
- [x] SubTask 7.5: 浏览器验证驾驶舱新面板：周期列表、热力图、板块详情、龙头/补涨、空态
- [x] SubTask 7.6: 确认未改动盘中调度、策略信号生成、风控与交易执行逻辑

# Task Dependencies

- Task 2 依赖 Task 1（注册表、成分与板块指数可用）
- Task 3 依赖 Task 2（板块强度与指数序列可用）
- Task 4 依赖 Task 2 与 Task 3
- Task 5 依赖 Task 4（周期字段已落库）
- Task 6 依赖 Task 5（API 契约稳定）
- Task 7 依赖 Task 1~6
- Task 1 的 provider 测试与 Task 2 的 membership 测试可并行编写；Task 3 的纯函数测试可在 Task 2 完成前先用合成数据编写
