# Tasks

- [x] Task 1: 接入 Python 增量测试（pytest-testmon）
  - [x] SubTask 1.1: `pyproject.toml` 的 dev 可选依赖和 `requirements.txt` 加入 `pytest-testmon>=2.2.0`
  - [x] SubTask 1.2: `.gitignore` 加入 `.testmondata`（实际数据文件）及兼容名
  - [x] SubTask 1.3: `README.md` 补充增量/全量命令与基线说明
  - [x] SubTask 1.4: 首次 `--testmon` 全量 564 个用例通过并生成基线
  - [x] SubTask 1.5: 无变更选中 0 个；修改 `src/qd/chan/analysis.py` 后选中 7 个；临时修改已还原

- [x] Task 2: 搭建 Less 样式基础设施
  - [x] SubTask 2.1: `less` 加入开发依赖并更新锁文件
  - [x] SubTask 2.2: Vite 配置 `@` 别名与 Less `additionalData`，`tsconfig.json` 同步 paths
  - [x] SubTask 2.3: 新建 `variables.less` 与 `mixins.less`
  - [x] SubTask 2.4: `main.css` 拆分为 `main.less` + `base.less` + `components.less`
  - [x] SubTask 2.5: `main.ts` 改为引入 `main.less`，删除 `main.css`，构建通过

- [x] Task 3: 按新标准拆分股票终端页面
  - [x] SubTask 3.1: 新建 `views/stocks/types.ts`、`constants.ts`
  - [x] SubTask 3.2: 新建 `views/stocks/chart/` 纯函数模块（utils/timeshare/minute/daily/dailyOverlays）
  - [x] SubTask 3.3: 新建 `views/stocks/components/` 展示组件（MarketStrip、StockSearch、TerminalToolbar、StockChartPanel、CompareToolbar、TerminalStatusBar、IntradayDialog、DataStatusDrawer、PositionSidebar、PicksSidebar、TradeDialog、ThemeSidebar）
  - [x] SubTask 3.4: 单组件专用逻辑内联到组件 script：市场条、数据状态、今日强势、图表叠加、主线分组
  - [x] SubTask 3.5: 仅保留被多数组件共享的 `useStockSearch`、`useStockDetail`、`useIntraday`、`useTrading`
  - [x] SubTask 3.6: 模块样式迁入对应组件，`stocks.vue` 壳层只保留布局样式
  - [x] SubTask 3.7: `npm run build` 通过；浏览器验证搜索、600519 选股、5 分 K 正常，控制台无报错

- [x] Task 4: 按新标准拆分驾驶舱页面
  - [x] SubTask 4.1: 新建 `views/cockpit/components/` 面板组件
  - [x] SubTask 4.2: 盘中实时、赚钱效应、主线与双龙逻辑内联到对应面板组件
  - [x] SubTask 4.3: 仅保留共享的 `useCockpitPage`
  - [x] SubTask 4.4: 面板样式迁入对应组件，删除 `intraday.less`、`theme.less`、`theme-cycle.less`、`anchor.less`
  - [x] SubTask 4.5: 浏览器验证今日驾驶舱/当天复盘切换正常，控制台无报错

- [x] Task 5: 命名与 Less 规范清理
  - [x] SubTask 5.1: 路由页面改为「小写目录 + index.vue」：`views/stocks/index.vue`、`views/cockpit/index.vue`、`views/portfolio/index.vue`、`views/learn/index.vue`、`views/backtest/index.vue`；组件保持大驼峰
  - [x] SubTask 5.2: 更新 `router.ts` 及所有旧路径引用
  - [x] SubTask 5.3: 清除所有 `&-` / `&__` 拼接类名，改为完整类名
  - [x] SubTask 5.4: `main.less` 仅保留 `base.less` 与 `components.less`，模块 partial 已删除

- [x] Task 6: 统一验证
  - [x] SubTask 6.1: 执行 `python -m pytest -q --no-testmon`，564 个用例全量执行，退出码 0
  - [x] SubTask 6.2: 增量测试命令可用，修改源码只选中受影响用例
  - [x] SubTask 6.3: `npm run build` 通过
  - [x] SubTask 6.4: 股票终端与驾驶舱浏览器回归通过（1920×1080 及窄屏均无报错）
  - [x] SubTask 6.5: 确认 `web/src` 无 `&-` 残留、无已删除 composable 引用、路由页面已按目录 index.vue 组织且 5 条路由浏览器验证通过

# Task Dependencies

- Task 3 依赖 Task 2
- Task 4 依赖 Task 2
- Task 5 依赖 Task 3、Task 4
- Task 6 依赖 Task 1、Task 3、Task 4、Task 5
