# 02 接线：lifespan 后台启动、API 与配置开关

Status: ready-for-agent
Blocked by: 01

## 目标

把启动自检接进后端启动流程与数据 API，并加上配置开关与脚本透传。

## 改动

### `server/qd/api/app.py` lifespan

- 调度器启动之后，若 `cfg["startup_sync"]["enabled"]` 为真且环境变量 `QD_STARTUP_SYNC` 不为 `"0"/"false"/"off"`：
  - `qd.sync.startup_sync.claim_startup_lock(db)` 成功才 `jobs.submit("startup_sync", "startup_sync", runner)` 后台执行；
  - 失败（已有任务运行）只记 info 日志。
- 任何异常都不得阻断 API 启动（try/except 包住）。
- `/api/health` 返回体新增 `startup_sync` 字段，内容为 `startup_sync_state(db)`。

### `server/qd/api/routes_data.py`

- `POST /api/data/sync` 新增 `scope == "startup"`：先 `claim_startup_lock`，成功则复用 `_start_data_job` 起后台任务（job_id 固定 `startup_sync`，`kind="data_startup"`），失败返回 409 与当前状态。
- `GET /api/data/startup-sync`：返回 `startup_sync_state(db)`。
- `POST /api/data/startup-sync/stop`：置取消标记（进程内 `jobs.request_cancel("startup_sync")` + `sync_state` 里写 `cancel_requested`），返回是否受理。
- `GET /api/data/status` 的返回体新增 `startup_sync` 字段（供抽屉直接读）。

### 配置与脚本

- `server/config/settings.yaml` 新增：

```yaml
startup_sync:
  enabled: true
  start: "2023-01-01"
  workers: 8
  batch_codes: 100
```

- `dev.ps1` 新增 `[switch]$SkipStartupSync`，为真时以环境变量 `QD_STARTUP_SYNC=0` 拉起后端（`Start-Process` 需带环境变量，`$env:QD_STARTUP_SYNC='0'` 后再启动，启动后恢复）；帮助文本补一行。

## 验收

- `tests/test_api.py` 或新增用例覆盖：`GET /api/data/startup-sync` 返回 idle；`POST /api/data/sync {scope:"startup"}` 在已有 running 时返回 409；`/api/health` 含 `startup_sync` 键。
- 手工验证：`pnpm run dev` 启动后端后 `.dev/backend.log` 出现启动自检日志，`curl /api/health` 可见状态。
- `pytest tests/test_api.py tests/test_startup_sync.py` 通过。
