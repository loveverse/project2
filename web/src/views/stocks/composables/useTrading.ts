import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import type { Ref } from 'vue'
import { ElMessageBox } from 'element-plus'
import { api } from '../../../api'
import { num } from '../../../format'
import { todayIso } from '../chart/utils'
import type { TradeSide } from '../types'

export interface TradingDeps {
  selected: Ref<any | null>
  profile: Ref<any | null>
  marketTrading: Ref<boolean>
  closePicks: () => void
  openIntradayDialog: (day: string) => Promise<void>
}

export function useTrading(deps: TradingDeps) {
  const { selected, profile, marketTrading } = deps
  // ---------------------------------------------------------------- 右侧持仓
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
    deps.closePicks()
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

  watch([positionOpen, marketTrading], syncPositionTimer)
  watch(
    () => account.value?.initial_cash,
    (value) => {
      if (!settingsDirty.value && value != null) settingsCash.value = value
    },
    { immediate: true }
  )

  // ---------------------------------------------------------------- 买卖弹窗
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

  function openTrade(code: string, name: string, side: TradeSide, price?: number, shares = 0) {
    if (!code) return
    const pos = positionOf(code)
    const profileMatches = String(profile.value?.code || '') === String(code)
    let value = Number(price)
    if (!Number.isFinite(value) || value <= 0) {
      if (side === 'sell' && Number(pos?.last_price) > 0) value = Number(pos?.last_price)
      else if (profileMatches && Number(profile.value?.last_close) > 0) value = Number(profile.value?.last_close)
      else value = Number(pos?.last_price) || 0
    }
    const plannedShares = Math.max(0, Math.floor(Number(shares) || 0))
    tradeDialog.value = {
      open: true,
      code: String(code),
      name: String(name || pos?.name || ''),
      side,
      price: value > 0 ? Number(value.toFixed(2)) : 0,
      shares: plannedShares > 0 ? String(plannedShares) : '',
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
    try {
      await ElMessageBox.confirm('撤销这笔成交？', '提示', {
        type: 'warning',
        confirmButtonText: '撤销',
        cancelButtonText: '取消'
      })
    } catch {
      return
    }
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
    void deps.openIntradayDialog(todayIso())
  }

  onMounted(() => {
    void loadPositions()
  })

  onBeforeUnmount(() => {
    stopPositionTimer()
  })

  return {
    account,
    tradeRows,
    positionOpen,
    positionLoading,
    positionError,
    tradesLoading,
    tradesError,
    tradeNote,
    settingsCash,
    settingsDirty,
    settingsBusy,
    settingsError,
    importBusy,
    positionRows,
    positionMap,
    currentPosition,
    canSell,
    positionOf,
    loadAccount,
    loadTrades,
    loadPositions,
    openPositionPanel,
    togglePosition,
    tradeDialog,
    tradePriceNum,
    tradeSharesNum,
    tradeAmount,
    tradeFeeBreakdown,
    tradeCashAfter,
    tradeAvailableShares,
    tradeMaxBuyShares,
    openTrade,
    buyCurrent,
    sellCurrent,
    setTradeFraction,
    closeTrade,
    submitTrade,
    deleteTradeRow,
    importSnapshot,
    saveSettings,
    openTodayIntraday
  }
}
