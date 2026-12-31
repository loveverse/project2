<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { api, qs } from '../../../api'
import EChart from '../../../components/EChart.vue'
import MetricCard from '../../../components/MetricCard.vue'
import StageBadge from '../../../components/StageBadge.vue'
import { daysAgoIso, formatMonthDay, money, num, pct, pctNum, stageColor, trendClass } from '../../../format'

const props = withDefaults(defineProps<{ date?: string; refreshToken?: number }>(), {
  date: '',
  refreshToken: 0
})

const code = ref('')
const loading = ref(false)
const error = ref('')

const cycle = ref<any>({})
const history = ref<any[]>([])
const themes = ref<any[]>([])
const dataStatus = ref<any>({ counts: {}, coverage: {}, quality: {}, gaps: {} })
const forecast = ref<any>({})

interface StockDetail {
  available: boolean
  code: string
  stock?: {
    name?: string
    close?: number | null
    pct_chg?: number | null
    theme?: string
    boards?: number | null
    is_zt?: boolean
    amount?: number | null
  }
  theme?: { theme?: string }
  history?: { date: string; close: number | null }[]
}

const stock = ref<StockDetail>({ available: false, code: '' })
const stockLoading = ref(false)

const metrics = computed(() => cycle.value.metrics || {})
const recent = computed(() => history.value.slice(-20).reverse())
const themesTop = computed(() => themes.value.slice(0, 12))

async function load() {
  loading.value = true
  error.value = ''
  try {
    cycle.value = await api.get(`/api/market/cycle${qs({ date: props.date })}`)
    const day = cycle.value.date || ''
    if (!day) {
      history.value = []
      themes.value = []
      return
    }
    const [hist, themeData, statusData, forecastData] = await Promise.all([
      api.get(`/api/market/history${qs({ start: daysAgoIso(day, 120), end: day })}`),
      api.get(`/api/themes${qs({ date: day })}`),
      api.get('/api/data/status'),
      api.get(`/api/forecast${qs({ date: day })}`)
    ])
    history.value = hist.rows || []
    themes.value = themeData.themes || []
    dataStatus.value = statusData
    forecast.value = forecastData
  } catch (e: any) {
    error.value = e?.message || '加载失败'
  } finally {
    loading.value = false
  }
}

async function loadStock() {
  if (!code.value) return
  stockLoading.value = true
  error.value = ''
  try {
    stock.value = await api.get<StockDetail>(`/api/stocks/${code.value}${qs({ date: cycle.value.date || props.date })}`)
  } catch (e: any) {
    error.value = e?.message || '个股查询失败'
  } finally {
    stockLoading.value = false
  }
}

const periodOption = computed(() => {
  const rows = history.value.slice(-60)
  const stages = rows.map((r) => r.stage)
  return {
    backgroundColor: 'transparent',
    tooltip: {
      trigger: 'axis', backgroundColor: 'rgba(10,17,32,0.95)', borderColor: 'rgba(148,163,184,0.3)',
      textStyle: { color: '#e6edf7', fontSize: 12 }
    },
    legend: { top: 0, textStyle: { color: '#93a4bd', fontSize: 11 } },
    grid: { left: 44, right: 50, top: 32, bottom: 28 },
    xAxis: {
      type: 'category', data: rows.map((r) => r.date),
      axisLabel: { color: '#93a4bd', fontSize: 10, formatter: (v: string) => formatMonthDay(v) },
      axisLine: { lineStyle: { color: 'rgba(148,163,184,0.3)' } }
    },
    yAxis: [
      { type: 'value', name: '热度', max: 100, nameTextStyle: { color: '#93a4bd', fontSize: 10 }, axisLabel: { color: '#93a4bd', fontSize: 10 }, splitLine: { lineStyle: { color: 'rgba(148,163,184,0.10)' } } },
      { type: 'value', name: '家数', nameTextStyle: { color: '#93a4bd', fontSize: 10 }, axisLabel: { color: '#93a4bd', fontSize: 10 }, splitLine: { show: false } }
    ],
    series: [
      { name: '涨停', type: 'bar', yAxisIndex: 1, data: rows.map((r) => r.zt_count), itemStyle: { color: 'rgba(239,68,68,0.32)' }, barMaxWidth: 8 },
      { name: '跌停', type: 'bar', yAxisIndex: 1, data: rows.map((r) => -Number(r.dt_count || 0)), itemStyle: { color: 'rgba(34,197,94,0.32)' }, barMaxWidth: 8 },
      {
        name: '热度', type: 'line', smooth: true, symbol: 'circle', symbolSize: 4,
        data: rows.map((r, i) => ({ value: r.heat, itemStyle: { color: stageColor(stages[i]) } })),
        lineStyle: { color: '#38bdf8', width: 2 }
      }
    ]
  }
})

const stockOption = computed(() => {
  const rows = stock.value.history || []
  return {
    backgroundColor: 'transparent',
    tooltip: { trigger: 'axis', backgroundColor: 'rgba(10,17,32,0.95)', textStyle: { color: '#e6edf7', fontSize: 12 } },
    grid: { left: 52, right: 20, top: 20, bottom: 26 },
    xAxis: {
      type: 'category', data: rows.map((r) => r.date),
      axisLabel: { color: '#93a4bd', fontSize: 10, formatter: (v: string) => formatMonthDay(v) },
      axisLine: { lineStyle: { color: 'rgba(148,163,184,0.2)' } }
    },
    yAxis: { type: 'value', scale: true, axisLabel: { color: '#93a4bd', fontSize: 10 }, splitLine: { lineStyle: { color: 'rgba(148,163,184,0.10)' } } },
    series: [{
      type: 'line', smooth: true, symbol: 'none', data: rows.map((r) => r.close),
      lineStyle: { color: '#38bdf8', width: 2 }, areaStyle: { color: 'rgba(56,189,248,0.10)' }
    }]
  }
})

const countRows = computed(() => {
  const counts = dataStatus.value.counts || {}
  return Object.entries(counts).map(([k, v]) => ({ name: k, value: v }))
})

onMounted(load)

watch(
  () => props.refreshToken,
  (value) => {
    if (value > 0) void load()
  }
)
</script>

<template>
  <div>
    <div class="error-box" v-if="error">{{ error }}</div>

    <div class="review-head">
      <div>
        <h2>复盘与数据质检</h2>
        <div class="desc">复盘情绪与题材、查个股历史、核对数据缺口；不做事后合理化，只沉淀规则。</div>
      </div>
    </div>

    <div class="panel">
      <div class="panel-body">
        <div class="grid grid-4" style="align-items:center">
          <div>
            <div class="muted tiny">当日阶段</div>
            <div style="margin-top:10px"><StageBadge :stage="cycle.stage" size="lg" /></div>
            <div class="tiny muted" style="margin-top:10px">热度 {{ num(cycle.heat, 1) }} · 置信度 {{ num(cycle.confidence, 2) }} · 仓位上限 {{ pct(cycle.position_suggestion) }}</div>
          </div>
          <MetricCard label="涨停 / 跌停" :value="`${num(metrics.zt_count)} / ${num(metrics.dt_count)}`" :foot="`炸板 ${num(metrics.broken_count)} · 封板率 ${pct(metrics.seal_rate)}`" />
          <MetricCard label="最高板 / 3板+" :value="`${num(metrics.max_board)} / ${num((metrics.zt_3_count || 0) + (metrics.zt_4plus_count || 0))}`" :foot="`平均板 ${num(metrics.avg_board, 1)}`" />
          <MetricCard label="昨涨停溢价" :value="pctNum(metrics.prev_zt_median_ret)" :tone="Number(metrics.prev_zt_median_ret) >= 0 ? 'up' : 'down'" :foot="`上涨占比 ${pct(metrics.prev_zt_up_ratio)} · 大面 ${pct(metrics.prev_zt_big_loss_ratio)}`" />
        </div>
      </div>
      <div class="panel-foot">
        成交额 {{ money(metrics.total_amount) }} · 5日变化 {{ pct(metrics.amount_chg_5d) }} · 题材集中度 {{ pct(metrics.theme_top_concentration) }} · 助攻 {{ num(metrics.assist_score, 1) }}
      </div>
    </div>

    <div class="grid grid-2" style="margin-top:16px">
      <div class="panel">
        <div class="panel-head">
          <div class="panel-title">情绪周期走势</div>
          <div class="tiny muted">近 60 日；红=涨停 绿=跌停</div>
        </div>
        <div class="panel-body">
          <div class="empty" v-if="!history.length">暂无历史</div>
          <EChart v-else :option="periodOption" class="chart" />
        </div>
      </div>
      <div class="panel">
        <div class="panel-head">
          <div class="panel-title">次日情景（当日视角）</div>
          <span class="tiny muted">样本 {{ forecast.samples ?? '-' }}</span>
        </div>
        <div class="panel-body">
          <div class="empty" v-if="!forecast.available">暂无预测</div>
          <template v-else>
            <div class="risk-row"><span class="k">升温 / 延续 / 降温</span>
              <div class="riskbar"><span :style="{ width: Math.min(100, Number(forecast.stage_up_prob || 0) * 100) + '%' }"></span></div>
              <span class="v">{{ pct(forecast.stage_up_prob) }} / {{ pct(forecast.stage_flat_prob) }} / {{ pct(forecast.stage_down_prob) }}</span>
            </div>
            <div class="kv" style="margin-top:10px">
              <span class="k">涨停区间</span><span class="v">{{ num(forecast.zt_p25) }} / {{ num(forecast.zt_p50) }} / {{ num(forecast.zt_p75) }}</span>
              <span class="k">溢价区间</span><span class="v">{{ pctNum(forecast.premium_p25) }} / {{ pctNum(forecast.premium_p50) }} / {{ pctNum(forecast.premium_p75) }}</span>
              <span class="k">最可能次日</span><span class="v">{{ forecast.next_stage_top || '-' }}</span>
              <span class="k">分桶</span><span class="v">{{ forecast.stage }} · {{ forecast.bucket }}</span>
            </div>
            <div class="note" style="margin-top:10px">预测只是历史分桶概率，不构成确定性承诺；实际以次日竞价与盘中为准。</div>
          </template>
        </div>
      </div>
    </div>

    <div class="grid grid-2" style="margin-top:16px">
      <div class="panel">
        <div class="panel-head">
          <div class="panel-title">近 20 日情绪表</div>
        </div>
        <div class="panel-body tight">
          <div class="scroll-y" style="max-height:360px">
            <table class="tbl" v-if="recent.length">
              <thead><tr><th>日期</th><th>阶段</th><th class="num">热度</th><th class="num">涨停</th><th class="num">跌停</th><th class="num">炸板</th><th class="num">最高板</th><th class="num">晋级率</th><th class="num">溢价</th></tr></thead>
              <tbody>
                <tr v-for="r in recent" :key="r.date">
                  <td class="nowrap">{{ r.date }}</td>
                  <td><StageBadge :stage="r.stage" /></td>
                  <td class="num">{{ num(r.heat, 1) }}</td>
                  <td class="num up">{{ num(r.zt_count) }}</td>
                  <td class="num down">{{ num(r.dt_count) }}</td>
                  <td class="num">{{ num(r.broken_count) }}</td>
                  <td class="num">{{ num(r.max_board) }}</td>
                  <td class="num">{{ pct(r.promotion_rate_all) }}</td>
                  <td class="num" :class="trendClass(r.prev_zt_median_ret)">{{ pctNum(r.prev_zt_median_ret) }}</td>
                </tr>
              </tbody>
            </table>
            <div class="empty" v-else>暂无历史</div>
          </div>
        </div>
      </div>

      <div class="panel">
        <div class="panel-head">
          <div class="panel-title">题材复盘</div>
          <span class="tiny muted">{{ themes.length }} 个题材</span>
        </div>
        <div class="panel-body tight">
          <div class="scroll-y" style="max-height:360px">
            <table class="tbl" v-if="themesTop.length">
              <thead><tr><th>题材</th><th class="num">涨停</th><th class="num">最高板</th><th>龙头</th><th class="num">助攻</th><th class="num">热度</th><th>状态</th></tr></thead>
              <tbody>
                <tr v-for="t in themesTop" :key="t.theme">
                  <td class="nowrap strong">{{ t.theme }}</td>
                  <td class="num up">{{ num(t.zt_count) }}</td>
                  <td class="num">{{ num(t.max_board) }}</td>
                  <td class="tiny nowrap">{{ t.leader_code || '-' }} {{ t.leader_boards ? `· ${t.leader_boards}板` : '' }}</td>
                  <td class="num">{{ num(t.assist_count) }}</td>
                  <td class="num">{{ num(t.heat, 1) }}</td>
                  <td>
                    <span class="badge" :class="t.divergence_flag ? 'warn' : 'muted'">{{ t.divergence_flag ? '分歧' : (Number(t.zt_count) >= 3 ? '主升' : '跟踪') }}</span>
                  </td>
                </tr>
              </tbody>
            </table>
            <div class="empty" v-else>暂无题材数据</div>
          </div>
        </div>
      </div>
    </div>

    <div class="grid grid-2" style="margin-top:16px">
      <div class="panel">
        <div class="panel-head">
          <div class="panel-title">个股复盘查询</div>
          <div class="toolbar">
            <el-input v-model="code" size="small" placeholder="输入代码，如 600519" style="width:160px" />
            <el-button size="small" :loading="stockLoading" @click="loadStock">{{ stockLoading ? '查询中…' : '查询' }}</el-button>
          </div>
        </div>
        <div class="panel-body">
          <div class="empty" v-if="!stock.available">输入代码查看个股 30 日走势、题材归属与当日特征。</div>
          <template v-else>
            <div class="kv">
              <span class="k">代码 / 名称</span><span class="v">{{ stock.code }} {{ stock.stock?.name || '' }}</span>
              <span class="k">收盘 / 涨幅</span><span class="v">{{ num(stock.stock?.close, 2) }} · {{ pct(stock.stock?.pct_chg != null ? stock.stock.pct_chg / 100 : null) }}</span>
              <span class="k">题材</span><span class="v">{{ stock.stock?.theme || stock.theme?.theme || '-' }}</span>
              <span class="k">板数 / 涨停</span><span class="v">{{ num(stock.stock?.boards) }} · {{ stock.stock?.is_zt ? '涨停' : '未涨停' }}</span>
              <span class="k">成交额</span><span class="v">{{ money(stock.stock?.amount) }}</span>
            </div>
            <EChart :option="stockOption" class="chart sm" style="margin-top:10px" />
          </template>
        </div>
      </div>

      <div class="panel">
        <div class="panel-head">
          <div class="panel-title">数据质检</div>
          <span class="badge" :class="dataStatus.ready ? 'success' : 'danger'">{{ dataStatus.ready ? '就绪' : '未就绪' }}</span>
        </div>
        <div class="panel-body">
          <div class="kv">
            <span class="k">行情覆盖</span><span class="v">{{ dataStatus.coverage?.market?.start || '-' }} ~ {{ dataStatus.coverage?.market?.end || '-' }}</span>
            <span class="k">交易日历</span><span class="v">{{ dataStatus.coverage?.calendar?.start || '-' }} ~ {{ dataStatus.coverage?.calendar?.end || '-' }}（{{ dataStatus.coverage?.calendar?.n || 0 }} 天）</span>
            <span class="k">竞价最新</span><span class="v">{{ dataStatus.quality?.auction_latest || '-' }}</span>
            <span class="k">近 120 日缺口</span><span class="v" :class="dataStatus.gaps?.count ? 'down' : ''">{{ dataStatus.gaps?.count || 0 }} 天</span>
            <span class="k">不完整快照</span><span class="v" :class="dataStatus.quality?.portfolio_partial ? 'down' : ''">{{ dataStatus.quality?.portfolio_partial || 0 }}</span>
          </div>
          <div class="chips" style="margin-top:10px" v-if="(dataStatus.gaps?.recent_missing_days || []).length">
            <span class="chip muted" v-for="d in dataStatus.gaps.recent_missing_days.slice(0, 12)" :key="d">{{ d }}</span>
          </div>
          <div class="chips" style="margin-top:10px" v-if="(dataStatus.quality?.auction || []).length">
            <span class="chip" v-for="a in dataStatus.quality.auction" :key="a.quality">{{ a.quality }} {{ a.n }}</span>
          </div>
          <div style="margin-top:12px">
            <div class="tiny muted" style="margin-bottom:6px">表行数</div>
            <div class="chips">
              <span class="chip muted" v-for="c in countRows" :key="c.name">{{ c.name }} {{ c.value }}</span>
            </div>
          </div>
          <div class="note" style="margin-top:10px">
            发现缺口先补 daily_bars 再重建 features；竞价质量 real/proxy/none 会进入回测报告，禁止混用口径。
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped lang="less">
.review-head {
  display: flex; align-items: flex-end; justify-content: space-between; gap: 16px;
  margin: 28px 0 14px; padding-top: 18px; border-top: 1px solid var(--border);

  h2 { margin: 0; font-size: 20px; letter-spacing: 0.5px; }
  .desc { color: var(--muted); font-size: 12px; margin-top: 4px; }
}
</style>
