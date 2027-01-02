<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import * as echarts from 'echarts'

const props = defineProps<{ option: any; className?: string; height?: string; resetKey?: string }>()
const emit = defineEmits<{
  (e: 'chart-click', params: any): void
  (e: 'data-zoom', range: { startValue: number; endValue: number } | null): void
  (e: 'rendered'): void
}>()
const el = ref<HTMLDivElement | null>(null)
let chart: echarts.ECharts | null = null
let observer: ResizeObserver | null = null
let lastResetKey: string | undefined

function getDataZoomRange(totalOverride?: number): { startValue: number; endValue: number } | null {
  if (!chart) return null
  const currentOption = chart.getOption() as any
  const total =
    totalOverride !== undefined && Number.isFinite(totalOverride)
      ? Math.floor(totalOverride)
      : Number(currentOption?.xAxis?.[0]?.data?.length || 0)
  if (!Number.isFinite(total) || total <= 0) return null

  const extent = (chart as any).getModel?.()?.getComponent?.('xAxis', 0)?.axis?.scale?.getExtent?.()
  if (Array.isArray(extent) && extent.length === 2 && Number.isFinite(extent[0]) && Number.isFinite(extent[1])) {
    const startValue = Math.max(0, Math.min(total - 1, Math.round(extent[0])))
    const endValue = Math.max(startValue, Math.min(total - 1, Math.round(extent[1])))
    return { startValue, endValue }
  }

  const dz = currentOption?.dataZoom?.[0]
  if (!dz) return null
  if (Number.isFinite(dz.startValue) && Number.isFinite(dz.endValue)) {
    const startValue = Math.max(0, Math.min(total - 1, Math.round(dz.startValue)))
    const endValue = Math.max(startValue, Math.min(total - 1, Math.round(dz.endValue)))
    return { startValue, endValue }
  }
  if (Number.isFinite(dz.start) && Number.isFinite(dz.end)) {
    const startValue = Math.max(0, Math.min(total - 1, Math.round((dz.start / 100) * (total - 1))))
    const endValue = Math.max(startValue, Math.min(total - 1, Math.round((dz.end / 100) * (total - 1))))
    return { startValue, endValue }
  }
  return null
}

function setDataZoomRange(startValue: number, endValue: number) {
  if (!chart) return
  chart.dispatchAction({ type: 'dataZoom', startValue, endValue })
}

function render() {
  if (!chart || !props.option) return
  const option = { ...props.option }
  const hasResetKey = props.resetKey !== undefined
  const shouldReset = props.resetKey !== lastResetKey
  lastResetKey = props.resetKey
  // 数据区间未变化时保留当前缩放窗口，避免切换图层/复权时把用户看的时间段重置。
  if (hasResetKey && !shouldReset && Array.isArray(option.dataZoom)) {
    const current = chart.getOption()?.dataZoom as any[] | undefined
    if (Array.isArray(current) && current.length) {
      option.dataZoom = option.dataZoom.map((zoom: any, index: number) => {
        const cur = current[index] || current[0]
        if (!cur) return zoom
        const patched = { ...zoom }
        if (Number.isFinite(cur.startValue) && Number.isFinite(cur.endValue)) {
          patched.startValue = cur.startValue
          patched.endValue = cur.endValue
          delete patched.start
          delete patched.end
        } else {
          if (cur.start !== undefined) patched.start = cur.start
          if (cur.end !== undefined) patched.end = cur.end
        }
        return patched
      })
    }
  }
  chart.setOption(option, true)
  emit('rendered')
}

onMounted(() => {
  if (!el.value) return
  chart = echarts.init(el.value, undefined, { renderer: 'canvas' })
  chart.on('click', (params: any) => emit('chart-click', params))
  chart.on('datazoom', () => emit('data-zoom', getDataZoomRange()))
  render()
  observer = new ResizeObserver(() => {
    chart?.resize()
    emit('rendered')
  })
  observer.observe(el.value)
})

watch(() => props.option, render, { deep: true })

onBeforeUnmount(() => {
  observer?.disconnect()
  chart?.dispose()
  chart = null
})

defineExpose({ getInstance: () => chart, getDataZoomRange, setDataZoomRange })
</script>

<template>
  <div ref="el" class="chart" :class="props.className" :style="props.height ? { height: props.height } : undefined"></div>
</template>
