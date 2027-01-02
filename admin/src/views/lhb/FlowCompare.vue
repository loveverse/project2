<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { api, qs } from '../../api'
import { money, pct, trendClass } from '../../format'
import { seatNet } from './flows'
import { message, type Board, type HithinkBoard, type HithinkKind, type HithinkRow, type Period } from './types'

const props = defineProps<{ board: Board; period: Period }>()
const emit = defineEmits<{ day: [day: string]; detail: [day: string, code: string] }>()
const kinds = { all: '全部榜', org: '机构榜', hot_money: '游资榜' }
const kind = ref<HithinkKind>('all')
const reports = ref<Partial<Record<HithinkKind, HithinkBoard>>>({})
const report = computed(() => reports.value[kind.value])
const pending = ref(false)
const error = ref('')
const query = ref('')
const filter = ref('all')
const sort = ref<'net' | 'org' | 'connect' | 'tagged' | 'remote'>('net')
const reverse = ref(false)
const columns = { net: '榜单净额', org: '机构专用', connect: '沪深股通', tagged: '关联席位' }
let sequence = 0

watch(() => props.board.date, () => {
  sequence++
  pending.value = false
  reports.value = {}
  error.value = ''
  filter.value = 'all'
  sort.value = 'net'
  reverse.value = false
})
watch(kind, () => {
  error.value = ''
  filter.value = 'all'
  sort.value = report.value ? 'remote' : 'net'
  reverse.value = false
})

async function fetchReport() {
  const day = props.board.date
  const type = kind.value
  const token = ++sequence
  pending.value = true
  error.value = ''
  try {
    const result = await api.get<HithinkBoard>('/api/lhb/hithink' + qs({ day, kind: type }))
    if (token !== sequence) return
    if (result.date !== day || result.kind !== type) throw new Error('返回的日期或类型不符')
    reports.value[type] = result
    sort.value = 'remote'
    reverse.value = false
  } catch (e) {
    if (token === sequence) error.value = message(e)
  } finally {
    if (token === sequence) pending.value = false
  }
}

function order(field: typeof sort.value) {
  reverse.value = field === sort.value && !reverse.value
  sort.value = field
}
const arrow = (field: typeof sort.value) => field !== sort.value ? '↕' : reverse.value ? '↑' : '↓'

function displayDiff(value: number | null) {
  return value != null && Math.abs(value) < 1 && value !== 0 ? value.toFixed(2) : money(value)
}

const rows = computed(() => {
  const local = new Map(props.board.rows.filter(r => r.period === props.period).map(r => [r.code, r]))
  const external = new Map<string, HithinkRow[]>()
  for (const row of report.value?.rows ?? []) {
    if (row.period !== props.period) continue
    const group = external.get(row.code) ?? []
    group.push(row)
    external.set(row.code, group)
  }
  const search = query.value.trim().toLowerCase()
  const codes = new Set([...local.keys(), ...external.keys()])
  return [...codes].map(code => {
    const item = local.get(code)
    const matches = external.get(code) ?? []
    const group = { net: item?.net ?? null, org: item ? seatNet(item, 'org') : null,
      connect: item ? seatNet(item, 'connect') : null, tagged: item ? seatNet(item, 'tagged') : null }
    const name = item?.name ?? matches[0].name
    const tags = [...new Set(item?.seats.flatMap(s => s.aliases))]
    // 同股多条记录逐条展示。游资名称的对应关系不确定，不能直接相减。
    const remote = matches.length === 1 ? matches[0].net : null
    const base = kind.value === 'all' ? group.net : kind.value === 'org' ? group.org : null
    // 东财的多日分类也可能包含未明确披露天数的累计榜。
    const comparable = props.period === 'daily' || /[三3]个交易日/.test(item?.reason ?? '')
    const diff = comparable && remote !== null && base !== null ? (Math.round(remote * 100) - Math.round(base * 100)) / 100 : null
    const opposed = group.org !== null && group.connect !== null && group.org * group.connect < 0
    return { code, name, tags, ...group, matches, remote, diff, opposed }
  }).filter(r => {
    if (filter.value === 'opposed' && !r.opposed) return false
    if (filter.value === 'matched' && !r.matches.length) return false
    if (filter.value === 'diff' && !r.diff) return false
    return !search || [r.name, r.code, ...r.tags, ...r.matches.map(m => m.trader)]
      .some(v => v.toLowerCase().includes(search))
  }).sort((a, b) => {
    const x = a[sort.value], y = b[sort.value]
    if (x == null || y == null) return Number(x == null) - Number(y == null)
    return (y - x) * (reverse.value ? -1 : 1)
  })
})
</script>

<template>
  <section class="surface compare">
    <div class="actions line">
      <select class="select" aria-label="对照日期" :value="board.date" @change="emit('day', ($event.target as HTMLSelectElement).value)">
        <option v-for="d in board.dates" :key="d">{{ d }}</option>
      </select>
      <input v-model="query" class="input" type="search" aria-label="搜索资金对照" placeholder="股票、标签、游资" />
      <select class="select" aria-label="资金对照筛选" v-model="filter">
        <option value="all">全部股票</option>
        <option value="opposed">机构与股通反向</option>
        <option v-if="report" value="matched">同花顺有记录</option>
        <option v-if="report && kind !== 'hot_money'" value="diff">净额有差异</option>
      </select>
      <div v-if="board.hithink_configured" class="line push">
        <select class="select" v-model="kind" aria-label="同花顺榜单" :disabled="pending">
          <option v-for="(title, key) in kinds" :key="key" :value="key">{{ title }}</option>
        </select>
        <button class="btn btn-sm btn-primary" :disabled="pending" @click="fetchReport">
          {{ pending ? '查询中…' : report ? '重新查询同花顺' : '查询同花顺' }}
        </button>
      </div>
      <details v-else class="note push setup-help">
        <summary>接入同花顺对照</summary>
        <a href="https://fuyao.aicubes.cn/admin/" target="_blank" rel="noopener noreferrer">获取密钥 ↗</a>
        在后端环境中设置 HITHINK_FINANCE_API_KEY 并重启后端。
      </details>
    </div>
    <div v-if="error" class="error-box" role="alert">{{ error }}{{ report ? '，保留上次查询结果' : '' }}</div>
    <div v-if="report" class="note source-info">
      同花顺{{ kinds[kind] }} · {{ report.date }} · {{ report.fetched_at.slice(0, 16).replace('T', ' ') }} 北京时间查询
      · 本榜期 {{ report.rows.filter(r => r.period === period).length }} 条
      <span v-if="report.skipped" class="warn"> · 未匹配代码或榜期的记录 {{ report.skipped }} 条</span>
      <span v-if="period === 'multi'"> · 仅比对明确的三日榜</span>
      <span v-if="kind === 'hot_money'"> · 按游资分别列出个股净额，名称与本地标签独立。</span>
      <span v-else> · 差额为同花顺减东财{{ kind === 'org' ? '机构专用席位' : '榜单' }}净额，统计范围可能不同。</span>
    </div>
    <div v-else-if="board.hithink_configured" class="note source-info">同花顺支持近一年交易日。每次点击查询一个日期、一种榜单，切换榜期复用已查结果。</div>
    <div class="scroller" tabindex="0" aria-label="席位净额对照表">
      <table class="tbl">
        <thead><tr>
          <th>股票 · {{ rows.length }}</th>
          <th class="num" v-for="(label, key) in columns" :key="key">
            <button class="plain" @click="order(key)">{{ label }} {{ arrow(key) }}</button>
          </th>
          <th>本地席位标签</th>
          <template v-if="report">
            <th class="num"><button class="plain" @click="order('remote')">同花顺{{ kinds[kind] }}净额 {{ arrow('remote') }}</button></th>
            <th v-if="kind !== 'hot_money'" class="num">差额</th>
            <th>{{ kind === 'org' ? '机构买 / 卖家数' : kind === 'all' ? '净买占比 · 涨跌停原因' : '人气排名' }}</th>
          </template>
        </tr></thead>
        <tbody><tr v-for="r in rows" :key="r.code">
          <td>
            <button v-if="r.net != null" class="plain name" @click="emit('detail', board.date, r.code)">{{ r.name }} ↗</button>
            <span v-else>{{ r.name }}</span>
            <small>{{ r.code }}{{ r.net == null ? ' · 仅同花顺' : '' }}</small>
          </td>
          <td v-for="(_, key) in columns" :key="key" class="num" :class="trendClass(r[key])">{{ money(r[key]) }}</td>
          <td class="warn local-tags">{{ r.tags.join(' · ') || '—' }}</td>
          <template v-if="report">
            <td class="num">
              <div v-for="(m, i) in r.matches" :key="i">
                <span v-if="m.trader" class="muted trader">{{ m.trader }}</span><b :class="trendClass(m.net)">{{ money(m.net) }}</b>
              </div>
              <span v-if="!r.matches.length" class="muted">—</span>
            </td>
            <td v-if="kind !== 'hot_money'" class="num" :class="{warn: r.diff}" :title="r.diff == null ? '' : r.diff.toFixed(2) + ' 元'">{{ displayDiff(r.diff) }}</td>
            <td class="muted"><div v-for="(m, i) in r.matches" :key="i">
              <template v-if="kind === 'org'">{{ m.org_buy ?? '—' }} / {{ m.org_sell ?? '—' }}</template>
              <template v-else-if="kind === 'all'">{{ pct(m.net_rate, 2) }} · {{ m.limit_reason || '—' }}</template>
              <template v-else>{{ m.rank ?? '—' }}</template>
            </div></td>
          </template>
        </tr></tbody>
      </table>
      <div class="empty" v-if="!rows.length">当前条件下没有记录</div>
    </div>
    <div class="panel-foot">点击股票回看席位。东财各列均为披露净额，缺失显示为横线。关联席位按披露行去重，不与其他列相加。多条同花顺记录分别展示，不合计。</div>
  </section>
</template>
