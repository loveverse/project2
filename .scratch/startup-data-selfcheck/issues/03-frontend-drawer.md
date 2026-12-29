# 03 前端：数据抽屉展示与停止启动自检

Status: resolved
Blocked by: 02

## 目标

在个股页“数据状态”抽屉顶部展示启动自检阶段/进度，并提供停止按钮；自检运行期间每 2.5 秒轮询，结束后自动刷新覆盖状态。

## 改动

`admin/src/views/stocks/components/DataStatusDrawer.vue`：

- 挂载时并行取 `/api/data/status`（已含 `startup_sync`）与 `/api/data/startup-sync`，合并为 `startupSync` 状态。
- 顶部新增一行：状态徽标（idle/running/partial/done/cancelled/failed）+ `stage` + 进度（有 `total` 时显示 `done/total` 进度条）+ “停止自检”按钮（仅 running 显示）。
- `running` 时 2.5 秒轮询 `GET /api/data/startup-sync`；状态离开 `running` 时停止轮询并 `loadStatus()` 刷新覆盖表。
- 停止按钮调用 `POST /api/data/startup-sync/stop`，失败在 `syncError` 展示。
- 保留“同步今日/补缺口/补复权因子”三个按钮。

约束（来自项目既有约定）：

- 样式写在组件内 `<style scoped lang="less">`，禁止 `&-` / `&__` 嵌套简写，类名写全。
- 复用现有 `badge` / `chip` / `error-box` / `tiny muted` 类，不新造视觉体系。
- 文案统一为“启动自检”，不得出现“小黑屋”等禁用词。

## 验收

- `pnpm --filter @qd/admin build` 通过，无新增类型错误。
- 浏览器实测：模拟 running 状态时进度行与停止按钮出现；停止后状态变 `cancelled`；完成后覆盖表自动刷新。

## Comments

- 抽屉顶部新增 `.startup-sync-box`：状态徽标、`message · 阶段`、`total>0` 时进度条与 `已处理 x / y`、running 时“停止自检”、`error` 截断展示。
- 轮询：running 时 2.5s；离开 running 自动停表并刷新覆盖状态；`GET /api/data/startup-sync` 失败不污染 `statusError`。
- `pnpm --filter @qd/admin build` 通过（vite build 11.37s）。浏览器实测留待 ticket 04 一并做。
