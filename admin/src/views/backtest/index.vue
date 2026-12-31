<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { api, qs } from '../../api'
import EChart from '../../components/EChart.vue'
import MetricCard from '../../components/MetricCard.vue'
import { daysAgoIso, formatDate, formatDateTime, num, pct, strategyLabel, trendClass } from '../../format'

const route = useRoute()
const start = ref('')
const end = ref('')
const capital = ref<number | undefined>(100000)
const adaptive = ref(false)
const auctionMode = ref('archive_first')
const maxPositions = ref<number | undefined>(4)
const maxPerTheme = ref<number | undefined>(2)
const slippageBps = ref<number | undefined>(10)
const riskBudget = ref<number | null>(null)
// 顶层策略：主线核心三招为默认策略，版本为空表示沿用当前配置
const strategyProfile = ref('mainline_core_three')
const isRelay = computed(() => ['ultra_relay', 'dragon_leader', 'dragon_cycle', 'anchor_relay', 'anchor_divergence', 'mainline_focus', 'mainline_attack', 'mainline_only', 'mainline_handover'].includes(strategyProfile.value))
const relayLabels: Record<string, string> = { dragon_capture: '主线连板', second_wave: '二波连板', catch_up: '主线补涨' }
const strategyVersion = ref('')
const allowWeak = ref(true)
const includeGemStar = ref(false)
const strategyFlags = ref<Record<string, boolean>>({
  dragon_capture: true,
  second_wave: true,
  anomaly_second_wave: true,
  first_board_to_second: true,
  high_low_switch: true,
  catch_up: true,
  mainline_swing: true,
  front_row_limit_up: true
})

const visibleStrategies = computed(() => Object.keys(isRelay.value ? relayLabels : strategyFlags.value))
const runs = ref<any[]>([])
const selected = ref('')
const page = ref(1)
const pageSize = 10
const total = ref(0)
const run = ref<any>({})
const report = ref<any>({})
const fills = ref<any[]>([])
const selectedMonth = ref('')
const busy = ref(false)
const error = ref('')
const note = ref('')
let timer: number | undefined

// 策略校准面板状态
const strategyStatus = ref<any>({})
const sentimentSnapshot = ref<any>({})
const strategyVersions = ref<any[]>([])
const strategyReport = ref<any>({})
const strategyLoading = ref(false)
const strategyBusy = ref(false)
const selectedVersion = ref('')
const strategyDate = computed(() => end.value || start.value || '')

const running = computed(() => runs.value.some((r) => r.status === 'running' || r.job?.status === 'running'))
const metrics = computed(() => report.value.metrics || run.value.metrics || {})

// 按实际成交形态归因
const splitKey = ref('setup_family_split')
const splitOptions = computed(() => [
  { key: 'setup_family_split', title: '交易形态' },
  { key: 'relay_anchor_split', title: '锚定反馈' },
  { key: 'relay_rotation_split', title: '主线切换' },
  { key: 'setup_split', title: '具体战法' },
  { key: 'stage_split', title: '大盘阶段' },
  { key: 'relay_phase_split', title: '超短情绪' },
  { key: 'relay_mode_split', title: '量能模式' }
].filter(item => item.key === 'setup_family_split' || Object.keys(metrics.value[item.key] || {}).length))
watch(selected, () => { splitKey.value = 'setup_family_split' })
const setupFamilyRows = computed(() => {
  const split = metrics.value[splitKey.value] || {}
  const order = ['主线连板', '二波连板', '主线补涨', '龙头二波', '首板打板', '一进二']
  return Object.keys(split)
    .sort((a: string, b: string) => {
      const ia = order.indexOf(a)
      const ib = order.indexOf(b)
      return (ia < 0 ? order.length : ia) - (ib < 0 ? order.length : ib)
    })
    .map((name: string) => ({ name, ...(split[name] || {}) }))
})

// 成交明细按交易笔数展示：一笔买入不管卖出多少次都只算 1 笔
const trades = ref<any[]>([])
const tradeRows = computed(() =>
  [...trades.value]
    .sort((a: any, b: any) =>
      String(b.sell_date || '').localeCompare(String(a.sell_date || '')) ||
      Number(b.seq || 0) - Number(a.seq || 0)
    )
    .slice(0, 300)
)
const tradeStats = computed(() => {
  let wins = 0
  let losses = 0
  for (const t of trades.value) {
    const value = tradePnl(t)
    if (value > 0) wins += 1
    else if (value < 0) losses += 1
  }
  const count = trades.value.length
  return { count, wins, losses, winRate: count ? wins / count : 0 }
})

function tradeFills(t: any): any[] {
  return Array.isArray(t?.fills) ? t.fills : []
}

function tradeSellShares(t: any): number {
  return tradeFills(t).reduce((sum: number, f: any) => sum + (Number(f.shares) || 0), 0)
}

function tradePnl(t: any): number {
  const fills = tradeFills(t)
  if (fills.length) return fills.reduce((sum: number, f: any) => sum + (Number(f.pnl) || 0), 0)
  return (Number(t?.buy_price) || 0) * (Number(t?.shares) || 0) * (Number(t?.ret) || 0)
}

function tradeSellDates(t: any): string[] {
  return [...new Set(tradeFills(t).map((f: any) => String(f.sell_date || '')).filter(Boolean))]
}

function tradeSellLabel(t: any): string {
  const dates = tradeSellDates(t)
  if (!dates.length) return t?.sell_date || '-'
  if (dates.length === 1) return dates[0]
  return `${dates[0]} ~ ${dates[dates.length - 1]}`
}

function tradeSellAmount(t: any): number {
  return tradeFills(t).reduce((sum: number, f: any) => sum + (Number(f.sell_amount) || 0), 0)
}

// 详情弹窗：展示该笔交易的完整字段与全部卖出批次
const detailTrade = ref<any>(null)
const detailOpen = ref(false)
const detailFills = computed(() => tradeFills(detailTrade.value))
const detailSellShares = computed(() => tradeSellShares(detailTrade.value))
const detailPnl = computed(() => tradePnl(detailTrade.value))
const detailBuyAmount = computed(
  () => (Number(detailTrade.value?.buy_price) || 0) * (Number(detailTrade.value?.shares) || 0)
)

function openDetail(t: any) {
  detailTrade.value = t
  detailOpen.value = true
}

// 成交汇总按交易笔累计：买入金额 = 买入价 × 买入股数
const tradeTotals = computed(() => {
  let buy = 0
  let sell = 0
  let pnl = 0
  for (const t of trades.value) {
    buy += (Number(t.buy_price) || 0) * (Number(t.shares) || 0)
    sell += tradeSellAmount(t)
    pnl += tradePnl(t)
  }
  return { buy, sell, pnl }
})

// 每月盈亏：优先使用后端 monthly_pnl，缺失时按卖出日期前端聚合兜底
const monthRows = computed(() => {
  const raw = report.value.monthly_pnl
  if (Array.isArray(raw) && raw.length) {
    return raw
      .map((m: any) => {
        const trades = Number(m.trades) || 0
        const wins = Number(m.wins) || 0
        return {
          month: String(m.month || ''),
          pnl: Number(m.pnl) || 0,
          cost_basis: Number(m.cost_basis) || 0,
          ret: Number(m.return) || 0,
          trades,
          wins,
          win_rate: m.win_rate == null ? (trades ? wins / trades : 0) : Number(m.win_rate)
        }
      })
      .filter((m: any) => m.month)
      .sort((a: any, b: any) => a.month.localeCompare(b.month))
  }
  const map = new Map<string, any>()
  for (const f of fills.value) {
    const month = String(f.sell_date || '').slice(0, 7)
    if (!month) continue
    const row = map.get(month) || { month, pnl: 0, cost_basis: 0, trades: 0, wins: 0 }
    row.pnl += Number(f.pnl) || 0
    row.cost_basis += Number(f.cost_basis) || 0
    row.trades += 1
    if ((Number(f.pnl) || 0) > 0) row.wins += 1
    map.set(month, row)
  }
  return [...map.values()]
    .sort((a: any, b: any) => a.month.localeCompare(b.month))
    .map((r: any) => ({
      ...r,
      ret: r.cost_basis ? r.pnl / r.cost_basis : 0,
      win_rate: r.trades ? r.wins / r.trades : 0
    }))
})

const selectedMonthRow = computed(() => monthRows.value.find((r: any) => r.month === selectedMonth.value) || null)

// 月份切换后默认选中最新有数据的月份
watch(
  monthRows,
  (rows) => {
    if (!rows.length) {
      selectedMonth.value = ''
      return
    }
    if (!rows.some((r: any) => r.month === selectedMonth.value)) {
      selectedMonth.value = rows[rows.length - 1].month
    }
  },
  { immediate: true }
)

// 点击柱子切换月份，params.name 为 x 轴月份分类值
function onMonthClick(params: any) {
  const name = String(params?.name || '')
  if (monthRows.value.some((r: any) => r.month === name)) selectedMonth.value = name
}

// 金额带正负号的展示：盈利 +，亏损 -
function signedMoney(value: any) {
  const n = Number(value)
  if (value == null || value === '' || Number.isNaN(n)) return '-'
  const sign = n > 0 ? '+' : n < 0 ? '-' : ''
  return `${sign}¥${num(Math.abs(n), 0)}`
}

// 策略下拉：接口未返回时回退到内置档案
const profileOptions = computed(() => {
  const list = strategyStatus.value.profiles || []
  return list.length
    ? list
    : [
        { name: 'mainline_core_three', label: '主线核心三招' },
        { name: 'short_term_limitup', label: '短线连板' },
        { name: 'mainline_handover', label: '主线交接 · 连续领强', enabled_strategies: Object.keys(relayLabels) },
        { name: 'mainline_only', label: '单主线 · 仅首选', enabled_strategies: Object.keys(relayLabels) },
        { name: 'mainline_focus', label: '主线核心 · 竞价看锚', enabled_strategies: Object.keys(relayLabels) },
        { name: 'mainline_attack', label: '主线进攻 · 同题材递补', enabled_strategies: Object.keys(relayLabels) },
        { name: 'dragon_cycle', label: '龙头周期 · 分歧与二波', enabled_strategies: Object.keys(relayLabels) },
        { name: 'dragon_leader', label: '龙头战法 · 主线领涨', enabled_strategies: Object.keys(relayLabels) },
        { name: 'ultra_relay', label: '主线超短 · 连板与二波', enabled_strategies: Object.keys(relayLabels) }
      ]
})
const currentProfileLabel = computed(() => {
  const active = strategyVersions.value.find((v: any) => v.version === strategyStatus.value.active_strategy_version)
  return profileLabel(strategyStatus.value.profile || active?.profile || strategyProfile.value)
})
const sentimentReady = computed(() => Boolean(sentimentSnapshot.value?.date))

function savedProfile(row: any) {
  if (row.strategy_profile === 'mainline_handover') return '主线交接 · 连续领强'
  if (row.strategy_profile === 'mainline_only') return '单主线 · 仅首选'
  if (row.strategy_profile === 'mainline_focus') return '主线核心 · 竞价看锚'
  if (row.strategy_profile === 'mainline_attack') return '主线进攻 · 同题材递补'
  if (row.strategy_profile === 'anchor_relay') return '主线锚定 · 高标与成交额'
  if (row.strategy_profile === 'anchor_divergence') return '分歧选强 · 一致限价'
  return row.strategy_label || row.strategy_profile || '—'
}

function profileLabel(name?: string) {
  const hit = profileOptions.value.find((p: any) => p.name === name)
  return hit?.label || name || '-'
}

// 按策略档案的 enabled_strategies 同步子策略勾选：
// 未列入档案的已知策略设为 false，避免提交时的 strategy flags 覆盖档案口径
function syncProfileFlags(name: string) {
  const hit = profileOptions.value.find((p: any) => p.name === name)
  const enabled = hit?.enabled_strategies
  if (!Array.isArray(enabled)) return false
  const enabledSet = new Set(enabled.map((item: any) => String(item)))
  const next: Record<string, boolean> = { ...strategyFlags.value }
  for (const key of Object.keys(next)) next[key] = enabledSet.has(key)
  // 档案启用但当前未列出的子策略补充为勾选，保证选择器与档案一致
  for (const key of enabledSet) {
    if (!(key in next)) next[key] = true
  }
  strategyFlags.value = next
  return true
}

function versionOptionLabel(v: any) {
  const name = v.label || profileLabel(v.profile)
  return `${v.version} · ${name}${v.status ? ` · ${v.status}` : ''}`
}

function flagBadge(value: any, onText: string, offText: string) {
  return value ? { text: onText, tone: 'success' } : { text: offText, tone: 'muted' }
}

// 情绪校准快照分组展示
interface SentimentItem {
  k: string
  v: string
  trend?: string
  badge?: { text: string; tone: string }
}

const sentimentBlocks = computed<{ title: string; items: SentimentItem[] }[]>(() => {
  const s = sentimentSnapshot.value || {}
  return [
    {
      title: '个股高度',
      items: [
        { k: '最高板', v: s.max_board == null ? '-' : `${num(s.max_board)} 板` },
        { k: '近 20 日高度', v: s.height_ceiling_20 == null ? '-' : `${num(s.height_ceiling_20)} 板` },
        { k: '高度突破', v: '-', badge: flagBadge(s.height_break, '突破', '未突破') }
      ]
    },
    {
      title: '连板晋级',
      items: [
        { k: '晋级率', v: pct(s.promotion_rate) },
        { k: '前 5 日中位', v: pct(s.promotion_median_5) },
        { k: '晋级抬升', v: '-', badge: flagBadge(s.promotion_break, '抬升', '未抬升') }
      ]
    },
    {
      title: '微盘情绪',
      items: [
        { k: '情绪分', v: num(s.micro_score, 0) },
        { k: '小票涨停占比', v: pct(s.small_cap_ratio) },
        { k: '风格', v: s.style || '-' },
        {
          k: '微观强弱',
          v: '-',
          badge: s.micro_weak == null
            ? undefined
            : s.micro_weak
              ? { text: '转弱', tone: 'danger' }
              : { text: '走强', tone: 'success' }
        }
      ]
    },
    {
      title: '绕异动',
      items: [
        { k: '近 10 日异动', v: num(s.anomaly_10d_count) },
        { k: '近 30 日异动', v: num(s.anomaly_30d_count) },
        { k: '异动突破', v: '-', badge: flagBadge(s.anomaly_30d_break, '突破', '未突破') }
      ]
    },
    {
      title: '大盘环境',
      items: [
        { k: '市场阶段', v: s.market_stage || '-' },
        { k: '指数收益', v: s.index_ret == null ? '-' : `${num(s.index_ret, 2)}%`, trend: trendClass(s.index_ret) }
      ]
    }
  ]
})

async function initDates() {
  let latest = ''
  try {
    const health = await api.get('/api/health')
    latest = formatDate(health?.latest?.daily || health?.latest?.market, '')
  } catch {
    latest = ''
  }
  // 回测默认最近半年
  if (latest) {
    if (!start.value) start.value = daysAgoIso(latest, 182)
    if (!end.value) end.value = latest
  } else if (!start.value) {
    start.value = daysAgoIso(formatDate(new Date()), 182)
  }
}

function toNumber(value: string | number | null | undefined): number | null {
  if (value == null || value === '') return null
  const n = Number(value)
  return Number.isNaN(n) ? null : n
}

function statusClass(status?: string) {
  if (status === 'done') return 'badge success'
  if (status === 'running') return 'badge warn'
  if (status === 'cancelled') return 'badge muted'
  return 'badge danger'
}

async function loadRuns() {
  try {
    const data = await api.get(
      `/api/backtest/runs${qs({ limit: pageSize, offset: (page.value - 1) * pageSize })}`
    )
    runs.value = data.runs || []
    total.value = Number(data.total ?? runs.value.length)
    if (!selected.value && runs.value.length) {
      const matching = route.query.profile && runs.value.find(r => r.strategy_profile === route.query.profile &&
        (!route.query.run || route.query.run === r.run_id))
      if (matching) await selectRun(matching.run_id)
      else if (!route.query.profile) await selectRun(runs.value[0].run_id)
    } else {
      const current = runs.value.find((r) => r.run_id === selected.value)
      if (current?.status === 'done' && report.value.run_id !== selected.value) {
        await selectRun(selected.value)
      }
    }
  } catch (e: any) {
    error.value = e?.message || '回测列表加载失败'
  }
}

async function changePage(next: number) {
  page.value = next
  await loadRuns()
}

async function selectRun(runId: string) {
  selected.value = runId
  try {
    const [detail, rep, tr] = await Promise.all([
      api.get(`/api/backtest/runs/${runId}`),
      api.get(`/api/backtest/runs/${runId}/report`),
      api.get(`/api/backtest/runs/${runId}/trades`)
    ])
    if (selected.value !== runId) return
    run.value = detail
    report.value = rep
    // 成交明细按交易笔展示；fills 仅用于汇总与详情
    trades.value = Array.isArray(tr.trades) ? tr.trades : []
    // 优先取报告内 fills；其次取 trades 接口的 fills；最后用 trades 兜底（每条视为一次卖出）
    const repFills = Array.isArray(rep.fills) ? rep.fills : []
    const trFills = Array.isArray(tr.fills) ? tr.fills : []
    if (repFills.length) {
      fills.value = repFills
    } else if (trFills.length) {
      fills.value = trFills
    } else {
      fills.value = (tr.trades || []).map((t: any) => ({ ...t, batch: 1 }))
    }
    // 切换回测后重新定位到最新月份
    selectedMonth.value = ''
  } catch (e: any) {
    error.value = e?.message || '回测详情加载失败'
  }
}

async function createRun() {
  busy.value = true
  error.value = ''
  note.value = ''
  try {
    const result = await api.post('/api/backtest/runs', {
      start: start.value || null,
      end: end.value || null,
      capital: toNumber(capital.value),
      adaptive: adaptive.value,
      auction_mode: auctionMode.value,
      max_positions: toNumber(maxPositions.value),
      max_per_theme: toNumber(maxPerTheme.value),
      slippage_bps: toNumber(slippageBps.value),
      overrides: isRelay.value && riskBudget.value != null
        ? { risk_override: { risk_per_trade: riskBudget.value } } : {},
      allow_weak_trade: isRelay.value ? false : allowWeak.value,
      include_gem_star: includeGemStar.value,
      strategies: strategyFlags.value,
      strategy_profile: strategyProfile.value || null,
      strategy_version: strategyVersion.value || null
    })
    note.value = `已提交回测 ${result.run_id}（${result.start} ~ ${result.end}），后台执行中…`
    selected.value = result.run_id
    page.value = 1
    await loadRuns()
  } catch (e: any) {
    error.value = e?.message || '提交失败'
  } finally {
    busy.value = false
  }
}

async function cancelRun() {
  if (!selected.value) return
  try {
    const result = await api.post(`/api/backtest/runs/${selected.value}/cancel`)
    note.value = result.note || '已请求取消'
    await loadRuns()
  } catch (e: any) {
    error.value = e?.message || '取消失败'
  }
}

// 首次拿到策略档案后只同步一次子策略勾选，后续刷新不覆盖用户手动勾选
let profileFlagsSynced = false

// 并行加载策略状态、情绪快照、版本与日报
async function loadStrategy() {
  strategyLoading.value = true
  try {
    const date = strategyDate.value
    const query = qs({ date })
    const [status, sentiment, versions, rep] = await Promise.all([
      api.get(`/api/backtest/strategy/status${query}`),
      api.get(`/api/backtest/strategy/sentiment${query}`),
      api.get('/api/backtest/strategy/versions?limit=50'),
      api.get(`/api/backtest/strategy/report${query}`)
    ])
    strategyStatus.value = status || {}
    // profiles 已拿到，首次加载时按当前策略档案同步一次子策略勾选
    if (!profileFlagsSynced && syncProfileFlags(strategyProfile.value)) {
      profileFlagsSynced = true
    }
    sentimentSnapshot.value = sentiment?.sentiment || {}
    strategyVersions.value = versions?.versions || []
    strategyReport.value = rep || {}
  } catch (e: any) {
    error.value = e?.message || '策略校准数据加载失败'
  } finally {
    strategyLoading.value = false
  }
}

// 情绪校准：apply=false 仅评估，apply=true 校准并应用
async function recalibrate(apply: boolean) {
  if (!strategyDate.value) {
    error.value = '请先选择回测日期'
    return
  }
  strategyBusy.value = true
  error.value = ''
  note.value = ''
  try {
    const result = await api.post('/api/backtest/strategy/recalibrate', {
      date: strategyDate.value,
      mode: 'manual',
      shadow: true,
      apply,
      force: false
    })
    const changes = Object.keys(result.changes || {}).length
    note.value = apply
      ? `校准已应用${result.version ? `（版本 ${result.version}）` : ''}，样本 ${num(result.samples)}，变动 ${changes} 项`
      : `评估完成：${result.reason || '无变更'}，样本 ${num(result.samples)}，变动 ${changes} 项`
    await loadStrategy()
  } catch (e: any) {
    error.value = e?.message || '校准失败'
  } finally {
    strategyBusy.value = false
  }
}

// 参数锁定/解锁
async function toggleLock() {
  strategyBusy.value = true
  error.value = ''
  note.value = ''
  try {
    const result = await api.post('/api/backtest/strategy/lock', { locked: !strategyStatus.value.locked })
    note.value = result.locked ? '参数已锁定' : '参数已解锁'
    await loadStrategy()
  } catch (e: any) {
    error.value = e?.message || '参数锁定操作失败'
  } finally {
    strategyBusy.value = false
  }
}

// 保存当前选中回测为策略版本
async function saveVersion() {
  if (!selected.value) {
    error.value = '请先在历史回测中选择一条记录'
    return
  }
  strategyBusy.value = true
  error.value = ''
  note.value = ''
  try {
    const result = await api.post('/api/backtest/strategy/versions', { run_id: selected.value })
    note.value = result.saved ? `已保存策略版本 ${result.version}` : '未生成新版本（配置未变化或样本不足）'
    await loadStrategy()
  } catch (e: any) {
    error.value = e?.message || '保存策略版本失败'
  } finally {
    strategyBusy.value = false
  }
}

// 版本锁定/解锁
async function togglePin(v: any) {
  strategyBusy.value = true
  error.value = ''
  note.value = ''
  try {
    const result = await api.post(
      `/api/backtest/strategy/versions/${encodeURIComponent(v.version)}/pin`,
      { pinned: !v.pinned }
    )
    note.value = result.pinned ? `版本 ${result.version} 已锁定` : `版本 ${result.version} 已解锁`
    await loadStrategy()
  } catch (e: any) {
    error.value = e?.message || '版本锁定操作失败'
  } finally {
    strategyBusy.value = false
  }
}

// 启用版本；rollback=true 时回滚到该版本
async function activateVersion(version: string, rollback = false) {
  if (!version) return
  strategyBusy.value = true
  error.value = ''
  note.value = ''
  try {
    const action = rollback ? 'rollback' : 'activate'
    const result = await api.post(`/api/backtest/strategy/versions/${encodeURIComponent(version)}/${action}`)
    note.value = rollback ? `已回滚到版本 ${result.version}` : `已启用版本 ${result.version}`
    selectedVersion.value = result.version || version
    await loadStrategy()
  } catch (e: any) {
    error.value = e?.message || (rollback ? '回滚失败' : '启用失败')
  } finally {
    strategyBusy.value = false
  }
}

// 每月盈亏柱状图：盈利红色、亏损绿色，点击柱子切换月份
const pnlOption = computed(() => {
  const rows = monthRows.value
  return {
    backgroundColor: 'transparent',
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'shadow' },
      backgroundColor: 'rgba(10,17,32,0.95)',
      textStyle: { color: '#e6edf7', fontSize: 12 },
      formatter: (params: any) => {
        const p = Array.isArray(params) ? params[0] : params
        const row = rows.find((r: any) => r.month === p?.name)
        if (!row) return String(p?.name || '')
        return [
          `${row.month}`,
          `盈亏金额：${signedMoney(row.pnl)}`,
          `收益率：${pct(row.ret, 2)}`,
          `卖出笔数：${num(row.trades)}`,
          `胜率：${pct(row.win_rate)}`
        ].join('<br/>')
      }
    },
    grid: { left: 64, right: 24, top: 24, bottom: 28 },
    xAxis: {
      type: 'category',
      data: rows.map((r: any) => r.month),
      axisLabel: { color: '#93a4bd', fontSize: 10 },
      axisLine: { lineStyle: { color: 'rgba(148,163,184,0.2)' } }
    },
    yAxis: {
      type: 'value',
      name: '盈亏（元）',
      nameTextStyle: { color: '#93a4bd', fontSize: 10 },
      axisLabel: {
        color: '#93a4bd',
        fontSize: 10,
        formatter: (v: number) => (Math.abs(v) >= 10000 ? `${(v / 10000).toFixed(0)}万` : String(v))
      },
      splitLine: { lineStyle: { color: 'rgba(148,163,184,0.10)' } }
    },
    series: [
      {
        name: '每月盈亏',
        type: 'bar',
        barMaxWidth: 34,
        data: rows.map((r: any) => ({
          value: r.pnl,
          // 选中月份保留红绿主色并加描边，便于和下方明细对应
          itemStyle: r.month === selectedMonth.value
            ? { color: r.pnl >= 0 ? '#f87171' : '#34d399', borderColor: '#38bdf8', borderWidth: 1.5 }
            : undefined
        })),
        itemStyle: {
          color: (p: any) => (Number(p.value) >= 0 ? '#f87171' : '#34d399'),
          borderRadius: [4, 4, 0, 0]
        },
        markLine: {
          silent: true,
          symbol: 'none',
          label: { show: false },
          lineStyle: { color: 'rgba(148,163,184,0.35)', type: 'dashed' },
          data: [{ yAxis: 0 }]
        }
      }
    ]
  }
})

function startPolling() {
  timer = window.setInterval(() => {
    if (running.value) loadRuns()
  }, 5000)
}

let strategyReady = false

// 切换顶层策略时同步子策略勾选，保证请求 flags 与策略档案一致
watch(strategyProfile, (name) => {
  syncProfileFlags(name)
})

// 日期变化时同步刷新策略校准数据
watch([start, end], () => {
  if (strategyReady) void loadStrategy()
})

onMounted(async () => {
  await initDates()
  if (typeof route.query.end === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(route.query.end)) {
    end.value = route.query.end
    start.value = daysAgoIso(end.value, 182)
  }
  await Promise.all([loadRuns(), loadStrategy()])
  const requested = String(route.query.profile || '')
  if (requested && strategyStatus.value.profiles?.some((p: any) => p.name === requested)) {
    strategyProfile.value = requested
    includeGemStar.value = route.query.gem === '1'
    syncProfileFlags(requested)
  } else if (requested) {
    error.value = '后端尚未加载所选策略，请在同步完成后重启后端。'
  }
  strategyReady = true
  startPolling()
})

onBeforeUnmount(() => {
  if (timer) window.clearInterval(timer)
})
</script>

<template>
  <div>
    <div class="error-box" v-if="error">{{ error }}</div>
    <div class="error-box" v-if="note" style="border-color: rgba(56,189,248,0.45); background: rgba(56,189,248,0.08); color: #bae6fd">{{ note }}</div>

    <div class="page-head">
      <div>
        <h1>回测与参数验证</h1>
        <div class="desc">自研轻量事件回测：T+1、涨跌停不可成交、竞价质量 real/proxy/none 区分；成交明细按卖出批次逐笔核对。</div>
      </div>
      <div class="toolbar">
        <el-button :disabled="busy" @click="loadRuns">刷新列表</el-button>
        <el-button v-if="run.status === 'running'" type="danger" @click="cancelRun">取消回测</el-button>
      </div>
    </div>

    <div class="panel">
      <div class="panel-head">
        <div class="panel-title">新建回测</div>
        <span class="tiny muted">不指定日期时读取配置中的 start/end</span>
      </div>
      <div class="panel-body">
        <el-form class="backtest-form" label-position="top">
          <div class="grid grid-4">
            <el-form-item label="开始日期">
              <el-date-picker v-model="start" type="date" value-format="YYYY-MM-DD" format="YYYY-MM-DD" placeholder="开始日期" />
            </el-form-item>
            <el-form-item label="结束日期">
              <el-date-picker v-model="end" type="date" value-format="YYYY-MM-DD" format="YYYY-MM-DD" placeholder="结束日期" />
            </el-form-item>
            <el-form-item label="初始资金">
              <el-input-number v-model="capital" :min="0" :step="10000" controls-position="right" />
            </el-form-item>
            <el-form-item label="策略">
              <el-select v-model="strategyProfile">
                <el-option v-for="p in profileOptions" :key="p.name" :value="p.name" :label="p.label" />
              </el-select>
            </el-form-item>
            <el-form-item label="策略版本">
              <el-select v-model="strategyVersion" clearable placeholder="当前配置">
                <el-option v-for="v in strategyVersions" :key="v.version" :value="v.version" :label="versionOptionLabel(v)" />
              </el-select>
            </el-form-item>
            <el-form-item label="竞价模式">
              <el-select v-model="auctionMode">
                <el-option value="archive_first" label="优先真实归档，缺失用开盘价代理" />
                <el-option value="proxy" label="只用开盘价代理" />
                <el-option value="none" label="关闭竞价过滤" />
              </el-select>
            </el-form-item>
            <el-form-item label="最大持仓数">
              <el-input-number v-model="maxPositions" :min="1" :max="20" controls-position="right" />
            </el-form-item>
            <el-form-item label="单题材上限">
              <el-input-number v-model="maxPerTheme" :min="1" :max="20" controls-position="right" />
            </el-form-item>
            <el-form-item label="滑点（bps）">
              <el-input-number v-model="slippageBps" :min="0" :max="200" controls-position="right" />
            </el-form-item>
            <el-form-item v-if="isRelay" label="单笔风险预算（仅回测）">
              <el-select v-model="riskBudget" clearable placeholder="沿用配置">
                <el-option label="0.5%" :value="0.005" />
                <el-option label="1% · 压力对照" :value="0.01" />
              </el-select>
            </el-form-item>
            <el-form-item label="自适应参数">
              <el-radio-group v-model="adaptive">
                <el-radio-button :value="false">关闭</el-radio-button>
                <el-radio-button :value="true">开启</el-radio-button>
              </el-radio-group>
            </el-form-item>
          </div>
        </el-form>
        <div v-if="isRelay" class="tiny muted" style="margin-top:4px">
          <div v-if="strategyProfile === 'mainline_handover'">
            沿用单主线首选。新方向连续两日领强、至少两股连板且高度不降，原主线高度和涨停家数都未增加时，允许提前切换。切换只调整新开仓方向。
          </div>
          <div v-if="strategyProfile === 'mainline_only'">
            只做一条确认主线，沿用主线锚定的竞价区间，只取首选，未成交则放弃。
          </div>
          <div v-if="['mainline_focus','mainline_attack'].includes(strategyProfile)">
            只做一条确认主线，日榜换位不追轮动。顺序递补，每天最多新开一只。
            {{ strategyProfile === 'mainline_focus' ? '按板高、首封、成交额选独立锚，次日锚股无高开或缺报价即跳过。' : '允许同题材较低身位的早盘换手板递补。' }}
          </div>
          <div v-if="strategyProfile.startsWith('anchor_')">
            同题材昨日涨停股剔除自身后，比对高标、成交额最大股与上涨家数。
            {{ strategyProfile === 'anchor_divergence' ? '板块共振的主线连板只接受平开至高开 3%。' : '发酵或修复时，板块共振且梯队扩散的主线连板允许平开。' }}
            分时叠图仅用于观察。
          </div>
          <div v-if="strategyProfile === 'dragon_cycle'">
            每个题材最多选一只。区分首次分歧回封、卡位晋级、断板反包与二波接力。确认主线切换当天暂停旧主线。
          </div>
          <div v-if="strategyProfile === 'dragon_leader'">
            每个题材最多选一只。比较首封顺序、回封强度和昨日高标反馈，二波需验证断板，补涨需一字高标先封。
          </div>
          仅用来源涨停归因，按主线连板、二波连板、补涨排序。成交不足万亿时关闭趋势加分，冰点和退潮暂停开仓。
        </div>
        <div v-else class="tiny muted" style="margin-top:4px">选股与一键选强同源：主线强度 Top N；策略开关只影响加分项。</div>
        <div class="strategy-flags" style="margin-top:12px">
          <el-checkbox v-for="name in visibleStrategies" :key="name" v-model="strategyFlags[name]" class="strategy-flag">
            {{ isRelay ? relayLabels[name] : strategyLabel(name) }}
          </el-checkbox>
          <el-checkbox v-if="!isRelay" v-model="allowWeak" class="strategy-flag">弱市试错（Top3 · 总仓≤10%）</el-checkbox>
          <el-checkbox v-model="includeGemStar" class="strategy-flag">含创业板/科创板</el-checkbox>
        </div>
        <div class="toolbar" style="margin-top:12px">
          <el-button type="primary" :loading="busy" @click="createRun">提交回测</el-button>
          <span class="tiny muted">回测在后台线程执行，可关闭页面后回来查看</span>
        </div>
      </div>
    </div>

    <div class="panel" style="margin-top:16px">
      <div class="panel-head">
        <div class="panel-title">历史回测</div>
        <span class="tiny muted">选中行查看详情与报告</span>
      </div>
      <div class="panel-body tight">
        <div class="scroll-x">
          <table class="tbl" v-if="runs.length">
            <thead><tr><th>Run ID</th><th>创建时间</th><th>区间</th><th>策略</th><th class="num">单笔风险预算</th><th class="num">初始资金</th><th>自适应</th><th>状态</th><th class="num">总收益</th><th class="num">胜率</th><th class="num">笔数</th><th class="num">最大回撤</th><th class="num">Sharpe</th></tr></thead>
            <tbody>
              <tr v-for="r in runs" :key="r.run_id" @click="selectRun(r.run_id)" style="cursor:pointer"
                :class="{ highlight: r.run_id === selected }">
                <td class="mono tiny nowrap">{{ r.run_id }}</td>
                <td class="tiny muted nowrap">{{ formatDateTime(r.created_at) }}</td>
                <td class="tiny nowrap">{{ r.start_date }} ~ {{ r.end_date }}</td>
                <td class="tiny nowrap">{{ savedProfile(r) }}</td>
                <td class="num">{{ r.metrics?.risk_per_trade != null ? pct(r.metrics.risk_per_trade) : '—' }}</td>
                <td class="num">{{ num(r.capital, 0) }}</td>
                <td><span class="badge" :class="r.adaptive ? 'info' : 'muted'">{{ r.adaptive ? '开' : '关' }}</span></td>
                <td><span :class="statusClass(r.status)">{{ r.status }}</span></td>
                <td class="num" :class="trendClass(r.metrics?.total_return)">{{ pct(r.metrics?.total_return, 2) }}</td>
                <td class="num">{{ pct(r.metrics?.win_rate, 2) }}</td>
                <td class="num">{{ num(r.metrics?.trades) }}</td>
                <td class="num down">{{ pct(r.metrics?.max_drawdown, 2) }}</td>
                <td class="num">{{ num(r.metrics?.sharpe, 2) }}</td>
              </tr>
            </tbody>
          </table>
          <div class="empty" v-else>暂无回测记录，配置参数后提交</div>
        </div>
        <div class="pager" v-if="total > pageSize">
          <el-pagination
            layout="total, prev, pager, next"
            :total="total"
            :page-size="pageSize"
            :current-page="page"
            @current-change="changePage"
          />
        </div>
      </div>
    </div>

    <div class="panel" style="margin-top:16px">
      <div class="panel-head">
        <div class="panel-title">策略校准</div>
        <span class="tiny muted">情绪快照 · 参数版本 · 影子验证 · 日报 · 日期 {{ strategyDate || '-' }}</span>
      </div>
      <div class="panel-body">
        <div class="status-grid">
          <MetricCard label="当前策略" :value="currentProfileLabel" small />
          <MetricCard label="生效参数版本" :value="strategyStatus.active_version || '-'" small />
          <MetricCard label="生效策略版本" :value="strategyStatus.active_strategy_version || '-'" small />
          <MetricCard
            label="参数锁定"
            :value="strategyStatus.locked ? '已锁定' : '未锁定'"
            :tone="strategyStatus.locked ? 'down' : 'muted'"
            small
          />
          <MetricCard
            label="已实现样本"
            :value="num(strategyStatus.samples)"
            :foot="`画像阶段 ${num(strategyStatus.profile_stages)} · 数据日期 ${strategyStatus.date || '-'}`"
            small
          />
        </div>

        <div class="subhead">
          <span class="subhead-title">情绪校准快照</span>
          <span class="tiny muted">{{ sentimentSnapshot.date || '暂无快照' }}</span>
        </div>
        <div class="sent-grid" v-if="sentimentReady">
          <div class="sent-block" v-for="block in sentimentBlocks" :key="block.title">
            <div class="sent-title">{{ block.title }}</div>
            <div class="sent-row" v-for="item in block.items" :key="item.k">
              <span class="k">{{ item.k }}</span>
              <span class="v" :class="item.trend">
                <span v-if="item.badge" class="badge" :class="item.badge.tone">{{ item.badge.text }}</span>
                <template v-else>{{ item.v }}</template>
              </span>
            </div>
          </div>
        </div>
        <div class="empty" v-else>暂无情绪校准快照（需先构建行情特征）</div>

        <div class="strategy-actions">
          <el-button :loading="strategyLoading" @click="loadStrategy">刷新</el-button>
          <el-button :disabled="strategyBusy" @click="recalibrate(false)">仅评估</el-button>
          <el-button type="primary" :disabled="strategyBusy" @click="recalibrate(true)">校准并应用</el-button>
          <el-button :disabled="strategyBusy" @click="toggleLock">{{ strategyStatus.locked ? '解锁参数' : '锁定参数' }}</el-button>
          <el-button
            :disabled="strategyBusy || !selectedVersion"
            @click="activateVersion(selectedVersion, true)"
          >
            回滚到选中版本
          </el-button>
        </div>
        <div class="tiny muted">
          选中版本：{{ selectedVersion || '未选择（点击版本行选择）' }}；
          保存版本使用历史回测选中记录 {{ selected || '-' }}
        </div>

        <div class="subhead">
          <span class="subhead-title">策略版本</span>
          <button class="btn btn-sm" :disabled="strategyBusy || !selected" @click="saveVersion">保存当前回测为版本</button>
        </div>
        <div class="scroll-x">
          <table class="tbl" v-if="strategyVersions.length">
            <thead><tr><th>版本</th><th>策略</th><th>状态</th><th>锁定</th><th>来源</th><th>时间</th><th class="num">胜率</th><th class="num">期望</th><th class="num">笔数</th><th class="num">最大回撤</th><th>操作</th></tr></thead>
            <tbody>
              <tr
                v-for="v in strategyVersions"
                :key="v.version"
                style="cursor:pointer"
                :class="{ highlight: v.version === selectedVersion }"
                @click="selectedVersion = v.version"
              >
                <td class="mono tiny nowrap">{{ v.version }}</td>
                <td class="tiny nowrap">{{ v.label || profileLabel(v.profile) }}</td>
                <td>
                  <span class="badge" :class="v.version === strategyStatus.active_strategy_version ? 'success' : 'muted'">
                    {{ v.version === strategyStatus.active_strategy_version ? '生效' : (v.status || '存档') }}
                  </span>
                </td>
                <td><span class="badge" :class="v.pinned ? 'info' : 'muted'">{{ v.pinned ? '锁定' : '未锁' }}</span></td>
                <td class="tiny muted nowrap">{{ v.source || '-' }}</td>
                <td class="tiny muted nowrap">{{ formatDateTime(v.created_at) }}</td>
                <td class="num">{{ pct(v.metrics?.win_rate) }}</td>
                <td class="num" :class="trendClass(v.metrics?.expectancy)">{{ pct(v.metrics?.expectancy, 2) }}</td>
                <td class="num">{{ num(v.metrics?.trades) }}</td>
                <td class="num down">{{ pct(v.metrics?.max_drawdown) }}</td>
                <td class="nowrap">
                  <button class="btn btn-sm" :disabled="strategyBusy" @click.stop="togglePin(v)">
                    {{ v.pinned ? '解锁' : '锁定' }}
                  </button>
                  <button
                    class="btn btn-sm"
                    :disabled="strategyBusy"
                    @click.stop="activateVersion(v.version, v.version === strategyStatus.active_strategy_version)"
                  >
                    {{ v.version === strategyStatus.active_strategy_version ? '回滚' : '启用' }}
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
          <div class="empty" v-else>暂无策略版本，可保存当前回测生成版本</div>
        </div>

        <div class="subhead">
          <span class="subhead-title">校准日报</span>
          <span class="tiny muted">{{ strategyReport.date || '-' }}</span>
        </div>
        <div class="empty" v-if="!strategyReport.available">暂无日报</div>
        <pre v-else class="pre report-pre">{{ strategyReport.text || '暂无内容' }}</pre>
      </div>
    </div>

    <template v-if="selected && (report.run_id === selected || run.run_id === selected)">
      <div class="tiny muted" style="margin-top:16px">
        已选报告 · {{ savedProfile(run) }} · {{ run.start_date }} 至 {{ run.end_date }} · {{ selected }}
      </div>
      <div class="grid grid-4" style="margin-top:16px">
        <MetricCard label="总收益" :value="pct(metrics.total_return, 2)" :tone="Number(metrics.total_return) >= 0 ? 'up' : 'down'" :foot="`年化 ${pct(metrics.annual_return)} · 超额 ${pct(metrics.excess_return)}`" />
        <MetricCard label="已平仓胜率 / 单笔盈亏比"
          :value="metrics.trades ? pct(metrics.win_rate, 2) + ' / ' + (metrics.payoff_ratio == null ? '—' : num(metrics.payoff_ratio, 2)) : '— / —'"
          :foot="num(metrics.trades) + ' 笔 · 扣费后期望 ' + (metrics.trades ? pct(metrics.expectancy, 2) : '—')" />
        <MetricCard label="最大回撤" :value="pct(metrics.max_drawdown, 2)" :foot="'单笔最差 ' + (metrics.trades ? pct(metrics.max_single_loss, 2) : '—')" />
        <MetricCard label="Sharpe / Calmar" :value="`${num(metrics.sharpe, 2)} / ${num(metrics.calmar, 2)}`" :foot="`平均暴露 ${pct(metrics.avg_exposure, 2)} · 持有 ${num(metrics.avg_hold_days, 1)} 日`" />
      </div>

      <div class="panel" style="margin-top:16px">
        <div class="panel-head">
          <el-radio-group v-model="splitKey" size="small">
            <el-radio-button v-for="s in splitOptions" :key="s.key" :value="s.key">{{ s.title }}</el-radio-button>
          </el-radio-group>
          <span class="tiny muted">胜率研究目标 70% · 未平仓 {{ metrics.open_positions ?? '—' }} 笔</span>
        </div>
        <div class="panel-body tight">
          <div class="scroll-x">
            <div class="tiny muted" style="padding:8px 12px">
              <div v-if="metrics.risk_per_trade != null">
                单笔风险预算 {{ pct(metrics.risk_per_trade) }} · 单边滑点 {{ metrics.slippage_bps }} bp · 平均仓位 {{ pct(metrics.avg_exposure, 2) }}
              </div>
              <div v-if="metrics.missing_sessions?.length" class="down">
                缺 {{ metrics.missing_sessions.length }} 日行情，跨缺口计划已失效，持仓期间净值可能失真。
              </div>
              <div v-if="metrics.auction_quality?.proxy">
                {{ metrics.auction_quality.proxy.trades }} 笔按开盘价代理竞价，未模拟排队。
              </div>
              <div v-if="run.strategy_profile === 'mainline_focus'">
                锚股溢价按次日开盘价测算，看到竞价结果后能否按开盘价成交仍待验证。
              </div>
              <div v-if="metrics.relay_days">
                {{ metrics.days }} 个交易日 · 有候选 {{ metrics.relay_days.with_candidates }} 天 ·
                缺归因 {{ metrics.relay_days.no_attribution }} 天 · 风控暂停 {{ metrics.relay_days.blocked }} 天 ·
                无主线 {{ metrics.relay_days.no_mainline }} 天 · 个股未通过 {{ metrics.relay_days.filtered }} 天
              </div>
              <div v-if="metrics.taxonomy_version">题材归因版本 {{ metrics.taxonomy_version }}</div>
              <div v-if="metrics.focus_days">
                收盘主线判断（含未成交日）<span v-for="(n, state) in metrics.focus_days" :key="state"> · {{ state }} {{ n }} 天</span>
              </div>
              <details v-if="metrics.activity">
                <summary style="cursor:pointer">
                  收盘持仓 {{ metrics.activity.holding_days }} 天 · 空仓 {{ metrics.activity.flat_days }} 天 ·
                  持仓变动 {{ metrics.activity.changed_days }} 天 · 同日买卖 {{ metrics.activity.rotation_days }} 天
                </summary>
                <div>买入 {{ metrics.activity.buy_days }} 天 · 卖出 {{ metrics.activity.sell_days }} 天 ·
                  剔除首尾、行情缺口及前日退潮或冰点后，{{ metrics.activity.eligible_days }} 天中有 {{ metrics.activity.active_eligible_days }} 天股数变动（含减仓）</div>
                <div>收盘空仓原因<span v-for="(n, reason) in metrics.activity.flat_reasons" :key="reason"> · {{ reason }} {{ n }} 天</span></div>
              </details>
              <div v-if="metrics.relay_backfill_days">
                {{ metrics.relay_backfill_days }} 天的有效归因包含事后回填，仅用于历史研究，无法确认信号日已可获取。
              </div>
              <div v-if="metrics.relay_signals">
                收盘候选次数（含未成交）
                <span v-for="(count, key) in metrics.relay_signals" :key="key"> · {{ key }} {{ count }}</span>
              </div>
              <details v-if="metrics.relay_execution && Object.keys(metrics.relay_execution).length">
                <summary style="cursor:pointer">候选去向 · 成交与放弃原因</summary>
                <div v-for="(outcomes, family) in metrics.relay_execution" :key="family">
                  <b>{{ family }}</b>
                  <span v-for="(count, reason) in outcomes" :key="reason"> · {{ reason }} {{ count }} 次</span>
                </div>
                <div>成交按买入次数统计，胜率只计扣费后已平仓交易。</div>
              </details>
              <details v-if="metrics.leader_exclusions && Object.keys(metrics.leader_exclusions).length">
                <summary style="cursor:pointer">龙头战法排除原因 · 按候选次数统计</summary>
                <div v-for="(count, reason) in metrics.leader_exclusions" :key="reason">{{ reason }} · {{ count }} 次</div>
              </details>
              <template v-if="metrics.win_rate_ci95">
                胜率 95% 区间 {{ pct(metrics.win_rate_ci95[0]) }} – {{ pct(metrics.win_rate_ci95[1]) }}（假设交易独立） ·
              </template>
              单笔盈亏比采用平均盈利率除以平均亏损率绝对值，缺少任一类样本时不计算。
            </div>
            <table class="tbl" v-if="setupFamilyRows.length">
              <thead><tr><th>信号日分组</th><th class="num">笔数</th><th class="num">胜率</th><th class="num">期望</th><th class="num">平均持有</th></tr></thead>
              <tbody>
                <tr v-for="row in setupFamilyRows" :key="row.name">
                  <td class="nowrap">{{ row.name }}</td>
                  <td class="num">{{ num(row.trades) }}</td>
                  <td class="num">{{ pct(row.win_rate, 2) }}</td>
                  <td class="num" :class="trendClass(row.expectancy)">{{ pct(row.expectancy, 2) }}</td>
                  <td class="num">{{ num(row.avg_hold, 1) }} 日</td>
                </tr>
              </tbody>
            </table>
            <div class="empty" v-else>暂无已平仓交易分组</div>
          </div>
        </div>
      </div>

      <div class="panel" style="margin-top:16px">
        <div class="panel-head">
          <div class="panel-title">每月盈亏</div>
          <span class="tiny muted">{{ monthRows.length }} 个月 · 点击柱子查看该月汇总</span>
        </div>
        <div class="panel-body">
          <div class="empty" v-if="!monthRows.length">暂无月度盈亏数据</div>
          <template v-else>
            <EChart :option="pnlOption" class="chart" @chart-click="onMonthClick" />
            <div class="month-grid" v-if="selectedMonthRow">
              <MetricCard label="盈亏金额" :value="signedMoney(selectedMonthRow.pnl)" :tone="selectedMonthRow.pnl >= 0 ? 'up' : 'down'" small />
              <MetricCard label="收益率" :value="pct(selectedMonthRow.ret, 2)" :tone="selectedMonthRow.ret >= 0 ? 'up' : 'down'" small />
              <MetricCard label="卖出笔数" :value="num(selectedMonthRow.trades)" small />
              <MetricCard label="胜率" :value="pct(selectedMonthRow.win_rate)" :foot="`盈利 ${num(selectedMonthRow.wins)} 笔`" small />
            </div>
          </template>
        </div>
      </div>

      <div class="panel" style="margin-top:16px">
        <div class="panel-head">
          <div class="panel-title">成交明细（按交易笔数）</div>
          <span class="tiny muted">{{ tradeStats.count }} 笔 · 盈利 {{ tradeStats.wins }} 笔 · 亏损 {{ tradeStats.losses }} 笔 · 胜率 {{ pct(tradeStats.winRate) }}</span>
        </div>
        <div class="panel-body tight">
          <div class="tiny muted" style="margin-bottom:8px">一笔买入即使分多次卖出也按 1 笔统计；卖出日显示首末日期，点击「详情」查看全部卖出批次</div>
          <div class="scroll-x">
            <table class="tbl" v-if="tradeRows.length">
              <thead><tr><th>代码</th><th>名称</th><th>买入日</th><th class="num">买入价</th><th class="num">买入股数</th><th>卖出日</th><th class="num">卖出股数</th><th class="num">卖出批次</th><th class="num">本次盈亏</th><th class="num">本次收益率</th><th>操作</th></tr></thead>
              <tbody>
                <tr v-for="(t, i) in tradeRows" :key="`${t.seq}-${t.code}-${t.buy_date}-${i}`">
                  <td class="mono nowrap">{{ t.code }}</td>
                  <td class="nowrap">{{ t.name }}</td>
                  <td class="tiny nowrap">{{ t.buy_date || '-' }}</td>
                  <td class="num">{{ num(t.buy_price, 2) }}</td>
                  <td class="num">{{ num(t.shares) }}</td>
                  <td class="tiny nowrap">{{ tradeSellLabel(t) }}</td>
                  <td class="num">{{ num(tradeSellShares(t)) }}</td>
                  <td class="num muted">{{ tradeFills(t).length || 1 }}</td>
                  <td class="num" :class="trendClass(tradePnl(t))">{{ signedMoney(tradePnl(t)) }}</td>
                  <td class="num" :class="trendClass(t.ret)">{{ pct(t.ret, 2) }}</td>
                  <td><button class="btn btn-sm" @click="openDetail(t)">详情</button></td>
                </tr>
              </tbody>
            </table>
            <div class="empty" v-else>暂无成交</div>
          </div>
        </div>
        <div class="panel-foot">
          共 {{ tradeStats.count }} 笔 · 总买入金额 ¥{{ num(tradeTotals.buy, 0) }} · 总卖出金额 ¥{{ num(tradeTotals.sell, 0) }} ·
          累计已实现盈亏 <span :class="trendClass(tradeTotals.pnl)">{{ signedMoney(tradeTotals.pnl) }}</span>
        </div>
      </div>

      <el-dialog v-model="detailOpen" title="成交详情" width="640px">
        <template v-if="detailTrade">
          <div class="detail-head">
            <span class="mono">{{ detailTrade.code }}</span>
            <span>{{ detailTrade.name || '-' }}</span>
            <span class="badge info">{{ strategyLabel(detailTrade.strategy) }}</span>
            <span class="badge muted">卖出 {{ detailFills.length || 1 }} 批次</span>
          </div>
          <div class="detail-grid">
            <div class="detail-item"><span class="detail-k">买入日</span><span class="detail-v">{{ detailTrade.buy_date || '-' }}</span></div>
            <div class="detail-item"><span class="detail-k">买入价</span><span class="detail-v">{{ num(detailTrade.buy_price, 2) }}</span></div>
            <div class="detail-item"><span class="detail-k">买入股数</span><span class="detail-v">{{ num(detailTrade.shares) }}</span></div>
            <div class="detail-item"><span class="detail-k">买入金额</span><span class="detail-v">¥{{ num(detailBuyAmount, 0) }}</span></div>
            <div class="detail-item"><span class="detail-k">卖出日</span><span class="detail-v">{{ tradeSellLabel(detailTrade) }}</span></div>
            <div class="detail-item"><span class="detail-k">卖出股数</span><span class="detail-v">{{ num(detailSellShares) }}</span></div>
            <div class="detail-item"><span class="detail-k">卖出金额</span><span class="detail-v">¥{{ num(tradeSellAmount(detailTrade), 0) }}</span></div>
            <div class="detail-item"><span class="detail-k">持有天数</span><span class="detail-v">{{ num(detailTrade.hold_days) }}</span></div>
            <div class="detail-item"><span class="detail-k">本次盈亏</span><span class="detail-v" :class="trendClass(detailPnl)">{{ signedMoney(detailPnl) }}</span></div>
            <div class="detail-item"><span class="detail-k">本次收益率</span><span class="detail-v" :class="trendClass(detailTrade.ret)">{{ pct(detailTrade.ret, 2) }}</span></div>
          </div>
          <div class="detail-reason"><span class="detail-k">买入原因</span><div>{{ detailTrade.buy_reason || '-' }}</div></div>
          <div class="detail-reason"><span class="detail-k">卖出原因</span><div>{{ detailTrade.reason || '-' }}</div></div>

          <div class="subhead" v-if="detailFills.length">
            <span class="subhead-title">卖出批次</span>
            <span class="tiny muted">买入 {{ num(detailTrade.shares) }} 股 · 累计卖出 {{ num(detailSellShares) }} 股</span>
          </div>
          <div class="scroll-x" v-if="detailFills.length">
            <table class="tbl">
              <thead><tr><th class="num">批次</th><th>卖出日</th><th class="num">卖出价</th><th class="num">卖出股数</th><th class="num">本批盈亏</th><th class="num">本批收益率</th></tr></thead>
              <tbody>
                <tr v-for="(f, idx) in detailFills" :key="`${f.sell_date}-${f.batch}-${idx}`">
                  <td class="num muted">{{ f.batch ?? 1 }}</td>
                  <td class="tiny nowrap">{{ f.sell_date || '-' }}</td>
                  <td class="num">{{ num(f.sell_price, 2) }}</td>
                  <td class="num">{{ num(f.shares) }}</td>
                  <td class="num" :class="trendClass(f.pnl)">{{ signedMoney(f.pnl) }}</td>
                  <td class="num" :class="trendClass(f.ret)">{{ pct(f.ret, 2) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </template>
      </el-dialog>
    </template>
  </div>
</template>

<style scoped lang="less">
.backtest-form { margin-bottom: 16px; }
.backtest-form :deep(.el-form-item) { margin-bottom: 0; }
.backtest-form :deep(.el-radio-button.is-active .el-radio-button__inner) {
  background: var(--selected);
  color: var(--accent);
  border-color: var(--accent);
  box-shadow: none;
}
.backtest-form :deep(.el-date-editor),
.backtest-form :deep(.el-input-number),
.backtest-form :deep(.el-select) { width: 100%; }
.backtest-form :deep(.el-radio-group) { display: flex; width: 100%; }
.backtest-form :deep(.el-radio-button) { flex: 1 1 0; }
.backtest-form :deep(.el-radio-button__inner) { width: 100%; }

.strategy-flags { display: flex; flex-wrap: wrap; gap: 6px; }
.strategy-flag {
  --el-checkbox-height: 28px;
  margin-right: 0;
  padding: 3px 10px;
  border: 1px solid var(--border);
  border-radius: 6px;
  background: var(--bg-soft);
  &.is-checked { color: var(--accent); border-color: #34537c; background: var(--selected); }
}
.strategy-flag :deep(.el-checkbox__label) { font-size: 12px; color: inherit; }

.pager { display: flex; justify-content: flex-end; margin-top: 12px; }

// 策略校准面板
.status-grid { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 10px; }

.subhead {
  display: flex; align-items: center; justify-content: space-between; gap: 10px;
  margin: 18px 0 8px;
}
.subhead-title { font-size: 12px; font-weight: 700; letter-spacing: 0.4px; color: #cbd5e1; }

.sent-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px; }
.sent-block {
  border: 1px solid var(--border); border-radius: 9px; padding: 10px 12px;
  background: rgba(8, 15, 28, 0.35);
}
.sent-title { font-size: 11px; color: var(--muted); letter-spacing: 0.4px; margin-bottom: 6px; }
.sent-row {
  display: flex; align-items: center; justify-content: space-between; gap: 10px;
  font-size: 12px; padding: 3px 0;

  .k { color: var(--muted); }
  .v { text-align: right; }
}

.strategy-actions { display: flex; flex-wrap: wrap; gap: 8px; margin: 14px 0 6px; }

// 每月盈亏：图表下方该月汇总指标
.month-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; margin-top: 12px; }

.report-pre { max-height: 240px; margin: 8px 0 0; }

// 成交详情弹窗
.detail-head { display: flex; align-items: center; gap: 10px; margin-bottom: 12px; font-size: 14px; }
.detail-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px 12px; }
.detail-item {
  display: flex; align-items: center; justify-content: space-between; gap: 8px;
  padding: 5px 9px; font-size: 12px;
  border: 1px solid var(--border); border-radius: 6px;
  background: rgba(8, 15, 28, 0.30);
}
.detail-k { color: var(--muted); white-space: nowrap; }
.detail-v { text-align: right; }
.detail-reason { margin-top: 10px; font-size: 12px; }
.detail-reason div { margin-top: 4px; color: #cbd5e1; line-height: 1.6; }

@media (max-width: 1180px) {
  .status-grid { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .sent-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .month-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .detail-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}

@media (max-width: 860px) {
  .status-grid, .sent-grid, .month-grid, .detail-grid { grid-template-columns: 1fr; }
}

</style>
