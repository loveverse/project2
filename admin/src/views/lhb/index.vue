<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { api, qs } from '../../api'
import DailyBoard from './DailyBoard.vue'
import FlowCompare from './FlowCompare.vue'
import HistoryView from './HistoryView.vue'
import SeatMappings from './SeatMappings.vue'
import SyncPanel from './SyncPanel.vue'
import { message, same, type Board, type Period, type Stock, type Subject } from './types'
import './lhb.less'

const props = defineProps<{ stock?: Stock }>()
const emit = defineEmits<{ 'open-stock': [stock: Stock] }>()
const tabs = { board: '每日榜单', compare: '资金对照', history: '历史追踪', mappings: '席位关联' }
const tab = ref<keyof typeof tabs>('board')
const top = ref<HTMLElement>()
watch(tab, () => top.value?.scrollIntoView?.({ block: 'start' }), { flush: 'post' })
const board = ref<Board>()
const period = ref<Period>('daily')
const loading = ref(false)
const error = ref('')
const selectedCode = ref('')
const focus = ref<Subject>()
const mappingSeat = ref('')
const createLink = ref(false)
const showSync = ref(false)
const syncRange = ref<{start: string; end: string}>()
const starKey = 'qd.lhb.watch.v1'
const stars = ref<Subject[]>([])
const starWarning = ref('')
const seats = computed(() => [...new Set(board.value?.rows.flatMap(r => r.seats.map(s => s.seat)))].sort())
let seq = 0

async function load(day?: string, code = '') {
  const token = ++seq
  error.value = ''
  loading.value = true
  try {
    const result = await api.get<Board>('/api/lhb/board' + qs({ day }))
    if (token !== seq) return
    board.value = result
    selectedCode.value = code
  } catch (e) {
    if (token === seq) error.value = message(e) === 'Not Found'
      ? '当前后端未加载龙虎榜接口。请在正在运行的同步结束后重启后端。'
      : message(e)
  } finally {
    if (token === seq) loading.value = false
  }
}

function track(target: Subject) {
  focus.value = target
  tab.value = 'history'
}
function showDay(day: string, code: string) {
  tab.value = 'board'
  void load(day, code)
}
function manage(seat = '', create = false) {
  mappingSeat.value = seat
  createLink.value = create
  tab.value = 'mappings'
}
function toggleStar(target: Subject) {
  const index = stars.value.findIndex(s => same(s, target))
  if (index < 0) stars.value.unshift(target)
  else stars.value.splice(index, 1)
  try {
    localStorage.setItem(starKey, JSON.stringify(stars.value))
  } catch { starWarning.value = '当前浏览器未允许保存关注，仅本次有效。' }
}
function sync(start?: string, end?: string) {
  syncRange.value = start && end ? { start, end } : undefined
  showSync.value = true
}
onMounted(() => {
  try {
    const saved = JSON.parse(localStorage.getItem(starKey) || '[]')
    if (Array.isArray(saved)) stars.value = saved.filter(s => s?.subject && s?.label && s?.kind)
  } catch { /* 忽略损坏的本地关注列表 */ }
  void load()
})
</script>

<template>
  <section ref="top" class="lhb" aria-label="龙虎榜">
    <header class="lhb-top">
      <h1>龙虎榜</h1>
      <nav class="switch" aria-label="龙虎榜视图">
        <button v-for="(title, key) in tabs" :key="key" :aria-pressed="key === tab"
          @click="key === 'mappings' ? manage() : tab = key">{{ title }}</button>
      </nav>
      <div class="line push">
        <span class="muted tiny" v-if="board?.dates.length">已入库 {{ board.dates.length }} 个交易日 · 最新 {{ board.dates[0] }}</span>
        <button class="btn btn-sm" :disabled="loading" @click="load()">刷新</button>
        <button v-if="board" class="btn btn-sm btn-primary" @click="showSync ? showSync = false : sync()">
          {{ showSync ? '收起同步' : '同步历史' }}
        </button>
      </div>
    </header>
    <div v-if="error" class="error-box" role="alert">{{ error }} <button class="link" @click="load()">重试</button></div>
    <div v-if="starWarning" class="note">{{ starWarning }}</div>
    <template v-if="board">
      <SyncPanel :open="showSync" :initial="board.sync" :closed="board.closed" :calendar-start="board.calendar_start" :range="syncRange"
        @finished="load()" @open="showSync = true" />
      <div class="lhb-filters" v-if="tab !== 'mappings'">
        <div class="switch" aria-label="统计口径">
          <button :aria-pressed="period === 'daily'" @click="period = 'daily'">单日榜</button>
          <button :aria-pressed="period === 'multi'" @click="period = 'multi'">多日榜</button>
        </div>
        <template v-if="tab === 'board'">
          <button v-if="stock?.code" class="link" @click="track({ kind: 'stock', subject: stock.code, label: stock.name })">
            查看{{ stock.name }}上榜历史 ↗
          </button>
          <span v-if="board.dates[0] && board.closed > board.dates[0]" class="tiny warn">
            {{ board.closed }} 尚未入库 <button class="link" @click="sync(board.closed, board.closed)">同步该日</button>
          </span>
        </template>
        <span class="note push">
          <template v-if="period === 'multi'">多日榜按披露日归档，统计窗口可能重叠。 </template>
          游资、量化等标签仅供参考，无法确认实际交易者或策略。
        </span>
      </div>
      <div v-if="!board.dates.length && (tab === 'board' || tab === 'compare')" class="surface starter">
        <h2>还没有龙虎榜记录</h2>
        <p>同步最近 30 天的买卖席位，查看席位标签和上榜后的股价表现。</p>
        <button class="btn btn-primary" @click="sync()">选择同步区间</button>
      </div>
      <DailyBoard v-else-if="tab === 'board'" :board="board" :period="period" :code="selectedCode" :stars="stars"
        :class="{ dimmed: loading }" @day="load" @track="track" @manage="manage" @star="toggleStar"
        @open-stock="emit('open-stock', $event)" />
      <FlowCompare v-else-if="tab === 'compare'" :board="board" :period="period" :class="{ dimmed: loading }"
        @day="load" @detail="showDay" />
      <HistoryView v-else-if="tab === 'history'" :board="board" :period="period" :focus="focus" :stars="stars"
        @star="toggleStar" @day="showDay" @manage="manage" @sync="sync" @focused="focus = $event" @open-stock="emit('open-stock', $event)" />
      <SeatMappings v-else :mappings="board.mappings" :seats="seats" :seat="mappingSeat" :create="createLink"
        @updated="load(board.date, selectedCode)" @track="track" />
      <footer class="note">
        <a href="https://data.eastmoney.com/stock/tradedetail.html" target="_blank" rel="noopener noreferrer">东方财富龙虎榜 ↗</a>
        · 沪深京 A 股买卖席位榜 · 同股同榜期多原因计一次 · 仅统计已披露金额，单侧未披露按 0 计 · 关注保存在本机浏览器
      </footer>
    </template>
    <div v-else-if="loading" class="loading">正在读取龙虎榜…</div>
  </section>
</template>
