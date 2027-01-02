export type Mode = 'ladder' | 'change'
export type BoardSort = 'ladder' | 'seal_asc' | 'seal_desc' | 'change'
export type Scope = 'concepts' | 'reports'
export interface Job {
  status: 'idle' | 'running' | 'done' | 'cancelled' | 'failed'
  scope?: Scope
  error?: string
  stopping?: boolean
  done?: number
  total?: number
  failed?: number
  empty?: number
}

export interface Summary {
  status: 'matched' | 'unverified' | 'unmatched' | 'empty' | 'conflict'
  report_date: string | null
  revenue_pct: number | null
  name?: string
  stale?: boolean
  has_related?: boolean
}

export interface Leader {
  code: string
  name: string
  pct_chg: number
  boards: number
  amount: number | null
  seal_amount: number | null
  first_seal_time?: string | null
  last_seal_time?: string | null
  concept_reason: string
  business: Summary | null
}

export interface Board {
  theme_code: string
  theme_name: string
  kind: 'industry' | 'concept'
  category?: string
  member_count: number
  zt_count: number
  as_of: string
  is_active: boolean
  leaders: Leader[]
}

export interface CategoryGroup {
  key: string
  label: string
  boards: Board[]
  maxBoards: number
  maxZtCount: number
  totalZt: number
  isStyle: boolean
}

export interface Ranking {
  date: string
  closed: string
  min_list_days: number
  mode: Mode
  boards: Board[]
  sync: Job
}

export interface Report {
  report_date: string
  announced_at: string | null
  total_revenue: number | null
  match: Pick<Summary, 'status' | 'revenue_pct'> & { index: number | null; related: number[] }
  items: {
    dimension: 'industry' | 'product'
    name: string
    revenue: number | null
    revenue_pct: number | null
  }[]
}

export interface Company {
  fetched_at: string
  source_url: string
  summary: Summary
  reports: Report[]
}

export const missingLabels = {
  unverified: '口径待核',
  conflict: '分项冲突',
  unmatched: '未匹配',
  empty: '暂无分项'
}

export function change(n: number) {
  return (n > 0 ? '+' : '') + n.toFixed(2) + '%'
}

export function ratio(value: number | null) {
  if (value === null) return '—'
  if (value > 0 && value < 0.005) return '<0.01%'
  return value.toFixed(2) + '%'
}

export function businessLabel(item: Summary | null) {
  if (!item) return '待查询'
  if (item.status === 'unmatched' && item.has_related) return '有相关分项'
  return item.status === 'matched' ? ratio(item.revenue_pct) : missingLabels[item.status]
}

export function ladder(boards: number) {
  return boards > 1 ? boards + ' 连板' : boards ? '首板' : '—'
}

export function sealValue(value?: string | null): string | null {
  const text = value?.trim()
  return text ? text : null
}

export function sealTimeLabel(value?: string | null): string {
  return sealValue(value) ?? '—'
}

function compareDescNullsLast(a: number | null, b: number | null): number {
  if (a === b) return 0
  if (a === null) return 1
  if (b === null) return -1
  return b - a
}

function compareSealTime(a: string | null, b: string | null, desc = false): number {
  if (a === b) return 0
  if (a === null) return 1
  if (b === null) return -1
  return desc ? b.localeCompare(a) : a.localeCompare(b)
}

export function sortBoardLeaders(leaders: Leader[], sort: BoardSort): Leader[] {
  return [...leaders].sort((a, b) => {
    if (sort === 'change') {
      return (b.pct_chg - a.pct_chg)
        || compareDescNullsLast(a.amount, b.amount)
        || a.code.localeCompare(b.code)
    }
    const aZt = a.boards > 0
    const bZt = b.boards > 0
    if (sort === 'seal_asc' || sort === 'seal_desc') {
      if (aZt !== bZt) return aZt ? -1 : 1
      if (aZt) {
        return compareSealTime(sealValue(a.first_seal_time), sealValue(b.first_seal_time), sort === 'seal_desc')
          || (b.boards - a.boards)
          || compareDescNullsLast(a.seal_amount, b.seal_amount)
          || compareDescNullsLast(a.amount, b.amount)
          || a.code.localeCompare(b.code)
      }
      return (b.pct_chg - a.pct_chg)
        || compareDescNullsLast(a.amount, b.amount)
        || a.code.localeCompare(b.code)
    }
    if (b.boards !== a.boards) return b.boards - a.boards
    if (aZt) {
      return compareSealTime(sealValue(a.first_seal_time), sealValue(b.first_seal_time), false)
        || compareDescNullsLast(a.seal_amount, b.seal_amount)
        || compareDescNullsLast(a.amount, b.amount)
        || a.code.localeCompare(b.code)
    }
    return (b.pct_chg - a.pct_chg)
      || compareDescNullsLast(a.amount, b.amount)
      || a.code.localeCompare(b.code)
  })
}

export const STYLE_CATEGORIES = new Set(['市场风格', '其他'])

export function boardCategory(board: Board): string {
  return board.category?.trim() || '其他'
}

export function groupBoardsByCategory(boards: Board[], mode: Mode): CategoryGroup[] {
  const buckets = new Map<string, { order: number; boards: Board[] }>()
  boards.forEach((board, index) => {
    const key = boardCategory(board)
    const bucket = buckets.get(key)
    if (bucket) bucket.boards.push(board)
    else buckets.set(key, { order: index, boards: [board] })
  })

  const rankOf = (key: string) => (key === '其他' ? 2 : STYLE_CATEGORIES.has(key) ? 1 : 0)

  const groups = Array.from(buckets.entries()).map(([key, { order, boards: items }]) => {
    const indexed = items.map((board, idx) => ({ board, idx }))
    indexed.sort((a, b) => {
      const aTop = a.board.leaders[0]
      const bTop = b.board.leaders[0]
      if (mode === 'change') {
        return ((bTop?.pct_chg ?? 0) - (aTop?.pct_chg ?? 0))
          || (b.board.zt_count - a.board.zt_count)
          || (a.idx - b.idx)
      }
      return ((bTop?.boards ?? 0) - (aTop?.boards ?? 0))
        || compareSealTime(sealValue(aTop?.first_seal_time), sealValue(bTop?.first_seal_time), false)
        || (b.board.zt_count - a.board.zt_count)
        || compareDescNullsLast(aTop?.seal_amount ?? null, bTop?.seal_amount ?? null)
        || ((bTop?.pct_chg ?? 0) - (aTop?.pct_chg ?? 0))
        || (a.idx - b.idx)
    })
    const sortedBoards = indexed.map(item => item.board)
    const maxBoards = sortedBoards.reduce((max, b) => Math.max(max, b.leaders[0]?.boards ?? 0), 0)
    const maxZtCount = sortedBoards.reduce((max, b) => Math.max(max, b.zt_count), 0)
    const totalZt = sortedBoards.reduce((sum, b) => sum + b.zt_count, 0)
    return {
      order,
      group: {
        key,
        label: key,
        boards: sortedBoards,
        maxBoards,
        maxZtCount,
        totalZt,
        isStyle: STYLE_CATEGORIES.has(key)
      } satisfies CategoryGroup
    }
  })

  groups.sort((a, b) => {
    const tierDiff = rankOf(a.group.key) - rankOf(b.group.key)
    if (tierDiff !== 0) return tierDiff
    const aLead = a.group.boards[0]?.leaders[0]
    const bLead = b.group.boards[0]?.leaders[0]
    if (mode === 'change') {
      return ((bLead?.pct_chg ?? 0) - (aLead?.pct_chg ?? 0))
        || (b.group.totalZt - a.group.totalZt)
        || (a.order - b.order)
    }
    return (b.group.maxBoards - a.group.maxBoards)
      || compareSealTime(sealValue(aLead?.first_seal_time), sealValue(bLead?.first_seal_time), false)
      || (b.group.maxZtCount - a.group.maxZtCount)
      || (b.group.totalZt - a.group.totalZt)
      || (b.group.boards.length - a.group.boards.length)
      || (a.order - b.order)
  })

  return groups.map(item => item.group)
}

export function message(error: unknown) {
  return error instanceof Error ? error.message : '服务暂不可用，请稍后重试'
}
