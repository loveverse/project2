import { formatTime } from '../../../format'
import { BOARD_LABELS, SIGNAL_COLORS } from '../constants'

export function signalColor(type: string, side: 'buy' | 'sell') {
  return SIGNAL_COLORS[type] || (side === 'buy' ? '#f87171' : '#34d399')
}

export function boardLabel(board?: string) {
  return BOARD_LABELS[board || ''] || board || '-'
}

export function cleanNum(value: any): number | null {
  if (value === null || value === undefined || value === '') return null
  const n = Number(value)
  return Number.isFinite(n) ? n : null
}

// 与后端交易日保持一致，浏览器本地时区可能仍在前一天。
const exchangeDate = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai' })
export function todayIso() {
  return exchangeDate.format(new Date())
}

export function sma(values: (number | null)[], windowSize: number): (number | null)[] {
  return values.map((_, i) => {
    if (i < windowSize - 1) return null
    const slice = values.slice(i - windowSize + 1, i + 1)
    if (slice.some((v) => v === null)) return null
    const sum = (slice as number[]).reduce((acc, v) => acc + v, 0)
    return Number((sum / windowSize).toFixed(3))
  })
}

export function hhmm(value: any) {
  return formatTime(value, String(value || ''))
}

export function hexAlpha(hex: string, alpha: number) {
  const value = hex.replace('#', '')
  const r = parseInt(value.slice(0, 2), 16)
  const g = parseInt(value.slice(2, 4), 16)
  const b = parseInt(value.slice(4, 6), 16)
  return `rgba(${r}, ${g}, ${b}, ${alpha})`
}

export interface SpanHelpers {
  dateIndex: Map<string, number>
  spanOf: (startDate: string, endDate: string) => { startPos: number; endPos: number } | null
  spanValues: (
    startDate: string,
    endDate: string,
    startPrice: any,
    endPrice: any
  ) => (number | null)[] | null
}

export function buildSpanHelpers(dates: string[], data: any[]): SpanHelpers {
  const firstDate = dates[0] || ''
  const lastDate = dates[dates.length - 1] || ''
  const dateIndex = new Map<string, number>()
  dates.forEach((d, i) => dateIndex.set(d, i))
  const lowerBound = (value: string) => {
    let lo = 0
    let hi = dates.length
    while (lo < hi) {
      const mid = (lo + hi) >> 1
      if (dates[mid] < value) lo = mid + 1
      else hi = mid
    }
    return lo
  }
  const upperBound = (value: string) => {
    let lo = 0
    let hi = dates.length
    while (lo < hi) {
      const mid = (lo + hi) >> 1
      if (dates[mid] <= value) lo = mid + 1
      else hi = mid
    }
    return lo
  }
  // 缠论结构基于 2023 起算窗口，这里统一裁剪到当前可视日期，避免 3 个月视图错位。
  const spanOf = (startDate: string, endDate: string) => {
    if (!firstDate || !lastDate || !startDate || !endDate) return null
    if (endDate < firstDate || startDate > lastDate) return null
    const startPos = startDate <= firstDate ? 0 : lowerBound(startDate)
    if (startPos >= dates.length) return null
    const endPos = endDate >= lastDate ? dates.length - 1 : upperBound(endDate) - 1
    if (endPos < 0 || startPos > endPos) return null
    return { startPos, endPos }
  }
  const spanValues = (startDate: string, endDate: string, startPrice: any, endPrice: any) => {
    const span = spanOf(startDate, endDate)
    if (!span) return null
    const values: (number | null)[] = dates.map(() => null)
    // 跨越左边界时用可视首日收盘价作为起点；跨越右边界同理用可视末日收盘价。
    const startValue = startDate === dates[span.startPos] ? cleanNum(startPrice) : cleanNum(data[span.startPos]?.close)
    const endValue = endDate === dates[span.endPos] ? cleanNum(endPrice) : cleanNum(data[span.endPos]?.close)
    if (startValue == null || endValue == null) return null
    values[span.startPos] = startValue
    values[span.endPos] = endValue
    return values
  }
  return { dateIndex, spanOf, spanValues }
}
