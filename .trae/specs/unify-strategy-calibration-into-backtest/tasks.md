# Tasks

- [x] Task 1: 移除独立学习入口，统一到回测
  - [x] SubTask 1.1: 前端删除 `views/learn/index.vue`，移除 `WorkspaceTab` 中的 `learn`、`WORKSPACE_TABS` 学习标签与 `stocks/index.vue` 的 LearnView 挂载
  - [x] SubTask 1.2: `/learn` 路由改为重定向到 `/stocks?view=backtest`
  - [x] SubTask 1.3: 后端将 `routes_learn.py` 的 status/profile/params/calibrations/shadows/recalibrate/rollback/lock/report 接口迁移到 `routes_backtest.py` 的 `/api/backtest/strategy/*`，移除旧路由注册
  - [x] SubTask 1.4: 更新 `tests/test_api.py` 中 `/api/learn/status` 引用并验证新路径可用

- [x] Task 2: 回测策略字段与策略注册表
  - [x] SubTask 2.1: 在 `config/strategies.yaml` 增加 `strategy_profiles`，内置 `short_term_limitup`（label、enabled_strategies、selection、calibration）
  - [x] SubTask 2.2: `BacktestRequest`、`backtest_runs` 表、回测结果增加 `strategy_profile` 字段，缺省 `short_term_limitup`
  - [x] SubTask 2.3: 回测引擎与 `select_daily_top` 按所选策略应用 `enabled_strategies` 与 `selection`，结果返回策略标识
  - [x] SubTask 2.4: 回测页增加策略选择器，历史回测列表展示策略

- [x] Task 3: 每日策略校准快照与信号
  - [x] SubTask 3.1: 新增情绪校准快照模块，输出大盘情绪、微盘股情绪、个股高度、晋级率、绕异动状态
  - [x] SubTask 3.2: 快照落库并在回测/接口中可查询（扩展 `regime_daily` 或新增快照表）
  - [x] SubTask 3.3: 校准建议纳入 `height_break`、`promotion_break`、`anomaly_30d_break`、`micro_weak`，所有变动受 ±10% 护栏限幅
  - [x] SubTask 3.4: 自适应回测接入新信号，补充单测：高度突破提高进攻、情绪走弱收缩、校准不使用未来数据
  - [x] SubTask 3.5: 快照与校准依据记录中文说明，便于在回测页追溯

- [x] Task 4: 策略版本管理
  - [x] SubTask 4.1: 新增 `strategy_versions` 表（version、profile、label、params_json、metrics_json、source、status、pinned、note、created_at）
  - [x] SubTask 4.2: 新增版本读写模块，支持保存、列表、启用、锁定、回滚，并维护 `active_strategy_version` 状态
  - [x] SubTask 4.3: 回测完成支持手动保存版本；自动校准生成新版本且不覆盖 pinned 版本
  - [x] SubTask 4.4: 新增 `/api/backtest/strategy/versions*` 接口
  - [x] SubTask 4.5: 回测页增加版本列表，支持保存、锁定、启用、回滚

- [x] Task 5: 回测页整合校准界面
  - [x] SubTask 5.1: 把情绪快照、策略参数、校准记录、影子验证、学习日报迁入回测页
  - [x] SubTask 5.2: 校准操作（评估/应用/锁定/回滚）在回测页完成，并展示每次校准的触发信号

- [x] Task 6: 清理与回归验证
  - [x] SubTask 6.1: 同步调整 scheduler/cli 中「学习日报/校准」的内部命名与提示，保持功能可用
  - [x] SubTask 6.2: 运行全量 pytest 与前端构建
  - [x] SubTask 6.3: 浏览器验收回测页策略选择、校准与版本操作

# Task Dependencies
- Task 2 依赖 Task 1（接口与页面归属先确定）
- Task 3 依赖 Task 2（校准需要绑定策略）
- Task 4 依赖 Task 2、Task 3（版本快照包含策略与校准参数）
- Task 5 依赖 Task 1、Task 2、Task 3、Task 4
- Task 6 依赖 Task 1-5
