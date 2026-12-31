import { expect, it } from 'vitest'
import { buildTimeshareSeries } from '@/views/stocks/chart/timeshare'

it('早盘竞价与连续竞价之间的空位保留在所有序列中，零成交量仍为零', () => {
  const series = buildTimeshareSeries({
    preclose: '10.5',
    auction: { open: { available: true, points: [
      { ts: '2026-10-30 09:20:00', price: 10.4, volume: 0 },
      { ts: '2026-10-30 09:25:00', price: 10.6, volume: 500 }
    ] } },
    bars: [{ ts: '2026-10-30 09:30:00', price: 10.7, avg_price: 10.65, volume: 1000 }]
  })

  expect(series.cats).toEqual(['09:20', '09:25', '09:25→09:30', '09:30'])
  expect(series.prices).toEqual([10.4, 10.6, null, 10.7])
  expect(series.avgs).toEqual([null, null, null, 10.65])
  expect(series.volumes).toEqual([0, 500, null, 1000])
  expect(series.volumeColors).toHaveLength(series.cats.length)
  expect(series.openSpan).toEqual(['09:20', '09:25'])
  expect(series.closeSpan).toBeNull()
  expect(series.preclose).toBe(10.5)
})

it('尾盘撮合按分钟去重，已有分时数据优先', () => {
  const series = buildTimeshareSeries({
    bars: [{ ts: '2026-10-30 14:57:00', price: 11, volume: 700 }],
    auction: { close: { available: true, points: [
      { ts: '2026-10-30 14:57:30', price: 11.1, volume: 100 },
      { ts: '2026-10-30 15:00:00', price: 11.2, volume: 900 },
      { ts: '2026-10-30 15:00:00', price: 11.2, volume: 900 }
    ] } }
  })

  expect(series.cats).toEqual(['14:57', '15:00'])
  expect(series.prices).toEqual([11, 11.2])
  expect(series.volumes).toEqual([700, 900])
  expect(series.closeSpan).toEqual(['14:57', '15:00'])
  expect(series.openSpan).toBeNull()
})
