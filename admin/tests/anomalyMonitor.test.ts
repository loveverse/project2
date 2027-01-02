// @vitest-environment happy-dom
import { cleanup, fireEvent, render, screen, within } from '@testing-library/vue'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api } from '@/api'
import Anomaly from '@/views/anomaly/index.vue'
import type { Monitor, Rule, Stock } from '@/views/anomaly/monitor'

const props = { marketTrading: true, marketTs: '2026-08-06 13:00:00' }
const normal: Rule = {
  kind: 'normal', label: '3 日异动', days: 2, threshold: 20, deviation: 19.2,
  trigger_price: 10.60, trigger_pct: 6, remaining_pct: 0.952, reachable: true, hit: false
}
const severe: Rule = {
  ...normal, kind: 'dev10', label: '10 日严重异动', days: 8, threshold: 100, deviation: 96.3,
  trigger_price: 10.80, trigger_pct: 8, remaining_pct: 2.857
}
const distant: Rule = {
  ...normal, kind: 'dev30', label: '30 日严重异动', days: 20, threshold: 200, deviation: 120,
  trigger_price: 14.31, trigger_pct: 43.1, remaining_pct: 36.286, reachable: false
}
const stock: Stock = {
  code: '600001', name: '示例甲', board_label: '沪市主板', benchmark: '上证A指',
  index_pct: 0.41, price: 10.50, preclose: 10, pct_chg: 5, limit_price: 11, events: 2,
  rules: [distant, normal, severe]
}
const sample: Monitor = {
  mode: 'current', source: 'intraday', base_date: '2026-08-05', target_date: '2026-08-06',
  ts: props.marketTs, scanned: 100, warnings: [],
  rows: [stock, {
    ...stock, code: '000002', name: '示例乙', board_label: '深市主板',
    rules: [{ ...normal, remaining_pct: 0, trigger_price: 10.49, trigger_pct: 4.9, hit: true }]
  }]
}

beforeEach(() => { vi.useFakeTimers() })
afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  vi.useRealTimers()
})

it('先列出触线股。筛选严重异动时改用对应门槛，展开显示所有规则，股票名跳转到个股', async () => {
  const mock = vi.spyOn(api, 'get').mockResolvedValue(sample)
  const view = render(Anomaly, { props })
  await vi.advanceTimersByTimeAsync(0)
  expect(mock.mock.calls[0][0]).toBe('/api/anomaly/monitor?mode=auto')
  const table = within(screen.getByRole('table', { name: '上涨异动测算' }))
  expect(table.getAllByRole('row')[1].textContent).toContain('示例乙')
  expect(table.getByText('+0.95%')).toBeTruthy()
  expect(table.getByText('+6.00%')).toBeTruthy()
  await fireEvent.click(screen.getByRole('button', { name: /严重异动/ }))
  expect(screen.queryByText('示例乙')).toBeNull()
  expect(table.getByText('+2.86%')).toBeTruthy()
  expect(table.getByText('10.80')).toBeTruthy()
  await fireEvent.click(screen.getByRole('button', { name: '查看示例甲测算明细' }))
  const details = within(screen.getByRole('table', { name: '600001各规则触发价' }))
  expect(details.getByText('取 8 个交易日')).toBeTruthy()
  expect(details.getByText('超涨停价')).toBeTruthy()
  expect(details.getByText('14.31')).toBeTruthy()
  await fireEvent.click(screen.getByText('示例甲'))
  expect(view.emitted()['open-stock']).toEqual([[{ code: '600001', name: '示例甲' }]])
  await fireEvent.click(screen.getByRole('button', { name: /已达线/ }))
  expect(screen.queryByText('示例甲')).toBeNull()
  expect(screen.getByText('示例乙')).toBeTruthy()
})

it('搜索可查看涨停也无法达到的股票，恢复全市场后可筛选板块', async () => {
  const mock = vi.spyOn(api, 'get').mockResolvedValue(sample)
    .mockResolvedValueOnce({ ...sample, rows: [{ ...stock, rules: [distant] }] })
  render(Anomaly, { props: { ...props, initialCode: '600001' } })
  await vi.advanceTimersByTimeAsync(0)
  expect(mock.mock.calls[0][0]).toContain('&q=600001')
  expect(screen.getByText('超涨停价')).toBeTruthy()
  await fireEvent.update(screen.getByLabelText('代码或简称'), '')
  await vi.advanceTimersByTimeAsync(0)
  expect(mock.mock.calls[1][0]).toBe('/api/anomaly/monitor?mode=auto')
  await fireEvent.update(screen.getByLabelText('板块'), '深市主板')
  expect(screen.queryByText('示例甲')).toBeNull()
  expect(screen.getByText('示例乙')).toBeTruthy()
  await fireEvent.update(screen.getByLabelText('代码或简称'), '示例甲')
  await vi.advanceTimersByTimeAsync(350)
  expect(mock.mock.calls[2][0]).toContain('&q=' + encodeURIComponent('示例甲'))
})

it('可假设基准涨幅并还原，过期请求不会盖住次日结果，日历不足不臆造日期', async () => {
  let release!: () => void
  const mock = vi.spyOn(api, 'get').mockResolvedValueOnce(sample)
    .mockResolvedValueOnce({ ...sample, rows: [] })
    .mockImplementationOnce(() => new Promise(resolve => { release = () => resolve(sample) }))
    .mockResolvedValue({ ...sample, mode: 'next', source: 'daily', target_date: '', ts: '', rows: [] })
  render(Anomaly, { props })
  await vi.advanceTimersByTimeAsync(0)
  await fireEvent.update(screen.getByRole('spinbutton'), '-0.5')
  await fireEvent.click(screen.getByText('重算'))
  await vi.advanceTimersByTimeAsync(0)
  expect(mock.mock.calls[1][0]).toContain('index_pct=-0.5')
  expect(screen.getByText(/假设各基准指数涨幅为 -0.50%/)).toBeTruthy()
  await fireEvent.click(screen.getByText('恢复默认'))
  expect(mock.mock.calls[2][0]).not.toContain('index_pct')
  await fireEvent.click(screen.getByText('次日测算'))
  release()
  await vi.advanceTimersByTimeAsync(0)
  expect(mock.mock.calls[3][0]).toContain('mode=next')
  expect(screen.queryByText('示例甲')).toBeNull()
  expect(screen.getByText(/下一交易日/)).toBeTruthy()
})

it('历史指数可一键补齐，新快照触发刷新，失败保留原行情', async () => {
  const mock = vi.spyOn(api, 'get')
    .mockResolvedValueOnce({ ...sample, rows: [], warnings: ['指数不全'], missing_indices: ['sh000002'] })
    .mockResolvedValueOnce(sample)
    .mockRejectedValue(new Error('行情读取失败'))
  const sync = vi.spyOn(api, 'post').mockRejectedValueOnce(new Error('指数暂不可用')).mockResolvedValue({})
  const view = render(Anomaly, { props })
  await vi.advanceTimersByTimeAsync(0)
  await fireEvent.click(screen.getByText('补齐基准指数'))
  expect(screen.getByText('指数暂不可用')).toBeTruthy()
  await fireEvent.click(screen.getByText('补齐基准指数'))
  await vi.advanceTimersByTimeAsync(0)
  expect(sync).toHaveBeenCalledWith('/api/anomaly/benchmarks')
  expect(screen.queryByText('指数不全')).toBeNull()
  await view.rerender({ marketTs: '2026-08-06 13:03:00' })
  await vi.advanceTimersByTimeAsync(0)
  expect(mock).toHaveBeenCalledTimes(3)
  expect(screen.getByRole('alert').textContent).toContain('刷新失败')
  expect(screen.getByText('示例甲')).toBeTruthy()
})

it('普通异动达线后，待触线显示仍可达的严重门槛。基准晚到时自动重试', async () => {
  const mock = vi.spyOn(api, 'get').mockResolvedValue({
    ...sample, pending_indices: true,
    rows: [{ ...stock, rules: [{ ...normal, remaining_pct: 0, hit: true }, severe, distant] }, sample.rows[1]]
  })
  render(Anomaly, { props })
  await vi.advanceTimersByTimeAsync(0)
  await fireEvent.click(screen.getByRole('button', { name: /待触线/ }))
  expect(screen.getByText('+2.86%')).toBeTruthy()
  expect(screen.queryByText('示例乙')).toBeNull()
  await vi.advanceTimersByTimeAsync(60_000)
  expect(mock).toHaveBeenCalledTimes(2)
})
