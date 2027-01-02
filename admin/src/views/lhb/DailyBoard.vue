<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { money, num, pctNum, trendClass } from '../../format'
import { channels, matches, seatNet, type Channel } from './flows'
import { same, type Board, type BoardRow, type Period, type Stock, type Subject } from './types'

const props = defineProps<{ board: Board; period: Period; code: string; stars: Subject[] }>()
const emit = defineEmits<{
  day: [date: string]; track: [target: Subject]; manage: [seat: string, create: boolean]
  'open-stock': [stock: Stock]; star: [target: Subject]
}>()
const query = ref('')
const only = ref('all')
const channel = ref<Channel>('all')
const headings = { all: '净买额', org: '机构净额', connect: '股通净额', tagged: '关联净额' }
const side = ref<'both' | 'buy' | 'sell'>('both')
const sort = ref<'amount' | 'pct_chg'>('amount')
const reverse = ref(false)
const selected = ref(props.code)
const list = ref<HTMLElement>()
const dayIndex = computed(() => props.board.dates.indexOf(props.board.date))
function withTags(row: BoardRow) {
  // 同标签多席位按分合并。一个席位可命中多个标签，榜单合计仍取披露值。
  const totals = new Map<string, number>()
  for (const seat of row.seats) {
    for (const alias of seat.aliases) {
      totals.set(alias, (totals.get(alias) ?? 0) + Math.round(seat.net * 100))
    }
  }
  const tags = [...totals].map(([alias, cents]) => ({ alias, net: cents / 100 }))
    .sort((a, b) => Math.abs(b.net) - Math.abs(a.net))
  return { ...row, tags }
}
const direction = (net: number) => net > 0 ? '净买' : net < 0 ? '净卖' : '持平'
const stock = (r: BoardRow): Subject => ({ kind: 'stock', subject: r.code, label: r.name })
function watched(r: ReturnType<typeof withTags>) {
  return props.stars.some(s => same(s, stock(r)) || (s.kind === 'alias' && r.tags.some(t => t.alias === s.subject))
    || (s.kind === 'seat' && r.seats.some(seat => seat.seat === s.subject)))
}
const all = computed(() => props.board.rows.filter(r => r.period === props.period).map(withTags))
const tagCounts = computed(() => {
  const counts = new Map<string, number>()
  for (const row of all.value) {
    for (const { alias } of row.tags) counts.set(alias, (counts.get(alias) ?? 0) + 1)
  }
  return [...counts].sort((a, b) => b[1] - a[1])
})
watch(tagCounts, counts => {
  if (only.value.startsWith('tag:') && !counts.some(([alias]) => 'tag:' + alias === only.value)) only.value = 'all'
})
const filtered = computed(() => {
  const q = query.value.trim().toLowerCase()
  return all.value.filter(r => {
    if (only.value === 'tagged' && !r.tags.length) return false
    if (only.value.startsWith('tag:') && !r.tags.some(t => 'tag:' + t.alias === only.value)) return false
    if (only.value === 'watched' && !watched(r)) return false
    return !q || [r.name, r.code, r.reason, ...r.tags.map(t => t.alias), ...r.seats.map(s => s.seat)]
      .some(text => text.toLowerCase().includes(q))
  }).flatMap(r => {
    const amount = seatNet(r, channel.value)
    return amount === null ? [] : [{ ...r, amount }]
  })
})
const stats = computed(() => {
  const buy = filtered.value.filter(r => r.amount > 0).length
  const sell = filtered.value.filter(r => r.amount < 0).length
  return { buy, sell, net: filtered.value.reduce((sum, row) => sum + Math.round(row.amount * 100), 0) / 100 }
})
const rows = computed(() => {
  const result = filtered.value.filter(r => side.value === 'both' || (side.value === 'buy' ? r.amount > 0 : r.amount < 0))
  return result.sort((a, b) => ((b[sort.value] ?? 0) - (a[sort.value] ?? 0)) * (reverse.value ? -1 : 1))
})
function chooseSide(value: typeof side.value) {
  side.value = side.value === value ? 'both' : value
  sort.value = 'amount'
  reverse.value = side.value === 'sell'
  selected.value = ''
}
watch(channel, () => chooseSide('both'))
watch([query, only, side, channel, sort, reverse], () => {
  if (list.value) list.value.scrollTop = 0
})
const active = computed(() => rows.value.find(r => r.code === selected.value) ?? rows.value[0])
const peak = computed(() => Math.max(1, ...rows.value.map(r => Math.abs(r.amount))))
const isStar = computed(() => active.value && props.stars.some(s => same(s, stock(active.value))))
function order(field: typeof sort.value) {
  reverse.value = sort.value === field && !reverse.value
  sort.value = field
}
watch(() => props.board, () => { selected.value = props.code })
watch([() => props.board, () => props.period], () => {
  const row = list.value?.querySelector<HTMLElement>('.chosen')
  if (list.value) list.value.scrollTop = row ? Math.max(0, row.offsetTop - 50) : 0
}, { flush: 'post' })
</script>

<template>
  <div class="split daily">
    <section class="surface">
      <div class="actions line">
        <div class="day-nav">
          <button aria-label="上一榜单日" :disabled="dayIndex + 1 >= board.dates.length" @click="emit('day', board.dates[dayIndex + 1])">‹</button>
          <select class="select" aria-label="榜单日" :value="board.date" @change="emit('day', ($event.target as HTMLSelectElement).value)">
            <option v-for="d in board.dates" :key="d">{{ d }}</option>
          </select>
          <button aria-label="下一榜单日" :disabled="dayIndex <= 0" @click="emit('day', board.dates[dayIndex - 1])">›</button>
        </div>
        <input class="input search" type="search" v-model="query" placeholder="股票、席位、标签" aria-label="搜索当日榜单" />
        <select class="select tag-filter" v-model="only" aria-label="筛选榜单">
          <option value="all">全部 {{ all.length }}</option><option value="tagged">有关联</option><option value="watched">我的关注</option>
          <optgroup v-if="tagCounts.length" label="席位标签 · 上榜股数">
            <option v-for="[alias, count] in tagCounts" :key="alias" :value="'tag:' + alias">{{ alias }} · {{ count }}</option>
          </optgroup>
        </select>
      </div>
      <div class="channel-bar">
        <div class="switch" aria-label="席位口径">
          <button v-for="(label, key) in channels" :key="key" :aria-pressed="channel === key"
            @click="channel = key">{{ label }}</button>
        </div>
        <div class="breadth" aria-label="当前口径净买卖分布">
          <button class="plain up" title="只看净买入，按净额从高到低" :aria-pressed="side === 'buy'" @click="chooseSide('buy')">净买 {{ stats.buy }}</button>
          <div class="distribution" aria-hidden="true">
            <span :style="{flex: stats.buy}"></span><span :style="{flex: filtered.length - stats.buy - stats.sell}"></span><span :style="{flex: stats.sell}"></span>
          </div>
          <button class="plain down" title="只看净卖出，按净额从低到高" :aria-pressed="side === 'sell'" @click="chooseSide('sell')">净卖 {{ stats.sell }}</button>
          <button class="plain" title="显示两个方向" :aria-pressed="side === 'both'" @click="chooseSide('both')">合计 <b :class="trendClass(stats.net)">{{ filtered.length ? money(stats.net) : '—' }}</b></button>
        </div>
      </div>
      <div ref="list" class="scroller">
        <table class="tbl list">
          <thead><tr>
            <th>上榜股 · {{ rows.length }}</th>
            <th class="num"><button class="plain" @click="order('pct_chg')">涨跌幅 {{ sort === 'pct_chg' ? (reverse ? '↑' : '↓') : '↕' }}</button></th>
            <th class="num"><button class="plain" @click="order('amount')">{{ headings[channel] }} {{ sort === 'amount' ? (reverse ? '↑' : '↓') : '↕' }}</button></th>
            <th>席位标签</th>
          </tr></thead>
          <tbody><tr v-for="r in rows" :key="r.code" :class="{ chosen: active?.code === r.code }" @click="selected = r.code">
            <td><button class="plain name" @click="selected = r.code">{{ r.name }}<i v-if="watched(r)"> ★</i></button><small>{{ r.code }}</small></td>
            <td class="num" :class="trendClass(r.pct_chg)">{{ pctNum(r.pct_chg, 2) }}</td>
            <td class="num net" :class="trendClass(r.amount)">{{ money(r.amount) }}<span :style="{width: Math.abs(r.amount) / peak * 90 + '%'}"></span></td>
            <td class="aliases">
              <span v-for="t in r.tags" :key="t.alias" :title="t.alias + ' · ' + direction(t.net) + ' ' + money(Math.abs(t.net))">
                <b :class="trendClass(t.net)">{{ direction(t.net) }}</b>{{ t.alias }}
              </span>
              <span v-if="!r.tags.length" class="muted">—</span>
            </td>
          </tr></tbody>
        </table>
        <div v-if="!rows.length" class="empty">{{ all.length ? '没有符合条件的上榜股' : '该日没有此类榜单' }}
          <button v-if="all.length" class="link" @click="query = ''; only = 'all'; channel = 'all'; chooseSide('both')">清空筛选</button>
        </div>
      </div>
      <div class="panel-foot">点击净买或净卖筛选股票，合计含两个方向。</div>
    </section>
    <section class="surface detail" v-if="active">
      <div class="detail-head">
        <div class="line">
          <h2>{{ active.name }}</h2><span class="muted mono">{{ active.code }}</span>
          <button class="star" :aria-pressed="isStar" aria-label="关注股票" @click="emit('star', stock(active))">{{ isStar ? '★' : '☆' }}</button>
          <b :class="trendClass(active.pct_chg)">{{ num(active.close, 2) }} &nbsp; {{ pctNum(active.pct_chg, 2) }}</b>
          <div class="line push">
            <button class="btn btn-sm" @click="emit('open-stock', { code: active.code, name: active.name })">看 K 线</button>
            <button class="btn btn-sm" @click="emit('track', stock(active))">上榜历史 ↗</button>
          </div>
        </div>
        <div class="reason">{{ active.reason }}</div>
        <div class="flow">
          <span>买入 <b class="up">{{ money(active.buy) }}</b></span>
          <span>卖出 <b class="down">{{ money(active.sell) }}</b></span>
          <span>榜单净额 <b :class="trendClass(active.net)">{{ money(active.net) }}</b></span>
        </div>
        <div class="balance"><span :style="{ width: 100 * active.buy / (active.buy + active.sell || 1) + '%' }"></span></div>
        <div class="line seat-totals">
          <template v-for="(label, key) in channels" :key="key">
            <span v-if="key !== 'all'" :class="{ emphasized: channel === key }">{{ label }}
              <b :class="trendClass(seatNet(active, key))">{{ money(seatNet(active, key)) }}</b>
            </span>
          </template>
        </div>
        <div v-if="active.tags.length" class="line tag-summary">
          <button v-for="t in active.tags" :key="t.alias" class="plain"
            @click="emit('track', { kind: 'alias', subject: t.alias, label: t.alias })">
            {{ t.alias }} <b :class="trendClass(t.net)">{{ direction(t.net) }} {{ money(Math.abs(t.net)) }}</b>
          </button>
          <span v-if="active.seats.some(s => s.aliases.length > 1)" class="warn">有席位对应多个标签，金额不可相加</span>
        </div>
      </div>
      <div class="scroll-x">
        <table class="tbl seats">
          <thead><tr><th>席位排名</th><th>营业部 / 席位标签</th><th class="num">买入</th><th class="num">卖出</th><th class="num">净买额</th></tr></thead>
          <tbody>
            <tr v-for="s in active.seats" :class="{ matched: channel !== 'all' && matches(s, channel) }" :key="s.buy_rank + '/' + s.sell_rank">
              <td class="ranks">
                <span v-if="s.buy_rank" class="up">买 {{ s.buy_rank }}</span>
                <span v-if="s.sell_rank" class="down">卖 {{ s.sell_rank }}</span>
              </td>
              <td>
                <button class="plain seat-name" @click="emit('track', {kind: 'seat', subject: s.seat, label: s.seat})">{{ s.seat }}</button>
                <div class="line seat-links">
                  <button class="tag" v-for="alias in s.aliases" :key="alias" @click="emit('track', {kind: 'alias', subject: alias, label: alias})">{{ alias }} ↗</button>
                  <button v-if="!/机构专用|股通专用|自然人|机构投资者/.test(s.seat)" class="plain subtle"
                    @click="emit('manage', s.seat, !s.aliases.length)">{{ s.aliases.length ? '关联依据' : '＋ 关联' }}</button>
                </div>
              </td>
              <td class="num">{{ money(s.buy) }}</td><td class="num">{{ money(s.sell) }}</td>
              <td class="num" :class="trendClass(s.net)">{{ money(s.net) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <div class="panel-foot">点击席位或标签追踪历史。同标签席位合并计算净额，同名匿名席位可能属于不同主体。</div>
    </section>
  </div>
</template>
