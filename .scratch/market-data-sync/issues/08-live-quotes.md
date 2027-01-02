# 08 每 5 秒刷新已入选股票的行情

Status: needs-triage
Blocked by: 07

[任务总览](../spec.md) · 第 4 阶段 · 工作台核心股与盘中采集

## 目标

让盘中报价持续更新，限制慢请求、重复数据和多设备并发带来的压力。

## 涉及模块

- [providers/tencent_snapshot.py](../../../server/qd/providers/tencent_snapshot.py)
- [scheduler.py](../../../server/qd/scheduler.py)
- [api/routes_intraday.py](../../../server/qd/api/routes_intraday.py)
- [api/routes_stocks.py](../../../server/qd/api/routes_stocks.py)

## 建议做法

将核心股批量报价与全市场分组快照分开调度。建议后者保留现有 3 分钟节奏。报价保留源时间、接收时间和来源，工作台显示更新状态。市场休市时暂停，超时不堆积任务。前端若需接入，核对 admin/src/views/stocks/composables/useMarketRefresh.ts 和相关行情组件。

## 验收标准

- [ ] 用模拟时钟验证正常交易时段按 5 秒调度，午休不拉取，下午恢复，收盘触发终场核验。当前批量大小下 60 只一批，81 只两批，全部覆盖。
- [ ] 模拟延迟超过一轮、重复旧报价、跨日旧报价、单批为空和限速。显示延迟或缺失，保留有效值，恢复后可继续，不将接收时间冒充行情时间。
- [ ] 实施时记录一个完整交易日的实际延迟分布、失败率、最长中断、请求量和界面刷新结果。若免费源无法满足 5 秒目标，报告偏差，不把定时器触发当成行情更新成功。

## 验证依据

test_intraday_sync.py、test_intraday_api.py、test_scheduler_intraday.py，前端时钟测试及实盘观察记录。

## Comments
