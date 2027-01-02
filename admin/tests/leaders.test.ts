// @vitest-environment happy-dom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/vue'
import { afterEach, expect, it, vi } from 'vitest'
import { api } from '@/api'
import Leaders from '@/views/leaders/index.vue'
import { businessLabel, type Board, type Company, type Leader, type Ranking, type Summary } from '@/views/leaders/types'

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

function leader(name: string, code: string, business: Summary | null = null): Leader {
  return { code, name, boards: 1, pct_chg: 10, amount: 30000, seal_amount: null, business, concept_reason: '' }
}
const first: Summary = { status: 'matched', report_date: '2025-12-31', revenue_pct: 25 }
const a = leader('甲公司', '000001', first)
const b = leader('乙公司', '600002')
const industry: Board = {
  theme_code: 'IND', theme_name: '电子产品', kind: 'industry', as_of: '', member_count: 20, zt_count: 2,
  is_active: true, leaders: [a, b]
}
const concept: Board = {
  ...industry, theme_code: 'BK1234', theme_name: '无人机', kind: 'concept',
  leaders: [{ ...a, concept_reason: '正在研发飞控系统', business: null }]
}
function ranking(boards: Board[] = [industry, concept]): Ranking {
  return structuredClone({ boards, date: '2026-08-04', closed: '2026-08-04', mode: 'ladder', min_list_days: 20, sync: { status: 'idle' } })
}
function business(product: string, matched = true): Company {
  return {
    fetched_at: '2026-08-04', source_url: 'https://example.org',
    summary: matched ? first : { ...first, status: 'unmatched', revenue_pct: null },
    reports: ['2025-12-31', '2025-06-30'].map((report_date, i) => ({
      report_date, announced_at: null, total_revenue: 100,
      items: [{ name: product, dimension: 'product', revenue: 25 + i, revenue_pct: 25 + i }],
      match: { status: matched ? 'matched' : 'unmatched', index: matched ? 0 : null, related: [], revenue_pct: matched ? 25 + i : null }
    }))
  }
}

it('旧版后端返回 404 时提示原因，重试后按链接筛选有占比的榜首', async () => {
  vi.spyOn(api, 'get').mockRejectedValueOnce(Object.assign(Error('Not Found'), { status: 404 }))
    .mockResolvedValueOnce(ranking()).mockResolvedValueOnce(business('电子产品'))
  render(Leaders, { props: { matchedOnly: true } })
  expect((await screen.findByRole('alert')).textContent).toContain('后端没有提供「找龙头」接口')
  await fireEvent.click(screen.getByText('重试'))
  expect(await screen.findByText(/分项收入 25元/)).toBeTruthy()
  expect(screen.queryByText('无人机')).toBeNull()
  expect(screen.queryByRole('alert')).toBeNull()
})

it('同股切换板块不沿用上一个占比，列表始终显示最新一期', async () => {
  vi.spyOn(api, 'get').mockResolvedValueOnce(ranking())
    .mockResolvedValueOnce(business('电子产品')).mockResolvedValueOnce(business('电子产品', false))
  render(Leaders)
  const select = await screen.findByLabelText('报告期')
  await fireEvent.update(select, '1')
  expect(screen.getByText(/分项收入 26元/)).toBeTruthy()
  expect(screen.getAllByText('25.00%').length).toBeGreaterThan(0)
  await fireEvent.click(screen.getByText('无人机'))
  expect(await screen.findByText(/未匹配到「无人机」/)).toBeTruthy()
  expect(screen.queryByText(/分项收入 26元/)).toBeNull()
  expect(screen.getByText('正在研发飞控系统')).toBeTruthy()
  await fireEvent.click(screen.getByLabelText('榜首有占比'))
  expect(screen.queryByText('无人机')).toBeNull()
})

it('搜索前三名时忽略上一只个股的慢响应，可跳转至当前股票行情', async () => {
  let release!: (result: Company) => void
  const get = vi.spyOn(api, 'get').mockResolvedValueOnce(ranking())
    .mockImplementationOnce(() => new Promise<Company>(resolve => { release = resolve }))
    .mockResolvedValueOnce(business('乙公司产品', false))
  const view = render(Leaders)
  await fireEvent.update(await screen.findByLabelText('搜索板块或前三名'), '600002')
  expect(await screen.findByText('乙公司产品')).toBeTruthy()
  release(business('甲公司产品'))
  await waitFor(() => expect(get.mock.calls[1][1]?.aborted).toBe(true))
  expect(screen.queryByText('甲公司产品')).toBeNull()
  await fireEvent.click(screen.getByText(/查看 乙公司 行情/))
  expect(view.emitted('open-stock')).toEqual([[{ name: '乙公司', code: '600002' }]])
})

it('同步失败保留排名，可单独重试财报，未核实的数据不显示为零', async () => {
  vi.spyOn(api, 'get').mockResolvedValueOnce(ranking([industry]))
    .mockRejectedValueOnce(Error('获取分项失败')).mockResolvedValueOnce(business('电子产品'))
  render(Leaders)
  expect(await screen.findByText(/获取分项失败/)).toBeTruthy()
  expect(screen.getByText(/暂无概念成分/)).toBeTruthy()
  await fireEvent.click(screen.getByText('重试'))
  expect(await screen.findByText(/分项收入 25元/)).toBeTruthy()
  expect(businessLabel({ ...first, revenue_pct: 0 })).toBe('0.00%')
  expect(businessLabel({ ...first, status: 'unmatched', revenue_pct: null, has_related: true })).toBe('有相关分项')
})
