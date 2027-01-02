export type Period = 'daily' | 'multi'
export type Kind = 'alias' | 'seat' | 'stock'
export interface Subject { kind: Kind; subject: string; label: string }
export interface Mapping {
  seat: string
  alias: string
  source: string
  note: string
  valid_from: string | null
  valid_to: string | null
  enabled: boolean
  builtin: boolean
  edited: boolean
}
export interface Flow { buy: number; sell: number; net: number }
export interface Seat extends Flow {
  seat: string
  buy_rank: number | null
  sell_rank: number | null
  aliases: string[]
}
export interface Stock { code: string; name: string }
export interface BoardRow extends Flow, Stock {
  date: string
  period: Period
  reason: string
  pct_chg: number | null
  close: number | null
  seats: Seat[]
}
export interface SyncState {
  status: 'idle' | 'running' | 'done' | 'partial' | 'cancelled' | 'failed'
  stopping?: boolean
  date?: string
  completed?: number
  total?: number
  written?: number
  skipped?: number
  failed?: number
  errors?: {date: string; error: string}[]
  error?: string
}
export interface Board {
  hithink_configured?: boolean
  date: string
  closed: string
  calendar_start: string
  dates: string[]
  mappings: Mapping[]
  rows: BoardRow[]
  sync: SyncState
}
export interface Rank {
  subject: string
  label: string
  net: number
  appearances: number
  last_day: string
}
export interface Ranking { rows: Rank[]; expected: number; covered: number; missing: string[] }
export const horizons = ['ret1', 'ret3', 'ret5'] as const
type Horizon = typeof horizons[number]
interface Performance { count: number; mean: number | null; positive_pct: number | null }
export type EventRow = Flow & Stock & { date: string } & Record<Horizon, number | null>
export interface History {
  rows: EventRow[]
  as_of: string
  summary: Flow & Record<Horizon, Performance> & { appearances: number; days: number; stocks: number }
}

export function same(a: Subject, b: Subject) {
  return a.kind === b.kind && a.subject === b.subject
}

export function message(e: unknown) {
  return e instanceof Error ? e.message : '请求失败，请重试'
}

export type HithinkKind = 'all' | 'org' | 'hot_money'
export interface HithinkRow extends Stock {
  period: Period
  net: number | null
  trader: string
  rank: number | null
  net_rate: number | null
  limit_reason: string | null
  org_buy: number | null
  org_sell: number | null
}
export interface HithinkBoard {
  date: string
  kind: HithinkKind
  rows: HithinkRow[]
  skipped: number
  fetched_at: string
}
