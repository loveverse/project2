<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import * as echarts from 'echarts'

const props = defineProps<{ option: any; className?: string; height?: string; resetKey?: string }>()
const emit = defineEmits<{ (e: 'chart-click', params: any): void }>()
const el = ref<HTMLDivElement | null>(null)
let chart: echarts.ECharts | null = null
let observer: ResizeObserver | null = null
let lastResetKey: string | undefined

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
        for (const key of ['start', 'end', 'startValue', 'endValue'] as const) {
          if (cur[key] !== undefined) patched[key] = cur[key]
        }
        return patched
      })
    }
  }
  chart.setOption(option, true)
}

onMounted(() => {
  if (!el.value) return
  chart = echarts.init(el.value, undefined, { renderer: 'canvas' })
  chart.on('click', (params: any) => emit('chart-click', params))
  render()
  observer = new ResizeObserver(() => chart?.resize())
  observer.observe(el.value)
})

watch(() => props.option, render, { deep: true })

onBeforeUnmount(() => {
  observer?.disconnect()
  chart?.dispose()
  chart = null
})
</script>

<template>
  <div ref="el" class="chart" :class="props.className" :style="props.height ? { height: props.height } : undefined"></div>
</template>
