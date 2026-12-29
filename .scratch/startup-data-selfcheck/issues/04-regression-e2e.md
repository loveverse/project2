# 04 回归与端到端验证

Status: ready-for-agent
Blocked by: 02, 03

## 目标

确认新链路不破坏既有同步与题材链路，并在真实库上验证缺口能被补齐。

## 步骤

1. 回归：`pytest tests/test_startup_sync.py tests/test_scheduler_theme_chain.py tests/test_data_coverage.py tests/test_history_sync.py tests/test_adj_factors.py tests/test_api.py` 全绿。
2. 全量：`pytest` 全绿（增量已被改动影响时用全量）。
3. 手工端到端：
   - `pnpm run dev`，观察 `.dev/backend.log` 中启动自检日志顺序与阶段推进；
   - `GET /api/health` 与 `GET /api/data/startup-sync` 状态推进到 `done`/`partial`；
   - 抽查 `daily_bars`、`adj_factors`、`market_daily`、`theme_strength_daily` 最新日期是否推进到目标日；
   - 自检运行期间打开个股页，确认页面仍可响应（允许短暂变慢）。
4. 无缺口复测：再次启动后端，确认 1 秒内 `done` 且无网络请求（日志无拉取记录）。
5. 把结果写回本 ticket 的 `## Comments`。

## 验收

- 上述命令与抽查全部通过，或明确记录未通过项与原因。
