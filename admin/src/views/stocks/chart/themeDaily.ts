import { formatMonthDay, money, num, pctNum } from '../../../format'
import { buildKlineDataZoom } from './klineTools'
import { cleanNum } from './utils'

const STAGE_FILLS = ['rgba(56, 189, 248, 0.06)', 'rgba(168, 85, 247, 0.06)']
const STAGE_COLORS = ['#38bdf8', '#a855f7']
const STAGE_NUMERALS = ['一', '二', '三', '四', '五', '六', '七', '八', '九', '十']

interface StageSpan {
  order: number
  startPos: number
  endPos: number
  label: string
  leaderName: string
  reason: string
}

function stageName(stage: number) {
  return STAGE_NUMERALS[stage - 1] || String(stage)
}

/**
 * 板块指数 K 线：阶段区间用交替底色标注，阶段起点用 markPoint 标注阶段龙。
 * 阶段日期不在 rows 中时映射到最近的可用交易日，保证标注不丢失。
 */
export function themeDailyOption(rows: any[], stages: any[]) {
  const data = Array.isArray(rows) ? rows : []
  const dates = data.map((item) => String(item.date || ''))
  if (!dates.length) {
    return {
      backgroundColor: 'transparent',
      animation: false,
      tooltip: { show: false },
      xAxis: { type: 'category', data: [] },
      yAxis: { type: 'value', scale: true },
      series: []
    }
  }

  const candles = data.map((item) => [
    cleanNum(item.open),
    cleanNum(item.close),
    cleanNum(item.low),
    cleanNum(item.high)
  ])
  const highs = data.map((item) => cleanNum(item.high))
  const lows = data.map((item) => cleanNum(item.low))
  const validHighs = highs.filter((value): value is number => value != null)
  const validLows = lows.filter((value): value is number => value != null)
  let yMin = 0
  let yMax = 1
  if (validHighs.length && validLows.length) {
    const min = Math.min(...validLows)
    const max = Math.max(...validHighs)
    const pad = (max - min) * 0.06 || Math.abs(max) * 0.02 || 1
    yMin = Number((min - pad).toFixed(4))
    yMax = Number((max + pad).toFixed(4))
  }

  const atOrAfter = (target: string) => {
    const index = dates.findIndex((day) => day >= target)
    return index < 0 ? dates.length - 1 : index
  }
  const atOrBefore = (target: string) => {
    let index = -1
    for (let i = 0; i < dates.length; i += 1) {
      if (dates[i] <= target) index = i
      else break
    }
    return index < 0 ? 0 : index
  }

  const spans: StageSpan[] = []
  ;(Array.isArray(stages) ? stages : []).forEach((stage: any, order: number) => {
    const start = String(stage?.start || '')
    const end = String(stage?.end || '')
    if (!start || !end) return
    const startPos = atOrAfter(start)
    const endPos = Math.max(startPos, atOrBefore(end))
    const number = Number(stage?.stage) || order + 1
    const leaderName = String(stage?.leader?.name || stage?.leader_name || '')
    spans.push({
      order,
      startPos,
      endPos,
      label: `${stageName(number)}阶段${leaderName ? ` ${leaderName}` : ''}`,
      leaderName,
      reason: String(stage?.leader_reason || '')
    })
  })

  const stageByIndex: Record<number, StageSpan> = {}
  spans.forEach((span) => {
    for (let i = span.startPos; i <= span.endPos; i += 1) stageByIndex[i] = span
  })

  const markAreaData = spans.map((span) => [
    {
      name: span.label,
      xAxis: dates[span.startPos],
      itemStyle: { color: STAGE_FILLS[span.order % STAGE_FILLS.length] },
      label: {
        show: true,
        position: 'insideTop',
        formatter: span.label,
        color: STAGE_COLORS[span.order % STAGE_COLORS.length],
        fontSize: 10,
        backgroundColor: 'rgba(10,17,32,0.62)',
        padding: [1, 4],
        borderRadius: 3
      }
    },
    { xAxis: dates[span.endPos] }
  ])

  const markPointData = spans
    .filter((span) => span.leaderName)
    .map((span) => ({
      name: span.label,
      coord: [dates[span.startPos], highs[span.startPos] ?? yMax],
      value: span.leaderName,
      symbol: 'pin',
      symbolSize: 40,
      itemStyle: { color: STAGE_COLORS[span.order % STAGE_COLORS.length] },
      label: {
        show: true,
        position: 'inside',
        formatter: span.leaderName,
        color: '#0b1220',
        fontSize: 9,
        fontWeight: 'bold'
      }
    }))

  return {
    backgroundColor: 'transparent',
    animation: false,
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'cross' },
      backgroundColor: 'rgba(10,17,32,0.95)',
      borderColor: 'rgba(148,163,184,0.3)',
      textStyle: { color: '#e6edf7', fontSize: 12 },
      formatter: (params: any[]) => {
        const first = Array.isArray(params) ? params[0] : params
        const idx = Number(first?.dataIndex ?? -1)
        const row = data[idx]
        if (!row) return ''
        const span = stageByIndex[idx]
        const lines = [
          `<b>${row.date}</b>`,
          `开 ${num(row.open, 2)}　高 ${num(row.high, 2)}　低 ${num(row.low, 2)}　收 ${num(row.close, 2)}`,
          `涨跌幅 ${pctNum(row.pct_chg)}`,
          `成交额 ${money(row.amount)}`
        ]
        if (span) lines.push(`阶段 ${span.label}${span.reason ? `（${span.reason}）` : ''}`)
        return lines.join('<br/>')
      }
    },
    grid: { left: 56, right: 20, top: 26, bottom: 50 },
    xAxis: {
      type: 'category',
      data: dates,
      axisTick: { show: false },
      axisLine: { lineStyle: { color: 'rgba(148,163,184,0.2)' } },
      axisLabel: {
        color: '#93a4bd',
        fontSize: 10,
        hideOverlap: true,
        formatter: (value: string) => formatMonthDay(value)
      }
    },
    yAxis: {
      type: 'value',
      scale: true,
      min: (value: any) => {
        const min = Number(value?.min)
        const max = Number(value?.max)
        if (!Number.isFinite(min) || !Number.isFinite(max) || max <= min) return min
        const pad = (max - min) * 0.06 || Math.abs(max) * 0.02 || 1
        return Number((min - pad).toFixed(4))
      },
      max: (value: any) => {
        const min = Number(value?.min)
        const max = Number(value?.max)
        if (!Number.isFinite(min) || !Number.isFinite(max) || max <= min) return max
        const pad = (max - min) * 0.06 || Math.abs(max) * 0.02 || 1
        return Number((max + pad).toFixed(4))
      },
      axisLabel: { color: '#93a4bd', fontSize: 10 },
      splitLine: { lineStyle: { color: 'rgba(148,163,184,0.10)' } }
    },
    dataZoom: buildKlineDataZoom(dates.length, [0], { bottom: 6, height: 16 }),
    series: [
      {
        name: '板块K',
        type: 'candlestick',
        data: candles,
        barMaxWidth: 10,
        itemStyle: {
          color: '#f87171',
          color0: '#34d399',
          borderColor: '#f87171',
          borderColor0: '#34d399'
        },
        markArea: markAreaData.length ? { silent: true, data: markAreaData } : undefined,
        markPoint: markPointData.length ? { clip: false, data: markPointData } : undefined
      }
    ]
  }
}
