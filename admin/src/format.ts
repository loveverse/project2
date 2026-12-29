import dayjs from 'dayjs'

const EMPTY_TIME = '-'

function parseTime(value: any) {
  if (value === null || value === undefined || value === '') return null
  const parsed = dayjs(value)
  return parsed.isValid() ? parsed : null
}

export function formatDate(value: any, fallback = EMPTY_TIME) {
  const parsed = parseTime(value)
  return parsed ? parsed.format('YYYY-MM-DD') : fallback
}

export function formatTime(value: any, fallback = EMPTY_TIME) {
  const parsed = parseTime(value)
  return parsed ? parsed.format('HH:mm') : fallback
}

export function formatDateTime(value: any, fallback = EMPTY_TIME) {
  const parsed = parseTime(value)
  return parsed ? parsed.format('YYYY-MM-DD HH:mm') : fallback
}

export function formatMonthDay(value: any, fallback = EMPTY_TIME) {
  const parsed = parseTime(value)
  return parsed ? parsed.format('MM-DD') : fallback
}

export function formatMonthDayTime(value: any, fallback = EMPTY_TIME) {
  const parsed = parseTime(value)
  return parsed ? parsed.format('MM-DD HH:mm') : fallback
}

export function daysAgoIso(iso: string, days: number) {
  const parsed = parseTime(iso)
  return parsed ? parsed.subtract(days, 'day').format('YYYY-MM-DD') : ''
}

export const STAGE_COLORS: Record<string, string> = {
  冰点: '#94a3b8',
  修复: '#60a5fa',
  启动: '#22d3ee',
  发酵: '#f97316',
  高潮: '#ef4444',
  分歧: '#eab308',
  退潮: '#22c55e',
  混沌: '#a855f7',
  数据不足: '#64748b',
  // 盘中预估阶段（不改动已有键）
  升温: '#f97316',
  延续: '#38bdf8',
  降温: '#22c55e'
}

export function stageColor(stage?: string) {
  return STAGE_COLORS[stage || ''] || '#a855f7'
}

// 板块六阶段顺序：与后端 cycle_stage 取值一致，数据不足排最后
export const CYCLE_STAGE_ORDER = ['冰点', '启动', '发酵', '高潮', '分歧', '退潮', '数据不足']

export function cycleStageColor(stage?: string) {
  return STAGE_COLORS[stage || ''] || STAGE_COLORS['数据不足']
}

export function cycleStageIndex(stage?: string) {
  const index = CYCLE_STAGE_ORDER.indexOf(stage || '')
  return index < 0 ? CYCLE_STAGE_ORDER.length - 1 : index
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

export const STRATEGY_LABELS: Record<string, string> = {
  dragon_capture: '擒龙',
  second_wave: '龙头二波',
  anomaly_second_wave: '绕异动二波',
  first_board_to_second: '首板进二',
  high_low_switch: '高低切',
  catch_up: '补涨',
  mainline_swing: '主线波段',
  front_row_limit_up: '前排打板',
  mainline_strength: '主线选强'
}

export function strategyLabel(name?: string) {
  return STRATEGY_LABELS[name || ''] || name || '-'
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
