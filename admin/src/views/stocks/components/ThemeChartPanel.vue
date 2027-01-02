<script setup lang="ts">
import { computed } from 'vue'
import KlineChart from './KlineChart.vue'
import { themeDailyOption } from '../chart/themeDaily'

const props = withDefaults(
  defineProps<{
    theme?: any
    bars?: any
    loading?: boolean
    error?: string
    enableKeyboard?: boolean
  }>(),
  {
    theme: null,
    bars: null,
    loading: false,
    error: '',
    enableKeyboard: true
  }
)

const emit = defineEmits<{ (e: 'back'): void }>()

const rows = computed(() => (Array.isArray(props.bars?.rows) ? props.bars.rows : []))
const hasRows = computed(() => rows.value.length > 0)
const option = computed(() => themeDailyOption(props.bars?.rows || [], props.bars?.stages || []))
const themeName = computed(() => String(props.theme?.theme || props.bars?.theme || '板块'))
const cycleStart = computed(() => String(props.bars?.cycle?.cycle_start || props.theme?.cycle_start || ''))
const resetKey = computed(
  () => `${themeName.value}|${props.bars?.source || ''}|${props.bars?.rows?.length || 0}`
)
const sourceText = computed(() => {
  const source = String(props.bars?.source || '')
  if (source === 'official') return '官方'
  if (source === 'equal_weight') return '等权合成'
  return source
})
const emptyText = computed(
  () => String(props.bars?.warnings?.[0] || '暂无板块 K 线数据')
)

const leaderItems = computed(() => {
  const cycle = props.bars?.cycle || {}
  const theme = props.theme || {}
  const items: { label: string; name: string; cls: string; extra: string }[] = []
  const launch = String(cycle.launch_leader?.name || theme.cycle_launch_leader?.name || theme.cycle_leader?.name || '')
  const stage = String(cycle.stage_leader?.name || theme.stage_leader?.name || '')
  const gain = String(cycle.gain_leader?.name || theme.cycle_gain_leader?.name || '')
  const gainNow = Number(cycle.gain_leader?.gain_now ?? theme.cycle_gain_leader?.gain_now)
  if (launch) items.push({ label: '周期龙', name: launch, cls: 'theme-leader-danger', extra: '' })
  if (stage) items.push({ label: '阶段龙', name: stage, cls: 'theme-leader-warn', extra: '' })
  if (gain) {
    const extra = Number.isFinite(gainNow) && gainNow > 0 ? `+${(gainNow * 100).toFixed(0)}%` : ''
    items.push({ label: '涨幅龙', name: gain, cls: 'theme-leader-info', extra })
  }
  return items
})
</script>

<template>
  <div class="theme-panel">
    <div class="theme-panel-head">
      <div class="theme-head-main">
        <span class="theme-name">{{ themeName }}</span>
        <span class="theme-source" v-if="sourceText">来源 {{ sourceText }}</span>
        <span class="theme-cycle-start" v-if="cycleStart">周期 {{ cycleStart }}</span>
      </div>
      <div class="theme-leaders">
        <span class="theme-leader" v-for="item in leaderItems" :key="item.label" :class="item.cls">
          <span class="theme-leader-label">{{ item.label }}</span>
          <span class="theme-leader-name">{{ item.name }}<em v-if="item.extra">{{ item.extra }}</em></span>
        </span>
      </div>
      <button class="theme-back btn btn-sm" @click="emit('back')">返回个股</button>
    </div>

    <div class="theme-chart">
      <div class="theme-state" v-if="error && !hasRows">
        <div class="error-box" style="margin: 0">{{ error }}</div>
      </div>
      <div class="theme-state" v-else-if="loading && !hasRows">
        <div class="loading">板块 K 线加载中…</div>
      </div>
      <div class="theme-state" v-else-if="!hasRows">
        <div class="empty">{{ emptyText }}</div>
      </div>
      <KlineChart
        v-else
        :option="option"
        :rows="rows"
        :reset-key="resetKey"
        :enable-keyboard="enableKeyboard"
      />
      <div class="theme-loading" v-if="error && hasRows">刷新失败，显示上次数据</div>
      <div class="theme-loading" v-if="loading && hasRows">更新板块 K 线…</div>
    </div>
  </div>
</template>

<style scoped lang="less">
.theme-panel {
  flex: 1 1 0;
  min-height: 410px;
  display: flex;
  flex-direction: column;
}
.theme-panel-head {
  flex: none;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 12px;
  padding: 12px 16px;
  border-bottom: 1px solid var(--border);
  background: var(--panel);
}
.theme-head-main { display: flex; align-items: baseline; gap: 8px; min-width: 0; }
.theme-name { font-size: 15px; font-weight: 800; color: #e0f2fe; }
.theme-source {
  flex: none;
  padding: 1px 6px;
  border: 1px solid rgba(56, 189, 248, 0.35);
  border-radius: 4px;
  background: rgba(56, 189, 248, 0.1);
  color: #7dd3fc;
  font-size: 10px;
}
.theme-cycle-start { color: var(--muted); font-size: 10px; font-variant-numeric: tabular-nums; }
.theme-leaders { display: flex; align-items: center; flex-wrap: wrap; gap: 4px 6px; min-width: 0; }
.theme-leader {
  display: inline-flex;
  align-items: baseline;
  gap: 3px;
  max-width: 100%;
  padding: 1px 7px;
  border: 1px solid transparent;
  border-radius: 5px;
  font-size: 10px;
  overflow: hidden;
  white-space: nowrap;
}
.theme-leader-label { flex: none; opacity: 0.75; }
.theme-leader-name {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  font-weight: 700;
}
.theme-leader-name em { margin-left: 2px; font-style: normal; opacity: 0.85; }
.theme-leader-danger { color: #fecaca; background: rgba(239, 68, 68, 0.12); border-color: rgba(239, 68, 68, 0.35); }
.theme-leader-warn { color: #fde68a; background: rgba(245, 158, 11, 0.12); border-color: rgba(245, 158, 11, 0.35); }
.theme-leader-info { color: #bae6fd; background: rgba(56, 189, 248, 0.12); border-color: rgba(56, 189, 248, 0.35); }
.theme-back { flex: none; margin-left: auto; }

.theme-chart {
  flex: 1 1 0;
  min-height: 0;
  position: relative;
  display: flex;
  flex-direction: column;
  padding: 4px 6px 0;
}
.theme-chart > .chart,
.theme-chart > .kline-chart { flex: 1 1 0; min-height: 0; }
.theme-state {
  position: absolute;
  inset: 0;
  z-index: 1;
  display: grid;
  place-items: center;
  padding: 16px;
}
.theme-state .error-box { max-width: 460px; }
.theme-loading {
  position: absolute;
  top: 38px;
  right: 14px;
  z-index: 5;
  padding: 3px 8px;
  border: 1px solid rgba(56, 189, 248, 0.28);
  border-radius: 6px;
  background: rgba(10, 17, 32, 0.78);
  color: #bae6fd;
  font-size: 10px;
  pointer-events: none;
}

@media (max-width: 900px) {
  .theme-cycle-start { display: none; }
  .theme-back { margin-left: 0; }
}
</style>
