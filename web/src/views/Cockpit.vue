<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api, qs } from '../api'
import EChart from '../components/EChart.vue'
import MetricCard from '../components/MetricCard.vue'
import StageBadge from '../components/StageBadge.vue'
import { actionClass, actionLabel, gradeClass, money, num, pct, pctNum, signed, stageColor, trendClass } from '../format'

const router = useRouter()
const date = ref('')
const loading = ref(false)
const error = ref('')

const cycle = ref<any>({})
const history = ref<any[]>([])
const themeLadder = ref<any>({ themes: [], stocks: [] })
const selectedTheme = ref('全部')
const only20cm = ref(false)
const planTab = ref<'core' | 'alt' | 'watch'>('core')
const anchors = ref<any>({})
const plan = ref<any>({})
const forecast = ref<any>({})
const analysis = ref<any>({})

const metrics = computed(() => cycle.value.metrics || {})
const candidates = computed(() => plan.value[planTab.value] || [])
const themeItems = computed(() => themeLadder.value.themes || [])
const activeStocks = computed(() => themeLadder.value.stocks || [])
const filteredStocks = computed(() => {
  let rows = activeStocks.value
  if (selectedTheme.value !== '全部') {
    rows = rows.filter((s: any) => s.theme === selectedTheme.value)
  }
  if (only20cm.value) rows = rows.filter((s: any) => s.is_20cm)
  return rows
})
const total20cm = computed(() => themeItems.value.reduce((n: number, t: any) => n + Number(t.zt_20cm || 0), 0))
const selectedThemeInfo = computed(() => {
  if (selectedTheme.value === '全部') {
    return {
      label: '全部强势题材',
      zt_count: themeLadder.value.total_zt || 0,
      zt_20cm: total20cm.value,
      max_board: Math.max(0, ...themeItems.value.map((t: any) => Number(t.max_board || 0))),
      theme_state: `${themeLadder.value.active_themes || 0} 个题材`,
      recent_zt_sum: themeItems.value.reduce((n: number, t: any) => n + Number(t.recent_zt_sum || 0), 0),
      leader_code: '',
      assist_count: 0
    }
  }
  return themeItems.value.find((t: any) => t.theme === selectedTheme.value) || {}
})

function stockByCode(code?: string) {
  if (!code) return null
  return activeStocks.value.find((s: any) => s.code === code) || null
}

const marketAnchor = computed(() => anchors.value.market_anchor || {})
const prevAnchors = computed(() =>
  (anchors.value.anchors || []).filter((a: any) => a.role === 'prev_anchor').slice(0, 4)
)
const themeAnchors = computed(() =>
  themeItems.value.map((t: any) => {
    const leader = stockByCode(t.leader_code)
    return {
      ...t,
      leader_name: leader?.name || '',
      leader_pct_chg: leader?.pct_chg,
      leader_is_20cm: Boolean(leader?.is_20cm)
    }
  })
)

function anchorStateClass(state?: string) {
  if (state === '断板' || state === '补跌') return 'badge danger'
  if (state === '分歧') return 'badge warn'
  if (state === '加速') return 'badge danger'
  return 'badge muted'
}

function daysAgo(iso: string, days: number) {
  const d = new Date(iso + 'T00:00:00')
  d.setDate(d.getDate() - days)
  return d.toISOString().slice(0, 10)
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    cycle.value = await api.get(`/api/market/cycle${qs({ date: date.value })}`)
    const day = cycle.value.date || ''
    if (!day) {
      plan.value = {}
      history.value = []
      return
    }
    const [hist, ladderData, anchorData, planData, forecastData, analysisData] = await Promise.all([
      api.get(`/api/market/history${qs({ start: daysAgo(day, 150), end: day })}`),
      api.get(`/api/themes/ladder${qs({ date: day })}`),
      api.get(`/api/anchors${qs({ date: day })}`),
      api.get(`/api/plan${qs({ date: day })}`),
      api.get(`/api/forecast${qs({ date: day })}`),
      api.get('/api/portfolio/analysis')
    ])
    history.value = hist.rows || []
    themeLadder.value = ladderData
    if (!themeItems.value.some((t: any) => t.theme === selectedTheme.value)) {
      selectedTheme.value = '全部'
    }
    anchors.value = anchorData
    plan.value = planData
    forecast.value = forecastData
    analysis.value = analysisData
  } catch (e: any) {
    error.value = e?.message || '加载失败'
  } finally {
    loading.value = false
  }
}

const emotionOption = computed(() => {
  const rows = history.value.slice(-70)
  const dates = rows.map((r) => r.date)
  const stages = rows.map((r) => r.stage)
  return {
    backgroundColor: 'transparent',
    tooltip: {
      trigger: 'axis',
      backgroundColor: 'rgba(10,17,32,0.95)',
      borderColor: 'rgba(148,163,184,0.3)',
      textStyle: { color: '#e6edf7', fontSize: 12 },
      formatter: (params: any[]) => {
        const i = params[0]?.dataIndex ?? 0
        const row = rows[i] || {}
        return `${row.date}　<b>${row.stage || '-'}</b><br/>热度 ${num(row.heat, 1)}<br/>涨停 ${row.zt_count} / 跌停 ${row.dt_count} / 炸板 ${row.broken_count}<br/>最高板 ${row.max_board}　晋级率 ${pct(row.promotion_rate_all)}<br/>昨涨停溢价 ${pctNum(row.prev_zt_median_ret)}`
      }
    },
    legend: { top: 0, textStyle: { color: '#93a4bd', fontSize: 11 } },
    grid: { left: 44, right: 50, top: 32, bottom: 28 },
    xAxis: {
      type: 'category',
      data: dates,
      axisLine: { lineStyle: { color: 'rgba(148,163,184,0.3)' } },
      axisLabel: { color: '#93a4bd', fontSize: 10, formatter: (v: string) => v.slice(5) }
    },
    yAxis: [
      {
        type: 'value', name: '热度', max: 100,
        nameTextStyle: { color: '#93a4bd', fontSize: 10 },
        axisLabel: { color: '#93a4bd', fontSize: 10 },
        splitLine: { lineStyle: { color: 'rgba(148,163,184,0.10)' } }
      },
      {
        type: 'value', name: '家数',
        nameTextStyle: { color: '#93a4bd', fontSize: 10 },
        axisLabel: { color: '#93a4bd', fontSize: 10 },
        splitLine: { show: false }
      }
    ],
    series: [
      {
        name: '涨停数',
        type: 'bar',
        yAxisIndex: 1,
        data: rows.map((r) => r.zt_count),
        itemStyle: { color: 'rgba(239,68,68,0.35)' },
        barMaxWidth: 8
      },
      {
        name: '情绪热度',
        type: 'line',
        smooth: true,
        symbol: 'circle',
        symbolSize: 5,
        data: rows.map((r, i) => ({
          value: r.heat,
          itemStyle: { color: stageColor(stages[i]) }
        })),
        lineStyle: { color: '#38bdf8', width: 2 },
        areaStyle: {
          color: {
            type: 'linear', x: 0, y: 0, x2: 0, y2: 1,
            colorStops: [
              { offset: 0, color: 'rgba(56,189,248,0.35)' },
              { offset: 1, color: 'rgba(56,189,248,0.02)' }
            ]
          }
        }
      }
    ]
  }
})

const forecastOption = computed(() => {
  const f = forecast.value || {}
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

const risk = computed(() => analysis.value || {})
const exposureMult = computed(() => Number(risk.value.exposure_mult ?? 1))
const stageForbidden = computed(() => Boolean(plan.value.forbidden))
const canOpen = computed(() => !stageForbidden.value && exposureMult.value > 0)
const adviceTop = computed(() => (risk.value.advice || []).slice(0, 3))

onMounted(load)
</script>

<template>
  <div>
    <div class="error-box" v-if="error">{{ error }}</div>
    <div class="page-head">
      <div>
        <h1>情绪周期与次日计划</h1>
        <div class="desc">数据源：盘后 market_daily / theme_daily / signals；候选股数在持仓页给出，本页只给优先级。</div>
      </div>
      <div class="toolbar">
        <div class="field">
          <label>交易日</label>
          <input class="input" type="date" v-model="date" @change="load" />
        </div>
        <button class="btn btn-primary" @click="load" :disabled="loading">{{ loading ? '加载中…' : '刷新' }}</button>
      </div>
    </div>

    <div class="panel">
      <div class="panel-body">
        <div class="grid grid-4" style="align-items:center">
          <div>
            <div class="muted tiny">当前阶段</div>
            <div style="margin-top:10px"><StageBadge :stage="cycle.stage" size="lg" /></div>
            <div class="tiny muted" style="margin-top:10px">
              原始 {{ cycle.raw_stage || '-' }} · 置信度 {{ cycle.confidence != null ? Number(cycle.confidence).toFixed(2) : '-' }}
            </div>
          </div>
          <div>
            <MetricCard label="情绪热度" :value="num(cycle.heat, 1)" foot="0–100，综合涨停/溢价/晋级/助攻" />
          </div>
          <div>
            <MetricCard label="建议仓位上限" :value="pct(cycle.position_suggestion)" foot="阶段仓位上限，个股不直接换算股数" />
          </div>
          <div>
            <MetricCard label="今日是否允许新开仓"
              :value="canOpen ? '允许' : '禁止'"
              :tone="canOpen ? 'up' : 'down'"
              :foot="stageForbidden ? '冰点/退潮禁开仓' : (exposureMult < 1 ? `回撤刹车：仓位×${exposureMult.toFixed(2)}` : '无刹车')" />
          </div>
        </div>
      </div>
    </div>

    <div class="grid grid-4" style="margin-top:16px">
      <MetricCard label="涨停家数" :value="num(metrics.zt_count)" :foot="`跌停 ${num(metrics.dt_count)} · 炸板 ${num(metrics.broken_count)}`" />
      <MetricCard label="封板率" :value="pct(metrics.seal_rate)" :foot="`炸板率 ${pct(metrics.broken_rate)}`" />
      <MetricCard label="最高板" :value="num(metrics.max_board)" :foot="`平均板 ${num(metrics.avg_board, 1)} · 3板+ ${num((metrics.zt_3_count || 0) + (metrics.zt_4plus_count || 0))}`" />
      <MetricCard label="晋级率" :value="pct(metrics.promotion_rate_all)" :foot="`1→2 ${pct(metrics.promotion_1to2)} · 2→3 ${pct(metrics.promotion_2to3)}`" />
      <MetricCard label="昨涨停溢价" :value="pctNum(metrics.prev_zt_median_ret)" :foot="`均值 ${pctNum(metrics.prev_zt_avg_ret)} · 上涨占比 ${pct(metrics.prev_zt_up_ratio)}`" :tone="Number(metrics.prev_zt_median_ret) >= 0 ? 'up' : 'down'" />
      <MetricCard label="成交额" :value="money(metrics.total_amount)" :foot="`近5日变化 ${pct(metrics.amount_chg_5d)}`" />
      <MetricCard label="市场锚" :value="cycle.anchor?.code || '-'" :small="true" :foot="`${cycle.anchor?.boards || 0} 板 · ${cycle.anchor?.state || '-'}`" />
      <MetricCard label="题材集中度" :value="pct(metrics.theme_top_concentration)" :foot="`HHI ${num(metrics.theme_hhi, 2)} · 3家+题材 ${num(metrics.theme_count_ge3)}`" />
    </div>

    <div class="grid grid-2" style="margin-top:16px">
      <div class="panel">
        <div class="panel-head">
          <div class="panel-title">60 日情绪温度曲线</div>
          <div class="tiny muted">点的颜色 = 阶段</div>
        </div>
        <div class="panel-body">
          <div class="empty" v-if="!history.length">暂无情绪历史</div>
          <EChart v-else :option="emotionOption" class="chart lg" />
        </div>
      </div>
    </div>

    <div class="grid grid-2" style="margin-top:16px">
      <div class="panel span-2">
        <div class="panel-head">
          <div class="panel-title">题材梯队</div>
          <div class="tiny muted">
            强势题材 {{ themeLadder.active_themes || 0 }} 个 · 涨停 {{ themeLadder.total_zt || 0 }} · 已过滤弱轮动
          </div>
        </div>
        <div class="panel-body tight">
          <div class="empty" v-if="!themeItems.length">暂无强势题材数据</div>
          <div v-else class="theme-ladder">
            <div class="theme-ladder-left">
              <div class="theme-list-head">
                <span>题材分类</span>
                <span class="num">涨停数</span>
              </div>
              <div class="theme-list">
                <button class="theme-item" :class="{ active: selectedTheme === '全部' }" @click="selectedTheme = '全部'">
                  <span class="theme-name">全部</span>
                  <span v-if="total20cm" class="theme-20cm">20cm {{ total20cm }}</span>
                  <span class="theme-count">{{ themeLadder.total_zt || 0 }}</span>
                </button>
                <button
                  v-for="t in themeItems"
                  :key="t.theme"
                  class="theme-item"
                  :class="{ active: selectedTheme === t.theme }"
                  :title="`${t.theme_state} · 近5日涨停 ${t.recent_zt_sum} · 最高 ${t.max_board} 板`"
                  @click="selectedTheme = t.theme"
                >
                  <span class="theme-name">{{ t.label }}</span>
                  <span v-if="t.zt_20cm" class="theme-20cm">20cm {{ t.zt_20cm }}</span>
                  <span class="theme-count">{{ t.zt_count }}</span>
                </button>
              </div>
            </div>
            <div class="theme-ladder-right">
              <div class="theme-list-head">
                <div>
                  <span class="strong">{{ selectedThemeInfo.label }}</span>
                  <span class="tiny muted" style="margin-left: 8px">
                    {{ selectedThemeInfo.zt_count || 0 }} 家 · {{ selectedThemeInfo.zt_20cm || 0 }} 个20cm
                    · 最高 {{ selectedThemeInfo.max_board || 0 }} 板
                  </span>
                </div>
                <label class="tiny muted theme-only20">
                  <input type="checkbox" v-model="only20cm" />
                  只看20cm
                </label>
              </div>
              <div class="scroll-y theme-stock-scroll">
                <table class="tbl theme-stock-table" v-if="filteredStocks.length">
                  <thead>
                    <tr>
                      <th class="rank">#</th>
                      <th>代码</th>
                      <th>名称</th>
                      <th class="num">价格</th>
                      <th class="num">涨幅</th>
                      <th class="num">成交额</th>
                      <th>涨停分析</th>
                      <th class="num">连板</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="(s, idx) in filteredStocks" :key="s.code" :class="{ 'twenty-row': s.is_20cm }">
                      <td class="rank">{{ idx + 1 }}</td>
                      <td class="mono tiny nowrap">{{ s.code }}</td>
                      <td class="nowrap">
                        <span class="strong">{{ s.name }}</span>
                        <span v-if="s.is_20cm" class="badge danger" style="margin-left: 6px">{{ s.board_label }}</span>
                        <span v-if="s.is_one_word" class="badge muted" style="margin-left: 4px">一字</span>
                        <span v-if="s.is_st" class="badge warn" style="margin-left: 4px">ST</span>
                      </td>
                      <td class="num">{{ num(s.close, 2) }}</td>
                      <td class="num" :class="trendClass(s.pct_chg)">{{ pctNum(s.pct_chg) }}</td>
                      <td class="num">{{ money(s.amount) }}</td>
                      <td class="theme-reason" :title="s.reason">{{ s.reason }}</td>
                      <td class="num">
                        <span class="badge" :class="s.boards >= 3 ? 'danger' : (s.boards >= 2 ? 'warn' : 'muted')">
                          {{ s.boards }}板
                        </span>
                      </td>
                    </tr>
                  </tbody>
                </table>
                <div v-else class="empty">当前筛选下暂无涨停股</div>
              </div>
            </div>
          </div>
        </div>
        <div class="panel-foot">
          筛选口径：批量涨停（≥3家）、有20cm、近5日持续发酵或连续强势；退潮/沉寂和弱轮动不展示。
        </div>
      </div>
      <div class="panel">
        <div class="panel-head">
          <div class="panel-title">锚定面板</div>
          <span class="badge" :class="anchorStateClass(marketAnchor.state)">{{ marketAnchor.state || '无锚' }}</span>
        </div>
        <div class="panel-body">
          <div class="anchor-hero">
            <div class="anchor-hero-main">
              <div class="anchor-hero-name">
                {{ marketAnchor.name || marketAnchor.code || '-' }}
                <span class="mono tiny muted">{{ marketAnchor.code }}</span>
              </div>
              <div class="anchor-hero-tags">
                <span class="badge danger">{{ marketAnchor.boards || 0 }}板</span>
                <span v-if="marketAnchor.is_20cm" class="badge danger">20cm</span>
                <span v-if="marketAnchor.is_one_word" class="badge muted">一字</span>
                <span class="badge info">{{ marketAnchor.theme || '-' }}</span>
              </div>
              <div class="anchor-hero-meta">
                今日 <span :class="trendClass(marketAnchor.pct_chg)">{{ pctNum(marketAnchor.pct_chg, 2) }}</span>
                · 最高板回落 {{ num(marketAnchor.max_board_drop) }}
              </div>
            </div>
            <div class="anchor-hero-state">
              <div class="anchor-hero-label">市场总锚</div>
              <div class="anchor-hero-state-text">{{ marketAnchor.broken ? '断板' : (marketAnchor.is_zt ? '涨停' : '未涨停') }}</div>
            </div>
          </div>
          <div class="anchor-prev-line">
            前锚 {{ marketAnchor.prev_name || marketAnchor.prev_code || '-' }}
            <span v-if="marketAnchor.prev_theme"> · {{ marketAnchor.prev_theme }}</span>
            <span class="badge" :class="anchorStateClass(marketAnchor.prev_state)" style="margin-left: 6px">{{ marketAnchor.prev_state || '-' }}</span>
          </div>

          <div class="anchor-section-head">
            <span>强势题材锚</span>
            <span class="tiny muted">点击切换左侧题材</span>
          </div>
          <div class="scroll-y anchor-theme-list">
            <button
              class="anchor-theme-row"
              :class="{ active: selectedTheme === '全部' }"
              @click="selectedTheme = '全部'"
            >
              <span class="anchor-theme-name">全部强势题材</span>
              <span v-if="total20cm" class="theme-20cm">20cm {{ total20cm }}</span>
              <span class="anchor-theme-stock">{{ themeLadder.active_themes || 0 }} 个题材</span>
              <span class="anchor-theme-count">{{ themeLadder.total_zt || 0 }}</span>
            </button>
            <button
              v-for="t in themeAnchors"
              :key="t.theme"
              class="anchor-theme-row"
              :class="{ active: selectedTheme === t.theme }"
              @click="selectedTheme = t.theme"
            >
              <span class="anchor-theme-name">{{ t.label }}</span>
              <span v-if="t.zt_20cm" class="theme-20cm">20cm {{ t.zt_20cm }}</span>
              <span class="anchor-theme-stock">
                {{ t.leader_name || t.leader_code || '-' }}
                <span v-if="t.leader_boards"> · {{ t.leader_boards }}板</span>
                <span v-if="t.leader_is_20cm" class="badge danger" style="margin-left: 4px">20cm</span>
              </span>
              <span class="anchor-theme-count">{{ t.zt_count }}</span>
            </button>
            <div class="empty" v-if="!themeAnchors.length">暂无强势题材锚</div>
          </div>

          <div class="anchor-section-head">
            <span>断板 / 分歧观察</span>
            <span class="tiny muted">风险锚</span>
          </div>
          <div class="anchor-risk-list">
            <div v-for="a in prevAnchors" :key="a.code + a.state" class="list-row anchor-risk-row">
              <span class="nowrap">
                <strong>{{ a.name || a.code }}</strong>
                <span class="tiny muted" style="margin-left: 5px">{{ a.code }}</span>
              </span>
              <span class="badge" :class="anchorStateClass(a.state)">{{ a.state || '-' }}</span>
              <span :class="trendClass(a.pct_chg)">{{ pctNum(a.pct_chg, 2) }}</span>
            </div>
            <div class="empty" v-if="!prevAnchors.length">暂无断板/分歧锚</div>
          </div>
          <div class="note" style="margin-top:10px">
            市场总锚代表最高板核心；题材锚代表强势题材龙一；断板/分歧用于观察风险传导。
          </div>
        </div>
      </div>
      <div class="panel">
        <div class="panel-head">
          <div class="panel-title">当前题材强度</div>
          <span class="badge info">{{ selectedThemeInfo.theme_state || '-' }}</span>
        </div>
        <div class="panel-body">
          <div class="kv" style="grid-template-columns:84px 1fr">
            <span class="k">题材</span><span class="v strong">{{ selectedThemeInfo.label || '-' }}</span>
            <span class="k">涨停 / 20cm</span><span class="v">{{ selectedThemeInfo.zt_count || 0 }} / {{ selectedThemeInfo.zt_20cm || 0 }}</span>
            <span class="k">最高板</span><span class="v">{{ selectedThemeInfo.max_board || 0 }} 板</span>
            <span class="k">近5日涨停</span><span class="v">{{ selectedThemeInfo.recent_zt_sum || 0 }} 家</span>
            <span class="k">题材龙头</span><span class="v">{{ selectedThemeInfo.leader_code || '-' }}{{ selectedThemeInfo.leader_boards ? ` · ${selectedThemeInfo.leader_boards}板` : '' }}</span>
            <span class="k">助攻家数</span><span class="v">{{ selectedThemeInfo.assist_count || 0 }}</span>
          </div>
          <div class="note" style="margin-top:12px">
            短线只看强势题材：左侧按涨停家数排序；右侧按连板高度排序，20cm 标的单独标记。
          </div>
        </div>
      </div>
    </div>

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
              <button class="btn btn-sm" @click="router.push('/portfolio')">查看持仓建议</button>
            </div>
          </template>
        </div>
      </div>
    </div>

    <div class="panel" style="margin-top:16px">
      <div class="panel-head">
        <div class="panel-title">次日候选（收盘后计划）</div>
        <div class="tabs">
          <button class="tab" :class="{ active: planTab === 'core' }" @click="planTab = 'core'">核心 {{ plan.summary?.core || 0 }}</button>
          <button class="tab" :class="{ active: planTab === 'alt' }" @click="planTab = 'alt'">备选 {{ plan.summary?.alt || 0 }}</button>
          <button class="tab" :class="{ active: planTab === 'watch' }" @click="planTab = 'watch'">观察 {{ plan.summary?.watch || 0 }}</button>
        </div>
      </div>
      <div class="panel-body tight">
        <div class="error-box" v-if="plan.forbidden" style="margin:8px">{{ plan.forbidden_reason }}</div>
        <div class="scroll-x">
          <table class="tbl" v-if="candidates.length">
            <thead>
              <tr>
                <th>代码</th><th>名称</th><th>等级</th><th class="num">评分</th><th>题材</th><th>策略</th>
                <th>买入条件</th><th class="num">参考</th><th class="num">止损</th><th class="num">目标</th><th>理由</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="c in candidates" :key="c.code">
                <td class="mono nowrap">{{ c.code }}</td>
                <td class="nowrap">{{ c.name }}</td>
                <td><span :class="gradeClass(c.grade)">{{ c.grade }}</span></td>
                <td class="num strong">{{ num(c.score, 1) }}</td>
                <td class="nowrap">{{ c.theme || '-' }}</td>
                <td class="nowrap tiny muted">{{ (c.strategies || []).join(' / ') }}</td>
                <td class="tiny">{{ c.buy_condition || '-' }}</td>
                <td class="num">{{ num(c.ref_price, 2) }}</td>
                <td class="num down">{{ num(c.stop_price, 2) }}</td>
                <td class="num up">{{ num(c.target_price, 2) }}</td>
                <td class="tiny muted" style="max-width:260px">{{ (c.reasons || []).join('；') }}</td>
              </tr>
            </tbody>
          </table>
          <div class="empty" v-else>
            当前分组暂无候选{{ plan.forbidden ? '（冰点/退潮禁止开仓）' : '' }}
          </div>
        </div>
      </div>
      <div class="panel-foot">
        计划 {{ plan.date || '-' }} · 共 {{ plan.summary?.count || 0 }} 只 · 最高分 {{ num(plan.summary?.max_score, 1) }} · 股数与预算在持仓页生成
      </div>
    </div>

    <div class="panel" style="margin-top:16px">
      <div class="panel-head">
        <div class="panel-title">持仓建议摘要</div>
        <span class="badge info">{{ risk.available ? '已导入持仓' : '未导入' }}</span>
      </div>
      <div class="panel-body">
        <div class="empty" v-if="!adviceTop.length">
          {{ risk.available ? '当前无紧急建议' : '请先在持仓页粘贴/导入券商持仓，系统会给出 HOLD/ADD/REDUCE/EXIT/STOP 与目标股数。' }}
        </div>
        <div class="advice-list" v-else>
          <div v-for="a in adviceTop" :key="a.code" class="advice-item">
            <span :class="actionClass(a.action)">{{ actionLabel(a.action) }}</span>
            <div class="grow">
              <div class="name">{{ a.code }} {{ a.name }}</div>
              <div class="reason">{{ a.reason }} · 当前权重 {{ pct(a.current_weight) }} → 目标 {{ a.target_shares }} 股</div>
            </div>
            <span class="tiny muted">止损 {{ num(a.stop_price, 2) }}</span>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
