# Checklist

## 题材簇与动态层级

- [x] 题材归属使用 `stock_limit_reason.primary_theme_name`
- [x] 缺失日期用 `theme_daily` 概念强度映射兜底
- [x] 父级为空壳且仅一个子题材时提升为一级，避免“科技 > 半导体”无意义层级
- [x] 状态复用 `ladder.classify_theme_state`
- [x] 2026-11-04：科技 44 家，下挂半导体/算力/PCB/先进封装/半导体设备；机器人 11 家独立成一级
- [x] 2026-11-10：机器人 29、新能源 12、华为概念 10、政策区域 10
- [x] `tests/test_theme_cluster.py` 通过

## 大盘风格

- [x] 输出量能分位、2 万亿阈值、小票占比、双创 5 日/单日超额、科技涨停占比
- [x] 2026-11-04 判定科技主升，2026-11-03 判定微盘抱团
- [x] 跷跷板按 5 日滚动展示，并标注仅作辅助
- [x] `tests/test_market_style.py` 通过

## 概念级角色

- [x] 总龙、板块龙、二波、先于、卡位、中军、补涨、跟风
- [x] 合成父级题材自动聚合子题材涨停股
- [x] 最高板为 1 时总龙退化为先锋
- [x] `tests/test_core_roles.py` 通过
- [x] 周期龙头断板也固定在首位，其余按当日板数/涨幅/成交额排序
- [x] 二阶段高度股记为「补涨龙」
- [x] 二阶段龙头断板补涨接棒的用例通过

## 运行周期分组

- [x] 最近 20 个交易日统计题材簇涨停家数，连续 3 日不活跃判定周期结束
- [x] 周期起点取首个涨停 ≥ 3 家的交易日
- [x] 分组按周期未结束优先、运行周期天数降序排列
- [x] 当日无涨停但周期未结束的题材仍展示，状态为「分歧」
- [x] 分组头展示周期天数（窗口截断时带 +）、阶段与周期龙头
- [x] `tests/test_theme_cluster.py` 覆盖周期排序、周期存续与周期结束

## 工作台接口

- [x] `/api/workbench/groups` 返回 `date / style / theme_tree / selected_theme / core`
- [x] `/api/workbench/core` 支持单题材刷新
- [x] `/api/workbench/snapshot` 保留完整快照并单区块降级
- [x] `tests/test_workbench_api.py` 通过

## 单工作台前端

- [x] `/`、`/workbench` 进入 `/stocks`
- [x] 左侧「主线分组」展示风格 + 题材簇 + 组内核心个股
- [x] 组内支持合成父级与二级题材切换
- [x] 点击个股在主区加载 K 线，不跳页面
- [x] 驾驶舱/回测/学习/知识库在 `/stocks` 内切换
- [x] `/cockpit`、`/review`、`/backtest`、`/learn`、`/knowledge`、`/portfolio` 自动落到页内
- [x] 独立 `/workbench` 四区页面已删除

## 验证与回归

- [x] 后端 `pytest -q --no-testmon` 全部通过
- [x] 前端 `npm run build` 成功
- [x] 浏览器验收：主线分组、机器人展开、个股 K 线、驾驶舱页内渲染
- [x] 浏览器控制台无报错
- [x] `WorkbenchSidebar.vue` 样式为 `scoped`，无 `&-`、`&__` 简写

## 验收记录

- 轻量接口 `/api/workbench/groups` 实测约 1.7 秒
- 2026-11-10 默认视图：微盘抱团，17 个一级分组，机器人 29 只核心股
- 2026-11-04：科技主升，总龙金安国纪；点击半导体后切换为正帆科技领衔
- 已知口径：2026-11-10 同花顺涨停原因缺失，已用 `theme_daily` 概念强度映射兜底并标注 `data_note`
