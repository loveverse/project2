import { computed, ref, watch } from 'vue'
import type { Ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, qs } from '../../../api'
import { ADJUST_LABELS } from '../constants'
import type {
  AdjustMode,
  ChanDivergence,
  ChanFractal,
  ChanSegment,
  ChanSignal,
  ChanStroke,
  ChanSummary,
  ChanZhongshu,
  ChartMode
} from '../types'

export interface IntradayBridge {
  loadTimeshare: () => Promise<void>
  loadMinutes: () => Promise<void>
  resetIntradayState: () => void
}

export interface StockDetailDeps {
  selected: Ref<any | null>
  searchOpen: Ref<boolean>
  // 延迟获取 useIntraday 实例，避免两个组合式函数在 setup 期互相引用。
  getIntraday: () => IntradayBridge | undefined
}

export function useStockDetail(deps: StockDetailDeps) {
  const route = useRoute()
  const router = useRouter()
  const { selected, searchOpen } = deps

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
  let selectSeq = 0
  let barsSeq = 0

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

  async function loadChartData() {
    if (!profile.value) return
    if (chartMode.value === 'daily') {
      await loadBars()
      return
    }
    const intraday = deps.getIntraday()
    if (chartMode.value === 'timeshare') {
      if (intraday) await intraday.loadTimeshare()
      return
    }
    if (intraday) await intraday.loadMinutes()
  }

  async function selectStock(row: any) {
    if (!row?.code) return
    const code = String(row.code)
    searchOpen.value = false
    const seq = ++selectSeq
    barsSeq++
    deps.getIntraday()?.resetIntradayState()
    selected.value = row
    if (String(route.query.code || '') !== code) {
      // 同步当前个股到 URL，刷新/分享时保留上下文；同 code 不写回，避免 watch 循环
      await router.replace({ query: { ...route.query, code } })
    }
    if (seq !== selectSeq) return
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

  const adjustWarning = computed(() => {
    if (!profile.value || adjust.value === 'none') return ''
    if (!profile.value.adjust_available || bars.value?.latest_factor == null) {
      return '该股票暂无复权因子，复权价格已退化为不复权价。'
    }
    const missing = Number(bars.value?.factor_missing || 0)
    if (missing > 0) return `区间内有 ${missing} 个交易日缺少复权因子，这些日期按不复权价展示。`
    return ''
  })

  return {
    profile,
    bars,
    chan,
    detailLoading,
    barsLoading,
    chanLoading,
    detailError,
    barsError,
    chanError,
    adjust,
    showChan,
    showStrokes,
    showSegments,
    showZhongshu,
    showSignals,
    chartMode,
    rows,
    barsAdjustLabel,
    fractals,
    strokes,
    segments,
    zhongshu,
    signals,
    divergences,
    verdictSummary,
    verdictConfidenceLabel,
    adjustWarning,
    loadChartData,
    loadBars,
    selectStock,
    setAdjust,
    setChartMode
  }
}
