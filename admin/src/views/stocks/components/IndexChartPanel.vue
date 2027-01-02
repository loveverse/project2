<script setup lang="ts">
import { computed, ref } from 'vue'
import KlineChart from './KlineChart.vue'
import { num, pctNum, trendClass } from '../../../format'
import { dailyChartOption } from '../chart/daily'

const props = withDefaults(
  defineProps<{
    hasStock?: boolean
    index?: any
    bars?: any
    loading?: boolean
    error?: string
    chan?: any
    chanLoading?: boolean
    chanError?: string
    enableKeyboard?: boolean
  }>(),
  {
    index: null,
    bars: null,
    loading: false,
    error: '',
    chan: null,
    chanLoading: false,
    chanError: '',
    enableKeyboard: true
  }
)

const emit = defineEmits<{ (e: 'back'): void }>()

const showChan = ref(true)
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
    showChan: showChan.value,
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
        <strong>{{ indexName }}</strong>
        <span class="index-code">{{ index?.code }}</span>
        <strong :class="trendClass(latestPct)">{{ num(latestClose, 2) }}</strong>
        <b :class="trendClass(latestPct)">{{ latestPct > 0 ? '+' : '' }}{{ pctNum(latestPct, 2) }}</b>
      </div>
      <div class="index-actions">
        <span class="badge info">日 K</span>
        <button class="btn btn-sm" :aria-pressed="showChan" @click="showChan = !showChan">缠论</button>
        <button v-if="hasStock" class="btn btn-sm" @click="emit('back')">返回个股</button>
      </div>
    </div>
    <div class="index-prices" v-if="latest">
      <span>今开 <b>{{ num(latest.open, 2) }}</b></span>
      <span>最高 <b :class="trendClass(latest.high - latest.preclose)">{{ num(latest.high, 2) }}</b></span>
      <span>最低 <b :class="trendClass(latest.low - latest.preclose)">{{ num(latest.low, 2) }}</b></span>
      <span>昨收 <b>{{ num(latest.preclose, 2) }}</b></span>
      <span class="index-date">{{ latest.date }}</span>
    </div>
    <div class="index-chart">
      <div class="index-state" v-if="error && !hasRows">
        <div class="error-box" style="margin: 0">{{ error }}</div>
      </div>
      <div class="index-state" v-else-if="loading && !hasRows">
        <div class="loading">指数 K 线加载中…</div>
      </div>
      <div class="index-state" v-else-if="!hasRows">
        <div class="empty">{{ emptyText }}</div>
      </div>
      <KlineChart
        v-else
        :option="option"
        :rows="rows"
        :reset-key="resetKey"
        :default-visible-bars="60"
        :enable-keyboard="enableKeyboard"
      />
      <div class="index-loading" v-if="loading && hasRows">更新指数 K 线…</div>
    </div>
    <div class="index-info">
      <span v-if="error && hasRows" class="down">刷新失败，显示上次数据</span>
      <span v-if="sourceText">数据来源 · {{ sourceText }}</span>
      <span v-if="hasRows">{{ rows[0].date }} 至 {{ latest.date }} · {{ rows.length }} 根 K 线</span>
      <span v-if="chanReady">笔 {{ chanStrokeCount }} · 段 {{ chanSegmentCount }} · 中枢 {{ chanZhongshuCount }}</span>
      <span v-if="chanLoading">缠论计算中…</span>
      <span v-else-if="chanError" :title="chanError">缠论数据暂缺</span>
      <span v-else-if="chanUnavailable">样本不足</span>
    </div>
  </div>
</template>

<style scoped lang="less">
.index-panel {
  flex: 1 0 auto;
  display: flex;
  flex-direction: column;
}
.index-panel-head, .index-head-main, .index-actions, .index-info, .index-prices {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 12px;
}
.index-panel-head {
  justify-content: space-between;
  background: var(--panel);
  padding: 12px 16px;
}
.index-head-main strong { font-size: 19px; }
.index-code { color: var(--muted); text-transform: uppercase; font-size: 12px; }
.index-actions {
  gap: 8px;
  button[aria-pressed=true] { background: var(--selected); color: var(--accent); border-color: #355380; }
}
.index-info, .index-prices {
  gap: 6px clamp(14px, 2vw, 32px);
  background: var(--panel);
  color: var(--muted);
  font-size: 12px;
}
.index-prices {
  padding: 0 16px 12px;
  border-bottom: 1px solid var(--border);
  b { margin-left: 4px; font-weight: 600; }
  b:not(.up, .down) { color: var(--text); }
}
.index-date { margin-left: auto; }
.index-info { padding: 9px 16px; border-top: 1px solid var(--border); }
.index-chart {
  flex: 1 0 330px;
  min-height: 330px;
  position: relative;
  display: flex;
  flex-direction: column;
  padding: 4px 6px 0;
}
.index-chart > .chart,
.index-chart > .kline-chart {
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

@media (max-width: 620px) {
  .index-panel-head { padding: 10px 12px; }
  .index-head-main { gap: 6px; }
  .index-head-main strong { font-size: 16px; }
  .index-prices { padding: 0 12px 10px; display: grid; grid-template-columns: 1fr 1fr; }
  .index-date { margin: 0; }
  .index-info { padding: 8px 12px; }
}
</style>
