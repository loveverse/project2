import { formatDateTime, formatMonthDayTime, formatTime, money, num } from '../../../format'
import { cleanNum } from './utils'

export function intradayBarOption(rows: any[]) {
  const times = rows.map((r: any) => formatTime(r.ts))
  const prices = rows.map((r: any) => [Number(r.open), Number(r.close), Number(r.low), Number(r.high)])
  const volumes = rows.map((r: any) => Number(r.volume || 0))
  return {
    backgroundColor: 'transparent',
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'cross' },
      backgroundColor: 'rgba(10,17,32,0.95)',
      borderColor: 'rgba(148,163,184,0.3)',
      textStyle: { color: '#e6edf7', fontSize: 12 },
      formatter: (params: any[]) => {
        const row = rows[params[0]?.dataIndex ?? 0] || {}
        return `${formatTime(row.ts)}<br/>开 ${num(row.open, 2)} 高 ${num(row.high, 2)}<br/>低 ${num(row.low, 2)} 收 ${num(row.close, 2)}<br/>量 ${money(row.amount)}`
      }
    },
    axisPointer: { link: [{ xAxisIndex: 'all' }] },
    grid: [
      { left: 56, right: 16, top: 16, height: '62%' },
      { left: 56, right: 16, top: '76%', height: '16%' }
    ],
    xAxis: [
      {
        type: 'category', data: times, gridIndex: 0,
        axisLine: { lineStyle: { color: 'rgba(148,163,184,0.3)' } },
        axisLabel: { color: '#93a4bd', fontSize: 10 }
      },
      {
        type: 'category', data: times, gridIndex: 1,
        axisLine: { lineStyle: { color: 'rgba(148,163,184,0.3)' } },
        axisLabel: { show: false }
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
      { type: 'slider', xAxisIndex: [0, 1], start: 0, end: 100, bottom: 0, height: 16 }
    ],
    series: [
      {
        name: '3分钟 K', type: 'candlestick', data: prices,
        itemStyle: {
          color: '#ef4444', color0: '#22c55e',
          borderColor: '#ef4444', borderColor0: '#22c55e'
        }
      },
      {
        name: '成交量', type: 'bar', xAxisIndex: 1, yAxisIndex: 1,
        data: volumes, itemStyle: { color: 'rgba(56,189,248,0.45)' }, barMaxWidth: 8
      }
    ]
  }
}

export function minuteOption(rows: any[], period: number) {
  const labels = rows.map((r: any) => formatMonthDayTime(r.ts))
  const candles = rows.map((r: any) => [cleanNum(r.open), cleanNum(r.close), cleanNum(r.low), cleanNum(r.high)])
  const volumes = rows.map((r: any) => ({
    value: cleanNum(r.volume),
    itemStyle: {
      color: Number(r.close) >= Number(r.open) ? 'rgba(248,113,113,0.55)' : 'rgba(52,211,153,0.55)'
    }
  }))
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
        const row = rows[params?.[0]?.dataIndex ?? 0] || {}
        return [
          `<b>${formatDateTime(row.ts)}</b>`,
          `开 ${num(row.open, 2)}　高 ${num(row.high, 2)}　低 ${num(row.low, 2)}　收 ${num(row.close, 2)}`,
          `均价 ${num(row.avg_price, 2)}　成交额 ${money(row.amount)}`
        ].join('<br/>')
      }
    },
    grid: [
      { left: 56, right: 16, top: 12, height: '64%' },
      { left: 56, right: 16, top: '78%', height: '14%' }
    ],
    xAxis: [
      {
        type: 'category', data: labels, gridIndex: 0,
        axisLine: { lineStyle: { color: 'rgba(148,163,184,0.3)' } },
        axisLabel: { show: false }
      },
      {
        type: 'category', data: labels, gridIndex: 1,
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
        axisLabel: { color: '#93a4bd', fontSize: 10, formatter: (v: number) => money(v) },
        splitLine: { show: false }
      }
    ],
    dataZoom: [
      { type: 'inside', xAxisIndex: [0, 1], start: 0, end: 100 },
      { type: 'slider', xAxisIndex: [0, 1], start: 0, end: 100, bottom: 0, height: 14 }
    ],
    series: [
      {
        name: `${period}分钟 K`,
        type: 'candlestick',
        data: candles,
        itemStyle: {
          color: '#f87171', color0: '#34d399',
          borderColor: '#f87171', borderColor0: '#34d399'
        }
      },
      { name: '成交量', type: 'bar', xAxisIndex: 1, yAxisIndex: 1, data: volumes, barMaxWidth: 6 }
    ]
  }
}
