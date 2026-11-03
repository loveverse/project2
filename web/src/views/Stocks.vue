<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api, qs } from '../api'
import EChart from '../components/EChart.vue'
import { money, num, pct, pctNum, trendClass } from '../format'

type AdjustMode = 'none' | 'qfq' | 'hfq'
type RangeKey = '3m' | '1y' | '3y'

interface ChanSegment {
  index: number
  label: string
  direction: 'up' | 'down'
  start_date: string
  start_price: number
  end_date: string
  end_price: number
}

const BOARD_LABELS: Record<string, string> = {
  sh: '沪市',
  sz: '深市',
  cy: '创业板',
  kc: '科创板',
  bj: '北交所'
}
const RANGE_OPTIONS: { key: RangeKey; label: string }[] = [
  { key: '3m', label: '3个月' },
  { key: '1y', label: '1年' },
  { key: '3y', label: '3年' }
]
const ADJUST_OPTIONS: { key: AdjustMode; label: string }[] = [
  { key: 'none', label: '不复权' },
  { key: 'qfq', label: '前复权' },
  { key: 'hfq', label: '后复权' }
]
const ADJUST_LABELS: Record<AdjustMode, string> = { none: '不复权', qfq: '前复权', hfq: '后复权' }

function boardLabel(board?: string) {
  return BOARD_LABELS[board || ''] || board || '-'
}

function cleanNum(value: any): number | null {
  const n = Number(value)
  return Number.isFinite(n) ? n : null
}

function shiftDays(iso: string, days: number) {
  const d = new Date(iso + 'T00:00:00')
  d.setDate(d.getDate() - days)
  const pad = (v: number) => String(v).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}

function sma(values: (number | null)[], windowSize: number): (number | null)[] {
  return values.map((_, i) => {
    if (i < windowSize - 1) return null
    const slice = values.slice(i - windowSize + 1, i + 1)
    if (slice.some((v) => v === null)) return null
    const sum = (slice as number[]).reduce((acc, v) => acc + v, 0)
    return Number((sum / windowSize).toFixed(3))
  })
}

// ---------------------------------------------------------------- 搜索
const query = ref('')
const includeDelisted = ref(false)
const searchLoading = ref(false)
const searchError = ref('')
const results = ref<any[]>([])
const searched = ref(false)
const selected = ref<any | null>(null)
const searchBox = ref<HTMLElement | null>(null)
const searchOpen = ref(false)
let searchTimer: number | undefined
let searchSeq = 0

async function runSearch() {
  const q = query.value.trim()
  if (!q) {
    results.value = []
    searched.value = false
    searchError.value = ''
    return
  }
  const seq = ++searchSeq
  searchLoading.value = true
  searchError.value = ''
  try {
    const data = await api.get(
      `/api/stocks/search${qs({
        q,
        limit: 20,
        include_delisted: includeDelisted.value ? 'true' : 'false'
      })}`
    )
    if (seq !== searchSeq) return
    results.value = data.items || []
    searched.value = true
    searchOpen.value = true
  } catch (e: any) {
    if (seq !== searchSeq) return
    results.value = []
    searched.value = true
    searchError.value = e?.message || '搜索失败'
  } finally {
    if (seq === searchSeq) searchLoading.value = false
  }
}

function scheduleSearch() {
  if (searchTimer) window.clearTimeout(searchTimer)
  searchSeq++
  const q = query.value.trim()
  if (!q) {
    results.value = []
    searched.value = false
    searchError.value = ''
    searchLoading.value = false
    return
  }
  searchTimer = window.setTimeout(runSearch, 280)
}

async function onEnter() {
  if (searchTimer) window.clearTimeout(searchTimer)
  await runSearch()
  if (results.value.length) await selectStock(results.value[0])
}

watch(query, () => {
  searchOpen.value = true
  scheduleSearch()
})
watch(includeDelisted, () => {
  if (query.value.trim()) scheduleSearch()
})

function onDocumentClick(event: MouseEvent) {
  if (!searchBox.value) return
  if (searchBox.value.contains(event.target as Node)) return
  searchOpen.value = false
}

// ---------------------------------------------------------------- 个股详情
const profile = ref<any | null>(null)
const bars = ref<any>({})
const chan = ref<any>({})
const detailLoading = ref(false)
const barsLoading = ref(false)
const chanLoading = ref(false)
const detailError = ref('')
const barsError = ref('')
const chanError = ref('')
const adjust = ref<AdjustMode>('none')
const range = ref<RangeKey>('1y')
const showChan = ref(true)
let selectSeq = 0
let barsSeq = 0

async function loadBars() {
  if (!profile.value) return
  const code = profile.value.code || selected.value?.code
  if (!code) return
  const seq = ++barsSeq
  const anchor = String(profile.value.last_bar || profile.value.last_date || '')
  const days = range.value === '3m' ? 90 : range.value === '1y' ? 365 : 365 * 3
  const start = anchor ? shiftDays(anchor, days) : ''
  const end = anchor || ''
  const params = qs({ start, end, adjust: adjust.value })
  barsLoading.value = true
  chanLoading.value = true
  barsError.value = ''
  chanError.value = ''
  const [barsResult, chanResult] = await Promise.allSettled([
    api.get(`/api/stocks/${code}/bars${params}`),
    api.get(`/api/stocks/${code}/chan${params}`)
  ])
  if (seq !== barsSeq) return
  if (barsResult.status === 'fulfilled') {
    bars.value = barsResult.value
  } else {
    bars.value = {}
    barsError.value = barsResult.reason?.message || 'K 线加载失败'
  }
  if (chanResult.status === 'fulfilled') {
    chan.value = chanResult.value
  } else {
    chan.value = {}
    chanError.value = chanResult.reason?.message || '缠论数据加载失败'
  }
  barsLoading.value = false
  chanLoading.value = false
}

async function selectStock(row: any) {
  if (!row?.code) return
  searchOpen.value = false
  const seq = ++selectSeq
  barsSeq++
  selected.value = row
  profile.value = null
  bars.value = {}
  chan.value = {}
  detailError.value = ''
  barsError.value = ''
  chanError.value = ''
  detailLoading.value = true
  barsLoading.value = false
  chanLoading.value = false
  try {
    const data = await api.get(`/api/stocks/${row.code}/profile`)
    if (seq !== selectSeq) return
    profile.value = data
  } catch (e: any) {
    if (seq !== selectSeq) return
    detailError.value = e?.message || '个股资料加载失败'
  } finally {
    if (seq === selectSeq) detailLoading.value = false
  }
  if (seq === selectSeq && profile.value) await loadBars()
}

async function setRange(key: RangeKey) {
  if (range.value === key) return
  range.value = key
  await loadBars()
}

async function setAdjust(mode: AdjustMode) {
  if (adjust.value === mode) return
  adjust.value = mode
  await loadBars()
}

const adjustWarning = computed(() => {
  if (!profile.value || adjust.value === 'none') return ''
  if (!profile.value.adjust_available || bars.value?.latest_factor == null) {
    return '该股票暂无复权因子，复权价格已退化为不复权价。'
  }
  const missing = Number(bars.value?.factor_missing || 0)
  if (missing > 0) return `区间内有 ${missing} 个交易日缺少复权因子，这些日期按不复权价展示。`
  return ''
})

const rows = computed<any[]>(() => bars.value?.rows || [])
const barsAdjustLabel = computed(() => ADJUST_LABELS[(bars.value?.adjust as AdjustMode) || 'none'] || '不复权')
const segments = computed<ChanSegment[]>(() => {
  const raw = chan.value?.segments
  return Array.isArray(raw) ? raw : []
})

const chartOption = computed(() => {
  const data = rows.value
  const dates = data.map((r) => String(r.date))
  const closes = data.map((r) => cleanNum(r.close))
  const ma5 = sma(closes, 5)
  const ma10 = sma(closes, 10)
  const ma20 = sma(closes, 20)
  const volumes = data.map((r) => ({
    value: cleanNum(r.volume),
    itemStyle: {
      color: Number(r.close) >= Number(r.open) ? 'rgba(248,113,113,0.55)' : 'rgba(52,211,153,0.55)'
    }
  }))
  const candles = data.map((r) => [cleanNum(r.open), cleanNum(r.close), cleanNum(r.low), cleanNum(r.high)])

  const dateIndex = new Map<string, number>()
  dates.forEach((d, i) => dateIndex.set(d, i))
  const segmentSeries: any[] = []
  if (showChan.value) {
    segments.value.forEach((seg, i) => {
      const startIdx = dateIndex.get(String(seg.start_date))
      const endIdx = dateIndex.get(String(seg.end_date))
      if (startIdx === undefined || endIdx === undefined) return
      const values: (number | null)[] = dates.map(() => null)
      values[startIdx] = cleanNum(seg.start_price)
      values[endIdx] = cleanNum(seg.end_price)
      const color = seg.direction === 'up' ? '#f87171' : '#34d399'
      segmentSeries.push({
        name: `chan-${i}`,
        type: 'line',
        data: values,
        connectNulls: true,
        symbol: 'none',
        z: 5,
        lineStyle: { color, width: 2.2 },
        endLabel: {
          show: true,
          formatter: () => String(seg.label || ''),
          color,
          fontSize: 10,
          backgroundColor: 'rgba(10,17,32,0.85)',
          borderRadius: 3,
          offset: [-8, -6],
          padding: [2, 4]
        }
      })
    })
  }

  return {
    backgroundColor: 'transparent',
    animation: false,
    axisPointer: { link: [{ xAxisIndex: 'all' }] },
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'cross' },
      backgroundColor: 'rgba(10,17,32,0.95)',
      borderColor: 'rgba(148,163,184,0.3)',
      textStyle: { color: '#e6edf7', fontSize: 12 },
      formatter: (params: any[]) => {
        const idx = Number(params?.[0]?.dataIndex ?? 0)
        const r = data[idx]
        if (!r) return ''
        return [
          `<b>${r.date}</b>`,
          `开 ${num(r.open, 2)}　高 ${num(r.high, 2)}　低 ${num(r.low, 2)}　收 ${num(r.close, 2)}`,
          `前收 ${num(r.preclose, 2)}　涨跌 ${pctNum(r.pct_chg)}`,
          `成交量 ${money(r.volume)}　成交额 ${money(r.amount)}`
        ].join('<br/>')
      }
    },
    legend: {
      data: ['K线', 'MA5', 'MA10', 'MA20'],
      top: 2,
      textStyle: { color: '#93a4bd', fontSize: 11 }
    },
    grid: [
      { left: 56, right: 16, top: 26, height: '60%' },
      { left: 56, right: 16, top: '72%', height: '15%' }
    ],
    xAxis: [
      {
        type: 'category',
        data: dates,
        gridIndex: 0,
        axisLabel: { show: false },
        axisLine: { lineStyle: { color: 'rgba(148,163,184,0.2)' } }
      },
      {
        type: 'category',
        data: dates,
        gridIndex: 1,
        axisLabel: {
          color: '#93a4bd',
          fontSize: 10,
          formatter: (v: string) => String(v).slice(5)
        },
        axisLine: { lineStyle: { color: 'rgba(148,163,184,0.2)' } }
      }
    ],
    yAxis: [
      {
        type: 'value',
        scale: true,
        gridIndex: 0,
        axisLabel: { color: '#93a4bd', fontSize: 10 },
        splitLine: { lineStyle: { color: 'rgba(148,163,184,0.10)' } }
      },
      {
        type: 'value',
        scale: true,
        gridIndex: 1,
        axisLabel: { color: '#93a4bd', fontSize: 10, formatter: (v: number) => money(v) },
        splitLine: { show: false }
      }
    ],
    dataZoom: [
      { type: 'inside', xAxisIndex: [0, 1] },
      {
        type: 'slider',
        xAxisIndex: [0, 1],
        bottom: 4,
        height: 16,
        borderColor: 'rgba(148,163,184,0.25)',
        fillerColor: 'rgba(56,189,248,0.14)',
        handleStyle: { color: '#38bdf8' },
        textStyle: { color: '#93a4bd', fontSize: 10 }
      }
    ],
    series: [
      {
        name: 'K线',
        type: 'candlestick',
        data: candles,
        itemStyle: {
          color: '#f87171',
          color0: '#34d399',
          borderColor: '#f87171',
          borderColor0: '#34d399'
        }
      },
      {
        name: '成交量',
        type: 'bar',
        xAxisIndex: 1,
        yAxisIndex: 1,
        data: volumes,
        barMaxWidth: 8
      },
      {
        name: 'MA5',
        type: 'line',
        symbol: 'none',
        data: ma5,
        lineStyle: { color: '#facc15', width: 1 }
      },
      {
        name: 'MA10',
        type: 'line',
        symbol: 'none',
        data: ma10,
        lineStyle: { color: '#38bdf8', width: 1 }
      },
      {
        name: 'MA20',
        type: 'line',
        symbol: 'none',
        data: ma20,
        lineStyle: { color: '#a855f7', width: 1 }
      },
      ...segmentSeries
    ]
  }
})

// ---------------------------------------------------------------- 覆盖状态
const status = ref<any>({})
const coverage = ref<any>({})
const statusLoading = ref(false)
const statusError = ref('')
const syncBusy = ref(false)
const syncMode = ref('')
const job = ref<any | null>(null)
const syncNote = ref('')
const syncError = ref('')
const drawerOpen = ref(false)
let pollTimer: number | undefined

const coverageSummary = computed(() => coverage.value?.summary || status.value?.coverage?.daily || {})
const badDays = computed<any[]>(() => coverage.value?.bad_days || status.value?.coverage?.bad_days || [])
const quality = computed(() => status.value?.quality || {})
const poolTables = computed(() => Object.entries<any[]>(quality.value.pool_quality || {}))
const indexQuality = computed<Record<string, string>>(() => quality.value.index_quality || {})
const recentMissing = computed<string[]>(() => status.value?.gaps?.recent_missing_days || [])

async function loadStatus() {
  statusLoading.value = true
  statusError.value = ''
  try {
    const [statusData, coverageData] = await Promise.all([
      api.get('/api/data/status'),
      api.get('/api/data/coverage')
    ])
    status.value = statusData
    coverage.value = coverageData
  } catch (e: any) {
    statusError.value = e?.message || '覆盖状态加载失败'
  } finally {
    statusLoading.value = false
  }
}

function jobStatusClass(value?: string) {
  if (value === 'done') return 'badge success'
  if (value === 'failed' || value === 'error') return 'badge danger'
  if (value === 'running' || value === 'queued') return 'badge warn'
  return 'badge muted'
}

const jobProgress = computed(() => {
  const p = job.value?.progress || {}
  const parts: string[] = []
  if (p.stage) parts.push(`阶段 ${p.stage}`)
  if (p.done != null) {
    parts.push(`完成 ${num(p.done)}${p.total != null ? ` / ${num(p.total)}` : ''}`)
  }
  if (p.written != null) parts.push(`写入 ${num(p.written)}`)
  if (p.failed != null) parts.push(`失败 ${num(p.failed)}`)
  if (p.message) parts.push(String(p.message))
  return parts.join(' · ')
})

const progressPct = computed(() => {
  const p = job.value?.progress || {}
  const total = Number(p.total || 0)
  const done = Number(p.done || 0)
  if (!total || total <= 0) return 0
  return Math.max(0, Math.min(100, Math.round((done / total) * 100)))
})

function stopPolling() {
  if (pollTimer) {
    window.clearInterval(pollTimer)
    pollTimer = undefined
  }
}

function finishJob(statusValue: string) {
  stopPolling()
  syncBusy.value = false
  syncMode.value = ''
  const result = job.value?.result || {}
  if (statusValue === 'failed' || statusValue === 'error') {
    syncError.value = job.value?.error || job.value?.progress?.message || '补缺口任务失败'
  } else if (statusValue === 'done') {
    const rangeText = result.start && result.end ? `（${result.start} ~ ${result.end}）` : ''
    const written = result.daily_bars ?? result.written
    syncNote.value = `补缺口任务完成${rangeText}${written != null ? `，写入 ${num(written)} 行` : ''}；覆盖状态已刷新。`
  } else {
    syncNote.value = `补缺口任务状态：${statusValue || '未知'}`
  }
  loadStatus()
}

async function pollJob(jobId: string) {
  try {
    const data = await api.get(`/api/data/sync/jobs/${jobId}`)
    if (!job.value || job.value.job_id !== jobId) return
    job.value = data
    const state = String(data.status || '')
    if (['done', 'failed', 'error', 'cancelled'].includes(state)) finishJob(state)
  } catch (e: any) {
    stopPolling()
    syncBusy.value = false
    syncMode.value = ''
    syncError.value = e?.message || '任务进度查询失败'
  }
}

function startPolling(jobId: string) {
  stopPolling()
  pollTimer = window.setInterval(() => pollJob(jobId), 2500)
}

async function syncToday() {
  if (syncBusy.value) return
  syncBusy.value = true
  syncMode.value = 'daily'
  syncError.value = ''
  syncNote.value = ''
  job.value = null
  try {
    const result = await api.post('/api/data/sync', { scope: 'daily' })
    const counts = result.sync || {}
    syncNote.value = `今日同步完成（${counts.date || result.date || '-'}），日线写入 ${num(counts.daily_bars)} 行。`
    await loadStatus()
  } catch (e: any) {
    syncError.value = e?.message || '同步今日失败'
  } finally {
    syncBusy.value = false
    syncMode.value = ''
  }
}

async function syncHistory() {
  if (syncBusy.value) return
  syncBusy.value = true
  syncMode.value = 'history'
  syncError.value = ''
  syncNote.value = ''
  job.value = null
  try {
    const result = await api.post('/api/data/sync', {
      scope: 'history',
      start: '2023-01-01'
    })
    if (result?.job_id) {
      job.value = result.job || { job_id: result.job_id, status: 'running', progress: {}, result: {} }
      syncNote.value = `已提交补缺口任务 ${result.job_id}，后台执行中…`
      startPolling(result.job_id)
    } else {
      syncNote.value = '补缺口已完成。'
      syncBusy.value = false
      syncMode.value = ''
      await loadStatus()
    }
  } catch (e: any) {
    syncError.value = e?.message || '补缺口任务提交失败'
    syncBusy.value = false
    syncMode.value = ''
  }
}

onMounted(() => {
  loadStatus()
  document.addEventListener('click', onDocumentClick)
})

onBeforeUnmount(() => {
  if (searchTimer) window.clearTimeout(searchTimer)
  document.removeEventListener('click', onDocumentClick)
  stopPolling()
})
</script>

<template>
  <div class="stock-terminal">
    <div class="terminal-bar">
      <RouterLink to="/cockpit" class="btn btn-sm terminal-back">← 工作台</RouterLink>

      <div class="terminal-search" ref="searchBox">
        <input
          class="input"
          v-model="query"
          placeholder="代码 / 名称 / 拼音首字母"
          @focus="searchOpen = true"
          @keydown.enter.prevent="onEnter"
        />
        <div class="terminal-search-results" v-if="searchOpen && query.trim()">
          <div class="loading" v-if="searchLoading">搜索中…</div>
          <div class="error-box" v-else-if="searchError" style="margin: 8px">{{ searchError }}</div>
          <div class="empty" v-else-if="!results.length" style="padding: 16px">
            {{ searched ? '未找到匹配股票。' : '输入代码、名称或拼音首字母开始搜索。' }}
          </div>
          <div v-else>
            <div
              v-for="r in results.slice(0, 20)"
              :key="r.code"
              class="terminal-search-item"
              :class="{ active: selected?.code === r.code }"
              @click="selectStock(r)"
            >
              <span class="code mono">{{ r.code }}</span>
              <span class="name">
                {{ r.name }}
                <span class="badge danger" v-if="r.is_st">ST</span>
                <span class="badge muted" v-if="r.is_delisted">退市</span>
              </span>
              <span class="board">{{ boardLabel(r.board) }}</span>
              <span class="price">{{ num(r.last_close, 2) }}</span>
              <span class="chg" :class="trendClass(r.pct_chg)">{{ pctNum(r.pct_chg) }}</span>
            </div>
          </div>
          <div class="terminal-search-foot">
            <label class="terminal-search-check">
              <input type="checkbox" v-model="includeDelisted" />
              包含退市
            </label>
            <span>280ms 防抖 · Enter 选第一条</span>
          </div>
        </div>
      </div>

      <div class="terminal-quote" v-if="profile">
        <span class="code mono">{{ profile.code }}</span>
        <span class="name">{{ profile.name }}</span>
        <span class="badge info">{{ boardLabel(profile.board) }}</span>
        <span class="badge danger" v-if="profile.is_st">ST</span>
        <span class="badge muted" v-if="profile.is_delisted">已退市</span>
        <span class="price">{{ num(profile.last_close, 2) }}</span>
        <span class="chg" :class="trendClass(profile.latest_pct_chg)">{{ pctNum(profile.latest_pct_chg) }}</span>
        <span class="tiny muted terminal-quote-amount">成交额 {{ money(profile.latest_amount) }}</span>
      </div>

      <div class="terminal-actions">
        <div class="tabs">
          <button
            v-for="opt in RANGE_OPTIONS"
            :key="opt.key"
            class="tab"
            :class="{ active: range === opt.key }"
            :disabled="barsLoading"
            @click="setRange(opt.key)"
          >
            {{ opt.label }}
          </button>
        </div>
        <div class="tabs">
          <button
            v-for="opt in ADJUST_OPTIONS"
            :key="opt.key"
            class="tab"
            :class="{ active: adjust === opt.key }"
            :disabled="barsLoading"
            @click="setAdjust(opt.key)"
          >
            {{ opt.label }}
          </button>
        </div>
        <button class="tab" :class="{ active: showChan }" @click="showChan = !showChan">缠论段</button>
        <button class="btn btn-sm" @click="drawerOpen = true">数据状态</button>
      </div>
    </div>

    <div class="terminal-chart">
      <div class="terminal-chart-state" v-if="!selected">
        <div class="empty">
          <div class="big">⌁</div>
          输入代码 / 名称 / 拼音首字母，选择股票开始查看
        </div>
      </div>
      <div class="terminal-chart-state" v-else-if="detailLoading">
        <div class="loading">加载个股资料…</div>
      </div>
      <div class="terminal-chart-state" v-else-if="detailError">
        <div class="error-box" style="margin: 0">{{ detailError }}</div>
      </div>
      <div class="terminal-chart-state" v-else-if="barsLoading">
        <div class="loading">K 线加载中…</div>
      </div>
      <div class="terminal-chart-state" v-else-if="barsError">
        <div class="error-box" style="margin: 0">{{ barsError }}</div>
      </div>
      <div class="terminal-chart-state" v-else-if="!rows.length">
        <div class="empty">该区间暂无行情数据。</div>
      </div>
      <EChart v-else :option="chartOption" height="100%" />
    </div>

    <div class="terminal-status">
      <span v-if="!selected" class="muted">未选择股票</span>
      <template v-else-if="profile">
        <span>区间 {{ bars.start || '-' }} ~ {{ bars.end || '-' }}</span>
        <span>复权口径 {{ barsAdjustLabel }}</span>
        <span>K线 {{ rows.length }} 根</span>
        <span v-if="chanLoading">缠论计算中…</span>
        <span v-else-if="showChan">缠论 {{ segments.length }} 段</span>
        <span
          v-if="showChan && !chanLoading && !segments.length && !chanError && rows.length"
          class="muted"
        >
          当前区间未识别到有效波段
        </span>
        <span v-if="chanError" class="down">{{ chanError }}</span>
        <span v-if="bars.factor_missing" class="down">缺因子 {{ num(bars.factor_missing) }} 天</span>
        <span v-if="adjustWarning" style="color: #fde68a">{{ adjustWarning }}</span>
      </template>
      <span v-else class="muted">加载中…</span>
    </div>

    <div class="terminal-drawer-backdrop" v-if="drawerOpen" @click="drawerOpen = false"></div>
    <aside class="terminal-drawer" v-if="drawerOpen">
      <div class="terminal-drawer-head">
        <div class="panel-title">数据状态</div>
        <button class="btn btn-sm" @click="drawerOpen = false">关闭</button>
      </div>
      <div class="terminal-drawer-body">
        <div class="error-box" v-if="statusError">{{ statusError }}</div>
        <div class="error-box" v-if="syncError">{{ syncError }}</div>
        <div
          class="error-box"
          v-if="syncNote"
          style="border-color: rgba(56, 189, 248, 0.45); background: rgba(56, 189, 248, 0.08); color: #bae6fd"
        >
          {{ syncNote }}
        </div>

        <div class="chips" style="margin-bottom: 12px">
          <button class="btn btn-sm" @click="loadStatus" :disabled="statusLoading || syncBusy">
            {{ statusLoading ? '刷新中…' : '刷新' }}
          </button>
          <button class="btn btn-sm btn-primary" @click="syncToday" :disabled="syncBusy">
            {{ syncMode === 'daily' ? '同步中…' : '同步今日' }}
          </button>
          <button class="btn btn-sm" @click="syncHistory" :disabled="syncBusy">
            {{ syncMode === 'history' ? '补缺口中…' : '补缺口' }}
          </button>
        </div>

        <div v-if="job" class="advice-item" style="margin-bottom: 12px">
          <div class="grow">
            <div class="name">
              补缺口任务 <span class="mono tiny">{{ job.job_id }}</span>
              <span class="badge" :class="jobStatusClass(job.status)" style="margin-left: 6px">{{ job.status || '-' }}</span>
            </div>
            <div class="reason">{{ jobProgress || job.error || '等待进度…' }}</div>
            <div class="riskbar" v-if="progressPct" style="margin-top: 8px">
              <span :style="{ width: progressPct + '%' }"></span>
            </div>
            <div class="tiny muted" v-if="job.result?.daily_bars != null" style="margin-top: 4px">
              写入 {{ num(job.result.daily_bars) }} 行
            </div>
          </div>
        </div>

        <div class="loading" v-if="statusLoading && !status.ready">覆盖状态加载中…</div>
        <template v-else>
          <div class="grid grid-4">
            <div class="stat">
              <div class="stat-label">数据范围</div>
              <div class="stat-value small">{{ coverageSummary.start || '-' }}</div>
              <div class="stat-foot">至 {{ coverageSummary.end || '-' }}</div>
            </div>
            <div class="stat">
              <div class="stat-label">股票总数</div>
              <div class="stat-value small">{{ num(status.counts?.stock_basic) }}</div>
              <div class="stat-foot">有行情 {{ num(status.coverage?.universe?.distinct_codes) }} 只</div>
            </div>
            <div class="stat">
              <div class="stat-label">平均覆盖率</div>
              <div class="stat-value small">{{ pct(coverageSummary.avg_coverage) }}</div>
              <div class="stat-foot">
                最低 {{ pct(coverageSummary.min_coverage) }} · 阈值 {{ pct(coverageSummary.threshold) }}
              </div>
            </div>
            <div class="stat">
              <div class="stat-label">坏交易日</div>
              <div class="stat-value small" :class="badDays.length ? 'down' : ''">{{ num(coverageSummary.bad_days) }}</div>
              <div class="stat-foot">{{ num(coverageSummary.days) }} 个交易日</div>
            </div>
          </div>

          <div class="grid grid-4" style="margin-top: 12px">
            <div>
              <div class="tiny muted">复权因子缺失</div>
              <div class="strong" style="margin-top: 4px">{{ num(quality.adj_factors_missing) }}</div>
            </div>
            <div>
              <div class="tiny muted">OHLC 非法</div>
              <div class="strong" style="margin-top: 4px">{{ num(quality.ohlc_invalid) }}</div>
            </div>
            <div>
              <div class="tiny muted">pct_chg 异常</div>
              <div class="strong" style="margin-top: 4px">{{ num(quality.pct_chg_mismatch) }}</div>
            </div>
            <div>
              <div class="tiny muted">近 120 日行情缺口</div>
              <div class="strong" style="margin-top: 4px">{{ recentMissing.length }} 天</div>
            </div>
          </div>

          <div class="tiny muted" style="margin-top: 14px">情绪池质量</div>
          <div class="chips" style="margin-top: 6px" v-if="poolTables.length">
            <template v-for="[table, items] in poolTables" :key="table">
              <span class="chip muted" v-for="it in items" :key="table + '-' + it.quality">
                {{ table }} · {{ it.quality || '-' }} {{ num(it.n) }}
              </span>
            </template>
          </div>
          <div class="tiny muted" v-else style="margin-top: 4px">暂无情绪池分布数据。</div>

          <div class="tiny muted" style="margin-top: 12px">指数质量</div>
          <div class="chips" style="margin-top: 6px">
            <span class="chip muted" v-for="(value, code) in indexQuality" :key="code">{{ code }} · {{ value }}</span>
          </div>

          <div class="panel" style="margin-top: 16px">
            <div class="panel-head">
              <div class="panel-title">坏交易日与缺口</div>
              <span class="tiny muted">{{ badDays.length }} 天</span>
            </div>
            <div class="panel-body tight">
              <div class="scroll-x">
                <table class="tbl" v-if="badDays.length">
                  <thead>
                    <tr>
                      <th>日期</th>
                      <th class="num">应覆盖</th>
                      <th class="num">已覆盖</th>
                      <th class="num">覆盖率</th>
                      <th class="num">缺口数</th>
                      <th>缺失代码</th>
                      <th>原因</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="row in badDays" :key="row.date">
                      <td class="nowrap">{{ row.date }}</td>
                      <td class="num">{{ num(row.expected) }}</td>
                      <td class="num">{{ num(row.covered) }}</td>
                      <td class="num down">{{ pct(row.coverage) }}</td>
                      <td class="num">{{ num(row.missing_count) }}</td>
                      <td class="tiny muted">
                        {{ (row.missing_codes || []).slice(0, 10).join(' ') || '-' }}
                        <span v-if="(row.missing_codes || []).length > 10">…</span>
                      </td>
                      <td class="tiny muted">{{ row.reason || '-' }}</td>
                    </tr>
                  </tbody>
                </table>
                <div class="empty" v-else>无坏交易日。</div>
              </div>
            </div>
          </div>

          <div class="chips" style="margin-top: 12px" v-if="recentMissing.length">
            <span class="chip muted" v-for="d in recentMissing.slice(0, 12)" :key="d">{{ d }}</span>
          </div>
          <div class="note" style="margin-top: 10px">
            “补缺口”按 2023-01-01 至最新交易日执行历史回补；长任务在后台运行，完成后自动刷新覆盖状态。
          </div>
        </template>
      </div>
    </aside>
  </div>
</template>
