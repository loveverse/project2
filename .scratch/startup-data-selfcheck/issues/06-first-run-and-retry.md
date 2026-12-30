# 06 真实首跑结论与批次重试

Status: resolved
Blocked by: 05

## 背景

2026-12-29 22:13 由 `dev.ps1` 拉起的后端实际跑完了第一轮启动自检（12-30 12:06 结束），
`GET /api/data/startup-sync` 返回：

```
status=partial, stage=plan, done=10/10,
message="仍有5947 个复权因子缺口"
```

`detect_gaps` 复核（修复前）：`daily_days=29→0`、`feature_days=34→0`、`factor_missing_pairs=21643→5947`。
即日线、派生特征、题材链路、次日计划全部补齐，只剩复权因子。

## 两个问题

1. **批次整体失败被吞掉且不重试**：5947 个缺口里 5946 个是 `920xxx`（北交所新代码段），
   覆盖 32 个交易日。实测 `akshare_history.adj_factors(["920037"], ...)` 现在能返回 21 行，
   说明上游有数据，是那一轮某批整体失败后被记成 `quality='failed'`，
   而 spec 约定的“批次重试 1 次”当时并未实现，于是一整轮 13 小时只能以 `partial` 收尾。
2. **非交易日脏日线被算作缺口**：剩下 1 个缺口是 `000657 / 2023-12-31`（周日）的脏日线，
   上游不可能给出该日复权因子，会让每轮自检永远 `partial`。

## 修复

- `qd/sync/history_sync.py` 新增 `_fetch_with_retry(pull, label, retry_empty=False)`：
  批次异常立即重试一次（隔 1 秒），仍失败才返回空表；`retry_empty=True` 仅用于复权因子
  （新浪复权接口偶发整批返空而无异常），日线整批为空多为停牌，重试无意义。
  四个调用点全部改用：日线 AkShare 批次、日线 Baostock 兜底批次、复权因子 AkShare 批次、
  复权因子 Baostock 兜底批次。
- `qd/sync/startup_sync._missing_factor_stats` 只统计 `trade_calendar` 内的日期，
  非交易日脏数据不再计入缺口。

## 验收

- 新增用例：`test_sync_history_retries_batch_once_on_failure`、
  `test_sync_adj_factors_retries_batch_once`、`test_detect_gaps_ignores_factor_gap_on_non_trading_day`。
- `pytest tests/test_startup_sync.py tests/test_history_sync.py tests/test_adj_factors.py tests/test_scheduler_theme_chain.py tests/test_data_coverage.py tests/test_api.py` → 49 passed。
- 真实库复核：`daily_days=0`、`feature_days=0`、`factor_missing_pairs=5946`（全部为 920 段，下一轮会重试）。

## Comments

- 剩余 5946 个 920 段复权因子缺口属正常可补缺口：下次启动自检会按缺失对重试，带批次重试后预计收敛。
- 顺手处理：占用 8000 端口的遗留 `qd serve`（父进程已退出、`.dev/pids.json` 已不存在，`dev:stop` 杀不掉）已手动终止。
