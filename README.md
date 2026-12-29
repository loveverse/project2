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

```powershell
# 1. 安装后端（后端是自足子项目，venv 与代码都在 server/）
python -m venv server\.venv
server\.venv\Scripts\pip install -e server

# 2. 安装前端依赖（pnpm workspace，admin 为唯一前端包）
pnpm install

# 3. 一键启动（先起后端并等待健康检查通过，再起前端；后端自动启用盘中调度）
pnpm run dev

# 4. 一键停止
pnpm run dev:stop
```

手动启动：

```powershell
pnpm run dev:backend   # 只起后端（前台）
pnpm run dev:frontend  # 只起前端（前台）
```

也可以直接调用各自命令：

```powershell
server\.venv\Scripts\python.exe -m qd.cli serve --port 8000
pnpm --filter @qd/admin dev
```

主要页面：

| 页面 | 路由 | 用途 |
|---|---|---|
| 今日驾驶舱 | `/#/cockpit` | 情绪阶段、板块周期与轮动、次日计划、锚定面板 |
| 竞价页 | `/#/auction` | 9:15–9:26 候选竞价微调 |
| 持仓页 | `/#/portfolio` | 持仓导入、对账、操作建议 |
| 学习页 | `/#/learn` | 校准、影子回测、画像 |
| 回测页 | `/#/backtest` | 最近一年 T+1 回测与分策略绩效 |
| 复盘页 | `/#/review` | 情绪/题材复盘、数据质检 |
| 股票库 | `/#/stocks` | 全屏个股终端、缠论、数据状态 |

## 架构概览

```text
/
├── package.json            # pnpm 入口：dev / dev:stop / dev:backend / dev:frontend
├── pnpm-workspace.yaml     # workspace：admin
├── dev.ps1                 # 本地开发编排（先后端就绪，再起前端）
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

# 测试（在 server/ 下执行，pytest 配置在 server/pyproject.toml）
cd server
# 全量测试
.venv\Scripts\python.exe -m pytest -q
# 日常增量（只跑受改动影响的用例）
.venv\Scripts\python.exe -m pytest -q --testmon
# 发布前全量（不使用增量缓存）
.venv\Scripts\python.exe -m pytest -q --no-testmon
cd ..
pnpm --filter @qd/admin build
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
