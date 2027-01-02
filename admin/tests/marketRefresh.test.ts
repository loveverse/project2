// @vitest-environment happy-dom
import { cleanup, fireEvent, render, screen } from '@testing-library/vue'
import { defineComponent, nextTick, ref } from 'vue'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api } from '@/api'
import WorkbenchSidebar from '@/views/stocks/components/WorkbenchSidebar.vue'
import MarketStrip from '@/views/stocks/components/MarketStrip.vue'
import { useMarketRefresh } from '@/views/stocks/composables/useMarketRefresh'
import { useIntraday } from '@/views/stocks/composables/useIntraday'
import type { ChartMode } from '@/views/stocks/types'

beforeEach(() => {
  vi.useFakeTimers()
  vi.setSystemTime(new Date('2026-11-03T13:00:00+08:00'))
})
afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  vi.useRealTimers()
})

it('午休打开市场条后能自动恢复，首次失败的指数可重试，跨日行情显示数据日期', async () => {
  let status = '午间休市'
  const load = vi.spyOn(api, 'get').mockImplementation(async (path) => {
    if (path === '/api/intraday/status') return { market_status: status, ts: '2026-11-02 15:00:00' }
    if (status === '午间休市') throw Error('暂不可用')
    return { indices: [{ code: 'sh000001', name: '上证指数' }] }
  })
  const view = render(MarketStrip)
  await vi.advanceTimersByTimeAsync(0)
  expect(screen.getByText('午间休市')).toBeTruthy()
  expect(screen.getByText(/11-02/)).toBeTruthy()
  status = '交易中'
  await vi.advanceTimersByTimeAsync(60000)
  expect(screen.getByText('交易中')).toBeTruthy()
  expect(view.emitted()['initial-index']).toHaveLength(1)
  expect(view.emitted()['update:marketTrading'].at(-1)).toEqual([true])
  view.unmount()
  load.mockClear()
  await vi.advanceTimersByTimeAsync(60000)
  expect(load).not.toHaveBeenCalled()
})

it('市场条不会重叠请求，后台暂停，前台立即检查，状态失败可重试', async () => {
  let hidden = false
  vi.spyOn(document, 'hidden', 'get').mockImplementation(() => hidden)
  let release!: () => void
  const load = vi.spyOn(api, 'get').mockResolvedValue({ market_status: '交易中' })
    .mockImplementationOnce(() => new Promise(resolve => { release = () => resolve({}) }))
    .mockRejectedValueOnce(new Error('断网'))
  render(MarketStrip)
  await vi.advanceTimersByTimeAsync(60000)
  expect(load).toHaveBeenCalledTimes(2)
  release()
  await vi.advanceTimersByTimeAsync(20000)
  expect(screen.getByText('交易中')).toBeTruthy()
  hidden = true
  document.dispatchEvent(new Event('visibilitychange'))
  await vi.advanceTimersByTimeAsync(60000)
  expect(load).toHaveBeenCalledTimes(4)
  hidden = false
  document.dispatchEvent(new Event('visibilitychange'))
  await vi.advanceTimersByTimeAsync(0)
  expect(load).toHaveBeenCalledTimes(6)
})

function chart() {
  const profile = ref({ code: '600001' })
  const chartMode = ref<ChartMode>('timeshare')
  const marketTrading = ref(true)
  const active = ref(true)
  let state!: ReturnType<typeof useIntraday>
  const view = render(defineComponent({
    setup() {
      state = useIntraday({ selected: profile, profile, chartMode, marketTrading, active, getRows: () => [] })
      return () => null
    }
  }))
  return { profile, chartMode, marketTrading, active, state, view }
}

it('只刷新当前图，午休和收盘再拉一次，历史弹窗和非个股工作区暂停', async () => {
  const load = vi.spyOn(api, 'get').mockResolvedValue({ available: true, bars: [{ close: 12 }] })
  const { state, chartMode, marketTrading, active, view } = chart()
  await vi.advanceTimersByTimeAsync(60000)
  expect(load.mock.calls.map(([path]) => path)).toEqual(['/api/stocks/600001/intraday'])
  marketTrading.value = false
  await vi.advanceTimersByTimeAsync(120000)
  expect(load).toHaveBeenCalledTimes(2)
  chartMode.value = 'm15'
  marketTrading.value = true
  await vi.advanceTimersByTimeAsync(0)
  expect(load.mock.calls[2][0]).toBe('/api/stocks/600001/minutes?period=15&days=5')
  active.value = false
  await vi.advanceTimersByTimeAsync(60000)
  expect(load).toHaveBeenCalledTimes(3)
  chartMode.value = 'daily'
  active.value = true
  await state.openIntradayDialog('2026-11-02')
  await vi.advanceTimersByTimeAsync(60000)
  expect(load).toHaveBeenCalledTimes(4)
  await state.openIntradayDialog('2026-11-03')
  await vi.advanceTimersByTimeAsync(60000)
  expect(load.mock.calls.slice(-2).map(([path]) => path)).toEqual(Array(2).fill('/api/stocks/600001/intraday?date=2026-11-03'))
  view.unmount()
  load.mockClear()
  await vi.advanceTimersByTimeAsync(60000)
  expect(load).not.toHaveBeenCalled()
})

it('切股后迟到的旧报价不会覆盖新分时，刷新失败不清空已有图表', async () => {
  let release!: () => void
  const load = vi.spyOn(api, 'get').mockImplementationOnce(() => new Promise(resolve => {
    release = () => resolve({ available: true, bars: [{ close: 123 }] })
  })).mockResolvedValueOnce({ available: true, bars: [{ close: 45 }] })
    .mockRejectedValue(new Error('网络暂时不可用'))
  const { state, profile } = chart()
  void state.loadTimeshare()
  await vi.advanceTimersByTimeAsync(60000)
  expect(load).toHaveBeenCalledTimes(1)
  state.resetIntradayState()
  profile.value = { code: '600002' }
  await state.loadTimeshare()
  release()
  await nextTick()
  await vi.advanceTimersByTimeAsync(60000)
  expect(state.timeshareError.value).toContain('网络暂时不可用')
  expect(state.timeshareData.value.bars).toEqual([{ close: 45 }])
})

it('主线分组跨交易日继续跟随后端最新日期，手动回看时屏蔽旧响应', async () => {
  let release!: () => void
  const load = vi.spyOn(api, 'get')
    .mockResolvedValueOnce({ date: '2026-11-02' })
    .mockResolvedValueOnce({ date: '2026-11-03' })
    .mockImplementationOnce(() => new Promise(resolve => { release = () => resolve({ date: '2026-11-03' }) }))
    .mockResolvedValueOnce({ date: '2026-10-30' })
  const { rerender } = render(WorkbenchSidebar, { props: { open: true, marketTrading: false } })
  await vi.advanceTimersByTimeAsync(0)
  const input = screen.getByLabelText('选择日期') as HTMLInputElement
  expect(input.value).toBe('2026-11-02')
  await rerender({ marketTrading: true })
  await vi.advanceTimersByTimeAsync(0)
  expect(load.mock.calls[1][0]).toBe('/api/workbench/groups')
  expect(input.value).toBe('2026-11-03')
  await vi.advanceTimersByTimeAsync(60000)
  await fireEvent.change(input, { target: { value: '2026-10-30' } })
  release()
  await vi.advanceTimersByTimeAsync(120000)
  expect(input.value).toBe('2026-10-30')
  expect(load).toHaveBeenCalledTimes(4)
  expect(load.mock.calls[3][0]).toBe('/api/workbench/groups?date=2026-10-30')
})

it('最后一次轮询尚未返回就休市，收到结果后再补拉一次，避免丢失收盘价', async () => {
  let release!: () => void
  const load = vi.spyOn(api, 'get').mockImplementationOnce(() => new Promise(resolve => {
    release = () => resolve({ available: true, bars: [{ close: 10 }] })
  })).mockResolvedValue({ available: true, bars: [{ close: 11 }] })
  const { state, marketTrading } = chart()
  await vi.advanceTimersByTimeAsync(60000)
  marketTrading.value = false
  await nextTick()
  expect(load).toHaveBeenCalledTimes(1)
  release()
  await vi.advanceTimersByTimeAsync(60000)
  expect(load).toHaveBeenCalledTimes(2)
  expect(state.timeshareData.value.bars).toEqual([{ close: 11 }])
})

it('快照视图不空转，重试成功不重复拉取，休市后仍跟进晚到的快照', async () => {
  const trading = ref(true)
  const ts = ref('2026-11-03 14:54:00')
  const failed = ref(false)
  const refresh = vi.fn()
  render(defineComponent({
    setup() {
      useMarketRefresh(() => trading.value, refresh, () => false, () => failed.value ? '' : ts.value)
      return () => null
    }
  }))
  await vi.advanceTimersByTimeAsync(120_000)
  expect(refresh).not.toHaveBeenCalled()
  ts.value = '2026-11-03 14:57:00'
  await nextTick()
  expect(refresh).toHaveBeenCalledTimes(1)
  failed.value = true
  await vi.advanceTimersByTimeAsync(60_000)
  expect(refresh).toHaveBeenCalledTimes(2)
  failed.value = false
  await vi.advanceTimersByTimeAsync(60_000)
  expect(refresh).toHaveBeenCalledTimes(2)
  trading.value = false
  await nextTick()
  expect(refresh).toHaveBeenCalledTimes(3)
  ts.value = '2026-11-03 15:00:00'
  await nextTick()
  expect(refresh).toHaveBeenCalledTimes(4)
})

it('市场快照推进时更新可见指数 K，不因重复状态请求反复加载', async () => {
  const { createMemoryHistory, createRouter } = await import('vue-router')
  const { default: Stocks } = await import('@/views/stocks/index.vue')
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/', component: Stocks }] })
  await router.push('/')
  let ts = '2026-11-03 13:00:00'
  const load = vi.spyOn(api, 'get').mockImplementation(async (path) => {
    if (path === '/api/intraday/status') return { market_status: '交易中', ts }
    if (path === '/api/market/cycle') return { indices: [{ code: 'sh000001', name: '上证指数' }] }
    return {}
  })
  render(Stocks, {
    global: {
      plugins: [router],
      stubs: [
        'WorkspaceHeader', 'WorkbenchSidebar', 'TerminalToolbar', 'StockChartPanel', 'CompareToolbar',
        'TerminalStatusBar', 'IntradayDialog', 'IndexChartPanel', 'DataStatusDrawer', 'PositionSidebar',
        'PicksSidebar', 'TradeDialog'
      ]
    }
  })
  const bars = () => load.mock.calls.filter(([path]) => path === '/api/market/index/sh000001/bars?limit=160')
  await vi.advanceTimersByTimeAsync(60_000)
  expect(bars()).toHaveLength(1)
  ts = '2026-11-03 13:03:00'
  await vi.advanceTimersByTimeAsync(20_000)
  expect(bars()).toHaveLength(2)
})

it('已有图表时展示来源提示，刷新失败仍可看上次数据', async () => {
  const { default: StockChartPanel } = await import('@/views/stocks/components/StockChartPanel.vue')
  const { rerender } = render(StockChartPanel, {
    global: { stubs: ['EChart'] },
    props: {
      selected: { code: '600001' }, chartMode: 'timeshare', timeshareHasData: true,
      timeshareData: { reason: '成交额和均价为估算' }
    }
  })
  expect(screen.getByText(/成交额和均价为估算/)).toBeTruthy()
  await rerender({ timeshareError: '网络异常' })
  expect(screen.getByText(/刷新失败/)).toBeTruthy()
  await rerender({ chartMode: 'm5', minuteRows: [{ close: 9 }], minutesData: { reason: '已保留缓存' } })
  expect(screen.getByText(/已保留缓存/)).toBeTruthy()
  await rerender({ minutesError: '网络异常' })
  expect(screen.getByText(/刷新失败/)).toBeTruthy()
})

it('买卖弹窗优先填入工具栏显示价格，缺价时沿用原来的回退规则', async () => {
  const { useTrading } = await import('@/views/stocks/composables/useTrading')
  vi.spyOn(api, 'get').mockResolvedValue({ positions: [{ code: '600001', last_price: 9 }] })
  const stock = ref({ code: '600001', last_close: 10 })
  let trading!: ReturnType<typeof useTrading>
  render(defineComponent({
    setup() {
      trading = useTrading({
        profile: stock, selected: stock, marketTrading: ref(false),
        closePicks: vi.fn(), openIntradayDialog: vi.fn()
      })
      return () => null
    }
  }))
  await vi.advanceTimersByTimeAsync(0)
  trading.buyCurrent(11)
  expect(trading.tradeDialog.value.price).toBe(11)
  trading.sellCurrent(11)
  expect(trading.tradeDialog.value.price).toBe(11)
  trading.buyCurrent()
  expect(trading.tradeDialog.value.price).toBe(10)
  trading.sellCurrent(0)
  expect(trading.tradeDialog.value.price).toBe(9)
})

it('停更或覆盖不足时显示警告，市场保持交易状态以继续刷新', async () => {
  let stale = true
  vi.spyOn(api, 'get').mockImplementation(async path => path === '/api/intraday/status' ? {
    market_status: '交易中', ts: '2026-11-03 10:03:00', stale, partial: !stale,
    market: { quote_count: 97, missing: 3, repaired: 2 }
  } : {})
  const view = render(MarketStrip)
  await vi.advanceTimersByTimeAsync(0)
  expect(screen.getByText('行情延迟')).toBeTruthy()
  expect(view.emitted()['update:marketTrading'].at(-1)).toEqual([true])
  stale = false
  await vi.advanceTimersByTimeAsync(20_000)
  expect(screen.getByText('行情不全').title).toContain('无有效报价 3 只')
})

it('历史分页略过空页、避免并发，刷新保留已加载行情和排除说明', async () => {
  const { state, chartMode } = chart()
  chartMode.value = 'm5'
  const row = (day: string, close: number) => ({ ts: day + ' 15:00:00', close })
  const load = vi.spyOn(api, 'get')
    .mockResolvedValueOnce({ rows: [row('2026-01-07', 10)], older_date: '2026-01-06' })
    .mockResolvedValueOnce({ rows: [], older_date: '2026-01-05', excluded_dates: ['2026-01-06'], reason: '量价待复核，已排除 2026-01-06' })
    .mockResolvedValueOnce({ rows: [row('2026-01-05', 9)], older_date: null })
    .mockResolvedValueOnce({ rows: [row('2026-01-07', 11)], older_date: '2026-01-06' })
  await state.loadMinutes()
  const older = state.loadOlderMinutes(false)
  expect(await state.loadOlderMinutes(false)).toBe(false)
  expect(await older).toBe(true)
  expect(load.mock.calls[1][0]).toContain('days=64&date=2026-01-06')
  expect(load.mock.calls[2][0]).toContain('date=2026-01-05')
  await state.loadMinutes(true)
  expect(state.minuteRows.value.map(row => row.close)).toEqual([9, 11])
  expect(state.minutesData.value.older_date).toBeNull()
  expect(state.minutesData.value.reason).toContain('2026-01-06')
})

it('分钟图切换周期后丢弃旧的全部历史请求', async () => {
  const { state, chartMode } = chart()
  chartMode.value = 'm5'
  let finish!: (page: any) => void
  vi.spyOn(api, 'get')
    .mockResolvedValueOnce({ rows: [{ ts: '2026-01-07' }], older_date: '2026-01-06' })
    .mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    .mockResolvedValueOnce({ rows: [{ ts: '2026-01-08' }], older_date: null })
  await state.loadMinutes()
  const pending = state.loadOlderMinutes(true)
  chartMode.value = 'm60'
  await state.loadMinutes()
  finish({ rows: [{ ts: '2026-01-06' }], older_date: null })
  expect(await pending).toBe(false)
  expect(state.minuteRows.value).toEqual([{ ts: '2026-01-08' }])
  expect(state.historyLoading.value).toBe(false)
})
