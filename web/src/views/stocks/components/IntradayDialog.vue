<script setup lang="ts">
import EChart from '../../../components/EChart.vue'
import { money, num, pctNum, trendClass } from '../../../format'

withDefaults(
  defineProps<{
    open?: boolean
    dialog?: any
    summary?: any
    warnings?: string[]
    canRefresh?: boolean
    hasData?: boolean
    option?: any
  }>(),
  {
    open: false,
    dialog: () => ({}),
    summary: () => ({}),
    warnings: () => [],
    canRefresh: false,
    hasData: false,
    option: null
  }
)

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'refresh'): void
}>()
</script>

<template>
  <div class="intraday-dialog-backdrop" v-if="open" @click="emit('close')"></div>
  <div class="intraday-dialog" v-if="open" role="dialog" aria-modal="true">
    <div class="intraday-dialog-head">
      <div class="intraday-dialog-title">
        <span class="mono">{{ dialog.code }}</span>
        <span class="strong">{{ dialog.name }}</span>
        <span class="badge info">{{ dialog.date }}</span>
      </div>
      <div class="intraday-dialog-meta">
        <span>昨收 {{ num(dialog.data?.preclose, 2) }}</span>
        <span>最新 {{ num(summary.last, 2) }}</span>
        <span :class="trendClass(summary.pct)">{{ pctNum(summary.pct, 2) }}</span>
        <span>高 {{ num(summary.high, 2) }} / 低 {{ num(summary.low, 2) }}</span>
        <span>成交额 {{ money(summary.amount) }}</span>
      </div>
      <div class="intraday-dialog-actions">
        <button class="btn btn-sm" v-if="canRefresh" :disabled="dialog.loading" @click="emit('refresh')">
          {{ dialog.loading ? '刷新中…' : '刷新' }}
        </button>
        <button class="btn btn-sm" @click="emit('close')">关闭</button>
      </div>
    </div>
    <div class="intraday-dialog-body">
      <div class="error-box" v-if="dialog.error">{{ dialog.error }}</div>
      <div class="intraday-dialog-warning" v-for="(reason, i) in warnings" :key="i">{{ reason }}</div>
      <div class="empty" v-if="dialog.loading">分时加载中…</div>
      <div class="empty" v-else-if="!hasData">暂无分时数据</div>
      <EChart v-else :option="option" class="intraday-dialog-chart" />
    </div>
  </div>
</template>

<style scoped lang="less">
.intraday-dialog-backdrop {
  position: fixed; inset: 0; z-index: 150; background: rgba(2, 8, 23, 0.68);
}
.intraday-dialog {
  position: fixed; z-index: 151; left: 50%; top: 50%; transform: translate(-50%, -50%);
  width: min(1080px, 96vw); max-height: 90vh;
  display: flex; flex-direction: column; overflow: hidden;
  border: 1px solid rgba(148, 163, 184, 0.28); border-radius: 12px;
  background: #0c1526; box-shadow: 0 24px 64px rgba(2, 8, 23, 0.72);
}
.intraday-dialog-head {
  flex: 0 0 auto; display: flex; align-items: center; gap: 12px; flex-wrap: wrap;
  padding: 10px 14px; border-bottom: 1px solid var(--border); background: rgba(15, 23, 42, 0.9);
}
.intraday-dialog-title { display: flex; align-items: center; gap: 8px; }
.intraday-dialog-meta { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; color: var(--muted); font-size: 11px; }
.intraday-dialog-actions { margin-left: auto; display: flex; align-items: center; gap: 8px; }
.intraday-dialog-body {
  flex: 1 1 0; min-height: 260px; padding: 12px 14px 16px;
  display: flex; flex-direction: column; overflow: hidden;
}
.intraday-dialog-warning {
  margin-bottom: 6px; padding: 4px 9px; border-radius: 6px;
  border: 1px solid rgba(245, 158, 11, 0.4); background: rgba(245, 158, 11, 0.10);
  color: #fde68a; font-size: 11px;
}
.intraday-dialog-chart { flex: 1 1 0; min-height: 240px; height: auto; width: 100%; }

@media (max-width: 900px) {
  .intraday-dialog-head { gap: 8px; }
  .intraday-dialog-meta { display: none; }
}
</style>
