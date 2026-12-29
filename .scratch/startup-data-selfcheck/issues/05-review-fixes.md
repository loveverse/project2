# 05 代码审查修复

Status: resolved
Blocked by: 01, 02, 03, 04

## 目标

修掉两轴审查里成立的问题，重点是三条结构性缺陷：日历缺口短路导致自检永久空转、进程重启后残留 `running` 让自检被静默跳过、`partial` 语义不可达。

## 必修（结构性）

1. **日历缺口短路**：`detect_gaps` 的候选日只来自 `trade_calendar`，日历本身没覆盖目标日时不会产生缺口信号，`run_startup_sync` 直接 `done/"无缺口"`，日历步骤永不执行（跨年或长期停机后永不自愈）。修法：`run_startup_sync` 先执行日历步骤（仅当 `target` 不在 `trade_calendar`），**再**重算 `detect_gaps`，无缺口早退放到日历步骤之后；日历结果照常记入 `steps`。
2. **残留锁**：`claim_startup_lock` 的 6 小时窗口让进程重启后被 kill 的 `running` 挡住新一轮自检。改为：DB 状态为 `running` 但本进程没有同 id 的活任务（`jobs.get("startup_sync")`）→ 视为中断，直接重新占位并记 message“上次自检中断，重新开始”；有活任务才拒绝。函数签名加 `live_job: bool = False`，两个调用点（`app.py` lifespan、`POST /api/data/sync` 的 `scope=startup`）传 `jobs.get("startup_sync") is not None`。删掉 6 小时窗口及相关常量。
3. **占位回滚**：新增 `release_startup_lock(db, status="failed", message="启动自检提交失败")`；`jobs.submit` 抛错时调用，避免 DB 永久卡在 `running`。
4. **`partial` 可信**：跑完所有步骤后重新 `detect_gaps`；仍有缺口 → `status="partial"`，message 带剩余缺口（缺失交易日数、缺失因子对数、派生缺日数）；步骤返回值里出现嵌套 `error`（如题材链路子步骤失败）也算失败。

## 必修（口径回归）

5. **涨停原因顺序归位**：`_theme_v2_chain` 加 `with_reason: bool = True`；启动自检恢复独立的 `limit_reason` 步骤（顺序：日历 → 股票列表 → 日线 → 复权因子 → 指数 → 情绪池 → 涨停原因 → 派生特征 → 题材链路 → 次日计划），调用链时传 `with_reason=False`，避免同区间拉两次 THS。
6. **单日回归**：`_theme_v2_chain` 在 `start == end` 时沿用旧的 `sync_limit_reason(db, cfg, date=start, ...)`，只有区间时才用 `start=/end=`（`_target_dates` 会按 `trade_calendar` 过滤，单日不在日历里会静默返回空）。
7. **停止写态**：`POST /api/data/startup-sync/stop` 除进程内取消标记外，把 `cancel_requested: true` 落进 `sync_state`（保留其它字段）。
8. **409 带状态**：`scope=startup` 已被占用时 `HTTPException(409, detail={"message": "...", "startup_sync": <当前状态>})`。

## 必修（可读性与规范）

9. 步骤展示文案中文化：内部 key 不变，`_state` 里的 message 用中文标签（日历/股票列表/日线/复权因子/指数/情绪池/涨停原因/派生特征/题材链路/次日计划），不要出现“开始 adj_factors”“daily 完成”。
10. 术语：本分支新增/改动的行里裸用的“因子”改成“复权因子”（如 `history_sync.py` 新增日志与 `"message": f"因子完成…"`、`startup_sync.py` 注释）。`GLOSSARY.md` 明确避免裸用。
11. `_missing_factor_stats` 里 `first != first` 的 NaN 判断改用 `pd.isna`。
12. `factor_min_date` 目前在日志里体现一次（“复权因子缺口最早 …”），避免成为无用字段。
13. `dev.ps1`：`$env:QD_STARTUP_SYNC='0'` 只在拉起后端期间生效，启动后立即恢复（`Remove-Item Env:QD_STARTUP_SYNC`），`-BackendOnly` 分支同样处理。

## 文档同步

14. `GLOSSARY.md` 的**启动自检**定义补上“次日计划”，并写明涨停原因是独立一步。
15. `docs/adr/0001-startup-data-selfcheck.md` 补一句：进程重启后遗留的 `running` 视为中断并重新自检（与 `backtest_runs` 遗留清理同源）。
16. `issues/01-startup-sync-core.md` 的 `## Comments` 补记 `min_date` 语义拆分与 `factor_min_date`。

## 不做

- 前端轮询骨架与 `startupPct`/`jobStatusClass` 的去重（judgement call，留待后续重构）。
- `sync_history` 返回 `int | dict` 的类型统一（改动面大，收益低）。
- 真实全流程实跑（需重启本机后端占用写锁，交由用户验收）。

## 验收

```
cd c:\D\study\full-stack\project2\server
.\.venv\Scripts\python.exe -m pytest tests/test_startup_sync.py tests/test_scheduler_theme_chain.py tests/test_data_coverage.py tests/test_history_sync.py tests/test_adj_factors.py tests/test_api.py -q
```
全绿；新增用例覆盖：日历未覆盖目标日 → 先补日历再判缺口；`live_job=False` 时残留 `running` 可重新占位；跑完仍有缺口 → `partial`；`with_reason=False` 时题材链路不再拉涨停原因；区间/单日两种 `sync_limit_reason` 调用形态。

## Comments

- 1–16 条全部落地；`run_startup_sync` 回到 10 步（日历 → 股票列表 → 日线 → 复权因子 → 指数 → 情绪池 → 涨停原因 → 派生特征 → 题材链路 → 次日计划），日历步骤先跑并重算缺口，早退挪到日历之后。
- `claim_startup_lock(db, live_job=False)`：只有本进程存在同名活任务才拒绝；DB 残留 `running` 按中断处理并重新占位，`LOCK_HOURS` 与 6 小时窗口删除。两个调用点传 `jobs.get("startup_sync") is not None`，并为 `jobs.submit` 失败加了 `release_startup_lock` 回滚。
- 跑完重扫缺口 + 收集嵌套 `error`：仍有缺口或子步骤失败 → `partial`，message 形如“仍有 12 个交易日缺口、345 个复权因子缺口”。
- `_theme_v2_chain(..., with_reason=True)`：启动自检传 `False` 避免重复拉 THS；`start == end` 用 `date=`、区间用 `start=/end=`，修复单日不在日历时涨停原因静默为空。
- stop 端点落库 `cancel_requested`；`scope=startup` 占用时 409 带当前状态；步骤文案中文化；术语统一为“复权因子”；`dev.ps1` 环境变量只在拉起后端期间生效。
- 验证：`pytest tests/test_startup_sync.py tests/test_scheduler_theme_chain.py tests/test_data_coverage.py tests/test_history_sync.py tests/test_adj_factors.py tests/test_api.py` → 46 passed。
- 未做（judgement call，留待后续）：前端轮询骨架与徽标映射去重、`sync_history` 返回类型统一。
