<script setup lang="ts">
import { money, num, signed, trendClass } from '../../../format'

withDefaults(
  defineProps<{
    indices?: any[]
    metrics?: any
  }>(),
  {
    indices: () => [],
    metrics: () => ({})
  }
)
</script>

<template>
  <div class="index-strip">
    <div class="index-card" v-for="idx in indices" :key="idx.code">
      <span class="index-name">{{ idx.name || idx.code }}</span>
      <span class="index-close">{{ num(idx.close, 2) }}</span>
      <span class="index-pct" :class="trendClass(idx.pct_chg)">{{ signed(idx.pct_chg) }}%</span>
    </div>
    <div class="index-card index-breadth">
      <span class="index-name">市场</span>
      <span class="breadth-line">
        <b class="up">{{ num(metrics.zt_count) }}</b> 涨停
        / <b class="down">{{ num(metrics.dt_count) }}</b> 跌停
      </span>
      <span class="breadth-line muted">成交额 {{ money(metrics.total_amount) }}</span>
    </div>
  </div>
</template>

<style scoped lang="less">
.index-strip {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 10px;
  margin-bottom: 16px;
}
.index-card {
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--panel);
}
.index-name { color: var(--muted); font-size: 12px; }
.index-close { font-size: 18px; font-weight: 700; font-variant-numeric: tabular-nums; }
.index-pct { font-size: 12px; font-weight: 700; }
.index-breadth { justify-content: center; }
.breadth-line { color: var(--text); font-size: 12px; }

@media (max-width: 860px) {
  .index-breadth { grid-column: 1 / -1; flex-direction: row; justify-content: space-between; flex-wrap: wrap; }
  .index-strip { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
</style>
