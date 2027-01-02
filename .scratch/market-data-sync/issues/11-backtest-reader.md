# 11 让回测按交易日读取 5 分钟 K

Status: resolved
Blocked by: none

[任务总览](../spec.md) · 第 5 阶段 · 归档与回测验收

## 目标

在保留现有日线策略行为的前提下，验证回测可按时间使用全市场 5 分钟数据。

## 涉及模块

- [backtest/data.py](../../../server/qd/backtest/data.py)
- [backtest/engine.py](../../../server/qd/backtest/engine.py)
- [store/repository.py](../../../server/qd/store/repository.py)
- [sync/feature_build.py](../../../server/qd/sync/feature_build.py)

## 建议做法

复用 MarketData 的交易日与回看窗口，分钟数据按日读取。为回测提供截至决策时刻已收完的 K 线。检查 market_daily、stock_daily_features、指数、涨停原因、题材及各策略所需输入是否就绪。通过现有链路重建可恢复的派生特征。

## 验收标准

- [x] 以 10:02 的决策为例，结束时间为 10:05 的 K 线不可见。更改未来价格不影响之前的输出。停牌日不伪造成交，当天核心股名单不限制历史全市场样本。
- [x] 缺 1 分钟数据仍能读取 5 分钟 K。构造只有 K 线的新库，应准确列出缺少的回测输入及最早可用日期，不能用空交易结果冒充成功。
- [x] 在相同输入、策略和参数下，已有日线策略的交易和指标与基线一致。用测试策略逐日读完窗口，核对样本结果和进程峰值，确认未把全年 5 分钟明细一次性加载。

## 验证依据

test_backtest_engine.py、test_backtest_fills.py、test_backtest_v2.py，新增按时点可见性及逐日读取测试。

## Comments

2027-01-02 已按本地候选目录接入 [只读归档](../../../server/qd/store/five_archive.py)、个股分钟图和回测策略上下文，增加[兼容测试](../../../server/tests/test_five_compatibility.py)。已验证以下项目。

- [逐日读回](../../../server/data/reports/hs-5m/backfill-2026/compatibility.log)覆盖 242 日。每天 10:02 和 15:00 分别读取，合计 7,543,548 根和 60,348,384 根。已排除 248 个量价待复核的股票日。独立读取进程峰值 519,913,472 字节，仅计读取测试。
- [真实回测对照](../../../server/data/reports/hs-5m/compat-strategy.log)使用 2026 年 12 月的 23 个交易日，主线核心三招策略，禁用写入。分别关闭与启用归档，两次各一笔交易，交易、指标和权益曲线一致。该进程包含日线、特征和两轮回测，峰值约 2.68 GB。
- 实测个股接口默认 5 日窗口返回 240 根 5 分钟线。600633 在 9 月 11 日提示已排除，600717 在 6 月 9 日无可交易记录。测试覆盖未来价格变更、校验失败、盘中缓存、较大周期合并与无分钟库场景。
- 2026 年本机运行库的日行情、个股特征、市场、上证指数、题材和涨停原因表均有 242 日记录。独立竞价日表 auction_daily 没有记录。保留开盘价代理等原有规则。五分钟查询按时点过滤，原日线特征只能在收盘后使用。未改变成交撮合规则。
