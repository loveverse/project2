# QD 短线工作台

面向 A 股短线情绪周期研究、选股与回测的一体化工作台。目标是用「市场情绪周期 + 板块周期/轮动 + 龙头/补涨/二波 + 严格风控」构建一套可回测、可解释、可迭代的短线抓龙头系统。

## 当前阶段（2026-11-03）

已完成：数据底座、全市场情绪八阶段、四策略 + 共振闸门、T+1 回测、持仓建议、竞价微调、全屏个股缠论终端、板块六阶段周期与轮动研究底座、**盘中实时快照与当日数据闭环（Phase 2）**。

Phase 2 已交付的能力：

- 交易时段每 3 分钟抓取全 A 实时快照，集合竞价与午休自动跳过；10:00 / 11:00 / 13:30 / 14:30 保存全市场明细，其余时点只保存活跃股与成交额 Top 200。
- 每个快照同步聚合盘中市场指标（涨停/跌停/炸板/涨跌家数/成交额/封板率/热度/阶段估算）与板块强度，落库到 `intraday_snapshots`、`intraday_market`、`intraday_theme`。
- 15:00 收盘定稿快照；15:10 收盘同步 + 特征 + 次日计划；15:40 收盘完整性校验，失败自动补拉一次。
- 全局状态栏与驾驶舱「盘中实时」面板：数据日自动跟随盘中/盘后最新日期，交易时段 30 秒自动刷新。

尚未完成：把板块周期/缠论接入实际策略信号、盘中机会清单、分板块阶段回测归因。

详细进度、数据口径与风险见 [项目现状与阶段说明](.trae/documents/项目现状与阶段说明.md)。

## 快速开始

在仓库根目录执行。推荐使用 Node.js 22 LTS（至少 22.22.2）或 24 LTS（至少 24.15.0）、pnpm 10.33.0 和 Python 3.13。Node.js 的最低补丁版本由前端测试依赖决定，后端要求 Python 3.10+。切换操作系统后，请在本机重新创建虚拟环境并安装依赖。

### macOS

已在 Apple Silicon 上用 Python 3.13 验证。先运行 `python3 --version` 检查版本，系统自带的 Python 3.9 不满足要求。以下示例使用 `python3.13`，缺少时可通过 `brew install python@3.13` 安装。

```sh
python3.13 -m venv server/.venv
server/.venv/bin/python -m pip install -e 'server[dev]'
pnpm install --frozen-lockfile
server/.venv/bin/qd init-db
```

如已安装 uv，第二步也可以用 `uv pip install --python server/.venv/bin/python -e 'server[dev]'`。

### Windows

需要 PowerShell 7（`pwsh`）。

```powershell
python -m venv server\.venv
server\.venv\Scripts\python.exe -m pip install -e 'server[dev]'
pnpm install --frozen-lockfile
server\.venv\Scripts\qd.exe init-db
```

### 启动与停止

```sh
pnpm run dev                      # 等待后端健康检查通过后启动前端
pnpm run dev:stop                 # 另开终端停止服务，也可在原终端按 Ctrl+C
```

打开 [工作台](http://127.0.0.1:5173/#/stocks) 或 [API 文档](http://127.0.0.1:8000/docs)。开发模式默认开启调度器和启动自检。首次启动会在后台从 2023 年起回补行情，可能需要数小时，请保持网络连接并避免 Mac 休眠。通过工作台的数据抽屉或 [启动自检状态](http://127.0.0.1:8000/api/data/startup-sync) 查看进度。[健康检查](http://127.0.0.1:8000/api/health) 中 `ok` 表示接口可用，`ready` 表示已有市场情绪数据，完整性请看自检结果。

```sh
pnpm run dev -SkipStartupSync     # 仅跳过本次启动自检，保留定时调度
pnpm run dev:backend              # 只起后端
pnpm run dev:frontend             # 只起前端
pnpm run build                    # 前端生产构建
```

macOS 上重复执行 `pnpm run dev` 时，启动器会检查本项目已运行的服务，打印可用地址，只启动缺少的服务。已有服务不会重启，正在进行的回补也会继续。若仅复用已有服务，命令会直接退出。

macOS 上可用 `pnpm run dev -BackendPort 18000 -AdminPort 15173` 更换端口，Vite 的 `/api` 代理会跟随后端端口。前后端日志直接输出到终端。`pnpm run dev:stop` 会停止本仓库启动器管理的所有开发服务，包括使用自定义端口的实例。

后文 Windows 示例中的 `server\.venv\Scripts\python.exe -m qd.cli` 在 macOS 下替换为 `server/.venv/bin/qd`。执行写入同一 DuckDB 的独立命令前，请先停止开发服务。

### 提交前检查

安装前后端依赖后，在仓库根目录运行 `pnpm run check`。无需启动开发服务、初始化行情库或等待启动自检。检查按下表顺序执行，任一步失败都会返回非零退出码。

| 命令 | 检查范围 |
|---|---|
| `pnpm run check:frontend` | TypeScript 严格模式、Vue 模板检查、Vitest 测试、Vite 生产构建 |
| `pnpm run check:backend` | Ruff 基础检查、pytest 全量测试（`--no-testmon`） |

也可以单独执行 `pnpm run typecheck`、`pnpm run test:frontend`、`pnpm run build`、`pnpm run lint:backend` 或 `pnpm run test:backend`。例如，`pnpm run test:backend tests/test_api.py` 只跑一个文件，路径相对 `server/`。后端命令自动使用 `server/.venv`，需要安装 `server[dev]`。

Ruff 检查 `qd/` 和 `tests/` 中的 `E4`、`E7`、`E9` 和 `F` 规则，暂不拦截未使用的导入（`F401`）和局部变量（`F841`）。部分测试通过模块导入替换行情源，清理这些引用前要先核对使用方。

[GitHub Actions](.github/workflows/check.yml) 在拉取请求和推送至 `main` 时执行同一个 `pnpm run check`，也支持手动触发。新测试请用临时目录存放 DuckDB、持仓归档等输出。

### 工作台入口

| 视图 | 路由 | 用途 |
|---|---|---|
| 工作台 | `/#/stocks` | 主线分组、行情终端、数据状态 |
| 驾驶舱 | `/#/stocks?view=cockpit` | 情绪阶段、板块周期与轮动、次日计划 |
| 持仓 | `/#/stocks?panel=position` | 持仓导入、对账、操作建议 |
| 回测 | `/#/stocks?view=backtest` | T+1 回测与分策略绩效 |

## 架构概览

```text
/
├── package.json            # pnpm 入口：dev / dev:stop / check / build
├── .github/workflows/      # 持续集成
├── scripts/server.mjs      # 从根目录调用后端虚拟环境
├── pnpm-workspace.yaml     # workspace：admin
├── dev.mjs                 # 开发入口与 macOS 服务管理
├── dev.ps1                 # Windows 开发服务管理
├── server/                 # Python 后端（自足：配置、数据、测试都在内）
│   ├── qd/                 # providers / sync / store / features / strategies / api
│   ├── config/             # 策略与风控 yaml
│   ├── data/               # DuckDB + Parquet 数据
│   ├── tests/              # pytest 用例
│   ├── pyproject.toml      # 打包与 pytest/ruff 配置
│   └── requirements.txt
├── admin/                  # Vue3 + ECharts 前端（@qd/admin）
├── docs/                   # agent/领域文档
└── AGENTS.md
```

```text
providers（Baostock / AkShare / 新浪 / 东财概念）
        ↓
sync（历史日线、涨停池、概念成分、板块指数、盘中快照、特征流水线）
        ↓
store（DuckDB + Parquet 缓存）
        ↓
features（市场情绪、题材结构、板块六阶段、锚定、缠论）
        ↓
strategies / planner / risk / backtest
        ↓
FastAPI + APScheduler
        ↓
Vue3 + ECharts 工作台
```

## 当前数据基线

- 行情：2023-01-03 ~ 2026-11-03，927 个交易日，5,728 只股票，4,966,963 行日线。
- 个股特征：4,504,330 行、5,073 只股票。
- 市场情绪：`market_daily` 927 天。
- 板块周期：`theme_daily` 461,614 行（概念 387,486 行 / 418 个活跃板块，行业 74,128 行 / 80 个行业题材）。
- 概念成分：79,783 条股票-题材关系，覆盖 5,654 只股票、531 个概念板块。
- 板块指数：等权回补 375,836 行 / 408 个板块；东财官方指数 115,902 行 / 126 个板块。
- 盘中快照：`intraday_snapshots` / `intraday_market` / `intraday_theme`，收盘定稿快照 5,569 行明细、184 个板块。

最近一年回测基线（2025-11-03 ~ 2026-11-02）：

| 指标 | 数值 |
|---|---|
| 总收益 | 4.68% |
| 最大回撤 | 1.47% |
| Sharpe | 1.847 |
| 成交笔数 | 14 |
| 胜率 | 78.57% |
| 盈亏比 | 3.673 |
| 基准收益 | -8.01% |
| 超额收益 | 12.69% |

## 常用命令

```powershell
# 每日收盘同步 + 特征 + 次日计划
server\.venv\Scripts\python.exe -m qd.cli daily

# 只同步当日收盘快照与涨停池
server\.venv\Scripts\python.exe -m qd.cli sync-daily

# 同步概念板块注册表与当前成分
server\.venv\Scripts\python.exe -m qd.cli sync-themes

# 同步概念板块指数（仅活跃板块）
server\.venv\Scripts\python.exe -m qd.cli sync-theme-index

# 构建特征（全量重建建议按年分块，避免内存峰值）
server\.venv\Scripts\python.exe -m qd.cli build-features --start 2025-01-01 --end 2025-12-31

# 只刷新板块周期（调整黑名单/阈值后使用，不重跑个股特征）
server\.venv\Scripts\python.exe -m qd.cli refresh-theme-cycle

# 只起后端或只起前端
pnpm run dev:backend
pnpm run dev:frontend

# 盘中数据：只启动调度器（每 3 分钟快照 + 15:00 定稿 + 15:40 校验）
server\.venv\Scripts\python.exe -m qd.cli schedule

# 查询盘中状态（status / history / themes / stocks）
$r = Invoke-RestMethod http://127.0.0.1:8000/api/intraday/status; $r.market
Invoke-RestMethod "http://127.0.0.1:8000/api/intraday/themes?limit=10"

# 最近一年回测
server\.venv\Scripts\python.exe -m qd.cli backtest --start 2025-11-03 --end 2026-11-02

# 日常增量测试（只跑受改动影响的后端用例）
node scripts/server.mjs pytest --testmon
# 提交前全量检查
pnpm run check
```

> 增量说明：首次运行或删除 `server/.testmondata`（testmon 数据文件）后会全量建立基线；修改 `server/config/*.yaml`、`server/data/` 或新增文件不会被增量识别，因此发布前必须执行全量测试。

## 文档索引

- [项目现状与阶段说明](.trae/documents/项目现状与阶段说明.md)：当前阶段、数据口径、已知限制、下一阶段路线。
- [短线情绪周期选股系统实施方案](.trae/documents/短线情绪周期选股系统实施方案.md)：原始总体方案与模块设计。
- [数据底座 spec](.trae/specs/build-ashare-data-foundation/spec.md)
- [数据与执行修复 spec](.trae/specs/fix-data-and-daily-execution/spec.md)
- [全屏个股缠论终端 spec](.trae/specs/build-fullscreen-stock-chan-terminal/spec.md)
- [缠论全景与 2023 起历史 spec](.trae/specs/enhance-chan-analysis-and-2023-history/spec.md)
- [板块周期与轮动 spec](.trae/specs/build-theme-cycle-and-rotation/spec.md)

## 下一阶段

1. **盘中机会清单**：在已有盘中快照之上补充「板块加强 / 龙头回封 / 补涨启动 / 二波确认」的实时判定与提醒。
2. **策略与缠论融合**：用板块六阶段门控补涨/二波/高低切，把缠论二买/三买接入信号理由。
3. **分板块阶段回测归因**：验证「发酵期做龙头、分歧期做低位补涨」等规则是否真正创造 Alpha，并推进复利与 100 倍路径。
