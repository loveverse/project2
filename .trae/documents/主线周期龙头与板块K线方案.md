# 主线周期龙头与板块 K 线方案

## Context

当前「主线分组」的 `cycle_leader` 由 `max_boards*1000 + zt_days*100 + pct_sum` 选出，机器人分组因此把襄阳轴承标成总龙。用户的实际口径是：

- 机器人周期从 2026-10-16 启动（大业股份首板，10-19 爆发），周期龙应是大业股份，且整个周期固定；
- 二波阶段由先上板的个股担任阶段龙（用户举例为福莱新材，襄阳轴承后上板）；
- 周期内涨幅最高的个股单独标为涨幅龙，被超过时更新；
- 主线分组要能看到该板块的连板梯队，不只看当日核心股；
- 点击板块可打开板块指数 K 线，并在 K 线上标注每一阶段的阶段龙。

现有 `_cycle_leader_of`、`_stage_of` 只有最终阶段和单一龙头，没有启动首板、涨幅龙、阶段区间；`core_roles` 只纳入当日涨停股；板块指数没有现成 OHLC 接口，官方板块数据只覆盖 126 个且停在 11-03。

已核对真实数据：
- 机器人 10-16 有 3 家涨停：大业股份（09:37 首封）、铭科精技（11:09）、浙江仙通（13:09），周期起点已是 10-16。
- 11-10 福莱新材、襄阳轴承都是 1 板，但 11-10 涨停原因为 inferred，`first_seal_time` 为空；11-11 襄阳 10:43 首封、福莱 13:39 首封。因此阶段龙需要「首封时间缺失时回退到周期内更早出现」的规则，才能得到用户预期的福莱新材。

## 确认后的口径

1. **周期龙**：周期启动首板（机器人=大业股份 603278），整周期固定；tie-break 首封时间早、当日涨幅/成交额大。
2. **阶段龙**：
   - 一阶段 = 周期龙；
   - 二阶段起，阶段起点取「新龙头首次涨停日」（机器人本轮为 11-10，而不是 11-11）；
   - 排序：阶段内首封时间最早 → 首封缺失时用周期内首次涨停日更早 → 阶段内涨停天数多 → 板数高；
   - 阶段内每日重算，但只有候选在首要指标上严格更优才替换，避免标签抖动。
3. **涨幅龙**：周期起点前收盘 → 展示日收盘的当前涨幅最高者（机器人当前为襄阳轴承），同时返回峰值涨幅；被超过时更新。
4. **分组选股**：当日涨停股 ∪ 周期内最高板 ≥2 的连板股 ∪ 三种龙头（即使当日未涨停），按 code 去重，上限 30 只；排序 周期龙→阶段龙→涨幅龙→当日板数→涨幅→成交额。
5. **板块 K 线**：官方 BK OHLC 优先；官方缺失/过期时用成分股真实 OHLC 合成等权 K 线；阶段区间用底色标注，阶段起点标注阶段龙名称。

## 实现步骤

### 1. 周期与阶段引擎（`src/qd/features/theme_cluster.py`）

- 新增 `_cycle_members(day_rows, dates, start)`：返回周期内每只股的 `max_boards / zt_days / first_date / last_date / first_seal_time / pct_sum / dt_days`。
- 重写 `_stage_of` 为 `_stage_ranges(...)`，返回完整区间：
  ```python
  [{"stage": 1, "start": "2026-10-16", "end": "2026-10-22",
    "leader": {"code": "603278", "name": "大业股份"},
    "leader_reason": "启动首板"}]
  ```
  - 阶段切换沿用现有「原龙头断板 + 新高度股接棒 + 新高度低于原峰值」规则；
  - 阶段起点改为新龙头在周期内的首次涨停日（如 11-10），不再等它成为最高板的次日。
  - `_stage_of` 保留为取末段的薄包装，兼容旧调用。
- 新增 `_cycle_leaders(day_rows, dates, start, stages)`：
  - `launch_leader`：周期起点 fresh 首板；tie-break 首封时间/涨幅/成交额；
  - `gain_leader`：当前涨幅最高，附 `gain_peak`、`peak_date`；
  - `stage_leader`：末段阶段龙；
  - 周期起点：沿用现有「活跃段首个 ≥3 家」；若前一天/前两天是 fresh 首板且其后 5 日题材达到 ≥5 家，则把起点前移到该首板日（机器人仍为 10-16）。
- `theme_cycle` 返回新增字段：`cycle_launch_leader`、`cycle_gain_leader`、`cycle_stages`、`stage_leader`、`cycle_leader`（兼容旧字段，值改为周期龙）。
- `_cycle_fields()` 同步透传，`build_theme_tree` 节点带上这些字段。
- 数据来源：`zt_frame` 已含 `boards/pct_chg/first_seal_time`；涨跌幅、跌停、收盘价从 `stock_daily_features` 按 `dates + review_category` 批量取一次，避免逐股查库。

### 2. 分组选股扩展（`src/qd/features/core_roles.py`）

- 删除 `build_core_matrix` 中重复调用 `theme_cycle` 的分支，复用 `build_theme_tree` 同口径结果。
- universe 改为「当日涨停 ∪ 周期连板股（`max_boards>=2`）∪ 三种龙头」，用一次 SQL 批量补非涨停股的当日行情（`_feature_rows(db, codes, target)`，缺失时回退最近一日）。
- 每行新增：`tags`（周期龙/阶段龙/涨幅龙/角色）、`cycle_max_boards`、`cycle_zt_days`、`cycle_gain`、`is_cycle_member`。
- 角色赋值不再把周期龙覆盖成「总龙」；三龙标签优先展示，其他角色（板块龙/补涨龙/中军等）保留。
- 排序：周期龙 → 阶段龙 → 涨幅龙 → 当日板数 → 涨幅 → 成交额；上限 30 只。

### 3. 板块 K 线接口（`src/qd/api/routes_market.py`）

新增 `GET /api/themes/{theme}/bars?start&end`：

```json
{
  "theme": "机器人", "available": true,
  "source": "official|equal_weight",
  "base": 100, "base_date": "2026-10-16",
  "rows": [{"date":"...","open":..,"high":..,"low":..,"close":..,"volume":..,"amount":..,"pct_chg":..}],
  "cycle": {"cycle_start":"2026-10-16","launch_leader":{...},"gain_leader":{...},"stage_leader":{...}},
  "stages": [{"stage":1,"start":"...","end":"...","leader":{"code","name"},"leader_reason":"..."}],
  "warnings": []
}
```

- 官方路径：`theme_index_daily` 中 `source in ('eastmoney','official')` 且 OHLC 非全等、覆盖到最近 3 个交易日；按基期 100 归一化。
- 合成路径：
  - 成员 = `stock_theme_membership` 的概念名经 `theme_review.classify_row(tags=[theme_name])` 归入当前复盘分类的股票，排除风格/行业；按最新成交额取前 200；再并入区间内 `review_category==theme` 的涨停股。
  - 逐日取 `daily_bars`：`r_open=mean(open/preclose-1)`、`r_high`、`r_low`、`r_close`；`index_open=prev_close*(1+r_open)`，high/low/close 同理；amount/volume 求和；首日基期 100。
  - 有效成分 <2 或数据不足 → `available:false` + warnings。
- 阶段区间直接复用步骤 1 的 `cycle_stages`。
- 进程内 LRU 缓存（key=theme+start+end+最新交易日，TTL 300s，最多 64 项），不写库。

### 4. 前端

- `web/src/views/stocks/components/WorkbenchSidebar.vue`
  - 分组头新增「板块K」按钮（`@click.stop`），emit `open-theme`；
  - 分组头展示三行标签：`周期龙 大业股份`、`阶段龙 福莱新材`、`涨幅龙 襄阳轴承`，去重后换行，不横向溢出；
  - 个股行展示 `tags` 与 `周期X板`，非当日涨停股用弱化样式。
- `web/src/views/stocks/index.vue`
  - 新增 `themeMode`、`selectedTheme`、`themeBars`、`themeStages`、`themeLoading/Error`；
  - 收到 `open-theme` 后请求 `/api/themes/{theme}/bars`，主区切换到板块模式；
  - 新增 `ThemeChartPanel.vue`（或等价的独立面板），避免改动现有个股工具栏/状态栏的耦合逻辑；面板头部显示板块名、三种龙头与「返回个股」按钮。
- 新增 `web/src/views/stocks/chart/themeDaily.ts`
  - 复用 `daily.ts` 的 K 线样式与 `dailyOverlays.ts` 的 `markArea`/`markPoint`；
  - 阶段区间用交替底色，label `一阶段 大业股份`；阶段起点用 markPoint 标注阶段龙；
  - tooltip 显示阶段、阶段龙、当日涨跌幅。
- 分组节点新增 `has_index`，无板块指数时「板块K」按钮禁用并提示。

### 5. 测试

- `tests/test_theme_cluster.py`（合成数据）：
  - 周期起点回填到启动首板日；
  - `cycle_launch_leader` 固定、`cycle_gain_leader` 被超过后更新；
  - `cycle_stages` 区间连续、阶段起点为新龙头首次涨停日；
  - 阶段龙优先首封时间，首封缺失时回退更早出现。
- `tests/test_core_roles.py`：
  - 非当日涨停的周期连板股仍返回；三种龙头唯一；无重复 code；上限 30。
- 新增 `tests/test_theme_bars.py`：
  - 官方 BK 路径归一化到 100；
  - 合成路径 OHLC 不全等、amount 求和、基期 100；
  - `stages` 与 `cycle_stages` 一致；无成分时 `available:false`。
- `tests/test_workbench_api.py`：groups 节点包含三种龙头字段与 `has_index`。
- 真实数据人工核对（只读脚本，不写测试）：
  - 机器人 `cycle_start=2026-10-16`、`launch_leader=603278 大业股份`；
  - 当前涨幅龙=000678 襄阳轴承（113%），峰值涨幅 116.6% 归大业；
  - 11-11 所在阶段 leader=605488 福莱新材（阶段起点 11-10，首封缺失按周期内更早出现）；
  - `/api/themes/机器人/bars` 返回 ≥2 条 OHLC 与 5 段阶段区间。

## 验证

1. 后端：`pytest -q --no-testmon` 全量通过。
2. 前端：`web` 下 `npm run build` 成功。
3. 浏览器：
   - 机器人分组显示「周期龙 大业股份 / 阶段龙 福莱新材 / 涨幅龙 襄阳轴承」；
   - 分组内能看到周期连板股与三种龙头，无重复；
   - 点击「板块K」打开机器人板块 K 线，阶段区间底色与阶段龙标注正确，可返回个股。
4. 性能：`/api/workbench/groups` 仍为轻量接口；板块 K 线首次请求允许 1~2 秒，缓存后 <300ms。

## 风险

- 阶段龙在 11-10 依赖「首次涨停日早」兜底，因为该日涨停原因为 inferred、无首封时间；需在标签旁注明数据来源（首封/回退）。
- 动态分类没有统一官方 BK 时走成分股合成，成分集合是当前 membership，存在轻微幸存者偏差；接口返回 `source=equal_weight` 并在前端标注。
- 周期/阶段规则改动会影响所有分组和核心个股，需保留 `cycle_leader` 旧字段做兼容，并同步更新现有测试。
