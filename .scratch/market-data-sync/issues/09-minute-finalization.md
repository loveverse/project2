# 09 按分钟落库并校正分时行情

Status: needs-triage
Blocked by: 08

[任务总览](../spec.md) · 第 4 阶段 · 工作台核心股与盘中采集

## 目标

每股每分钟一根记录，区分正在形成、待核验及已核验的 K 线。

## 涉及模块

- [providers/minute.py](../../../server/qd/providers/minute.py)
- [providers/tencent_minute.py](../../../server/qd/providers/tencent_minute.py)
- [sync/minute_cache.py](../../../server/qd/sync/minute_cache.py)
- [sync/minute_archive.py](../../../server/qd/sync/minute_archive.py)
- [store/schema.sql](../../../server/qd/store/schema.sql)

## 建议做法

5 秒采样供刷新，按分钟暂存。按来源的完整分钟线核对开高低收、成交量和成交额。标记估算的成交额与均价。盘中加入时尽量补齐当天早盘并保留真实入选时间。盘后使用累计名单替代全市场 1 分钟归档。

## 验收标准

- [ ] 构造两次采样之间出现高价的行情，校正后最高价等于分钟源。无完整来源时标为待核验，避免将快照里的全天高低当成本分钟高低。
- [ ] 同一分钟反复更新仍只有一条对应记录。累计量额正确处理分钟差值、跨日重置和异常回退。午休、收盘和 09:30 开盘点按来源分别验证，不硬套统一根数。
- [ ] 上午入选下午退出的股票仍补至收盘。名单外股票临时查看不会长期归档，已有 5 分钟定稿不受影响。校验未通过的记录不标记完整。

## 验证依据

test_minute_api.py、test_minute_archive.py，新增分钟边界与估算来源覆盖测试。

## Comments
