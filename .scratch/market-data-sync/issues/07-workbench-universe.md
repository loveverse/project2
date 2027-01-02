# 07 从工作台生成当日累计名单和收盘名单

Status: needs-triage
Blocked by: 01

[任务总览](../spec.md) · 第 4 阶段 · 工作台核心股与盘中采集

## 目标

后台独立计算所有运行周期内概念的股票，保持与工作台展开结果一致。

## 涉及模块

- [features/theme_cluster.py](../../../server/qd/features/theme_cluster.py)
- [features/core_roles.py](../../../server/qd/features/core_roles.py)
- [api/routes_workbench.py](../../../server/qd/api/routes_workbench.py)
- [sync/intraday_sync.py](../../../server/qd/sync/intraday_sync.py)

## 建议做法

复用 cycle_active 和 build_core_matrix 的 stocks，排除其他概念，筛选沪深并去重。开盘加载上一交易日收盘名单，工作台分组更新后追加股票，记录首次入选时间与来源。盘后单独计算收盘仍在分组中的名单。

## 验收标准

- [ ] 用 2026-12-31 固定样本验证 6 个活跃分组去重后 60 只。分组显示涨停数量但展开为空时记录诊断，不能替换成整个概念成分。收起侧栏、关闭浏览器或切换复盘日期不改变后台名单。
- [ ] 周五累计 78 只，收盘仍有 61 只。下一个交易日初始为 61 只。跨节假日同理，盘中重复进出只记录一次，退出后跟踪到收盘。
- [ ] 早盘分组为空和刷新失败均不清空已有名单。缺少上一交易日收盘名单时先尝试重建，失败则明确显示未知，不将空结果误当作有效快照。

## 验证依据

test_workbench_api.py、test_theme_cluster.py、test_core_roles.py，新增跨日和分组异常测试。

## Comments
