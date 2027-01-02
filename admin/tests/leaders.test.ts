// @vitest-environment happy-dom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/vue'
import { afterEach, expect, it, vi } from 'vitest'
import { api } from '@/api'
import Leaders from '@/views/leaders/index.vue'
import {
  businessLabel, groupBoardsByCategory, sortBoardLeaders,
  type Board, type Company, type Leader, type Ranking, type Summary
} from '@/views/leaders/types'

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

it('按行业领域大类归类并按最高连板倒序，支持大类筛选、单独折叠与全部折叠', async () => {
  const makeBoard = (code: string, name: string, category: string, boards: number, ztCount: number): Board => ({
    theme_code: code, theme_name: name, kind: code.startsWith('IND_') ? 'industry' : 'concept',
    category, as_of: '', member_count: 20, zt_count: ztCount, is_active: true,
    leaders: [{ ...leader(name + '龙头', '00000' + boards), boards, first_seal_time: '09:30:00' }]
  })
  const grouped = [
    makeBoard('BK_MED', '创新药', '医药医疗', 1, 2),
    makeBoard('BK_STYLE', '融资融券', '市场风格', 3, 20),
    makeBoard('BK_CHEM', '氟化工', '化工/材料', 2, 4),
    makeBoard('IND_AI', '软件开发', '科技/AI', 3, 10)
  ]
  vi.spyOn(api, 'get').mockResolvedValueOnce(ranking(grouped))
    .mockResolvedValue(business('软件开发'))
  const view = render(Leaders)
  await screen.findAllByRole('button', { name: /科技\/AI/ })

  const groupLabels = () =>
    Array.from(view.container.querySelectorAll('.group-header strong'))
      .map(el => el.textContent?.trim())
  expect(groupLabels()).toEqual(['科技/AI', '化工/材料', '医药医疗', '市场风格'])

  const chemHeader = Array.from(view.container.querySelectorAll('.group-header'))
    .find(el => el.textContent?.includes('化工/材料')) as HTMLButtonElement
  await fireEvent.click(chemHeader)
  expect(chemHeader.getAttribute('aria-expanded')).toBe('false')
  expect(screen.queryByText('氟化工')).toBeNull()

  await fireEvent.click(screen.getByRole('button', { name: '全部折叠' }))
  expect(view.container.querySelectorAll('.listing .pick')).toHaveLength(0)
  await fireEvent.click(screen.getByRole('button', { name: '全部展开' }))
  expect(screen.getByText('氟化工')).toBeTruthy()

  const chemPill = Array.from(view.container.querySelectorAll('.cat-pill'))
    .find(el => el.textContent?.includes('化工/材料')) as HTMLButtonElement
  await fireEvent.click(chemPill)
  expect(groupLabels()).toEqual(['化工/材料'])
  expect(screen.queryByText('创新药')).toBeNull()
})

it('groupBoardsByCategory 按模式排序大类且市场风格殿后', () => {
  const b = (code: string, category: string, boards: number, pct: number, zt: number, seal: string | null = null): Board => ({
    theme_code: code, theme_name: code, kind: 'concept', category, as_of: '', member_count: 10,
    zt_count: zt, is_active: true,
    leaders: [{ code: '000001', name: code, boards, pct_chg: pct, amount: 100, seal_amount: null, first_seal_time: seal, business: null, concept_reason: '' }]
  })
  const input = [
    b('style3', '市场风格', 3, 10, 50, '09:25:00'),
    b('other4', '其他', 4, 10, 1, '09:25:00'),
    b('med1', '医药医疗', 1, 20, 3, '09:30:00'),
    b('tech3', '科技/AI', 3, 10, 8, '09:35:00'),
    b('auto3', '汽车', 3, 10, 4, '09:25:00')
  ]
  expect(groupBoardsByCategory(input, 'ladder').map(g => g.key))
    .toEqual(['汽车', '科技/AI', '医药医疗', '市场风格', '其他'])
  expect(groupBoardsByCategory(input, 'change').map(g => g.key))
    .toEqual(['医药医疗', '科技/AI', '汽车', '市场风格', '其他'])
})

it('板块内支持默认连板倒序与按涨停时间最早/最晚重排，并展示开板回封时间', async () => {
  const s3Late: Leader = {
    code: '000003', name: '三板晚', boards: 3, pct_chg: 10, amount: 30000, seal_amount: 500,
    first_seal_time: '10:30:00', last_seal_time: '11:05:12', business: null, concept_reason: ''
  }
  const s1Early: Leader = {
    code: '000001', name: '首板早', boards: 1, pct_chg: 10, amount: 20000, seal_amount: 200,
    first_seal_time: '09:25:00', last_seal_time: '09:25:00', business: null, concept_reason: ''
  }
  const s1NoTime: Leader = {
    code: '000004', name: '首板无时间', boards: 1, pct_chg: 10, amount: 15000, seal_amount: 100,
    first_seal_time: null, last_seal_time: null, business: null, concept_reason: ''
  }
  const nonZt: Leader = {
    code: '000005', name: '未涨停', boards: 0, pct_chg: 6.5, amount: 50000, seal_amount: null,
    first_seal_time: null, last_seal_time: null, business: null, concept_reason: ''
  }
  const multiBoard: Board = {
    ...industry, zt_count: 3, member_count: 10,
    leaders: [s3Late, s1Early, s1NoTime, nonZt]
  }
  vi.spyOn(api, 'get').mockResolvedValueOnce(ranking([multiBoard]))
    .mockResolvedValue(business('电子产品'))
  const view = render(Leaders)
  await screen.findAllByText('三板晚')

  const rowOrder = () =>
    Array.from(view.container.querySelectorAll('.candidate strong'))
      .map(el => el.textContent?.trim())

  expect(rowOrder()).toEqual(['三板晚', '首板早', '首板无时间', '未涨停'])
  expect(screen.getByText('末 11:05:12')).toBeTruthy()
  expect(screen.getByText(/开板回封/)).toBeTruthy()

  await fireEvent.click(screen.getByRole('button', { name: '涨停最早' }))
  expect(rowOrder()).toEqual(['首板早', '三板晚', '首板无时间', '未涨停'])

  await fireEvent.click(screen.getByRole('button', { name: '涨停最晚' }))
  expect(rowOrder()).toEqual(['三板晚', '首板早', '首板无时间', '未涨停'])

  await fireEvent.click(screen.getByRole('button', { name: '连板倒序' }))
  expect(rowOrder()).toEqual(['三板晚', '首板早', '首板无时间', '未涨停'])
})

it('sortBoardLeaders 在无时间、同时间回退封单额与无涨停场景下排序稳定', () => {
  const a: Leader = {
    code: '000001', name: '甲', boards: 2, pct_chg: 10, amount: 100, seal_amount: 10,
    first_seal_time: '09:30:00', business: null, concept_reason: ''
  }
  const b: Leader = {
    code: '000002', name: '乙', boards: 2, pct_chg: 10, amount: 200, seal_amount: 50,
    first_seal_time: '09:30:00', business: null, concept_reason: ''
  }
  const c: Leader = {
    code: '000003', name: '丙', boards: 3, pct_chg: 10, amount: 300, seal_amount: 5,
    first_seal_time: null, business: null, concept_reason: ''
  }
  const d: Leader = {
    code: '000004', name: '丁', boards: 0, pct_chg: 5, amount: 400, seal_amount: null,
    first_seal_time: null, business: null, concept_reason: ''
  }
  const e: Leader = {
    code: '000005', name: '戊', boards: 0, pct_chg: 8, amount: 100, seal_amount: null,
    first_seal_time: null, business: null, concept_reason: ''
  }
  const input = [d, a, e, c, b]
  expect(sortBoardLeaders(input, 'ladder').map(x => x.code)).toEqual(['000003', '000002', '000001', '000005', '000004'])
  expect(sortBoardLeaders(input, 'seal_asc').map(x => x.code)).toEqual(['000002', '000001', '000003', '000005', '000004'])
  expect(sortBoardLeaders(input, 'seal_desc').map(x => x.code)).toEqual(['000002', '000001', '000003', '000005', '000004'])
  expect(sortBoardLeaders(input, 'change').map(x => x.code)).toEqual(['000003', '000002', '000001', '000005', '000004'])
  expect(input.map(x => x.code)).toEqual(['000004', '000001', '000005', '000003', '000002'])
})
