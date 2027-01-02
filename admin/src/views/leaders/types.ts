export type Mode = 'ladder' | 'change'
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
  concept_reason: string
  business: Summary | null
}

export interface Board {
  theme_code: string
  theme_name: string
  kind: 'industry' | 'concept'
  member_count: number
  zt_count: number
  as_of: string
  is_active: boolean
  leaders: Leader[]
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

export function message(error: unknown) {
  return error instanceof Error ? error.message : '服务暂不可用，请稍后重试'
}
