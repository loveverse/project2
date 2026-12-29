<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api } from '../../../api'
import { formatDate, formatTime, money, num, pctNum, trendClass } from '../../../format'

const emit = defineEmits<{
  (e: 'update:marketTrading', value: boolean): void
  (e: 'select-index', idx: any): void
}>()

const marketCycle = ref<any>({})
const marketIntraday = ref<any>({})
const marketCycleError = ref('')
const marketIntradayError = ref('')
const marketStatus = computed(() => String(marketIntraday.value?.market_status || ''))
const marketTrading = computed(() => marketStatus.value === '交易中' || marketStatus.value === '集合竞价')
const marketTime = computed(() =>
  formatTime(marketIntraday.value?.ts, '') || formatDate(marketCycle.value?.date, '')
)
const marketIndices = computed(() => (Array.isArray(marketCycle.value?.indices) ? marketCycle.value.indices : []))
const marketMetrics = computed(() => marketCycle.value?.metrics || {})
const intradayMarket = computed(() => marketIntraday.value?.market || {})
let marketTimer: number | undefined
let marketLoaded = false

async function loadMarket() {
  const [cycleResult, statusResult] = await Promise.allSettled([
    api.get('/api/market/cycle'),
    api.get('/api/intraday/status')
  ])
  if (cycleResult.status === 'fulfilled') {
    marketCycle.value = cycleResult.value || {}
    marketCycleError.value = ''
  } else {
    marketCycle.value = {}
    marketCycleError.value = cycleResult.reason?.message || '指数加载失败'
  }
  if (statusResult.status === 'fulfilled') {
    marketIntraday.value = statusResult.value || {}
    marketIntradayError.value = ''
  } else {
    marketIntraday.value = {}
    marketIntradayError.value = statusResult.reason?.message || '盘中状态加载失败'
  }
  marketLoaded = true
}

watch(marketTrading, (value) => emit('update:marketTrading', value), { immediate: true })

onMounted(() => {
  void loadMarket()
  // 交易时段每 20 秒刷新市场条；休市后首次加载完成即停止自动请求。
  marketTimer = window.setInterval(() => {
    if (marketTrading.value || !marketLoaded) void loadMarket()
  }, 20_000)
})

onBeforeUnmount(() => {
  if (marketTimer) window.clearInterval(marketTimer)
})
</script>

<template>
  <div class="market-strip">
    <button
      class="market-index"
      v-for="idx in marketIndices"
      :key="idx.code"
      @click="emit('select-index', idx)"
      :title="`查看${idx.name || idx.code} K线`"
    >
      <span class="market-index-name">{{ idx.name || idx.code }}</span>
      <span class="market-index-close">{{ num(idx.close, 2) }}</span>
      <span class="market-index-pct" :class="trendClass(idx.pct_chg)">{{ pctNum(idx.pct_chg) }}</span>
    </button>
    <div class="market-index market-empty" v-if="!marketIndices.length">
      <span class="market-index-name">指数</span>
      <span class="muted tiny">{{ marketCycleError ? '暂无数据' : '加载中…' }}</span>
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
    <div class="market-stat">
      <span class="k">市场状态</span>
      <span class="v" :class="marketTrading ? 'up' : 'muted'">{{ marketStatus || (marketIntradayError ? '暂无数据' : '休市') }}</span>
    </div>
    <div class="market-stat">
      <span class="k">数据时间</span>
      <span class="v">{{ marketTime || (marketCycleError && marketIntradayError ? '暂无数据' : '-') }}</span>
    </div>
  </div>
</template>

<style scoped lang="less">
.market-strip {
  flex: 0 0 auto; display: flex; align-items: stretch; gap: 6px; flex-wrap: wrap;
  padding: 6px 12px; border-bottom: 1px solid var(--border);
  background: rgba(8, 15, 28, 0.72); font-size: 11px;
}
.market-index {
  display: inline-flex; align-items: baseline; gap: 6px; padding: 3px 9px;
  border: 1px solid var(--border); border-radius: 7px;
  background: rgba(15, 23, 42, 0.6); white-space: nowrap;
  cursor: pointer; font-family: inherit; font-size: inherit; color: inherit;
  transition: border-color 0.15s ease, background 0.15s ease;
}
.market-index:hover {
  border-color: rgba(56, 189, 248, 0.45);
  background: rgba(56, 189, 248, 0.08);
}
.market-index-name { color: var(--muted); font-size: 10px; }
.market-index-close { font-weight: 700; .tabular-nums(); }
.market-index-pct { font-weight: 700; .tabular-nums(); }
.market-empty { color: var(--muted); cursor: default; }
.market-stat {
  display: inline-flex; align-items: baseline; gap: 6px; padding: 3px 8px; white-space: nowrap;
  .k { color: var(--muted); font-size: 10px; }
  .v { font-weight: 700; .tabular-nums(); }
}

@media (max-width: 900px) {
  .market-strip { padding: 5px 8px; gap: 4px; }
  .market-stat { padding: 2px 5px; }
}
</style>
