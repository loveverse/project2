# Tasks

## Task 1: 数据口径核对

- [x] 核对 2 万亿阈值：2024 年以来成交额中位数 1.62 万亿、75 分位 2.14 万亿
- [x] 核对科技涨停占比：实际 10%–33%，删除 40% 硬门槛
- [x] 核对微盘抱团与首板潮/小主线的对应关系
- [x] 核对跷跷板：日频相关性≈0，改为 5 日滚动辅助
- [x] 核对同花顺口径分类：`primary_theme_name` 可作为题材簇基础

## Task 2: 题材簇与动态层级

- [x] 新增 `config/theme_parent.yaml`，维护题材父子关系
- [x] 新增 `src/qd/features/theme_cluster.py`
  - 以 `stock_limit_reason.primary_theme_name` 为题材归属
  - 缺失日期用 `theme_daily` 概念强度映射兜底
  - 子题材涨停 ≥ 8 且占父级 ≥ 50% 时提升为一级
  - 状态复用 `ladder.classify_theme_state`
- [x] 测试 `tests/test_theme_cluster.py`

## Task 3: 大盘风格引擎

- [x] 新增 `src/qd/features/market_style.py`
  - 成交额及 60 日分位、2 万亿阈值
  - 涨停股中位流通市值、小票占比
  - 双创 5 日/单日超额、科技涨停占比
  - 跷跷板 5 日滚动辅助
- [x] 测试 `tests/test_market_style.py`

## Task 4: 概念级核心个股

- [x] 新增 `src/qd/features/core_roles.py`
  - 总龙、板块龙、二波、先于、卡位、中军、补涨、跟风
  - 合成父级题材自动聚合子题材涨停股
  - 叠加监管、二波阶段、涨停基因
- [x] 测试 `tests/test_core_roles.py`

## Task 5: 工作台接口

- [x] 新增 `src/qd/api/routes_workbench.py`
  - `GET /api/workbench/groups`：轻量主线分组
  - `GET /api/workbench/core`：单题材核心个股
  - `GET /api/workbench/snapshot`：完整快照
- [x] 在 `src/qd/api/app.py` 注册路由
- [x] 测试 `tests/test_workbench_api.py`

## Task 6: 股票库页改造为唯一工作台

- [x] 新增 `web/src/views/stocks/components/WorkbenchSidebar.vue`
  - 左侧「主线分组」展示风格 + 题材簇 + 组内核心个股
  - 组内支持合成父级与二级题材切换
  - 点击个股直接加载 K 线
- [x] 修改 `web/src/views/stocks/index.vue`
  - 用 `WorkbenchSidebar` 替换旧 `ThemeSidebar`
  - 支持 `?panel=position` 打开持仓面板
- [x] 保持驾驶舱/回测/学习/知识库页内页签

## Task 7: 单工作台路由收敛

- [x] 修改 `web/src/router.ts`
  - `/`、`/workbench` → `/stocks`
  - `/cockpit`、`/review` → `/stocks?view=cockpit`
  - `/backtest` → `/stocks?view=backtest`
  - `/learn` → `/stocks?view=learn`
  - `/knowledge` → `/stocks?view=knowledge`
  - `/portfolio` → `/stocks?panel=position`
- [x] 修改 `web/src/App.vue`，全局导航收敛为单一工作台入口
- [x] 删除独立 `/workbench` 四区页面及其组件

## Task 8: 验证

- [x] 后端 `pytest -q --no-testmon` 全绿
- [x] 前端 `npm run build` 成功
- [x] 浏览器验收
  - 左侧主线分组显示 微盘抱团 + 机器人/新能源/华为概念
  - 点击机器人与个股可加载 K 线
  - 驾驶舱页签在 `/stocks` 内渲染
  - 控制台无报错
- [x] 记录验收证据到 `checklist.md`

# Task Dependencies

- Task 2、Task 3、Task 4 可并行，均依赖 Task 1 的口径
- Task 5 依赖 Task 2、Task 3、Task 4
- Task 6、Task 7 依赖 Task 5
- Task 8 依赖 Task 6、Task 7
