import { money, num } from '../../../format'
import type { TimeshareSeries } from '../types'
import { cleanNum, hhmm } from './utils'

export function buildTimeshareSeries(data: any): TimeshareSeries {
  const open = data?.auction?.open || {}
  const close = data?.auction?.close || {}
  const openPoints = open.available && Array.isArray(open.points) ? open.points : []
  const bars = Array.isArray(data?.bars) ? data.bars : []
  const closePoints = close.available && Array.isArray(close.points) ? close.points : []
  const cats: string[] = []
  const prices: (number | null)[] = []
  const avgs: (number | null)[] = []
  const volumes: (number | null)[] = []
  const volumeColors: string[] = []
  let prevPrice: number | null = null
  const push = (ts: string, price: any, avg: any, volume: any) => {
    const value = cleanNum(price)
    cats.push(ts)
    prices.push(value)
    avgs.push(cleanNum(avg))
    volumes.push(cleanNum(volume))
    if (value != null && prevPrice != null) {
      volumeColors.push(value >= prevPrice ? 'rgba(248,113,113,0.55)' : 'rgba(52,211,153,0.55)')
    } else {
      volumeColors.push('rgba(148,163,184,0.4)')
    }
    if (value != null) prevPrice = value
  }
  // 早盘竞价：先放竞价点，再插入视觉缺口。
  openPoints.forEach((point: any) => push(hhmm(point.ts), point.price, null, point.volume))
  if (open.available) {
    cats.push('09:25→09:30')
    prices.push(null)
    avgs.push(null)
    volumes.push(null)
    volumeColors.push('rgba(148,163,184,0.4)')
  }
  const barTimes: string[] = []
  bars.forEach((bar: any) => {
    const ts = hhmm(bar.ts)
    barTimes.push(ts)
    push(ts, bar.price, bar.avg_price, bar.volume)
  })
  // 尾盘撮合点若已包含在连续竞价中，则去重；否则补到末尾。
  const seenClose: string[] = []
  closePoints.forEach((point: any) => {
    const ts = hhmm(point.ts)
    if (barTimes.includes(ts) || seenClose.includes(ts)) return
    seenClose.push(ts)
    push(ts, point.price, null, point.volume)
  })

  const openSpan: [string, string] | null = openPoints.length
    ? [hhmm(openPoints[0].ts), hhmm(openPoints[openPoints.length - 1].ts)]
    : null
  const tailCats = cats.filter((item) => item >= '14:57' && item <= '15:00')
  const closeSpan: [string, string] | null =
    close.available && tailCats.length ? [tailCats[0], tailCats[tailCats.length - 1]] : null

  return {
    cats,
    prices,
    avgs,
    volumes,
    volumeColors,
    preclose: cleanNum(data?.preclose),
    openSpan,
    closeSpan
  }
}

export function timeshareChartOption(data: any) {
  const series = buildTimeshareSeries(data)
  const markArea: any[] = []
  const spanArea = (span: [string, string], label: string) => ([
    {
      xAxis: span[0],
      itemStyle: { color: 'rgba(56,189,248,0.08)' },
      label: {
        show: true,
        position: 'insideTop',
        formatter: label,
        color: '#93a4bd',
        fontSize: 10,
        backgroundColor: 'rgba(10,17,32,0.6)',
        padding: [1, 4],
        borderRadius: 3
      }
    },
    { xAxis: span[1] }
  ])
  if (series.openSpan) markArea.push(spanArea(series.openSpan, '早盘竞价 09:15–09:25'))
  if (series.closeSpan) markArea.push(spanArea(series.closeSpan, '尾盘撮合 14:57–15:00'))

  return {
    backgroundColor: 'transparent',
    animation: false,
    axisPointer: { link: [{ xAxisIndex: 'all' }] },
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'cross' },
      backgroundColor: 'rgba(10,17,32,0.95)',
      borderColor: 'rgba(148,163,184,0.3)',
      textStyle: { color: '#e6edf7', fontSize: 12 },
      formatter: (params: any[]) => {
        const idx = Number(params?.[0]?.dataIndex ?? 0)
        const cat = series.cats[idx] || '-'
        const price = series.prices[idx]
        const avg = series.avgs[idx]
        return [
          `<b>${cat}</b>`,
          `价格 ${price == null ? '-' : num(price, 2)}`,
          `均价 ${avg == null ? '-' : num(avg, 2)}`,
          `成交量 ${series.volumes[idx] == null ? '-' : money(series.volumes[idx])}`
        ].join('<br/>')
      }
    },
    grid: [
      { left: 56, right: 16, top: 12, height: '64%' },
      { left: 56, right: 16, top: '78%', height: '14%' }
    ],
    xAxis: [
      {
        type: 'category', data: series.cats, gridIndex: 0,
        axisLine: { lineStyle: { color: 'rgba(148,163,184,0.3)' } },
        axisLabel: { show: false }
      },
      {
        type: 'category', data: series.cats, gridIndex: 1,
        axisLine: { lineStyle: { color: 'rgba(148,163,184,0.3)' } },
        axisLabel: { color: '#93a4bd', fontSize: 10 }
      }
    ],
    yAxis: [
      {
        scale: true, gridIndex: 0,
        axisLabel: { color: '#93a4bd', fontSize: 10 },
        splitLine: { lineStyle: { color: 'rgba(148,163,184,0.10)' } }
      },
      {
        gridIndex: 1, name: '量',
        nameTextStyle: { color: '#93a4bd', fontSize: 10 },
        axisLabel: { color: '#93a4bd', fontSize: 10 },
        splitLine: { show: false }
      }
    ],
    dataZoom: [
      { type: 'inside', xAxisIndex: [0, 1], start: 0, end: 100 },
      { type: 'slider', xAxisIndex: [0, 1], start: 0, end: 100, bottom: 0, height: 14 }
    ],
    series: [
      {
        name: '价格',
        type: 'line',
        data: series.prices,
        connectNulls: true,
        symbol: 'none',
        lineStyle: { color: '#f8fafc', width: 1.6 },
        itemStyle: { color: '#f8fafc' },
        markLine: series.preclose && series.preclose > 0
          ? {
              silent: true,
              symbol: 'none',
              lineStyle: { color: '#94a3b8', type: 'dashed', width: 1 },
              label: {
                position: 'insideEndTop',
                formatter: `昨收 ${num(series.preclose, 2)}`,
                color: '#93a4bd',
                fontSize: 10
              },
              data: [{ yAxis: series.preclose }]
            }
          : undefined,
        markArea: markArea.length ? { silent: true, data: markArea } : undefined
      },
      {
        name: '均价',
        type: 'line',
        data: series.avgs,
        connectNulls: true,
        symbol: 'none',
        lineStyle: { color: '#facc15', width: 1.4, type: 'dashed' },
        itemStyle: { color: '#facc15' }
      },
      {
        name: '成交量',
        type: 'bar',
        xAxisIndex: 1,
        yAxisIndex: 1,
        data: series.volumes.map((value, index) => ({
          value,
          itemStyle: { color: series.volumeColors[index] }
        })),
        barMaxWidth: 6
      }
    ]
  }
}
