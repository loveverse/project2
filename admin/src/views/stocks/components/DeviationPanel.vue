<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { api, qs } from '../../../api'
import { formatMonthDay, num } from '../../../format'
import EChart from '../../../components/EChart.vue'

const props = withDefaults(
  defineProps<{
    code?: string
    name?: string
    visible?: boolean
  }>(),
  {
    code: '',
    name: '',
    visible: true
  }
)

const emit = defineEmits<{ (e: 'update:latest', value: any): void }>()

const data = ref<any>(null)
const loading = ref(false)
const error = ref('')
const expanded = ref(window.matchMedia('(min-height: 940px) and (min-width: 960px)').matches)
const nextPct = ref(10)
const nextIndexPct = ref(0)

let nextPctTouched = false
let skipInputWatch = false
let seq = 0
let timer: ReturnType<typeof setTimeout> | null = null

const latest = computed(() => data.value?.latest || null)
const simulation = computed(() => data.value?.simulation || null)
const thresholds = computed(() => data.value?.thresholds || {})
const benchmark = computed(() => data.value?.benchmark || null)
const series = computed<any[]>(() => (Array.isArray(data.value?.series) ? data.value.series : []))

const unavailableReason = computed(() => {
  const payload = data.value
  if (!payload) return ''
  if (payload.supported === false) return payload.reason || '本工具暂不支持北交所标的'
  if (payload.benchmark && payload.benchmark.available === false) {
    return payload.reason || '基准指数数据缺失，请先同步 sh000002/sz399107/sz399102'
  }
  return ''
})

const resultLabel = computed(() => {
  const sim = simulation.value
  if (!sim) return ''
  if (sim.severe) return '固定窗口 · 次日严重异动'
  if (sim.severe_down) return '固定窗口 · 次日下跌严重异动'
  return '固定窗口 · 次日未达严重线'
})

const resultClass = computed(() => {
  const sim = simulation.value
  if (!sim) return ''
  if (sim.severe) return 'dev-severe'
  if (sim.severe_down) return 'dev-severe-down'
  return 'dev-safe'
})

const chartOption = computed(() => {
  const rows = series.value
  if (!rows.length) return null
  const th = thresholds.value || {}
  const dates = rows.map((row: any) => row.date || '')
  const dev3 = rows.map((row: any) => (row.dev3 == null ? null : Number(row.dev3)))
  const dev10 = rows.map((row: any) => (row.dev10 == null ? null : Number(row.dev10)))
  const dev30 = rows.map((row: any) => (row.dev30 == null ? null : Number(row.dev30)))

  const upPoints = rows
    .filter((row: any) => row.hit_dev3_up && row.dev3 != null)
    .map((row: any) => ({ coord: [row.date, Number(row.dev3)] }))
  const downPoints = rows
    .filter((row: any) => row.hit_dev3_down && row.dev3 != null)
    .map((row: any) => ({ coord: [row.date, Number(row.dev3)] }))

  const negativeLine = (value: any) => {
    const n = Number(value)
    if (!Number.isFinite(n)) return NaN
    return n > 0 ? -n : n
  }
  const lineData = (threshold: any, negativeThreshold: any) =>
    [{ yAxis: Number(threshold) }, { yAxis: negativeLine(negativeThreshold) }].filter((item) =>
      Number.isFinite(item.yAxis)
    )

  return {
    backgroundColor: 'transparent',
    animation: false,
    tooltip: {
      trigger: 'axis',
      backgroundColor: 'rgba(10,17,32,0.95)',
      borderColor: 'rgba(148,163,184,0.3)',
      textStyle: { color: '#e6edf7', fontSize: 11 },
      formatter: (params: any[]) => {
        if (!params?.length) return ''
        const date = params[0]?.axisValue || ''
        const lines = params.map((item: any) => {
          const value = item.value
          const text = value === null || value === undefined ? '-' : `${Number(value).toFixed(1)}%`
          return `${item.marker}${item.seriesName} ${text}`
        })
        return [`<b>${date}</b>`, ...lines].join('<br/>')
      }
    },
    legend: {
      data: ['3日', '10日', '30日'],
      top: 0,
      itemWidth: 12,
      itemHeight: 8,
      textStyle: { color: '#93a4bd', fontSize: 10 }
    },
    grid: { left: 46, right: 12, top: 22, bottom: 20 },
    xAxis: {
      type: 'category',
      data: dates,
      boundaryGap: false,
      axisTick: { show: false },
      axisLabel: {
        color: '#93a4bd',
        fontSize: 10,
        formatter: (value: string) => formatMonthDay(value)
      },
      axisLine: { lineStyle: { color: 'rgba(148,163,184,0.2)' } }
    },
    yAxis: {
      type: 'value',
      scale: true,
      axisLabel: {
        color: '#93a4bd',
        fontSize: 10,
        formatter: (value: number) => `${value}%`
      },
      splitLine: { lineStyle: { color: 'rgba(148,163,184,0.10)' } }
    },
    series: [
      {
        name: '3日',
        type: 'line',
        data: dev3,
        smooth: true,
        showSymbol: false,
        lineStyle: { width: 1.2, color: '#38bdf8' },
        itemStyle: { color: '#38bdf8' },
        markPoint: {
          symbol: 'circle',
          symbolSize: 6,
          label: { show: false },
          data: [
            ...upPoints.map((point: any) => ({ ...point, itemStyle: { color: '#f87171' } })),
            ...downPoints.map((point: any) => ({ ...point, itemStyle: { color: '#34d399' } }))
          ]
        }
      },
      {
        name: '10日',
        type: 'line',
        data: dev10,
        smooth: true,
        showSymbol: false,
        lineStyle: { width: 1.4, color: '#f59e0b' },
        itemStyle: { color: '#f59e0b' },
        markLine: {
          silent: true,
          symbol: 'none',
          label: { show: false },
          lineStyle: { color: 'rgba(148,163,184,0.5)', type: 'dashed', width: 1 },
          data: lineData(th.dev10, th.dev10_neg)
        }
      },
      {
        name: '30日',
        type: 'line',
        data: dev30,
        smooth: true,
        showSymbol: false,
        lineStyle: { width: 1.4, color: '#a855f7' },
        itemStyle: { color: '#a855f7' },
        markLine: {
          silent: true,
          symbol: 'none',
          label: { show: false },
          lineStyle: { color: 'rgba(148,163,184,0.5)', type: 'dashed', width: 1 },
          data: lineData(th.dev30, th.dev30_neg)
        }
      }
    ]
  }
})

function fmtDev(value: any) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return '-'
  const n = Number(value)
  return `${n > 0 ? '+' : ''}${n.toFixed(1)}%`
}

function devClass(value: any) {
  const n = Number(value)
  if (!Number.isFinite(n) || n === 0) return ''
  return n > 0 ? 'dev-up' : 'dev-down'
}

function thresholdTitle(kind: 'dev3' | 'dev10' | 'dev30') {
  const th = thresholds.value || {}
  if (kind === 'dev3') return `阈值 ±${num(Math.abs(Number(th.dev3) || 0), 0)}%`
  if (kind === 'dev10') return `阈值 +${num(th.dev10, 0)}% / ${num(th.dev10_neg, 0)}%`
  return `阈值 +${num(th.dev30, 0)}% / ${num(th.dev30_neg, 0)}%`
}

function fmtReasons(reasons: any) {
  return Array.isArray(reasons) ? reasons.join('；') : ''
}

function setDefaultNextPct(value: number) {
  skipInputWatch = true
  nextPct.value = value
  void nextTick(() => {
    skipInputWatch = false
  })
}

async function load(withInput: boolean) {
  if (!props.visible) return
  const code = props.code
  if (!code) {
    data.value = null
    return
  }
  const current = ++seq
  loading.value = true
  error.value = ''
  try {
    const params: Record<string, any> = { days: 250 }
    if (withInput) {
      const stockPct = Number(nextPct.value)
      const indexPct = Number(nextIndexPct.value)
      if (Number.isFinite(stockPct)) params.next_pct = stockPct
      params.next_index_pct = Number.isFinite(indexPct) ? indexPct : 0
    }
    const payload = await api.get(
      `/api/stocks/${encodeURIComponent(code)}/deviation${qs(params)}`
    )
    if (current !== seq) return
    data.value = payload || null
    emit('update:latest', payload || null)
    if (!withInput) {
      const fallback = Number(
        payload?.simulation?.next_pct ?? payload?.thresholds?.limit_pct ?? 10
      )
      if (!nextPctTouched) setDefaultNextPct(Number.isFinite(fallback) ? fallback : 10)
    }
  } catch (err: any) {
    if (current !== seq) return
    data.value = null
    emit('update:latest', null)
    error.value = err?.message || '偏离值加载失败'
  } finally {
    if (current === seq) loading.value = false
  }
}

function resetAndLoad() {
  nextPctTouched = false
  skipInputWatch = true
  nextIndexPct.value = 0
  void nextTick(() => {
    skipInputWatch = false
  })
  if (timer) {
    clearTimeout(timer)
    timer = null
  }
  data.value = null
  error.value = ''
  emit('update:latest', null)
  void load(false)
}

watch(
  () => props.code,
  () => resetAndLoad(),
  { immediate: true }
)

watch([nextPct, nextIndexPct], () => {
  if (skipInputWatch) return
  nextPctTouched = true
  if (!props.visible || !props.code) return
  if (timer) clearTimeout(timer)
  timer = setTimeout(() => {
    timer = null
    void load(true)
  }, 300)
})

watch(
  () => props.visible,
  (value) => {
    if (value && !data.value && !loading.value) void load(nextPctTouched)
  }
)

onBeforeUnmount(() => {
  if (timer) clearTimeout(timer)
})
</script>

<template>
  <div v-if="visible" class="deviation-panel">
    <div class="dev-header">
      <span class="dev-title">偏离值</span>
      <span v-if="benchmark?.name" class="dev-meta">基准 {{ benchmark.name }}</span>
      <span v-if="latest?.date" class="dev-meta">{{ latest.date }}</span>
      <span
        v-if="latest"
        class="dev-badge"
        :class="devClass(latest.dev3)"
        :title="thresholdTitle('dev3')"
      >
        3日 {{ fmtDev(latest.dev3) }}
      </span>
      <span
        v-if="latest"
        class="dev-badge"
        :class="devClass(latest.dev10)"
        :title="thresholdTitle('dev10')"
      >
        10日 {{ fmtDev(latest.dev10) }}
      </span>
      <span
        v-if="latest"
        class="dev-badge"
        :class="devClass(latest.dev30)"
        :title="thresholdTitle('dev30')"
      >
        30日 {{ fmtDev(latest.dev30) }}
      </span>
      <span v-if="latest" class="dev-meta">
        同向 {{ latest.abn_up_count_10d ?? 0 }}/{{ thresholds.same_dir_10d ?? '-' }}
      </span>
      <span v-if="simulation" class="dev-status" :class="resultClass">{{ resultLabel }}</span>
      <span v-if="loading" class="dev-meta">更新中…</span>
      <span v-if="!expanded && (error || unavailableReason)" class="dev-meta">暂无数据</span>
      <RouterLink v-if="code" class="trigger-link"
        :to="{ path: '/stocks', query: { view: 'anomaly', anomalyCode: code } }"
        title="在异动监控中按窗口内各个起点反推最低收盘价">查异动触发价</RouterLink>
      <button :aria-expanded="expanded" class="dev-toggle" type="button" @click="expanded = !expanded">
        {{ expanded ? '收起' : '展开' }}
      </button>
    </div>

    <div v-if="expanded" class="dev-body">
      <div v-if="loading && !data" class="dev-note">偏离值加载中…</div>
      <div v-else-if="error" class="dev-note dev-error">{{ error }}</div>
      <div v-else-if="unavailableReason" class="dev-note">{{ unavailableReason }}</div>
      <template v-else-if="latest">
        <div v-if="series.length" class="dev-chart">
          <EChart
            :option="chartOption"
            height="120px"
            :reset-key="`deviation|${code}|${series.length}`"
          />
        </div>
        <div class="dev-sim">
          <label class="dev-field">
            <span>次日个股涨跌幅 %</span>
            <input
              v-model.number="nextPct"
              class="dev-input"
              type="number"
              step="0.1"
              min="-100"
              max="1000"
            />
          </label>
          <label class="dev-field">
            <span>次日指数涨跌幅 %</span>
            <input
              v-model.number="nextIndexPct"
              class="dev-input"
              type="number"
              step="0.1"
            />
          </label>
        </div>
        <div v-if="simulation" class="dev-result">
          <span class="dev-result-tag" :class="resultClass">{{ resultLabel }}</span>
          <span>3日 {{ fmtDev(simulation.dev3) }}</span>
          <span>10日 {{ fmtDev(simulation.dev10) }}</span>
          <span>30日 {{ fmtDev(simulation.dev30) }}</span>
          <span>
            同向 {{ simulation.abn_up_count_10d ?? 0 }}/{{ thresholds.same_dir_10d ?? '-' }}
          </span>
          <span v-if="simulation.headroom_dev10 != null">
            10日剩余空间 {{ num(simulation.headroom_dev10, 1) }}%
          </span>
          <span v-if="simulation.reasons?.length" class="dev-reasons">
            {{ fmtReasons(simulation.reasons) }}
          </span>
        </div>
      </template>
    </div>
  </div>
</template>

<style scoped lang="less">
.deviation-panel {
  flex: 0 0 auto;
  max-height: 240px;
  display: flex;
  flex-direction: column;
  min-width: 0;
  border-top: 1px solid var(--border);
  background: var(--panel);
  color: var(--muted);
  font-size: 12px;
}
.dev-header {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 8px;
  padding: 8px 14px;
  border-bottom: 1px solid rgba(148, 163, 184, 0.12);
}
.dev-title {
  color: var(--text);
  font-size: 11px;
  font-weight: 800;
  letter-spacing: 0.5px;
}
.dev-meta {
  color: var(--muted);
  white-space: nowrap;
}
.dev-badge {
  padding: 1px 7px;
  border-radius: 5px;
  font-weight: 700;
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
  color: #cbd5e1;
  background: rgba(148, 163, 184, 0.10);
  border: 1px solid rgba(148, 163, 184, 0.24);
}
.dev-badge.dev-up {
  color: #fecaca;
  background: rgba(239, 68, 68, 0.14);
  border-color: rgba(239, 68, 68, 0.42);
}
.dev-badge.dev-down {
  color: #bbf7d0;
  background: rgba(34, 197, 94, 0.14);
  border-color: rgba(34, 197, 94, 0.42);
}
.dev-status {
  padding: 1px 8px;
  border-radius: 5px;
  font-weight: 700;
  white-space: nowrap;
}
.dev-status.dev-safe {
  color: #dcfce7;
  background: rgba(34, 197, 94, 0.16);
  border: 1px solid rgba(34, 197, 94, 0.55);
}
.dev-status.dev-severe {
  color: #fff1f2;
  background: linear-gradient(90deg, rgba(239, 68, 68, 0.36), rgba(249, 115, 22, 0.36));
  border: 1px solid rgba(248, 113, 113, 0.85);
}
.dev-status.dev-severe-down {
  color: #ffedd5;
  background: rgba(249, 115, 22, 0.20);
  border: 1px solid rgba(251, 146, 60, 0.7);
}
.trigger-link {
  color: var(--accent);
  white-space: nowrap;
}
.dev-toggle {
  margin-left: auto;
  padding: 0 2px;
  border: 0;
  background: transparent;
  color: var(--accent);
  font-size: 11px;
  font-family: inherit;
  cursor: pointer;
}
.dev-body {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 4px 12px 8px;
}
.dev-note {
  padding: 6px 0;
  color: var(--muted);
}
.dev-note.dev-error {
  color: #fecaca;
}
.dev-chart {
  flex: 0 0 auto;
  min-width: 0;
}
.dev-sim {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 14px;
}
.dev-field {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  color: var(--muted);
  white-space: nowrap;
}
.dev-input {
  width: 72px;
  padding: 2px 6px;
  border-radius: 6px;
  border: 1px solid var(--border);
  background: rgba(8, 15, 28, 0.6);
  color: var(--text);
  font-size: 11px;
  font-family: inherit;
  font-variant-numeric: tabular-nums;
}
.dev-input:focus {
  outline: none;
  border-color: rgba(56, 189, 248, 0.55);
}
.dev-result {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 10px;
  color: var(--muted);
}
.dev-result-tag {
  padding: 1px 8px;
  border-radius: 5px;
  font-weight: 700;
  white-space: nowrap;
}
.dev-result-tag.dev-safe {
  color: #dcfce7;
  background: rgba(34, 197, 94, 0.16);
  border: 1px solid rgba(34, 197, 94, 0.55);
}
.dev-result-tag.dev-severe {
  color: #fff1f2;
  background: linear-gradient(90deg, rgba(239, 68, 68, 0.36), rgba(249, 115, 22, 0.36));
  border: 1px solid rgba(248, 113, 113, 0.85);
}
.dev-result-tag.dev-severe-down {
  color: #ffedd5;
  background: rgba(249, 115, 22, 0.20);
  border: 1px solid rgba(251, 146, 60, 0.7);
}
.dev-reasons {
  color: #fca5a5;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

@media (max-width: 900px) {
  .dev-header {
    padding: 4px 10px;
  }
  .dev-body {
    padding: 4px 10px 8px;
  }
  .dev-sim {
    flex-direction: column;
    align-items: flex-start;
    gap: 4px;
  }
  .dev-result {
    flex-direction: column;
    align-items: flex-start;
    gap: 3px;
  }
  .dev-reasons {
    white-space: normal;
  }
}
</style>
