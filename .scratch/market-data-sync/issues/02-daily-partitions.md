# 02 导出日线分区并验证可恢复性

Status: resolved
Blocked by: 01

[任务总览](../spec.md) · 第 1 阶段 · 日 K 与复权因子

## 目标

建立与代码仓分离的本地数据目录，使第二台电脑可以从文件恢复日线行情。

## 涉及模块

- [store/db.py](../../../server/qd/store/db.py)
- [store/repository.py](../../../server/qd/store/repository.py)
- [sync/history_sync.py](../../../server/qd/sync/history_sync.py)
- [cli.py](../../../server/qd/cli.py)

## 建议做法

按交易日写入不复权日 K 和复权因子，附交易日历、带上市区间的股票基础信息。建议使用 Parquet + Zstd。清单记录格式版本、日期、来源、行数、校验值及完整性。临时写入、读回校验通过后才发布。修复数据缺口时沿用因子联动。

## 验收标准

- [x] 在两个临时目录间导出并导入。按代码与日期双向核对行情、成交量额、复权因子、状态，六位代码保留前导零。
- [x] 连续两次导出同一批数据不产生文件或清单差异。修正一天只更新涉及分区，校验失败时上一版仍可读。
- [x] 导出清单不包含 DuckDB 主文件、WAL、持仓、交易流水、环境变量或凭据。记录实际压缩大小、耗时和内存峰值。

## 验证依据

test_history_sync.py、test_sync_incremental.py，新增临时目录往返和损坏文件测试。

## Comments

2027-01-02 已完成本机验证。见[第一阶段验收报告](../phase-1.md)和[自动化测试](../../../server/tests/test_daily_archive.py)。
