# Checklist

## Python 增量测试

- [x] `pytest-testmon>=2.2.0` 已加入 `pyproject.toml` 的 dev 依赖与 `requirements.txt`
- [x] `.testmondata` 及兼容名已加入 `.gitignore`
- [x] `README.md` 记录增量命令 `python -m pytest -q --testmon` 与全量命令 `python -m pytest -q --no-testmon`
- [x] `README.md` 说明首次建立基线、修改 YAML/data 不被增量识别、发布前必须全量
- [x] 首次 `--testmon` 执行 564 个用例并全部通过，生成基线
- [x] 无代码变更时再次 `--testmon`，选中 0 个用例并正常退出
- [x] 修改 `src/qd/chan/analysis.py` 后 `--testmon` 只选中 7 个用例且通过，临时修改已还原
- [x] `python -m pytest -q --no-testmon` 全量 564 个用例执行，退出码 0

## Less 基础设施

- [x] `web/package.json` 包含 `less` 4.9.1，锁文件已同步
- [x] `web/vite.config.ts` 配置 `@` 别名与 Less `additionalData`
- [x] `web/tsconfig.json` 同步 `@/*` paths
- [x] `variables.less` 仅含变量、`mixins.less` 仅含 mixin
- [x] `main.less` 仅引入 `base.less` 与 `components.less`
- [x] `main.ts` 引入 `./styles/main.less`，旧 `main.css` 已删除
- [x] 业务模块 partial（stock-terminal/theme/theme-cycle/anchor/intraday）已迁入组件或删除
- [x] `npm run build` 通过，无 Less 语法错误

## 模块内聚与 use 边界

- [x] 股票终端的市场条、数据状态、今日强势、图表叠加、主线分组逻辑直接写在对应组件 script 中
- [x] 股票终端仅保留 `useStockSearch`、`useStockDetail`、`useIntraday`、`useTrading` 四个共享 composable
- [x] 驾驶舱仅保留 `useCockpitPage`，盘中实时/赚钱效应/主线逻辑已内联到面板组件
- [x] 被删除的 composable 无残留引用
- [x] 每个模块样式写在自身组件 `<style scoped lang="less">` 中，壳层只保留页级布局样式

## 命名与 Less 规范

- [x] 路由页面以「小写目录 + index.vue」组织：`views/stocks/index.vue`、`views/cockpit/index.vue`、`views/portfolio/index.vue`、`views/learn/index.vue`、`views/backtest/index.vue`
- [x] 组件文件保持大驼峰：`StockChartPanel.vue`、`ThemeSidebar.vue`、`IntradayPanel.vue` 等
- [x] `Review.vue` 作为被复用组件保持大驼峰
- [x] `router.ts` 与所有旧路径引用已更新
- [x] `web/src` 中已无 `&-` / `&__` 拼接类名
- [x] 全局 LESS 中重复面板/按钮/徽标/数字声明使用 mixin

## 页面回归

- [x] 股票终端首屏显示市场条、主线分组、工具栏、图表区
- [x] 搜索 600519 后顶部报价与 K 线正常；5 分 K 切换正常；控制台无报错
- [x] 驾驶舱指数条、情绪阶段、盘中实时、赚钱效应、主线与双龙、题材梯队、锚定面板正常（含空态）
- [x] 今日驾驶舱 / 当天复盘切换正常，控制台无报错
- [x] `/stocks` 仍为全屏路由，隐藏全局侧边导航与顶栏
- [x] 窄屏下主线分组自动收起，可手动展开

## 总体

- [x] 路由、后端接口路径与请求参数未发生变化
- [x] `npm run build` 通过且产物输出到 `web/dist`
- [x] 增量测试命令可用且只选择受影响用例
