<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import EChart from '../../../components/EChart.vue'
import MetricCard from '../../../components/MetricCard.vue'
import { api, qs } from '../../../api'
import { formatMonthDay, num } from '../../../format'
import { hasValue, moneyValue } from '../utils'

const props = withDefaults(
  defineProps<{
    day?: string
    refreshToken?: number
  }>(),
  {
    day: '',
    refreshToken: 0
  }
)

const data = ref<any>({ items: [], date: null })
const loading = ref(false)
const error = ref('')
let seq = 0

async function load() {
  const current = ++seq
  loading.value = true
  error.value = ''
  try {
    const result = await api.get(`/api/research/money-effect${qs({ end: props.day, limit: 20 })}`)
    if (current === seq) data.value = result
  } catch (e: any) {
    if (current !== seq) return
    // 赚钱效应失败不影响其他面板
    data.value = { items: [], date: null }
    error.value = e?.message || '赚钱效应加载失败'
  } finally {
    if (current === seq) loading.value = false
  }
}

watch(() => props.day, (value) => {
  if (value) void load()
})
watch(() => props.refreshToken, () => { void load() })

onMounted(() => {
  if (props.day) void load()
})

const rows = computed(() => data.value.items || [])
const latest = computed(() => {
  const list = rows.value
  return list.length ? list[list.length - 1] : {}
})
const hasIndex = computed(() => rows.value.some((r: any) => hasValue(r.index_ret)))

const option = computed(() => {
  const list = rows.value
  const dates = list.map((r: any) => r.date)
  const toPct = (value: any) => (hasValue(value) ? Number(value) * 100 : null)
  const series: any[] = [
    {
      name: '昨涨停今日溢价',
      type: 'line',
      smooth: true,
      symbol: 'circle',
      symbolSize: 5,
      connectNulls: false,
      data: list.map((r: any) => (hasValue(r.prev_zt_avg_ret) ? Number(r.prev_zt_avg_ret) : null)),
      lineStyle: { color: '#f97316', width: 2 },
      itemStyle: { color: '#f97316' }
    },
    {
      name: '连板晋级率',
      type: 'line',
      smooth: true,
      symbol: 'circle',
      symbolSize: 5,
      connectNulls: false,
      data: list.map((r: any) => toPct(r.promotion_rate_all)),
      lineStyle: { color: '#38bdf8', width: 2 },
      itemStyle: { color: '#38bdf8' }
    }
  ]
  if (hasIndex.value) {
    series.push({
      name: '上证涨跌',
      type: 'line',
      smooth: true,
      symbol: 'none',
      connectNulls: false,
      data: list.map((r: any) => (hasValue(r.index_ret) ? Number(r.index_ret) : null)),
      lineStyle: { color: '#94a3b8', width: 1.5, type: 'dashed' }
    })
  }
  return {
    backgroundColor: 'transparent',
    tooltip: {
      trigger: 'axis',
      backgroundColor: 'rgba(10,17,32,0.95)',
      borderColor: 'rgba(148,163,184,0.3)',
      textStyle: { color: '#e6edf7', fontSize: 12 },
      formatter: (params: any[]) => {
        const row = list[params[0]?.dataIndex ?? 0] || {}
        const fmt = (value: any, ratio = false) => moneyValue(value, ratio)
        return `${row.date || '-'}<br/>昨涨停今日溢价均值 ${fmt(row.prev_zt_avg_ret)} · 首板溢价 ${fmt(row.first_board_premium)}<br/>连板晋级率 ${fmt(row.promotion_rate_all, true)} · 炸板修复率 ${fmt(row.prev_broken_repair_rate, true)}<br/>涨停成交占比 ${fmt(row.limit_amount_ratio, true)} · 上证 ${fmt(row.index_ret)}<br/>涨停 ${num(row.zt_count)} / 跌停 ${num(row.dt_count)}`
      }
    },
    legend: { top: 0, textStyle: { color: '#93a4bd', fontSize: 11 } },
    grid: { left: 46, right: 24, top: 32, bottom: 28 },
    xAxis: {
      type: 'category',
      data: dates,
      axisLine: { lineStyle: { color: 'rgba(148,163,184,0.3)' } },
      axisLabel: { color: '#93a4bd', fontSize: 10, formatter: (v: string) => formatMonthDay(v) }
    },
    yAxis: {
      type: 'value',
      name: '%',
      scale: true,
      nameTextStyle: { color: '#93a4bd', fontSize: 10 },
      axisLabel: { color: '#93a4bd', fontSize: 10, formatter: (v: number) => `${v}%` },
      splitLine: { lineStyle: { color: 'rgba(148,163,184,0.10)' } }
    },
    series
  }
})
</script>

<template>
  <div class="panel" style="margin-top:16px">
    <div class="panel-head">
      <div class="panel-title">赚钱效应</div>
      <div class="tiny muted">
        {{ data.date || '-' }}
        <span v-if="loading"> · 加载中…</span>
        <span v-if="error" style="color:#fecaca"> · {{ error }}</span>
      </div>
    </div>
    <div class="panel-body">
      <div class="money-metrics">
        <MetricCard
          label="昨日涨停今日溢价均值"
          :value="moneyValue(latest.prev_zt_avg_ret)"
          :tone="hasValue(latest.prev_zt_avg_ret) ? (Number(latest.prev_zt_avg_ret) >= 0 ? 'up' : 'down') : 'muted'"
          foot="T-1 涨停股 T 日平均涨幅"
        />
        <MetricCard
          label="连板晋级率"
          :value="moneyValue(latest.promotion_rate_all, true)"
          :foot="`1→2 ${moneyValue(latest.promotion_1to2, true)} · 2→3 ${moneyValue(latest.promotion_2to3, true)} · 3→4+ ${moneyValue(latest.promotion_3to4plus, true)}`"
        />
        <MetricCard
          label="跌停 / 大面"
          :value="num(latest.dt_count)"
          foot="跌停家数；大面率为昨涨停今日跌超 7% 占比"
          :tone="Number(latest.dt_count) > 10 ? 'down' : 'muted'"
        />
        <MetricCard
          label="昨涨停大面率"
          :value="moneyValue(latest.prev_zt_big_loss_ratio, true)"
          :tone="hasValue(latest.prev_zt_big_loss_ratio) ? (Number(latest.prev_zt_big_loss_ratio) >= 0.1 ? 'down' : 'up') : 'muted'"
          foot="T-1 涨停股 T 日跌幅超 7% 占比"
        />
        <MetricCard
          label="首板溢价"
          :value="moneyValue(latest.first_board_premium)"
          :tone="hasValue(latest.first_board_premium) ? (Number(latest.first_board_premium) >= 0 ? 'up' : 'down') : 'muted'"
          foot="昨日首板股今日平均涨幅"
        />
        <MetricCard
          label="炸板修复率"
          :value="moneyValue(latest.prev_broken_repair_rate, true)"
          foot="昨日炸板股今日涨停占比"
        />
        <MetricCard
          label="涨停成交占比"
          :value="moneyValue(latest.limit_amount_ratio, true)"
          foot="涨停成交额 / 全市场成交额"
        />
      </div>
      <div class="empty" v-if="!rows.length">暂无赚钱效应数据</div>
      <EChart v-else :option="option" class="chart money-chart" />
    </div>
    <div class="panel-foot">
      口径：T-1 涨停 / 炸板样本在 T 日表现；无样本显示「无样本」，曲线空值断开不补 0。
    </div>
  </div>
</template>

<style scoped lang="less">
.money-metrics {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 10px;
}
.money-chart { height: 300px; }

@media (max-width: 1180px) {
  .money-metrics { grid-template-columns: repeat(3, minmax(0, 1fr)); }
}
@media (max-width: 860px) {
  .money-metrics { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .money-chart { height: 260px; }
}
</style>
