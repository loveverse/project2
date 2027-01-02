<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { api, qs } from '../../../api'
import { useMarketRefresh } from '../composables/useMarketRefresh'
import { formatMonthDayTime, money, num, pct, pctNum, trendClass } from '../../../format'
import { ADJUST_OPTIONS, CHART_MODE_OPTIONS } from '../constants'
import { boardLabel } from '../chart/utils'
import type { AdjustMode, ChartMode } from '../types'

const props = defineProps<{
  marketTrading: boolean
  marketTs?: string
  compareOpen: boolean
  profile?: any
  currentPosition?: any
  canSell: boolean
  chartMode: ChartMode
  adjust: AdjustMode
  showChan: boolean
  showStrokes: boolean
  showSegments: boolean
  showZhongshu: boolean
  showSignals: boolean
  barsLoading: boolean
}>()

type Quote = { available: boolean; price: number; pct_chg: number; amount: number; date: string; ts: string }
const quote = ref<Quote>()
const loading = ref(false)
const failed = ref(false)
let request = 0
async function loadQuote() {
  const code = props.profile?.code
  if (!code || document.hidden) return
  const seq = ++request
  loading.value = true
  try {
    const data = await api.get<Quote>(`/api/intraday/quote${qs({ code })}`, AbortSignal.timeout(15_000))
    if (seq !== request) return
    quote.value = data.available ? data : undefined
    failed.value = false
  } catch {
    if (seq === request) failed.value = true
  } finally {
    if (seq === request) loading.value = false
  }
}
watch(() => props.profile?.code, () => {
  request++
  quote.value = undefined
  failed.value = false
  loading.value = false
  void loadQuote()
}, { immediate: true })
useMarketRefresh(
  () => props.marketTrading, loadQuote, () => loading.value,
  () => failed.value ? '' : props.marketTs || ''
)

const price = computed(() => quote.value?.price ?? props.profile?.last_close)
const change = computed(() => quote.value ? quote.value.pct_chg : props.profile?.latest_pct_chg)
const amount = computed(() => quote.value ? quote.value.amount : props.profile?.latest_amount)
const quoteTime = computed(() => quote.value?.ts
  ? formatMonthDayTime(quote.value.ts)
  : `${quote.value?.date || props.profile?.last_bar || '-'} 收盘`)

const emit = defineEmits<{
  (e: 'update:chartMode', mode: ChartMode): void
  (e: 'update:adjust', mode: AdjustMode): void
  (e: 'toggle-chan' | 'toggle-stroke' | 'toggle-segment' | 'toggle-zhongshu' | 'toggle-signal'): void
  (e: 'buy' | 'sell', price?: number): void
  (e: 'open-intraday' | 'toggle-compare' | 'open-position'): void
}>()
</script>

<template>
  <div v-if="profile" class="terminal-bar">
    <div class="terminal-quote">
      <span class="code mono">{{ profile.code }}</span>
      <span class="name">{{ profile.name }}</span>
      <span class="badge info">{{ boardLabel(profile.board) }}</span>
      <span class="badge danger" v-if="profile.is_st">ST</span>
      <span class="badge muted" v-if="profile.is_delisted">已退市</span>
      <span class="price" :class="trendClass(change)">{{ num(price, 2) }}</span>
      <span class="chg" :class="trendClass(change)">{{ pctNum(change) }}</span>
      <span class="tiny muted terminal-quote-amount">成交额 {{ money(amount) }}</span>
      <span class="tiny muted">{{ quoteTime }}{{ failed ? ' · 刷新失败' : '' }}</span>
      <button
        v-if="currentPosition"
        class="terminal-holding"
        title="打开持仓面板"
        @click="emit('open-position')"
      >
        持仓 {{ num(currentPosition.shares) }} 股 ·
        <b :class="trendClass(currentPosition.pnl_pct)">浮盈 {{ pct(currentPosition.pnl_pct) }}</b>
      </button>
      <div class="trade-actions">
        <button class="btn btn-sm" @click="emit('open-intraday')">今日分时</button>
        <button class="btn btn-sm buy" @click="emit('buy', price)">买入</button>
        <button class="btn btn-sm sell" :disabled="!currentPosition || !canSell" @click="emit('sell', price)">卖出</button>
      </div>
    </div>
    <div class="terminal-actions">
      <div class="tabs">
        <button
          v-for="opt in CHART_MODE_OPTIONS"
          :key="opt.key"
          class="tab"
          :class="{ active: chartMode === opt.key }"
          @click="emit('update:chartMode', opt.key)"
        >
          {{ opt.label }}
        </button>
      </div>
      <select v-if="chartMode === 'daily'" class="adjust-select" aria-label="复权方式"
        :value="adjust" :disabled="barsLoading"
        @change="emit('update:adjust', ($event.target as HTMLSelectElement).value as AdjustMode)">
        <option v-for="opt in ADJUST_OPTIONS" :key="opt.key" :value="opt.key">{{ opt.label }}</option>
      </select>
      <div class="tabs adjust-tabs" v-if="chartMode === 'daily'">
        <button
          v-for="opt in ADJUST_OPTIONS"
          :key="opt.key"
          class="tab"
          :class="{ active: adjust === opt.key }"
          :disabled="barsLoading"
          @click="emit('update:adjust', opt.key)"
        >
          {{ opt.label }}
        </button>
      </div>
      <button class="tab" :class="{ active: showChan }" v-if="chartMode === 'daily'" @click="emit('toggle-chan')">缠论</button>
      <div class="chan-subtabs" v-if="showChan && chartMode === 'daily'">
        <button class="chan-subtab" :class="{ active: showStrokes }" @click="emit('toggle-stroke')">
          笔
        </button>
        <button class="chan-subtab" :class="{ active: showSegments }" @click="emit('toggle-segment')">
          段
        </button>
        <button class="chan-subtab" :class="{ active: showZhongshu }" @click="emit('toggle-zhongshu')">
          中枢
        </button>
        <button class="chan-subtab" :class="{ active: showSignals }" @click="emit('toggle-signal')">
          信号
        </button>
      </div>
      <button class="tab compare" :class="{ active: compareOpen }" @click="emit('toggle-compare')">叠加</button>
    </div>
  </div>
</template>

<style scoped lang="less">
.terminal-bar { flex: none; background: var(--panel); border-bottom: 1px solid var(--border); }
.terminal-quote, .trade-actions, .terminal-actions, .chan-subtabs { display: flex; align-items: center; gap: 8px; }
.terminal-quote {
  flex-wrap: wrap;
  padding: 12px 16px;
  .code { color: var(--muted); order: 0; }
  .name { font-size: 18px; font-weight: 700; order: -1; }
  .price { margin-left: 6px; font-size: 21px; font-weight: 700; }
  .chg { font-weight: 600; }
}
.trade-actions {
  margin-left: auto;
  .btn { min-width: 58px; }
  .buy { background: #8f2c40; border-color: #b93e55; }
  .sell { background: #10684f; border-color: #148869; }
  .btn:hover:enabled { filter: brightness(1.2); }
}
.terminal-actions {
  overflow-x: auto;
  padding: 0 16px 10px;
  white-space: nowrap;
  .adjust-select { display: none; }
  .tabs, .chan-subtabs { gap: 2px; flex-wrap: nowrap; }
  .tabs { background: var(--bg); border-radius: 6px; padding: 2px; }
  .tab, .chan-subtab {
    font-size: 12px; line-height: 24px; padding: 0 9px;
    border-radius: 4px; border: none; cursor: pointer; background: transparent; color: var(--muted);
    &:hover { color: var(--text); background: var(--panel-2); }
    &.active { color: #a6cbff; background: var(--selected); }
  }
  .chan-subtab.active { background: none; color: var(--accent); }
  .chan-subtabs { border-left: 1px solid var(--border); padding-left: 6px; }
  .compare { margin-left: auto; border: 1px solid var(--border); }
}
.terminal-holding {
  cursor: pointer; border: 0; border-radius: 5px; padding: 4px 8px;
  background: var(--selected); color: var(--accent); font-size: 12px;
}
@media (max-width: 800px) {
  .terminal-quote { padding: 8px 12px; }
  .terminal-actions {
    padding: 0 12px 8px;
    flex-wrap: wrap;
    gap: 6px;
    .adjust-tabs { display: none; }
    .adjust-select {
      display: block;
      background: var(--bg-soft);
      color: var(--text);
      border-radius: 5px;
      border: 1px solid var(--border);
      padding: 4px;
      height: 28px;
      font-size: 12px;
    }
    .tab, .chan-subtab { padding: 0 6px; }
    .tabs { flex: 1; }
    .tabs .tab, .chan-subtabs .chan-subtab { flex: 1; }
    .chan-subtabs { flex: 1; }
  }
}
@media (max-width: 610px) {
  .terminal-actions {
    display: grid;
    grid-template-columns: auto 1fr auto;
    .tabs { grid-column: 1 / 3; }
    .tab, .chan-subtab { padding: 0 4px; }
    .compare { grid-column: 3; margin-left: 0; }
  }
}
</style>
