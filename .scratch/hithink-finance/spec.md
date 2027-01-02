# QD 工作台接入同花顺 Financial-API

建议先做盘后数据核对，量出新接口能补齐多少本地缺失，再决定哪些字段值得接入选股。下文的开发提示词可以单独交给 Codex 执行。文末另有一份给复盘助手使用的提示词。

## 本地数据已经说明了什么

只读检查 `server/data/qd.duckdb`，样本截至 2026-12-31。[复查 SQL](baseline.sql) 中的数量按股票和交易日统计。这里只比较已有数据源，尚未用新接口取数。

| 观察 | 对接入顺序的影响 |
| --- | --- |
| 日线覆盖 969 个交易日，市场和个股派生特征各有 46 个交易日。 | 跨期比较先报交集，无法比较的日期单列。确认构建区间和启动自检记录后，才能判断有无异常。 |
| 涨停池、炸板池各有 954 日标为 `derived`，15 日标为 `official`。前者由日线推算，后者是本项目对东财直接采集数据的标签。 | 先挑两类日期各一天验证可用性。接口支持传日期并不保证能回补至 2023 年。 |
| 62,365 条推算涨停记录都缺封单额。其中 16,565 条能在已有同花顺涨停原因表找到正封单额和非空首封时间。 | 先核对本地记录的单位、有效时间和来源。网页和 REST 同属同花顺，不能算两份独立证据。 |
| 直接采集的 735 条涨停记录中，732 条能匹配涨停原因表。95 条板数不同，均有“几天几板”描述。 | 例如 23 条为涨停池 1 板、原因表 3 天 2 板。不能据此把首板改为二连板。 |
| 命中直接采集池的 728 条涨停特征中，57 条在池中有正封单额，特征中却为空。 | 先检查回补和特征重建的先后顺序。仅增加行情源未必能解决这个问题。 |

现有 [网页采集器](../../server/qd/providers/ths_limit_pool.py) 从“几天几板”中提取板数，[日线特征](../../server/qd/features/limit.py) 逐股累计连续涨停。[特征构建](../../server/qd/sync/feature_build.py) 从涨停池补充封单字段，[封板质量](../../server/qd/features/stock.py) 会用到封单额和首封时间。以上差异说明字段定义需要核实，尚未证明某只股票被排错或收益有提升。

## 哪些接口值得接

| 优先级 | 工作台用途 | 官方文档与边界 |
| --- | --- | --- |
| 第一批 | 驾驶舱核对涨跌停、炸板、封板率和晋级率，找龙头核对封单和板数 | [三类池与天梯][pools]、[晋级统计][stats]。统计支持一年，天梯近 30 个交易日每档最多 4 只，只适合展示。 |
| 第二批 | 09:26 竞价定稿前，批量核对候选和锚股的竞价价格、涨幅、成交额及未匹配量 | [竞价快照与基准][auction]。单次最多 100 个代码，区分 live 和 final。快照不能重建路径斜率、回撤。昨日成交量比例也不能代替本地竞价额除以昨日成交额。 |
| 第二批 | 异动监控增加供应商记录，题材复盘补充当日解读 | [监控名单][monitor]、[异动原因][reason]。并列展示本地测算、供应商名单及公告证据。解读仅覆盖当日，历史研究需保留当时版本。 |
| 后续 | 龙虎榜核对上榜区间、机构和游资分类，保留现有东财席位明细 | [龙虎榜][lhb]。显式指定日期，支持一年内查询。单日、多日分开，分类标签不能证明交易人身份。 |
| 后续 | 找龙头增加同花顺概念视角，复核营收分母，研究历史建库成本 | [板块与成分][index]、[财报][ashare]、[批量导出][dumps]。命名空间分开，保留成分生效时间。合并利润表不能替代分产品收入。 |

[公开范围][repo] 不覆盖分钟 K、逐笔、Level-2，资金流向等端内能力也不能按公开 REST 接入。保留现有分钟线。仓库代码的 MIT 许可不能证明账号具备指定数据的权限、额度或再分发权。实际使用前核对账号授权和用途。

## 可直接给 Codex 的开发提示词

```text
在 pc_stock 仓库实现“同花顺盘后数据核对”。目标是回答三个问题：现有记录能补多少、同花顺 REST 额外能补多少、哪些差异会改变我们对封板与连板的判断。交付可运行的后端命令、离线测试、示例报告和使用说明。第一期只做只读核对，不改选股、回测、前端、调度或生产库。

先读 AGENTS.md、GLOSSARY.md、.scratch/hithink-finance/spec.md、baseline.sql，以及 server/qd 下 providers/ths_limit_pool.py、sync/{daily_sync,reason_sync,feature_build}.py、features/{limit,sentiment,stock,board_leaders}.py。保留现有未提交改动。以 https://github.com/Hithink-Tech-Org/Financial-API/tree/main/docs/api 的最新契约为准，核对 a-share/limit-up-data.md 与 special-data-limit-up-statistics.md。

1. 在现有 Typer CLI 增加 qd audit-hithink --date YYYY-MM-DD [--offline]。日期必须是已收盘交易日，拒绝未来、未收盘及非交易日，不静默换日。用只读连接打开已有 DuckDB，避免调用会初始化表的 _db()。读库冲突时明确提示，禁止自动停服务。--offline 绝不联网。缺少 Key 时仍生成本地报告，远端标为未验证。没有库时明确提示，不能新建空库冒充成功。

2. 在 server/qd/providers 新增可注入 httpx 客户端。只从后端环境变量 HITHINK_FINANCE_API_KEY 读密钥，通过 X-api-key 发给 https://fuyao.aicubes.cn。禁止记录请求头、密钥和含凭据的异常。HTTP 200 且 code=0 后仍需校验 data 和字段。保留 request_id。限制超时与重试，秒限流退避，日限流停止本轮，鉴权失败停止调用，3002 标未就绪。失败不能写成零家。

3. 显式请求 GET /api/a-share/special-data/ 下四个端点。
   - limit-up-pool、limit-down-pool、limit-break-pool 传上海时区目标日零点 date_ms、page、size=200。核对 pagination 的页码、总页数、条数和重复代码，防止漏页及无限翻页。结果不全只报告异常，禁止用残缺集合计算缺股名单。
   - limit-up-statistics 传 date=YYYY-MM-DD，校验 trade_date。保留 seal_rate、分母 touched_limit_up_stock_count、page_boards、exact_boards 的原始定义。池的 timestamp 为就绪时间，不能拿来证明业务日期。
   - 保存 thscode 及六位 ticker，保留前导零。代码缺失、冲突、重复的记录单列待核对。null 保持未知。封单额以元计，seal_money 和 max_seal_money 分开。limit_up_time 只有 HH:MM，禁止填成首次或末次封板。保留 continue_day_text 和 continue_day_cnt，禁止用“N天M板”直接替换本地连续板数。涨跌幅已经是百分数，封板率和晋级率是小数。

4. 报告分三层。
   A. 本地按日期和代码连接 zt_pool、stock_limit_reason、stock_daily_features。区分池缺字段、原因表可补、池已有但特征缺失、没有特征行。先列出本地可核验的数据，再单列新接口独有的有效封单额和原因。每个字段分别报分子分母和冲突样例，不能混合统计。
   B. 比较三类池的原始覆盖和交集、各自独有的代码。再按当日股票范围过滤，复用项目的 ST、北交所、停牌、退市和上市天数规则。缺少分类依据时标为无法判定。供应商全市场汇总与项目过滤后的结果并排展示，只有口径一致才计算差值。分开核对日线推算、东财直采和同花顺来源。
   C. 核对本地封板率分母与供应商分母，分开列出昨日首板今日晋级和供应商页面档位。按已知连续涨停记录核实板高，不足时标未知。输出至少一个可复查的差异样例，零差异时明确写无。不要把范围差异、数据延迟或修订直接判作算法错误。

5. 按项目配置写独立的 JSON 和 Markdown 报告，保存目标日、采集时间、来源、口径、成功与失败端点、请求次数、完整性和缺失原因。重复运行不重复累计。禁止回写原表、触发特征重建或用事后数据重算当时信号。不要把真实账户数据或密钥提交进仓库。

6. 用临时 DuckDB 和 httpx.MockTransport 做 pytest，覆盖无 Key、离线、多页、漏页、重复、空结果、null、日期错位、业务失败、两类限流、3天2板、ST/北交所过滤和数据库未变。执行 pnpm run check:backend。用已收盘日演示离线报告。凭据和额度可用时先取一个交易日的小样本，未授权则列明未验证项。交付时区分实测、模拟与推断，列出命令、报告路径、实际请求量和是否值得进入下一阶段的依据。
```

## 给复盘助手的提示词

```text
你负责 QD 盘后复盘。输入为交易日 {D}、上海时间截止点 {as_of}、本地情绪和题材数据、候选清单、同花顺核对报告，以及可选的龙虎榜和次日竞价数据。只引用实际提供或经工具成功取得且在截止点已可见的数据。标注来源、交易日、获取时间和单位。缺数时给出缺口及其影响，禁止猜测或以零填补。

先用一句话回答“今天的强势有没有从核心股扩散到同题材其他股票”。分别列出支持证据、反例和仍需核实的数据。没有同题材样本就回答证据不足。

1. 市场情绪：对照上一交易日的涨停、跌停、炸板、封板率和一进二，列出分母及股票范围。沿用 QD 阶段，指出哪些证据与阶段不一致。全市场和过滤池分开。
2. 主线与龙头：按同题材比较连续板高、封单额、首封时间和跟随股表现。几天几板单列。标明领涨股、容量核心、跟随股的判据和反证。股价异动解读属于来源观点，不能当作已证实的因果关系。
3. 风险核验：分列本地异动测算、同花顺监控记录、交易所公告。只有截止点前已披露的龙虎榜才可引用，区分单日榜与多日榜。席位标签不等于实际控制人。
4. 次日观察：只讨论本地候选和锚股。对每个方向写出“成立条件、失效条件、需要观察的字段”。盘后版本不引用未来竞价。次日追加版仅使用已就绪的对应阶段快照，路径缺失时无法判断回撤。候选为空就说明原因或未知，不能自行编造标的。
5. 结尾列出最可能推翻判断的一条证据。把事实、解释、待验证假设分开，不改写系统信号、仓位或回测结果。
```

[repo]: https://github.com/Hithink-Tech-Org/Financial-API
[pools]: https://github.com/Hithink-Tech-Org/Financial-API/blob/main/docs/api/a-share/limit-up-data.md
[stats]: https://github.com/Hithink-Tech-Org/Financial-API/blob/main/docs/api/a-share/special-data-limit-up-statistics.md
[auction]: https://github.com/Hithink-Tech-Org/Financial-API/blob/main/docs/api/a-share/auction.md
[monitor]: https://github.com/Hithink-Tech-Org/Financial-API/blob/main/docs/api/a-share/special-data-abnormal-monitor-list.md
[reason]: https://github.com/Hithink-Tech-Org/Financial-API/blob/main/docs/api/a-share/anomaly-analysis.md
[lhb]: https://github.com/Hithink-Tech-Org/Financial-API/blob/main/docs/api/a-share/special-data-dragon-tiger-list.md
[index]: https://github.com/Hithink-Tech-Org/Financial-API/blob/main/docs/api/index/README.md
[ashare]: https://github.com/Hithink-Tech-Org/Financial-API/blob/main/docs/api/a-share/README.md
[dumps]: https://github.com/Hithink-Tech-Org/Financial-API/blob/main/docs/api/market-dumps.md
