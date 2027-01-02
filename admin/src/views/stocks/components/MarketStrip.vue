<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api } from '../../../api'
import { todayIso } from '../chart/utils'
import { formatDate, formatTime, formatMonthDayTime, money, num, pctNum, trendClass } from '../../../format'

defineProps<{ activeCode?: string; compact?: boolean }>()
const emit = defineEmits<{
  (e: 'update:marketTrading', value: boolean): void
  (e: 'update:marketTs', value: string): void
  (e: 'initial-index', idx: any): void
  (e: 'select-index', idx: any): void
}>()

const marketCycle = ref<any>({})
const marketIntraday = ref<any>({})
const marketCycleError = ref('')
const marketIntradayError = ref('')
const marketStatus = computed(() => String(marketIntraday.value?.market_status || ''))
const marketTrading = computed(() => marketStatus.value === '交易中' || marketStatus.value === '集合竞价')
const marketTime = computed(() => {
  const ts = marketIntraday.value?.ts
  if (!ts) return formatDate(marketCycle.value?.date, '')
  return formatDate(ts) === todayIso() ? formatTime(ts) : formatMonthDayTime(ts)
})
const marketIndices = computed(() => (Array.isArray(marketCycle.value?.indices) ? marketCycle.value.indices : []))
const marketMetrics = computed(() => marketCycle.value?.metrics || {})
const intradayMarket = computed(() => marketIntraday.value?.market || {})
const quoteWarning = computed(() => {
  if (marketIntraday.value.stale) return '行情延迟'
  if (marketIntraday.value.partial) return '行情不全'
  return ''
})
const coverage = computed(() => {
  const { quote_count, missing, repaired } = intradayMarket.value
  if (!quote_count) return '数据时间'
  return `有效报价 ${quote_count} 只 · 补查成功 ${repaired} 只 · 股票池内无有效报价 ${missing} 只（可能含停牌）`
})
let marketTimer: number | undefined
let initialized = false
let loading = false
let disposed = false
const trends = ref<Record<string, string>>({})

// 迷你图使用近期日线收盘价，独立于盘中报价轮询。
async function loadTrend(code: string) {
  try {
    const { rows } = await api.get(`/api/market/index/${encodeURIComponent(code)}/bars?limit=24`)
    const values = rows.map((row: any) => Number(row.close)).filter(Number.isFinite)
    if (values.length < 2) return
    const min = Math.min(...values)
    const range = Math.max(...values) - min
    trends.value[code] = values.map((value: number, i: number) => {
      const x = i * 64 / (values.length - 1)
      const y = range ? 26 - (value - min) * 24 / range : 14
      return `${x.toFixed(1)},${y.toFixed(1)}`
    }).join(' ')
  } catch {
    // 缺少日线时仍展示指数报价。
  }
}

async function loadMarket() {
  if (loading || document.hidden || disposed) return
  loading = true
  window.clearTimeout(marketTimer)
  const signal = AbortSignal.timeout(30_000)
  const [cycleResult, statusResult] = await Promise.allSettled([
    api.get('/api/market/cycle', signal),
    api.get('/api/intraday/status', signal)
  ])
  loading = false
  if (disposed) return
  if (cycleResult.status === 'fulfilled') {
    marketCycle.value = cycleResult.value || {}
    marketCycleError.value = ''
  } else {
    marketCycleError.value = cycleResult.reason?.message || '指数加载失败'
  }
  if (statusResult.status === 'fulfilled') {
    marketIntraday.value = statusResult.value || {}
    marketIntradayError.value = ''
  } else {
    marketIntradayError.value = statusResult.reason?.message || '盘中状态加载失败'
  }
  if (!initialized && marketIndices.value.length) {
    initialized = true
    const indices = marketIndices.value
    emit('initial-index', indices.find((idx: any) => idx.code === 'sh000001') || indices[0])
    for (const idx of indices) void loadTrend(idx.code)
  }
  // 休市时仍向后端确认交易状态，避免午休或跨日后永远停在上一轮。
  const retry = marketIntradayError.value || marketCycleError.value
  marketTimer = window.setTimeout(loadMarket, marketTrading.value || retry ? 20_000 : 60_000)
}

watch(() => marketIntradayError.value ? '' : marketIntraday.value.ts, (ts) => emit('update:marketTs', ts || ''))
watch(marketTrading, (value) => emit('update:marketTrading', value), { immediate: true })

onMounted(() => {
  void loadMarket()
  document.addEventListener('visibilitychange', loadMarket)
})

onBeforeUnmount(() => {
  disposed = true
  window.clearTimeout(marketTimer)
  document.removeEventListener('visibilitychange', loadMarket)
})
</script>

<template>
  <div class="market-strip" :class="{ compact }">
    <button
      class="market-index"
      :class="{ muted: marketCycleError }"
      v-for="idx in marketIndices"
      :key="idx.code"
      :aria-pressed="idx.code === activeCode"
      @click="emit('select-index', idx)"
      :title="marketCycleError ? `指数刷新失败，正在重试 · ${marketCycleError}` : `查看${idx.name || idx.code} K线`"
    >
      <span class="market-index-name">{{ idx.name || idx.code }}</span>
      <span class="market-index-close">{{ num(idx.close, 2) }}</span>
      <span class="market-index-pct" :class="trendClass(idx.pct_chg)">{{ idx.pct_chg > 0 ? '+' : '' }}{{ pctNum(idx.pct_chg, 2) }}</span>
      <svg v-if="trends[idx.code]" :class="trendClass(idx.pct_chg)" viewBox="0 0 64 30" aria-hidden="true">
        <title>近期日线收盘走势</title>
        <defs>
          <linearGradient :id="'fill-' + idx.code" x2="0" y2="1">
            <stop stop-color="currentColor" stop-opacity=".3" />
            <stop offset="1" stop-color="currentColor" stop-opacity="0" />
          </linearGradient>
        </defs>
        <polygon :points="'0,30 ' + trends[idx.code] + ' 64,30'" :fill="'url(#fill-' + idx.code + ')'" />
        <polyline :points="trends[idx.code]" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" />
      </svg>
    </button>
    <div class="market-index market-empty" v-if="!marketIndices.length">
      <span class="market-index-name">指数</span>
      <span class="muted tiny">{{ marketCycleError || marketCycle.date ? '暂无数据' : '加载中…' }}</span>
    </div>
    <div class="market-stat">
      <span class="k">涨停 / 跌停 / 炸板</span>
      <span class="v" v-if="intradayMarket.zt_count != null || marketMetrics.zt_count != null">
        <b class="up">{{ num(intradayMarket.zt_count ?? marketMetrics.zt_count) }}</b> /
        <b class="down">{{ num(intradayMarket.dt_count ?? marketMetrics.dt_count) }}</b> /
        {{ num(intradayMarket.broken_count ?? marketMetrics.broken_count) }}
      </span>
      <span class="v muted" v-else>暂无数据</span>
    </div>
    <div class="market-stat">
      <span class="k">成交额</span>
      <span class="v">{{ marketCycleError && marketIntradayError ? '暂无数据' : money(intradayMarket.total_amount ?? marketMetrics.total_amount) }}</span>
    </div>
    <div class="market-stat status">
      <span class="k" :class="{ live: marketTrading && !marketIntradayError && !quoteWarning, delayed: !!quoteWarning }"
        :title="marketIntradayError || marketCycleError || coverage">
        {{ marketIntradayError ? '状态重试中' : quoteWarning || marketStatus || '休市' }}
      </span>
      <span class="v" :title="coverage">{{ marketTime || (marketCycleError && marketIntradayError ? '暂无数据' : '-') }}</span>
    </div>
  </div>
</template>

<style scoped lang="less">
.market-stat.status .k.delayed { color: #fde68a; }
.market-strip {
  flex: none;
  scrollbar-width: none;
  display: flex;
  align-items: stretch;
  white-space: nowrap;
  overflow-x: auto;
  padding: 0 6px;
  background: var(--bg-soft);
  border-bottom: 1px solid var(--border);
  font-size: 12px;
}
.market-index, .market-stat {
  flex: 1 0 auto;
  padding: 10px clamp(12px, 1.25vw, 28px);
  display: grid;
  align-items: center;
  gap: 3px 10px;
  position: relative;
  &:not(:first-child)::before {
    content: "";
    position: absolute;
    inset: 20% auto 20% 0;
    border-left: 1px solid var(--border);
  }
}
.market-index {
  grid-template-columns: auto 1fr auto;
  grid-template-rows: auto auto;
  border: none;
  background: transparent;
  cursor: pointer;
  text-align: left;
  flex-grow: 2;
  &:hover, &[aria-pressed=true] { background: var(--panel-2); }
  &[aria-pressed=true] { box-shadow: inset 0 -2px var(--accent); }
  svg { grid-area: 1 / 3 / 3; width: clamp(50px, 4.5vw, 76px); overflow: visible; }
}
.market-index-name { grid-column: 1 / 3; color: #bcc9db; }
.market-index-close { grid-area: 2 / 1; font-size: 16px; font-weight: 650; }
.market-index-pct { grid-area: 2 / 2; font-weight: 600; }
.market-empty { cursor: default; }
.market-stat {
  .k { color: var(--muted); }
  .v { font-size: 14px; font-weight: 600; }
}
.status .k::before {
  content: "";
  display: inline-block;
  margin-right: 6px;
  width: 6px; height: 6px;
  border-radius: 50%;
  background: currentColor;
  vertical-align: 2px;
}
.live { color: var(--success); }
.compact {
  .market-index, .market-stat {
    display: flex;
    align-items: baseline;
    gap: 7px;
    padding: 8px 12px;
    font-size: 12px;
  }
  .market-index-close, .v { font-size: 12px; }
  svg { display: none; }
}
@media (max-width: 1170px) {
  .market-index svg { display: none; }
  .market-index { grid-template-columns: auto 1fr; }
}
@media (max-width: 940px) {
  .market-index, .market-stat { padding: 7px 12px; }
  .market-index-close { font-size: 14px; }
}
</style>
