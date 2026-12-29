import { num } from '../../../format'
import { COMPARE_COLORS } from '../constants'
import type {
  ChanDivergence,
  ChanFractal,
  ChanSegment,
  ChanSignal,
  ChanStroke,
  ChanSummary,
  ChanZhongshu
} from '../types'
import { cleanNum, hexAlpha, signalColor } from './utils'
import type { SpanHelpers } from './utils'

export interface ChanOverlayInput {
  dates: string[]
  data: any[]
  helpers: SpanHelpers
  fractals: ChanFractal[]
  strokes: ChanStroke[]
  segments: ChanSegment[]
  zhongshu: ChanZhongshu[]
  signals: ChanSignal[]
  divergences: ChanDivergence[]
  showChan: boolean
  showStrokes: boolean
  showSegments: boolean
  showZhongshu: boolean
  showSignals: boolean
}

export function buildChanOverlays(input: ChanOverlayInput): { series: any[]; markArea: any[] } {
  const {
    dates,
    helpers,
    fractals,
    strokes,
    segments,
    zhongshu,
    signals,
    divergences,
    showChan,
    showStrokes,
    showSegments,
    showZhongshu,
    showSignals
  } = input
  const { dateIndex, spanOf, spanValues } = helpers
  const overlaySeries: any[] = []

  if (showChan && showStrokes) {
    strokes.forEach((stroke, i) => {
      const values = spanValues(
        String(stroke.start_date),
        String(stroke.end_date),
        stroke.start_price,
        stroke.end_price
      )
      if (!values) return
      overlaySeries.push({
        name: `chan-stroke-${i}`,
        type: 'line',
        data: values,
        connectNulls: true,
        symbol: 'none',
        z: 4,
        silent: true,
        emphasis: { disabled: true },
        lineStyle: { color: '#60a5fa', width: 1.1, opacity: 0.9 }
      })
    })

    if (fractals.length) {
      const points = fractals
        .filter((item) => dateIndex.has(String(item.date)) && cleanNum(item.price) != null)
        .map((item) => ({
          value: [String(item.date), cleanNum(item.price)],
          date: String(item.date),
          price: cleanNum(item.price),
          typeLabel: item.type === 'top' ? '顶分型' : '底分型',
          symbol: item.type === 'top' ? 'triangle' : 'path://M0,0 L10,0 L5,9 Z',
          itemStyle: { color: item.type === 'top' ? '#fbbf24' : '#22d3ee' }
        }))
      if (points.length) {
        overlaySeries.push({
          name: '分型',
          type: 'scatter',
          data: points,
          symbol: 'triangle',
          symbolSize: points.length > 160 ? 5 : 6,
          z: 3,
          label: { show: false },
          tooltip: {
            trigger: 'item',
            formatter: (p: any) =>
              `<b>${p.data?.date || ''}</b><br/>${p.data?.typeLabel || ''}　价格 ${num(p.data?.price, 2)}`
          }
        })
      }
    }
  }

  if (showChan && showSegments) {
    segments.forEach((seg, i) => {
      const values = spanValues(
        String(seg.start_date),
        String(seg.end_date),
        seg.start_price,
        seg.end_price
      )
      if (!values) return
      const color = seg.direction === 'up' ? '#f87171' : '#34d399'
      overlaySeries.push({
        name: `chan-segment-${i}`,
        type: 'line',
        data: values,
        connectNulls: true,
        symbol: 'none',
        z: 5,
        silent: true,
        emphasis: { disabled: true },
        lineStyle: { color, width: 2.2 },
        endLabel: {
          show: true,
          formatter: () => String(seg.label || ''),
          color,
          fontSize: 10,
          backgroundColor: 'rgba(10,17,32,0.85)',
          borderRadius: 3,
          offset: [-8, -6],
          padding: [2, 4]
        }
      })
    })
  }

  const markAreaData: any[] = []
  if (showChan && showZhongshu) {
    zhongshu.forEach((zone) => {
      const span = spanOf(String(zone.start_date), String(zone.end_date))
      if (!span) return
      const zd = cleanNum(zone.zd)
      const zg = cleanNum(zone.zg)
      if (zd == null || zg == null) return
      const name = `中枢${zone.index}`
      markAreaData.push([
        {
          name,
          coord: [dates[span.startPos], zd],
          itemStyle: {
            color: 'rgba(168,85,247,0.10)',
            borderColor: 'rgba(168,85,247,0.38)',
            borderWidth: 1
          },
          label: {
            show: true,
            position: 'insideTopLeft',
            formatter: name,
            color: '#d8b4fe',
            fontSize: 10,
            backgroundColor: 'rgba(10,17,32,0.55)',
            padding: [1, 3],
            borderRadius: 3
          }
        },
        { coord: [dates[span.endPos], zg] }
      ])
    })
  }

  if (showChan && showSignals) {
    if (signals.length) {
      const points = signals
        .filter((item) => dateIndex.has(String(item.date || '')) && cleanNum(item.price) != null)
        .map((item) => {
          const side = item.side === 'sell' ? 'sell' : 'buy'
          const color = signalColor(String(item.type || ''), side)
          return {
            name: String(item.label || ''),
            value: [String(item.date), cleanNum(item.price)],
            date: String(item.date),
            price: cleanNum(item.price),
            signalLabel: String(item.label || ''),
            sideLabel: side === 'buy' ? '买点' : '卖点',
            reason: String(item.reason || ''),
            symbol: side === 'buy' ? 'pin' : 'circle',
            symbolSize: side === 'buy' ? 30 : 9,
            itemStyle: {
              color,
              borderColor: side === 'buy' ? 'rgba(254,202,202,0.85)' : 'rgba(167,243,208,0.85)',
              borderWidth: side === 'buy' ? 0 : 1
            },
            label: { color }
          }
        })
      if (points.length) {
        overlaySeries.push({
          name: '买卖点',
          type: 'scatter',
          data: points,
          z: 8,
          symbol: 'pin',
          label: {
            show: true,
            position: 'top',
            formatter: (p: any) => String(p.data?.signalLabel || ''),
            fontSize: 9,
            color: '#e6edf7',
            backgroundColor: 'rgba(10,17,32,0.78)',
            padding: [1, 3],
            borderRadius: 3
          },
          labelLayout: { hideOverlap: true },
          tooltip: {
            trigger: 'item',
            formatter: (p: any) => {
              const item = p.data || {}
              return [
                `<b>${item.date || ''}</b>`,
                `${item.sideLabel || ''} · ${item.signalLabel || ''}`,
                `价格 ${num(item.price, 2)}`,
                String(item.reason || '')
              ].join('<br/>')
            }
          }
        })
      }
    }

    if (divergences.length) {
      const points = divergences
        .filter((item) => dateIndex.has(String(item.date || '')) && cleanNum(item.price) != null)
        .map((item) => {
          const isBuySide = item.type === 'bottom'
          const color = isBuySide ? '#f87171' : '#34d399'
          return {
            name: String(item.label || ''),
            value: [String(item.date), cleanNum(item.price)],
            date: String(item.date),
            price: cleanNum(item.price),
            divergenceLabel: String(item.label || (isBuySide ? '底背驰' : '顶背驰')),
            confirmedLabel: item.confirmed ? '已确认' : '待确认',
            itemStyle: { color, borderColor: color, borderWidth: 1 },
            label: { color }
          }
        })
      if (points.length) {
        overlaySeries.push({
          name: '背驰',
          type: 'scatter',
          data: points,
          symbol: 'diamond',
          symbolSize: 9,
          z: 7,
          label: {
            show: true,
            position: 'top',
            formatter: (p: any) => String(p.data?.divergenceLabel || ''),
            fontSize: 9,
            color: '#e6edf7',
            backgroundColor: 'rgba(10,17,32,0.78)',
            padding: [1, 3],
            borderRadius: 3
          },
          labelLayout: { hideOverlap: true },
          tooltip: {
            trigger: 'item',
            formatter: (p: any) =>
              `<b>${p.data?.date || ''}</b><br/>${p.data?.divergenceLabel || ''}（${p.data?.confirmedLabel || ''}）<br/>价格 ${num(p.data?.price, 2)}`
          }
        })
      }
    }
  }

  return { series: overlaySeries, markArea: markAreaData }
}

export interface CompareOverlayInput {
  dates: string[]
  closes: (number | null)[]
  compareOpen: boolean
  compareData: any
  compareIndexOn: boolean
}

export function buildCompareOverlays(input: CompareOverlayInput): {
  series: any[]
  legend: string[]
  tooltipLines: Record<string, string[]>
} {
  const { dates, closes, compareOpen, compareData, compareIndexOn } = input
  const overlaySeries: any[] = []
  const overlayLegend: string[] = []
  const overlayTooltip: Record<string, string[]> = {}
  // 指数/板块/个股叠加：按开高低收折算成柱体，基准 = 个股区间首个收盘价
  if (compareOpen && compareData?.series?.length) {
    const stockBase = closes.find((value) => value != null && Number(value) > 0) || 0
    if (stockBase > 0) {
      const scale = Number(stockBase) / 100
      compareData.series.forEach((item: any, index: number) => {
        const isIndex = item.key === 'index'
        const color = isIndex
          ? '#94a3b8'
          : item.key === 'theme'
            ? '#f59e0b'
            : COMPARE_COLORS[Math.max(0, index - (compareIndexOn ? 1 : 0)) % COMPARE_COLORS.length]
        const label = `${item.name || item.code || '叠加'}`
        const name = `叠加·${label}`
        const pointMap = new Map<string, any>()
        ;(item.points || []).forEach((point: any) => {
          if (point?.value != null) pointMap.set(String(point.date), point)
        })
        const toPrice = (value: any) => Number((Number(value) * scale).toFixed(2))
        const values = dates.map((day) => {
          const point = pointMap.get(day)
          if (!point) return '-'
          const close = Number(point.close ?? point.value)
          const open = Number(point.open ?? close)
          const high = Number(point.high ?? Math.max(open, close))
          const low = Number(point.low ?? Math.min(open, close))
          if (![open, close, high, low].every((value) => Number.isFinite(value))) return '-'
          return [toPrice(open), toPrice(close), toPrice(low), toPrice(high)]
        })
        if (!values.some((value) => value !== '-')) return
        overlayLegend.push(name)
        overlaySeries.push({
          name,
          type: 'candlestick',
          data: values,
          z: 3,
          barMaxWidth: 6,
          itemStyle: {
            color: hexAlpha(color, 0.66),
            color0: hexAlpha(color, 0.34),
            borderColor: hexAlpha(color, 0.92),
            borderColor0: hexAlpha(color, 0.62)
          }
        })
        ;(item.points || []).forEach((point: any) => {
          if (point?.value == null) return
          const day = String(point.date)
          const line = `${label} ${(Number(point.value) - 100).toFixed(2)}%`
          overlayTooltip[day] = [...(overlayTooltip[day] || []), line]
        })
      })
    }
  }
  return { series: overlaySeries, legend: overlayLegend, tooltipLines: overlayTooltip }
}

export function buildVerdictMarkPoint(
  data: any[],
  dateIndex: Map<string, number>,
  summary: ChanSummary | null,
  confidenceLabel: string
): { markPoint: any[]; tooltip: any } {
  const latestMarkPoint: any[] = []
  let latestMarkPointTooltip: any = undefined
  if (summary?.date) {
    const idx = dateIndex.get(String(summary.date))
    const high = idx === undefined ? null : cleanNum(data[idx]?.high)
    if (idx !== undefined && high != null) {
      const color =
        summary.bias === 'opportunity' ? '#f97316' : summary.bias === 'risk' ? '#22c55e' : '#94a3b8'
      latestMarkPoint.push({
        name: summary.label,
        coord: [String(summary.date), high],
        symbol: 'pin',
        symbolSize: 42,
        symbolOffset: [0, 16],
        itemStyle: { color },
        label: {
          show: true,
          position: 'inside',
          formatter: String(summary.label || ''),
          color: '#f8fafc',
          fontSize: 10,
          fontWeight: 'bold'
        }
      })
      latestMarkPointTooltip = {
        trigger: 'item',
        backgroundColor: 'rgba(10,17,32,0.95)',
        borderColor: 'rgba(148,163,184,0.3)',
        textStyle: { color: '#e6edf7', fontSize: 12 },
        formatter: () =>
          `${summary.date} ${summary.label} · 置信度${confidenceLabel}<br/>${summary.trend_label}`
      }
    }
  }
  return { markPoint: latestMarkPoint, tooltip: latestMarkPointTooltip }
}
