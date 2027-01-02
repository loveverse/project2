# QD 短线工作台

面向 A 股短线情绪周期研究、选股与回测的一体化工作台。目标是用「市场情绪周期 + 板块周期/轮动 + 龙头/补涨/二波 + 严格风控」构建一套可回测、可解释、可迭代的短线抓龙头系统。

## 当前阶段（2026-11-03）

已完成：数据底座、全市场情绪八阶段、四策略 + 共振闸门、T+1 回测、持仓建议、竞价微调、全屏个股缠论终端、板块六阶段周期与轮动研究底座、**盘中实时快照与当日数据闭环（Phase 2）**。

Phase 2 已交付的能力：

- `pnpm dev` 默认启用调度器。单独启动后端时用 `qd serve --scheduler`。全市场快照默认从 09:30 和 13:00 起每 3 分钟采一次，包含 11:30 午休前最后一轮。盘中启动时会检查最新快照，必要时立即补拉。快照时间是本轮采集时间，无法还原停机期间未采集的逐笔成交。
- 新浪分页缺失或报价无效时，按在市股票清单向腾讯补查。每轮有效报价写入 `intraday_quotes`，市场指标和板块强度写入 `intraday_market`、`intraday_theme`。完整明细 `intraday_snapshots` 默认在 10:00、11:00、13:30、14:30 和 15:00 全量保存，其余时间仅存活跃股、池内股和成交额前 200 名。
- 行情栏在交易时段每 20 秒检查一次，休市时每分钟检查一次。页面重新可见时主动更新，手动选中的历史日期保持不变。交易中超过两轮没有新快照会显示「行情延迟」，股票池内缺失超过 1% 会显示「行情不全」。悬停时间可查看有效报价、补查和缺失数量，缺失可能包含停牌股。
- 当日 1 分钟分时主源无数据、落后超过 2 分钟或缺少午休及收盘前的最后一分钟时，会尝试用腾讯分钟线补缺。备用源的成交额和均价为估算值。盘中报价仅用于观察，日线策略和回测仍使用盘后数据。
- 15:00 采集收盘快照，15:10 同步日线、计算特征并生成次日计划，15:40 校验收盘完整性，失败时自动补拉一次。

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
| 找龙头 | `/#/stocks?view=leaders` | 行业及概念前三名、入选依据、财报分项与营收占比 |
| 驾驶舱 | `/#/stocks?view=cockpit` | 情绪阶段、板块周期与轮动、次日计划 |
| 异动监控 | `/#/stocks?view=anomaly` | 沪深上涨异动、最低触发价、还需涨幅与次日测算 |
| 龙虎榜 | `/#/stocks?view=lhb` | 每日席位、游资及量化标签、历史追踪与上榜后表现 |
| 持仓 | `/#/stocks?panel=position` | 持仓导入、对账、操作建议 |
| 回测 | `/#/stocks?view=backtest` | T+1 回测与分策略绩效 |

### 找龙头

打开[找龙头](http://127.0.0.1:5173/#/stocks?view=leaders)。首次使用点「同步概念」，从东方财富 F10 拉取概念成分与入选理由。选择板块和个股可按需查看财报，「更新前三名财报」会按当前排名方式逐股补齐，跨板块去重并优先处理第一名。查询结果按股票缓存在 `server/data/cache/business`，当日复用。网络失败时标记旧缓存或提示重试。这两项同步均不加入启动自检。

- **行情排名**以最近有日线的已收盘交易日为准，使用沪深 A 股和当前成分快照，剔除 ST、停牌、退市及上市不足配置交易日数的个股。行业取股票基础信息，概念允许一股多属，包含策略未启用的板块。没有合格样本的板块不上榜。成分日可晚于行情日，不可用于无前视偏差的历史回测。
- **连板优先**将涨停股排在前面，依次比较连板数、封单额、成交额。缺少派生特征和涨停池时用日线推算盘数。非涨停股和「涨幅优先」模式按涨幅、成交额排序，最终按代码升序。弱板块第一名也可能下跌。
- **分项占营收**用最新有金额的分产品或分行业收入除以同期合并利润表营业收入。列表只取同名或同义单项。详情可切换最近四个有分项的报告期，查看原名、原始金额和来源。跨维度不相加，无法拆分、口径冲突、缺少分母时不填占比。相关分项和入选理由只供核对，不能证明整个概念的收入。

### 上涨异动监控

打开[异动监控](http://127.0.0.1:5173/#/stocks?view=anomaly)，选「待触线」可按距离触发价还需上涨的百分比排序。「触发涨幅」相对测算日昨收，「还需涨幅」相对表中报价。默认只列涨停价内能触线的股票，输入代码或简称可查超出涨停价的门槛。展开单行可同时查看各条规则和实际取用的交易日数。

盘中按同一轮个股和分类指数快照测算，假设指数保持当前点位至收盘。收盘后默认测算下一交易日，假设基准指数涨幅为 0%。盘中查看次日时，暂用现价作为今日收盘价。可手动修改指数涨幅重算。历史指数缺失时可点「补齐基准指数」，缺少必要基准的板块会跳过。

依据[上交所交易规则](https://www.sse.com.cn/lawandrules/sselawsrules2025/fund/trading/c/c_20260424_10817739.shtml)和[深交所交易规则](https://docs.static.szse.cn/www/lawrules/rule/stock/trade/W020260424690713155663.pdf#page=31)，用个股区间复合涨幅减去同期分类指数复合涨幅。遍历有效起点，反推达到阈值的最低收盘价，向上取整到分。

- 普通上涨异动按 3 个交易日内累计偏离测算，主板阈值为 20%，创业板和科创板为 30%。
- 严重上涨异动按 10 个交易日内偏离达到 100%、30 个交易日内达到 200%，或 10 个交易日内同向异动达到主板 4 次、创业板和科创板 3 次测算。
- 仅覆盖沪深 A 股的上涨偏离与同向次数，排除新股无涨跌幅限制期和退市整理期，未计算换手率异动。除权调整依赖行情源的前收价。异动次数及重算起点由历史行情估算，盘中触线仍需核对收盘数据和交易所公告。

### 龙虎榜复盘

打开 [龙虎榜](http://127.0.0.1:5173/#/stocks?view=lhb)，首次使用点「同步历史」选择日期区间。默认回补最近 30 个自然日内的已收盘交易日，已有完整榜单会跳过。勾选「重新抓取已有日期」可处理源数据修订。同步按日提交，支持中途停止，空榜、缺失席位或金额核对失败时保留原数据。启用调度器且服务在线时，交易日 18:30 刷新当日并检查此前四个交易日的缺口，时间可在 [settings.yaml](server/config/settings.yaml) 的 `schedule.lhb_sync` 修改。

- **每日榜单**使用[东方财富每日龙虎榜](https://data.eastmoney.com/stock/tradedetail.html)的沪深京 A 股买卖席位数据，排除投资者分类汇总及单边融资融券榜。单日榜和多日榜分开展示。同日同股同榜期的多个原因合并，买卖双榜的同一席位去重。金额只计披露部分，未披露的一侧按零计入榜单净额，不能据此认定该席位没有反向交易。多日榜的统计窗口可能重叠。
- **席位净额**可切换全部席位、机构专用、沪深股通、关联席位。机构专用按同名披露行汇总，股通仅统计沪股通专用和深股通专用，关联席位仅计已匹配有效标签的披露行。单行有多个标签时只计一次。点击净买、净卖按方向筛选与排序，合计始终包含两个方向。未出现该类席位的股票不参与该类计数。
- **资金对照**可按列排序、筛选机构与股通净买卖方向相反的股票，点击股票回看席位。可选接入[同花顺龙虎榜](https://github.com/Hithink-Tech-Org/Financial-API/blob/main/docs/api/a-share/special-data-dragon-tiger-list.md)。从[管理页](https://fuyao.aicubes.cn/admin/)获取密钥，在启动后端的环境中设置 `HITHINK_FINANCE_API_KEY` 后重启后端。无需前端配置。选已入库日期和全部榜、机构榜或游资榜，点击「查询同花顺」才请求一次，支持一年内的交易日，实际范围与额度以账号为准。未配置时可继续查看本地对照。
- **对照口径**按日期、代码、榜期匹配。全部榜与东财榜单净额对照，机构榜与机构专用披露净额对照，仅对唯一匹配且金额已知的记录计算差额，多日榜须明确为三日。游资榜分别显示各游资在个股上的净额，保留本地标签。来源之间可能存在分类和披露范围差异。查询结果仅在当前对照页暂存，不回写东财数据，也不进入回测。
- **历史追踪**支持席位标签、营业部、股票三个维度。点星号可在当前浏览器关注，点历史明细的日期可回看原榜。每个追踪对象按股票、披露日和榜期计一次，先合并匹配席位再筛选净买卖方向。股票维度使用榜单披露的合计。上榜后第 1、3、5 个交易日的表现按两端收盘价乘同源后复权因子计算，观察至最近已收盘交易日。各期均涨幅和上涨率（涨幅大于零的比例）仅使用该期有数据的样本，排除未到期、端点停牌和缺日线或复权因子的记录。样本可能有选择偏差，收盘后披露的结果不能视为上榜日收盘时可执行的策略收益。
- **席位关联**在每日榜单直接显示游资、量化常用席位等标签及净买卖方向，可按标签筛选，点击详情中的标签查看历史。每个标签的净额按同股、同日、同榜期的匹配席位合计。按营业部全名和披露日匹配，[预置标签](server/config/lhb_seats.yaml)逐条附来源。本地编辑、停用、恢复或新增关联后，历史按当前标签和有效期重新归类。无起止日时向历史回溯，可能用到上榜日之后的报道。同一席位可对应多个标签，金额不能跨标签相加。营业部可能服务多名客户，匿名席位也可能同名。标签仅作查找线索，无法证明具体交易者、交易策略、持仓或盈亏。

## 沪深日 K 独立存储

在仓库根目录运行以下命令。默认读取 `server/data/qd.duckdb`，也可以用 `QD_DB_PATH` 指定源库。核验与导出只读访问源库，不联网。若其他进程已独占数据库，请先关闭该写入进程。

```bash
server/.venv/bin/qd daily-audit
server/.venv/bin/qd daily-export --root ../pc_stock_data
server/.venv/bin/qd daily-restore --root ../pc_stock_data --target ../restored-daily.duckdb
```

Windows 可将命令前缀换为 `server\.venv\Scripts\python.exe -m qd.cli`。恢复目标必须是新文件。

- **核验**　默认从本地交易日历中取最近的已收盘交易日，向前覆盖 12 个自然月。可用 `--start 2026-01-01 --end 2026-12-31` 指定范围。按历史上市区间逐股核对，保留期间退市和停牌记录。核验范围受本地交易日历和股票列表完整性影响。
- **报告**　核验和导出都会生成 `server/data/reports/hs-daily/summary.json` 和 `details.csv`，可用 `--report` 修改目录。缺失、重复、多余、无效行情或复权因子失败会阻止发布。停牌与标记正常但零成交量的记录分别列出，原值保留。读取 CSV 时将代码列设为文本。
- **导出**　默认目录为代码仓旁的 `pc_stock_data`。日 K 和复权因子各按交易日生成 Zstd Parquet，另存交易日历、股票基础信息。读回校验通过后原子替换 `manifest.json`。每次发布的清单只包含指定区间，试导出较小范围请使用单独的 `--root`。相同文件复用，修订前的文件保留。按清单读取可避免重复读到旧版本。
- **恢复**　只载入清单引用的四张表，先校验路径、摘要、日期和行数，再复核股票日覆盖。恢复的库未包含派生特征、策略输入或交易记录。此流程不创建远程仓库或推送数据。

## 独立行情 Git 仓 pc_stock_data

在代码仓根目录执行。首次运行使用同级空目录，或与本机导出结果完全一致的日线目录。后续保持数据仓在 `main` 分支，使用 `market-sync` 统一更新。需要单独试跑 `daily-export` 时，请用其他目录，避免让自动同步因工作区有改动而暂停。

```bash
server/.venv/bin/qd market-sync --five
git -C ../pc_stock_data branch
git -C ../pc_stock_data log --oneline --all
```

- **本机快照**　默认不联网。独立仓的 `main` 保存最近一年的沪深日线、复权因子、日历与股票列表。`--five` 将经过 `five-review` 的 5 分钟候选、逐日对账、复核清单和异常名单存到 `main` 的 `five/` 目录。只更新日线时保留已有分钟目录。直接查看时，日线见 `daily_bars/`，5 分钟 K 线见 `five/candidate/`，异常名单见 `five/unresolved.csv`。只同步已有分区，无法从固定的历史月包获取尚未发布的新行情。运行库、缓存、持仓、策略配置和凭据保留在本机。
- **自动运行**　在代码仓本机的 `.dev/market-sync.yaml` 写入两行 `enabled: true` 和 `five: true` 即可启用本机单分支行情快照。此文件不会随代码提交，仅对默认数据库和默认本机仓生效。重启后端后，启动自检完成时和收盘同步完成复权因子更新后各运行一次。临时关闭使用 `QD_MARKET_SYNC=0`。已启用时可通过 `POST /api/data/sync` 提交 `{"scope":"market_git"}`，最近一次自动或 API 同步状态见 `GET /api/data/status` 的 `market_git`。
- **恢复**　`server/.venv/bin/qd market-sync --pull-only --five` 会校验仓库并补齐缺失的日线和复权因子。用 `QD_DB_PATH` 和 `QD_FIVE_ROOT` 指定新库和空的候选目录可单独验证恢复。已有同键量价冲突时保留原记录，双方明细写入数据仓旁的 `pc_stock_data.conflicts/`。候选目录只自动接受已有数据一致的扩展版本。退出码 1 表示同步失败，2 表示有冲突、缺数据或待处理事项。
- **可选私有远端**　仅在确认来源允许同步后使用。准备空的 GitHub 私有仓 `<账号>/pc_stock_data`，通过 GitHub CLI 登录。设置 `QD_MARKET_REPO=<账号>/pc_stock_data` 和 `QD_MARKET_AUTHORIZED=1`。五分钟候选另需 `QD_MARKET_FIVE=1` 与 `QD_MARKET_FIVE_AUTHORIZED=1`。每台电脑分别使用独立空目录并运行上述同步命令，无需手动克隆。需要自动同步时额外设置 `QD_MARKET_SYNC=1`。启动和收盘时先拉取再补缺，发布前复查远端，仅快进推送。Git 传输失败最多尝试三次，下次根据持久化行情重新核对。远端不可确认或工作区有改动时暂停，具体状态为 `pending`。
- **容量**　每日仅新增或修正的分区及相应清单产生 Git 变更。滚动一年只限制当前日线快照，Git 历史仍占空间。本地仓和数据库处在同一磁盘上时不能防止整盘故障。

## 免费 5 分钟数据源对照

在项目根目录使用 2026 年已核验的日线归档。以下两个命令分别执行，第一条发现行情差异时仍可继续做对照。

```bash
server/.venv/bin/qd five-sample
server/.venv/bin/qd five-compare
```

`five-sample` 串行核对 BaoStock 默认 8 只样本，退出码 2 表示有差异，1 表示请求或处理失败。`five-compare` 使用上述完整分页样本，对照固定版本的公开月包、新浪、腾讯及另取的 BaoStock 日线。月包按行组读取，缓存样本的 5 分钟聚合结果。对照成功仅表示报告生成完毕。

两条命令均可追加 `--offline` 使用本机缓存。默认输出在 `server/data/reports/hs-5m/`，包括 `verified-sample/sample.json`、`comparison.json`、`comparison-days.csv` 和 `monthly-vs-daily.csv`。在线重跑会刷新样本，短窗口行情会随时间变化。工具不写入日线仓或回测库。

## 5 分钟历史回补与量价复核

先准备 `daily-export` 的已核验日线仓。以下命令将固定公开快照聚合到本机候选目录，按日生成文件，未接入自动任务或正式回测。

```bash
server/.venv/bin/qd five-backfill
server/.venv/bin/qd five-review
```

- `five-backfill` 校验月包大小和 SHA-256，生成日分区后删除月包。中断后重复执行可续跑，损坏分区会重建。用 `--recheck 2026-04-15,2026-08-11` 可指定日期重新生成。覆盖不足返回 2。固定快照的可用月份有限。
- `five-review` 只为需复核的股票另取 BaoStock 日线。未解决项或辅助日线缺失返回 2。只做对照，原始量价保持不变。两条命令均支持 `--offline`，用 `--root` 指定日线目录，`--out` 指定候选目录。
- 默认输出在 `server/data/reports/hs-5m/backfill-2026/`。按 `candidate.json` 中的路径读取分区，`coverage_complete` 只代表时间覆盖。复核时应核对 `cross-check.json` 引用的候选清单摘要并查看 `unresolved.csv`。代码按六位字符串读取，零量 K 线不能用作成交依据。

### 终端与回测读取

默认从上述候选目录按交易日读取。可用 `QD_FIVE_ROOT` 指定其他目录，或将 `app.five_root` 设为 `false` 关闭。使用归档前会校验清单与排除表，读取当天时检查 Parquet 摘要。旧版复核文件缺少排除表摘要时，可用 `five-review --offline` 更新。工作台「数据状态」显示日期范围和排除数量。

个股历史分钟 K 支持 5、15、30、60 分钟。默认显示最近 240 根，向更早日期平移或缩小视图时会自动分页加载。工具栏的分母是已加载根数，出现「还有更早数据」时点「全部」可查看完整可用区间，点「重置」可回到最近 240 根。较大周期从每天的 5 分钟线合并，午休前后分开计算。复核未通过的股票日会跳过并显示提示。历史归档只读，1 分钟分时仍走原服务。

策略可在回测上下文按上海时间读取已结束的 K 线。省略代码可读取当天全市场，按日缓存，未覆盖的交易日直接报错。

```python
bars = ctx.five_minutes("10:02", "000001")
traded = bars[bars["has_volume"]]
```

时间限制仅用于该分钟查询。上下文中的日线特征仍是收盘后口径，不能拿来模拟当天盘中已知信息。零量区间不能用于模拟成交。按事后核验结果排除股票日可能影响样本分布。原日线策略与成交模型保持原有逻辑。

`GET /api/backtest/data-status?start=2026-01-01&end=2026-12-31` 返回各输入表最早和最晚日期、指定范围的缺失交易日数及分钟归档概况。日期覆盖不代表当日所有股票或策略条件均已满足。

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
