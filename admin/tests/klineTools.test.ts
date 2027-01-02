// @vitest-environment happy-dom
import { cleanup, fireEvent, render, screen } from '@testing-library/vue'
import { defineComponent, nextTick, watch } from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { dailyChartOption } from '@/views/stocks/chart/daily'
import {
  DEFAULT_VISIBLE_BARS,
  MIN_VISIBLE_BARS,
  computeDefaultWindow,
  computeRangeStats,
  normalizeWindow,
  panWindow,
  zoomWindow
} from '@/views/stocks/chart/klineTools'
import { intradayBarOption, minuteOption } from '@/views/stocks/chart/minute'
import { themeDailyOption } from '@/views/stocks/chart/themeDaily'
import KlineChart from '@/views/stocks/components/KlineChart.vue'

function makeDailyRows(count: number) {
  return Array.from({ length: count }, (_, i) => {
    const day = String((i % 28) + 1).padStart(2, '0')
    const month = String(Math.floor(i / 28) + 1).padStart(2, '0')
    const base = 10 + i * 0.1
    return {
      date: `2026-${month}-${day}`,
      open: Number((base - 0.1).toFixed(2)),
      high: Number((base + 0.3).toFixed(2)),
      low: Number((base - 0.2).toFixed(2)),
      close: Number(base.toFixed(2)),
      preclose: Number((base - 0.1).toFixed(2)),
      pct_chg: 1.0,
      volume: 100000 + i * 100,
      amount: 1000000 + i * 1000,
      turnover: 2.5
    }
  })
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('klineTools 纯函数', () => {
  it('computeDefaultWindow 处理超过默认、不足默认、未传及空数组', () => {
    expect(computeDefaultWindow(0, 60)).toEqual({ startValue: 0, endValue: 0 })
    expect(computeDefaultWindow(30, 60)).toEqual({ startValue: 0, endValue: 29 })
    expect(computeDefaultWindow(120, 60)).toEqual({ startValue: 60, endValue: 119 })
    expect(computeDefaultWindow(120)).toEqual({ startValue: 0, endValue: 119 })
    expect(computeDefaultWindow(120, 0)).toEqual({ startValue: 0, endValue: 119 })
  })

  it('normalizeWindow 归一化越界与反向索引', () => {
    expect(normalizeWindow({ startValue: 50, endValue: 10 }, 40)).toEqual({
      startValue: 10,
      endValue: 39
    })
    expect(normalizeWindow({ startValue: -5, endValue: 3 }, 20)).toEqual({
      startValue: 0,
      endValue: 3
    })
    expect(normalizeWindow({ startValue: 5, endValue: 10 }, 0)).toEqual({
      startValue: 0,
      endValue: 0
    })
  })

  it('zoomWindow 支持右边界锚定、中间锚定与最小/全量夹紧', () => {
    // 停在最新一根：固定右边界
    const zoomedInRight = zoomWindow({ startValue: 40, endValue: 99 }, 100, 'in', 0.5, 10)
    expect(zoomedInRight).toEqual({ startValue: 70, endValue: 99 })

    // 不在右边界：围绕中点对称缩放
    const zoomedInMid = zoomWindow({ startValue: 20, endValue: 59 }, 100, 'in', 0.5, 10)
    expect(zoomedInMid.endValue - zoomedInMid.startValue + 1).toBe(20)
    expect((zoomedInMid.startValue + zoomedInMid.endValue) / 2).toBeCloseTo(39.5, 0)

    // 缩小到全量夹紧
    const zoomedOutMax = zoomWindow({ startValue: 40, endValue: 99 }, 100, 'out', 0.5, 10)
    expect(zoomedOutMax).toEqual({ startValue: 0, endValue: 99 })

    // 达到最小根数保持不变
    const atMin = zoomWindow({ startValue: 90, endValue: 99 }, 100, 'in', 0.7, MIN_VISIBLE_BARS)
    expect(atMin).toEqual({ startValue: 90, endValue: 99 })

    // 总根数小于 minBars 时不越界
    const smallTotal = zoomWindow({ startValue: 0, endValue: 5 }, 6, 'in', 0.7, 10)
    expect(smallTotal).toEqual({ startValue: 0, endValue: 5 })
  })

  it('panWindow 保持跨度、最小步长 1 根并夹紧边界', () => {
    expect(panWindow({ startValue: 40, endValue: 99 }, 100, 'left', 0.25)).toEqual({
      startValue: 25,
      endValue: 84
    })
    expect(panWindow({ startValue: 5, endValue: 24 }, 100, 'left', 0.5)).toEqual({
      startValue: 0,
      endValue: 19
    })
    expect(panWindow({ startValue: 70, endValue: 89 }, 100, 'right', 0.75)).toEqual({
      startValue: 80,
      endValue: 99
    })
    // 跨度很小时至少移动 1 根
    expect(panWindow({ startValue: 5, endValue: 6 }, 10, 'left', 0.01)).toEqual({
      startValue: 4,
      endValue: 5
    })
  })

  it('computeRangeStats 单根日 K 涨幅与 pct_chg 一致', () => {
    const rows = [
      {
        date: '2026-01-02',
        open: 10,
        high: 11,
        low: 9.8,
        close: 10.5,
        preclose: 10,
        pct_chg: 5,
        volume: 1000,
        amount: 10500,
        turnover: 1.2
      }
    ]
    const stats = computeRangeStats(rows, 0, 0)
    expect(stats).not.toBeNull()
    expect(stats?.barCount).toBe(1)
    expect(stats?.changeAmount).toBeCloseTo(0.5, 6)
    expect(stats?.changePct).toBeCloseTo(5, 6)
    expect(stats?.amplitudePct).toBeCloseTo(12, 6)
    expect(stats?.maxDrawdownPct).toBe(0)
    expect(stats?.upBars).toBe(1)
    expect(stats?.downBars).toBe(0)
    expect(stats?.flatBars).toBe(0)
  })

  it('computeRangeStats 正确计算多根统计与反向索引归一化', () => {
    const rows = [
      { date: '2026-01-02', open: 10, high: 12, low: 10, close: 12, preclose: 10, pct_chg: 20, volume: 100, amount: 1200, turnover: 1 },
      { date: '2026-01-03', open: 12, high: 12.5, low: 9, close: 9, preclose: 12, pct_chg: -25, volume: 200, amount: 2000, turnover: 2 },
      { date: '2026-01-04', open: 9, high: 11, low: 9, close: 11, preclose: 9, pct_chg: 0, volume: 300, amount: 3000, turnover: 3 }
    ]
    const stats = computeRangeStats(rows, 2, 0)
    expect(stats).not.toBeNull()
    expect(stats?.startIndex).toBe(0)
    expect(stats?.endIndex).toBe(2)
    expect(stats?.barCount).toBe(3)
    expect(stats?.startLabel).toBe('2026-01-02')
    expect(stats?.endLabel).toBe('2026-01-04')
    expect(stats?.basePrice).toBe(10)
    expect(stats?.changeAmount).toBeCloseTo(1, 6)
    expect(stats?.changePct).toBeCloseTo(10, 6)
    expect(stats?.high).toBe(12.5)
    expect(stats?.highLabel).toBe('2026-01-03')
    expect(stats?.low).toBe(9)
    expect(stats?.lowLabel).toBe('2026-01-03')
    expect(stats?.amplitudePct).toBeCloseTo(35, 6)
    // 从 12 回撤到 9 => -25%
    expect(stats?.maxDrawdownPct).toBeCloseTo(-25, 6)
    expect(stats?.avgClose).toBeCloseTo((12 + 9 + 11) / 3, 6)
    expect(stats?.totalVolume).toBe(600)
    expect(stats?.totalAmount).toBe(6200)
    expect(stats?.avgAmount).toBeCloseTo(6200 / 3, 6)
    expect(stats?.totalTurnover).toBe(6)
    expect(stats?.upBars).toBe(1)
    expect(stats?.downBars).toBe(1)
    expect(stats?.flatBars).toBe(1)
  })

  it('computeRangeStats 在缺失 preclose/volume/turnover 时安全回退', () => {
    const rows = [
      { ts: '2026-01-02 09:35:00', open: 10, high: 10.5, low: 9.9, close: 10.2 },
      { ts: '2026-01-02 09:40:00', open: 10.2, high: 10.8, low: 10.1, close: 10.6 },
      { ts: '2026-01-02 09:45:00', open: 10.6, high: 10.6, low: 10.0, close: 10.0 }
    ]
    const stats = computeRangeStats(rows, 1, 2, { isMinute: true })
    expect(stats).not.toBeNull()
    expect(stats?.startLabel).toBe('01-02 09:40')
    expect(stats?.endLabel).toBe('01-02 09:45')
    // 回退到前一根 close (10.2)
    expect(stats?.basePrice).toBe(10.2)
    expect(stats?.totalVolume).toBeNull()
    expect(stats?.totalAmount).toBeNull()
    expect(stats?.totalTurnover).toBeNull()
    expect(stats?.upBars).toBe(1)
    expect(stats?.downBars).toBe(1)
  })

  it('computeRangeStats 空数组与非法输入安全返回 null', () => {
    expect(computeRangeStats([], 0, 0)).toBeNull()
    expect(computeRangeStats([{ close: NaN }], Number.NaN, 0)).toBeNull()
    const stats = computeRangeStats([{ date: '2026-01-02', open: null, high: NaN, low: null, close: null }], 0, 0)
    expect(stats).not.toBeNull()
    expect(stats?.changePct).toBeNull()
    expect(stats?.maxDrawdownPct).toBeNull()
  })
})

describe('K 线 Chart Option 回归测试', () => {
  it('daily/minute/intradayBar/themeDaily 均配置 inside+slider 与 minValueSpan', () => {
    const rows = makeDailyRows(80)
    const dailyOpt: any = dailyChartOption({
      rows,
      fractals: [],
      strokes: [],
      segments: [],
      zhongshu: [],
      signals: [],
      divergences: [],
      summary: null,
      confidenceLabel: '',
      showChan: false,
      showStrokes: false,
      showSegments: false,
      showZhongshu: false,
      showSignals: false,
      compareOpen: false,
      compareData: null,
      compareIndexOn: false
    })
    expect(dailyOpt.dataZoom).toHaveLength(2)
    expect(dailyOpt.dataZoom[0].type).toBe('inside')
    expect(dailyOpt.dataZoom[1].type).toBe('slider')
    expect(dailyOpt.dataZoom[0].minValueSpan).toBe(MIN_VISIBLE_BARS)
    expect(dailyOpt.dataZoom[0].startValue).toBe(80 - DEFAULT_VISIBLE_BARS)

    const minRows = Array.from({ length: 40 }, (_, i) => ({
      ts: `2026-01-02 09:${String(i).padStart(2, '0')}:00`,
      open: 10,
      high: 10.5,
      low: 9.8,
      close: 10.2,
      volume: 1000,
      amount: 10000
    }))
    const minOpt: any = minuteOption(minRows, 5)
    expect(minOpt.dataZoom).toHaveLength(2)
    expect(minOpt.dataZoom[0].minValueSpan).toBe(MIN_VISIBLE_BARS)

    const intraOpt: any = intradayBarOption(minRows)
    expect(intraOpt.dataZoom).toHaveLength(2)
    expect(intraOpt.dataZoom[0].minValueSpan).toBe(MIN_VISIBLE_BARS)

    const themeOpt: any = themeDailyOption(rows, [
      { stage: 1, start: rows[5].date, end: rows[15].date, leader: { name: '龙头A' } }
    ])
    expect(themeOpt.dataZoom).toHaveLength(2)
    expect(themeOpt.dataZoom[0].minValueSpan).toBe(MIN_VISIBLE_BARS)
    expect(themeOpt.yAxis.scale).toBe(true)
    expect(typeof themeOpt.yAxis.min).toBe('function')
    expect(typeof themeOpt.yAxis.max).toBe('function')
    const area = themeOpt.series[0].markArea.data[0]
    expect(area[0].xAxis).toBe(rows[5].date)
    expect(area[1].xAxis).toBe(rows[15].date)
    expect(area[0].coord).toBeUndefined()
  })
})

function createEChartStub(options: {
  initialRange?: { startValue: number; endValue: number }
  totalBars: number
  onSetRange?: (start: number, end: number) => void
  onSetOption?: (opt: any) => void
}) {
  let range = options.initialRange ? { ...options.initialRange } : { startValue: 0, endValue: options.totalBars - 1 }
  const chartInstance = {
    getOption: () => ({
      xAxis: [{ data: Array(options.totalBars).fill('') }],
      dataZoom: [{ type: 'inside', ...range }]
    }),
    setOption: (opt: any) => options.onSetOption?.(opt),
    getModel: () => ({
      getComponent: (name: string) =>
        name === 'grid'
          ? {
              coordinateSystem: {
                getRect: () => ({ x: 0, y: 0, width: 400, height: 200 })
              }
            }
          : null
    }),
    convertFromPixel: (_finder: any, x: number) => {
      const span = Math.max(1, range.endValue - range.startValue)
      return range.startValue + (x / 400) * span
    },
    convertToPixel: (_finder: any, idx: number) => {
      const span = Math.max(1, range.endValue - range.startValue)
      return ((idx - range.startValue) / span) * 400
    }
  }

  return defineComponent({
    name: 'EChart',
    props: ['option', 'height', 'resetKey'],
    emits: ['chart-click', 'data-zoom', 'rendered'],
    setup(_props, { emit, expose }) {
      watch(() => _props.option, () => emit('rendered'))
      const getDataZoomRange = () => ({ ...range })
      const setDataZoomRange = (startValue: number, endValue: number) => {
        range = { startValue, endValue }
        options.onSetRange?.(startValue, endValue)
        emit('data-zoom', { ...range })
      }
      expose({
        getInstance: () => chartInstance,
        getDataZoomRange,
        setDataZoomRange
      })
      return {
        triggerClick: () => emit('chart-click', { seriesType: 'candlestick', dataIndex: 10 })
      }
    },
    template: '<div class="chart mock-echart" data-testid="mock-echart" @click="triggerClick"></div>'
  })
}

describe('KlineChart.vue 组件交互', () => {
  it('按钮缩放、平移、重置正确调用 setDataZoomRange 并更新禁用状态', async () => {
    const rows = makeDailyRows(100)
    const setRange = vi.fn()
    const stub = createEChartStub({
      initialRange: { startValue: 40, endValue: 99 },
      totalBars: rows.length,
      onSetRange: setRange
    })

    render(KlineChart, {
      props: { option: {}, rows, resetKey: '000001|100', defaultVisibleBars: 60 },
      global: { stubs: { EChart: stub } }
    })
    await nextTick()

    const leftBtn = screen.getByLabelText('左移') as HTMLButtonElement
    const rightBtn = screen.getByLabelText('右移') as HTMLButtonElement
    const zoomInBtn = screen.getByLabelText('放大') as HTMLButtonElement
    const zoomOutBtn = screen.getByLabelText('缩小') as HTMLButtonElement
    const resetBtn = screen.getByLabelText('重置视图') as HTMLButtonElement

    expect(leftBtn.disabled).toBe(false)
    expect(rightBtn.disabled).toBe(true)

    await fireEvent.click(leftBtn)
    expect(setRange).toHaveBeenLastCalledWith(25, 84)
    expect(rightBtn.disabled).toBe(false)

    await fireEvent.click(rightBtn)
    expect(setRange).toHaveBeenLastCalledWith(40, 99)

    await fireEvent.click(zoomInBtn)
    expect(setRange).toHaveBeenLastCalledWith(58, 99)

    await fireEvent.click(zoomOutBtn)
    expect(setRange).toHaveBeenLastCalledWith(40, 99)

    await fireEvent.click(leftBtn)
    await fireEvent.click(resetBtn)
    expect(setRange).toHaveBeenLastCalledWith(40, 99)
  })

  it('键盘快捷键响应方向键与 Esc，输入框焦点或禁用时不响应', async () => {
    const rows = makeDailyRows(100)
    const setRange = vi.fn()
    const stub = createEChartStub({
      initialRange: { startValue: 40, endValue: 99 },
      totalBars: rows.length,
      onSetRange: setRange
    })

    const view = render(KlineChart, {
      props: { option: {}, rows, resetKey: '000001|100', defaultVisibleBars: 60, enableKeyboard: true },
      global: { stubs: { EChart: stub } }
    })
    await nextTick()

    await fireEvent.keyDown(window, { key: 'ArrowLeft' })
    expect(setRange).toHaveBeenLastCalledWith(25, 84)

    await fireEvent.keyDown(window, { key: 'ArrowRight' })
    expect(setRange).toHaveBeenLastCalledWith(40, 99)

    await fireEvent.keyDown(window, { key: 'ArrowUp' })
    expect(setRange).toHaveBeenLastCalledWith(58, 99)

    await fireEvent.keyDown(window, { key: 'ArrowDown' })
    expect(setRange).toHaveBeenLastCalledWith(40, 99)

    // 焦点在输入框时不响应
    const input = document.createElement('input')
    document.body.appendChild(input)
    setRange.mockClear()
    await fireEvent.keyDown(input, { key: 'ArrowLeft' })
    expect(setRange).not.toHaveBeenCalled()
    input.remove()

    // enableKeyboard=false 时不响应
    await view.rerender({ enableKeyboard: false })
    await fireEvent.keyDown(window, { key: 'ArrowLeft' })
    expect(setRange).not.toHaveBeenCalled()
  })

  it('区间统计支持当前视口、清除、Esc、resetKey 清空及区间模式下抑制 chart-click', async () => {
    const rows = makeDailyRows(100)
    const setOption = vi.fn()
    const stub = createEChartStub({
      initialRange: { startValue: 40, endValue: 99 },
      totalBars: rows.length,
      onSetOption: setOption
    })

    const view = render(KlineChart, {
      props: { option: {}, rows, resetKey: '000001|100', defaultVisibleBars: 60 },
      global: { stubs: { EChart: stub } }
    })
    await nextTick()

    // 浏览模式允许透传 chart-click
    await fireEvent.click(screen.getByTestId('mock-echart'))
    expect(view.emitted('chart-click')).toHaveLength(1)

    // 开启区间统计模式
    await fireEvent.click(screen.getByRole('button', { name: '区间统计' }))
    expect(setOption).toHaveBeenCalledWith({ dataZoom: [{ moveOnMouseMove: false }] })

    // 区间模式下抑制 chart-click
    await fireEvent.click(screen.getByTestId('mock-echart'))
    expect(view.emitted('chart-click')).toHaveLength(1)

    // 当前视口统计
    await fireEvent.click(screen.getByRole('button', { name: '当前视口' }))
    expect(screen.getByText('60 日')).toBeTruthy()

    // 清除按钮
    await fireEvent.click(screen.getByRole('button', { name: '清除' }))
    expect(screen.queryByText('60 日')).toBeNull()

    // 再次统计并用 Esc 清除
    await fireEvent.click(screen.getByRole('button', { name: '当前视口' }))
    expect(screen.getByText('60 日')).toBeTruthy()
    await fireEvent.keyDown(window, { key: 'Escape' })
    expect(screen.queryByText('60 日')).toBeNull()

    // resetKey 变更自动清空区间并退出区间模式
    await fireEvent.click(screen.getByRole('button', { name: '当前视口' }))
    expect(screen.getByText('60 日')).toBeTruthy()
    await view.rerender({ resetKey: '000002|100' })
    await nextTick()
    expect(screen.queryByText('60 日')).toBeNull()
    expect(screen.getByRole('button', { name: '区间统计' }).getAttribute('aria-pressed')).toBe('false')
  })

  it('Shift + 拖拽可在浏览模式下快速选区统计', async () => {
    const rows = makeDailyRows(40)
    const stub = createEChartStub({
      initialRange: { startValue: 0, endValue: 39 },
      totalBars: rows.length
    })

    const { container } = render(KlineChart, {
      props: { option: {}, rows, resetKey: '000001|40' },
      global: { stubs: { EChart: stub } }
    })
    await nextTick()

    const stage = container.querySelector('.kline-stage') as HTMLElement
    vi.spyOn(stage, 'getBoundingClientRect').mockReturnValue({
      left: 0,
      top: 0,
      right: 400,
      bottom: 200,
      width: 400,
      height: 200,
      x: 0,
      y: 0,
      toJSON: () => ({})
    } as DOMRect)

    // x=100 => idx~10, x=200 => idx~20
    await fireEvent.mouseDown(stage, { button: 0, shiftKey: true, clientX: 100, clientY: 50 })
    await fireEvent.mouseMove(window, { clientX: 200, clientY: 50 })
    await fireEvent.mouseUp(window, { clientX: 200, clientY: 50 })
    await nextTick()

    expect(screen.getByText('11 日')).toBeTruthy()
  })
})

it('分钟图默认 240 根，补入历史后保持同一时间窗口，支持全部和重置', async () => {
  const rows = Array.from({ length: 400 }, (_, i) => ({
    ts: new Date(Date.UTC(2026, 0, 1, 0, i * 5)).toISOString().slice(0, 19).replace('T', ' '),
    open: 10, high: 10, low: 10, close: 10, volume: 100, amount: 1000
  }))
  const first = rows.slice(100)
  const option = minuteOption(first, 5)
  expect(option.dataZoom[0].startValue).toBe(60)
  const setRange = vi.fn()
  const loadOlder = vi.fn().mockResolvedValue(true)
  const view = render(KlineChart, {
    props: { option, rows: first, resetKey: 'test|5', defaultVisibleBars: 240, isMinute: true, hasOlder: true, loadOlder },
    global: { stubs: { EChart: createEChartStub({ totalBars: 300, initialRange: { startValue: 60, endValue: 299 }, onSetRange: setRange }) } }
  })
  await fireEvent.click(screen.getByLabelText('左移'))
  expect(loadOlder).toHaveBeenCalledWith(false)
  expect(setRange).toHaveBeenLastCalledWith(0, 239)
  await view.rerender({ rows, option: minuteOption(rows, 5), hasOlder: false })
  expect(setRange).toHaveBeenLastCalledWith(100, 339)
  await fireEvent.click(screen.getByText('全部'))
  expect(setRange).toHaveBeenLastCalledWith(0, 399)
  await fireEvent.click(screen.getByText('重置'))
  expect(setRange).toHaveBeenLastCalledWith(160, 399)
})
