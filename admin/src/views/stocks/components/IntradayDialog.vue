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

function onVisible(value: boolean) {
  if (!value) emit('close')
}
</script>

<template>
  <el-dialog
    :model-value="open"
    width="min(1080px, 96vw)"
    align-center
    append-to-body
    destroy-on-close
    class="intraday-dialog-el"
    @update:model-value="onVisible"
  >
    <template #header>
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
          <el-button
            v-if="canRefresh"
            size="small"
            :loading="dialog.loading"
            @click="emit('refresh')"
          >
            {{ dialog.loading ? '刷新中…' : '刷新' }}
          </el-button>
        </div>
      </div>
    </template>

    <div class="intraday-dialog-body">
      <el-alert
        v-if="dialog.error"
        :title="dialog.error"
        type="error"
        :closable="false"
        show-icon
        class="intraday-dialog-alert"
      />
      <div class="intraday-dialog-warning" v-for="(reason, i) in warnings" :key="i">{{ reason }}</div>
      <div class="empty" v-if="dialog.loading && !hasData">分时加载中…</div>
      <div class="empty" v-else-if="!hasData">暂无分时数据</div>
      <EChart v-else :option="option" class="intraday-dialog-chart" />
    </div>
  </el-dialog>
</template>

<style scoped lang="less">
.intraday-dialog-head {
  display: flex; align-items: center; gap: 12px; flex-wrap: wrap;
  padding-right: 24px;
}
.intraday-dialog-title { display: flex; align-items: center; gap: 8px; }
.intraday-dialog-meta { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; color: var(--muted); font-size: 11px; }
.intraday-dialog-actions { margin-left: auto; display: flex; align-items: center; gap: 8px; }
.intraday-dialog-body { display: flex; flex-direction: column; gap: 6px; }
.intraday-dialog-alert { margin-bottom: 2px; }
.intraday-dialog-warning {
  padding: 4px 9px; border-radius: 6px;
  border: 1px solid rgba(245, 158, 11, 0.4); background: rgba(245, 158, 11, 0.10);
  color: #fde68a; font-size: 11px;
}
.intraday-dialog-chart { width: 100%; height: min(60vh, 460px); }

@media (max-width: 900px) {
  .intraday-dialog-head { gap: 8px; }
  .intraday-dialog-meta { display: none; }
}
</style>
