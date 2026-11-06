# Python 增量测试与前端模块化重构 Spec

## Why

当前 Python 测试共 61 个文件、564 个用例，`pytest -q` 每次都会全量收集并执行，迭代反馈慢。前端 `Stocks.vue` 已达 4347 行 / 141KB，`Cockpit.vue` 1510 行 / 64KB，数据请求、图表配置、交互状态与样式混在单文件中，后续修改成本高；全局样式集中在 797 行 `main.css`，页面内还有近千行 `<style scoped>`，重复选择器和重复声明较多，缺少变量/混入复用。

## What Changes

- 引入 `pytest-testmon`，新增「只跑受本次代码变更影响用例」的增量测试命令，同时保留全量命令作为发布前校验。
- 将 `views/stocks/index.vue` 拆分为「页面壳 + 少量共享组合式函数 + 展示组件 + 图表纯函数」，单组件逻辑内聚到组件自身。
- 将 `views/cockpit/index.vue` 按面板拆分为展示组件，面板数据逻辑直接写在组件内，仅保留共享的页面核心 composable。
- 引入 Less：新增 `less` 依赖，`main.css` 拆分为按模块组织的 Less partials，页面 `<style scoped>` 改用 `lang="less"` 并使用嵌套与 mixin 复用。
- 明确模块内聚标准：单组件专用逻辑直接写在组件 `<script setup>`，只有多组件共享的状态才封装为 `use`；模块样式写在组件自身 `<style scoped>`。
- Less 中禁止使用 `&-` / `&__` 拼接类名，必须写完整类名，便于定位与追加样式。
- 路由页面以「小写目录 + `index.vue`」组织（如 `views/stocks/index.vue`、`views/cockpit/index.vue`），让页面与其组件、composable 形成一个整体；组件文件使用大驼峰（如 `StockChartPanel.vue`）。
- 保持路由、后端接口、DOM 类名、CSS 变量和交互行为不变，不产生 **BREAKING** 变更。

## Impact

- Affected specs：
  - 股票全屏终端（`build-fullscreen-stock-chan-terminal`）
  - 今日驾驶舱与复盘（`make-stock-terminal-main-workbench`、`build-theme-cycle-and-rotation`）
  - 工程测试流程（无既有 spec，本次新增）
- Affected code：
  - 后端工程配置：`pyproject.toml`、`requirements.txt`、`.gitignore`、`README.md`
  - 前端工程配置：`web/package.json`、`web/package-lock.json`、`web/vite.config.ts`、`web/tsconfig.json`、`web/src/main.ts`
  - 前端样式：`web/src/styles/main.css` → `web/src/styles/main.less` 及 partials、`web/src/styles/less/*`
  - 前端页面：`web/src/views/Stocks.vue`、`web/src/views/Cockpit.vue`
  - 新增目录：`web/src/views/stocks/*`、`web/src/views/cockpit/*`

## ADDED Requirements

### Requirement: Python 增量测试

系统 SHALL 支持基于代码变更范围选择测试用例，只执行受本次修改影响的测试，同时保留全量执行能力。

- 开发依赖新增 `pytest-testmon`，并同步写入 `requirements.txt`。
- 增量命令为 `python -m pytest -q --testmon`；全量命令为 `python -m pytest -q --no-testmon`。
- 增量运行数据文件默认位于仓库根目录（`pytest-testmon 2.2.0` 实际为 `.testmondata`），必须加入 `.gitignore`。
- 首次运行或数据文件被删除时，增量命令 SHALL 自动执行全量并建立依赖基线。
- 增量能力仅跟踪 Python 源码执行覆盖；修改 `config/*.yaml`、`data/` 数据或新增文件不会被自动识别，发布前必须执行一次全量。
- `pyproject.toml` 中现有 `addopts = "-q"` 保持不默认启用 testmon，避免 CI 或首次环境出现隐式选择行为。

#### Scenario: 首次建立基线

- **WHEN** 仓库中不存在 `.testmondata`，执行 `python -m pytest -q --testmon`
- **THEN** 564 个用例全部执行，全部通过，并生成 `.testmondata` 基线

#### Scenario: 仅修改单个后端模块

- **WHEN** 只修改 `src/qd/chan/` 下某个模块，执行 `python -m pytest -q --testmon`
- **THEN** 只执行覆盖该模块的测试子集，选中用例数小于 564，且全部通过

#### Scenario: 无代码变更

- **WHEN** 源码与上次增量运行完全一致，执行 `python -m pytest -q --testmon`
- **THEN** 选中用例数为 0 或仅少量必跑用例，命令正常退出且不报错

#### Scenario: 发布前全量校验

- **WHEN** 执行 `python -m pytest -q --no-testmon`
- **THEN** 564 个用例全部执行，结果与当前基线一致

### Requirement: 股票终端页面模块化

系统 SHALL 将 `views/stocks/index.vue` 拆分为职责单一的模块，拆分后单文件不超过 400 行（图表配置构建器如超限，按日线/分时/分钟 K 再拆为多个纯函数文件）。

- 页面壳 `views/stocks/index.vue` 只负责组合模块、传递 props/emits 和页面级布局。
- 单组件专用逻辑（市场条、数据状态、今日强势、图表叠加、主线分组）直接写在对应组件的 `<script setup>` 中；只有搜索、个股详情/K 线、分时分钟 K、交易这类被多数组件共享的状态才保留 `use` 封装。
- 模块样式写在组件自身 `<style scoped lang="less">` 中，不放入全局 partial。
- 可复用 UI 区域拆为 `web/src/views/stocks/components/` 下的展示组件。
- 类型、常量、图表 option 构建函数拆为 `types.ts`、`constants.ts`、`chart/` 下的纯函数模块。
- 拆分后页面行为、接口路径、DOM 类名与当前完全一致。

#### Scenario: 股票终端功能保持不变

- **WHEN** 打开 `/#/stocks`，依次执行搜索、选中个股、切换日 K/分时/5 分 K、切换复权、开关缠论笔/段/中枢/信号
- **THEN** 所有面板正常渲染，图表数据与拆分前一致，浏览器控制台无报错

#### Scenario: 侧栏与交易流程保持不变

- **WHEN** 展开/收起主线分组、打开持仓面板、打开买入/卖出弹窗、打开分时弹窗、打开数据状态抽屉、展开叠加控制条
- **THEN** 交互、请求与展示结果与拆分前一致

#### Scenario: 文件规模受控

- **WHEN** 检查拆分后的 `Stocks.vue` 及 `web/src/views/stocks/` 下所有新文件
- **THEN** 每个文件不超过 400 行，且不存在跨文件循环依赖

### Requirement: 驾驶舱页面模块化

系统 SHALL 将 `views/cockpit/index.vue` 按业务面板拆分为展示组件，拆分后单文件不超过 400 行。

- 盘中实时、赚钱效应、主线与双龙、题材梯队、锚定面板、指数条分别拆为组件。
- 各面板的数据加载、定时刷新与错误处理直接写在对应面板组件的 `<script setup>`；只有被多数面板共享的页面核心数据保留 `useCockpitPage`。
- 各面板样式写在组件自身 scoped 样式中。
- `今日驾驶舱 / 当天复盘` 标签切换与 `Review.vue` 复用逻辑保持不变。

#### Scenario: 驾驶舱两个标签页正常

- **WHEN** 打开 `/#/cockpit`，在「今日驾驶舱」与「当天复盘」之间切换
- **THEN** 两个标签页均正常渲染，复盘页内容与拆分前一致

#### Scenario: 各面板数据正常

- **WHEN** 后端可用时打开驾驶舱
- **THEN** 指数条、情绪阶段、盘中实时、赚钱效应、主线与双龙、题材梯队、锚定面板均能加载或展示正确的空态，控制台无报错

### Requirement: Less 样式体系

系统 SHALL 引入 Less 作为样式预处理方案，并用嵌套与 mixin 消除重复的父选择器书写。

- `web/package.json` 开发依赖新增 `less`，安装后无需额外 Vite 插件。
- 新增 `web/src/styles/less/variables.less`（仅 Less 变量，不输出 CSS）与 `web/src/styles/less/mixins.less`（仅 mixin，不输出 CSS）。
- `main.css` 拆为 `main.less` 入口 + `base.less`（全局布局）+ `components.less`（跨页面通用组件）；各业务模块样式迁入对应组件，不再长期保留 `stock-terminal.less`、`theme.less`、`theme-cycle.less`、`anchor.less`、`intraday.less` 等模块 partial。
- 页面与组件样式使用 `<style scoped lang="less">`，通过嵌套组织 hover/active/disabled/子元素/媒体查询，通过 mixin 复用面板、表格数字、单行省略等重复声明。
- Less 中禁止 `&-` / `&__` 拼接类名，必须写完整类名（如 `.panel-head`），伪类 `&:hover` 可保留。
- CSS 变量（`:root` 中的主题变量）和现有类名保持不变，避免运行时主题和既有选择器失效。
- Vite 配置 `@` 指向 `web/src`，并通过 `css.preprocessorOptions.less.additionalData` 自动注入变量与 mixin；`tsconfig.json` 同步 `paths`。

#### Scenario: 构建通过

- **WHEN** 在 `web` 目录执行 `npm run build`
- **THEN** 构建成功，无 Less 语法错误，产物正常生成

#### Scenario: 样式无回归

- **WHEN** 分别在 1920×1080、1280×800、900px 宽度下浏览股票终端与驾驶舱
- **THEN** 布局、颜色、字号、间距、响应式断点表现与改造前一致，页面无横向溢出或元素错位

#### Scenario: 样式复用可读性

- **WHEN** 查看任一拆分后的组件样式或 `styles/less/mixins.less`
- **THEN** 重复的面板/徽标/按钮/数字样式以 mixin 或嵌套形式复用，不再大量重复书写完整父选择器

## MODIFIED Requirements

### Requirement: 测试命令文档

`README.md` 的「常用命令」SHALL 同时给出增量测试与全量测试命令，并说明首次运行会建立基线、发布前需全量、修改 YAML/数据不会被增量识别。

### Requirement: 前端构建命令

`npm run build` SHALL 在 Less 迁移后继续作为前端唯一构建校验命令，构建产物仍输出到 `web/dist`。

## REMOVED Requirements

无。
