# 10 验证盘中换机和一年滚动保留

Status: needs-triage
Blocked by: 06, 09

[任务总览](../spec.md) · 第 5 阶段 · 归档与回测验收

## 目标

跨设备接续当日核心股跟踪，保证离线恢复不会重新引入过期记录。

## 涉及模块

- [sync/minute_archive.py](../../../server/qd/sync/minute_archive.py)
- [sync/minute_cache.py](../../../server/qd/sync/minute_cache.py)
- [sync/startup_sync.py](../../../server/qd/sync/startup_sync.py)
- [scheduler.py](../../../server/qd/scheduler.py)

## 建议做法

提议名单新增时同步代码和首次入选时间，盘后同步行情定稿与独立的收盘名单。按已收盘交易日往前 12 个自然月计算保留窗口。只清理受管理的核心股 1 分钟记录和仓库当前版本的过期分区。旧全市场样本隔离保留，不自动改写 Git 历史。

## 验收标准

- [ ] 甲上午同步入选股票，股票午后退出，乙启动后仍跟踪至收盘。甲未上传时明确指出无法保证恢复。跨机合并累计名单取并集，收盘名单不合并盘中退出股票。
- [ ] 覆盖窗口边界、闰年、节假日和离线设备。到期记录从当前数据集退出，窗口内记录仍在。离线电脑补传不能复活过期数据。
- [ ] 在临时库执行清理前后差异检查，保证 5 分钟 K、日 K、复权因子、旧样本和独立竞价数据未误删。分别测量工作区和 Git 历史占用。

## 验证依据

新增双机换手、到期清理及历史数据隔离测试，复跑 test_minute_api.py、test_minute_archive.py。

## Comments
