# 04 回归与端到端验证

Status: resolved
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

## Comments

- 回归：`pytest tests/test_startup_sync.py tests/test_scheduler_theme_chain.py tests/test_data_coverage.py tests/test_history_sync.py tests/test_adj_factors.py tests/test_api.py` → 38 passed（exit 0）。
- 全量：`pytest -q` → 866 passed，无失败。
- 真实库只读检测（`detect_gaps` 直连 `data/qd.duckdb`）：`target=2026-12-29`、`daily_days=29`（2026-11-16~12-28）、`factor_missing_pairs=21643`、`feature_days=34`、`min_date=2026-11-09`。
- 发现并修正一个设计缺陷：因子缺口最早的 (股票,交易日) 在 2023-01-03，原实现让它决定区间步骤起点，会把特征/题材重算拖回三年。现拆成 `min_date`（只取日线与派生表缺口）与 `factor_min_date`（因子缺口），只有因子缺口时区间步骤退化到目标日单日；新增用例 `test_detect_gaps_factor_gap_does_not_drag_span_start`。
- 上游连通性：单只票 2026-12-10 日线拉取成功（akshare 失败自动回退新浪），证明缺口日可补。
- 未完成：真实全流程自检与浏览器实测——本机 8000 端口已有旧代码后端占用 DuckDB 写锁，需重启 `pnpm run dev` 才能实跑；重启后按 spec 验收标准 1~4 观察 `/api/health` 与抽屉即可。
