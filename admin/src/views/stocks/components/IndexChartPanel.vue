<script setup lang="ts">
import { computed } from 'vue'
import EChart from '../../../components/EChart.vue'
import { num, pctNum, trendClass } from '../../../format'
import { dailyChartOption } from '../chart/daily'

const props = withDefaults(
  defineProps<{
    index?: any
    bars?: any
    loading?: boolean
    error?: string
    chan?: any
    chanLoading?: boolean
    chanError?: string
  }>(),
  {
    index: null,
    bars: null,
    loading: false,
    error: '',
    chan: null,
    chanLoading: false,
    chanError: ''
  }
)

const emit = defineEmits<{ (e: 'back'): void }>()

const rows = computed(() => (Array.isArray(props.bars?.rows) ? props.bars.rows : []))
const hasRows = computed(() => rows.value.length > 0)
const latest = computed(() => (hasRows.value ? rows.value[rows.value.length - 1] : null))
const latestClose = computed(() => latest.value?.close ?? props.index?.close)
const latestPct = computed(() => latest.value?.pct_chg ?? props.index?.pct_chg)
const indexName = computed(() => String(props.index?.name || props.index?.code || props.bars?.name || '指数'))
const option = computed(() =>
  dailyChartOption({
    rows: rows.value,
    fractals: props.chan?.fractals || [],
    strokes: props.chan?.strokes || [],
    segments: props.chan?.segments || [],
    zhongshu: props.chan?.zhongshu || [],
    signals: props.chan?.signals || [],
    divergences: props.chan?.divergences || [],
    summary: props.chan?.summary || null,
    confidenceLabel: '',
    showChan: true,
    showStrokes: true,
    showSegments: true,
    showZhongshu: true,
    showSignals: true,
    compareOpen: false,
    compareData: { dates: [], series: [] },
    compareIndexOn: false,
    showVolume: false
  })
)
const chanReady = computed(() => props.chan?.bar_count !== undefined && props.chan?.bar_count !== null)
const chanStrokeCount = computed(() => (Array.isArray(props.chan?.strokes) ? props.chan.strokes.length : 0))
const chanSegmentCount = computed(() => (Array.isArray(props.chan?.segments) ? props.chan.segments.length : 0))
const chanZhongshuCount = computed(() => (Array.isArray(props.chan?.zhongshu) ? props.chan.zhongshu.length : 0))
const chanUnavailable = computed(() => props.chan?.available === false)
const sourceText = computed(() => {
  const source = String(props.bars?.source || '')
  if (source === 'official') return '官方'
  if (source === 'intraday') return '盘中'
  return source
})
const resetKey = computed(
  () => `${props.index?.code || ''}|${props.bars?.source || ''}|${rows.value.length}|${latest.value?.date || ''}`
)
const emptyText = computed(() => String(props.bars?.warnings?.[0] || '暂无指数 K 线数据'))
</script>

<template>
  <div class="index-panel">
    <div class="index-panel-head">
      <div class="index-head-main">
        <span class="index-head-name">{{ indexName }}</span>
        <span class="index-head-close">{{ num(latestClose, 2) }}</span>
        <span class="index-head-pct" :class="trendClass(latestPct)">{{ pctNum(latestPct) }}</span>
        <span class="index-head-source" v-if="sourceText">来源 {{ sourceText }}</span>
        <span class="index-head-badge">缠论 · MA5/10/20</span>
        <span class="index-head-chan" v-if="chanReady">
          笔 {{ chanStrokeCount }} / 段 {{ chanSegmentCount }} / 中枢 {{ chanZhongshuCount }}
        </span>
        <span class="index-head-chan-loading" v-if="chanLoading">缠论计算中…</span>
        <span class="index-head-chan-tip" v-else-if="chanError" :title="chanError">缠论数据暂缺</span>
        <span class="index-head-chan-empty" v-else-if="chanUnavailable">样本不足</span>
      </div>
      <button class="index-back btn btn-sm" @click="emit('back')">返回个股</button>
    </div>

    <div class="index-chart">
      <div class="index-state" v-if="error">
        <div class="error-box" style="margin: 0">{{ error }}</div>
      </div>
      <div class="index-state" v-else-if="loading && !hasRows">
        <div class="loading">指数 K 线加载中…</div>
      </div>
      <div class="index-state" v-else-if="!hasRows">
        <div class="empty">{{ emptyText }}</div>
      </div>
      <EChart v-else :option="option" height="100%" :reset-key="resetKey" />
      <div class="index-loading" v-if="loading && hasRows">更新指数 K 线…</div>
    </div>
  </div>
</template>

<style scoped lang="less">
.index-panel {
  flex: 1 1 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
}
.index-panel-head {
  flex: none;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 12px;
  padding: 7px 14px;
  border-bottom: 1px solid var(--border);
  background: linear-gradient(180deg, rgba(12, 21, 38, 0.92), rgba(10, 17, 32, 0.72));
}
.index-head-main {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 6px 8px;
  min-width: 0;
}
.index-head-name {
  font-size: 15px;
  font-weight: 800;
  color: #e0f2fe;
}
.index-head-close {
  font-size: 15px;
  font-weight: 800;
  .tabular-nums();
}
.index-head-pct {
  font-size: 12px;
  font-weight: 700;
  .tabular-nums();
}
.index-head-source {
  flex: none;
  padding: 1px 6px;
  border: 1px solid rgba(56, 189, 248, 0.35);
  border-radius: 4px;
  background: rgba(56, 189, 248, 0.1);
  color: #7dd3fc;
  font-size: 10px;
}
.index-head-badge {
  flex: none;
  padding: 1px 6px;
  border: 1px solid rgba(168, 85, 247, 0.4);
  border-radius: 4px;
  background: rgba(168, 85, 247, 0.12);
  color: #d8b4fe;
  font-size: 10px;
  white-space: nowrap;
}
.index-head-chan {
  flex: none;
  color: #c4b5fd;
  font-size: 10px;
  .tabular-nums();
  white-space: nowrap;
}
.index-head-chan-loading {
  flex: none;
  color: #7dd3fc;
  font-size: 10px;
  white-space: nowrap;
}
.index-head-chan-tip {
  flex: none;
  color: #fca5a5;
  font-size: 10px;
  white-space: nowrap;
}
.index-head-chan-empty {
  flex: none;
  color: #94a3b8;
  font-size: 10px;
  white-space: nowrap;
}
.index-back {
  flex: none;
  margin-left: auto;
}
.index-chart {
  flex: 1 1 0;
  min-height: 0;
  position: relative;
  display: flex;
  flex-direction: column;
  padding: 4px 6px 0;
}
.index-chart > .chart {
  flex: 1 1 0;
  min-height: 0;
}
.index-state {
  position: absolute;
  inset: 0;
  z-index: 1;
  display: grid;
  place-items: center;
  padding: 16px;
}
.index-state .error-box {
  max-width: 460px;
}
.index-loading {
  position: absolute;
  top: 8px;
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
  .index-back {
    margin-left: 0;
  }
}
</style>
