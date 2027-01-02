# 01 核对近一年沪深日 K 和复权因子

Status: resolved
Blocked by: none

[任务总览](../spec.md) · 第 1 阶段 · 日 K 与复权因子

## 目标

为第一批回测数据建立可复查的基线。先只读核验现有 DuckDB，确认需要补哪些记录。

## 涉及模块

- [sync/history_sync.py](../../../server/qd/sync/history_sync.py)
- [sync/daily_sync.py](../../../server/qd/sync/daily_sync.py)
- [api/routes_data.py](../../../server/qd/api/routes_data.py)
- [store/schema.sql](../../../server/qd/store/schema.sql)

## 建议做法

沿用已收盘交易日和交易日历。按每个交易日当时的上市区间和沪深板块确定应有股票，不按当前在市名单过滤。分别报告日线缺失、多余、重复、停牌、正常状态零量，以及复权因子缺失、非正或质量失败。保留项目原有启动自检阈值，另列逐股差异。

## 验收标准

- [x] 以 2026 年本机样本复查 242 日、5,253 个历史代码和 1,260,001 行日 K，日线与复权因子按代码和日期匹配。样本更新时列差异原因，不硬编码行数。
- [x] 在临时库构造上市首日、退市当天、停牌、北交所、缺一只股票和缺整个交易日。逐项定位，停牌不伪造成交，后来退市的股票仍保留退市前数据。
- [x] 盘中运行以此前已收盘交易日为终点。检查前后原库行数和内容不变。

## 验证依据

test_data_coverage.py、test_adj_factors.py，附覆盖报告和异常明细。

## Comments

2027-01-02 已完成本机验证。见[第一阶段验收报告](../phase-1.md)和[自动化测试](../../../server/tests/test_daily_archive.py)。
