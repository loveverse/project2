<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { api, qs } from '../../api'
import { num } from '../../format'
import { useMarketRefresh } from '../stocks/composables/useMarketRefresh'
import { matches, pct, type Filter, type Monitor } from './monitor'
import ThresholdTable from './ThresholdTable.vue'

const props = defineProps<{ marketTrading: boolean; marketTs: string; initialCode?: string }>()
const emit = defineEmits<{ 'open-stock': [stock: { code: string; name: string }] }>()
const result = shallowRef<Monitor>()
const mode = ref<Monitor['mode'] | 'auto'>('auto')
const selected = computed(() => mode.value === 'auto' ? result.value?.mode : mode.value)
const next = computed(() => selected.value === 'next')
const keyword = ref(props.initialCode ?? '')
const query = ref(keyword.value.trim())
const board = ref('')
const filter = ref<Filter>('all')
const inputPct = ref<number | ''>('')
const indexPct = ref<number>()
const showHelp = ref(false)
const error = ref('')
const loading = ref(false)
const syncing = ref(false)
const syncError = ref('')
const path = computed(() => '/api/anomaly/monitor' + qs({
  mode: mode.value, index_pct: indexPct.value, q: query.value
}))

let request: AbortController | undefined
async function load() {
  request?.abort()
  const controller = new AbortController()
  request = controller
  loading.value = true
  try {
    const response = await api.get<Monitor>(path.value, controller.signal)
    if (controller.signal.aborted) return
    result.value = response
    error.value = ''
    if (!response.missing_indices?.length) syncError.value = ''
  } catch (e) {
    if (!controller.signal.aborted) error.value = e instanceof Error ? e.message : '行情加载失败'
  } finally {
    if (!controller.signal.aborted) loading.value = false
  }
}

async function syncIndices() {
  syncing.value = true
  syncError.value = ''
  try {
    await api.post('/api/anomaly/benchmarks')
    await load()
  } catch (e) {
    syncError.value = e instanceof Error ? e.message : '基准指数同步失败'
  } finally {
    syncing.value = false
  }
}

watch(path, () => {
  // 口径变化时清掉旧值，只有刷新相同口径时才保留上轮快照。
  result.value = undefined
  error.value = ''
  void load()
}, { immediate: true })
useMarketRefresh(
  () => props.marketTrading, load, () => loading.value || syncing.value,
  () => error.value || result.value?.pending_indices ? '' : props.marketTs
)
onBeforeUnmount(() => request?.abort())

function search() {
  if (query.value === keyword.value.trim()) return
  filter.value = 'all'
  board.value = ''
  query.value = keyword.value.trim()
}
watch(keyword, (_, __, cleanup) => {
  const timer = window.setTimeout(search, keyword.value ? 350 : 0)
  cleanup(() => window.clearTimeout(timer))
})

function resetIndex() {
  inputPct.value = ''
  indexPct.value = undefined
}
function switchMode(value: Monitor['mode']) {
  if (value === selected.value) return
  resetIndex()
  mode.value = value
  filter.value = 'all'
}

const boards = computed(() => [...new Set(result.value?.rows.map(s => s.board_label))].sort())
const rows = computed(() => (result.value?.rows ?? []).filter(s => !board.value || s.board_label === board.value))
const groups = computed(() => ({
  all: matches(rows.value, 'all', Boolean(query.value)),
  pending: matches(rows.value, 'pending', false),
  severe: matches(rows.value, 'severe', false),
  hit: matches(rows.value, 'hit', false)
}))
const labels = computed(() => ({
  all: query.value ? '全部匹配' : '涨停内可达',
  pending: '待触线',
  severe: '严重异动',
  hit: next.value ? '平盘可达' : '已达线'
}))
const current = computed(() => groups.value[filter.value])
const quoteDate = computed(() => next.value ? result.value?.base_date : result.value?.target_date)
</script>

<template>
  <section class="monitor" aria-label="异动监控">
    <header>
      <h1>异动监控</h1>
      <nav aria-label="测算日期">
        <button :aria-pressed="selected === 'current'" @click="switchMode('current')">当日监控</button>
        <button :aria-pressed="next" @click="switchMode('next')">次日测算</button>
      </nav>
      <div class="note stamp" v-if="result">
        <span v-if="result.source === 'intraday'">{{ result.ts || quoteDate }} 快照</span>
        <span v-else-if="quoteDate">{{ quoteDate }} 收盘</span>
        <span v-if="next"> → {{ result.target_date || '下一交易日' }}</span>
        <span> · 扫描 {{ num(result.scanned) }} 只</span>
      </div>
      <div class="push">
        <button class="link" :aria-expanded="showHelp" @click="showHelp = !showHelp">
          {{ showHelp ? '收起说明' : '测算说明' }}
        </button>
        <button class="btn btn-sm" :disabled="loading || syncing" @click="load">{{ loading ? '刷新中…' : '刷新' }}</button>
      </div>
    </header>

    <div v-if="showHelp" class="explanation note">
      <p>累计偏离值 = 个股区间复合涨幅 − 同期基准指数复合涨幅。在各规则允许的交易日范围内逐个尝试起点，取能达到阈值的最低收盘价。</p>
      <p>普通异动看 3 个交易日内的累计偏离，主板达到 20%，创业板和科创板达到 30%。</p>
      <p>严重异动包括 10 个交易日内累计偏离达到 100%、30 个交易日内达到 200%，或 10 个交易日内同向异动达到主板 4 次、创业板和科创板 3 次。</p>
      <p>触发涨幅相对测算日昨收，还需涨幅相对表中参考价。次日测算暂以最新价作为测算日昨收。除权除息调整依赖行情源提供正确的前收价。</p>
      <p>仅测算沪深 A 股上涨偏离及同向次数，未计入换手率异动，排除北交所、退市整理和新股无涨跌幅限制期。异动次数与重算起点按行情估算，以交易所公告为准。</p>
    </div>

    <div class="controls">
      <div class="filters" role="group" aria-label="异动筛选">
        <button v-for="(label, key) in labels" :key="key" :aria-pressed="filter === key" @click="filter = key">
          {{ label }} <b>{{ groups[key].length }}</b>
        </button>
      </div>
      <div class="stock-controls">
        <select class="select" aria-label="板块" v-model="board">
          <option value="">全部板块</option>
          <option v-for="item in boards" :key="item">{{ item }}</option>
          <option v-if="board && !boards.includes(board)">{{ board }}</option>
        </select>
        <input class="input" type="search" maxlength="40" aria-label="代码或简称" placeholder="代码或简称" v-model="keyword" @keydown.enter.prevent="search" />
      </div>
      <form @submit.prevent="indexPct = inputPct === '' ? undefined : inputPct">
        <label>基准涨幅
          <input class="input" type="number" v-model="inputPct" step="any" min="-10" max="10"
            :placeholder="next ? '0.00' : '按行情'" title="设置各板块基准的假设涨幅，范围为 -10% 至 +10%" /> %
        </label>
        <button class="btn btn-sm" type="submit">重算</button>
        <button class="link" type="button" v-if="indexPct != null || inputPct !== ''" @click="resetIndex">恢复默认</button>
      </form>
    </div>

    <div class="note assumptions" v-if="result">
      <b v-if="indexPct != null">假设各基准指数涨幅为 {{ pct(indexPct) }}</b>
      <span v-else>{{ next ? '假设次日各基准指数涨幅为 0%' : result.source === 'intraday' ? '假设各基准指数保持快照点位至收盘' : '按各板块基准指数收盘值测算' }}</span>
      <span>仅测算上涨异动，{{ next ? '结果' : '触线后仍' }}以收盘数据和交易所公告为准。</span>
    </div>
    <div role="alert" v-if="error" class="error-box">
      {{ result ? '刷新失败，保留上次数据。' : '读取失败。' }}{{ error }}
      <button class="link" @click="load" :disabled="loading">重试</button>
    </div>
    <div role="status" v-if="result?.warnings.length || result?.missing_indices?.length" class="warning">
      <span v-for="warning in result.warnings" :key="warning">{{ warning }}</span>
      <button v-if="result.missing_indices?.length" class="btn btn-sm" :disabled="syncing" @click="syncIndices">
        {{ syncing ? '正在同步…' : '补齐基准指数' }}
      </button>
      <span v-if="syncError" role="alert">{{ syncError }}</span>
    </div>
    <ThresholdTable v-if="current.length && result" :items="current" :next="next" :live="result.source === 'intraday'"
      @open-stock="emit('open-stock', $event)" />
    <div v-else-if="loading" class="loading">正在测算各股的异动触发价…</div>
    <div v-else-if="result" class="empty">
      <template v-if="filter !== 'all' || board">
        当前筛选下没有符合条件的股票。
        <button class="link" @click="filter = 'all'; board = ''">清除筛选</button>
      </template>
      <template v-else-if="query">
        暂无匹配股票或可用行情。
        <button class="link" @click="keyword = ''; search()">返回全市场</button>
      </template>
      <template v-else-if="!result.scanned">暂无可测算行情，请检查日线和基准指数数据。</template>
      <template v-else>当前假设下，没有股票能在涨停价内触线。输入代码或简称可查看单股门槛。</template>
    </div>
  </section>
</template>

<style scoped lang="less">
.monitor { font-size: 13px; }
header, nav, .controls, .filters, .push, .stock-controls, form, .assumptions, .warning {
  display: flex;
  align-items: center;
  gap: 10px;
}
header, .controls, .assumptions, .warning { flex-wrap: wrap; }
header { gap: 10px 18px; margin-bottom: 18px; }
h1 { font-size: 21px; margin: 0; letter-spacing: .5px; }
nav { gap: 2px; padding: 3px; background: var(--panel); border-radius: 7px; }
nav button, .filters button, .link {
  background: transparent; border: 0; cursor: pointer; color: var(--muted); padding: 6px 10px;
  &:hover { color: var(--text); }
}
nav [aria-pressed=true] { color: var(--text); background: var(--primary); border-radius: 5px; }
.link { color: var(--accent); padding: 4px; font-size: 12px; }
.push { margin-left: auto; }
.explanation { padding: 8px 16px; background: var(--bg-soft); border-left: 2px solid var(--accent); margin-bottom: 16px; }
p { margin: 4px 0; }
.controls { gap: 12px 20px; }
.filters {
  gap: 16px;
  margin-right: auto;
  button { padding: 8px 0; border-bottom: 2px solid transparent; white-space: nowrap; }
  [aria-pressed=true] { color: var(--accent); font-weight: 600; border-color: currentColor; }
  b { margin-left: 3px; }
}
form { color: var(--muted); gap: 7px; }
.input, .select { height: 32px; padding: 4px 8px; }
.input[type=search] { width: 150px; }
.input[type=number] { width: 86px; text-align: right; margin-left: 4px; }
.assumptions { gap: 3px 12px; margin: 10px 0; }
.assumptions b, .warning { color: var(--warn); }
.warning { padding: 9px 12px; background: fade(#f6b450, 8%); font-size: 12px; line-height: 1.6; margin-bottom: 12px; }
@media (max-width: 620px) {
  header { gap: 8px; margin-bottom: 8px; }
  h1 { font-size: 17px; }
  .stamp { order: 1; flex-basis: 100%; }
  nav button { padding: 5px 6px; font-size: 12px; }
  .controls { gap: 8px; }
  .stock-controls { flex: 1 0 100%; }
  .input[type=search] { flex: 1; }
  .filters { font-size: 12px; justify-content: space-between; width: 100%; gap: 4px; overflow-x: auto; }
  .filters b { margin: 0; }
  .push { gap: 3px; }
}
</style>
