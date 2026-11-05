<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, qs } from '../api'
import EChart from '../components/EChart.vue'
import { money, num, pct, pctNum, signed, trendClass } from '../format'

type AdjustMode = 'none' | 'qfq' | 'hfq'
type ChartMode = 'daily' | 'timeshare' | 'm5' | 'm15' | 'm30' | 'm60'

interface ChanFractal {
  type: 'top' | 'bottom'
  date: string
  price: number
}

interface ChanStroke {
  index: number
  direction: 'up' | 'down'
  start_date: string
  start_price: number
  end_date: string
  end_price: number
  high: number
  low: number
  change_pct: number
  bars: number
}

interface ChanSegment {
  index: number
  label: string
  direction: 'up' | 'down'
  start_date: string
  start_price: number
  end_date: string
  end_price: number
  high: number
  low: number
  change_pct: number
  strokes: number
  bars: number
  is_open: boolean
}

interface ChanZhongshu {
  index: number
  zg: number
  zd: number
  gg: number
  dd: number
  start_date: string
  end_date: string
  strokes: number
  is_open: boolean
  direction: 'range'
}

interface ChanSignal {
  type: string
  side: 'buy' | 'sell'
  label: string
  date: string
  price: number
  segment_index?: number | null
  zhongshu_index?: number | null
  reason?: string
}

interface ChanDivergence {
  type: 'top' | 'bottom'
  label: string
  segment_index?: number | null
  date: string
  price: number
  area?: number
  prev_area?: number
  ratio?: number
  confirmed?: boolean
}

interface ChanSummary {
  date: string
  bias: 'opportunity' | 'risk' | 'neutral'
  label: string
  confidence: 'high' | 'medium' | 'low'
  score: number
  reasons: string[]
  signals?: ChanSignal[]
  trend_label: string
  zhongshu_label: string
  divergence_label: string
  disclaimer: string
}

const BOARD_LABELS: Record<string, string> = {
  sh: '沪市',
  sz: '深市',
  cy: '创业板',
  kc: '科创板',
  bj: '北交所'
}
const CHART_MODE_OPTIONS: { key: ChartMode; label: string }[] = [
  { key: 'daily', label: '日K' },
  { key: 'timeshare', label: '分时' },
  { key: 'm5', label: '5分' },
  { key: 'm15', label: '15分' },
  { key: 'm30', label: '30分' },
  { key: 'm60', label: '60分' }
]
const MINUTE_PERIOD_MAP: Record<string, number> = { m5: 5, m15: 15, m30: 30, m60: 60 }
const ADJUST_OPTIONS: { key: AdjustMode; label: string }[] = [
  { key: 'none', label: '不复权' },
  { key: 'qfq', label: '前复权' },
  { key: 'hfq', label: '后复权' }
]
const ADJUST_LABELS: Record<AdjustMode, string> = { none: '不复权', qfq: '前复权', hfq: '后复权' }

const SIGNAL_COLORS: Record<string, string> = {
  first_buy: '#ef4444',
  second_buy: '#f97316',
  third_buy: '#fb7185',
  first_sell: '#22c55e',
  second_sell: '#10b981',
  third_sell: '#84cc16'
}

function signalColor(type: string, side: 'buy' | 'sell') {
  return SIGNAL_COLORS[type] || (side === 'buy' ? '#f87171' : '#34d399')
}

function boardLabel(board?: string) {
  return BOARD_LABELS[board || ''] || board || '-'
}

function cleanNum(value: any): number | null {
  const n = Number(value)
  return Number.isFinite(n) ? n : null
}

function todayIso() {
  const d = new Date()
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

// ---------------------------------------------------------------- 市场条
const marketCycle = ref<any>({})
const marketIntraday = ref<any>({})
const marketCycleError = ref('')
const marketIntradayError = ref('')
const marketStatus = computed(() => String(marketIntraday.value?.market_status || ''))
const marketTrading = computed(() => marketStatus.value === '交易中' || marketStatus.value === '集合竞价')
const marketTime = computed(() =>
  String(marketIntraday.value?.ts || '').slice(11, 16) || String(marketCycle.value?.date || '')
)
const marketIndices = computed(() => (Array.isArray(marketCycle.value?.indices) ? marketCycle.value.indices : []))
const marketMetrics = computed(() => marketCycle.value?.metrics || {})
const intradayMarket = computed(() => marketIntraday.value?.market || {})
let marketTimer: number | undefined
let marketLoaded = false

async function loadMarket() {
  const [cycleResult, statusResult] = await Promise.allSettled([
    api.get('/api/market/cycle'),
    api.get('/api/intraday/status')
  ])
  if (cycleResult.status === 'fulfilled') {
    marketCycle.value = cycleResult.value || {}
    marketCycleError.value = ''
  } else {
    marketCycle.value = {}
    marketCycleError.value = cycleResult.reason?.message || '指数加载失败'
  }
  if (statusResult.status === 'fulfilled') {
    marketIntraday.value = statusResult.value || {}
    marketIntradayError.value = ''
  } else {
    marketIntraday.value = {}
    marketIntradayError.value = statusResult.reason?.message || '盘中状态加载失败'
  }
  marketLoaded = true
}

// ---------------------------------------------------------------- 搜索
const route = useRoute()
const router = useRouter()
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
let searchTask: { q: string; seq: number; promise: Promise<any[]> } | null = null

async function runSearch(): Promise<any[]> {
  const q = query.value.trim()
  if (!q) {
    results.value = []
    searched.value = false
    searchError.value = ''
    searchLoading.value = false
    searchTask = null
    return []
  }
  const seq = ++searchSeq
  searchLoading.value = true
  searchError.value = ''
  const promise = (async () => {
    try {
      const data = await api.get(
        `/api/stocks/search${qs({
          q,
          limit: 20,
          include_delisted: includeDelisted.value ? 'true' : 'false'
        })}`
      )
      if (seq !== searchSeq) return []
      results.value = data.items || []
      searched.value = true
      searchOpen.value = true
      return results.value as any[]
    } catch (e: any) {
      if (seq !== searchSeq) return []
      results.value = []
      searched.value = true
      searchError.value = e?.message || '搜索失败'
      return []
    } finally {
      if (seq === searchSeq) searchLoading.value = false
    }
  })()
  searchTask = { q, seq, promise }
  return promise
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
  if (searchTimer) {
    window.clearTimeout(searchTimer)
    searchTimer = undefined
  }
  const input = query.value.trim()
  if (!input) return
  let items: any[] = []
  const task = searchTask
  if (task && task.q === input && task.seq === searchSeq) {
    // 等待防抖触发的在途请求，避免重复发起导致 searchSeq 竞态
    items = await task.promise
    if (query.value.trim() !== input) items = await runSearch()
  } else {
    items = await runSearch()
  }
  searchOpen.value = true
  const first = items.find((item) => item?.code)
  if (first) {
    await selectStock(first)
    return
  }
  // 搜索结果为空时，6 位代码可直接兜底查询个股资料
  const code = query.value.trim()
  if (/^\d{6}$/.test(code)) await selectStock({ code })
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
const adjust = ref<AdjustMode>('qfq')
const showChan = ref(true)
const showStrokes = ref(true)
const showSegments = ref(true)
const showZhongshu = ref(true)
const showSignals = ref(true)
const chartMode = ref<ChartMode>('daily')
const intradayBars = ref<any[]>([])
const intradayBarsDate = ref('')
const intradayBarsLoading = ref(false)
const intradayBarsError = ref('')
// 分时（真实 1 分钟）
const timeshareData = ref<any>({ available: false, bars: [], auction: {}, summary: {}, reason: '' })
const timeshareLoading = ref(false)
const timeshareError = ref('')
const timeshareFallback = ref(false)
// 分钟 K（5/15/30/60）
const minutesData = ref<any>({ available: false, rows: [], reason: '' })
const minutesLoading = ref(false)
const minutesError = ref('')
let selectSeq = 0
let barsSeq = 0
let intradaySeq = 0
let timeshareSeq = 0
let minutesSeq = 0

async function loadBars() {
  if (!profile.value) return
  const code = profile.value.code || selected.value?.code
  if (!code) return
  const seq = ++barsSeq
  const anchor = String(profile.value.last_bar || profile.value.last_date || '')
  // 日 K 始终从 2023-01-03 加载，默认展示窗口由图表缩放控制。
  const start = '2023-01-03'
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
  const code = String(row.code)
  searchOpen.value = false
  const seq = ++selectSeq
  barsSeq++
  intradaySeq++
  timeshareSeq++
  minutesSeq++
  selected.value = row
  if (String(route.query.code || '') !== code) {
    // 同步当前个股到 URL，刷新/分享时保留上下文；同 code 不写回，避免 watch 循环
    await router.replace({ query: { ...route.query, code } })
  }
  if (seq !== selectSeq) return
  profile.value = null
  bars.value = {}
  chan.value = {}
  intradayBars.value = []
  intradayBarsDate.value = ''
  intradayBarsError.value = ''
  timeshareData.value = { available: false, bars: [], auction: {}, summary: {}, reason: '' }
  timeshareError.value = ''
  timeshareFallback.value = false
  minutesData.value = { available: false, rows: [], reason: '' }
  minutesError.value = ''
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
  if (seq === selectSeq && profile.value) {
    await loadChartData()
  }
}

function routeCode(raw: any): string {
  if (Array.isArray(raw)) return String(raw[0] || '')
  return String(raw || '')
}

watch(
  () => route.query.code,
  async (raw) => {
    const code = routeCode(raw)
    if (!code || code === selected.value?.code) return
    await selectStock({ code })
  },
  { immediate: true }
)

async function setAdjust(mode: AdjustMode) {
  if (adjust.value === mode) return
  adjust.value = mode
  await loadBars()
}

async function setChartMode(mode: ChartMode) {
  if (chartMode.value === mode) return
  chartMode.value = mode
  await loadChartData()
}

async function loadChartData() {
  if (!profile.value) return
  if (chartMode.value === 'daily') {
    await loadBars()
    return
  }
  if (chartMode.value === 'timeshare') {
    await loadTimeshare()
    return
  }
  await loadMinutes()
}

// ---------------------------------------------------------------- 当日 3 分钟
async function loadIntradayBars() {
  const code = profile.value?.code || selected.value?.code
  if (!code) return
  const seq = ++intradaySeq
  intradayBarsLoading.value = true
  intradayBarsError.value = ''
  try {
    const data = await api.get(`/api/intraday/bars${qs({ code })}`)
    if (seq !== intradaySeq) return
    intradayBars.value = Array.isArray(data.rows) ? data.rows : []
    intradayBarsDate.value = String(data.date || '')
  } catch (e: any) {
    if (seq !== intradaySeq) return
    intradayBars.value = []
    intradayBarsError.value = e?.message || '盘中 K 加载失败'
  } finally {
    if (seq === intradaySeq) intradayBarsLoading.value = false
  }
}

// ---------------------------------------------------------------- 分时与分钟 K
async function loadTimeshare() {
  const code = profile.value?.code || selected.value?.code
  if (!code) return
  const seq = ++timeshareSeq
  timeshareLoading.value = true
  timeshareError.value = ''
  timeshareFallback.value = false
  try {
    // 不传日期：由后端按交易日优先取今日，休市时自动回退最近一个交易日。
    const data = await api.get(`/api/stocks/${code}/intraday`)
    if (seq !== timeshareSeq) return
    timeshareData.value = data || { available: false, bars: [], auction: {}, summary: {}, reason: '' }
    const auctionCount =
      (data?.auction?.open?.points || []).length + (data?.auction?.close?.points || []).length
    const hasData = (data?.bars || []).length > 0 || auctionCount > 0
    // 分时源不可用且无任何竞价点：回退到盘中 3 分钟快照。
    if (!data?.available && !hasData) {
      timeshareFallback.value = true
      await loadIntradayBars()
    }
  } catch (e: any) {
    if (seq !== timeshareSeq) return
    timeshareData.value = { available: false, bars: [], auction: {}, summary: {}, reason: '' }
    timeshareError.value = e?.message || '分时数据加载失败'
    timeshareFallback.value = true
    await loadIntradayBars()
  } finally {
    if (seq === timeshareSeq) timeshareLoading.value = false
  }
}

async function loadMinutes() {
  const code = profile.value?.code || selected.value?.code
  if (!code) return
  const period = MINUTE_PERIOD_MAP[chartMode.value]
  if (!period) return
  const seq = ++minutesSeq
  minutesLoading.value = true
  minutesError.value = ''
  try {
    // 不传日期：后端默认今日；周末/休市时仍会返回最近几个交易日的分钟 K。
    const data = await api.get(`/api/stocks/${code}/minutes${qs({ period, days: 5 })}`)
    if (seq !== minutesSeq) return
    minutesData.value = data || { available: false, rows: [], reason: '' }
  } catch (e: any) {
    if (seq !== minutesSeq) return
    minutesData.value = { available: false, rows: [], reason: '' }
    minutesError.value = e?.message || '分钟 K 加载失败'
  } finally {
    if (seq === minutesSeq) minutesLoading.value = false
  }
}

const intradayBarOption = computed(() => {
  const rows = intradayBars.value
  const times = rows.map((r: any) => String(r.ts || '').slice(11, 16))
  const prices = rows.map((r: any) => [Number(r.open), Number(r.close), Number(r.low), Number(r.high)])
  const volumes = rows.map((r: any) => Number(r.volume || 0))
  return {
    backgroundColor: 'transparent',
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'cross' },
      backgroundColor: 'rgba(10,17,32,0.95)',
      borderColor: 'rgba(148,163,184,0.3)',
      textStyle: { color: '#e6edf7', fontSize: 12 },
      formatter: (params: any[]) => {
        const row = rows[params[0]?.dataIndex ?? 0] || {}
        return `${String(row.ts || '').slice(11, 16)}<br/>开 ${num(row.open, 2)} 高 ${num(row.high, 2)}<br/>低 ${num(row.low, 2)} 收 ${num(row.close, 2)}<br/>量 ${money(row.amount)}`
      }
    },
    axisPointer: { link: [{ xAxisIndex: 'all' }] },
    grid: [
      { left: 56, right: 16, top: 16, height: '62%' },
      { left: 56, right: 16, top: '76%', height: '16%' }
    ],
    xAxis: [
      {
        type: 'category', data: times, gridIndex: 0,
        axisLine: { lineStyle: { color: 'rgba(148,163,184,0.3)' } },
        axisLabel: { color: '#93a4bd', fontSize: 10 }
      },
      {
        type: 'category', data: times, gridIndex: 1,
        axisLine: { lineStyle: { color: 'rgba(148,163,184,0.3)' } },
        axisLabel: { show: false }
      }
    ],
    yAxis: [
      {
        scale: true, gridIndex: 0,
        axisLabel: { color: '#93a4bd', fontSize: 10 },
        splitLine: { lineStyle: { color: 'rgba(148,163,184,0.10)' } }
      },
      {
        gridIndex: 1, name: '量',
        nameTextStyle: { color: '#93a4bd', fontSize: 10 },
        axisLabel: { color: '#93a4bd', fontSize: 10 },
        splitLine: { show: false }
      }
    ],
    dataZoom: [
      { type: 'inside', xAxisIndex: [0, 1], start: 0, end: 100 },
      { type: 'slider', xAxisIndex: [0, 1], start: 0, end: 100, bottom: 0, height: 16 }
    ],
    series: [
      {
        name: '3分钟 K', type: 'candlestick', data: prices,
        itemStyle: {
          color: '#ef4444', color0: '#22c55e',
          borderColor: '#ef4444', borderColor0: '#22c55e'
        }
      },
      {
        name: '成交量', type: 'bar', xAxisIndex: 1, yAxisIndex: 1,
        data: volumes, itemStyle: { color: 'rgba(56,189,248,0.45)' }, barMaxWidth: 8
      }
    ]
  }
})

// ---------------------------------------------------------------- 分时图
function hhmm(value: any) {
  const text = String(value || '')
  const matched = text.match(/(\d{2}):(\d{2})/)
  return matched ? `${matched[1]}:${matched[2]}` : text
}

interface TimeshareSeries {
  cats: string[]
  prices: (number | null)[]
  avgs: (number | null)[]
  volumes: (number | null)[]
  volumeColors: string[]
  preclose: number | null
  openSpan: [string, string] | null
  closeSpan: [string, string] | null
}

function buildTimeshareSeries(data: any): TimeshareSeries {
  const open = data?.auction?.open || {}
  const close = data?.auction?.close || {}
  const openPoints = open.available && Array.isArray(open.points) ? open.points : []
  const bars = Array.isArray(data?.bars) ? data.bars : []
  const closePoints = close.available && Array.isArray(close.points) ? close.points : []
  const cats: string[] = []
  const prices: (number | null)[] = []
  const avgs: (number | null)[] = []
  const volumes: (number | null)[] = []
  const volumeColors: string[] = []
  let prevPrice: number | null = null
  const push = (ts: string, price: any, avg: any, volume: any) => {
    const value = cleanNum(price)
    cats.push(ts)
    prices.push(value)
    avgs.push(cleanNum(avg))
    volumes.push(cleanNum(volume))
    if (value != null && prevPrice != null) {
      volumeColors.push(value >= prevPrice ? 'rgba(248,113,113,0.55)' : 'rgba(52,211,153,0.55)')
    } else {
      volumeColors.push('rgba(148,163,184,0.4)')
    }
    if (value != null) prevPrice = value
  }
  // 早盘竞价：先放竞价点，再插入视觉缺口。
  openPoints.forEach((point: any) => push(hhmm(point.ts), point.price, null, point.volume))
  if (open.available) {
    cats.push('09:25→09:30')
    prices.push(null)
    avgs.push(null)
    volumes.push(null)
    volumeColors.push('rgba(148,163,184,0.4)')
  }
  const barTimes: string[] = []
  bars.forEach((bar: any) => {
    const ts = hhmm(bar.ts)
    barTimes.push(ts)
    push(ts, bar.price, bar.avg_price, bar.volume)
  })
  // 尾盘撮合点若已包含在连续竞价中，则去重；否则补到末尾。
  const seenClose: string[] = []
  closePoints.forEach((point: any) => {
    const ts = hhmm(point.ts)
    if (barTimes.includes(ts) || seenClose.includes(ts)) return
    seenClose.push(ts)
    push(ts, point.price, null, point.volume)
  })

  const openSpan: [string, string] | null = openPoints.length
    ? [hhmm(openPoints[0].ts), hhmm(openPoints[openPoints.length - 1].ts)]
    : null
  const tailCats = cats.filter((item) => item >= '14:57' && item <= '15:00')
  const closeSpan: [string, string] | null =
    close.available && tailCats.length ? [tailCats[0], tailCats[tailCats.length - 1]] : null

  return {
    cats,
    prices,
    avgs,
    volumes,
    volumeColors,
    preclose: cleanNum(data?.preclose),
    openSpan,
    closeSpan
  }
}

function timeshareChartOption(data: any) {
  const series = buildTimeshareSeries(data)
  const markArea: any[] = []
  const spanArea = (span: [string, string], label: string) => ([
    {
      xAxis: span[0],
      itemStyle: { color: 'rgba(56,189,248,0.08)' },
      label: {
        show: true,
        position: 'insideTop',
        formatter: label,
        color: '#93a4bd',
        fontSize: 10,
        backgroundColor: 'rgba(10,17,32,0.6)',
        padding: [1, 4],
        borderRadius: 3
      }
    },
    { xAxis: span[1] }
  ])
  if (series.openSpan) markArea.push(spanArea(series.openSpan, '早盘竞价 09:15–09:25'))
  if (series.closeSpan) markArea.push(spanArea(series.closeSpan, '尾盘撮合 14:57–15:00'))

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
        const cat = series.cats[idx] || '-'
        const price = series.prices[idx]
        const avg = series.avgs[idx]
        return [
          `<b>${cat}</b>`,
          `价格 ${price == null ? '-' : num(price, 2)}`,
          `均价 ${avg == null ? '-' : num(avg, 2)}`,
          `成交量 ${series.volumes[idx] == null ? '-' : money(series.volumes[idx])}`
        ].join('<br/>')
      }
    },
    grid: [
      { left: 56, right: 16, top: 12, height: '64%' },
      { left: 56, right: 16, top: '78%', height: '14%' }
    ],
    xAxis: [
      {
        type: 'category', data: series.cats, gridIndex: 0,
        axisLine: { lineStyle: { color: 'rgba(148,163,184,0.3)' } },
        axisLabel: { show: false }
      },
      {
        type: 'category', data: series.cats, gridIndex: 1,
        axisLine: { lineStyle: { color: 'rgba(148,163,184,0.3)' } },
        axisLabel: { color: '#93a4bd', fontSize: 10 }
      }
    ],
    yAxis: [
      {
        scale: true, gridIndex: 0,
        axisLabel: { color: '#93a4bd', fontSize: 10 },
        splitLine: { lineStyle: { color: 'rgba(148,163,184,0.10)' } }
      },
      {
        gridIndex: 1, name: '量',
        nameTextStyle: { color: '#93a4bd', fontSize: 10 },
        axisLabel: { color: '#93a4bd', fontSize: 10 },
        splitLine: { show: false }
      }
    ],
    dataZoom: [
      { type: 'inside', xAxisIndex: [0, 1], start: 0, end: 100 },
      { type: 'slider', xAxisIndex: [0, 1], start: 0, end: 100, bottom: 0, height: 14 }
    ],
    series: [
      {
        name: '价格',
        type: 'line',
        data: series.prices,
        connectNulls: true,
        symbol: 'none',
        lineStyle: { color: '#f8fafc', width: 1.6 },
        itemStyle: { color: '#f8fafc' },
        markLine: series.preclose && series.preclose > 0
          ? {
              silent: true,
              symbol: 'none',
              lineStyle: { color: '#94a3b8', type: 'dashed', width: 1 },
              label: {
                position: 'insideEndTop',
                formatter: `昨收 ${num(series.preclose, 2)}`,
                color: '#93a4bd',
                fontSize: 10
              },
              data: [{ yAxis: series.preclose }]
            }
          : undefined,
        markArea: markArea.length ? { silent: true, data: markArea } : undefined
      },
      {
        name: '均价',
        type: 'line',
        data: series.avgs,
        connectNulls: true,
        symbol: 'none',
        lineStyle: { color: '#facc15', width: 1.4, type: 'dashed' },
        itemStyle: { color: '#facc15' }
      },
      {
        name: '成交量',
        type: 'bar',
        xAxisIndex: 1,
        yAxisIndex: 1,
        data: series.volumes.map((value, index) => ({
          value,
          itemStyle: { color: series.volumeColors[index] }
        })),
        barMaxWidth: 6
      }
    ]
  }
}

const timeshareOption = computed(() => timeshareChartOption(timeshareData.value))
const timeshareHasBars = computed(() => (timeshareData.value?.bars || []).length > 0)
const timeshareHasAuction = computed(() =>
  Boolean((timeshareData.value?.auction?.open?.points || []).length) ||
  Boolean((timeshareData.value?.auction?.close?.points || []).length)
)
const timeshareHasData = computed(() => timeshareHasBars.value || timeshareHasAuction.value)
const timeshareReason = computed(() =>
  timeshareError.value || timeshareData.value?.reason || '暂无分时数据'
)

// ---------------------------------------------------------------- 分钟 K
const minuteRows = computed<any[]>(() => (Array.isArray(minutesData.value?.rows) ? minutesData.value.rows : []))
const minutePeriod = computed(() => MINUTE_PERIOD_MAP[chartMode.value] || 0)
const minuteOption = computed(() => {
  const rows = minuteRows.value
  const labels = rows.map((r: any) => String(r.ts || '').slice(5, 16))
  const candles = rows.map((r: any) => [cleanNum(r.open), cleanNum(r.close), cleanNum(r.low), cleanNum(r.high)])
  const volumes = rows.map((r: any) => ({
    value: cleanNum(r.volume),
    itemStyle: {
      color: Number(r.close) >= Number(r.open) ? 'rgba(248,113,113,0.55)' : 'rgba(52,211,153,0.55)'
    }
  }))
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
        const row = rows[params?.[0]?.dataIndex ?? 0] || {}
        return [
          `<b>${String(row.ts || '').slice(0, 16)}</b>`,
          `开 ${num(row.open, 2)}　高 ${num(row.high, 2)}　低 ${num(row.low, 2)}　收 ${num(row.close, 2)}`,
          `均价 ${num(row.avg_price, 2)}　成交额 ${money(row.amount)}`
        ].join('<br/>')
      }
    },
    grid: [
      { left: 56, right: 16, top: 12, height: '64%' },
      { left: 56, right: 16, top: '78%', height: '14%' }
    ],
    xAxis: [
      {
        type: 'category', data: labels, gridIndex: 0,
        axisLine: { lineStyle: { color: 'rgba(148,163,184,0.3)' } },
        axisLabel: { show: false }
      },
      {
        type: 'category', data: labels, gridIndex: 1,
        axisLine: { lineStyle: { color: 'rgba(148,163,184,0.3)' } },
        axisLabel: { color: '#93a4bd', fontSize: 10 }
      }
    ],
    yAxis: [
      {
        scale: true, gridIndex: 0,
        axisLabel: { color: '#93a4bd', fontSize: 10 },
        splitLine: { lineStyle: { color: 'rgba(148,163,184,0.10)' } }
      },
      {
        gridIndex: 1, name: '量',
        nameTextStyle: { color: '#93a4bd', fontSize: 10 },
        axisLabel: { color: '#93a4bd', fontSize: 10, formatter: (v: number) => money(v) },
        splitLine: { show: false }
      }
    ],
    dataZoom: [
      { type: 'inside', xAxisIndex: [0, 1], start: 0, end: 100 },
      { type: 'slider', xAxisIndex: [0, 1], start: 0, end: 100, bottom: 0, height: 14 }
    ],
    series: [
      {
        name: `${minutePeriod.value}分钟 K`,
        type: 'candlestick',
        data: candles,
        itemStyle: {
          color: '#f87171', color0: '#34d399',
          borderColor: '#f87171', borderColor0: '#34d399'
        }
      },
      { name: '成交量', type: 'bar', xAxisIndex: 1, yAxisIndex: 1, data: volumes, barMaxWidth: 6 }
    ]
  }
})

// ---------------------------------------------------------------- 分时弹窗
const intradayDialog = ref<{
  open: boolean
  code: string
  name: string
  date: string
  data: any
  loading: boolean
  error: string
}>({ open: false, code: '', name: '', date: '', data: null, loading: false, error: '' })
let dialogSeq = 0

const dialogCanRefresh = computed(() =>
  intradayDialog.value.date === todayIso() && marketTrading.value
)
const dialogSummary = computed(() => intradayDialog.value.data?.summary || {})
const dialogHasData = computed(() => {
  const data = intradayDialog.value.data
  if (!data) return false
  return Boolean((data.bars || []).length) ||
    Boolean((data.auction?.open?.points || []).length) ||
    Boolean((data.auction?.close?.points || []).length)
})
const dialogWarnings = computed<string[]>(() => {
  const data = intradayDialog.value.data
  if (!data) return []
  const list: string[] = []
  if (data.reason) list.push(data.reason)
  const open = data.auction?.open
  if (open && !open.available && open.reason) list.push(`早盘竞价：${open.reason}`)
  const close = data.auction?.close
  if (close && !close.available && close.reason) list.push(`尾盘撮合：${close.reason}`)
  return list
})
const dialogOption = computed(() => timeshareChartOption(intradayDialog.value.data))

async function loadIntradayDialog() {
  const { code, date } = intradayDialog.value
  if (!code || !date) return
  const seq = ++dialogSeq
  intradayDialog.value = { ...intradayDialog.value, loading: true, error: '' }
  try {
    const data = await api.get(`/api/stocks/${code}/intraday${qs({ date })}`)
    if (seq !== dialogSeq) return
    intradayDialog.value = { ...intradayDialog.value, data, loading: false }
  } catch (e: any) {
    if (seq !== dialogSeq) return
    intradayDialog.value = { ...intradayDialog.value, data: null, loading: false, error: e?.message || '分时加载失败' }
  }
}

async function openIntradayDialog(day: string) {
  const code = String(profile.value?.code || selected.value?.code || '')
  if (!code) return
  intradayDialog.value = {
    open: true,
    code,
    name: String(profile.value?.name || selected.value?.name || ''),
    date: day,
    data: null,
    loading: true,
    error: ''
  }
  await loadIntradayDialog()
}

function closeIntradayDialog() {
  dialogSeq++
  intradayDialog.value = { ...intradayDialog.value, open: false }
}

function onChartClick(params: any) {
  if (params?.seriesType !== 'candlestick' || chartMode.value !== 'daily') return
  const row = rows.value[params.dataIndex]
  const day = String(row?.date || '')
  if (!day) return
  void openIntradayDialog(day)
}

// ---------------------------------------------------------------- 右侧持仓 / 今日强势面板
const picksOpen = ref(false)
const picksData = ref<any>({})
const picksLoading = ref(false)
const picksError = ref('')
const picksMinPct = ref(3)
const picksMinAmountYi = ref(1)
const picksMainlineOnly = ref(false)
let picksSeq = 0
let picksFilterTimer: number | undefined
let picksTimer: number | undefined

const picksItems = computed<any[]>(() =>
  Array.isArray(picksData.value?.items) ? picksData.value.items : []
)
const picksModeLabel = computed(() => {
  const info = picksData.value || {}
  if (String(info.mode) === 'intraday') {
    const time = String(info.ts || '').slice(11, 16)
    return time ? `盘中口径 ${time}` : '盘中口径'
  }
  return info.date ? `盘后口径 ${info.date}` : '盘后口径'
})

const account = ref<any>({})
const tradeRows = ref<any[]>([])
const positionOpen = ref(typeof window !== 'undefined' ? window.innerWidth >= 1400 : true)
const positionLoading = ref(false)
const positionError = ref('')
const tradesLoading = ref(false)
const tradesError = ref('')
const tradeNote = ref('')
const settingsCash = ref<string | number>('')
const settingsDirty = ref(false)
const settingsBusy = ref(false)
const settingsError = ref('')
const importBusy = ref(false)
let positionTimer: number | undefined
let tradesSeq = 0

const positionRows = computed<any[]>(() =>
  Array.isArray(account.value?.positions) ? account.value.positions : []
)
const positionMap = computed<Record<string, any>>(() => {
  const map: Record<string, any> = {}
  positionRows.value.forEach((item: any) => {
    if (item?.code) map[String(item.code)] = item
  })
  return map
})
const currentPosition = computed<any | null>(() => positionOf(selected.value?.code))
const canSell = computed(() => Number(currentPosition.value?.available_shares || 0) > 0)

function positionOf(code?: any) {
  const key = String(code || '')
  return key ? positionMap.value[key] || null : null
}

async function loadAccount() {
  positionLoading.value = true
  positionError.value = ''
  try {
    account.value = (await api.get('/api/trading/account')) || {}
  } catch (e: any) {
    positionError.value = e?.message || '账户加载失败'
  } finally {
    positionLoading.value = false
  }
}

async function loadTrades() {
  const seq = ++tradesSeq
  tradesLoading.value = true
  tradesError.value = ''
  try {
    const data = await api.get('/api/trading/trades?limit=20')
    if (seq !== tradesSeq) return
    tradeRows.value = Array.isArray(data?.rows) ? data.rows : []
  } catch (e: any) {
    if (seq !== tradesSeq) return
    tradesError.value = e?.message || '成交记录加载失败'
  } finally {
    if (seq === tradesSeq) tradesLoading.value = false
  }
}

async function loadPositions() {
  await Promise.all([loadAccount(), loadTrades()])
}

function openPositionPanel() {
  positionOpen.value = true
  picksOpen.value = false
  settingsError.value = ''
  void loadPositions()
}

function togglePosition() {
  if (positionOpen.value) {
    positionOpen.value = false
    return
  }
  openPositionPanel()
}

async function loadPicks() {
  const seq = ++picksSeq
  picksLoading.value = true
  picksError.value = ''
  try {
    const minAmount = Math.max(0, Number(picksMinAmountYi.value) || 0) * 1e8
    const data = await api.get(
      `/api/stocks/picks${qs({
        min_pct: Number(picksMinPct.value) || 0,
        min_amount: Math.round(minAmount),
        mainline_only: picksMainlineOnly.value ? 'true' : 'false',
        limit: 20
      })}`
    )
    if (seq !== picksSeq) return
    picksData.value = data || {}
  } catch (e: any) {
    if (seq !== picksSeq) return
    picksData.value = { items: [], reason: '' }
    picksError.value = e?.message || '强势股加载失败'
  } finally {
    if (seq === picksSeq) picksLoading.value = false
  }
}

function togglePicks() {
  if (picksOpen.value) {
    picksOpen.value = false
    return
  }
  picksOpen.value = true
  positionOpen.value = false
  void loadPicks()
}

function viewPick(item: any) {
  if (!item?.code) return
  void selectStock({ code: item.code, name: item.name })
  if (window.innerWidth < 900) picksOpen.value = false
}

async function buyPick(item: any) {
  if (!item?.code) return
  await selectStock({ code: item.code, name: item.name })
  openTrade(item.code, item.name, 'buy', Number(item.price) || 0)
}

watch([picksMinPct, picksMinAmountYi, picksMainlineOnly], () => {
  if (!picksOpen.value) return
  if (picksFilterTimer) window.clearTimeout(picksFilterTimer)
  picksFilterTimer = window.setTimeout(() => {
    picksFilterTimer = undefined
    void loadPicks()
  }, 320)
})

function stopPositionTimer() {
  if (positionTimer) {
    window.clearInterval(positionTimer)
    positionTimer = undefined
  }
}

function syncPositionTimer() {
  stopPositionTimer()
  if (!positionOpen.value || !marketTrading.value) return
  positionTimer = window.setInterval(() => {
    if (positionOpen.value && marketTrading.value) void loadPositions()
  }, 60_000)
}

function stopPicksTimer() {
  if (picksTimer) {
    window.clearInterval(picksTimer)
    picksTimer = undefined
  }
}

function syncPicksTimer() {
  stopPicksTimer()
  if (!picksOpen.value || !marketTrading.value) return
  picksTimer = window.setInterval(() => {
    if (picksOpen.value && marketTrading.value) void loadPicks()
  }, 60_000)
}

watch([positionOpen, marketTrading], syncPositionTimer)
watch([picksOpen, marketTrading], syncPicksTimer)
watch(
  () => account.value?.initial_cash,
  (value) => {
    if (!settingsDirty.value && value != null) settingsCash.value = value
  },
  { immediate: true }
)

// ---------------------------------------------------------------- 买卖弹窗
type TradeSide = 'buy' | 'sell'

const tradeDialog = ref<{
  open: boolean
  code: string
  name: string
  side: TradeSide
  price: number
  shares: string
  busy: boolean
  error: string
}>({ open: false, code: '', name: '', side: 'buy', price: 0, shares: '', busy: false, error: '' })

const tradePriceNum = computed(() => Number(tradeDialog.value.price) || 0)
const tradeSharesNum = computed(() => {
  const value = Number(tradeDialog.value.shares)
  return Number.isFinite(value) ? Math.floor(value) : 0
})
const tradeAmount = computed(() => tradePriceNum.value * tradeSharesNum.value)
const tradeFeeBreakdown = computed(() => {
  const amount = tradeAmount.value
  if (amount <= 0) return { commission: 0, transfer: 0, stamp: 0, total: 0 }
  const commission = Math.max(5, amount * 0.00025)
  const transfer = amount * 0.00001
  const stamp = tradeDialog.value.side === 'sell' ? amount * 0.0005 : 0
  return { commission, transfer, stamp, total: commission + transfer + stamp }
})
const tradeCashAfter = computed(() => {
  const cash = Number(account.value?.cash) || 0
  const fee = tradeFeeBreakdown.value.total
  return tradeDialog.value.side === 'buy'
    ? cash - tradeAmount.value - fee
    : cash + tradeAmount.value - fee
})
const tradeAvailableShares = computed(() =>
  Math.max(0, Math.floor(Number(positionOf(tradeDialog.value.code)?.available_shares) || 0))
)
const tradeMaxBuyShares = computed(() => {
  const price = tradePriceNum.value
  const cash = Number(account.value?.cash) || 0
  if (!(price > 0) || cash <= 0) return 0
  return Math.floor(cash / price / 100) * 100
})

function openTrade(code: string, name: string, side: TradeSide, price?: number) {
  if (!code) return
  const pos = positionOf(code)
  const profileMatches = String(profile.value?.code || '') === String(code)
  let value = Number(price)
  if (!Number.isFinite(value) || value <= 0) {
    if (side === 'sell' && Number(pos?.last_price) > 0) value = Number(pos?.last_price)
    else if (profileMatches && Number(profile.value?.last_close) > 0) value = Number(profile.value?.last_close)
    else value = Number(pos?.last_price) || 0
  }
  tradeDialog.value = {
    open: true,
    code: String(code),
    name: String(name || pos?.name || ''),
    side,
    price: value > 0 ? Number(value.toFixed(2)) : 0,
    shares: '',
    busy: false,
    error: ''
  }
}

function buyCurrent() {
  const code = String(profile.value?.code || selected.value?.code || '')
  if (!code) return
  openTrade(code, String(profile.value?.name || selected.value?.name || ''), 'buy', Number(profile.value?.last_close))
}

function sellCurrent() {
  const pos = currentPosition.value
  if (!pos) return
  openTrade(pos.code, pos.name, 'sell', Number(pos.last_price))
}

function setTradeFraction(ratio: number) {
  const side = tradeDialog.value.side
  const base = side === 'sell' ? tradeAvailableShares.value : tradeMaxBuyShares.value
  let shares = Math.floor(base * ratio)
  if (side === 'buy') shares = Math.floor(shares / 100) * 100
  tradeDialog.value.shares = shares > 0 ? String(shares) : ''
}

function closeTrade() {
  if (tradeDialog.value.busy) return
  tradeDialog.value = { ...tradeDialog.value, open: false, busy: false, error: '' }
}

function validateTrade(): string {
  const price = Number(tradeDialog.value.price)
  if (!Number.isFinite(price) || price <= 0) return '请输入大于 0 的价格'
  const raw = String(tradeDialog.value.shares).trim()
  if (!/^\d+$/.test(raw) || Number(raw) <= 0) return '请输入正整数股数'
  const shares = Number(raw)
  if (tradeDialog.value.side === 'buy') {
    if (shares % 100 !== 0) return '买入股数需为 100 的整数倍'
    if (tradeAmount.value + tradeFeeBreakdown.value.total > Number(account.value?.cash || 0)) {
      return `可用现金不足，最多可买 ${num(tradeMaxBuyShares.value)} 股`
    }
  } else if (shares > tradeAvailableShares.value) {
    return `可卖股数不足，最多 ${num(tradeAvailableShares.value)} 股`
  }
  return ''
}

async function submitTrade() {
  if (tradeDialog.value.busy) return
  const error = validateTrade()
  if (error) {
    tradeDialog.value.error = error
    return
  }
  const { code, side, price } = tradeDialog.value
  const shares = Number(tradeDialog.value.shares)
  const label = side === 'buy' ? '买入' : '卖出'
  tradeDialog.value = { ...tradeDialog.value, busy: true, error: '' }
  try {
    const result = await api.post('/api/trading/orders', { code, side, shares, price: Number(price) })
    if (result?.account) account.value = result.account
    tradeDialog.value = { ...tradeDialog.value, open: false, busy: false, error: '' }
    tradeNote.value = `${label}成功`
    await loadPositions()
  } catch (e: any) {
    tradeDialog.value = { ...tradeDialog.value, busy: false, error: e?.message || `${label}失败` }
  }
}

async function deleteTradeRow(row: any) {
  if (!row?.trade_id) return
  if (!window.confirm('撤销这笔成交？')) return
  positionError.value = ''
  try {
    const result = await api.del(`/api/trading/trades/${encodeURIComponent(String(row.trade_id))}`)
    if (result?.account) account.value = result.account
    tradeNote.value = '已撤销成交'
    await loadPositions()
  } catch (e: any) {
    positionError.value = e?.message || '撤销成交失败'
  }
}

async function importSnapshot() {
  if (importBusy.value) return
  importBusy.value = true
  settingsError.value = ''
  try {
    const result = await api.post('/api/trading/import-snapshot', {})
    if (result?.account) account.value = result.account
    tradeNote.value = `已导入底仓 ${num(result?.created)} 笔（${result?.date || '-'}）`
    await loadPositions()
  } catch (e: any) {
    settingsError.value = e?.message || '导入底仓失败'
  } finally {
    importBusy.value = false
  }
}

async function saveSettings() {
  const value = Number(settingsCash.value)
  if (!Number.isFinite(value) || value <= 0) {
    settingsError.value = '初始资金必须大于 0'
    return
  }
  settingsBusy.value = true
  settingsError.value = ''
  try {
    const data = await api.put('/api/trading/settings', { initial_cash: value })
    if (data) account.value = data
    settingsDirty.value = false
    tradeNote.value = '初始资金已保存'
    void loadTrades()
  } catch (e: any) {
    settingsError.value = e?.message || '初始资金保存失败'
  } finally {
    settingsBusy.value = false
  }
}

function openTodayIntraday() {
  if (!profile.value?.code && !selected.value?.code) return
  // 行情条“分时”始终看当天（含当日早盘竞价）；历史日期通过点击日 K 柱子查看。
  void openIntradayDialog(todayIso())
}

// ---------------------------------------------------------------- 多股对比
const COMPARE_COLORS = ['#38bdf8', '#f59e0b', '#a855f7', '#22d3ee', '#f472b6', '#84cc16']
const compareOpen = ref(false)
const compareCodes = ref<string[]>([])
const compareWindow = ref(60)
const compareInput = ref('')
const compareData = ref<any>({ dates: [], series: [] })
const compareLoading = ref(false)
const compareError = ref('')
let compareSeq = 0

async function loadCompare() {
  const seq = ++compareSeq
  compareLoading.value = true
  compareError.value = ''
  try {
    const data = await api.get(
      `/api/stocks/compare${qs({
        codes: compareCodes.value.join(','),
        window: compareWindow.value,
        include_index: 'true'
      })}`
    )
    if (seq !== compareSeq) return
    compareData.value = data || { dates: [], series: [] }
  } catch (e: any) {
    if (seq !== compareSeq) return
    compareData.value = { dates: [], series: [] }
    compareError.value = e?.message || '对比数据加载失败'
  } finally {
    if (seq === compareSeq) compareLoading.value = false
  }
}

function toggleCompare() {
  compareOpen.value = !compareOpen.value
  if (!compareOpen.value) return
  if (!compareCodes.value.length) {
    const code = String(profile.value?.code || selected.value?.code || '')
    if (code) compareCodes.value = [code]
  }
  // 即使没有个股，也请求一次以展示上证指数基准。
  void loadCompare()
}

function addCompareCode() {
  const digits = compareInput.value.replace(/\D/g, '')
  if (!/^\d{6}$/.test(digits)) {
    compareError.value = '请输入 6 位股票代码'
    return
  }
  if (compareCodes.value.includes(digits)) {
    compareInput.value = ''
    return
  }
  if (compareCodes.value.length >= 5) {
    compareError.value = '最多对比 5 只股票'
    return
  }
  compareCodes.value = [...compareCodes.value, digits]
  compareInput.value = ''
  void loadCompare()
}

function removeCompareCode(code: string) {
  compareCodes.value = compareCodes.value.filter((item) => item !== code)
  void loadCompare()
}

function setCompareWindow(value: number) {
  if (compareWindow.value === value) return
  compareWindow.value = value
  void loadCompare()
}

const compareOption = computed(() => {
  const dates = compareData.value?.dates || []
  const series = compareData.value?.series || []
  return {
    backgroundColor: 'transparent',
    animation: false,
    tooltip: {
      trigger: 'axis',
      backgroundColor: 'rgba(10,17,32,0.95)',
      borderColor: 'rgba(148,163,184,0.3)',
      textStyle: { color: '#e6edf7', fontSize: 12 },
      formatter: (params: any[]) => {
        const arr = Array.isArray(params) ? params : [params]
        const day = dates[arr?.[0]?.dataIndex ?? 0] || '-'
        const lines = [`<b>${day}</b>`]
        arr.forEach((item: any) => {
          lines.push(`${item.marker || ''}${item.seriesName}: ${item.value == null ? '无数据' : Number(item.value).toFixed(2)}`)
        })
        return lines.join('<br/>')
      }
    },
    legend: { top: 0, type: 'scroll', textStyle: { color: '#93a4bd', fontSize: 11 } },
    grid: { left: 46, right: 18, top: 30, bottom: 22 },
    xAxis: {
      type: 'category',
      data: dates,
      axisLine: { lineStyle: { color: 'rgba(148,163,184,0.3)' } },
      axisLabel: { color: '#93a4bd', fontSize: 10, formatter: (v: string) => String(v).slice(5) }
    },
    yAxis: {
      type: 'value',
      name: '基准 100',
      scale: true,
      nameTextStyle: { color: '#93a4bd', fontSize: 10 },
      axisLabel: { color: '#93a4bd', fontSize: 10 },
      splitLine: { lineStyle: { color: 'rgba(148,163,184,0.10)' } }
    },
    series: series.map((item: any, index: number) => {
      const isIndex = item.key === 'index'
      const color = isIndex ? '#94a3b8' : COMPARE_COLORS[Math.max(0, index - 1) % COMPARE_COLORS.length]
      return {
        name: isIndex ? (item.name || '上证指数') : `${item.name || ''} ${item.code || ''}`.trim(),
        type: 'line',
        symbol: 'none',
        connectNulls: false,
        data: (item.points || []).map((point: any) => point.value),
        lineStyle: { color, width: isIndex ? 1.5 : 2, type: isIndex ? 'dashed' : 'solid' },
        itemStyle: { color }
      }
    })
  }
})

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
const fractals = computed<ChanFractal[]>(() => {
  const raw = chan.value?.fractals
  return Array.isArray(raw) ? raw : []
})
const strokes = computed<ChanStroke[]>(() => {
  const raw = chan.value?.strokes
  return Array.isArray(raw) ? raw : []
})
const segments = computed<ChanSegment[]>(() => {
  const raw = chan.value?.segments
  return Array.isArray(raw) ? raw : []
})
const zhongshu = computed<ChanZhongshu[]>(() => {
  const raw = chan.value?.zhongshu
  return Array.isArray(raw) ? raw : []
})
const signals = computed<ChanSignal[]>(() => {
  const raw = chan.value?.signals
  return Array.isArray(raw) ? raw : []
})
const divergences = computed<ChanDivergence[]>(() => {
  const raw = chan.value?.divergences
  return Array.isArray(raw) ? raw : []
})
const verdictSummary = computed<ChanSummary | null>(() => (chan.value?.summary as ChanSummary) || null)
const verdictConfidenceLabel = computed(() => {
  const level = verdictSummary.value?.confidence
  if (level === 'high') return '高'
  if (level === 'medium') return '中'
  if (level === 'low') return '低'
  return '-'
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

  const firstDate = dates[0] || ''
  const lastDate = dates[dates.length - 1] || ''
  const dateIndex = new Map<string, number>()
  dates.forEach((d, i) => dateIndex.set(d, i))
  // 默认展示最近 60 根 K 线，数据仍加载 2023 起全量，拖动底部滑块可回看更早行情。
  const defaultVisibleBars = 60
  const zoomStart = Math.max(0, dates.length - defaultVisibleBars)
  const zoomEnd = Math.max(0, dates.length - 1)
  const lowerBound = (value: string) => {
    let lo = 0
    let hi = dates.length
    while (lo < hi) {
      const mid = (lo + hi) >> 1
      if (dates[mid] < value) lo = mid + 1
      else hi = mid
    }
    return lo
  }
  const upperBound = (value: string) => {
    let lo = 0
    let hi = dates.length
    while (lo < hi) {
      const mid = (lo + hi) >> 1
      if (dates[mid] <= value) lo = mid + 1
      else hi = mid
    }
    return lo
  }
  // 缠论结构基于 2023 起算窗口，这里统一裁剪到当前可视日期，避免 3 个月视图错位。
  const spanOf = (startDate: string, endDate: string) => {
    if (!firstDate || !lastDate || !startDate || !endDate) return null
    if (endDate < firstDate || startDate > lastDate) return null
    const startPos = startDate <= firstDate ? 0 : lowerBound(startDate)
    if (startPos >= dates.length) return null
    const endPos = endDate >= lastDate ? dates.length - 1 : upperBound(endDate) - 1
    if (endPos < 0 || startPos > endPos) return null
    return { startPos, endPos }
  }
  const spanValues = (startDate: string, endDate: string, startPrice: any, endPrice: any) => {
    const span = spanOf(startDate, endDate)
    if (!span) return null
    const values: (number | null)[] = dates.map(() => null)
    // 跨越左边界时用可视首日收盘价作为起点；跨越右边界同理用可视末日收盘价。
    const startValue = startDate === dates[span.startPos] ? cleanNum(startPrice) : cleanNum(data[span.startPos]?.close)
    const endValue = endDate === dates[span.endPos] ? cleanNum(endPrice) : cleanNum(data[span.endPos]?.close)
    if (startValue == null || endValue == null) return null
    values[span.startPos] = startValue
    values[span.endPos] = endValue
    return values
  }

  const overlaySeries: any[] = []

  if (showChan.value && showStrokes.value) {
    strokes.value.forEach((stroke, i) => {
      const values = spanValues(
        String(stroke.start_date),
        String(stroke.end_date),
        stroke.start_price,
        stroke.end_price
      )
      if (!values) return
      overlaySeries.push({
        name: `chan-stroke-${i}`,
        type: 'line',
        data: values,
        connectNulls: true,
        symbol: 'none',
        z: 4,
        lineStyle: { color: '#60a5fa', width: 1.1, opacity: 0.9 }
      })
    })

    if (fractals.value.length) {
      const points = fractals.value
        .filter((item) => dateIndex.has(String(item.date)) && cleanNum(item.price) != null)
        .map((item) => ({
          value: [String(item.date), cleanNum(item.price)],
          date: String(item.date),
          price: cleanNum(item.price),
          typeLabel: item.type === 'top' ? '顶分型' : '底分型',
          symbol: item.type === 'top' ? 'triangle' : 'path://M0,0 L10,0 L5,9 Z',
          itemStyle: { color: item.type === 'top' ? '#fbbf24' : '#22d3ee' }
        }))
      if (points.length) {
        overlaySeries.push({
          name: '分型',
          type: 'scatter',
          data: points,
          symbol: 'triangle',
          symbolSize: points.length > 160 ? 5 : 6,
          z: 3,
          label: { show: false },
          tooltip: {
            trigger: 'item',
            formatter: (p: any) =>
              `<b>${p.data?.date || ''}</b><br/>${p.data?.typeLabel || ''}　价格 ${num(p.data?.price, 2)}`
          }
        })
      }
    }
  }

  if (showChan.value && showSegments.value) {
    segments.value.forEach((seg, i) => {
      const values = spanValues(
        String(seg.start_date),
        String(seg.end_date),
        seg.start_price,
        seg.end_price
      )
      if (!values) return
      const color = seg.direction === 'up' ? '#f87171' : '#34d399'
      overlaySeries.push({
        name: `chan-segment-${i}`,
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

  const markAreaData: any[] = []
  if (showChan.value && showZhongshu.value) {
    zhongshu.value.forEach((zone) => {
      const span = spanOf(String(zone.start_date), String(zone.end_date))
      if (!span) return
      const zd = cleanNum(zone.zd)
      const zg = cleanNum(zone.zg)
      if (zd == null || zg == null) return
      const name = `中枢${zone.index}`
      markAreaData.push([
        {
          name,
          coord: [dates[span.startPos], zd],
          itemStyle: {
            color: 'rgba(168,85,247,0.10)',
            borderColor: 'rgba(168,85,247,0.38)',
            borderWidth: 1
          },
          label: {
            show: true,
            position: 'insideTopLeft',
            formatter: name,
            color: '#d8b4fe',
            fontSize: 10,
            backgroundColor: 'rgba(10,17,32,0.55)',
            padding: [1, 3],
            borderRadius: 3
          }
        },
        { coord: [dates[span.endPos], zg] }
      ])
    })
  }

  if (showChan.value && showSignals.value) {
    if (signals.value.length) {
      const points = signals.value
        .filter((item) => dateIndex.has(String(item.date || '')) && cleanNum(item.price) != null)
        .map((item) => {
          const side = item.side === 'sell' ? 'sell' : 'buy'
          const color = signalColor(String(item.type || ''), side)
          return {
            name: String(item.label || ''),
            value: [String(item.date), cleanNum(item.price)],
            date: String(item.date),
            price: cleanNum(item.price),
            signalLabel: String(item.label || ''),
            sideLabel: side === 'buy' ? '买点' : '卖点',
            reason: String(item.reason || ''),
            symbol: side === 'buy' ? 'pin' : 'circle',
            symbolSize: side === 'buy' ? 30 : 9,
            itemStyle: {
              color,
              borderColor: side === 'buy' ? 'rgba(254,202,202,0.85)' : 'rgba(167,243,208,0.85)',
              borderWidth: side === 'buy' ? 0 : 1
            },
            label: { color }
          }
        })
      if (points.length) {
        overlaySeries.push({
          name: '买卖点',
          type: 'scatter',
          data: points,
          z: 8,
          symbol: 'pin',
          label: {
            show: true,
            position: 'top',
            formatter: (p: any) => String(p.data?.signalLabel || ''),
            fontSize: 9,
            color: '#e6edf7',
            backgroundColor: 'rgba(10,17,32,0.78)',
            padding: [1, 3],
            borderRadius: 3
          },
          labelLayout: { hideOverlap: true },
          tooltip: {
            trigger: 'item',
            formatter: (p: any) => {
              const item = p.data || {}
              return [
                `<b>${item.date || ''}</b>`,
                `${item.sideLabel || ''} · ${item.signalLabel || ''}`,
                `价格 ${num(item.price, 2)}`,
                String(item.reason || '')
              ].join('<br/>')
            }
          }
        })
      }
    }

    if (divergences.value.length) {
      const points = divergences.value
        .filter((item) => dateIndex.has(String(item.date || '')) && cleanNum(item.price) != null)
        .map((item) => {
          const isBuySide = item.type === 'bottom'
          const color = isBuySide ? '#f87171' : '#34d399'
          return {
            name: String(item.label || ''),
            value: [String(item.date), cleanNum(item.price)],
            date: String(item.date),
            price: cleanNum(item.price),
            divergenceLabel: String(item.label || (isBuySide ? '底背驰' : '顶背驰')),
            confirmedLabel: item.confirmed ? '已确认' : '待确认',
            itemStyle: { color, borderColor: color, borderWidth: 1 },
            label: { color }
          }
        })
      if (points.length) {
        overlaySeries.push({
          name: '背驰',
          type: 'scatter',
          data: points,
          symbol: 'diamond',
          symbolSize: 9,
          z: 7,
          label: {
            show: true,
            position: 'top',
            formatter: (p: any) => String(p.data?.divergenceLabel || ''),
            fontSize: 9,
            color: '#e6edf7',
            backgroundColor: 'rgba(10,17,32,0.78)',
            padding: [1, 3],
            borderRadius: 3
          },
          labelLayout: { hideOverlap: true },
          tooltip: {
            trigger: 'item',
            formatter: (p: any) =>
              `<b>${p.data?.date || ''}</b><br/>${p.data?.divergenceLabel || ''}（${p.data?.confirmedLabel || ''}）<br/>价格 ${num(p.data?.price, 2)}`
          }
        })
      }
    }
  }

  const latestMarkPoint: any[] = []
  let latestMarkPointTooltip: any = undefined
  const summary = verdictSummary.value
  if (summary?.date) {
    const idx = dateIndex.get(String(summary.date))
    const high = idx === undefined ? null : cleanNum(data[idx]?.high)
    if (idx !== undefined && high != null) {
      const color =
        summary.bias === 'opportunity' ? '#f97316' : summary.bias === 'risk' ? '#22c55e' : '#94a3b8'
      latestMarkPoint.push({
        name: summary.label,
        coord: [String(summary.date), high],
        symbol: 'pin',
        symbolSize: 42,
        symbolOffset: [0, 16],
        itemStyle: { color },
        label: {
          show: true,
          position: 'inside',
          formatter: String(summary.label || ''),
          color: '#f8fafc',
          fontSize: 10,
          fontWeight: 'bold'
        }
      })
      latestMarkPointTooltip = {
        trigger: 'item',
        backgroundColor: 'rgba(10,17,32,0.95)',
        borderColor: 'rgba(148,163,184,0.3)',
        textStyle: { color: '#e6edf7', fontSize: 12 },
        formatter: () =>
          `${summary.date} ${summary.label} · 置信度${verdictConfidenceLabel.value}<br/>${summary.trend_label}`
      }
    }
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
        max: (value: any) => {
          const min = Number(value?.min)
          const max = Number(value?.max)
          if (!Number.isFinite(min) || !Number.isFinite(max) || max <= min) return max
          return max + (max - min) * 0.08
        },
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
      {
        type: 'inside',
        xAxisIndex: [0, 1],
        startValue: zoomStart,
        endValue: zoomEnd
      },
      {
        type: 'slider',
        xAxisIndex: [0, 1],
        startValue: zoomStart,
        endValue: zoomEnd,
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
        },
        markPoint: latestMarkPoint.length
          ? { tooltip: latestMarkPointTooltip, clip: false, data: latestMarkPoint }
          : undefined,
        markArea: markAreaData.length ? { silent: true, data: markAreaData } : undefined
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
      ...overlaySeries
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

// ---------------------------------------------------------------- 主线分组
interface ThemeGroupStock {
  code: string
  name: string
  role?: string
  boards?: number
  is_zt?: boolean
  is_broken?: boolean
  boards_path?: { date: string; boards: number; is_zt: boolean }[]
  first_seal?: string
  seal_amount?: number | null
  float_market_cap?: number | null
  seal_ratio?: number | null
  money_score?: number | null
  sector_score?: number | null
  quadrant?: string
  lifecycle_state?: string
  proxy?: boolean
}

interface ThemeGroup {
  theme_name: string
  tier: string
  score?: number | null
  zt_count?: number
  max_board?: number
  zt_20cm?: number
  theme_days?: number | null
  cycle_start_date?: string
  stocks: ThemeGroupStock[]
}

const ACTIVE_TIERS = ['主线', '启动', 'mainline', 'launch']

const themeGroups = ref<ThemeGroup[]>([])
const themeGroupsDate = ref('')
const themeGroupsLoading = ref(false)
const themeGroupsError = ref('')
const includeWeak = ref(false)
const themeGroupsOpen = ref(true)
const isWideScreen = ref(true)
const collapsedGroups = ref<Record<string, boolean>>({})
let groupsSeq = 0
let wideMedia: MediaQueryList | undefined

const dataDate = computed(() =>
  String(coverageSummary.value?.end || status.value?.coverage?.market?.latest || '')
)

function isActiveTier(tier?: string) {
  return ACTIVE_TIERS.includes(String(tier || ''))
}

function tierClass(tier?: string) {
  const value = String(tier || '')
  if (value === '主线' || value === 'mainline') return 'tier-mainline'
  if (value === '轮动' || value === 'rotation') return 'tier-rotation'
  return 'tier-weak'
}

function roleLabel(role?: string) {
  const value = String(role || '')
  if (!value) return ''
  const known = ['情绪先锋', '前排', '中军', '跟风', '补涨']
  return known.find((item) => value.startsWith(item)) || value
}

function roleClass(role?: string) {
  const label = roleLabel(role)
  if (label === '情绪先锋') return 'role-pioneer'
  if (label === '前排') return 'role-front'
  if (label === '中军') return 'role-core'
  if (label === '跟风') return 'role-follow'
  if (label === '补涨') return 'role-catchup'
  return ''
}

function boardsPathLabel(stock: ThemeGroupStock) {
  const path = stock.boards_path || []
  if (!path.length) return '-'
  return path.map((item) => (item.is_zt && item.boards ? String(item.boards) : '-')).join('→')
}

async function loadThemeGroups() {
  const seq = ++groupsSeq
  themeGroupsLoading.value = true
  themeGroupsError.value = ''
  try {
    const data = await api.get(
      `/api/research/theme-groups${qs({
        date: dataDate.value,
        include_weak: includeWeak.value ? 'true' : undefined
      })}`
    )
    if (seq !== groupsSeq) return
    themeGroups.value = Array.isArray(data.groups) ? data.groups : []
    themeGroupsDate.value = String(data.date || '')
    const next: Record<string, boolean> = { ...collapsedGroups.value }
    themeGroups.value.forEach((group) => {
      if (!(group.theme_name in next)) next[group.theme_name] = !isActiveTier(group.tier)
    })
    collapsedGroups.value = next
  } catch (e: any) {
    if (seq !== groupsSeq) return
    themeGroups.value = []
    themeGroupsError.value = e?.message || '主线分组加载失败'
  } finally {
    if (seq === groupsSeq) themeGroupsLoading.value = false
  }
}

function toggleThemeGroup(group: ThemeGroup) {
  collapsedGroups.value = {
    ...collapsedGroups.value,
    [group.theme_name]: !collapsedGroups.value[group.theme_name]
  }
}

function selectGroupStock(stock: ThemeGroupStock) {
  if (!stock?.code) return
  selectStock({ code: stock.code, name: stock.name })
  if (!isWideScreen.value) themeGroupsOpen.value = false
}

function onWideScreenChange(event: MediaQueryListEvent) {
  isWideScreen.value = event.matches
  if (!event.matches) themeGroupsOpen.value = false
}

watch(includeWeak, () => loadThemeGroups())
watch(dataDate, (value) => {
  if (!value || value === themeGroupsDate.value) return
  loadThemeGroups()
})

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
  loadThemeGroups()
  loadMarket()
  loadPositions()
  // 交易时段每 20 秒刷新市场条；休市后首次加载完成即停止自动请求。
  marketTimer = window.setInterval(() => {
    if (marketTrading.value || !marketLoaded) loadMarket()
  }, 20_000)
  wideMedia = window.matchMedia('(min-width: 1200px)')
  isWideScreen.value = wideMedia.matches
  themeGroupsOpen.value = wideMedia.matches
  wideMedia.addEventListener('change', onWideScreenChange)
  document.addEventListener('click', onDocumentClick)
})

onBeforeUnmount(() => {
  if (searchTimer) window.clearTimeout(searchTimer)
  if (marketTimer) window.clearInterval(marketTimer)
  if (picksFilterTimer) window.clearTimeout(picksFilterTimer)
  stopPositionTimer()
  stopPicksTimer()
  document.removeEventListener('click', onDocumentClick)
  if (wideMedia) wideMedia.removeEventListener('change', onWideScreenChange)
  stopPolling()
})
</script>

<template>
  <div class="stock-terminal">
    <div class="theme-groups-backdrop" v-if="themeGroupsOpen" @click="themeGroupsOpen = false"></div>
    <aside class="theme-sidebar" v-if="themeGroupsOpen">
      <div class="theme-sidebar-head">
        <div class="panel-title">主线分组</div>
        <div class="theme-sidebar-head-tools">
          <span class="tiny muted" v-if="themeGroupsDate">{{ themeGroupsDate }}</span>
          <button class="btn btn-sm theme-sidebar-close" title="收起主线分组" @click="themeGroupsOpen = false">
            ‹
          </button>
        </div>
      </div>
      <div class="theme-sidebar-filter">
        <label class="theme-sidebar-check">
          <input type="checkbox" v-model="includeWeak" />
          显示弱题材
        </label>
        <span class="tiny muted" v-if="themeGroupsLoading">刷新中…</span>
        <span class="tiny muted" v-else>{{ themeGroups.length }} 个分组</span>
      </div>
      <div class="theme-sidebar-body">
        <div class="loading" v-if="themeGroupsLoading && !themeGroups.length">主线分组加载中…</div>
        <div class="error-box theme-sidebar-error" v-else-if="themeGroupsError">{{ themeGroupsError }}</div>
        <div class="empty" v-else-if="!themeGroups.length">今日无确认主线</div>
        <section class="theme-group" v-for="(group, groupIndex) in themeGroups" :key="`${group.theme_name}-${groupIndex}`">
          <button class="theme-group-head" @click="toggleThemeGroup(group)">
            <div class="theme-group-title">
              <span class="theme-group-name">{{ group.theme_name }}</span>
              <span class="theme-group-caret">{{ collapsedGroups[group.theme_name] ? '▸' : '▾' }}</span>
            </div>
            <div class="theme-group-metrics">
              <span class="badge" :class="tierClass(group.tier)">{{ group.tier || '弱题材' }}</span>
              <span>主线 <b class="theme-score">{{ num(group.score, 1) }}</b></span>
              <span>涨停 {{ num(group.zt_count) }}</span>
              <span>最高 {{ num(group.max_board) }}板</span>
              <span>20cm {{ num(group.zt_20cm) }}</span>
              <span>周期 {{ group.theme_days != null ? `${group.theme_days}天` : '-' }}</span>
            </div>
          </button>
          <div class="theme-group-stocks" v-if="!collapsedGroups[group.theme_name]">
            <button
              v-for="stock in group.stocks || []"
              :key="stock.code"
              class="theme-stock-row"
              :class="{ active: selected?.code === stock.code }"
              :title="`${stock.code} ${stock.name}`"
              @click="selectGroupStock(stock)"
            >
              <div class="theme-stock-main">
                <span class="theme-stock-code mono">{{ stock.code }}</span>
                <span class="theme-stock-name">{{ stock.name }}</span>
                <span class="badge stock-role" :class="roleClass(stock.role)" v-if="stock.role">
                  {{ roleLabel(stock.role) }}
                </span>
                <span class="stock-boards" v-if="stock.boards">{{ num(stock.boards) }}板</span>
                <span class="badge danger" v-if="stock.is_zt">涨停</span>
                <span class="badge warn" v-if="stock.is_broken">断板</span>
                <span class="badge muted" v-if="stock.proxy" title="历史首封/原因由规则推断">代理数据</span>
              </div>
              <div class="theme-stock-meta">
                <span>资金 {{ num(stock.money_score, 1) }}</span>
                <span>板块 {{ num(stock.sector_score, 1) }}</span>
                <span v-if="stock.first_seal">首封 {{ stock.first_seal }}</span>
                <span v-if="stock.seal_amount">封单 {{ money(stock.seal_amount) }}</span>
                <span v-if="stock.float_market_cap">流通 {{ money(stock.float_market_cap) }}</span>
                <span>近3日 {{ boardsPathLabel(stock) }}</span>
                <span class="theme-stock-quadrant" v-if="stock.quadrant">{{ stock.quadrant }}</span>
              </div>
            </button>
            <div class="theme-stock-empty" v-if="!(group.stocks || []).length">暂无角色股</div>
          </div>
        </section>
      </div>
    </aside>

    <div class="terminal-main">
    <div class="market-strip">
      <div class="market-index" v-for="idx in marketIndices" :key="idx.code">
        <span class="market-index-name">{{ idx.name || idx.code }}</span>
        <span class="market-index-close">{{ num(idx.close, 2) }}</span>
        <span class="market-index-pct" :class="trendClass(idx.pct_chg)">{{ pctNum(idx.pct_chg) }}</span>
      </div>
      <div class="market-index market-empty" v-if="!marketIndices.length">
        <span class="market-index-name">指数</span>
        <span class="muted tiny">{{ marketCycleError ? '暂无数据' : '加载中…' }}</span>
      </div>
      <div class="market-stat">
        <span class="k">涨停 / 跌停 / 炸板</span>
        <span class="v" v-if="intradayMarket.zt_count != null || marketMetrics.zt_count != null">
          <b class="up">{{ num(intradayMarket.zt_count ?? marketMetrics.zt_count) }}</b> /
          <b class="down">{{ num(intradayMarket.dt_count ?? marketMetrics.dt_count) }}</b> /
          {{ num(intradayMarket.broken_count ?? marketMetrics.broken_count) }}
        </span>
        <span class="v muted" v-else>暂无数据</span>
      </div>
      <div class="market-stat">
        <span class="k">成交额</span>
        <span class="v">{{ marketCycleError && marketIntradayError ? '暂无数据' : money(intradayMarket.total_amount ?? marketMetrics.total_amount) }}</span>
      </div>
      <div class="market-stat">
        <span class="k">市场状态</span>
        <span class="v" :class="marketTrading ? 'up' : 'muted'">{{ marketStatus || (marketIntradayError ? '暂无数据' : '休市') }}</span>
      </div>
      <div class="market-stat">
        <span class="k">数据时间</span>
        <span class="v">{{ marketTime || (marketCycleError && marketIntradayError ? '暂无数据' : '-') }}</span>
      </div>
    </div>
    <div class="terminal-bar">
      <div class="terminal-quicknav">
        <RouterLink to="/cockpit" class="btn btn-sm terminal-back">驾驶舱</RouterLink>
        <RouterLink to="/backtest" class="btn btn-sm">回测</RouterLink>
        <RouterLink to="/learn" class="btn btn-sm">学习</RouterLink>
      </div>
      <button
        class="btn btn-sm terminal-groups-toggle"
        :class="{ active: themeGroupsOpen }"
        :title="themeGroupsOpen ? '收起主线分组' : '展开主线分组'"
        @click="themeGroupsOpen = !themeGroupsOpen"
      >
        主线分组
      </button>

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
        <button
          v-if="currentPosition"
          class="terminal-holding"
          title="打开持仓面板"
          @click="openPositionPanel"
        >
          持仓 {{ num(currentPosition.shares) }} 股 ·
          <b :class="trendClass(currentPosition.pnl_pct)">浮盈 {{ pct(currentPosition.pnl_pct) }}</b>
        </button>
      </div>

      <div class="terminal-actions">
        <div class="tabs">
          <button
            v-for="opt in CHART_MODE_OPTIONS"
            :key="opt.key"
            class="tab"
            :class="{ active: chartMode === opt.key }"
            @click="setChartMode(opt.key)"
          >
            {{ opt.label }}
          </button>
        </div>
        <div class="tabs" v-if="chartMode === 'daily'">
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
        <button class="tab" :class="{ active: showChan }" v-if="chartMode === 'daily'" @click="showChan = !showChan">缠论</button>
        <div class="chan-subtabs" v-if="showChan && chartMode === 'daily'">
          <button class="chan-subtab" :class="{ active: showStrokes }" @click="showStrokes = !showStrokes">
            笔
          </button>
          <button class="chan-subtab" :class="{ active: showSegments }" @click="showSegments = !showSegments">
            段
          </button>
          <button class="chan-subtab" :class="{ active: showZhongshu }" @click="showZhongshu = !showZhongshu">
            中枢
          </button>
          <button class="chan-subtab" :class="{ active: showSignals }" @click="showSignals = !showSignals">
            信号
          </button>
        </div>
        <button class="btn btn-sm btn-primary" :disabled="!profile" @click="buyCurrent">买入</button>
        <button
          class="btn btn-sm btn-danger"
          :disabled="!currentPosition || !canSell"
          @click="sellCurrent"
        >
          卖出
        </button>
        <button class="btn btn-sm" :class="{ active: positionOpen }" @click="togglePosition">持仓</button>
        <button class="btn btn-sm" :disabled="!profile" @click="openTodayIntraday">分时</button>
        <button class="btn btn-sm btn-primary picks-toggle" :class="{ active: picksOpen }" @click="togglePicks">
          一键选强势
        </button>
        <button class="btn btn-sm terminal-compare-toggle" :class="{ active: compareOpen }" @click="toggleCompare">
          对比
        </button>
        <button class="btn btn-sm" @click="drawerOpen = true">数据状态</button>
      </div>
    </div>

    <div class="terminal-verdict" v-if="selected && !detailError">
      <div class="verdict-main" v-if="verdictSummary">
        <span class="verdict-title">当日研判</span>
        <span class="verdict-date">{{ verdictSummary.date }}</span>
        <span class="verdict-badge" :class="verdictSummary.bias">{{ verdictSummary.label }}</span>
        <span class="verdict-confidence">置信度 {{ verdictConfidenceLabel }}</span>
        <span class="verdict-text">{{ verdictSummary.trend_label }}</span>
        <span class="verdict-meta verdict-zhongshu">{{ verdictSummary.zhongshu_label }}</span>
        <span class="verdict-meta verdict-divergence">{{ verdictSummary.divergence_label }}</span>
        <span class="verdict-score" v-if="verdictSummary.score">评分 {{ verdictSummary.score }}</span>
      </div>
      <div class="verdict-main" v-else>
        <span class="verdict-title">当日研判</span>
        <span class="verdict-date" v-if="bars.end">{{ bars.end }}</span>
        <span class="verdict-badge neutral">待研判</span>
        <span class="verdict-text" v-if="chanLoading">缠论计算中…</span>
        <span class="verdict-text" v-else-if="detailLoading || barsLoading">行情加载中…</span>
        <span class="verdict-text down" v-else-if="chanError">{{ chanError }}</span>
        <span class="verdict-text muted" v-else>样本不足，暂无法形成缠论研判</span>
      </div>
      <div class="verdict-reasons" v-if="verdictSummary">
        <span class="verdict-reason" v-for="(reason, i) in verdictSummary.reasons" :key="i">{{ reason }}</span>
      </div>
      <div class="verdict-disclaimer" v-if="verdictSummary?.disclaimer">{{ verdictSummary.disclaimer }}</div>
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
      <template v-else-if="chartMode === 'daily'">
        <div class="terminal-chart-state" v-if="barsError">
          <div class="error-box" style="margin: 0">{{ barsError }}</div>
        </div>
        <div class="terminal-chart-state" v-else-if="!rows.length && barsLoading">
          <div class="loading">K 线加载中…</div>
        </div>
        <div class="terminal-chart-state" v-else-if="!rows.length">
          <div class="empty">该区间暂无行情数据。</div>
        </div>
        <template v-else>
          <EChart
            :option="chartOption"
            height="100%"
            :reset-key="`${profile?.code || selected?.code || ''}|${rows.length}`"
            @chart-click="onChartClick"
          />
          <div class="terminal-chart-loading" v-if="barsLoading">更新 K 线…</div>
        </template>
      </template>
      <template v-else-if="chartMode === 'timeshare'">
        <template v-if="timeshareFallback">
          <div class="terminal-chart-state" v-if="intradayBarsLoading">
            <div class="loading">盘中 K 加载中…</div>
          </div>
          <div class="terminal-chart-state" v-else-if="!intradayBars.length">
            <div class="empty">数据源不可用，已回退盘中3分钟快照；{{ intradayBarsError || timeshareReason }}</div>
          </div>
          <template v-else>
            <EChart
              :option="intradayBarOption"
              height="100%"
              :reset-key="`fallback|${profile?.code || selected?.code || ''}|${intradayBars.length}`"
            />
            <div class="terminal-chart-loading">数据源不可用，已回退盘中3分钟快照</div>
          </template>
        </template>
        <div class="terminal-chart-state" v-else-if="!timeshareHasData && !timeshareLoading">
          <div class="empty">{{ timeshareReason }}</div>
        </div>
        <template v-else-if="timeshareHasData">
          <EChart
            :option="timeshareOption"
            height="100%"
            :reset-key="`timeshare|${profile?.code || selected?.code || ''}|${timeshareData?.date || ''}`"
          />
          <div class="terminal-chart-loading" v-if="timeshareLoading">更新分时…</div>
        </template>
        <div class="terminal-chart-state" v-else>
          <div class="loading">分时加载中…</div>
        </div>
      </template>
      <template v-else>
        <div class="terminal-chart-state" v-if="minutesLoading">
          <div class="loading">分钟 K 加载中…</div>
        </div>
        <div class="terminal-chart-state" v-else-if="minutesError">
          <div class="error-box" style="margin: 0">{{ minutesError }}</div>
        </div>
        <div class="terminal-chart-state" v-else-if="!minuteRows.length">
          <div class="empty">{{ minutesData?.reason || '暂无分钟数据' }}</div>
        </div>
        <EChart
          v-else
          :option="minuteOption"
          height="100%"
          :reset-key="`minutes|${profile?.code || selected?.code || ''}|${chartMode}|${minuteRows.length}`"
        />
      </template>
    </div>

    <div class="terminal-compare" v-if="compareOpen">
      <div class="compare-controls">
        <span class="compare-title">多股对比</span>
        <input
          class="input compare-input"
          v-model="compareInput"
          placeholder="输入 6 位代码"
          @keydown.enter.prevent="addCompareCode"
        />
        <button class="btn btn-sm" @click="addCompareCode">添加</button>
        <span class="compare-chip" v-for="code in compareCodes" :key="code">
          {{ code }}
          <button class="compare-chip-x" title="移除" @click="removeCompareCode(code)">×</button>
        </span>
        <div class="tabs compare-window">
          <button
            v-for="w in [20, 60, 120]"
            :key="w"
            class="tab"
            :class="{ active: compareWindow === w }"
            @click="setCompareWindow(w)"
          >{{ w }}日</button>
        </div>
        <button class="btn btn-sm" @click="loadCompare" :disabled="compareLoading">
          {{ compareLoading ? '刷新中…' : '刷新' }}
        </button>
        <span class="tiny down" v-if="compareError">{{ compareError }}</span>
      </div>
      <div class="empty compare-empty" v-if="!compareData?.dates?.length">
        {{ compareLoading ? '对比加载中…' : '暂无可对比数据（输入代码后自动叠加上证指数）' }}
      </div>
      <EChart v-else :option="compareOption" class="compare-chart" />
    </div>

    <div class="terminal-status">
      <span v-if="!selected" class="muted">未选择股票</span>
      <template v-else-if="profile">
        <template v-if="chartMode === 'daily'">
          <span>区间 {{ bars.start || '-' }} ~ {{ bars.end || '-' }}</span>
          <span class="muted">默认展示近 60 根，拖动底部滑块查看更早</span>
          <span>复权口径 {{ barsAdjustLabel }}</span>
          <span>K线 {{ rows.length }} 根（2023 起 {{ num(chan.bar_count) || rows.length }} 根）</span>
          <span v-if="chanLoading">缠论计算中…</span>
          <template v-else-if="showChan">
            <span>
              2023 起：笔 {{ strokes.length }} / 段 {{ segments.length }} / 中枢
              {{ zhongshu.length }} / 信号 {{ signals.length }}
            </span>
            <span v-if="!segments.length && !chanError && rows.length" class="muted">
              当前区间未识别到有效波段
            </span>
          </template>
          <span v-if="chanError" class="down">{{ chanError }}</span>
          <span v-if="bars.factor_missing" class="down">缺因子 {{ num(bars.factor_missing) }} 天</span>
          <span v-if="adjustWarning" style="color: #fde68a">{{ adjustWarning }}</span>
        </template>
        <template v-else-if="chartMode === 'timeshare'">
          <span>分时 {{ timeshareData?.date || '-' }}</span>
          <span>
            数据源 {{ timeshareFallback ? '盘中3分钟回退' : '真实1分钟' }}
          </span>
          <span v-if="timeshareFallback">3 分钟 K {{ intradayBars.length }} 根 · {{ intradayBarsDate || '-' }}</span>
          <span v-else>1 分钟 K {{ (timeshareData?.bars || []).length }} 根</span>
          <span v-if="timeshareLoading">分时加载中…</span>
          <span v-if="timeshareFallback" style="color: #fde68a">数据源不可用，已回退盘中3分钟快照</span>
          <span v-if="timeshareData?.reason" class="muted">{{ timeshareData.reason }}</span>
          <span v-if="timeshareError" class="down">{{ timeshareError }}</span>
          <span v-if="intradayBarsError" class="down">{{ intradayBarsError }}</span>
        </template>
        <template v-else>
          <span>分钟 {{ minutesData?.date || '-' }} · {{ minutePeriod }} 分钟</span>
          <span>数据源 {{ minutesData?.source === 'akshare' ? '真实分钟' : '缓存' }}</span>
          <span>K线 {{ minuteRows.length }} 根</span>
          <span v-if="minutesLoading">分钟 K 加载中…</span>
          <span v-if="minutesData?.reason" class="muted">{{ minutesData.reason }}</span>
          <span v-if="minutesError" class="down">{{ minutesError }}</span>
        </template>
      </template>
      <span v-else class="muted">加载中…</span>
    </div>

    <div class="intraday-dialog-backdrop" v-if="intradayDialog.open" @click="closeIntradayDialog"></div>
    <div class="intraday-dialog" v-if="intradayDialog.open" role="dialog" aria-modal="true">
      <div class="intraday-dialog-head">
        <div class="intraday-dialog-title">
          <span class="mono">{{ intradayDialog.code }}</span>
          <span class="strong">{{ intradayDialog.name }}</span>
          <span class="badge info">{{ intradayDialog.date }}</span>
        </div>
        <div class="intraday-dialog-meta">
          <span>昨收 {{ num(intradayDialog.data?.preclose, 2) }}</span>
          <span>最新 {{ num(dialogSummary.last, 2) }}</span>
          <span :class="trendClass(dialogSummary.pct)">{{ pctNum(dialogSummary.pct, 2) }}</span>
          <span>高 {{ num(dialogSummary.high, 2) }} / 低 {{ num(dialogSummary.low, 2) }}</span>
          <span>成交额 {{ money(dialogSummary.amount) }}</span>
        </div>
        <div class="intraday-dialog-actions">
          <button
            class="btn btn-sm"
            v-if="dialogCanRefresh"
            :disabled="intradayDialog.loading"
            @click="loadIntradayDialog"
          >
            {{ intradayDialog.loading ? '刷新中…' : '刷新' }}
          </button>
          <button class="btn btn-sm" @click="closeIntradayDialog">关闭</button>
        </div>
      </div>
      <div class="intraday-dialog-body">
        <div class="error-box" v-if="intradayDialog.error">{{ intradayDialog.error }}</div>
        <div class="intraday-dialog-warning" v-for="(reason, i) in dialogWarnings" :key="i">{{ reason }}</div>
        <div class="empty" v-if="intradayDialog.loading">分时加载中…</div>
        <div class="empty" v-else-if="!dialogHasData">暂无分时数据</div>
        <EChart v-else :option="dialogOption" class="intraday-dialog-chart" />
      </div>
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

    <div class="side-backdrop" v-if="positionOpen" @click="positionOpen = false"></div>
    <aside class="terminal-side position-sidebar" v-if="positionOpen">
      <div class="terminal-side-head">
        <div class="panel-title">持仓</div>
        <div class="terminal-side-tools">
          <span class="tiny muted" v-if="account.trade_date">{{ account.trade_date }}</span>
          <button class="btn btn-sm" :disabled="positionLoading" @click="loadPositions">
            {{ positionLoading ? '刷新中…' : '刷新' }}
          </button>
          <button class="btn btn-sm terminal-side-close" title="收起持仓" @click="positionOpen = false">×</button>
        </div>
      </div>

      <div class="position-summary">
        <div class="position-stat">
          <span class="k">总资产</span>
          <span class="v">{{ num(account.total_equity, 2) }}</span>
        </div>
        <div class="position-stat">
          <span class="k">可用现金</span>
          <span class="v">{{ num(account.cash, 2) }}</span>
        </div>
        <div class="position-stat">
          <span class="k">持仓市值</span>
          <span class="v">{{ num(account.market_value, 2) }}</span>
        </div>
        <div class="position-stat">
          <span class="k">浮动盈亏</span>
          <span class="v" :class="trendClass(account.float_pnl)">{{ signed(account.float_pnl) }}</span>
        </div>
        <div class="position-stat">
          <span class="k">已实现盈亏</span>
          <span class="v" :class="trendClass(account.realized_pnl)">{{ signed(account.realized_pnl) }}</span>
        </div>
        <div class="position-stat">
          <span class="k">今日盈亏</span>
          <span class="v" :class="trendClass(account.today_pnl)">{{ signed(account.today_pnl) }}</span>
        </div>
      </div>
      <div class="position-ratio">总仓位 {{ pct(account.gross_exposure) }}</div>
      <div class="position-warnings" v-if="(account.warnings || []).length">
        <span class="tiny" v-for="(warning, i) in account.warnings" :key="i">{{ warning }}</span>
      </div>

      <div class="position-body">
        <div class="error-box" v-if="positionError">{{ positionError }}</div>
        <div class="loading" v-if="positionLoading && !positionRows.length">持仓加载中…</div>
        <div class="empty position-empty" v-else-if="!positionRows.length && !positionError">
          暂无持仓，可在行情条或今日强势中买入
        </div>
        <div
          class="position-row"
          v-for="pos in positionRows"
          :key="pos.code"
          @click="selectStock({ code: pos.code, name: pos.name })"
        >
          <div class="position-row-head">
            <span class="position-name">{{ pos.name }}</span>
            <span class="mono tiny muted">{{ pos.code }}</span>
            <span class="tiny muted position-weight">占 {{ pct(pos.weight) }}</span>
            <button
              class="btn btn-sm btn-danger position-sell-btn"
              @click.stop="openTrade(pos.code, pos.name, 'sell', pos.last_price)"
            >
              卖出
            </button>
          </div>
          <div class="position-row-line">
            <span>股数 {{ num(pos.shares) }} / 可用 {{ num(pos.available_shares) }}</span>
            <span>成本 {{ num(pos.avg_cost, 2) }}</span>
            <span>现价 {{ num(pos.last_price, 2) }}</span>
          </div>
          <div class="position-row-line">
            <span>市值 {{ money(pos.market_value) }}</span>
            <span :class="trendClass(pos.pnl)">浮盈亏 {{ signed(pos.pnl) }}（{{ pct(pos.pnl_pct) }}）</span>
            <span :class="trendClass(pos.today_pnl)">今 {{ signed(pos.today_pnl) }}</span>
          </div>
        </div>

        <div class="position-trades-head">
          <span>最近成交</span>
          <span class="tiny muted" v-if="tradesLoading">刷新中…</span>
        </div>
        <div class="error-box" v-if="tradesError">{{ tradesError }}</div>
        <div class="empty position-trade-empty" v-if="!tradeRows.length && !tradesError">暂无成交记录</div>
        <div class="trade-row" v-for="trade in tradeRows.slice(0, 10)" :key="trade.trade_id">
          <span class="trade-time">
            {{ String(trade.ts || '').slice(11, 16) || String(trade.trade_date || '').slice(5) }}
          </span>
          <span class="mono trade-code">{{ trade.code }}</span>
          <span class="trade-side" :class="trade.side === 'buy' ? 'up' : 'down'">
            {{ trade.side === 'buy' ? '买' : '卖' }}
          </span>
          <span>{{ num(trade.shares) }}</span>
          <span>{{ num(trade.price, 2) }}</span>
          <span class="tiny muted">{{ num(trade.fee, 2) }}</span>
          <button class="trade-del" title="撤销这笔成交" @click.stop="deleteTradeRow(trade)">撤</button>
        </div>
      </div>

      <div class="position-foot">
        <div class="position-foot-line">
          <span class="tiny muted">初始资金</span>
          <input
            class="input position-cash-input"
            type="number"
            min="0"
            step="1000"
            v-model="settingsCash"
            @input="settingsDirty = true"
          />
          <button class="btn btn-sm" :disabled="settingsBusy" @click="saveSettings">
            {{ settingsBusy ? '保存中…' : '保存' }}
          </button>
        </div>
        <button
          class="btn btn-sm position-import"
          v-if="!tradeRows.length"
          :disabled="importBusy"
          @click="importSnapshot"
        >
          {{ importBusy ? '导入中…' : '从最近持仓快照导入底仓' }}
        </button>
        <div class="error-box position-foot-error" v-if="settingsError">{{ settingsError }}</div>
        <div class="position-note" v-if="tradeNote">{{ tradeNote }}</div>
      </div>
    </aside>

    <div class="side-backdrop" v-if="picksOpen" @click="picksOpen = false"></div>
    <aside class="terminal-side picks-sidebar" v-if="picksOpen">
      <div class="terminal-side-head">
        <div class="panel-title">今日强势</div>
        <div class="terminal-side-tools">
          <span class="tiny muted">{{ picksModeLabel }}</span>
          <button class="btn btn-sm" :disabled="picksLoading" @click="loadPicks">
            {{ picksLoading ? '刷新中…' : '刷新' }}
          </button>
          <button class="btn btn-sm terminal-side-close" title="关闭今日强势" @click="picksOpen = false">×</button>
        </div>
      </div>

      <div class="picks-filters">
        <label class="picks-filter">
          涨幅≥
          <input class="input" type="number" min="0" step="0.5" v-model.number="picksMinPct" />
          %
        </label>
        <label class="picks-filter">
          成交额≥
          <input class="input" type="number" min="0" step="0.5" v-model.number="picksMinAmountYi" />
          亿
        </label>
        <label class="picks-check">
          <input type="checkbox" v-model="picksMainlineOnly" />
          只看主线
        </label>
      </div>

      <div class="picks-body">
        <div class="error-box" v-if="picksError">{{ picksError }}</div>
        <div class="loading" v-if="picksLoading && !picksItems.length">强势股加载中…</div>
        <div class="empty picks-empty" v-else-if="!picksItems.length && !picksError">
          {{ picksData.reason || '暂无符合条件的强势股' }}
        </div>
        <div class="pick-card" v-for="item in picksItems" :key="item.code" @click="viewPick(item)">
          <div class="pick-head">
            <span class="pick-name">{{ item.name }}</span>
            <span class="mono tiny muted">{{ item.code }}</span>
            <span class="pick-pct" :class="trendClass(item.pct_chg)">{{ pctNum(item.pct_chg) }}</span>
            <span class="pick-price tiny muted">{{ num(item.price, 2) }}</span>
          </div>
          <div class="pick-tags">
            <span class="stock-boards" v-if="item.boards">{{ num(item.boards) }}板</span>
            <span class="badge danger" v-if="item.is_zt">涨停</span>
            <span class="badge warn" v-if="item.is_broken">断板</span>
            <span class="badge" :class="tierClass(item.theme_tier)" v-if="item.theme_tier">
              {{ item.theme_tier }}
            </span>
            <span class="badge stock-role" :class="roleClass(item.role)" v-if="item.role">
              {{ roleLabel(item.role) }}
            </span>
          </div>
          <div class="tiny pick-theme" v-if="item.theme">题材 {{ item.theme }}</div>
          <div class="pick-meta tiny muted">
            <span>成交额 {{ money(item.amount) }}</span>
            <span>评分 {{ num(item.score, 1) }}</span>
          </div>
          <div class="pick-reasons" v-if="(item.reasons || []).length">
            <span class="verdict-reason" v-for="(reason, i) in item.reasons" :key="i">{{ reason }}</span>
          </div>
          <div class="pick-actions">
            <button class="btn btn-sm" @click.stop="viewPick(item)">查看</button>
            <button class="btn btn-sm btn-primary" @click.stop="buyPick(item)">买入</button>
          </div>
        </div>
      </div>
    </aside>

    <div class="trade-dialog-backdrop" v-if="tradeDialog.open" @click="closeTrade"></div>
    <div class="trade-dialog" v-if="tradeDialog.open" role="dialog" aria-modal="true">
      <div class="trade-dialog-head">
        <div class="trade-dialog-title">
          <span class="trade-side-label" :class="tradeDialog.side === 'buy' ? 'up' : 'down'">
            {{ tradeDialog.side === 'buy' ? '买入' : '卖出' }}
          </span>
          <span class="mono tiny muted">{{ tradeDialog.code }}</span>
          <span class="strong">{{ tradeDialog.name }}</span>
        </div>
        <button class="btn btn-sm" :disabled="tradeDialog.busy" @click="closeTrade">关闭</button>
      </div>
      <div class="trade-dialog-body">
        <div class="trade-fields">
          <div class="field">
            <label>价格</label>
            <input class="input" type="number" step="0.01" min="0.01" v-model.number="tradeDialog.price" />
          </div>
          <div class="field">
            <label>股数</label>
            <input
              class="input"
              type="number"
              min="1"
              :step="tradeDialog.side === 'buy' ? 100 : 1"
              v-model="tradeDialog.shares"
            />
          </div>
        </div>
        <div class="trade-quick">
          <button class="btn btn-sm" @click="setTradeFraction(0.25)">1/4</button>
          <button class="btn btn-sm" @click="setTradeFraction(1 / 3)">1/3</button>
          <button class="btn btn-sm" @click="setTradeFraction(0.5)">1/2</button>
          <button class="btn btn-sm" @click="setTradeFraction(1)">全部</button>
        </div>
        <div class="trade-info">
          <span>可用现金 <b>{{ num(account.cash, 2) }}</b></span>
          <span>可卖股数 <b>{{ num(tradeAvailableShares) }}</b></span>
        </div>
        <div class="trade-info">
          <span>预估金额 <b>{{ num(tradeAmount, 2) }}</b></span>
          <span>预估费用 <b>{{ num(tradeFeeBreakdown.total, 2) }}</b></span>
        </div>
        <div class="trade-info">
          <span>
            佣金 {{ num(tradeFeeBreakdown.commission, 2) }} · 过户
            {{ num(tradeFeeBreakdown.transfer, 2) }} · 印花 {{ num(tradeFeeBreakdown.stamp, 2) }}
          </span>
        </div>
        <div class="trade-info">
          <span>成交后现金 <b>{{ num(tradeCashAfter, 2) }}</b></span>
        </div>
        <div class="trade-hint tiny muted">买入股数需为 100 的整数倍；卖出不超过可用股数。</div>
        <div class="trade-error" v-if="tradeDialog.error">{{ tradeDialog.error }}</div>
        <div class="trade-actions">
          <button class="btn" :disabled="tradeDialog.busy" @click="closeTrade">取消</button>
          <button class="btn btn-primary" :disabled="tradeDialog.busy" @click="submitTrade">
            {{ tradeDialog.busy ? '提交中…' : tradeDialog.side === 'buy' ? '确认买入' : '确认卖出' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.stock-terminal {
  flex-direction: row;
}

.terminal-main {
  flex: 1 1 0;
  min-width: 0;
  min-height: 0;
  height: 100%;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

/* 全屏终端内的页面快捷入口（全局侧边栏在全屏模式隐藏） */
.terminal-quicknav {
  flex: none;
  display: flex;
  align-items: center;
  gap: 6px;
}

/* 市场条 */
.market-strip {
  flex: 0 0 auto;
  display: flex;
  align-items: stretch;
  gap: 6px;
  flex-wrap: wrap;
  padding: 6px 12px;
  border-bottom: 1px solid var(--border);
  background: rgba(8, 15, 28, 0.72);
  font-size: 11px;
}
.market-index {
  display: inline-flex;
  align-items: baseline;
  gap: 6px;
  padding: 3px 9px;
  border: 1px solid var(--border);
  border-radius: 7px;
  background: rgba(15, 23, 42, 0.6);
  white-space: nowrap;
}
.market-index-name { color: var(--muted); font-size: 10px; }
.market-index-close { font-weight: 700; font-variant-numeric: tabular-nums; }
.market-index-pct { font-weight: 700; font-variant-numeric: tabular-nums; }
.market-empty { color: var(--muted); }
.market-stat {
  display: inline-flex;
  align-items: baseline;
  gap: 6px;
  padding: 3px 8px;
  white-space: nowrap;
}
.market-stat .k { color: var(--muted); font-size: 10px; }
.market-stat .v { font-weight: 700; font-variant-numeric: tabular-nums; }

/* 多股对比 */
.terminal-compare-toggle.active {
  color: #bae6fd;
  border-color: rgba(56, 189, 248, 0.5);
  background: rgba(56, 189, 248, 0.12);
}
.terminal-compare {
  flex: 0 0 260px;
  display: flex;
  flex-direction: column;
  min-height: 0;
  border-top: 1px solid var(--border);
  background: rgba(8, 15, 28, 0.72);
}
.compare-controls {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 6px 12px;
  border-bottom: 1px solid rgba(148, 163, 184, 0.14);
}
.compare-title { color: #c4b5fd; font-size: 11px; font-weight: 800; letter-spacing: 0.5px; }
.compare-input { width: 120px; padding: 5px 9px; font-size: 12px; }
.compare-window .tab { padding: 4px 8px; font-size: 11px; }
.compare-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 7px;
  border-radius: 6px;
  border: 1px solid rgba(56, 189, 248, 0.28);
  background: rgba(56, 189, 248, 0.10);
  color: #bae6fd;
  font-size: 11px;
  font-variant-numeric: tabular-nums;
}
.compare-chip-x {
  border: 0;
  background: transparent;
  color: #93a4bd;
  cursor: pointer;
  font-size: 12px;
  line-height: 1;
  padding: 0 2px;
  font-family: inherit;
}
.compare-chip-x:hover { color: #fecaca; }
.compare-empty { padding: 18px 12px; }
.compare-chart { flex: 1 1 0; min-height: 0; height: auto; width: 100%; }

/* 分时弹窗 */
.intraday-dialog-backdrop {
  position: fixed;
  inset: 0;
  z-index: 150;
  background: rgba(2, 8, 23, 0.68);
}
.intraday-dialog {
  position: fixed;
  z-index: 151;
  left: 50%;
  top: 50%;
  transform: translate(-50%, -50%);
  width: min(1080px, 96vw);
  max-height: 90vh;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  border: 1px solid rgba(148, 163, 184, 0.28);
  border-radius: 12px;
  background: #0c1526;
  box-shadow: 0 24px 64px rgba(2, 8, 23, 0.72);
}
.intraday-dialog-head {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  padding: 10px 14px;
  border-bottom: 1px solid var(--border);
  background: rgba(15, 23, 42, 0.9);
}
.intraday-dialog-title { display: flex; align-items: center; gap: 8px; }
.intraday-dialog-meta { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; color: var(--muted); font-size: 11px; }
.intraday-dialog-actions { margin-left: auto; display: flex; align-items: center; gap: 8px; }
.intraday-dialog-body {
  flex: 1 1 0;
  min-height: 260px;
  padding: 12px 14px 16px;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
.intraday-dialog-warning {
  margin-bottom: 6px;
  padding: 4px 9px;
  border-radius: 6px;
  border: 1px solid rgba(245, 158, 11, 0.4);
  background: rgba(245, 158, 11, 0.10);
  color: #fde68a;
  font-size: 11px;
}
.intraday-dialog-chart { flex: 1 1 0; min-height: 240px; height: auto; width: 100%; }

.terminal-groups-toggle.active {
  color: #bae6fd;
  border-color: rgba(56, 189, 248, 0.5);
  background: rgba(56, 189, 248, 0.12);
}

.theme-groups-backdrop {
  display: none;
}

.theme-sidebar {
  flex: 0 0 288px;
  width: 288px;
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
  position: relative;
  z-index: 20;
  border-right: 1px solid var(--border);
  background: linear-gradient(180deg, rgba(15, 23, 42, 0.96), rgba(10, 17, 32, 0.96));
}

.theme-sidebar-head {
  flex: none;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 10px 12px;
  border-bottom: 1px solid var(--border);
}

.theme-sidebar-head-tools {
  display: flex;
  align-items: center;
  gap: 8px;
}

.theme-sidebar-close {
  padding: 2px 9px;
  font-size: 14px;
  line-height: 1.2;
}

.theme-sidebar-filter {
  flex: none;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 6px 12px;
  border-bottom: 1px solid var(--border);
  background: rgba(15, 23, 42, 0.5);
  font-size: 11px;
}

.theme-sidebar-check {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  cursor: pointer;
  white-space: nowrap;
  color: var(--muted);
}

.theme-sidebar-check input {
  accent-color: var(--accent);
}

.theme-sidebar-body {
  flex: 1 1 0;
  min-height: 0;
  overflow-y: auto;
  padding: 4px 8px 20px;
}

.theme-sidebar-error {
  margin: 8px 4px;
}

.theme-sidebar-body > .empty,
.theme-sidebar-body > .loading {
  padding: 22px 10px;
}

.theme-group {
  border-bottom: 1px solid rgba(148, 163, 184, 0.10);
}

.theme-group-head {
  width: 100%;
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 8px 8px 7px;
  border: 0;
  background: transparent;
  color: var(--text);
  text-align: left;
  cursor: pointer;
  font-family: inherit;
}

.theme-group-head:hover {
  background: rgba(56, 189, 248, 0.06);
}

.theme-group-title {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.theme-group-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 12px;
  font-weight: 700;
}

.theme-group-caret {
  flex: none;
  color: var(--muted);
  font-size: 10px;
}

.theme-group-metrics {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  color: var(--muted);
  font-size: 10px;
  font-variant-numeric: tabular-nums;
}

.theme-group-metrics .badge {
  padding: 1px 6px;
  font-size: 10px;
}

.theme-score {
  color: #fca5a5;
  font-weight: 700;
}

.badge.tier-mainline {
  color: #fecaca;
  background: rgba(239, 68, 68, 0.16);
  border-color: rgba(239, 68, 68, 0.45);
}

.badge.tier-rotation {
  color: #fde68a;
  background: rgba(245, 158, 11, 0.14);
  border-color: rgba(245, 158, 11, 0.4);
}

.badge.tier-weak {
  color: var(--muted);
  background: rgba(148, 163, 184, 0.10);
  border-color: var(--border);
}

.theme-group-stocks {
  padding-bottom: 4px;
}

.theme-stock-row {
  width: 100%;
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 6px 8px 7px;
  border: 0;
  border-top: 1px dashed rgba(148, 163, 184, 0.14);
  background: transparent;
  color: var(--text);
  text-align: left;
  cursor: pointer;
  font-family: inherit;
}

.theme-stock-row:hover {
  background: rgba(56, 189, 248, 0.08);
}

.theme-stock-row.active {
  background: rgba(56, 189, 248, 0.12);
  box-shadow: inset 2px 0 0 var(--accent);
}

.theme-stock-main {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.theme-stock-code {
  flex: none;
  color: var(--muted);
  font-size: 10px;
}

.theme-stock-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 12px;
  font-weight: 600;
}

.badge.stock-role {
  flex: none;
  padding: 1px 5px;
  font-size: 10px;
}

.badge.stock-role.role-pioneer {
  color: #fecaca;
  background: rgba(239, 68, 68, 0.16);
  border-color: rgba(239, 68, 68, 0.45);
}

.badge.stock-role.role-front {
  color: #fde68a;
  background: rgba(245, 158, 11, 0.14);
  border-color: rgba(245, 158, 11, 0.4);
}

.badge.stock-role.role-core {
  color: #bae6fd;
  background: rgba(56, 189, 248, 0.13);
  border-color: rgba(56, 189, 248, 0.4);
}

.badge.stock-role.role-follow {
  color: #ddd6fe;
  background: rgba(168, 85, 247, 0.14);
  border-color: rgba(168, 85, 247, 0.4);
}

.badge.stock-role.role-catchup {
  color: #bbf7d0;
  background: rgba(34, 197, 94, 0.13);
  border-color: rgba(34, 197, 94, 0.4);
}

.stock-boards {
  flex: none;
  color: #fca5a5;
  font-size: 10px;
  font-weight: 700;
}

.theme-stock-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  color: var(--muted);
  font-size: 10px;
  font-variant-numeric: tabular-nums;
}

.theme-stock-quadrant {
  padding: 0 5px;
  border-radius: 4px;
  color: #94a3b8;
  background: rgba(148, 163, 184, 0.10);
  border: 1px solid rgba(148, 163, 184, 0.18);
}

.theme-stock-empty {
  padding: 8px 10px;
  color: var(--muted);
  font-size: 10px;
}

@media (max-width: 1199px) {
  .theme-groups-backdrop {
    display: block;
    position: fixed;
    inset: 0;
    z-index: 120;
    background: rgba(2, 8, 23, 0.62);
  }

  .theme-sidebar {
    position: fixed;
    left: 0;
    top: 0;
    bottom: 0;
    width: min(300px, 88vw);
    height: 100vh;
    z-index: 121;
    box-shadow: 18px 0 48px rgba(2, 8, 23, 0.62);
  }
}

@media (max-width: 900px) {
  .market-strip { padding: 5px 8px; gap: 4px; }
  .market-stat { padding: 2px 5px; }
  .terminal-compare { flex-basis: 280px; }
  .compare-input { width: 100px; }
  .intraday-dialog-head { gap: 8px; }
  .intraday-dialog-meta { display: none; }
}

/* 右侧持仓 / 今日强势面板 */
.terminal-holding {
  display: inline-flex;
  align-items: baseline;
  gap: 5px;
  padding: 2px 8px;
  border-radius: 999px;
  border: 1px solid rgba(56, 189, 248, 0.4);
  background: rgba(56, 189, 248, 0.10);
  color: #bae6fd;
  font-size: 11px;
  cursor: pointer;
  font-family: inherit;
}
.terminal-holding:hover { border-color: rgba(56, 189, 248, 0.72); }

.terminal-actions .btn.active,
.picks-toggle.active {
  color: #bae6fd;
  border-color: rgba(56, 189, 248, 0.5);
  background: rgba(56, 189, 248, 0.12);
}

.side-backdrop { display: none; }

.terminal-side {
  flex: 0 0 340px;
  width: 340px;
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
  position: relative;
  z-index: 20;
  border-left: 1px solid var(--border);
  background: linear-gradient(180deg, rgba(15, 23, 42, 0.96), rgba(10, 17, 32, 0.96));
}

.terminal-side-head {
  flex: none;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 10px 12px;
  border-bottom: 1px solid var(--border);
}

.terminal-side-tools {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  justify-content: flex-end;
}

.terminal-side-close {
  padding: 2px 9px;
  font-size: 14px;
  line-height: 1.2;
}

/* 持仓 */
.position-summary {
  flex: none;
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px;
  padding: 10px 12px 6px;
}

.position-stat {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  padding: 6px 8px;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: rgba(8, 15, 28, 0.4);
}

.position-stat .k { color: var(--muted); font-size: 10px; }
.position-stat .v {
  font-size: 13px;
  font-weight: 800;
  font-variant-numeric: tabular-nums;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.position-ratio {
  flex: none;
  padding: 2px 12px 8px;
  color: var(--muted);
  font-size: 11px;
  border-bottom: 1px solid var(--border);
}

.position-warnings {
  flex: none;
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 6px 12px 0;
  color: #fde68a;
}

.position-body {
  flex: 1 1 0;
  min-height: 0;
  overflow-y: auto;
  padding: 6px 10px 14px;
}

.position-body > .error-box { margin: 6px 0; }

.position-empty,
.position-trade-empty {
  padding: 22px 10px;
  font-size: 12px;
}

.position-row {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 7px 4px 8px;
  border-bottom: 1px dashed rgba(148, 163, 184, 0.16);
  cursor: pointer;
}

.position-row:hover { background: rgba(56, 189, 248, 0.06); }

.position-row-head {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.position-name {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 12px;
  font-weight: 700;
}

.position-weight { flex: none; }

.position-sell-btn {
  flex: none;
  padding: 1px 8px;
  font-size: 11px;
}

.position-row-line {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  color: var(--muted);
  font-size: 10px;
  font-variant-numeric: tabular-nums;
}

.position-trades-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-top: 10px;
  padding: 4px 2px 6px;
  color: #c4b5fd;
  font-size: 11px;
  font-weight: 800;
  letter-spacing: 0.4px;
  border-bottom: 1px solid rgba(148, 163, 184, 0.14);
}

.trade-row {
  display: grid;
  grid-template-columns: 38px 50px 22px 40px 46px 44px 22px;
  align-items: center;
  gap: 4px;
  padding: 4px 2px;
  border-bottom: 1px solid rgba(148, 163, 184, 0.08);
  font-size: 11px;
  font-variant-numeric: tabular-nums;
}

.trade-time { color: var(--muted); font-size: 10px; }
.trade-code { color: var(--muted); font-size: 10px; }
.trade-side { font-weight: 700; text-align: center; }
.trade-del {
  padding: 0;
  border: 1px solid rgba(239, 68, 68, 0.4);
  border-radius: 4px;
  background: transparent;
  color: #fca5a5;
  font-size: 10px;
  line-height: 1.4;
  cursor: pointer;
  font-family: inherit;
}
.trade-del:hover { background: rgba(239, 68, 68, 0.14); }

.position-foot {
  flex: none;
  padding: 8px 12px 12px;
  border-top: 1px solid var(--border);
  background: rgba(8, 15, 28, 0.5);
}

.position-foot-line { display: flex; align-items: center; gap: 6px; }

.position-cash-input {
  flex: 1 1 auto;
  min-width: 0;
  padding: 5px 8px;
  font-size: 12px;
}

.position-import { width: 100%; margin-top: 6px; }
.position-foot-error { margin: 6px 0 0; }
.position-note { margin-top: 6px; color: #bae6fd; font-size: 11px; }

/* 今日强势 */
.picks-filters {
  flex: none;
  display: flex;
  flex-wrap: wrap;
  gap: 6px 10px;
  padding: 8px 12px;
  border-bottom: 1px solid var(--border);
  background: rgba(15, 23, 42, 0.5);
  color: var(--muted);
  font-size: 11px;
}

.picks-filter { display: inline-flex; align-items: center; gap: 4px; }
.picks-filter .input { width: 54px; padding: 3px 6px; font-size: 11px; }
.picks-check { display: inline-flex; align-items: center; gap: 5px; cursor: pointer; white-space: nowrap; }
.picks-check input { accent-color: var(--accent); }

.picks-body {
  flex: 1 1 0;
  min-height: 0;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 8px 10px 20px;
}

.picks-body > .error-box { margin: 4px 0; }
.picks-empty { padding: 22px 10px; font-size: 12px; }

.pick-card {
  display: flex;
  flex-direction: column;
  gap: 5px;
  min-width: 0;
  padding: 8px 9px;
  border: 1px solid var(--border);
  border-radius: 9px;
  background: rgba(8, 15, 28, 0.45);
}

.pick-head { display: flex; align-items: baseline; gap: 6px; min-width: 0; }
.pick-name {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 13px;
  font-weight: 700;
}
.pick-pct { flex: none; font-weight: 800; font-variant-numeric: tabular-nums; }
.pick-price { flex: none; font-variant-numeric: tabular-nums; }
.pick-tags { display: flex; align-items: center; flex-wrap: wrap; gap: 5px; }
.pick-tags .badge { padding: 1px 6px; font-size: 10px; }
.pick-theme { color: var(--muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.pick-meta { display: flex; gap: 10px; font-variant-numeric: tabular-nums; }
.pick-reasons { display: flex; flex-wrap: wrap; gap: 4px; }
.pick-actions { display: flex; justify-content: flex-end; gap: 6px; }

/* 买卖弹窗 */
.trade-dialog-backdrop {
  position: fixed;
  inset: 0;
  z-index: 150;
  background: rgba(2, 8, 23, 0.68);
}

.trade-dialog {
  position: fixed;
  z-index: 151;
  left: 50%;
  top: 50%;
  transform: translate(-50%, -50%);
  width: min(430px, 94vw);
  max-height: 92vh;
  overflow-y: auto;
  border: 1px solid rgba(148, 163, 184, 0.28);
  border-radius: 12px;
  background: #0c1526;
  box-shadow: 0 24px 64px rgba(2, 8, 23, 0.72);
}

.trade-dialog-head {
  position: sticky;
  top: 0;
  z-index: 2;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 14px;
  border-bottom: 1px solid var(--border);
  background: rgba(15, 23, 42, 0.95);
}

.trade-dialog-title { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.trade-side-label { font-size: 14px; font-weight: 800; letter-spacing: 0.5px; }

.trade-dialog-body {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 12px 14px 16px;
}

.trade-fields { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
.trade-quick { display: flex; gap: 6px; }
.trade-quick .btn { flex: 1 1 0; }

.trade-info {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  color: var(--muted);
  font-size: 11px;
}
.trade-info b { color: var(--text); font-variant-numeric: tabular-nums; }

.trade-hint { line-height: 1.5; }

.trade-error {
  padding: 6px 9px;
  border: 1px solid rgba(239, 68, 68, 0.45);
  border-radius: 6px;
  background: rgba(239, 68, 68, 0.10);
  color: #fecaca;
  font-size: 11px;
}

.trade-actions { display: flex; justify-content: flex-end; gap: 8px; }

@media (max-width: 900px) {
  .side-backdrop {
    display: block;
    position: fixed;
    inset: 0;
    z-index: 120;
    background: rgba(2, 8, 23, 0.62);
  }
  .terminal-side {
    position: fixed;
    right: 0;
    top: 0;
    bottom: 0;
    width: min(340px, 92vw);
    height: 100vh;
    z-index: 121;
    border-left: 1px solid var(--border);
    box-shadow: -18px 0 48px rgba(2, 8, 23, 0.62);
  }
}

</style>
