import { money, num, pctNum } from '../../../format'
import type {
  ChanDivergence,
  ChanFractal,
  ChanSegment,
  ChanSignal,
  ChanStroke,
  ChanSummary,
  ChanZhongshu
} from '../types'
import {
  buildChanOverlays,
  buildCompareOverlays,
  buildVerdictMarkPoint
} from './dailyOverlays'
import { formatMonthDay } from '../../../format'
import { buildSpanHelpers, cleanNum, sma } from './utils'

export interface DailyChartInput {
  rows: any[]
  fractals: ChanFractal[]
  strokes: ChanStroke[]
  segments: ChanSegment[]
  zhongshu: ChanZhongshu[]
  signals: ChanSignal[]
  divergences: ChanDivergence[]
  summary: ChanSummary | null
  confidenceLabel: string
  showChan: boolean
  showStrokes: boolean
  showSegments: boolean
  showZhongshu: boolean
  showSignals: boolean
  compareOpen: boolean
  compareData: any
  compareIndexOn: boolean
  showVolume?: boolean
}

export function dailyChartOption(input: DailyChartInput) {
  const data = input.rows
  const showVolume = input.showVolume !== false
  const dates = data.map((r) => String(r.date))
  const closes = data.map((r) => cleanNum(r.close))
  const ma5 = sma(closes, 5)
  const ma10 = sma(closes, 10)
  const ma20 = sma(closes, 20)
  const volumes = data.map((r) => ({
    value: cleanNum(r.volume),
    itemStyle: {
      color: Number(r.close) >= Number(r.open) ? 'rgba(248,113,113,0.55)' : 'rgba(52,211,153,0.55)'
    }
  }))
  const candles = data.map((r) => [cleanNum(r.open), cleanNum(r.close), cleanNum(r.low), cleanNum(r.high)])

  const helpers = buildSpanHelpers(dates, data)
  // 默认展示最近 60 根 K 线，数据仍加载 2023 起全量，拖动底部滑块可回看更早行情。
  const defaultVisibleBars = 60
  const zoomStart = Math.max(0, dates.length - defaultVisibleBars)
  const zoomEnd = Math.max(0, dates.length - 1)

  const chan = buildChanOverlays({
    dates,
    data,
    helpers,
    fractals: input.fractals,
    strokes: input.strokes,
    segments: input.segments,
    zhongshu: input.zhongshu,
    signals: input.signals,
    divergences: input.divergences,
    showChan: input.showChan,
    showStrokes: input.showStrokes,
    showSegments: input.showSegments,
    showZhongshu: input.showZhongshu,
    showSignals: input.showSignals
  })
  const compare = buildCompareOverlays({
    dates,
    closes,
    compareOpen: input.compareOpen,
    compareData: input.compareData,
    compareIndexOn: input.compareIndexOn
  })
  const verdict = buildVerdictMarkPoint(data, helpers.dateIndex, input.summary, input.confidenceLabel)
  const overlayTooltip = compare.tooltipLines

  return {
    backgroundColor: 'transparent',
    animation: false,
    axisPointer: { link: [{ xAxisIndex: 'all' }] },
    tooltip: {
      confine: true,
      trigger: 'axis',
      axisPointer: { type: 'cross' },
      backgroundColor: 'rgba(10,17,32,0.95)',
      borderColor: 'rgba(148,163,184,0.3)',
      textStyle: { color: '#e6edf7', fontSize: 12 },
      formatter: (params: any[]) => {
        const idx = Number(params?.[0]?.dataIndex ?? 0)
        const r = data[idx]
        if (!r) return ''
        const overlayLines = overlayTooltip[r.date] || []
        return [
          `<b>${r.date}</b>`,
          `开 ${num(r.open, 2)}　高 ${num(r.high, 2)}　低 ${num(r.low, 2)}　收 ${num(r.close, 2)}`,
          `前收 ${num(r.preclose, 2)}　涨跌 ${pctNum(r.pct_chg)}`,
          `成交量 ${money(r.volume)}　成交额 ${money(r.amount)}`,
          ...(overlayLines.length ? ['—— 叠加（区间归一化） ——', ...overlayLines] : [])
        ].join('<br/>')
      }
    },
    legend: {
      data: ['K线', 'MA5', 'MA10', 'MA20', ...compare.legend],
      type: 'scroll',
      top: 5,
      left: 12,
      itemWidth: 14,
      itemHeight: 8,
      itemGap: 18,
      textStyle: { color: '#a8b6cb', fontSize: 12 }
    },
    grid: showVolume
      ? [
          { left: 64, right: 28, top: 40, bottom: '35%' },
          { left: 64, right: 28, top: '71%', bottom: 56 }
        ]
      : [{ left: 64, right: 28, top: 40, bottom: 56 }],
    xAxis: showVolume
      ? [
          {
            type: 'category',
            data: dates,
            gridIndex: 0,
            axisLabel: { show: false },
            axisLine: { lineStyle: { color: 'rgba(148,163,184,0.2)' } }
          },
          {
            type: 'category',
            data: dates,
            gridIndex: 1,
            axisLabel: {
              color: '#93a4bd',
              fontSize: 11,
              hideOverlap: true,
              formatter: (v: string) => formatMonthDay(v)
            },
            axisLine: { lineStyle: { color: 'rgba(148,163,184,0.2)' } }
          }
        ]
      : [
          {
            type: 'category',
            data: dates,
            gridIndex: 0,
            axisLabel: {
              color: '#93a4bd',
              fontSize: 11,
              hideOverlap: true,
              formatter: (v: string) => formatMonthDay(v)
            },
            axisLine: { lineStyle: { color: 'rgba(148,163,184,0.2)' } }
          }
        ],
    yAxis: showVolume
      ? [
          {
            type: 'value',
            scale: true,
            gridIndex: 0,
            max: (value: any) => {
              const min = Number(value?.min)
              const max = Number(value?.max)
              if (!Number.isFinite(min) || !Number.isFinite(max) || max <= min) return max
              return max + (max - min) * 0.08
            },
            axisLabel: { color: '#99a8bd', fontSize: 11, hideOverlap: true, formatter: (v: number) => num(v, 2) },
            splitLine: { lineStyle: { color: 'rgba(148,163,184,0.10)' } }
          },
          {
            type: 'value',
            scale: true,
            gridIndex: 1,
            splitNumber: 2,
            axisLabel: { color: '#99a8bd', fontSize: 10, hideOverlap: true, formatter: (v: number) => money(v) },
            splitLine: { show: false }
          }
        ]
      : [
          {
            type: 'value',
            scale: true,
            gridIndex: 0,
            max: (value: any) => {
              const min = Number(value?.min)
              const max = Number(value?.max)
              if (!Number.isFinite(min) || !Number.isFinite(max) || max <= min) return max
              return max + (max - min) * 0.08
            },
            axisLabel: { color: '#99a8bd', fontSize: 11, hideOverlap: true, formatter: (v: number) => num(v, 2) },
            splitLine: { lineStyle: { color: 'rgba(148,163,184,0.10)' } }
          }
        ],
    dataZoom: [
      {
        type: 'inside',
        xAxisIndex: showVolume ? [0, 1] : [0],
        startValue: zoomStart,
        endValue: zoomEnd
      },
      {
        type: 'slider',
        xAxisIndex: showVolume ? [0, 1] : [0],
        startValue: zoomStart,
        endValue: zoomEnd,
        bottom: 8,
        height: 18,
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
    ],
    series: [
      {
        name: 'K线',
        type: 'candlestick',
        data: candles,
        itemStyle: {
          color: '#ff6878',
          color0: '#33cf9e',
          borderColor: '#ff6878',
          borderColor0: '#33cf9e'
        },
        markPoint: verdict.markPoint.length
          ? { tooltip: verdict.tooltip, clip: false, data: verdict.markPoint }
          : undefined,
        markArea: chan.markArea.length ? { silent: true, data: chan.markArea } : undefined
      },
      ...(showVolume
        ? [
            {
              name: '成交量',
              type: 'bar',
              xAxisIndex: 1,
              yAxisIndex: 1,
              data: volumes,
              barMaxWidth: 8
            }
          ]
        : []),
      {
        name: 'MA5',
        itemStyle: { color: '#facc15' },
        type: 'line',
        symbol: 'none',
        data: ma5,
        lineStyle: { color: '#facc15', width: 1 }
      },
      {
        name: 'MA10',
        itemStyle: { color: '#38bdf8' },
        type: 'line',
        symbol: 'none',
        data: ma10,
        lineStyle: { color: '#38bdf8', width: 1 }
      },
      {
        name: 'MA20',
        itemStyle: { color: '#bc90ff' },
        type: 'line',
        symbol: 'none',
        data: ma20,
        lineStyle: { color: '#bc90ff', width: 1 }
      },
      ...chan.series,
      ...compare.series
    ]
  }
}
