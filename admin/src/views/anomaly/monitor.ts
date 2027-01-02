import { signed } from '../../format'

export interface Rule {
  kind: 'normal' | 'repeat' | 'dev10' | 'dev30'
  label: string
  days: number
  threshold: number
  deviation: number
  trigger_price: number
  trigger_pct: number
  remaining_pct: number
  reachable: boolean
  hit: boolean
}

export interface Stock {
  code: string
  name: string
  board_label: string
  benchmark: string
  index_pct: number
  price: number
  preclose: number
  pct_chg: number
  limit_price: number
  events: number
  rules: Rule[]
}

export interface Monitor {
  mode: 'current' | 'next'
  source: 'intraday' | 'daily'
  base_date: string
  target_date: string
  ts: string
  scanned: number
  warnings: string[]
  missing_indices?: string[]
  pending_indices?: boolean
  rows: Stock[]
}

export type Filter = 'all' | 'pending' | 'severe' | 'hit'
export interface Match { stock: Stock; rule: Rule }

// 切换筛选时重新选最先可达的规则。普通与严重同时到线时，优先提示严重异动。
function compare(a: Rule, b: Rule) {
  return Number(b.reachable) - Number(a.reachable)
    || a.remaining_pct - b.remaining_pct
    || Number(a.kind === 'normal') - Number(b.kind === 'normal')
    || a.trigger_pct - b.trigger_pct
}

export function matches(rows: Stock[], filter: Filter, searching: boolean): Match[] {
  return rows.flatMap(stock => {
    const rules = stock.rules.filter(rule => {
      if (filter === 'pending') return rule.reachable && !rule.hit
      if (filter === 'hit') return rule.hit
      if (filter === 'severe') return rule.kind !== 'normal' && rule.reachable
      return rule.reachable || searching
    })
    const rule = rules.sort(compare)[0]
    return rule ? [{ stock, rule }] : []
  }).sort((a, b) => compare(a.rule, b.rule) || a.stock.code.localeCompare(b.stock.code))
}

export function pct(n: number) {
  if (n !== 0 && Math.abs(n) < 0.005) return n > 0 ? '<0.01%' : '>-0.01%'
  return signed(n) + '%'
}
