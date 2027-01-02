import { computed, ref, watch } from 'vue'
import { useMarketRefresh } from './useMarketRefresh'
import type { Ref } from 'vue'
import { api, qs } from '../../../api'
import { intradayBarOption as buildIntradayBarOption, minuteOption as buildMinuteOption } from '../chart/minute'
import { timeshareChartOption } from '../chart/timeshare'
import { todayIso } from '../chart/utils'
import { MINUTE_PERIOD_MAP } from '../constants'
import type { ChartMode } from '../types'

export interface IntradayDeps {
  selected: Ref<any | null>
  profile: Ref<any | null>
  chartMode: Ref<ChartMode>
  marketTrading: Ref<boolean>
  active: Ref<boolean>
  getRows: () => any[]
}

function limitPercentOf(stock: any): number {
  if (!stock) return 0
  if (stock.is_st) return 0.05
  const board = String(stock.board || '')
  if (board === 'cy' || board === 'kc') return 0.20
  if (board === 'bj') return 0.30
  const code = String(stock.code || '')
  if (/^(300|301|688|689)/.test(code)) return 0.20
  if (/^(8|4|92)/.test(code)) return 0.30
  return 0.10
}

export function useIntraday(deps: IntradayDeps) {
  const { profile, selected, chartMode } = deps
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
  let intradaySeq = 0
  let timeshareSeq = 0
  let minutesSeq = 0

  async function loadIntradayBars(refresh = false) {
    const code = profile.value?.code || selected.value?.code
    if (!code) return
    const seq = ++intradaySeq
    intradayBarsLoading.value = true
    intradayBarsError.value = ''
    try {
      const data = await api.get(`/api/intraday/bars${qs({ code })}`, AbortSignal.timeout(30_000))
      if (seq !== intradaySeq) return
      intradayBars.value = Array.isArray(data.rows) ? data.rows : []
      intradayBarsDate.value = String(data.date || '')
    } catch (e: any) {
      if (seq !== intradaySeq) return
      if (!refresh) intradayBars.value = []
      intradayBarsError.value = e?.message || '盘中 K 加载失败'
    } finally {
      if (seq === intradaySeq) intradayBarsLoading.value = false
    }
  }

  async function loadTimeshare(refresh = false) {
    const code = profile.value?.code || selected.value?.code
    if (!code) return
    const seq = ++timeshareSeq
    timeshareLoading.value = true
    timeshareError.value = ''
    if (!refresh) timeshareFallback.value = false
    try {
      // 不传日期：由后端按交易日优先取今日，休市时自动回退最近一个交易日。
      const data = await api.get(`/api/stocks/${code}/intraday`, AbortSignal.timeout(30_000))
      if (seq !== timeshareSeq) return
      timeshareData.value = data || { available: false, bars: [], auction: {}, summary: {}, reason: '' }
      const auctionCount =
        (data?.auction?.open?.points || []).length + (data?.auction?.close?.points || []).length
      const hasData = (data?.bars || []).length > 0 || auctionCount > 0
      // 分时源不可用且无任何竞价点：回退到盘中 3 分钟快照。
      timeshareFallback.value = !data?.available && !hasData
      if (timeshareFallback.value) await loadIntradayBars(refresh)
    } catch (e: any) {
      if (seq !== timeshareSeq) return
      timeshareError.value = e?.message || '分时数据加载失败'
      if (refresh && timeshareHasData.value) return
      timeshareData.value = { available: false, bars: [], auction: {}, summary: {}, reason: '' }
      timeshareFallback.value = true
      await loadIntradayBars(refresh)
    } finally {
      if (seq === timeshareSeq) timeshareLoading.value = false
    }
  }

  async function loadMinutes(refresh = false) {
    const code = profile.value?.code || selected.value?.code
    if (!code) return
    const period = MINUTE_PERIOD_MAP[chartMode.value]
    if (!period) return
    const seq = ++minutesSeq
    if (!refresh) minutesData.value = { available: false, rows: [], reason: '' }
    minutesLoading.value = true
    minutesError.value = ''
    try {
      // 不传日期：后端默认今日；周末/休市时仍会返回最近几个交易日的分钟 K。
      const data = await api.get(`/api/stocks/${code}/minutes${qs({ period, days: 5 })}`, AbortSignal.timeout(30_000))
      if (seq !== minutesSeq) return
      minutesData.value = data || { available: false, rows: [], reason: '' }
    } catch (e: any) {
      if (seq !== minutesSeq) return
      minutesError.value = e?.message || '分钟 K 加载失败'
    } finally {
      if (seq === minutesSeq) minutesLoading.value = false
    }
  }

  const intradayBarOption = computed(() => buildIntradayBarOption(intradayBars.value))
  const limitPct = computed(() => limitPercentOf(profile.value || selected.value))
  const timeshareOption = computed(() => timeshareChartOption(timeshareData.value, limitPct.value))
  const timeshareHasBars = computed(() => (timeshareData.value?.bars || []).length > 0)
  const timeshareHasAuction = computed(() =>
    Boolean((timeshareData.value?.auction?.open?.points || []).length) ||
    Boolean((timeshareData.value?.auction?.close?.points || []).length)
  )
  const timeshareHasData = computed(() => timeshareHasBars.value || timeshareHasAuction.value)
  const timeshareReason = computed(() =>
    timeshareError.value || timeshareData.value?.reason || '暂无分时数据'
  )

  const minuteRows = computed<any[]>(() => (Array.isArray(minutesData.value?.rows) ? minutesData.value.rows : []))
  const minutePeriod = computed(() => MINUTE_PERIOD_MAP[chartMode.value] || 0)
  const minuteOption = computed(() => buildMinuteOption(minuteRows.value, minutePeriod.value))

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
    intradayDialog.value.date === todayIso() && deps.marketTrading.value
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
  const dialogOption = computed(() => timeshareChartOption(intradayDialog.value.data, limitPct.value))

  async function loadIntradayDialog() {
    const { code, date } = intradayDialog.value
    if (!code || !date) return
    const seq = ++dialogSeq
    intradayDialog.value = { ...intradayDialog.value, loading: true, error: '' }
    try {
      const data = await api.get(`/api/stocks/${code}/intraday${qs({ date })}`, AbortSignal.timeout(30_000))
      if (seq !== dialogSeq) return
      intradayDialog.value = { ...intradayDialog.value, data, loading: false }
    } catch (e: any) {
      if (seq !== dialogSeq) return
      intradayDialog.value = { ...intradayDialog.value, loading: false, error: e?.message || '分时加载失败' }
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
    if (chartMode.value !== 'daily') return
    const rows = deps.getRows()
    let day = ''
    if (params?.componentType === 'markPoint') {
      // 研判标记（pin）的 dataIndex 是标记自身索引，需从坐标取真实日期
      const coord = params?.data?.coord
      if (Array.isArray(coord) && coord.length) day = String(coord[0] ?? '')
    } else if (params?.seriesType === 'candlestick') {
      const row = rows[Number(params?.dataIndex)]
      day = String(row?.date || params?.name || '')
    }
    day = day.slice(0, 10)
    if (!/^\d{4}-\d{2}-\d{2}$/.test(day)) return
    void openIntradayDialog(day)
  }

  const refreshing = computed(() => {
    if (intradayDialog.value.open) return intradayDialog.value.loading
    return chartMode.value === 'timeshare' ? timeshareLoading.value : minutesLoading.value
  })

  function refreshChart() {
    if (!deps.active.value || !profile.value?.code || profile.value.code !== selected.value?.code) return
    if (intradayDialog.value.open) {
      if (intradayDialog.value.date === todayIso()) void loadIntradayDialog()
      return
    }
    if (chartMode.value === 'timeshare') {
      void loadTimeshare(true)
    } else if (MINUTE_PERIOD_MAP[chartMode.value]) {
      void loadMinutes(true)
    }
  }

  const refresh = useMarketRefresh(() => deps.marketTrading.value, refreshChart, () => refreshing.value)
  watch(deps.active, (active) => {
    if (active) refresh()
  })

  function resetIntradayState() {
    closeIntradayDialog()
    intradayBarsLoading.value = false
    timeshareLoading.value = false
    minutesLoading.value = false
    intradaySeq++
    timeshareSeq++
    minutesSeq++
    intradayBars.value = []
    intradayBarsDate.value = ''
    intradayBarsError.value = ''
    timeshareData.value = { available: false, bars: [], auction: {}, summary: {}, reason: '' }
    timeshareError.value = ''
    timeshareFallback.value = false
    minutesData.value = { available: false, rows: [], reason: '' }
    minutesError.value = ''
  }

  return {
    intradayBars,
    intradayBarsDate,
    intradayBarsLoading,
    intradayBarsError,
    timeshareData,
    timeshareLoading,
    timeshareError,
    timeshareFallback,
    minutesData,
    minutesLoading,
    minutesError,
    intradayBarOption,
    timeshareOption,
    timeshareHasBars,
    timeshareHasAuction,
    timeshareHasData,
    timeshareReason,
    minuteRows,
    minutePeriod,
    minuteOption,
    intradayDialog,
    dialogCanRefresh,
    dialogSummary,
    dialogHasData,
    dialogWarnings,
    dialogOption,
    loadIntradayBars,
    loadTimeshare,
    loadMinutes,
    loadIntradayDialog,
    openIntradayDialog,
    closeIntradayDialog,
    onChartClick,
    resetIntradayState
  }
}
