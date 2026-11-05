<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, qs } from '../api'
import EChart from '../components/EChart.vue'
import MetricCard from '../components/MetricCard.vue'
import StageBadge from '../components/StageBadge.vue'
import Review from './Review.vue'
import {
  actionClass, actionLabel, gradeClass, money, num, pct, pctNum, signed, stageColor, trendClass
} from '../format'

const route = useRoute()
const router = useRouter()
const activeTab = ref<'today' | 'review'>(route.query.tab === 'review' ? 'review' : 'today')
const tabSubtitle = computed(() => activeTab.value === 'today'
  ? '情绪周期 · 次日计划 · 盘中实时 · 锚定面板'
  : '情绪复盘 · 题材复盘 · 个股复盘 · 数据质检')

watch(
  () => route.query.tab,
  (value) => { activeTab.value = value === 'review' ? 'review' : 'today' }
)

function setTab(tab: 'today' | 'review') {
  if (activeTab.value === tab) return
  activeTab.value = tab
  const query = { ...route.query }
  if (tab === 'review') query.tab = 'review'
  else delete query.tab
  void router.replace({ query })
}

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

// 盘中实时面板：独立加载，失败不影响主驾驶舱
const intraday = ref<any>({ available: false, market: {}, themes: [], stocks: [] })
const intradayHistory = ref<any[]>([])
const intradayLoading = ref(false)
const intradayError = ref('')
const intradayTheme = ref<{ code: string; name: string }>({ code: '', name: '' })
const intradayCollapsed = ref(true)
let intradayTimer: number | undefined

// 赚钱效应（独立加载，失败只影响本面板）
const moneyEffect = ref<any>({ items: [], date: null })
const moneyLoading = ref(false)
const moneyError = ref('')

// 主线/双龙（独立加载）
const mainline = ref<any>({ date: null, regime: null, mainline_theme: null, mainlines: [], dragons: [], relations: [] })
const mainlineLoading = ref(false)
const mainlineError = ref('')
const coreTheme = ref('')

const metrics = computed(() => cycle.value.metrics || {})
const marketIndices = computed(() => cycle.value.indices || [])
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
      loadIntraday()
      void loadResearch()
      return
    }
    const [hist, ladderData, anchorData, planData, forecastData, analysisData] = await Promise.all([
      api.get(`/api/market/history${qs({ start: daysAgo(day, 150), end: day })}`),
      api.get(`/api/themes/ladder${qs({ date: day })}`),
      api.get(`/api/anchors${qs({ date: day })}`),
      api.get(`/api/plan${qs({ date: day })}`),
      api.get(`/api/forecast${qs({ date: day })}`),
      api.get('/api/portfolio/analysis'),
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
    // 盘中数据独立加载，不阻塞也不影响主面板
    loadIntraday()
    // 赚钱效应 / 主线与双龙独立加载，失败不阻塞驾驶舱
    void loadResearch()
  } catch (e: any) {
    error.value = e?.message || '加载失败'
  } finally {
    loading.value = false
  }
}

async function loadIntraday() {
  intradayLoading.value = true
  intradayError.value = ''
  try {
    const [status, hist] = await Promise.all([
      api.get(`/api/intraday/status${qs({ date: date.value })}`),
      api.get(`/api/intraday/history${qs({ date: date.value })}`)
    ])
    intraday.value = status || { available: false, market: {}, themes: [], stocks: [] }
    intradayHistory.value = (hist && hist.rows) || []
    intradayCollapsed.value = !intraday.value.available
  } catch (e: any) {
    // 盘中接口失败只提示，不影响主驾驶舱
    intradayError.value = e?.message || '盘中数据加载失败'
  } finally {
    intradayLoading.value = false
  }
}

async function loadMoneyEffect() {
  moneyLoading.value = true
  moneyError.value = ''
  const day = cycle.value.date || date.value || ''
  try {
    moneyEffect.value = await api.get(`/api/research/money-effect${qs({ end: day, limit: 20 })}`)
  } catch (e: any) {
    // 赚钱效应失败不影响其他面板
    moneyEffect.value = { items: [], date: null }
    moneyError.value = e?.message || '赚钱效应加载失败'
  } finally {
    moneyLoading.value = false
  }
}

async function loadMainline() {
  const day = cycle.value.date || date.value || ''
  mainlineLoading.value = true
  mainlineError.value = ''
  try {
    mainline.value = await api.get(`/api/research/mainline${qs({ date: day })}`)
    const themes = mainlineThemes.value
    if (!themes.includes(coreTheme.value)) {
      coreTheme.value = themes[0] || ''
    }
  } catch (e: any) {
    mainline.value = { date: null, regime: null, mainline_theme: null, mainlines: [], dragons: [], relations: [] }
    mainlineError.value = e?.message || '主线数据加载失败'
  } finally {
    mainlineLoading.value = false
  }
}

async function loadResearch() {
  await Promise.all([loadMoneyEffect(), loadMainline()])
}

function openStock(code?: string) {
  if (!code) return
  router.push(`/stocks?code=${encodeURIComponent(code)}`)
}

const intradayMarket = computed(() => intraday.value.market || {})
const intradayThemes = computed(() => (intraday.value.themes || []).slice(0, 10))
const intradayStocks = computed(() => (intraday.value.stocks || []).slice(0, 10))
const intradayTime = computed(() => String(intraday.value.ts || '').slice(11, 16))
const intradayNext = computed(() => String(intraday.value.next_sync || '').slice(11, 16) || '-')
const intradayTrading = computed(() => {
  const status = intraday.value.market_status
  return status === '交易中' || status === '集合竞价'
})
const showIntraday = computed(() => Boolean(intraday.value.available) || intradayTrading.value)

function intradayStatusClass(status?: string) {
  if (status === '交易中') return 'badge success'
  if (status === '集合竞价') return 'badge warn'
  return 'badge muted'
}

function intradayStateClass(state?: string) {
  if (state === '加强') return 'badge success'
  if (state === '发酵') return 'badge danger'
  if (state === '分歧') return 'badge warn'
  return 'badge muted'
}

function intradayStockState(stock: any) {
  if (stock.is_dt) return { label: '跌停', cls: 'badge success' }
  if (stock.is_zt) return { label: '涨停', cls: 'badge danger' }
  if (stock.is_broken) return { label: '炸板', cls: 'badge warn' }
  const pct = Number(stock.pct_chg)
  if (!Number.isNaN(pct) && pct >= 5) return { label: '强势', cls: 'badge danger' }
  if (!Number.isNaN(pct) && pct <= -5) return { label: '弱势', cls: 'badge success' }
  return { label: '普通', cls: 'badge muted' }
}

function selectIntradayTheme(theme: any) {
  intradayTheme.value = { code: theme.theme_code || '', name: theme.theme_name || '' }
}

const intradayOption = computed(() => {
  const rows = intradayHistory.value || []
  const times = rows.map((r: any) => String(r.ts || '').slice(11, 16))
  return {
    backgroundColor: 'transparent',
    tooltip: {
      trigger: 'axis',
      backgroundColor: 'rgba(10,17,32,0.95)',
      borderColor: 'rgba(148,163,184,0.3)',
      textStyle: { color: '#e6edf7', fontSize: 12 },
      formatter: (params: any[]) => {
        const row = rows[params[0]?.dataIndex ?? 0] || {}
        return `${String(row.ts || '').slice(11, 16)}　<b>${row.stage_est || '-'}</b><br/>涨停 ${num(row.zt_count)} / 炸板 ${num(row.broken_count)} / 跌停 ${num(row.dt_count)}<br/>上涨 ${num(row.up_count)} / 下跌 ${num(row.down_count)}<br/>热度 ${num(row.heat, 1)}　成交额 ${money(row.total_amount)}`
      }
    },
    legend: { top: 0, textStyle: { color: '#93a4bd', fontSize: 11 } },
    grid: { left: 40, right: 42, top: 32, bottom: 24 },
    xAxis: {
      type: 'category',
      data: times,
      axisLine: { lineStyle: { color: 'rgba(148,163,184,0.3)' } },
      axisLabel: { color: '#93a4bd', fontSize: 10 }
    },
    yAxis: [
      {
        type: 'value', name: '家数',
        nameTextStyle: { color: '#93a4bd', fontSize: 10 },
        axisLabel: { color: '#93a4bd', fontSize: 10 },
        splitLine: { lineStyle: { color: 'rgba(148,163,184,0.10)' } }
      },
      {
        type: 'value', name: '热度', max: 100,
        nameTextStyle: { color: '#93a4bd', fontSize: 10 },
        axisLabel: { color: '#93a4bd', fontSize: 10 },
        splitLine: { show: false }
      }
    ],
    series: [
      {
        name: '涨停',
        type: 'bar',
        yAxisIndex: 0,
        data: rows.map((r: any) => r.zt_count),
        itemStyle: { color: 'rgba(239,68,68,0.42)' },
        barMaxWidth: 7
      },
      {
        name: '炸板',
        type: 'bar',
        yAxisIndex: 0,
        data: rows.map((r: any) => r.broken_count),
        itemStyle: { color: 'rgba(245,158,11,0.45)' },
        barMaxWidth: 7
      },
      {
        name: '热度',
        type: 'line',
        yAxisIndex: 1,
        smooth: true,
        symbol: 'circle',
        symbolSize: 4,
        data: rows.map((r: any) => r.heat),
        lineStyle: { color: '#38bdf8', width: 2 },
        itemStyle: { color: '#38bdf8' }
      }
    ]
  }
})

function hasValue(value: any) {
  return value !== null && value !== undefined && value !== '' && !Number.isNaN(Number(value))
}

function moneyValue(value: any, ratio = false) {
  if (!hasValue(value)) return '无样本'
  return ratio ? pct(value) : pctNum(value)
}

const moneyRows = computed(() => moneyEffect.value.items || [])
const moneyLatest = computed(() => {
  const rows = moneyRows.value
  return rows.length ? rows[rows.length - 1] : {}
})
const moneyHasIndex = computed(() => moneyRows.value.some((r: any) => hasValue(r.index_ret)))

const moneyOption = computed(() => {
  const rows = moneyRows.value
  const dates = rows.map((r: any) => r.date)
  const toPct = (value: any) => (hasValue(value) ? Number(value) * 100 : null)
  const series: any[] = [
    {
      name: '昨涨停今日溢价',
      type: 'line',
      smooth: true,
      symbol: 'circle',
      symbolSize: 5,
      connectNulls: false,
      data: rows.map((r: any) => (hasValue(r.prev_zt_avg_ret) ? Number(r.prev_zt_avg_ret) : null)),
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
      data: rows.map((r: any) => toPct(r.promotion_rate_all)),
      lineStyle: { color: '#38bdf8', width: 2 },
      itemStyle: { color: '#38bdf8' }
    }
  ]
  if (moneyHasIndex.value) {
    series.push({
      name: '上证涨跌',
      type: 'line',
      smooth: true,
      symbol: 'none',
      connectNulls: false,
      data: rows.map((r: any) => (hasValue(r.index_ret) ? Number(r.index_ret) : null)),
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
        const row = rows[params[0]?.dataIndex ?? 0] || {}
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
      axisLabel: { color: '#93a4bd', fontSize: 10, formatter: (v: string) => v.slice(5) }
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

const mainlineThemes = computed(() =>
  (mainline.value.mainlines || []).map((t: any) => t.theme_name).filter(Boolean)
)
const coreRows = computed(() => {
  const row = (mainline.value.mainlines || []).find((item: any) => item.theme_name === coreTheme.value)
  return row?.core || []
})
const mainlineRelations = computed(() => mainline.value.relations || [])
function relationClass(relation: string) {
  if (relation === '总龙') return 'danger'
  if (relation === '板块龙') return 'warn'
  if (relation === '补涨龙') return 'info'
  if (relation === '卡位') return 'success'
  return 'muted'
}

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

onMounted(() => {
  load()
  // 交易时段每 30 秒刷新盘中面板；收盘后不自动轮询
  intradayTimer = window.setInterval(() => {
    if (intradayTrading.value) loadIntraday()
  }, 30_000)
})

onBeforeUnmount(() => {
  if (intradayTimer) window.clearInterval(intradayTimer)
})
</script>

<template>
  <div>
    <div class="cockpit-tabbar">
      <div class="tabs">
        <button class="tab" :class="{ active: activeTab === 'today' }" @click="setTab('today')">当天驾驶舱</button>
        <button class="tab" :class="{ active: activeTab === 'review' }" @click="setTab('review')">当天复盘</button>
      </div>
      <div class="cockpit-tab-sub tiny muted">{{ tabSubtitle }}</div>
    </div>
    <div v-show="activeTab === 'today'">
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

    <div class="index-strip">
      <div class="index-card" v-for="idx in marketIndices" :key="idx.code">
        <span class="index-name">{{ idx.name || idx.code }}</span>
        <span class="index-close">{{ num(idx.close, 2) }}</span>
        <span class="index-pct" :class="trendClass(idx.pct_chg)">{{ signed(idx.pct_chg) }}%</span>
      </div>
      <div class="index-card index-breadth">
        <span class="index-name">市场</span>
        <span class="breadth-line">
          <b class="up">{{ num(metrics.zt_count) }}</b> 涨停
          / <b class="down">{{ num(metrics.dt_count) }}</b> 跌停
        </span>
        <span class="breadth-line muted">成交额 {{ money(metrics.total_amount) }}</span>
      </div>
    </div>

    <div class="panel intraday-panel" v-if="showIntraday">
      <div class="panel-head intraday-head">
        <div class="panel-title">
          盘中实时
          <button class="btn btn-sm intraday-toggle" @click="intradayCollapsed = !intradayCollapsed">
            {{ intradayCollapsed ? '展开' : '收起' }}
          </button>
        </div>
        <div class="intraday-head-meta tiny muted">
          <span class="badge" :class="intradayStatusClass(intraday.market_status)">
            <span class="live-dot" :class="{ off: !intradayTrading }"></span>
            {{ intraday.market_status || '休市' }}
          </span>
          <span>最近 {{ intradayTime || '-' }}</span>
          <span>下次 {{ intradayNext }}</span>
          <span v-if="intradayLoading" class="tiny muted">刷新中…</span>
        </div>
      </div>
      <div class="panel-body" v-show="!intradayCollapsed">
        <div class="empty" v-if="!intraday.available">
          暂无盘中数据：交易时段每 3 分钟自动抓取，需确保调度器已启动（一键启动会自动启用）
        </div>
        <template v-else>
          <div class="intraday-metrics">
            <div class="metric">
              <span class="k">涨停</span>
              <span class="v up">{{ num(intradayMarket.zt_count) }}</span>
            </div>
            <div class="metric">
              <span class="k">跌停</span>
              <span class="v down">{{ num(intradayMarket.dt_count) }}</span>
            </div>
            <div class="metric">
              <span class="k">炸板</span>
              <span class="v">{{ num(intradayMarket.broken_count) }}</span>
            </div>
            <div class="metric">
              <span class="k">上涨 / 下跌</span>
              <span class="v small">
                <span class="up">{{ num(intradayMarket.up_count) }}</span>
                /
                <span class="down">{{ num(intradayMarket.down_count) }}</span>
              </span>
            </div>
            <div class="metric">
              <span class="k">成交额</span>
              <span class="v small">{{ money(intradayMarket.total_amount) }}</span>
            </div>
            <div class="metric">
              <span class="k">热度</span>
              <span class="v">{{ num(intradayMarket.heat, 1) }}</span>
            </div>
            <div class="metric">
              <span class="k">预估阶段</span>
              <span class="v small" :style="{ color: stageColor(intradayMarket.stage_est) }">
                {{ intradayMarket.stage_est || '-' }}
              </span>
            </div>
            <div class="metric">
              <span class="k">最高板</span>
              <span class="v">{{ num(intradayMarket.max_board) }}</span>
            </div>
            <div class="metric">
              <span class="k">昨涨停对比</span>
              <span class="v small">{{ pct(intradayMarket.zt_ratio) }}</span>
              <span class="k" v-if="intradayMarket.prev_zt_count != null">昨涨停 {{ num(intradayMarket.prev_zt_count) }} 家</span>
            </div>
          </div>

          <div class="intraday-grid">
            <div class="intraday-chart-card">
              <div class="intraday-subhead">
                <span>盘中走势</span>
                <span class="tiny muted">涨停 / 炸板（家数） · 热度（右轴）</span>
              </div>
              <div class="empty" v-if="!intradayHistory.length">暂无盘中走势</div>
              <EChart v-else :option="intradayOption" class="intraday-chart" />
            </div>

            <div class="intraday-theme-list">
              <div class="intraday-subhead">
                <span>板块强度</span>
                <span class="tiny muted">{{ intradayTheme.name ? `已选 ${intradayTheme.name}` : '点击题材高亮' }}</span>
              </div>
              <div class="intraday-theme-row intraday-list-head">
                <span>题材</span>
                <span class="num">涨停</span>
                <span class="num">最高板</span>
                <span class="num">强度</span>
                <span class="num">动量</span>
                <span>状态</span>
              </div>
              <div class="intraday-theme-body">
                <button
                  v-for="t in intradayThemes"
                  :key="t.theme_code || t.theme_name"
                  class="intraday-theme-row"
                  :class="{ active: intradayTheme.code === t.theme_code }"
                  @click="selectIntradayTheme(t)"
                >
                  <span class="theme-cell" :title="t.theme_name">{{ t.theme_name }}</span>
                  <span class="num up">{{ num(t.zt_count) }}</span>
                  <span class="num">{{ t.max_board ? `${t.max_board}板` : '-' }}</span>
                  <span class="num">{{ num(t.strength, 1) }}</span>
                  <span class="num">{{ t.momentum > 0 ? `+${t.momentum}` : num(t.momentum) }}</span>
                  <span><span :class="intradayStateClass(t.theme_state)">{{ t.theme_state || '-' }}</span></span>
                </button>
                <div class="empty" v-if="!intradayThemes.length">暂无板块强度数据</div>
              </div>
            </div>

            <div class="intraday-stock-card">
              <div class="intraday-subhead">
                <span>活跃个股</span>
                <span class="tiny muted">前 10 只</span>
              </div>
              <div class="scroll-x">
                <table class="tbl intraday-stock-table" v-if="intradayStocks.length">
                  <thead>
                    <tr>
                      <th>代码</th>
                      <th>名称</th>
                      <th class="num">现价</th>
                      <th class="num">涨幅</th>
                      <th class="num">板数</th>
                      <th>状态</th>
                      <th class="num">成交额</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="s in intradayStocks" :key="s.code">
                      <td class="mono tiny nowrap">{{ s.code }}</td>
                      <td class="nowrap strong">{{ s.name }}</td>
                      <td class="num">{{ num(s.price, 2) }}</td>
                      <td class="num" :class="trendClass(s.pct_chg)">{{ pctNum(s.pct_chg) }}</td>
                      <td class="num">
                        <span v-if="s.boards" class="badge" :class="s.boards >= 3 ? 'danger' : (s.boards >= 2 ? 'warn' : 'muted')">
                          {{ s.boards }}板
                        </span>
                        <span v-else class="muted">-</span>
                      </td>
                      <td>
                        <span :class="intradayStockState(s).cls">{{ intradayStockState(s).label }}</span>
                      </td>
                      <td class="num">{{ money(s.amount) }}</td>
                    </tr>
                  </tbody>
                </table>
                <div class="empty" v-else>暂无活跃个股</div>
              </div>
            </div>
          </div>
        </template>
      </div>
      <div class="panel-foot" :style="intradayError ? { color: '#fecaca' } : undefined">
        {{ intradayError || '盘中数据每 3 分钟自动抓取；涨幅/金额为盘中快照，盘后以收盘数据为准。' }}
      </div>
    </div>

    <div class="panel">
      <div class="panel-body">
        <div class="stage-summary">
          <div>
            <div class="muted tiny">当前阶段</div>
            <div style="margin-top:10px"><StageBadge :stage="cycle.stage" size="lg" /></div>
            <div class="tiny muted" style="margin-top:10px">
              原始 {{ cycle.raw_stage || '-' }} · 置信度 {{ cycle.confidence != null ? Number(cycle.confidence).toFixed(2) : '-' }}
            </div>
          </div>
          <div class="risk-badges">
            <span class="badge info">情绪热度 {{ num(cycle.heat, 1) }}</span>
            <span class="badge info">仓位上限 {{ pct(cycle.position_suggestion) }}</span>
            <span class="badge" :class="canOpen ? 'success' : 'danger'">
              {{ canOpen ? '允许新开仓' : '禁止新开仓' }}
            </span>
            <span class="badge" :class="exposureMult < 1 ? 'warn' : 'muted'">
              {{ exposureMult < 1 ? `回撤刹车 ×${exposureMult.toFixed(2)}` : '无刹车' }}
            </span>
            <span class="badge muted">{{ stageForbidden ? '冰点/退潮禁开' : '阶段可开' }}</span>
          </div>
        </div>
      </div>
    </div>

    <div class="grid grid-4" style="margin-top:16px">
      <MetricCard label="涨停家数" :value="num(metrics.zt_count)" :foot="`跌停 ${num(metrics.dt_count)} · 炸板 ${num(metrics.broken_count)}`" />
      <MetricCard label="封板率" :value="pct(metrics.seal_rate)" :foot="`炸板率 ${pct(metrics.broken_rate)}`" />
      <MetricCard label="最高板" :value="num(metrics.max_board)" :foot="`平均板 ${num(metrics.avg_board, 1)} · 3板+ ${num((metrics.zt_3_count || 0) + (metrics.zt_4plus_count || 0))}`" />
      <MetricCard label="晋级率" :value="pct(metrics.promotion_rate_all)" :foot="`1→2 ${pct(metrics.promotion_1to2)} · 2→3 ${pct(metrics.promotion_2to3)} · 3→4+ ${pct(metrics.promotion_3to4plus)}`" />
      <MetricCard label="昨涨停溢价" :value="pctNum(metrics.prev_zt_median_ret)" :foot="`均值 ${pctNum(metrics.prev_zt_avg_ret)} · 上涨占比 ${pct(metrics.prev_zt_up_ratio)}`" :tone="Number(metrics.prev_zt_median_ret) >= 0 ? 'up' : 'down'" />
      <MetricCard label="成交额" :value="money(metrics.total_amount)" :foot="`近5日变化 ${pct(metrics.amount_chg_5d)}`" />
      <MetricCard label="市场锚" :value="cycle.anchor?.code || '-'" :small="true" :foot="`${cycle.anchor?.boards || 0} 板 · ${cycle.anchor?.state || '-'}`" />
      <MetricCard label="题材集中度" :value="pct(metrics.theme_top_concentration)" :foot="`HHI ${num(metrics.theme_hhi, 2)} · 3家+题材 ${num(metrics.theme_count_ge3)}`" />
    </div>

    <div class="panel" style="margin-top:16px">
      <div class="panel-head">
        <div class="panel-title">赚钱效应</div>
        <div class="tiny muted">
          {{ moneyEffect.date || '-' }}
          <span v-if="moneyLoading"> · 加载中…</span>
          <span v-if="moneyError" style="color:#fecaca"> · {{ moneyError }}</span>
        </div>
      </div>
      <div class="panel-body">
        <div class="money-metrics">
          <MetricCard
            label="昨日涨停今日溢价均值"
            :value="moneyValue(moneyLatest.prev_zt_avg_ret)"
            :tone="hasValue(moneyLatest.prev_zt_avg_ret) ? (Number(moneyLatest.prev_zt_avg_ret) >= 0 ? 'up' : 'down') : 'muted'"
            foot="T-1 涨停股 T 日平均涨幅"
          />
          <MetricCard
            label="连板晋级率"
            :value="moneyValue(moneyLatest.promotion_rate_all, true)"
            :foot="`1→2 ${moneyValue(moneyLatest.promotion_1to2, true)} · 2→3 ${moneyValue(moneyLatest.promotion_2to3, true)} · 3→4+ ${moneyValue(moneyLatest.promotion_3to4plus, true)}`"
          />
          <MetricCard
            label="跌停 / 大面"
            :value="num(moneyLatest.dt_count)"
            foot="跌停家数；大面率为昨涨停今日跌超 7% 占比"
            :tone="Number(moneyLatest.dt_count) > 10 ? 'down' : 'muted'"
          />
          <MetricCard
            label="昨涨停大面率"
            :value="moneyValue(moneyLatest.prev_zt_big_loss_ratio, true)"
            :tone="hasValue(moneyLatest.prev_zt_big_loss_ratio) ? (Number(moneyLatest.prev_zt_big_loss_ratio) >= 0.1 ? 'down' : 'up') : 'muted'"
            foot="T-1 涨停股 T 日跌幅超 7% 占比"
          />
          <MetricCard
            label="首板溢价"
            :value="moneyValue(moneyLatest.first_board_premium)"
            :tone="hasValue(moneyLatest.first_board_premium) ? (Number(moneyLatest.first_board_premium) >= 0 ? 'up' : 'down') : 'muted'"
            foot="昨日首板股今日平均涨幅"
          />
          <MetricCard
            label="炸板修复率"
            :value="moneyValue(moneyLatest.prev_broken_repair_rate, true)"
            foot="昨日炸板股今日涨停占比"
          />
          <MetricCard
            label="涨停成交占比"
            :value="moneyValue(moneyLatest.limit_amount_ratio, true)"
            foot="涨停成交额 / 全市场成交额"
          />
        </div>
        <div class="empty" v-if="!moneyRows.length">暂无赚钱效应数据</div>
        <EChart v-else :option="moneyOption" class="chart money-chart" />
      </div>
      <div class="panel-foot">
        口径：T-1 涨停 / 炸板样本在 T 日表现；无样本显示「无样本」，曲线空值断开不补 0。
      </div>
    </div>

    <div class="panel" style="margin-top:16px">
      <div class="panel-head">
        <div class="panel-title">主线与双龙</div>
        <div class="tiny muted">
          {{ mainline.date || '-' }}
          <span v-if="mainline.regime"> · {{ mainline.regime }}</span>
          <span v-if="mainline.mainline_theme"> · 主线 {{ mainline.mainline_theme }}</span>
          <span v-if="mainlineLoading"> · 加载中…</span>
          <span v-if="mainlineError" style="color:#fecaca"> · {{ mainlineError }}</span>
        </div>
      </div>
      <div class="panel-body">
        <div class="mainline-section-head">
          <span>主线列表</span>
          <span class="tiny muted">仅展示后端确认的主线 / 轮动</span>
        </div>
        <div class="scroll-x">
          <table class="tbl mainline-table" v-if="mainline.mainlines?.length">
            <thead>
              <tr>
                <th>题材</th>
                <th>阶段</th>
                <th class="num">主线分</th>
                <th class="num">家数</th>
                <th class="num">最高板</th>
                <th class="num">20cm</th>
                <th class="num">RS5</th>
                <th class="num">周期</th>
                <th>置信度</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="m in mainline.mainlines"
                :key="m.theme_name"
                :class="{ active: coreTheme === m.theme_name }"
                @click="coreTheme = m.theme_name"
              >
                <td class="nowrap strong">{{ m.theme_name || '-' }}</td>
                <td>
                  <span class="badge" :class="m.tier === '主线' ? 'danger' : 'info'">{{ m.tier || '-' }}</span>
                </td>
                <td class="num">{{ num(m.score, 1) }}</td>
                <td class="num">{{ num(m.zt_count) }}</td>
                <td class="num">{{ m.max_board ? `${m.max_board}板` : '-' }}</td>
                <td class="num">{{ num(m.zt_20cm) }}</td>
                <td class="num" :class="trendClass(m.rs_5d)">{{ hasValue(m.rs_5d) ? `${signed(m.rs_5d)}%` : '-' }}</td>
                <td class="num">{{ m.theme_days != null ? `${m.theme_days}天` : '-' }}</td>
                <td class="tiny muted">{{ m.confidence || '-' }}</td>
              </tr>
            </tbody>
          </table>
          <div class="empty" v-else>今日无确认主线</div>
        </div>

        <div class="mainline-section-head" style="margin-top:14px">
          <span>核心股强度</span>
          <div class="field">
            <select class="select core-theme" v-model="coreTheme">
              <option v-if="!mainlineThemes.length" value="">暂无主线</option>
              <option v-for="theme in mainlineThemes" :key="theme" :value="theme">{{ theme }}</option>
            </select>
          </div>
        </div>
        <div class="scroll-x">
          <table class="tbl core-table" v-if="coreRows.length">
            <thead>
              <tr>
                <th>名称</th>
                <th>角色</th>
                <th class="num">板高</th>
                <th class="num">首封</th>
                <th class="num">封单/流通市值</th>
                <th class="num">资金/板块</th>
                <th>象限</th>
                <th class="num">RS vs 板块</th>
                <th>强弱</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="c in coreRows" :key="c.code" @click="openStock(c.code)">
                <td class="nowrap">
                  <span class="strong">{{ c.name || c.code }}</span>
                  <span class="mono tiny muted" style="margin-left:6px">{{ c.code }}</span>
                </td>
                <td><span class="badge muted">{{ c.role || '-' }}</span></td>
                <td class="num">{{ c.boards ? `${c.boards}板` : '-' }}</td>
                <td class="num tiny">{{ c.first_seal || '-' }}
                  <span v-if="c.proxy" class="badge muted" style="margin-left:4px">代理</span>
                </td>
                <td class="num tiny">
                  {{ hasValue(c.seal_amount) ? money(c.seal_amount) : '-' }}
                  <span class="muted">/ {{ hasValue(c.float_market_cap) ? money(c.float_market_cap) : '-' }}</span>
                </td>
                <td class="num tiny">{{ num(c.money_score, 0) }} / {{ num(c.sector_score, 0) }}</td>
                <td class="tiny muted">{{ c.quadrant || '-' }}</td>
                <td class="num" :class="trendClass(c.rs_diff)">{{ hasValue(c.rs_diff) ? `${signed(c.rs_diff)}%` : '-' }}</td>
                <td>
                  <span v-if="c.vs_sector" class="badge" :class="c.vs_sector === '强于板块' ? 'success' : 'warn'">
                    {{ c.vs_sector }}
                  </span>
                  <span v-else class="tiny muted">-</span>
                </td>
              </tr>
            </tbody>
          </table>
          <div class="empty" v-else>该主线暂无核心股角色数据</div>
        </div>

        <div class="mainline-section-head" style="margin-top:14px">
          <span>龙头关系链</span>
          <span class="tiny muted">仅主线内：总龙 → 板块龙 → 补涨龙 → 卡位 / 跟风 / 伴生</span>
        </div>
        <div class="relation-list" v-if="mainlineRelations.length">
          <div class="relation-row" v-for="rel in mainlineRelations" :key="rel.theme_id">
            <div class="relation-head">
              <span class="badge info">{{ rel.theme_name }}</span>
              <span class="tiny muted" v-if="rel.cycle_start_date">周期 {{ rel.cycle_start_date }} 起</span>
              <span class="tiny muted" v-if="rel.cycle_id">· {{ rel.cycle_id }}</span>
            </div>
            <div class="relation-chain">
              <template v-for="(item, index) in rel.chain" :key="`${item.code}-${item.relation}`">
                <span v-if="index" class="relation-arrow">→</span>
                <button class="relation-chip" @click="openStock(item.code)">
                  <span class="badge" :class="relationClass(item.relation)">{{ item.relation }}</span>
                  <span>{{ item.name || item.code }}</span>
                  <span class="tiny muted">{{ item.boards ? `${item.boards}板` : '' }}</span>
                </button>
              </template>
            </div>
          </div>
        </div>
        <div class="empty" v-else>暂无线索关系链（需先重算角色与龙头）</div>

        <div class="mainline-section-head" style="margin-top:14px">
          <span>双龙</span>
          <span class="tiny muted">点击卡片打开股票终端</span>
        </div>
        <div class="dragon-grid" v-if="mainline.dragons?.length">
          <button v-for="d in mainline.dragons" :key="d.code" class="dragon-card" @click="openStock(d.code)">
            <div class="dragon-card-head">
              <span class="strong dragon-name">{{ d.name || d.code }}</span>
              <span class="mono tiny muted">{{ d.code }}</span>
              <span class="badge" :class="d.dragon_type === '总龙' ? 'danger' : 'info'">{{ d.dragon_type || '龙' }}</span>
            </div>
            <div class="dragon-tags">
              <span class="badge info">{{ d.theme_name || '-' }}</span>
              <span class="badge muted">{{ d.role || '-' }}</span>
              <span class="badge warn">{{ d.state || '-' }}</span>
              <span v-if="d.boards" class="badge danger">{{ d.boards }}板</span>
            </div>
            <div class="dragon-metrics">
              <span>资金分 <b>{{ num(d.money_score, 1) }}</b></span>
              <span>板块分 <b>{{ num(d.sector_score, 1) }}</b></span>
              <span>四象限 <b>{{ d.quadrant || '-' }}</b></span>
              <span>异动安全垫 <b>{{ hasValue(d.anomaly_headroom) ? pctNum(d.anomaly_headroom) : '无样本' }}</b></span>
              <span v-if="d.first_seal">首封 <b>{{ d.first_seal }}</b></span>
              <span v-if="hasValue(d.seal_amount)">封单 <b>{{ money(d.seal_amount) }}</b></span>
            </div>
            <div class="tiny muted" v-if="d.anomaly_state">异动状态 {{ d.anomaly_state }}</div>
          </button>
        </div>
        <div class="empty" v-else>今日无双龙数据</div>
      </div>
      <div class="panel-foot">
        主线 / 轮动按后端 tier 展示；双龙资金分、板块分、四象限与异动安全垫来自双轴与生命周期特征。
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
    <Review v-if="activeTab === 'review'" />
  </div>
</template>

<style scoped>
.cockpit-tabbar {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 16px;
}
.cockpit-tab-sub { line-height: 1.4; }

.index-strip {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 10px;
  margin-bottom: 16px;
}
.index-card {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: rgba(8, 15, 28, 0.42);
}
.index-name { color: var(--muted); font-size: 11px; }
.index-close { font-size: 18px; font-weight: 700; font-variant-numeric: tabular-nums; }
.index-pct { font-size: 12px; font-weight: 700; }
.index-breadth { justify-content: center; }
.breadth-line { color: var(--text); font-size: 12px; }
.stage-summary {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}
.risk-badges { display: flex; flex-wrap: wrap; gap: 8px; }
.intraday-toggle { margin-left: 10px; }

.money-metrics {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 10px;
}
.money-chart { height: 300px; }

.mainline-section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 6px;
  color: #cbd5e1;
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.5px;
}
.mainline-table { min-width: 760px; }
.mainline-table tbody tr { cursor: pointer; }
.mainline-table tbody tr.active {
  background: rgba(56, 189, 248, 0.10);
}
.core-table { min-width: 860px; }
.core-table tbody tr { cursor: pointer; }
.core-theme { width: 160px; }

.relation-list { display: flex; flex-direction: column; gap: 10px; }
.relation-row {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: rgba(8, 15, 28, 0.42);
}
.relation-head { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.relation-chain { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.relation-arrow { color: var(--muted); font-size: 12px; }
.relation-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 8px;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: transparent;
  color: var(--text);
  font-family: inherit;
  font-size: 12px;
  cursor: pointer;
}
.relation-chip:hover { border-color: rgba(56, 189, 248, 0.5); background: rgba(56, 189, 248, 0.08); }

.dragon-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 10px;
}
.dragon-card {
  display: flex;
  flex-direction: column;
  gap: 7px;
  min-width: 0;
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: rgba(8, 15, 28, 0.42);
  color: var(--text);
  text-align: left;
  cursor: pointer;
  font-family: inherit;
  transition: border-color 0.15s ease, background 0.15s ease;
}
.dragon-card:hover {
  border-color: rgba(56, 189, 248, 0.5);
  background: rgba(56, 189, 248, 0.08);
}
.dragon-card-head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  min-width: 0;
}
.dragon-name {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.dragon-tags { display: flex; flex-wrap: wrap; gap: 5px; }
.dragon-metrics {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 4px 10px;
  color: var(--muted);
  font-size: 11px;
  font-variant-numeric: tabular-nums;
}
.dragon-metrics b { color: var(--text); font-weight: 700; }

@media (max-width: 1180px) {
  .money-metrics { grid-template-columns: repeat(3, minmax(0, 1fr)); }
}
@media (max-width: 860px) {
  .index-strip { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .money-metrics { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .money-chart { height: 260px; }
  .dragon-grid { grid-template-columns: 1fr; }
}
</style>
