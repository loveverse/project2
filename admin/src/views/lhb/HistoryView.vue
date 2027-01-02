<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { api, qs } from '../../api'
import EChart from '../../components/EChart.vue'
import { daysAgoIso, money, pctNum, trendClass } from '../../format'
import { horizons, message, same, type Board, type History, type Kind, type Period, type Ranking, type Stock, type Subject } from './types'

const props = defineProps<{ board: Board; period: Period; focus?: Subject; stars: Subject[] }>()
const emit = defineEmits<{
  star: [target: Subject]; day: [day: string, code: string]; sync: [start: string, end: string]
  manage: [filter: string]; 'open-stock': [stock: Stock]; focused: [target: Subject]
}>()
const kinds = { alias: '标签', seat: '营业部', stock: '股票' }
const kind = ref<Kind>(props.focus?.kind ?? 'alias')
const selected = ref(props.focus)
const end = ref(props.board.date)
const start = ref(daysAgoIso(end.value, 29))
const query = ref('')
const direction = ref('all')
const order = ref<'appearances' | 'net' | 'last_day'>('appearances')
const onlyStars = ref(false)
const ranking = ref<Ranking>()
const history = ref<History>()
const error = ref('')
const historyError = ref('')
const limit = ref(60)
const eventLimit = ref(80)
const filters = computed(() => ({ start: start.value, end: end.value, period: props.period, kind: kind.value }))
const pinned = computed(() => props.stars.filter(s => s.kind === kind.value))
const isStar = (subject: string) => pinned.value.some(s => s.subject === subject)
const entries = computed(() => {
  const list = [...ranking.value?.rows ?? []]
  const names = new Set(list.map(r => r.subject))
  // 在静默期仍可查看已关注对象和已配置的标签。
  const extra = [...pinned.value]
  if (kind.value === 'alias') {
    for (const m of props.board.mappings) {
      if (m.enabled) extra.push({ kind: 'alias', label: m.alias, subject: m.alias })
    }
  }
  for (const item of extra) {
    if (names.has(item.subject)) continue
    names.add(item.subject)
    list.push({ subject: item.subject, label: item.label, appearances: 0, net: 0, last_day: '' })
  }
  const text = query.value.trim().toLowerCase()
  return list.filter(r => (!onlyStars.value || isStar(r.subject))
    && (r.label + r.subject).toLowerCase().includes(text))
    .sort((a, b) => Number(isStar(b.subject)) - Number(isStar(a.subject))
      || Number(Boolean(b.appearances)) - Number(Boolean(a.appearances))
      || (order.value === 'last_day' ? b.last_day.localeCompare(a.last_day) : b[order.value] - a[order.value]))
})

function choose(target: Subject) {
  if (selected.value && same(selected.value, target)) return
  selected.value = target
  emit('focused', target)
}
function switchKind(value: Kind) {
  if (value === kind.value) return
  kind.value = value
  selected.value = undefined
  query.value = ''
  onlyStars.value = false
}
watch([query, onlyStars, order], () => { limit.value = 60 })
watch([filters, () => props.board], async ([params], _, onCleanup) => {
  let stale = false
  onCleanup(() => { stale = true })
  ranking.value = undefined
  error.value = ''
  limit.value = 60
  if (!params.start || !params.end || params.start > params.end || params.end > props.board.closed) {
    error.value = '请选择有效的已收盘日期区间'
    return
  }
  try {
    const data = await api.get<Ranking>('/api/lhb/ranking' + qs(params))
    if (stale) return
    ranking.value = data
    const first = entries.value[0]
    if (!selected.value && first) choose({ kind: params.kind, subject: first.subject, label: first.label })
  } catch (e) {
    if (!stale) error.value = message(e)
  }
}, { immediate: true })
watch([ranking, selected, direction], async ([rank, target, filter], _, onCleanup) => {
  let stale = false
  onCleanup(() => { stale = true })
  history.value = undefined
  historyError.value = ''
  eventLimit.value = 80
  if (!rank || !target) return
  try {
    const result = await api.get<History>('/api/lhb/history' + qs({
      ...filters.value, subject: target.subject, direction: filter
    }))
    if (!stale) history.value = result
  } catch (e) {
    if (!stale) historyError.value = message(e)
  }
}, { immediate: true })

const summary = computed(() => history.value?.summary)
const chart = computed(() => {
  const days = new Map<string, number>()
  for (const row of history.value?.rows ?? []) days.set(row.date, (days.get(row.date) || 0) + row.net)
  const dates = [...days.keys()].sort()
  return {
    animation: false, grid: { top: 10, bottom: 20, left: 70, right: 22 },
    tooltip: { trigger: 'axis', valueFormatter: money },
    xAxis: { type: 'category', data: dates, axisTick: { show: false },
      axisLabel: { color: '#99a8bd', formatter: (d: string) => d.slice(5), hideOverlap: true } },
    yAxis: { type: 'value', splitNumber: 3, splitLine: { lineStyle: {color: '#283241'} },
      axisLabel: { color: '#99a8bd', formatter: money } },
    series: [{ name: '上榜净买额', type: 'bar', barMaxWidth: 28,
      data: dates.map(day => ({value: days.get(day), itemStyle: {color: (days.get(day) ?? 0) >= 0 ? '#ff6878' : '#33cf9e'}})) }]
  }
})
</script>

<template>
  <div class="line history-range">
    <input type="date" class="input" v-model="start" :max="end" aria-label="追踪开始日期" /> 至
    <input type="date" class="input" v-model="end" :min="start" :max="board.closed" aria-label="追踪结束日期" />
    <button v-for="n in [30, 90, 365]" :key="n" class="btn btn-sm" @click="start = daysAgoIso(end, n - 1)">近 {{ n }} 天</button>
    <template v-if="ranking">
      <span class="tiny muted push" :title="ranking.missing.join('、')">已入库 {{ ranking.covered }} / {{ ranking.expected }} 个交易日</span>
      <button class="link" v-if="ranking.missing.length" @click="emit('sync', start, end)">回补缺失日期</button>
    </template>
  </div>
  <p class="warn" v-if="!board.calendar_start">缺少交易日历，无法计算上榜后涨跌幅，覆盖率暂按工作日估计。</p>
  <p class="warn" v-else-if="start < board.calendar_start">交易日历从 {{ board.calendar_start }} 开始，覆盖率不含更早日期。</p>
  <div v-if="error" class="error-box" role="alert">{{ error }}</div>
  <div v-else class="split history">
    <section class="surface">
      <div class="actions line">
        <div class="switch">
          <button v-for="(title, key) in kinds" :key="key" :aria-pressed="kind === key" @click="switchKind(key)">{{ title }}</button>
        </div>
        <label class="push tiny muted"><input type="checkbox" v-model="onlyStars" /> 仅关注</label>
        <input class="input search" type="search" :placeholder="'搜索' + kinds[kind]" aria-label="搜索追踪对象" v-model="query" />
        <select class="select" aria-label="排序" v-model="order">
          <option value="appearances">上榜次数</option><option value="net">净买额</option><option value="last_day">最近上榜</option>
        </select>
      </div>
      <div v-if="!ranking" class="loading">正在统计上榜记录…</div>
      <div v-else-if="!entries.length" class="empty">{{ onlyStars ? '暂无匹配的关注对象' : '区间内没有匹配记录' }}</div>
      <div v-else class="scroller">
        <table class="tbl list">
          <thead><tr><th>{{ kinds[kind] }} · {{ entries.length }}</th><th class="num">次数</th><th class="num">净买额</th></tr></thead>
          <tbody><tr v-for="r in entries.slice(0, limit)" :key="r.subject" :class="{ chosen: r.subject === selected?.subject }"
            @click="choose({ kind, label: r.label, subject: r.subject })">
            <td>
              <button class="plain" @click="choose({ kind, label: r.label, subject: r.subject })"><i v-if="isStar(r.subject)">★ </i>{{ r.label }}</button>
              <small v-if="r.last_day">{{ kind === 'stock' ? r.subject + ' · ' : '' }}{{ r.last_day }}</small>
            </td>
            <td class="num">{{ r.appearances }}</td><td class="num" :class="trendClass(r.net)">{{ r.appearances ? money(r.net) : '—' }}</td>
          </tr></tbody>
        </table>
        <button v-if="entries.length > limit" class="link more" @click="limit += 100">显示更多</button>
      </div>
    </section>
    <section class="surface detail" v-if="selected">
      <div class="detail-head">
        <div class="line">
          <h2>{{ selected.label }}</h2><span v-if="kind === 'stock'" class="mono muted">{{ selected.subject }}</span>
          <button class="star" :aria-pressed="isStar(selected.subject)" aria-label="关注追踪对象" @click="emit('star', selected)">
            {{ isStar(selected.subject) ? '★' : '☆' }}
          </button>
          <button v-if="kind !== 'stock'" class="link" @click="emit('manage', selected.subject)">查看关联</button>
          <select v-model="direction" aria-label="净买卖方向" class="select push">
            <option value="all">全部方向</option><option value="buy">仅净买入</option><option value="sell">仅净卖出</option>
          </select>
        </div>
        <div v-if="summary?.appearances" class="flow">
          <span>上榜 <b>{{ summary.appearances }}</b> 次 · {{ summary.days }} 日 · {{ summary.stocks }} 股</span>
          <span>买入 <b>{{ money(summary.buy) }}</b></span>
          <span>卖出 <b>{{ money(summary.sell) }}</b></span>
          <span>净买额 <b :class="trendClass(summary.net)">{{ money(summary.net) }}</b></span>
        </div>
      </div>
      <div v-if="historyError" class="error-box">{{ historyError }}</div>
      <div v-else-if="!history || !summary" class="loading">正在匹配交易日和复权价格…</div>
      <div v-else-if="!history.rows.length" class="empty">当前区间与筛选条件下没有上榜记录</div>
      <template v-else>
        <div class="metrics">
          <div>
            <div class="note">按上榜日汇总净买额</div>
            <EChart :option="chart" height="138px" />
          </div>
          <table class="tbl">
            <thead><tr><th>上榜后</th><th class="num">均涨幅</th><th class="num">上涨率</th><th class="num">样本</th></tr></thead>
            <tbody><tr v-for="key in horizons" :key="key">
              <td>T+{{ key.slice(-1) }}</td>
              <td class="num" :class="trendClass(summary[key].mean)">{{ pctNum(summary[key].mean, 2) }}</td>
              <td class="num">{{ pctNum(summary[key].positive_pct) }}</td><td class="num">{{ summary[key].count }}</td>
            </tr></tbody>
          </table>
        </div>
        <div class="panel-foot note">
          从上榜日收盘起算复权涨跌幅，观察至 {{ history.as_of }}。缺行情、缺复权因子、停牌或未到期时留空。均涨幅不代表可交易收益。
          <span v-if="kind === 'alias'">按当前标签与有效期回溯，可能包含当时未知的关联。同股同日合并，跨标签不可相加。</span>
          <span v-if="kind === 'seat'">同名席位合并，匿名席位可能包含不同主体。</span>
        </div>
        <div class="scroller events">
          <table class="tbl">
            <thead><tr><th>上榜日</th><th>股票</th><th class="num">买入</th><th class="num">卖出</th><th class="num">净买额</th>
              <th v-for="key in horizons" :key="key" class="num">T+{{ key.slice(-1) }}</th></tr></thead>
            <tbody><tr v-for="r in history.rows.slice(0, eventLimit)" :key="r.date + r.code">
              <td><button class="link" title="回看当日席位" @click="emit('day', r.date, r.code)">{{ r.date }}</button></td>
              <td><button class="plain" title="查看 K 线" @click="emit('open-stock', { code: r.code, name: r.name })">{{ r.name }}</button><small>{{ r.code }}</small></td>
              <td class="num">{{ money(r.buy) }}</td><td class="num">{{ money(r.sell) }}</td>
              <td class="num" :class="trendClass(r.net)">{{ money(r.net) }}</td>
              <td v-for="key in horizons" :key="key" class="num" :class="trendClass(r[key])">{{ pctNum(r[key], 2) }}</td>
            </tr></tbody>
          </table>
          <button class="link more" v-if="history.rows.length > eventLimit" @click="eventLimit += 100">显示更多</button>
        </div>
      </template>
    </section>
  </div>
</template>
