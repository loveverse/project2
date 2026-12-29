# 01 后端核心：缺口检测与启动自检执行器

Status: resolved

## 目标

新增 `server/qd/sync/startup_sync.py`，提供缺口检测与顺序回补，供 API 与 lifespan 调用；同时让 `scheduler._theme_v2_chain` 支持区间，避免逐日重建。

## 契约

### `detect_gaps(db, cfg) -> dict`

返回：

```
{
  "target": "2026-12-29",        # latest_trade_date(calendar)
  "daily_days": [...],           # 整日缺失或覆盖率 <99% 的交易日（升序）
  "factor_missing_pairs": 21643, # daily_bars 有、adj_factors 无或 quality='failed' 的 (code,date) 对数
  "feature_days": [...],         # market_daily/stock_daily_features/theme_strength_daily 在日历内缺日
  "min_date": "2026-11-16",      # 上述缺口最早日期，无缺口为 ""
  "has_gap": true,
}
```

要求：

- 窗口固定 `2023-01-01` → `target`，可被 `cfg["startup_sync"]["start"]` 覆盖。
- 日线覆盖率口径复用 `qd/api/routes_data.py` 的 `_coverage_report`（分母按上市/退市日过滤，阈值 0.99），不要另写一套。
- `target` 用 `qd/sync/daily_sync.py:latest_trade_date(calendar)`，不要直接取日历上界（日历含未来日期）。
- 只读查询，不写库；无 `daily_bars` 表或空库时返回 `has_gap=True` 且 `min_date=start`（交给后续步骤建库）。

### `run_startup_sync(db, cfg, progress=None, should_stop=None) -> dict`

固定顺序，逐步入 `progress({stage, done, total, message})`：

1. `calendar`：仅当 `target` 不在 `trade_calendar` 时 `sync_calendar`（区间 2020-01-01~当年末）
2. `basic`：`stock_basic` 为空或 `sync_state['basic_sync']` 距今超 1 天时 `sync_basic`
3. `daily`：`sync_history(start, target)`，完成后对 `target` 调 `repair_day_gaps`
4. `adj_factors`：`sync_adj_factors(start, target)`（内部已按缺失对取数）
5. `indices`：`sync_indices(min(缺口日, target), target)`
6. `pools`：`sync_pools_range(min(缺口日, target), target)`
7. `limit_reason`：`sync_limit_reason(db, cfg, start=min(缺口日), end=target, force=True)`
8. `features`：`build_features(db, cfg, start=min(缺口日), end=target)`
9. `theme_chain`：`scheduler._theme_v2_chain(db, cfg, start=min(缺口日), end=target)`
10. `plan`：`make_plan(db, cfg, target, write=True)`

要求：

- 每步独立 try/except：失败写 `{"stage": name, "error": "..."}` 到结果并继续；任一步失败 → 整轮 `status="partial"`。
- `should_stop()` 为真时在步骤/批次之间返回 `status="cancelled"`，已写入数据保留。
- 结果同时写 `sync_state['startup_sync']`，JSON 含 `status/stage/done/total/message/started_at/finished_at/error`。
- 返回 `{"status", "target", "steps": {name: result}, "gap": detect_gaps 结果, "started_at", "finished_at"}`。
- 无缺口：直接写 `status="done"`、`message="无缺口"` 并返回，不执行任何网络步骤。

### 单飞

- `claim_startup_lock(db) -> bool`：`sync_state['startup_sync']` 状态为 `running` 且 `started_at` 在 6 小时内 → 拒绝；否则写入 `running` 占位并返回 True。
- 提供 `startup_sync_state(db) -> dict` 读取当前状态（无记录返回 `{"status": "idle"}`）。

### `scheduler._theme_v2_chain` 区间化

签名改为 `_theme_v2_chain(db, cfg, start, end=None)`；`end` 缺省等于 `start`，把 `(start, end)` 透传给 10 个步骤函数。现有单日调用行为不变。

## 验收

- `tests/test_startup_sync.py` 新增用例：整日缺失、覆盖率 98% 判缺、因子缺失对计数、派生表缺日、无缺口快速结束、单步失败产出 `partial`、`should_stop` 产出 `cancelled`、单飞重复触发被拒。
- 所有用例用 monkeypatch 替换网络函数，不得真实联网。
## Comments

- 实现落在 `server/qd/sync/startup_sync.py`，9 步而非 10 步：`limit_reason` 不单独成步，由 `_theme_v2_chain` 第一步负责，避免同区间重复拉两遍 THS。（05 审查已翻回 10 步：`limit_reason` 恢复独立一步，启动自检以 `with_reason=False` 调链路。）
- 取消粒度按 Q11 下沉到批次：`sync_history` / `sync_adj_factors` / `sync_pools_range` 新增可选 `should_stop`，批次间检查；`sync_history` 被停止时返回 `{"written", "stopped": True}`（不传参数时仍返回 int）。
- 长步骤通过 `_sub_progress` 把批次级进度转成 `{stage, done, total, message}` 上报，抽屉能看到“日线 批次 3/55”。
- `min_date` 语义拆分：`min_date` 只取日线缺口日与派生缺日的最早日（复权因子是 `(股票, 交易日)` 级缺口，不能把区间起点拖回 2023 年），复权因子缺口最早日期单独放在 `factor_min_date`，用于日志提示“复权因子缺口最早 …”。
- 验证：`pytest tests/test_startup_sync.py tests/test_scheduler_theme_chain.py tests/test_history_sync.py tests/test_adj_factors.py tests/test_data_coverage.py` → 28 passed。

