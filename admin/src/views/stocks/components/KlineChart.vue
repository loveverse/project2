<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import EChart from '../../../components/EChart.vue'
import { formatMonthDayTime, money, num, pctNum, signed, trendClass } from '../../../format'
import {
  MIN_VISIBLE_BARS,
  computeDefaultWindow,
  computeRangeStats,
  normalizeWindow,
  panWindow,
  zoomWindow
} from '../chart/klineTools'
import type { ZoomWindow } from '../chart/klineTools'

const props = withDefaults(
  defineProps<{
    option: any
    rows: any[]
    resetKey?: string
    isMinute?: boolean
    hasOlder?: boolean
    historyLoading?: boolean
    loadOlder?: (all: boolean) => Promise<boolean>
    defaultVisibleBars?: number
    enableKeyboard?: boolean
  }>(),
  {
    resetKey: undefined,
    isMinute: false,
    defaultVisibleBars: undefined,
    enableKeyboard: true
  }
)

const emit = defineEmits<{ (e: 'chart-click', params: any): void }>()

interface Rect {
  x: number
  y: number
  width: number
  height: number
}

interface EChartExposed {
  getInstance?: () => any
  getDataZoomRange?: (totalOverride?: number) => ZoomWindow | null
  setDataZoomRange?: (startValue: number, endValue: number) => void
}

const echartRef = ref<EChartExposed | null>(null)
const stageRef = ref<HTMLDivElement | null>(null)

const visibleWindow = ref<ZoomWindow>(
  computeDefaultWindow(props.rows.length, props.defaultVisibleBars)
)
const rangeMode = ref(false)
const rangeSelection = ref<{ start: number; end: number } | null>(null)
const pendingAnchor = ref<number | null>(null)
const isDragging = ref(false)
const overlayRect = ref<{ left: number; top: number; width: number; height: number } | null>(null)

let dragStartIdx = 0
let dragStartX = 0
let dragMoved = false
let suppressNextClick = false
let suppressTimer: ReturnType<typeof setTimeout> | null = null

const totalBars = computed(() => (Array.isArray(props.rows) ? props.rows.length : 0))
const visibleCount = computed(() =>
  totalBars.value > 0
    ? Math.max(1, visibleWindow.value.endValue - visibleWindow.value.startValue + 1)
    : 0
)
const canRequestHistory = computed(() => props.hasOlder && props.loadOlder && !props.historyLoading)
const canPanLeft = computed(() => visibleWindow.value.startValue > 0 || canRequestHistory.value)
const canPanRight = computed(
  () => totalBars.value > 1 && visibleWindow.value.endValue < totalBars.value - 1
)
const canZoomIn = computed(
  () => visibleCount.value > Math.min(MIN_VISIBLE_BARS, totalBars.value)
)
const canZoomOut = computed(() => visibleCount.value < totalBars.value || canRequestHistory.value)

function rowShortLabel(index: number): string {
  const row = props.rows?.[index]
  if (!row) return ''
  if (props.isMinute) {
    return formatMonthDayTime(row.ts, String(row.ts || row.date || ''))
  }
  return String(row.date || formatMonthDayTime(row.ts, ''))
}

const visibleRangeText = computed(() => {
  if (!totalBars.value) return ''
  const s = rowShortLabel(visibleWindow.value.startValue)
  const e = rowShortLabel(visibleWindow.value.endValue)
  if (!s && !e) return ''
  return s === e ? s : `${s} ~ ${e}`
})

const rangeStats = computed(() => {
  if (!rangeSelection.value) return null
  return computeRangeStats(props.rows, rangeSelection.value.start, rangeSelection.value.end, {
    isMinute: props.isMinute
  })
})

const rangeBadgeText = computed(() => {
  if (!rangeStats.value) return ''
  const unit = props.isMinute ? '根' : '日'
  const pct =
    rangeStats.value.changePct != null
      ? ` ${rangeStats.value.changePct > 0 ? '+' : ''}${pctNum(rangeStats.value.changePct, 2)}`
      : ''
  return `${rangeStats.value.barCount}${unit}${pct}`
})

function getChart() {
  return echartRef.value?.getInstance?.() ?? null
}

function getPlotBounds(chart: any): { full: Rect; grid0: Rect } | null {
  const grid0Rect = chart?.getModel?.()?.getComponent?.('grid', 0)?.coordinateSystem?.getRect?.()
  if (
    grid0Rect &&
    Number.isFinite(grid0Rect.x) &&
    Number.isFinite(grid0Rect.y) &&
    Number.isFinite(grid0Rect.width) &&
    Number.isFinite(grid0Rect.height) &&
    grid0Rect.width > 0 &&
    grid0Rect.height > 0
  ) {
    const grid0: Rect = {
      x: grid0Rect.x,
      y: grid0Rect.y,
      width: grid0Rect.width,
      height: grid0Rect.height
    }
    const grid1Rect = chart?.getModel?.()?.getComponent?.('grid', 1)?.coordinateSystem?.getRect?.()
    if (
      grid1Rect &&
      Number.isFinite(grid1Rect.y) &&
      Number.isFinite(grid1Rect.height) &&
      grid1Rect.height > 0
    ) {
      const top = Math.min(grid0.y, grid1Rect.y)
      const bottom = Math.max(grid0.y + grid0.height, grid1Rect.y + grid1Rect.height)
      return {
        grid0,
        full: { x: grid0.x, y: top, width: grid0.width, height: bottom - top }
      }
    }
    return { grid0, full: { ...grid0 } }
  }

  const stage = stageRef.value
  if (!stage) return null
  const rect = stage.getBoundingClientRect()
  if (rect.width <= 0 || rect.height <= 0) return null
  const fallback: Rect = { x: 0, y: 0, width: rect.width, height: rect.height }
  return { grid0: fallback, full: fallback }
}

function pixelToBarIndex(chart: any, clientX: number, bounds: { full: Rect; grid0: Rect }): number {
  const stage = stageRef.value
  if (!stage || totalBars.value <= 0) return 0
  const stageRect = stage.getBoundingClientRect()
  const localX = clientX - stageRect.left
  const clampedX = Math.max(bounds.grid0.x, Math.min(bounds.grid0.x + bounds.grid0.width, localX))

  const minIdx = visibleWindow.value.startValue
  const maxIdx = visibleWindow.value.endValue

  if (typeof chart?.convertFromPixel === 'function') {
    const converted = chart.convertFromPixel({ xAxisIndex: 0 }, clampedX)
    if (Number.isFinite(converted)) {
      return Math.max(minIdx, Math.min(maxIdx, Math.round(converted)))
    }
  }

  const ratio = bounds.grid0.width > 0 ? (clampedX - bounds.grid0.x) / bounds.grid0.width : 0
  const raw = minIdx + ratio * (maxIdx - minIdx)
  return Math.max(minIdx, Math.min(maxIdx, Math.round(raw)))
}

function updateOverlayRect() {
  if (!rangeSelection.value || totalBars.value <= 0) {
    overlayRect.value = null
    return
  }
  const chart = getChart()
  const bounds = getPlotBounds(chart)
  if (!bounds) {
    overlayRect.value = null
    return
  }
  const selStart = Math.min(rangeSelection.value.start, rangeSelection.value.end)
  const selEnd = Math.max(rangeSelection.value.start, rangeSelection.value.end)
  const visStart = Math.max(selStart, visibleWindow.value.startValue)
  const visEnd = Math.min(selEnd, visibleWindow.value.endValue)
  if (visStart > visEnd) {
    overlayRect.value = null
    return
  }

  const count = Math.max(1, visibleWindow.value.endValue - visibleWindow.value.startValue + 1)
  const halfBar = (bounds.grid0.width / count) * 0.5

  let pxStart: number | null = null
  let pxEnd: number | null = null
  if (typeof chart?.convertToPixel === 'function') {
    const s = chart.convertToPixel({ xAxisIndex: 0 }, visStart)
    const e = chart.convertToPixel({ xAxisIndex: 0 }, visEnd)
    if (Number.isFinite(s) && Number.isFinite(e)) {
      pxStart = s
      pxEnd = e
    }
  }

  if (pxStart == null || pxEnd == null) {
    const denom = Math.max(1, count - 1)
    pxStart = bounds.grid0.x + ((visStart - visibleWindow.value.startValue) / denom) * bounds.grid0.width
    pxEnd = bounds.grid0.x + ((visEnd - visibleWindow.value.startValue) / denom) * bounds.grid0.width
  }

  const leftEdge = Math.max(bounds.grid0.x, Math.min(pxStart, pxEnd) - halfBar)
  const rightEdge = Math.min(bounds.grid0.x + bounds.grid0.width, Math.max(pxStart, pxEnd) + halfBar)
  const width = Math.max(2, rightEdge - leftEdge)
  overlayRect.value = {
    left: leftEdge,
    top: bounds.full.y,
    width,
    height: bounds.full.height
  }
}

function syncDragPanMode() {
  const chart = getChart()
  if (!chart || typeof chart.getOption !== 'function' || typeof chart.setOption !== 'function') return
  const current = chart.getOption() as any
  if (!Array.isArray(current?.dataZoom) || !current.dataZoom.length) return
  chart.setOption({
    dataZoom: [{ moveOnMouseMove: !rangeMode.value }]
  })
}

function syncWindowFromChart() {
  if (totalBars.value <= 0) {
    visibleWindow.value = { startValue: 0, endValue: 0 }
    overlayRect.value = null
    return
  }
  const range = echartRef.value?.getDataZoomRange?.(totalBars.value)
  if (range) {
    visibleWindow.value = normalizeWindow(range, totalBars.value)
  } else {
    visibleWindow.value = computeDefaultWindow(totalBars.value, props.defaultVisibleBars)
  }
  updateOverlayRect()
}

function applyWindow(next: ZoomWindow) {
  if (totalBars.value <= 0) return
  const normalized = normalizeWindow(next, totalBars.value)
  visibleWindow.value = normalized
  echartRef.value?.setDataZoomRange?.(normalized.startValue, normalized.endValue)
  updateOverlayRect()
}

async function expandHistory(all: boolean) {
  if (!canRequestHistory.value || !props.loadOlder) return false
  const key = props.resetKey
  const loaded = await props.loadOlder(all)
  await nextTick()
  return loaded && key === props.resetKey
}

async function showAll() {
  if (props.hasOlder && !(await expandHistory(true))) return
  applyWindow({ startValue: 0, endValue: totalBars.value - 1 })
}

async function onPanLeft() {
  if (!canPanLeft.value) return
  if (visibleWindow.value.startValue === 0 && !(await expandHistory(false))) return
  applyWindow(panWindow(visibleWindow.value, totalBars.value, 'left'))
  prefetchHistory()
}

function onPanRight() {
  if (!canPanRight.value) return
  applyWindow(panWindow(visibleWindow.value, totalBars.value, 'right'))
}

function onZoomIn() {
  if (!canZoomIn.value) return
  applyWindow(zoomWindow(visibleWindow.value, totalBars.value, 'in'))
}

async function onZoomOut() {
  if (!canZoomOut.value) return
  if (visibleCount.value === totalBars.value && !(await expandHistory(false))) return
  applyWindow(zoomWindow(visibleWindow.value, totalBars.value, 'out'))
  prefetchHistory()
}

function onResetZoom() {
  if (totalBars.value <= 0) return
  applyWindow(computeDefaultWindow(totalBars.value, props.defaultVisibleBars))
}

function selectVisibleRange() {
  if (totalBars.value <= 0) return
  pendingAnchor.value = null
  rangeSelection.value = {
    start: visibleWindow.value.startValue,
    end: visibleWindow.value.endValue
  }
  updateOverlayRect()
}

function clearRange() {
  rangeSelection.value = null
  pendingAnchor.value = null
  overlayRect.value = null
}

function toggleRangeMode() {
  rangeMode.value = !rangeMode.value
  if (!rangeMode.value) {
    pendingAnchor.value = null
  }
}

function scheduleResetSuppressClick() {
  suppressNextClick = true
  if (suppressTimer) clearTimeout(suppressTimer)
  suppressTimer = setTimeout(() => {
    suppressNextClick = false
    suppressTimer = null
  }, 0)
}

function onWindowMouseMove(ev: MouseEvent) {
  if (!isDragging.value) return
  const chart = getChart()
  const bounds = getPlotBounds(chart)
  if (!bounds) return
  const curIdx = pixelToBarIndex(chart, ev.clientX, bounds)
  if (Math.abs(ev.clientX - dragStartX) > 4 || curIdx !== dragStartIdx) {
    dragMoved = true
  }
  rangeSelection.value = {
    start: Math.min(dragStartIdx, curIdx),
    end: Math.max(dragStartIdx, curIdx)
  }
  updateOverlayRect()
}

function detachDragListeners() {
  window.removeEventListener('mousemove', onWindowMouseMove)
  window.removeEventListener('mouseup', onWindowMouseUp)
}

function onWindowMouseUp(ev: MouseEvent) {
  if (!isDragging.value) return
  isDragging.value = false
  detachDragListeners()

  const chart = getChart()
  const bounds = getPlotBounds(chart)
  const endIdx = bounds ? pixelToBarIndex(chart, ev.clientX, bounds) : dragStartIdx

  if (dragMoved) {
    rangeSelection.value = {
      start: Math.min(dragStartIdx, endIdx),
      end: Math.max(dragStartIdx, endIdx)
    }
    pendingAnchor.value = null
    updateOverlayRect()
    scheduleResetSuppressClick()
    return
  }

  if (rangeMode.value) {
    if (pendingAnchor.value === null) {
      pendingAnchor.value = dragStartIdx
      rangeSelection.value = { start: dragStartIdx, end: dragStartIdx }
    } else {
      rangeSelection.value = {
        start: Math.min(pendingAnchor.value, dragStartIdx),
        end: Math.max(pendingAnchor.value, dragStartIdx)
      }
      pendingAnchor.value = null
    }
    updateOverlayRect()
    scheduleResetSuppressClick()
  }
}

function onStageMouseDown(ev: MouseEvent) {
  if (ev.button !== 0) return
  if (!rangeMode.value && !ev.shiftKey) return
  if (totalBars.value <= 0) return
  const chart = getChart()
  const bounds = getPlotBounds(chart)
  const stage = stageRef.value
  if (!bounds || !stage) return

  const stageRect = stage.getBoundingClientRect()
  const localX = ev.clientX - stageRect.left
  const localY = ev.clientY - stageRect.top
  const inside =
    localX >= bounds.full.x &&
    localX <= bounds.full.x + bounds.full.width &&
    localY >= bounds.full.y &&
    localY <= bounds.full.y + bounds.full.height
  if (!inside) return

  ev.stopPropagation()
  ev.preventDefault()

  dragStartIdx = pixelToBarIndex(chart, ev.clientX, bounds)
  dragStartX = ev.clientX
  dragMoved = false
  isDragging.value = true

  window.addEventListener('mousemove', onWindowMouseMove)
  window.addEventListener('mouseup', onWindowMouseUp)
}

function onStageMouseMove(ev: MouseEvent) {
  if (!rangeMode.value || pendingAnchor.value === null || isDragging.value) return
  const chart = getChart()
  const bounds = getPlotBounds(chart)
  if (!bounds) return
  const hoverIdx = pixelToBarIndex(chart, ev.clientX, bounds)
  rangeSelection.value = {
    start: Math.min(pendingAnchor.value, hoverIdx),
    end: Math.max(pendingAnchor.value, hoverIdx)
  }
  updateOverlayRect()
}

function onEChartClick(params: any) {
  if (rangeMode.value || suppressNextClick) return
  emit('chart-click', params)
}

let restoreWindow: ZoomWindow | null = null

function onEChartDataZoom(range: ZoomWindow | null) {
  const previous = visibleWindow.value
  if (range && totalBars.value > 0) {
    visibleWindow.value = normalizeWindow(range, totalBars.value)
  } else {
    syncWindowFromChart()
    return
  }
  updateOverlayRect()
  if (visibleWindow.value.startValue < previous.startValue) prefetchHistory()
}

function prefetchHistory() {
  if (visibleWindow.value.startValue <= Math.ceil(visibleCount.value / 4)) void expandHistory(false)
}

function onEChartRendered() {
  syncDragPanMode()
  if (restoreWindow) {
    const next = restoreWindow
    restoreWindow = null
    applyWindow(next)
  } else {
    syncWindowFromChart()
  }
}

function isEditableTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false
  const tag = target.tagName
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return true
  return target.isContentEditable
}

function onKeyDown(ev: KeyboardEvent) {
  if (!props.enableKeyboard || totalBars.value <= 0) return
  if (ev.ctrlKey || ev.metaKey || ev.altKey) return
  if (isEditableTarget(ev.target)) return

  switch (ev.key) {
    case 'ArrowLeft':
      ev.preventDefault()
      onPanLeft()
      break
    case 'ArrowRight':
      ev.preventDefault()
      onPanRight()
      break
    case 'ArrowUp':
    case '+':
    case '=':
      ev.preventDefault()
      onZoomIn()
      break
    case 'ArrowDown':
    case '-':
      ev.preventDefault()
      onZoomOut()
      break
    case 'Escape':
      if (rangeSelection.value || pendingAnchor.value !== null) {
        ev.preventDefault()
        clearRange()
      } else if (rangeMode.value) {
        ev.preventDefault()
        rangeMode.value = false
      }
      break
    default:
      break
  }
}

watch(rangeMode, () => {
  syncDragPanMode()
})

watch(
  () => props.resetKey,
  () => {
    clearRange()
    rangeMode.value = false
    visibleWindow.value = computeDefaultWindow(totalBars.value, props.defaultVisibleBars)
  }
)

// 旧图的下标在补入更早的 K 线后整体移动，按时间戳重新定位视口及统计区间。
watch(() => [props.rows, props.resetKey] as const, ([rows, key], [old, oldKey]) => {
  restoreWindow = null
  if (!props.loadOlder || key !== oldKey || !old.length || !rows.length) return
  const offset = rows.findIndex(row => row.ts === old[0].ts)
  if (offset < 0) return
  const { startValue, endValue } = visibleWindow.value
  const follow = endValue === old.length - 1 && offset === 0
  const shift = follow ? rows.length - old.length : offset
  restoreWindow = normalizeWindow({ startValue: startValue + shift, endValue: endValue + shift }, rows.length)
  if (offset) {
    const selected = rangeSelection.value
    if (selected) rangeSelection.value = { start: selected.start + offset, end: selected.end + offset }
    if (pendingAnchor.value !== null) pendingAnchor.value += offset
    if (isDragging.value) dragStartIdx += offset
  }
})

watch(totalBars, (len) => {
  if (len <= 0) {
    clearRange()
    visibleWindow.value = { startValue: 0, endValue: 0 }
    return
  }
  visibleWindow.value = normalizeWindow(visibleWindow.value, len)
  if (rangeSelection.value) {
    const maxIdx = len - 1
    const start = Math.max(0, Math.min(maxIdx, rangeSelection.value.start))
    const end = Math.max(start, Math.min(maxIdx, rangeSelection.value.end))
    rangeSelection.value = { start, end }
  }
  updateOverlayRect()
})

onMounted(() => {
  stageRef.value?.addEventListener('mousedown', onStageMouseDown, { capture: true })
  window.addEventListener('keydown', onKeyDown)
  syncWindowFromChart()
})

onBeforeUnmount(() => {
  stageRef.value?.removeEventListener('mousedown', onStageMouseDown, { capture: true })
  window.removeEventListener('keydown', onKeyDown)
  detachDragListeners()
  if (suppressTimer) clearTimeout(suppressTimer)
})
</script>

<template>
  <div class="kline-chart">
    <div class="kline-toolbar">
      <div class="kline-btn-group">
        <button
          type="button"
          class="kline-btn"
          aria-label="左移"
          title="左移 (←)"
          :disabled="!canPanLeft"
          @click="onPanLeft"
        >
          ←
        </button>
        <button
          type="button"
          class="kline-btn"
          aria-label="右移"
          title="右移 (→)"
          :disabled="!canPanRight"
          @click="onPanRight"
        >
          →
        </button>
        <button
          type="button"
          class="kline-btn"
          aria-label="放大"
          title="放大 (↑ / +)"
          :disabled="!canZoomIn"
          @click="onZoomIn"
        >
          +
        </button>
        <button
          type="button"
          class="kline-btn"
          aria-label="缩小"
          title="缩小 (↓ / -)"
          :disabled="!canZoomOut"
          @click="onZoomOut"
        >
          -
        </button>
        <button
          type="button"
          class="kline-btn kline-btn-text"
          aria-label="重置视图"
          title="重置到默认显示范围"
          :disabled="totalBars === 0"
          @click="onResetZoom"
        >
          重置
        </button>
        <button
          v-if="loadOlder"
          type="button"
          class="kline-btn kline-btn-text"
          :disabled="historyLoading || (!hasOlder && visibleCount === totalBars)"
          title="显示全部可用分钟 K 线"
          @click="showAll"
        >
          {{ historyLoading ? '加载历史…' : '全部' }}
        </button>
      </div>

      <div class="kline-meta" v-if="totalBars > 0">
        <span class="kline-count">显示 {{ visibleCount }}/{{ totalBars }} 根{{ hasOlder ? ' · 还有更早数据' : '' }}</span>
        <span class="kline-dates" v-if="visibleRangeText">{{ visibleRangeText }}</span>
      </div>

      <div class="kline-range-actions">
        <button
          type="button"
          class="kline-btn kline-btn-text"
          :class="{ active: rangeMode }"
          :aria-pressed="rangeMode"
          title="开启后拖选或点击起止 K 线统计（浏览模式下可按住 Shift 拖选）"
          :disabled="totalBars === 0"
          @click="toggleRangeMode"
        >
          区间统计
        </button>
        <button
          v-if="rangeMode || rangeSelection"
          type="button"
          class="kline-btn kline-btn-text"
          :disabled="totalBars === 0"
          @click="selectVisibleRange"
        >
          当前视口
        </button>
        <button
          v-if="rangeSelection"
          type="button"
          class="kline-btn kline-btn-text"
          @click="clearRange"
        >
          清除
        </button>
      </div>
    </div>

    <div class="kline-range-stats" v-if="rangeStats">
      <div class="range-stats-head">
        <span class="range-stats-title">区间统计</span>
        <span class="range-stats-span">{{ rangeStats.startLabel }} ~ {{ rangeStats.endLabel }}</span>
        <span class="range-stats-bars">{{ rangeStats.barCount }} {{ isMinute ? '根' : '日' }}</span>
        <button
          type="button"
          class="range-stats-close"
          aria-label="关闭区间统计"
          @click="clearRange"
        >
          ×
        </button>
      </div>
      <div class="range-stats-grid">
        <span class="stat-item">
          <em>涨跌</em>
          <b :class="trendClass(rangeStats.changePct)">
            {{ rangeStats.changePct != null && rangeStats.changePct > 0 ? '+' : '' }}{{ pctNum(rangeStats.changePct, 2) }}
            ({{ signed(rangeStats.changeAmount, 2) }})
          </b>
        </span>
        <span class="stat-item">
          <em>振幅</em>
          <b>{{ pctNum(rangeStats.amplitudePct, 2) }}</b>
        </span>
        <span class="stat-item">
          <em>最高</em>
          <b>{{ num(rangeStats.high, 2) }}<small v-if="rangeStats.highLabel"> {{ rangeStats.highLabel }}</small></b>
        </span>
        <span class="stat-item">
          <em>最低</em>
          <b>{{ num(rangeStats.low, 2) }}<small v-if="rangeStats.lowLabel"> {{ rangeStats.lowLabel }}</small></b>
        </span>
        <span class="stat-item" v-if="rangeStats.maxDrawdownPct != null && rangeStats.barCount > 1">
          <em>最大回撤</em>
          <b class="down">{{ pctNum(rangeStats.maxDrawdownPct, 2) }}</b>
        </span>
        <span class="stat-item">
          <em>收均价</em>
          <b>{{ num(rangeStats.avgClose, 2) }}</b>
        </span>
        <span class="stat-item" v-if="rangeStats.totalAmount != null">
          <em>成交额</em>
          <b>
            {{ money(rangeStats.totalAmount) }}
            <small v-if="!isMinute && rangeStats.barCount > 1 && rangeStats.avgAmount != null">
              (日均 {{ money(rangeStats.avgAmount) }})
            </small>
          </b>
        </span>
        <span class="stat-item" v-if="rangeStats.totalVolume != null">
          <em>成交量</em>
          <b>{{ money(rangeStats.totalVolume) }}</b>
        </span>
        <span class="stat-item" v-if="rangeStats.totalTurnover != null">
          <em>换手</em>
          <b>{{ pctNum(rangeStats.totalTurnover, 2) }}</b>
        </span>
        <span class="stat-item">
          <em>涨跌</em>
          <b>
            <span class="up">涨 {{ rangeStats.upBars }}</span>
            /
            <span class="down">跌 {{ rangeStats.downBars }}</span>
            <template v-if="rangeStats.flatBars > 0"> / 平 {{ rangeStats.flatBars }}</template>
          </b>
        </span>
      </div>
    </div>

    <div
      ref="stageRef"
      class="kline-stage"
      :class="{ 'is-range-mode': rangeMode }"
      @mousemove="onStageMouseMove"
    >
      <EChart
        ref="echartRef"
        :option="option"
        height="100%"
        :reset-key="resetKey"
        @chart-click="onEChartClick"
        @data-zoom="onEChartDataZoom"
        @rendered="onEChartRendered"
      />
      <div
        v-if="overlayRect"
        class="kline-range-overlay"
        :style="{
          left: `${overlayRect.left}px`,
          top: `${overlayRect.top}px`,
          width: `${overlayRect.width}px`,
          height: `${overlayRect.height}px`
        }"
      >
        <span v-if="rangeBadgeText" class="kline-range-badge">{{ rangeBadgeText }}</span>
      </div>
      <div v-if="rangeMode && !rangeSelection" class="kline-range-hint">
        在 K 线上拖选或依次点击起止点统计（Shift+拖选可随时测量，Esc 退出）
      </div>
    </div>
  </div>
</template>

<style scoped lang="less">
.kline-chart {
  display: flex;
  flex-direction: column;
  flex: 1 1 0;
  min-height: 0;
  min-width: 0;
}

.kline-toolbar {
  flex: none;
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 28px;
  padding: 2px 6px;
  border-bottom: 1px solid var(--border);
  background: var(--bg-soft);
  font-size: 11px;
  overflow-x: auto;
  white-space: nowrap;
}

.kline-btn-group,
.kline-range-actions {
  display: flex;
  align-items: center;
  gap: 3px;
  flex: none;
}

.kline-range-actions {
  margin-left: auto;
}

.kline-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 24px;
  height: 22px;
  padding: 0 5px;
  border: 1px solid var(--border);
  border-radius: 4px;
  background: var(--panel);
  color: var(--text);
  font-size: 11px;
  line-height: 1;
  cursor: pointer;

  &:hover:enabled {
    background: var(--panel-2);
    border-color: #3b5882;
  }

  &:disabled {
    opacity: 0.4;
    cursor: not-allowed;
  }

  &.active {
    color: #bae6fd;
    background: var(--selected);
    border-color: rgba(56, 189, 248, 0.55);
  }
}

.kline-btn-text {
  padding: 0 8px;
}

.kline-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--muted);
  .tabular-nums();
}

.kline-range-stats {
  flex: none;
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 5px 8px;
  border-bottom: 1px solid rgba(56, 189, 248, 0.28);
  background: rgba(15, 28, 48, 0.9);
  font-size: 11px;
  .tabular-nums();
}

.range-stats-head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  line-height: 1.3;
}

.range-stats-title {
  color: #7dd3fc;
  font-weight: 700;
}

.range-stats-span {
  color: var(--text);
}

.range-stats-bars {
  color: var(--muted);
}

.range-stats-close {
  margin-left: auto;
  border: 0;
  background: transparent;
  color: var(--muted);
  font-size: 14px;
  line-height: 1;
  cursor: pointer;
  padding: 0 4px;

  &:hover {
    color: var(--text);
  }
}

.range-stats-grid {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 14px;
  line-height: 1.4;
}

.stat-item {
  display: inline-flex;
  align-items: baseline;
  gap: 4px;

  em {
    font-style: normal;
    color: var(--muted);
  }

  b {
    font-weight: 600;
    color: var(--text);
  }

  small {
    color: var(--muted);
    font-weight: 400;
    font-size: 10px;
  }
}

.kline-stage {
  position: relative;
  flex: 1 1 0;
  min-height: 0;
  display: flex;
  flex-direction: column;

  > .chart {
    flex: 1 1 0;
    min-height: 0;
  }

  &.is-range-mode {
    cursor: crosshair;
  }
}

.kline-range-overlay {
  position: absolute;
  z-index: 4;
  pointer-events: none;
  background: rgba(56, 189, 248, 0.14);
  border-left: 1px dashed rgba(56, 189, 248, 0.85);
  border-right: 1px dashed rgba(56, 189, 248, 0.85);
  box-sizing: border-box;
}

.kline-range-badge {
  position: absolute;
  top: 4px;
  left: 50%;
  transform: translateX(-50%);
  padding: 1px 6px;
  border-radius: 3px;
  background: rgba(10, 17, 32, 0.88);
  border: 1px solid rgba(56, 189, 248, 0.45);
  color: #bae6fd;
  font-size: 10px;
  white-space: nowrap;
  .tabular-nums();
}

.kline-range-hint {
  position: absolute;
  top: 32px;
  left: 50%;
  transform: translateX(-50%);
  z-index: 5;
  padding: 3px 10px;
  border-radius: 4px;
  background: rgba(10, 17, 32, 0.84);
  border: 1px solid rgba(56, 189, 248, 0.35);
  color: #bae6fd;
  font-size: 11px;
  pointer-events: none;
  white-space: nowrap;
}

@media (max-width: 720px) {
  .kline-dates {
    display: none;
  }

  .kline-range-hint {
    white-space: normal;
    text-align: center;
    max-width: 90%;
  }
}
</style>
