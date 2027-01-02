// @vitest-environment happy-dom
import { cleanup, render, screen } from '@testing-library/vue'
import { afterEach, expect, it, vi } from 'vitest'
import { api } from '@/api'
import TerminalToolbar from '@/views/stocks/components/TerminalToolbar.vue'

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  vi.useRealTimers()
})

it('顶部报价跟随当前个股，忽略切换前的慢响应，刷新失败保留带时间的旧价', async () => {
  vi.useFakeTimers()
  let release!: () => void
  const get = vi.spyOn(api, 'get')
    .mockImplementationOnce(() => new Promise(resolve => {
      release = () => resolve({ available: true, price: 12, ts: '2026-11-03 10:00:00' })
    }))
    .mockResolvedValueOnce({ available: true, price: 9.2, pct_chg: 2, amount: 3000, ts: '2026-11-03 10:03:00' })
    .mockRejectedValueOnce(Error('断网'))
  const view = render(TerminalToolbar, {
    props: {
      compareOpen: false, canSell: false, chartMode: 'daily', adjust: 'qfq', barsLoading: false,
      showChan: false, showStrokes: false, showSegments: false, showSignals: false, showZhongshu: false,
      marketTrading: true, profile: { code: '600001', last_close: 10 }
    }
  })
  await view.rerender({ profile: { code: '600002', last_close: 9 } })
  release()
  await vi.advanceTimersByTimeAsync(0)
  expect(screen.getByText('9.2')).toBeTruthy()
  expect(screen.getByText(/10:03/)).toBeTruthy()
  await vi.advanceTimersByTimeAsync(60_000)
  expect(screen.getByText('9.2')).toBeTruthy()
  expect(screen.getByText(/刷新失败/)).toBeTruthy()
  expect(get.mock.calls.map(call => call[0])).toEqual([
    '/api/intraday/quote?code=600001', '/api/intraday/quote?code=600002', '/api/intraday/quote?code=600002'
  ])
})
