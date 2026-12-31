<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { api, qs } from '../../api'
import EChart from '../../components/EChart.vue'
import { money, pctNum, trendClass } from '../../format'

type Member = {
  name: string; code: string; roles: string[]; opening_anchor?: string; boards: number; amount: number
  points: Partial<Record<string, number>>; snapshots: string[]
}
type Group = { theme: string; height: number; breadth: number; relay: number; members: Member[] }

const props = defineProps<{ marketTrading: boolean }>()
const emit = defineEmits<{ (e: 'open-stock', stock: Member): void }>()
const profile = ref('anchor_relay')
const date = ref('')
const panel = ref<any>(null)
const groups = computed<Group[]>(() => panel.value?.groups || [])
const theme = ref('')
const group = computed(() => groups.value.find(g => g.theme === theme.value))
const members = computed(() => group.value?.members || [])
const focusCode = ref('')
const focus = computed(() => members.value.find(s => s.code === focusCode.value))
const peers = computed(() => members.value.filter(s => s !== focus.value))
const opening = computed(() => peers.value.find(s => s.code === focus.value?.opening_anchor))
const high = computed(() => peers.value.find(s => s.boards >= 2))
const capacity = computed(() => [...peers.value].sort((a,b) => b.amount - a.amount).find(s => s.amount > 0))
const error = ref('')
const loading = ref(false)
let request = 0
let timer: number | undefined
function selectGroup(g: Group) {
  theme.value = g.theme
  focusCode.value = (g.members.find(s => s.roles.includes('候选')) || g.members[0])?.code || ''
  cursor.value = ''
}
async function load(keep = false) {
  const seq = ++request
  loading.value = true
  error.value = ''
  try {
    const data = await api.get('/api/plan/anchors' + qs({date: date.value || undefined, profile: profile.value}))
    if (seq !== request) return
    if (profile.value !== 'anchor_relay' && data.profile !== profile.value) throw new Error('后端尚未加载主线档案，请重启后端。')
    const changed = panel.value?.date !== data.date
    panel.value = data
    if (groups.value.length && (!keep || changed || !focus.value)) selectGroup(group.value || groups.value[0])
  } catch(e: any) {
    if (seq !== request) return
    if (!keep) panel.value = null
    error.value = e?.message === 'Not Found' ? '后端尚未加载分时锚定接口，请在同步完成后重启后端。' : e?.message || '分时加载失败'
  } finally {
    if (seq === request) loading.value = false
  }
}
onMounted(() => {
  void load()
  timer = window.setInterval(() => {
    if (!document.hidden && props.marketTrading && !date.value && !loading.value) void load(true)
  }, 60000)
})
onBeforeUnmount(() => { request++; window.clearInterval(timer) })

const minutes = Array.from({length: 242}, (_, i) => {
  const t = i < 121 ? 570 + i : 780 + i - 121
  return String(Math.floor(t / 60)).padStart(2, '0') + ':' + String(t % 60).padStart(2, '0')
})
const times = computed(() => minutes.filter(t => members.value.some(s => s.points[t] != null)))
const cursor = ref('')
const now = computed(() => cursor.value || times.value[times.value.length - 1] || '')
const index = computed(() => Math.max(0, times.value.indexOf(now.value)))
const at = (s?: Member) => s?.points[now.value]
const peerValues = (t: string) => peers.value.map(s => s.points[t]).filter(v => v != null)
function median(t: string) {
  const values = peerValues(t).sort((a,b) => a-b)
  if (values.length < 2 || values.length * 2 < peers.value.length) return null
  const middle = Math.floor(values.length / 2)
  return (values[middle] + values[Math.floor((values.length - 1) / 2)]) / 2
}
const relative = computed(() => {
  const m = median(now.value)
  const value = at(focus.value)
  return m == null || value == null ? null : value - m
})
const present = computed(() => peerValues(now.value))
const snapshots = computed(() => members.value.some(s => s.snapshots.includes(now.value)))
const series = computed(() => {
  const rows = [
    { stock: focus.value, role: '观察', color: '#70aaff' },
    { stock: high.value, role: high.value && high.value === capacity.value ? '高度 / 成交额' : '高度', color: '#f6b450' },
    { stock: capacity.value === high.value ? undefined : capacity.value, role: '成交额', color: '#45d4b2' }
  ]
  if (opening.value) {
    const match = rows.find(r => r.stock === opening.value)
    if (match) match.role += ' / 竞价锚'
    else rows.push({ stock: opening.value, role: '竞价锚', color: '#ef8298' })
  }
  const lines = rows.flatMap(({ stock, role, color }) =>
    stock ? [{ name: role + ' · ' + stock.name, color, points: stock.points }] : []
  )
  return [...lines, { name: '同题材中位', color: '#b9a0f9', points: Object.fromEntries(minutes.map(t => [t, median(t)])) }]
})
const option = computed(() => ({
  animation: false,
  grid: { left: 63, right: 29, top: 24, bottom: 35 },
  tooltip: { trigger: 'axis', renderMode: 'richText', valueFormatter: (v: number) => pctNum(v, 2) },
  xAxis: {
    type: 'category', data: minutes, boundaryGap: false, axisTick: {show: false},
    axisLine: {onZero: false, lineStyle: {color: '#334256'}},
    axisLabel: {color: '#99a8bd', interval: (i: number) => [0,60,120,181,241].includes(i),
      formatter: (v: string) => v === '11:30' ? '11:30 / 13:00' : v}
  },
  yAxis: {type: 'value', axisLabel: {formatter: '{value}%', color: '#99a8bd'}, splitLine: {lineStyle: {color: '#253144'}}},
  series: series.value.map((s,i) => ({
    type: 'line', name: s.name, data: minutes.map(t => t <= now.value ? s.points[t] ?? null : null),
    connectNulls: false, showSymbol: true, symbol: 'circle', symbolSize: 3, z: i === 0 ? 6 : 2,
    itemStyle: {color: s.color}, lineStyle: {width: i === 0 ? 2.5 : 1.5, type: i === series.value.length-1 ? 'dashed' : 'solid'},
    markLine: i === 0 ? {silent: true, symbol: 'none', label: {show: false}, lineStyle: {color: '#586579'}, data: [{yAxis:0},{xAxis:now.value}]} : undefined
  }))
}))
</script>

<template>
  <section class="anchors">
    <header>
      <div><h1>分时锚定</h1><span class="muted">固定前一交易日主线涨停股 · 按昨收对齐涨幅</span></div>
      <div class="actions">
        <el-select v-model="profile" aria-label="锚定策略" style="width:150px" @change="load()">
          <el-option label="主线锚定" value="anchor_relay" />
          <el-option label="单主线" value="mainline_only" />
          <el-option label="主线交接" value="mainline_handover" />
          <el-option label="竞价看锚" value="mainline_focus" />
          <el-option label="主线进攻" value="mainline_attack" />
        </el-select>
        <el-date-picker v-model="date" type="date" value-format="YYYY-MM-DD" :placeholder="panel?.date || '观察日'"
                        style="width:150px" @change="load()" />
        <el-button v-if="date" @click="date = ''; load()">最新</el-button>
        <el-button type="primary" :loading="loading" @click="load(true)">刷新</el-button>
      </div>
    </header>
    <div class="error-box" v-if="error">{{ error }}</div>
    <div v-if="!panel && loading" class="empty">正在读取前日主线与分时…</div>
    <template v-if="panel">
      <div class="reference">
        <span>锚定日 {{ panel.reference }}</span><b>{{ panel.cycle.phase }} · {{ panel.cycle.mode }}</b>
        <span v-if="panel.cycle.focus">{{ panel.cycle.focus.state }} · {{ panel.cycle.focus.theme || '观望' }}</span>
        <span>成交 {{ money(panel.cycle.amount) }}</span><span>市场最高 {{ panel.cycle.height }} 板</span>
        <span>昨板反馈 {{ pctNum(panel.cycle.feedback, 2) }}</span>
        <span v-if="panel.cycle.backfilled">含回填归因</span>
      </div>
      <div v-if="!group" class="empty">{{ panel.block_reason || '前日无符合条件的主线' }}</div>
      <template v-else>
        <nav>
          <button v-for="g in groups" :key="g.theme" :aria-pressed="g === group" @click="selectGroup(g)">
            <b>{{ g.theme }}</b> {{ g.breadth }} 涨停 · {{ g.relay }} 连板 · 最高 {{ g.height }} 板
          </button>
        </nav>
        <div class="layout">
          <div class="panel plot">
            <div class="plot-head">
              <div><strong>{{ focus?.name }} <span :class="trendClass(at(focus))">{{ pctNum(at(focus), 2) }}</span></strong>
                <span class="muted">{{ panel.date }} {{ now }} {{ snapshots ? '含快照' : '' }}</span>
              </div>
              <button class="btn btn-sm" v-if="focus" @click="emit('open-stock', focus)">查看个股 ↗</button>
            </div>
            <div class="legend">
              <span v-for="s in series" :key="s.name"><i :style="{background: s.color}"></i>{{ s.name }} <b>{{ pctNum(s.points[now], 2) }}</b></span>
            </div>
            <template v-if="times.length">
              <EChart :option="option" height="330px" />
              <div class="playback">
                <span>回看 {{ now }}</span>
                <input type="range" aria-label="回看分时" min="0" :max="times.length-1" :value="index"
                       @input="cursor = times[Number(($event.target as HTMLInputElement).value)]" />
                <button class="btn btn-sm" @click="cursor = ''">末点</button>
              </div>
              <div class="facts">
                <div>相对同伴中位<b :class="trendClass(relative)">{{ relative == null ? '—' : relative.toFixed(2) + ' 个百分点' }}</b></div>
                <div>同伴上涨<b>{{ present.filter(v => v > 0).length }} / {{ present.length }}</b></div>
                <div>同伴有报价<b>{{ present.length }} / {{ peers.length }}</b></div>
              </div>
            </template>
            <div v-else class="empty">该日没有同题材分时记录，可选择其他日期。下方保留前日锚定依据。</div>
            <div class="hint">比较时剔除观察股。高度锚取其余连板股中板高最高者，同高度按成交额排序。成交额锚取其余涨停股中成交额最大者。缺失报价留空。</div>
          </div>
          <div class="panel peers">
            <div class="row labels"><span>切换观察股</span><span>前日板高</span><span>前日成交</span><span>{{ now || '涨幅' }}</span></div>
            <button v-for="m in members" :key="m.code" class="row" :aria-pressed="m === focus" @click="focusCode = m.code">
              <span><b>{{ m.name }}</b><small>{{ m.code }} {{ m.roles.join(' · ') }}</small></span>
              <span>{{ m.boards }} 板</span><span>{{ money(m.amount) }}</span>
              <b :class="trendClass(at(m))">{{ pctNum(at(m), 2) }}</b>
            </button>
          </div>
        </div>
        <div class="hint">表内角色按前日全组标记。候选来自所选策略的前日收盘计划。分时联动用于观察，未参与日线回测。{{ panel.block_reason }}</div>
      </template>
    </template>
  </section>
</template>

<style scoped lang="less">
.anchors { font-size: 13px; max-width: 1840px; margin: 0 auto; }
header,.actions,.reference,nav,.plot-head,.legend,.playback,.facts { display:flex; align-items:center; gap:12px; flex-wrap:wrap; }
header,.plot-head { justify-content:space-between; }
h1 { font-size:21px; margin:0 0 5px; }
.reference,.hint,.labels { color:var(--muted); }
.reference { padding:16px 0; gap:20px; }
.reference b,.facts b { color:var(--text); }
nav { margin-bottom:14px; gap:8px; }
nav button,.row { background:transparent; cursor:pointer; padding:12px 14px; border:1px solid var(--border); }
nav button { border-radius:8px; color:var(--muted); }
nav b { margin-right:10px; font-size:15px; color:var(--text); }
button:hover { background:var(--panel-2); }
button[aria-pressed=true] { background:var(--selected); color:var(--accent); border-color:var(--primary); }
.layout { display:grid; grid-template-columns:minmax(0, 1fr) minmax(390px,32%); gap:14px; }
.panel { margin:0; min-width:0; }
.plot { padding:18px; }
.plot-head strong { font-size:19px; margin-right:14px; }
.legend { margin:18px 0 0; font-size:12px; }
.legend i { display:inline-block; width:8px; height:8px; border-radius:50%; margin-right:6px; }
.playback { padding:8px 0 15px; }
input[type=range] { flex:1; min-width:60px; accent-color:var(--accent); cursor:pointer; }
.facts { padding-top:14px; border-top:1px solid var(--border); color:var(--muted); }
.facts div { flex:1; min-width:110px; }
.facts b { display:block; margin-top:6px; font-size:16px; }
.facts .up { color:var(--up); }
.facts .down { color:var(--down); }
.hint { font-size:12px; line-height:1.7; margin-top:14px; }
.peers { max-height:615px; overflow:auto; }
.row { width:100%; display:grid; grid-template-columns:minmax(106px,1fr) 64px 82px 67px; text-align:right; align-items:center; border:none; border-bottom:1px solid var(--border); }
.row span:first-child { text-align:left; }
small { display:block; margin-top:5px; color:var(--muted); }
.labels { background:var(--panel-2); position:sticky; top:0; cursor:default; font-size:12px; }
@media(max-width:1070px) { .layout { grid-template-columns:1fr; } .peers { max-height:440px; } }
@media(max-width:520px) { .plot { padding:10px; } .row { padding:10px 6px; grid-template-columns:1fr 50px 70px 54px; font-size:12px; } }
</style>
