<script setup lang="ts">
import StageBadge from '../../../components/StageBadge.vue'
import MetricCard from '../../../components/MetricCard.vue'
import { money, num, pct, pctNum } from '../../../format'

withDefaults(
  defineProps<{
    cycle?: any
    metrics?: any
    canOpen?: boolean
    exposureMult?: number
    stageForbidden?: boolean
  }>(),
  {
    cycle: () => ({}),
    metrics: () => ({}),
    canOpen: false,
    exposureMult: 1,
    stageForbidden: false
  }
)
</script>

<template>
  <div class="panel">
    <div class="panel-body">
      <div class="stage-summary">
        <div>
          <div class="muted tiny">当前阶段</div>
          <div style="margin-top:10px"><StageBadge :stage="cycle.stage" size="lg" /></div>
          <div class="tiny muted" style="margin-top:10px">
            原始 {{ cycle.raw_stage || '-' }} · 置信度 {{ cycle.confidence != null ? Number(cycle.confidence).toFixed(2) : '-' }}
          </div>
        </div>
        <div class="risk-badges">
          <span class="badge info">情绪热度 {{ num(cycle.heat, 1) }}</span>
          <span class="badge info">仓位上限 {{ pct(cycle.position_suggestion) }}</span>
          <span class="badge" :class="canOpen ? 'success' : 'danger'">
            {{ canOpen ? '允许新开仓' : '禁止新开仓' }}
          </span>
          <span class="badge" :class="exposureMult < 1 ? 'warn' : 'muted'">
            {{ exposureMult < 1 ? `回撤刹车 ×${exposureMult.toFixed(2)}` : '无刹车' }}
          </span>
          <span class="badge muted">{{ stageForbidden ? '冰点/退潮禁开' : '阶段可开' }}</span>
        </div>
      </div>
    </div>
  </div>

  <div class="grid grid-4" style="margin-top:16px">
    <MetricCard label="涨停家数" :value="num(metrics.zt_count)" :foot="`跌停 ${num(metrics.dt_count)} · 炸板 ${num(metrics.broken_count)}`" />
    <MetricCard label="封板率" :value="pct(metrics.seal_rate)" :foot="`炸板率 ${pct(metrics.broken_rate)}`" />
    <MetricCard label="最高板" :value="num(metrics.max_board)" :foot="`平均板 ${num(metrics.avg_board, 1)} · 3板+ ${num((metrics.zt_3_count || 0) + (metrics.zt_4plus_count || 0))}`" />
    <MetricCard label="晋级率" :value="pct(metrics.promotion_rate_all)" :foot="`1→2 ${pct(metrics.promotion_1to2)} · 2→3 ${pct(metrics.promotion_2to3)} · 3→4+ ${pct(metrics.promotion_3to4plus)}`" />
    <MetricCard label="昨涨停溢价" :value="pctNum(metrics.prev_zt_median_ret)" :foot="`均值 ${pctNum(metrics.prev_zt_avg_ret)} · 上涨占比 ${pct(metrics.prev_zt_up_ratio)}`" :tone="Number(metrics.prev_zt_median_ret) >= 0 ? 'up' : 'down'" />
    <MetricCard label="成交额" :value="money(metrics.total_amount)" :foot="`近5日变化 ${pct(metrics.amount_chg_5d)}`" />
    <MetricCard label="市场锚" :value="cycle.anchor?.code || '-'" :small="true" :foot="`${cycle.anchor?.boards || 0} 板 · ${cycle.anchor?.state || '-'}`" />
    <MetricCard label="题材集中度" :value="pct(metrics.theme_top_concentration)" :foot="`HHI ${num(metrics.theme_hhi, 2)} · 3家+题材 ${num(metrics.theme_count_ge3)}`" />
  </div>
</template>

<style scoped lang="less">
.stage-summary {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}
.risk-badges { display: flex; flex-wrap: wrap; gap: 8px; }
</style>
