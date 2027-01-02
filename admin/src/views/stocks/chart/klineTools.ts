import { formatMonthDayTime } from '../../../format'
import { cleanNum } from './utils'

export const DEFAULT_VISIBLE_BARS = 60
export const MIN_VISIBLE_BARS = 10
export const ZOOM_FACTOR = 0.7
export const PAN_RATIO = 0.25

export interface ZoomWindow {
  startValue: number
  endValue: number
}

export interface RangeStats {
  startIndex: number
  endIndex: number
  barCount: number
  startLabel: string
  endLabel: string
  basePrice: number | null
  openPrice: number | null
  closePrice: number | null
  changeAmount: number | null
  changePct: number | null
  high: number | null
  highLabel: string
  low: number | null
  lowLabel: string
  amplitudePct: number | null
  maxDrawdownPct: number | null
  avgClose: number | null
  totalVolume: number | null
  totalAmount: number | null
  avgAmount: number | null
  totalTurnover: number | null
  upBars: number
  downBars: number
  flatBars: number
}

function cleanPos(value: any): number | null {
  const n = cleanNum(value)
  return n != null && n > 0 ? n : null
}

function rowLabel(row: any, isMinute?: boolean): string {
  if (!row) return ''
  if (isMinute) {
    return formatMonthDayTime(row.ts, String(row.ts || row.date || ''))
  }
  const dateText = row.date != null ? String(row.date).trim() : ''
  if (dateText) return dateText
  return formatMonthDayTime(row.ts, '')
}

export function normalizeWindow(window: ZoomWindow, total: number): ZoomWindow {
  if (!Number.isFinite(total) || total <= 0) {
    return { startValue: 0, endValue: 0 }
  }
  const maxIndex = Math.floor(total) - 1
  const rawStart = Number.isFinite(window.startValue) ? Math.round(window.startValue) : 0
  const rawEnd = Number.isFinite(window.endValue) ? Math.round(window.endValue) : maxIndex
  const lo = Math.min(rawStart, rawEnd)
  const hi = Math.max(rawStart, rawEnd)
  const startValue = Math.max(0, Math.min(maxIndex, lo))
  const endValue = Math.max(startValue, Math.min(maxIndex, hi))
  return { startValue, endValue }
}

export function computeDefaultWindow(total: number, defaultVisible?: number): ZoomWindow {
  if (!Number.isFinite(total) || total <= 0) {
    return { startValue: 0, endValue: 0 }
  }
  const count = Math.floor(total)
  const maxIndex = count - 1
  if (defaultVisible == null || !Number.isFinite(defaultVisible) || defaultVisible <= 0 || count <= defaultVisible) {
    return { startValue: 0, endValue: maxIndex }
  }
  const visible = Math.floor(defaultVisible)
  return { startValue: Math.max(0, count - visible), endValue: maxIndex }
}

export function zoomWindow(
  window: ZoomWindow,
  total: number,
  direction: 'in' | 'out',
  factor = ZOOM_FACTOR,
  minBars = MIN_VISIBLE_BARS
): ZoomWindow {
  if (!Number.isFinite(total) || total <= 0) {
    return { startValue: 0, endValue: 0 }
  }
  const count = Math.floor(total)
  const current = normalizeWindow(window, count)
  const currentSpan = current.endValue - current.startValue + 1
  const minSpan = Math.min(Math.max(1, Math.floor(minBars)), count)
  const safeFactor = Number.isFinite(factor) && factor > 0 && factor < 1 ? factor : ZOOM_FACTOR

  let nextSpan = currentSpan
  if (direction === 'in') {
    if (currentSpan <= minSpan) return current
    nextSpan = Math.max(minSpan, Math.min(currentSpan - 1, Math.round(currentSpan * safeFactor)))
  } else {
    if (currentSpan >= count) return current
    nextSpan = Math.min(count, Math.max(currentSpan + 1, Math.round(currentSpan / safeFactor)))
  }

  // 停在最新一根 K 线时固定右边界，否则围绕当前视口中点对称缩放。
  if (current.endValue >= count - 1) {
    const endValue = count - 1
    const startValue = Math.max(0, endValue - nextSpan + 1)
    return { startValue, endValue }
  }
  const center = (current.startValue + current.endValue) / 2
  const rawStart = Math.round(center - (nextSpan - 1) / 2)
  const startValue = Math.max(0, Math.min(count - nextSpan, rawStart))
  return { startValue, endValue: startValue + nextSpan - 1 }
}

export function panWindow(
  window: ZoomWindow,
  total: number,
  direction: 'left' | 'right',
  ratio = PAN_RATIO
): ZoomWindow {
  if (!Number.isFinite(total) || total <= 0) {
    return { startValue: 0, endValue: 0 }
  }
  const count = Math.floor(total)
  const current = normalizeWindow(window, count)
  const span = current.endValue - current.startValue + 1
  const safeRatio = Number.isFinite(ratio) && ratio > 0 ? ratio : PAN_RATIO
  const step = Math.max(1, Math.round(span * safeRatio))

  if (direction === 'left') {
    const startValue = Math.max(0, current.startValue - step)
    const endValue = Math.min(count - 1, startValue + span - 1)
    return { startValue, endValue }
  }
  const endValue = Math.min(count - 1, current.endValue + step)
  const startValue = Math.max(0, endValue - span + 1)
  return { startValue, endValue }
}

export function computeRangeStats(
  rows: any[],
  startIdx: number,
  endIdx: number,
  opts?: { isMinute?: boolean }
): RangeStats | null {
  if (!Array.isArray(rows) || !rows.length) return null
  if (!Number.isFinite(startIdx) || !Number.isFinite(endIdx)) return null

  const lo = Math.min(Math.round(startIdx), Math.round(endIdx))
  const hi = Math.max(Math.round(startIdx), Math.round(endIdx))
  const from = Math.max(0, lo)
  const to = Math.min(rows.length - 1, hi)
  if (from > to) return null

  const isMinute = Boolean(opts?.isMinute)
  const first = rows[from] || {}
  const last = rows[to] || {}
  const prev = from > 0 ? rows[from - 1] : null

  const basePrice =
    cleanPos(first.preclose) ??
    cleanPos(prev?.close) ??
    cleanPos(first.open) ??
    cleanPos(first.close)
  const openPrice = cleanNum(first.open)
  const closePrice = cleanNum(last.close)
  const changeAmount = closePrice != null && basePrice != null ? closePrice - basePrice : null
  const changePct =
    changeAmount != null && basePrice != null && basePrice > 0
      ? (changeAmount / basePrice) * 100
      : null

  let high: number | null = null
  let highLabel = ''
  let low: number | null = null
  let lowLabel = ''

  let closeSum = 0
  let closeCount = 0
  let peakClose: number | null = null
  let maxDrawdownPct: number | null = null

  let volumeSum = 0
  let hasVolume = false
  let amountSum = 0
  let amountCount = 0
  let hasAmount = false
  let turnoverSum = 0
  let hasTurnover = false

  let upBars = 0
  let downBars = 0
  let flatBars = 0

  for (let i = from; i <= to; i += 1) {
    const row = rows[i] || {}
    const label = rowLabel(row, isMinute)
    const rowClose = cleanNum(row.close)
    const rowHigh = cleanNum(row.high) ?? rowClose
    const rowLow = cleanNum(row.low) ?? rowClose

    if (rowHigh != null && (high == null || rowHigh > high)) {
      high = rowHigh
      highLabel = label
    }
    if (rowLow != null && (low == null || rowLow < low)) {
      low = rowLow
      lowLabel = label
    }

    if (rowClose != null) {
      closeSum += rowClose
      closeCount += 1
      if (peakClose == null || rowClose > peakClose) {
        peakClose = rowClose
      }
      if (peakClose > 0) {
        const dd = ((rowClose - peakClose) / peakClose) * 100
        if (maxDrawdownPct == null || dd < maxDrawdownPct) {
          maxDrawdownPct = dd
        }
      }
    }

    const rowVol = cleanNum(row.volume)
    if (rowVol != null && rowVol > 0) {
      volumeSum += rowVol
      hasVolume = true
    }

    const rowAmount = cleanNum(row.amount)
    if (rowAmount != null && rowAmount > 0) {
      amountSum += rowAmount
      amountCount += 1
      hasAmount = true
    }

    const rowTurnover = cleanNum(row.turnover)
    if (rowTurnover != null && rowTurnover > 0) {
      turnoverSum += rowTurnover
      hasTurnover = true
    }

    const pctChg = cleanNum(row.pct_chg)
    if (pctChg != null) {
      if (pctChg > 0) upBars += 1
      else if (pctChg < 0) downBars += 1
      else flatBars += 1
    } else if (rowClose != null) {
      const ref = cleanNum(row.preclose) ?? cleanNum(row.open)
      if (ref != null) {
        if (rowClose > ref) upBars += 1
        else if (rowClose < ref) downBars += 1
        else flatBars += 1
      }
    }
  }

  const barCount = to - from + 1
  const ampBase = basePrice ?? (low != null && low > 0 ? low : null)
  const amplitudePct =
    high != null && low != null && ampBase != null && ampBase > 0
      ? ((high - low) / ampBase) * 100
      : null

  const normalizedMaxDrawdown =
    barCount === 1
      ? closeCount > 0
        ? 0
        : null
      : closeCount >= 2
        ? maxDrawdownPct
        : null

  return {
    startIndex: from,
    endIndex: to,
    barCount,
    startLabel: rowLabel(first, isMinute),
    endLabel: rowLabel(last, isMinute),
    basePrice,
    openPrice,
    closePrice,
    changeAmount,
    changePct,
    high,
    highLabel,
    low,
    lowLabel,
    amplitudePct,
    maxDrawdownPct: normalizedMaxDrawdown,
    avgClose: closeCount > 0 ? closeSum / closeCount : null,
    totalVolume: hasVolume ? volumeSum : null,
    totalAmount: hasAmount ? amountSum : null,
    avgAmount: hasAmount && amountCount > 0 ? amountSum / amountCount : null,
    totalTurnover: hasTurnover ? turnoverSum : null,
    upBars,
    downBars,
    flatBars
  }
}

export function buildKlineDataZoom(
  total: number,
  xAxisIndex: number[],
  opts?: { defaultVisible?: number; bottom?: number; height?: number }
) {
  const { startValue, endValue } = computeDefaultWindow(total, opts?.defaultVisible)
  const minValueSpan = Math.min(MIN_VISIBLE_BARS, Math.max(1, total - 1))
  return [
    {
      type: 'inside',
      xAxisIndex,
      startValue,
      endValue,
      minValueSpan
    },
    {
      type: 'slider',
      xAxisIndex,
      startValue,
      endValue,
      minValueSpan,
      bottom: opts?.bottom ?? 8,
      height: opts?.height ?? 18,
      showDetail: false,
      moveHandleSize: 0,
      backgroundColor: '#141b26',
      dataBackground: { lineStyle: { color: '#667a98' }, areaStyle: { color: '#283852' } },
      selectedDataBackground: { lineStyle: { color: '#70aaff' }, areaStyle: { color: '#345b8c' } },
      borderColor: 'rgba(148,163,184,0.25)',
      fillerColor: 'rgba(56,189,248,0.14)',
      handleStyle: { color: '#70aaff', borderColor: '#70aaff' },
      textStyle: { color: '#93a4bd', fontSize: 10 }
    }
  ]
}
