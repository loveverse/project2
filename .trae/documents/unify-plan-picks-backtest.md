# 主线选强闭环：收尾实施计划

## 摘要

本次收尾把「收盘选强 → 次日计划 → 竞价调整 → 回测执行」彻底打通，且以**主线强度 Top N** 为唯一选股源：`/api/plan`、一键选强侧栏、回测三处读同一份 `select_daily_top` 结果。后端选股与回测算子已落地，剩余工作集中在**前端展示对齐、回测弱市开关、策略中文名、单测补齐与端到端验证**。

## 当前状态

已实现并需要保留的部分：

- `src/qd/predict/daily_selection.py`：`select_daily_top` 主线打分 Top N、弱市降仓、买点/触发区间/止损目标、`_legacy_view` 旧库回退。
- `src/qd/predict/plan_rules.py`：`trigger_range / pick_entry_mode / auction_view` 等计划-回测共用规则。
- `src/qd/predict/planner.py`：`make_plan` 改用 `select_daily_top`，`signals.strategy='mainline_strength'`，写入 `score_json/entry_mode/trigger_low/trigger_high/shares`。
- `src/qd/backtest/engine.py`：每日用 `select_daily_top` 生成 pending；`_execute_buys` 按 `entry_mode` 分流；弱市允许开仓并按 10%/5% 限仓。
- `signals.score_json` 列与迁移；`config/strategies.yaml` 的 `daily_selection` 配置。
- `src/qd/api/routes_plan.py`：合并竞价视图、`weak_market/position_cap/single_cap/top_n/auction_date`、`theme_tier/role/limit_up_price`。
- `web/src/views/stocks/components/PicksSidebar.vue`：改读 `/api/plan`，已展示弱市徽章、买点、触发区间、竞价动作、评分拆解。

待完成：

1. 回测 API 缺少 `allow_weak_trade` 覆盖入口，前端无法开关弱市试错。
2. 回测页策略开关只有 5 个、显示英文 key，未体现 8 策略 + 中文名。
3. 驾驶舱 `PlanPanel.vue` 仍按旧字段展示，没有买点/触发区间/股数/竞价列。
4. `tests/test_daily_selection.py` 尚未创建（当前只有间接覆盖）。
5. 后端进程仍是旧代码，需重启后验证 `/api/plan` 新字段。
6. 未用新选股跑最近一年回测，未与基线 `bt_20261106_223203`（胜率 60.21%，最大回撤 0.70%）对比。

## 变更清单

### 1. `web/src/format.ts`：策略中文名

新增：

- `STRATEGY_LABELS`：`dragon_capture=擒龙`、`second_wave=龙头二波`、`anomaly_second_wave=绕异动二波`、`first_board_to_second=首板进二`、`high_low_switch=高低切`、`catch_up=补涨`、`mainline_swing=主线波段`、`front_row_limit_up=前排打板`、`mainline_strength=主线选强`。
- `strategyLabel(name?: string)`：命中返回中文，否则原样返回，空值返回 `-`。

### 2. `web/src/views/backtest/index.vue`：8 策略 + 弱市开关

- 引入 `strategyLabel`。
- `strategyFlags` 补齐 8 个策略 key，默认 `true`（新增 `anomaly_second_wave`、`first_board_to_second`、`mainline_swing`）。
- 策略 chip 文案改为 `strategyLabel(name)`；chips 区域旁新增一个 checkbox chip「弱市试错（Top3 · 总仓≤10%）」，绑定 `const allowWeak = ref(true)`。
- `createRun` 请求体增加 `allow_weak_trade: allowWeak.value`，并保留 `strategies: strategyFlags.value`。
- 说明文字改为「选股与一键选强同源：主线强度 Top N；策略开关只影响加分项」。
- 报告表格：`by_strategy` 的 `g.key` 与逐笔成交的 `t.strategy` 全部经 `strategyLabel()` 显示，避免出现 `mainline_strength` 英文。

### 3. `src/qd/api/schemas.py` + `src/qd/api/routes_backtest.py`：弱市覆盖参数

- `BacktestRequest` 增加 `allow_weak_trade: bool | None = None`。
- `_apply_overrides` 在策略开关循环之后增加：

```python
if payload.allow_weak_trade is not None:
    out.setdefault("strategies", {}).setdefault("daily_selection", {})["allow_weak_trade"] = bool(payload.allow_weak_trade)
```

这样 `engine` 里已有的 `ds_cfg.get("allow_weak_trade", True)` 直接生效，无需再改引擎。

### 4. `web/src/views/cockpit/components/PlanPanel.vue`：计划列对齐

- 引入 `strategyLabel`、`actionLabel`、`pct`。
- 表格新增 4 列（放在「策略」与「买入条件」之间）：
  - **买点**：`entry_mode` 映射 `limit_seal=打板`、`auction=竞价`、`open=低吸`、`none=不可买`；用 `badge` 着色。
  - **触发区间**：`trigger_low ~ trigger_high`（两位小数）。
  - **股数**：`c.shares`。
  - **竞价**：`actionLabel(c.auction_action || 'pending')`，附 `pctNum(c.auction_pct)`（有值时）。
- 标题行追加弱市徽章：`plan.weak_market` 时显示「弱市试错 · 总仓≤{{ pct(plan.position_cap) }} · 单票≤{{ pct(plan.single_cap) }}」。
- 空态文案改为 `plan.block_reason || '当前分组暂无候选'`；底部增加「竞价日 {{ plan.auction_date || '-' }}」。
- 「策略」列继续用 `c.strategies`，但通过 `strategyLabel` 映射后以 ` / ` 连接。

### 5. `tests/test_daily_selection.py`（新建）

用 `tmp_db` + 最小 `market_daily/stock_daily_features/trade_calendar`，`monkeypatch daily_selection.collect` 返回固定 `Candidate`（无主线层级时走 `_legacy_view`，行为确定）：

1. **弱市不空仓**：`market_daily.stage='冰点'`，5 个候选 → `weak_market=True`、`top_n=3`、`position_cap=0.10`、`single_cap=0.05`，可买候选 3 只。
2. **正常市 Top N**：显式 `weak=False`，5 个候选 → `top_n=10`，候选全保留。
3. **买点保留**：候选 `entry_mode='limit_seal'` 原样返回，不被覆盖为 `open/auction`。
4. **一字板不可买**：`stock_daily_features.is_one_word=True` 的候选 `entry_mode='none'`、`position_hint=0`，排到可买列表之外。
5. **触发区间**：`plan_rules.trigger_range` 对 1 进 2 与非 1 进 2 分别落在 `ref*1.02 ~ min(ref*1.07, limit_up*0.99)` 与 `ref*0.99 ~ min(ref*(1+cap), limit_up*0.99)`。

### 6. 后端重启与数据刷新（实施时执行）

- 停止当前提供 `/api/plan` 的旧后端任务（job `job-1a652cd8add5447aae4c27dbe03ac984`），用 `python -m qd serve --host 127.0.0.1 --port 8000` 重新启动（不带 `--scheduler`，避免与仍在跑的分时归档/任务进程冲突）。
- 不要重跑已有的 6 个后台任务；若分钟归档仍在执行，等其完成。

## 假设与决策

- 唯一选股源为 `select_daily_top`；8 个策略仅作为加分项，`signals.strategy` 固定写 `mainline_strength`，前端统一显示「主线选强」。
- 弱市默认 `allow_weak_trade=true`（Top3、总仓 10%、单票 5%）；回测传 `false` 可做「弱市空仓」对照。
- `/api/stocks/picks` 保留 legacy，不再有前端调用。
- 竞价日固定为计划日的下一交易日（`plan_rules.auction_view`），不改表结构。
- 回测只做一年区间；验收看「胜率、最大回撤、弱市交易数」三项，不强制优于基线。

## 验证

1. **单测**：`python -m pytest tests/test_daily_selection.py tests/test_plan_executable.py tests/test_backtest_engine.py tests/test_auction.py -q`；再跑全量 `python -m pytest --no-testmon -q`。
2. **构建**：`web` 目录 `npm run build`，确认无 TypeScript/Less 报错。
3. **接口**（重启后）：
   - `GET /api/plan?date=2026-11-06`：`weak_market=true`、`position_cap=0.10`、`single_cap=0.05`、`top_n=3`、`auction_date=2026-11-09`；候选含 `theme_tier/role/shares/score_breakdown/entry_mode/trigger_low/high/limit_up_price/auction_action`。
   - `GET /api/plan?date=2026-11-04`：`weak_market=false`、`top_n=10`，候选数与选股结果一致。
4. **一年回测**：`POST /api/backtest/runs`（最近一年、`allow_weak_trade=true`、`auction_mode=archive_first`）后台执行；完成后在回测页读取胜率/最大回撤/交易数，并与 `bt_20261106_223203` 对比记录。
5. **同源抽查**：任选 3 个交易日，核对回测 `trades` 的买入代码/买点与同日 `/api/plan` 候选一致。
6. **浏览器**：股票库「主线选强」侧栏在弱市日显示弱市徽章与 Top3、买点/触发/竞价/股数齐全，买入按钮预填价格与股数；回测页显示 8 个中文策略与「弱市试错」开关。

## 风险

- 弱市试错会增加交易数与回撤，需用 Top3 + 10% 总仓约束；回测结果不达预期时先调 `score_weights` 与 `min_score`。
- 新评分模型未经长期样本校准，前端保留分项拆解便于人工判断。
- 策略从硬门控变加分项后，个别策略专属条件不再单独排除个股；监管、题材终结、ST、跌停仍是硬过滤。
- 冰点/退潮试错仓位可能被次日 `_force_stage_exit` 快速减掉，属于预期行为。
