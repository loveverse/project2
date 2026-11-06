<script setup lang="ts">
import { computed } from 'vue'
import EChart from '../../../components/EChart.vue'
import { num, pct, pctNum } from '../../../format'

const props = withDefaults(
  defineProps<{
    forecast?: any
    risk?: any
    exposureMult?: number
    canOpen?: boolean
  }>(),
  {
    forecast: () => ({}),
    risk: () => ({}),
    exposureMult: 1,
    canOpen: false
  }
)

const emit = defineEmits<{
  (e: 'open-portfolio'): void
}>()

const forecastOption = computed(() => {
  const f = props.forecast || {}
  const values = [f.stage_up_prob || 0, f.stage_flat_prob || 0, f.stage_down_prob || 0]
  return {
    backgroundColor: 'transparent',
    tooltip: {
      trigger: 'axis',
      backgroundColor: 'rgba(10,17,32,0.95)',
      textStyle: { color: '#e6edf7', fontSize: 12 },
      formatter: (p: any) => `${p[0].name}：${(p[0].value * 100).toFixed(1)}%`
    },
    grid: { left: 50, right: 20, top: 16, bottom: 24 },
    xAxis: {
      type: 'category', data: ['升温', '延续', '降温'],
      axisLabel: { color: '#93a4bd', fontSize: 11 },
      axisLine: { lineStyle: { color: 'rgba(148,163,184,0.2)' } }
    },
    yAxis: {
      type: 'value', max: 1,
      axisLabel: { color: '#93a4bd', fontSize: 10, formatter: (v: number) => `${(v * 100).toFixed(0)}%` },
      splitLine: { lineStyle: { color: 'rgba(148,163,184,0.10)' } }
    },
    series: [{
      type: 'bar', data: values, barWidth: 34,
      itemStyle: {
        color: (p: any) => ['#f97316', '#38bdf8', '#22c55e'][p.dataIndex],
        borderRadius: [6, 6, 0, 0]
      },
      label: { show: true, position: 'top', color: '#cbd5e1', fontSize: 11, formatter: (p: any) => `${(p.value * 100).toFixed(1)}%` }
    }]
  }
})
</script>

<template>
  <div class="grid grid-2" style="margin-top:16px">
    <div class="panel">
      <div class="panel-head">
        <div class="panel-title">次日情景预测</div>
        <span class="tiny muted">样本 {{ forecast.samples ?? '-' }} · {{ forecast.fallback || '' }}</span>
      </div>
      <div class="panel-body">
        <div class="empty" v-if="!forecast.available">暂无预测</div>
        <template v-else>
          <EChart :option="forecastOption" class="chart sm" />
          <div class="kv" style="margin-top:8px">
            <span class="k">涨停区间</span><span class="v">{{ forecast.zt_p25 }} / {{ forecast.zt_p50 }} / {{ forecast.zt_p75 }}（P25/P50/P75）</span>
            <span class="k">溢价区间</span><span class="v">{{ pctNum(forecast.premium_p25) }} / {{ pctNum(forecast.premium_p50) }} / {{ pctNum(forecast.premium_p75) }}</span>
          </div>
        </template>
      </div>
    </div>
    <div class="panel">
      <div class="panel-head">
        <div class="panel-title">组合风险与开仓许可</div>
        <span class="badge" :class="canOpen ? 'success' : 'danger'">{{ canOpen ? '可开仓' : '禁新开' }}</span>
      </div>
      <div class="panel-body">
        <div class="empty" v-if="!risk.available">暂无持仓快照，请先在持仓页导入</div>
        <template v-else>
          <div class="risk-row">
            <span class="k">总仓位</span>
            <div class="riskbar"><span :style="{ width: Math.min(100, Number(risk.gross_exposure || 0) * 100) + '%' }"></span></div>
            <span class="v">{{ pct(risk.gross_exposure) }}</span>
          </div>
          <div class="risk-row">
            <span class="k">单票最大</span>
            <div class="riskbar"><span :style="{ width: Math.min(100, Number(risk.single_max || 0) * 100 / 0.3) + '%' }"></span></div>
            <span class="v">{{ pct(risk.single_max) }} / 30%</span>
          </div>
          <div class="risk-row">
            <span class="k">题材最大</span>
            <div class="riskbar"><span :style="{ width: Math.min(100, Number(risk.theme_max || 0) * 100 / 0.5) + '%' }"></span></div>
            <span class="v">{{ pct(risk.theme_max) }} / 50%</span>
          </div>
          <div class="kv" style="margin-top:10px">
            <span class="k">总资产</span><span class="v">{{ num(risk.equity, 2) }}</span>
            <span class="k">可用资金</span><span class="v">{{ num(risk.cash, 2) }}</span>
            <span class="k">刹车倍数</span><span class="v">×{{ exposureMult.toFixed(2) }}</span>
            <span class="k">建议摘要</span><span class="v">止损 {{ risk.summary?.STOP || 0 }} · 清仓 {{ risk.summary?.EXIT || 0 }} · 减仓 {{ risk.summary?.REDUCE || 0 }} · 加仓 {{ risk.summary?.ADD || 0 }}</span>
          </div>
          <div style="margin-top:8px">
            <button class="btn btn-sm" @click="emit('open-portfolio')">查看持仓建议</button>
          </div>
        </template>
      </div>
    </div>
  </div>
</template>
