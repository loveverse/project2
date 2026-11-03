export const STAGE_COLORS: Record<string, string> = {
  冰点: '#94a3b8',
  修复: '#60a5fa',
  启动: '#22d3ee',
  发酵: '#f97316',
  高潮: '#ef4444',
  分歧: '#eab308',
  退潮: '#22c55e',
  混沌: '#a855f7'
}

export function stageColor(stage?: string) {
  return STAGE_COLORS[stage || ''] || '#a855f7'
}

export function num(value: any, digits = 0) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return '-'
  return Number(value).toLocaleString('zh-CN', { maximumFractionDigits: digits })
}

export function pct(value: any, digits = 1) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return '-'
  return `${(Number(value) * 100).toFixed(digits)}%`
}

export function pctNum(value: any, digits = 1) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return '-'
  return `${Number(value).toFixed(digits)}%`
}

export function signed(value: any, digits = 2) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return '-'
  const n = Number(value)
  return `${n > 0 ? '+' : ''}${n.toFixed(digits)}`
}

export function money(value: any) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return '-'
  const n = Number(value)
  if (Math.abs(n) >= 1e8) return `${(n / 1e8).toFixed(2)}亿`
  if (Math.abs(n) >= 1e4) return `${(n / 1e4).toFixed(1)}万`
  return n.toFixed(0)
}

export function gradeClass(grade?: string) {
  if (grade === '核心') return 'badge danger'
  if (grade === '备选') return 'badge warn'
  return 'badge muted'
}

export function actionClass(action?: string) {
  if (action === 'direct_buy') return 'badge danger'
  if (action === 'wait') return 'badge warn'
  if (action === 'cancel') return 'badge muted'
  if (action === 'STOP' || action === 'EXIT') return 'badge danger'
  if (action === 'REDUCE') return 'badge warn'
  if (action === 'ADD') return 'badge success'
  return 'badge muted'
}

export function actionLabel(action?: string) {
  const map: Record<string, string> = {
    direct_buy: '强买',
    wait: '等待',
    cancel: '放弃',
    STOP: '止损',
    EXIT: '清仓',
    REDUCE: '减仓',
    ADD: '加仓',
    HOLD: '持有'
  }
  return map[action || ''] || action || '-'
}

export function trendClass(value: any) {
  const n = Number(value)
  if (Number.isNaN(n) || n === 0) return ''
  return n > 0 ? 'up' : 'down'
}
