import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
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
  const minutesData = shallowRef<any>({ available: false, rows: [], reason: '' })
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

  const historyLoading = ref(false)
  let minuteRequest: AbortController | undefined

  function cancelMinutes() {
    minutesSeq++
    minuteRequest?.abort()
    minutesLoading.value = false
    historyLoading.value = false
  }
  onBeforeUnmount(cancelMinutes)
  watch(chartMode, cancelMinutes, { flush: 'sync' })

  function minutePage(code: string, period: number, days: number, date?: string) {
    minuteRequest = new AbortController()
    const signal = AbortSignal.any([minuteRequest.signal, AbortSignal.timeout(30_000)])
    return api.get(`/api/stocks/${code}/minutes${qs({ period, days, date })}`, signal)
  }

  // 合并时按时间去重。实时刷新覆盖同一时点，保留已经向前翻过的历史和游标。
  function mergeMinutes(older: any, newer: any) {
    const rows = new Map<string, any>()
    for (const row of [...older.rows, ...newer.rows]) rows.set(row.ts, row)
    const excluded = [...new Set([...(older.excluded_dates || []), ...(newer.excluded_dates || [])])]
    const notes = [newer.reason, older.reason].filter((v) => v && !v.startsWith('所选交易日无可用行情'))
    return {
      ...newer, available: rows.size > 0, older_date: older.older_date,
      rows: [...rows.values()].sort((a, b) => a.ts.localeCompare(b.ts)),
      date: newer.rows.length ? newer.date : older.date,
      source: older.source === newer.source || !older.rows.length ? newer.source : 'five_mixed',
      excluded_dates: excluded, reason: [...new Set(notes.flatMap(v => v.split(' · ')))].join(' · ')
    }
  }

  async function loadMinutes(refresh = false) {
    const code = profile.value?.code || selected.value?.code
    const period = MINUTE_PERIOD_MAP[chartMode.value]
    if (!code || !period || (refresh && historyLoading.value)) return
    cancelMinutes()
    const seq = minutesSeq
    if (!refresh) minutesData.value = { available: false, rows: [], reason: '' }
    minutesLoading.value = true
    minutesError.value = ''
    try {
      // 每日 240 分钟。首屏额外留两个交易日，让拖动在首次分页前就能生效。
      const data = await minutePage(code, period, refresh ? 5 : period + 2)
      if (seq !== minutesSeq) return
      if (refresh && minutesData.value.rows.length) {
        if (!data?.rows?.length) throw Error(data?.reason || '分钟 K 刷新失败')
        minutesData.value = mergeMinutes(minutesData.value, data)
      } else {
        minutesData.value = data || { available: false, rows: [], reason: '' }
      }
    } catch (e: any) {
      if (seq === minutesSeq) minutesError.value = e?.message || '分钟 K 加载失败'
    } finally {
      if (seq === minutesSeq) minutesLoading.value = false
    }
    if (seq === minutesSeq && !refresh && minutesData.value.older_date && !minutesData.value.rows.length) {
      await loadOlderMinutes(false)
    }
  }

  async function loadOlderMinutes(all: boolean): Promise<boolean> {
    const code = profile.value?.code || selected.value?.code
    const period = MINUTE_PERIOD_MAP[chartMode.value]
    let data = minutesData.value
    if (!code || !period || !data.older_date || historyLoading.value || minutesLoading.value) return false
    const seq = ++minutesSeq
    historyLoading.value = true
    minutesError.value = ''
    const count = data.rows.length
    try {
      do {
        const date = data.older_date
        const page = await minutePage(code, period, 64, date)
        if (seq !== minutesSeq) return false
        if (page.archive_error || !('older_date' in page) || (page.older_date && page.older_date >= date)) {
          throw Error(page.reason || '历史分页异常')
        }
        data = mergeMinutes(page, data)
      } while (data.older_date && (all || data.rows.length === count))
      minutesData.value = data
      return true
    } catch (e: any) {
      if (seq === minutesSeq) {
        minutesData.value = data
        minutesError.value = e?.message || '历史加载失败'
      }
      return false
    } finally {
      if (seq === minutesSeq) historyLoading.value = false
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
    return chartMode.value === 'timeshare' ? timeshareLoading.value : minutesLoading.value || historyLoading.value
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
    cancelMinutes()
    intradaySeq++
    timeshareSeq++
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
    loadOlderMinutes,
    historyLoading,
    loadIntradayDialog,
    openIntradayDialog,
    closeIntradayDialog,
    onChartClick,
    resetIntradayState
  }
}
