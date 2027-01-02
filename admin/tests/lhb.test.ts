// @vitest-environment happy-dom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/vue'
import { afterEach, expect, it, vi } from 'vitest'
import { api } from '@/api'
import Lhb from '@/views/lhb/index.vue'
import type { Board, BoardRow, History, Mapping } from '@/views/lhb/types'

vi.mock('@/components/EChart.vue', () => ({ default: { template: '<div />' } }))

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  localStorage.clear()
})

const day = '2025-01-07'
const link: Mapping = {
  seat: '甲证券营业部', alias: '示例标签', source: 'https://example.com/', note: '参考关联', enabled: true,
  valid_from: null, valid_to: null, builtin: true, edited: false
}
const stock: BoardRow = {
  date: day, name: '示例股份', code: '000001', period: 'daily', pct_chg: 5, close: 10, buy: 20000,
  sell: 5000, net: 15000, reason: '单日换手', seats: [{
    seat: '甲证券营业部', buy_rank: 1, sell_rank: 2, buy: 10000, sell: 5000, net: 5000, aliases: ['示例标签']
  }]
}
const board: Board = {
  date: day, closed: day, dates: [day, '2025-01-06'], calendar_start: '2024-01-02', mappings: [link],
  rows: [stock, {...stock, period: 'multi', reason: '累计偏离'}], sync: { status: 'idle' }
}
const pending = { mean: null, positive_pct: null, count: 0 }
const history: History = {
  as_of: day, rows: [{...stock, date: '2025-01-06', ret1: 4, ret3: null, ret5: null}],
  summary: {
    appearances: 1, days: 1, stocks: 1, buy: 10000, sell: 5000, net: 5000,
    ret1: { count: 1, positive_pct: 100, mean: 4 }, ret3: pending, ret5: pending
  }
}

it('区分榜期并从游资标签追踪到历史披露，支持关注与方向筛选', async () => {
  const load = vi.spyOn(api, 'get').mockImplementation(async path => {
    if (path.startsWith('/api/lhb/history')) return history
    if (path.startsWith('/api/lhb/ranking')) {
      return { rows: [{ subject: link.alias, label: link.alias, appearances: 1, net: 5000, last_day: day }],
        expected: 2, covered: 2, missing: [] }
    }
    return board
  })
  render(Lhb)
  expect(await screen.findByText('单日换手')).toBeTruthy()
  expect(screen.queryByText('累计偏离')).toBeNull()
  await fireEvent.click(screen.getByText('多日榜'))
  expect(screen.getByText('累计偏离')).toBeTruthy()
  await fireEvent.click(screen.getByText('示例标签 ↗'))
  expect(await screen.findByText('100.0%')).toBeTruthy()
  expect(load.mock.calls.some(([url]) => url.includes('period=multi') && url.includes(encodeURIComponent(link.alias)))).toBe(true)
  await fireEvent.click(screen.getByLabelText('关注追踪对象'))
  expect(JSON.parse(localStorage.getItem('qd.lhb.watch.v1') || '[]')[0].subject).toBe(link.alias)
  await fireEvent.update(screen.getByLabelText('净买卖方向'), 'buy')
  await waitFor(() => expect(load.mock.calls.at(-1)?.[0]).toContain('direction=buy'))
  await fireEvent.click(await screen.findByTitle('回看当日席位'))
  expect(load).toHaveBeenLastCalledWith('/api/lhb/board?day=2025-01-06')
})

it('显示来源并可停用和重新编辑关联', async () => {
  vi.spyOn(api, 'get').mockResolvedValue(board)
  const put = vi.spyOn(api, 'put').mockResolvedValue({ok: true})
  render(Lhb)
  await fireEvent.click(await screen.findByText('关联依据'))
  expect(screen.getByText('查看来源 ↗').getAttribute('href')).toBe(link.source)
  await fireEvent.click(screen.getByText('停用'))
  expect(put).toHaveBeenLastCalledWith('/api/lhb/mapping', {...link, enabled: false})
  await fireEvent.click(screen.getByText('编辑'))
  await fireEvent.update(screen.getByLabelText('适用止日（可选）'), '2025-01-03')
  await fireEvent.click(screen.getByText('保存关联'))
  expect(put).toHaveBeenLastCalledWith('/api/lhb/mapping', {...link, valid_to: '2025-01-03'})
})

it('空库可回补并显示失败原因', async () => {
  vi.spyOn(api, 'get').mockResolvedValue({...board, dates: [], rows: []})
  const post = vi.spyOn(api, 'post').mockResolvedValue({
    status: 'failed', errors: [{date: day, error: '尚未披露'}], total: 1, failed: 1, completed: 1
  })
  render(Lhb)
  await fireEvent.click(await screen.findByText('选择同步区间'))
  await fireEvent.update(screen.getByLabelText('同步开始日期'), day)
  await fireEvent.click(screen.getByText('开始同步'))
  expect(post).toHaveBeenCalledWith('/api/lhb/sync', {start: day, end: day, force: false})
  expect(await screen.findByText(/2025-01-07 · 尚未披露/)).toBeTruthy()
})

it('榜单列出全部标签，按同股同榜期汇总净额，筛选时每股只计一次', async () => {
  const second = { ...stock, code: '000002', name: '另一只股票', net: 0 }
  const tagged = {
    ...stock,
    seats: [
      { ...stock.seats[0], aliases: ['示例标签', '量化常用'] },
      { seat: '乙营业部', buy_rank: null, sell_rank: 1, buy: 0, sell: 8000, net: -8000, aliases: ['量化常用'] }
    ]
  }
  vi.spyOn(api, 'get').mockResolvedValue({ ...board, rows: [tagged, second, board.rows[1]] })
  render(Lhb)
  expect(await screen.findByTitle('量化常用 · 净卖 3000')).toBeTruthy()
  expect(screen.getAllByTitle('示例标签 · 净买 5000')).toHaveLength(2)
  expect(screen.getByText('量化常用 · 1')).toBeTruthy()
  expect(screen.getByText('示例标签 · 2')).toBeTruthy()
  expect(screen.getByText('有席位对应多个标签，金额不可相加')).toBeTruthy()
  expect(screen.getByRole('button', { name: '量化常用 净卖 3000' })).toBeTruthy()
  const filter = screen.getByLabelText('筛选榜单') as HTMLSelectElement
  await fireEvent.update(filter, 'tag:量化常用')
  expect(screen.getByText('上榜股 · 1')).toBeTruthy()
  expect(screen.queryByText('另一只股票')).toBeNull()
  await fireEvent.click(screen.getByText('多日榜'))
  expect(filter.value).toBe('all')
  expect(screen.getByText('累计偏离')).toBeTruthy()
  expect(screen.queryByText('量化常用 · 1')).toBeNull()
})

it('按披露行统计机构、股通与关联席位，净卖可单独筛选，缺席不视为持平', async () => {
  const mixed = { ...stock, seats: [
    { ...stock.seats[0], aliases: ['标签甲', '标签乙'] },
    { ...stock.seats[0], seat: '机构专用', aliases: [], buy_rank: 2, sell_rank: 1, net: -8000 },
    { ...stock.seats[0], seat: '机构专用', aliases: [], buy_rank: 3, sell_rank: null, net: 1000 },
    { ...stock.seats[0], seat: '深股通专用', aliases: [], buy_rank: 4, sell_rank: null, net: 9000 }
  ] }
  vi.spyOn(api, 'get').mockResolvedValue({ ...board, rows: [mixed, { ...stock, code: '000002', name: '另一只' }] })
  const { container } = render(Lhb)
  await screen.findByText('单日换手')
  await fireEvent.click(container.querySelectorAll('.channel-bar button')[1])
  expect(screen.getByText('上榜股 · 1')).toBeTruthy()
  expect(container.querySelector('.list .net')?.textContent).toBe('-7000')
  expect(container.querySelectorAll('.matched')).toHaveLength(2)
  await fireEvent.click(screen.getByText('净卖 1'))
  expect(screen.queryByText('另一只')).toBeNull()
  await fireEvent.click(screen.getByRole('button', { name: '关联席位' }))
  expect(container.querySelector('.list .net')?.textContent).toBe('5000')
  await fireEvent.click(screen.getByText('资金对照'))
  await fireEvent.update(screen.getByLabelText('资金对照筛选'), 'opposed')
  expect(screen.getByText('股票 · 1')).toBeTruthy()
  expect(screen.queryByText('另一只 ↗')).toBeNull()
  await fireEvent.click(screen.getByText('示例股份 ↗'))
  expect(await screen.findByText('单日换手')).toBeTruthy()
})

it('只按需查询同花顺，在同一天切换榜期时复用结果，换日清除结果', async () => {
  const load = vi.spyOn(api, 'get').mockImplementation(async path => {
    if (path.startsWith('/api/lhb/hithink')) return { date: day, kind: 'all', skipped: 0,
      fetched_at: day + 'T19:00:00+08:00', rows: [
        { ...stock, trader: '', net: 15500, net_rate: 0.15, limit_reason: '示例原因' },
        { ...stock, trader: '', period: 'multi', net: 19000, net_rate: null, limit_reason: '三日原因' }
      ] }
    return { ...board, date: path.includes('01-06') ? '2025-01-06' : day, hithink_configured: true }
  })
  render(Lhb)
  await screen.findByText('单日换手')
  await fireEvent.click(screen.getByText('资金对照'))
  expect(load).toHaveBeenCalledTimes(1)
  await fireEvent.click(screen.getByText('查询同花顺'))
  expect(load).toHaveBeenLastCalledWith('/api/lhb/hithink?day=2025-01-07&kind=all')
  expect(await screen.findByText('15.00% · 示例原因')).toBeTruthy()
  expect(screen.getByText('500')).toBeTruthy()
  await fireEvent.click(screen.getByText('多日榜'))
  expect(screen.getByText(/三日原因/)).toBeTruthy()
  expect(screen.queryByText(/示例原因/)).toBeNull()
  expect(load).toHaveBeenCalledTimes(2)
  await fireEvent.update(screen.getByLabelText('对照日期'), '2025-01-06')
  await waitFor(() => expect(screen.queryByText(/三日原因/)).toBeNull())
  expect(screen.getByText('查询同花顺')).toBeTruthy()
})

it('游资榜保留同股多名游资，不合并到席位标签，刷新失败保留上次结果', async () => {
  const lookup = vi.spyOn(api, 'get').mockResolvedValue({ ...board, hithink_configured: true })
  render(Lhb)
  await screen.findByText('单日换手')
  await fireEvent.click(screen.getByText('资金对照'))
  await fireEvent.update(screen.getByLabelText('同花顺榜单'), 'hot_money')
  lookup.mockResolvedValueOnce({ date: day, kind: 'hot_money', skipped: 0, fetched_at: day + 'T19:00:00+08:00',
    rows: [{ ...stock, trader: '甲游资', net: 300 }, { ...stock, trader: '乙游资', net: -200 }] })
  await fireEvent.click(screen.getByText('查询同花顺'))
  expect(await screen.findByText('甲游资')).toBeTruthy()
  expect(screen.getByText('乙游资')).toBeTruthy()
  expect(screen.getByText('股票 · 1')).toBeTruthy()
  expect(screen.queryByText('差额')).toBeNull()
  lookup.mockRejectedValueOnce(new Error('今日额度已用完'))
  await fireEvent.click(screen.getByText('重新查询同花顺'))
  expect(await screen.findByText(/保留上次查询结果/)).toBeTruthy()
  expect(screen.getByText('甲游资')).toBeTruthy()
  expect(screen.getByText('乙游资')).toBeTruthy()
})
