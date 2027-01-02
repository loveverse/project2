<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api, qs } from '@/api'
import { money, trendClass } from '@/format'
import RevenuePanel from './RevenuePanel.vue'
import {
  businessLabel, change, groupBoardsByCategory, ladder, message, sealTimeLabel, sortBoardLeaders,
  type Board, type BoardSort, type Job, type Leader, type Ranking, type Scope
} from './types'

const emit = defineEmits<{ 'open-stock': [stock: Pick<Leader, 'code' | 'name'>] }>()
const result = ref<Ranking>()
const job = ref<Job>({ status: 'idle' })
const loading = ref(false)
const error = ref('')
const syncError = ref('')
const submitting = ref(false)
const kind = ref<'all' | Board['kind']>('all')
const search = ref('')
const matchedOnly = defineModel<boolean>('matchedOnly', { default: false })
const boardCode = ref('')
const selectedCode = ref('')
const boardSort = ref<BoardSort>('ladder')
const activeCategory = ref('all')
const collapsed = ref<Record<string, boolean>>({})
const list = ref<HTMLElement>()
const details = ref<HTMLElement>()
const boards = computed(() => result.value?.boards ?? [])
const concepts = computed(() => boards.value.filter(b => b.kind === 'concept').length)
const tabs = computed(() => [
  { key: 'all', label: '全部', count: boards.value.length },
  { key: 'industry', label: '行业', count: boards.value.length - concepts.value },
  { key: 'concept', label: '概念', count: concepts.value }
] as const)
const keyword = computed(() => search.value.trim().toLowerCase())
function stockMatches(s: Leader) {
  return s.name.toLowerCase().includes(keyword.value) || s.code.includes(keyword.value)
}
const filtered = computed(() => boards.value.filter(b =>
  (kind.value === 'all' || b.kind === kind.value) &&
  (!matchedOnly.value || b.leaders[0].business?.status === 'matched') &&
  (!keyword.value || b.theme_name.toLowerCase().includes(keyword.value) ||
    b.theme_code.toLowerCase().includes(keyword.value) || b.leaders.some(stockMatches))
))
const running = computed(() => job.value.status === 'running')
const mode = computed(() => result.value?.mode ?? 'ladder')
const allGroups = computed(() => groupBoardsByCategory(filtered.value, mode.value))
const visibleGroups = computed(() => {
  if (activeCategory.value === 'all') return allGroups.value
  const hit = allGroups.value.find(g => g.key === activeCategory.value)
  return hit ? [hit] : allGroups.value
})
const hasRealCategories = computed(() =>
  allGroups.value.length > 1 || (allGroups.value.length === 1 && allGroups.value[0].key !== '其他')
)
const allCollapsed = computed(() =>
  allGroups.value.length > 0 && allGroups.value.every(g => collapsed.value[g.key])
)
const displayedBoards = computed(() => visibleGroups.value.flatMap(g => g.boards))
const board = computed(() => displayedBoards.value.find(b => b.theme_code === boardCode.value) ?? displayedBoards.value[0])
const sortedLeaders = computed(() => board.value ? sortBoardLeaders(board.value.leaders, boardSort.value) : [])
const stock = computed(() => sortedLeaders.value.find(s => s.code === selectedCode.value) ??
  sortedLeaders.value.find(stockMatches) ?? sortedLeaders.value[0])
const sortOptions = computed<{ key: BoardSort; label: string }[]>(() => [
  ...(mode.value === 'change' ? [{ key: 'change' as const, label: '涨幅优先' }] : []),
  { key: 'ladder', label: '连板倒序' },
  { key: 'seal_asc', label: '涨停最早' },
  { key: 'seal_desc', label: '涨停最晚' }
])
const coverage = computed(() => boards.value.filter(b => b.leaders[0].business?.status === 'matched').length)
let timer: number | undefined
let disposed = false

watch(kind, () => { activeCategory.value = 'all' })
watch([kind, keyword, matchedOnly, activeCategory], () => {
  boardCode.value = selectedCode.value = ''
  if (list.value) list.value.scrollTop = 0
})
watch(mode, next => {
  boardSort.value = next === 'change' ? 'change' : 'ladder'
})
watch(board, () => { if (details.value) details.value.scrollTop = 0 })

function selectCategory(key: string) {
  activeCategory.value = key
  if (key !== 'all') collapsed.value[key] = false
}

function toggleGroup(key: string) {
  collapsed.value[key] = !collapsed.value[key]
}

function toggleAllGroups() {
  const next = !allCollapsed.value
  const state: Record<string, boolean> = {}
  allGroups.value.forEach(g => { state[g.key] = next })
  collapsed.value = state
}

function toggleSealSort() {
  boardSort.value = boardSort.value === 'seal_asc' ? 'seal_desc' : 'seal_asc'
}

function isReseal(item: Leader) {
  return Boolean(item.last_seal_time && item.last_seal_time !== item.first_seal_time)
}

function choose(b: Board) {
  boardCode.value = b.theme_code
  selectedCode.value = ''
  if (window.matchMedia?.('(max-width: 950px)').matches) details.value?.scrollIntoView({ block: 'start' })
}

async function load(next = mode.value) {
  if (loading.value) return
  loading.value = true
  error.value = ''
  try {
    const data = await api.get<Ranking>('/api/leaders' + qs({ mode: next }))
    if (disposed) return
    if (next !== mode.value) selectedCode.value = ''
    result.value = data
    setJob(data.sync)
  } catch (e) {
    error.value = e instanceof Error && 'status' in e && e.status === 404
      ? '当前后端没有提供「找龙头」接口。请检查前端连接的后端版本，更新并重启后重试。'
      : message(e)
  } finally {
    loading.value = false
  }
}

function setJob(status: Job) {
  if (disposed) return
  window.clearTimeout(timer)
  job.value = status
  if (running.value) timer = window.setTimeout(() => void syncAction('poll'), 2400)
}

async function syncAction(action: Scope | 'poll' | 'stop') {
  if (submitting.value) return
  submitting.value = true
  syncError.value = ''
  try {
    const path = '/api/leaders/sync'
    const data = action === 'poll' ? await api.get<Job>(path)
      : action === 'stop' ? await api.del<Job>(path)
      : await api.post<Job>(path + qs({ scope: action, mode: mode.value }))
    setJob(data)
    if (!disposed && data.status !== 'running') await load()
  } catch (e) {
    syncError.value = message(e)
  } finally {
    submitting.value = false
  }
}

onMounted(() => void load())
onBeforeUnmount(() => {
  disposed = true
  window.clearTimeout(timer)
})
</script>

<template>
  <div class="leaders">
    <header class="heading">
      <h1>板块龙头</h1>
      <span v-if="result?.date" class="as-of">{{ result.date }} 收盘</span>
      <div class="modes" role="group" aria-label="排名方式">
        <button :aria-pressed="mode === 'ladder'" :disabled="loading" @click="load('ladder')">连板优先</button>
        <button :aria-pressed="mode === 'change'" :disabled="loading" @click="load('change')">涨幅优先</button>
      </div>
      <div class="actions">
        <button class="btn btn-sm" :disabled="loading || submitting" @click="load()">刷新</button>
        <button class="btn btn-sm" :disabled="running || submitting || loading" @click="syncAction('concepts')">同步概念</button>
        <button class="btn btn-primary btn-sm" :disabled="!boards.length || running || submitting || loading"
                title="依次获取各板块前三名的主营构成和合并利润表" @click="syncAction('reports')">更新前三名财报</button>
      </div>
    </header>
    <div v-if="error" role="alert" class="notice warn">榜单加载失败，{{ error }} <button class="btn btn-sm" @click="load()">重试</button></div>
    <div v-if="syncError" role="alert" class="notice warn">{{ syncError }} <button class="btn btn-sm" @click="syncAction('poll')">检查进度</button></div>
    <div v-else-if="job.status !== 'idle'" class="notice" role="status">
      {{ job.scope === 'reports' ? '前三名财报' : '概念成分' }}
      <span v-if="job.status === 'failed'" class="warn">更新失败 · {{ job.error }}</span>
      <template v-else>
        {{ running ? '正在更新' : job.status === 'cancelled' ? '已停止' : '更新完成' }}
        <span v-if="job.total">{{ job.done }} / {{ job.total }}</span>
        <span v-if="job.failed" class="warn">{{ job.failed }} 项失败</span>
        <span v-if="job.empty">{{ job.empty }} 家暂无分项</span>
        <button v-if="running && job.scope === 'reports'" class="btn btn-sm" :disabled="job.stopping || submitting" @click="syncAction('stop')">{{ job.stopping ? '停止中' : '停止' }}</button>
      </template>
    </div>
    <template v-if="result">
      <div class="how">
        {{ mode === 'ladder' ? '按行业领域大类归类，大类与板块均按最高连板倒序（同板按首次涨停时间从早到晚、封单额、成交额）。板块内可一键按涨停时间重排。' : '按行业领域大类归类，大类与板块按当日涨幅排序；板块内也可切换连板倒序或涨停时间排序。' }}
        沪深 A 股，剔除 ST、停牌及上市不足 {{ result.min_list_days }} 个交易日的个股。
        <span v-if="result.date && result.date < result.closed" class="warn">日线尚未更新到 {{ result.closed }}。</span>
      </div>
      <div v-if="boards.length && !concepts" class="notice warn">暂无概念成分。点击「同步概念」加载全市场成分和入选理由。</div>
      <div v-if="boards.length" class="split">
        <section class="directory" aria-label="龙头列表">
          <div class="filters">
            <div class="kinds">
              <button v-for="t in tabs" :key="t.key" :aria-pressed="kind === t.key" @click="kind = t.key">{{ t.label }} <small>{{ t.count }}</small></button>
            </div>
            <input class="input" type="search" v-model="search" aria-label="搜索板块或前三名" placeholder="板块、股票或代码" />
            <label><input v-model="matchedOnly" type="checkbox" /> 榜首有占比</label>
          </div>
          <div v-if="allGroups.length > 1" class="categories" aria-label="行业大类筛选">
            <div class="cat-pills">
              <button type="button" class="cat-pill" :aria-pressed="activeCategory === 'all'" @click="selectCategory('all')">
                全部分类 <small>{{ filtered.length }}</small>
              </button>
              <button v-for="g in allGroups" :key="g.key" type="button" class="cat-pill"
                      :class="{ style: g.isStyle }" :aria-pressed="activeCategory === g.key" @click="selectCategory(g.key)">
                {{ g.label }} <small>{{ g.boards.length }}</small>
                <em v-if="mode === 'ladder' && g.maxBoards > 1" class="hot">{{ g.maxBoards }}板</em>
              </button>
            </div>
            <button v-if="activeCategory === 'all'" type="button" class="cat-toggle" @click="toggleAllGroups">
              {{ allCollapsed ? '全部展开' : '全部折叠' }}
            </button>
          </div>
          <div ref="list" class="listing">
            <div class="grid-row list-header">
              <span>行业 / 概念</span><span>榜首</span><span>涨幅</span><span class="streak">连板</span>
              <span class="sample">涨停 / 样本</span><span>分项占营收</span>
            </div>
            <template v-for="group in visibleGroups" :key="group.key">
              <button v-if="hasRealCategories" type="button" class="group-header" :class="{ 'is-style': group.isStyle }"
                      :aria-expanded="!collapsed[group.key]" @click="toggleGroup(group.key)">
                <span class="chevron">{{ collapsed[group.key] ? '▸' : '▾' }}</span>
                <strong>{{ group.label }}</strong>
                <span v-if="group.maxBoards > 0" class="group-badge" :class="{ hot: group.maxBoards > 1 }">{{ ladder(group.maxBoards) }}</span>
                <small>{{ group.boards.length }} 板块 · {{ group.totalZt }} 涨停</small>
              </button>
              <template v-if="!hasRealCategories || !collapsed[group.key]">
                <button v-for="b in group.boards" :key="b.theme_code" class="grid-row pick"
                        :aria-pressed="b.theme_code === board?.theme_code" @click="choose(b)">
                  <span class="theme">
                    <strong>{{ b.theme_name }}</strong>
                    <small>{{ b.kind === 'concept' ? '概念 · ' + b.theme_code : '行业' }}</small>
                  </span>
                  <span><strong>{{ b.leaders[0].name }}</strong><small>{{ b.leaders[0].code }}</small></span>
                  <span :class="trendClass(b.leaders[0].pct_chg)">{{ change(b.leaders[0].pct_chg) }}</span>
                  <span class="streak" :class="{ hot: b.leaders[0].boards > 1 }">
                    {{ ladder(b.leaders[0].boards) }}
                    <small v-if="b.leaders[0].first_seal_time">{{ b.leaders[0].first_seal_time }}</small>
                  </span>
                  <span class="sample">{{ b.zt_count }} <em>/ {{ b.member_count }}</em></span>
                  <span class="share" :class="{ verified: b.leaders[0].business?.status === 'matched' }">
                    {{ businessLabel(b.leaders[0].business) }}
                    <small v-if="b.leaders[0].business?.stale">旧缓存</small>
                    <small v-else-if="b.leaders[0].business?.status === 'matched'">{{ b.leaders[0].business?.report_date }}</small>
                  </span>
                </button>
              </template>
            </template>
            <div v-if="!displayedBoards.length" class="empty">没有符合条件的板块。
              <button class="btn btn-sm" @click="search = ''; kind = 'all'; activeCategory = 'all'; matchedOnly = false">清除筛选</button>
            </div>
          </div>
          <footer>显示 {{ displayedBoards.length }} 个板块 · 全榜 {{ coverage }} 个榜首匹配到同名或同义分项。未匹配不代表收入为零。</footer>
        </section>
        <section v-if="board && stock" class="detail" ref="details" aria-label="板块详情">
          <div class="board-heading">
            <h2>{{ board.theme_name }}</h2>
            <span>{{ board.as_of ? '成分截至 ' + board.as_of : board.kind === 'industry' ? '行业' : '概念' }}</span>
            <button class="btn btn-sm" @click="emit('open-stock', {code: stock.code, name: stock.name})">查看 {{ stock.name }} 行情 ↗</button>
          </div>
          <div class="board-controls">
            <span class="board-meta">涨停 {{ board.zt_count }} / {{ board.member_count }} · 展示 {{ sortedLeaders.length }} 只</span>
            <div class="board-sorts" role="group" aria-label="板块内排序">
              <button v-for="opt in sortOptions" :key="opt.key" type="button"
                      :aria-pressed="boardSort === opt.key" @click="boardSort = opt.key">{{ opt.label }}</button>
            </div>
          </div>
          <div class="candidates">
            <div class="rank labels">
              <span>排名</span><span>个股</span><span>涨幅</span>
              <button type="button" class="sort-head" :aria-pressed="boardSort === 'ladder'" @click="boardSort = 'ladder'">
                连板<span v-if="boardSort === 'ladder'">↓</span>
              </button>
              <button type="button" class="sort-head" :aria-pressed="boardSort === 'seal_asc' || boardSort === 'seal_desc'" @click="toggleSealSort">
                涨停时间<span v-if="boardSort === 'seal_asc'">↑</span><span v-else-if="boardSort === 'seal_desc'">↓</span>
              </button>
              <span class="amount">成交额</span><span>分项占营收</span>
            </div>
            <button class="rank candidate" v-for="(s, i) in sortedLeaders" :key="s.code"
                    :aria-pressed="stock.code === s.code" @click="selectedCode = s.code">
              <b>{{ i + 1 }}</b><span><strong>{{ s.name }}</strong><small>{{ s.code }}</small></span>
              <span :class="trendClass(s.pct_chg)">{{ change(s.pct_chg) }}</span>
              <span :class="{ hot: s.boards > 1 }">{{ ladder(s.boards) }}</span>
              <span class="seal-time">
                {{ sealTimeLabel(s.first_seal_time) }}
                <small v-if="isReseal(s)" class="reseal" title="最后涨停时间（曾开板回封）">末 {{ s.last_seal_time }}</small>
              </span>
              <span class="amount">{{ money(s.amount) }}</span>
              <span class="share" :class="{ verified: s.business?.status === 'matched' }">{{ businessLabel(s.business) }}</span>
            </button>
          </div>
          <p v-if="board.leaders[0].pct_chg <= 0" class="seal warn">本板块没有收涨个股，榜首仅为相对领先。</p>
          <p class="seal" v-if="stock.boards">
            首封 {{ sealTimeLabel(stock.first_seal_time) }}
            <template v-if="stock.last_seal_time">
              · 末封 {{ stock.last_seal_time }}<span v-if="isReseal(stock)" class="reseal">（开板回封）</span>
            </template>
            · 封单额 {{ stock.seal_amount == null ? '暂无数据' : money(stock.seal_amount) + '元' }}
          </p>
          <RevenuePanel :board="board" :stock="stock" @summary="stock.business = $event" />
        </section>
      </div>
      <div v-else class="empty">暂无可排名的行情。请在工作台「数据状态」中补齐股票列表与已收盘日线。</div>
    </template>
    <div v-else-if="loading" class="empty">正在计算各板块前三名…</div>
  </div>
</template>

<style scoped lang="less" src="./leaders.less"></style>
