<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import WorkbenchIcon from './WorkbenchIcon.vue'
import { api, qs } from '../../../api'
import { money, pctNum, signed, trendClass } from '../../../format'

const props = withDefaults(
  defineProps<{
    open?: boolean
    dataDate?: string
    selectedCode?: string
  }>(),
  {
    open: false,
    dataDate: '',
    selectedCode: ''
  }
)

const emit = defineEmits<{
  (e: 'update:open', value: boolean): void
  (e: 'update:data-date', value: string): void
  (e: 'update:groups', value: any[]): void
  (e: 'select-stock', stock: any): void
  (e: 'open-theme', group: any): void
}>()

const snapshot = ref<any>({ date: '', style: {}, theme_tree: { nodes: [] } })
const cores = ref<Record<string, any>>({})
const loadingTheme = ref('')
const loading = ref(true)
const refreshing = ref(false)
const error = ref('')
const refreshError = ref('')
const expanded = ref<Record<string, boolean>>({})
const dateInput = ref('')
let loadSeq = 0
let firstLoad = true
let refreshTimer: number | undefined

const nodes = computed(() => snapshot.value?.theme_tree?.nodes || [])
const style = computed(() => snapshot.value?.style || {})

const styleName = computed(() => style.value.style || '混沌')
const confidenceLabel = computed(() => {
  const labels: Record<string, string> = { high: '高', medium: '中', mid: '中', low: '低' }
  return labels[style.value.confidence] || style.value.confidence || '-'
})
const styleClass = computed(() => {
  if (styleName.value === '科技主升') return 'wb-style-tech'
  if (styleName.value === '微盘抱团') return 'wb-style-micro'
  return 'wb-style-chaos'
})
const amountText = computed(() => {
  const value = Number(style.value.amount || 0)
  return value ? `${(value / 1e12).toFixed(2)} 万亿` : '-'
})
const timeText = computed(() => {
  const time = String(snapshot.value?.data_time || '')
  if (time) return `${time} 盘中`
  return String(snapshot.value?.date || props.dataDate || '-')
})

function pctText(value: any) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return '-'
  return `${(Number(value) * 100).toFixed(1)}%`
}

function stateLabel(state?: string) {
  if (state === '首板潮') return '启动预警'
  return state || '普通'
}

function stateClass(state?: string) {
  if (state === '大主线') return 'danger'
  if (state === '小主线') return 'warn'
  if (state === '首板潮') return 'info'
  if (state === '分歧') return 'warn'
  if (state === '退潮') return 'success'
  return 'muted'
}

function stageClass(stage?: number) {
  if (!stage) return 'muted'
  return stage >= 2 ? 'warn' : 'info'
}

function cycleText(group: any) {
  const days = Number(group.cycle_days || 0)
  if (!days) return ''
  return `周期 ${days}${group.cycle_capped ? '+' : ''}天`
}

function cycleLeaderName(group: any) {
  return group?.cycle_launch_leader?.name || group?.cycle_leader?.name || ''
}

interface LeaderTag {
  label: string
  name: string
  cls: string
  extra?: string
}

function leaderTags(group: any): LeaderTag[] {
  const tags: LeaderTag[] = []
  const seen = new Set<string>()
  const cycle = cycleLeaderName(group)
  if (cycle) {
    tags.push({ label: '周期龙', name: cycle, cls: 'danger' })
    seen.add(cycle)
  }
  const stage = group?.stage_leader?.name || ''
  if (stage && !seen.has(stage)) {
    tags.push({ label: '阶段龙', name: stage, cls: 'warn' })
    seen.add(stage)
  }
  const gainLeader = group?.cycle_gain_leader || {}
  const gain = gainLeader.name || ''
  if (gain && !seen.has(gain)) {
    const gainNow = Number(gainLeader.gain_now)
    const extra = Number.isFinite(gainNow) && gainNow > 0 ? `+${(gainNow * 100).toFixed(0)}%` : ''
    tags.push({ label: '涨幅龙', name: gain, cls: 'info', extra })
  }
  return tags
}

function openTheme(group: any) {
  emit('open-theme', group)
}

function roleClass(role?: string) {
  if (role === '周期龙') return 'danger'
  if (role === '阶段龙') return 'warn'
  if (role === '涨幅龙') return 'info'
  if (role === '总龙') return 'danger'
  if (role === '板块龙' || role === '先锋' || role === '补涨龙') return 'warn'
  if (role === '二波' || role === '先于' || role === '卡位') return 'info'
  if (role === '中军' || role === '补涨') return 'success'
  return 'muted'
}

function stockTags(stock: any): string[] {
  const tags = Array.isArray(stock?.tags) ? stock.tags.filter((tag: any) => !!tag) : []
  if (tags.length) return Array.from(new Set(tags))
  return stock?.role ? [stock.role] : []
}

function groupStocks(group: any) {
  return cores.value[group.theme]?.stocks || []
}

async function ensureCore(theme: string, force = false) {
  if (!theme) return
  if (!force && cores.value[theme] !== undefined) return
  loadingTheme.value = theme
  try {
    const data = await api.get(
      `/api/workbench/core${qs({ date: dateInput.value || snapshot.value.date, theme })}`
    )
    cores.value = { ...cores.value, [theme]: data }
  } catch (err: any) {
    refreshError.value = err?.message || '核心个股加载失败'
  } finally {
    if (loadingTheme.value === theme) loadingTheme.value = ''
  }
}

function applySnapshot(data: any) {
  snapshot.value = data
  emit('update:groups', (data.theme_tree?.nodes || []).map((node: any) => ({
    theme_name: node.theme,
    tier: node.state,
    score: node.zt_count,
    zt_count: node.zt_count,
    max_board: node.max_board,
    stocks: []
  })))
}

function stopAutoRefresh() {
  if (refreshTimer !== undefined) {
    window.clearInterval(refreshTimer)
    refreshTimer = undefined
  }
}

function isTradingNow() {
  const status = String(snapshot.value?.trading_status || '')
  return status === '交易中' || status === '集合竞价'
}

function syncAutoRefresh() {
  if (!isTradingNow()) {
    stopAutoRefresh()
    return
  }
  if (refreshTimer === undefined) {
    refreshTimer = window.setInterval(() => { void silentRefresh() }, 60000)
  }
}

async function silentRefresh() {
  if (loading.value || refreshing.value) return
  refreshing.value = true
  try {
    const data = await api.get(`/api/workbench/groups${qs({ date: dateInput.value })}`)
    applySnapshot(data)
    const list: any[] = data.theme_tree?.nodes || []
    const selected = String(data.selected_theme || '')
    if (selected && data.core) {
      cores.value = { ...cores.value, [selected]: data.core }
    }
    const themes = new Set(list.map((node: any) => String(node.theme)))
    // 首组 core 已随分组接口返回，其余展开分组强制重取
    const opened = Object.keys(expanded.value).filter(
      (theme) => expanded.value[theme] && themes.has(theme) && theme !== selected
    )
    await Promise.all(opened.map((theme) => ensureCore(theme, true)))
    refreshError.value = ''
  } catch {
    // 静默刷新失败保留旧数据，仅做轻量提示
    refreshError.value = '盘中刷新失败，显示上次数据'
  } finally {
    refreshing.value = false
  }
  syncAutoRefresh()
}

async function load() {
  const seq = ++loadSeq
  loading.value = true
  error.value = ''
  refreshError.value = ''
  try {
    const data = await api.get(`/api/workbench/groups${qs({ date: dateInput.value })}`)
    if (seq !== loadSeq) return
    applySnapshot(data)
    if (data.date) {
      dateInput.value = String(data.date)
      emit('update:data-date', String(data.date))
    }
    if (data.selected_theme && data.core) {
      cores.value = { ...cores.value, [data.selected_theme]: data.core }
    }
    const list: any[] = data.theme_tree?.nodes || []
    if (firstLoad && list.length) {
      expanded.value = { ...expanded.value, [list[0].theme]: true }
    }
    firstLoad = false
    const themes = new Set(list.map((node: any) => String(node.theme)))
    const opened = Object.keys(expanded.value).filter(
      (theme) => expanded.value[theme] && themes.has(theme)
    )
    await Promise.all(opened.map((theme) => ensureCore(theme)))
    syncAutoRefresh()
  } catch (err: any) {
    if (seq !== loadSeq) return
    error.value = err?.message || '主线分组加载失败'
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

function onDateChange(event: Event) {
  const value = (event.target as HTMLInputElement).value
  if (!value) {
    dateInput.value = String(snapshot.value.date || '')
    return
  }
  if (value === String(snapshot.value.date || '')) return
  dateInput.value = value
  cores.value = {}
  stopAutoRefresh()
  void load()
}

function toggle(group: any) {
  const next = !expanded.value[group.theme]
  expanded.value = { ...expanded.value, [group.theme]: next }
  if (next) void ensureCore(group.theme)
}

function selectStock(stock: any) {
  if (!stock?.code) return
  emit('select-stock', { code: stock.code, name: stock.name })
  if (window.matchMedia('(max-width: 1199px)').matches) emit('update:open', false)
}

watch(() => props.dataDate, (value, prev) => {
  if (!value || value === prev) return
  // 自己 emit 回写的值，避免重复请求
  if (value === dateInput.value) return
  dateInput.value = value
  cores.value = {}
  void load()
})

onMounted(() => { void load() })

onBeforeUnmount(() => { stopAutoRefresh() })
</script>

<template>
  <div class="wb-backdrop" v-if="open" @click="emit('update:open', false)"></div>
  <aside class="wb-sidebar" v-if="open">
    <div class="wb-side-head">
      <div class="wb-side-head-main">
        <div class="wb-title"><WorkbenchIcon name="groups" />主线分组</div>
        <span v-if="snapshot.data_time" class="wb-side-time tiny muted">{{ timeText }}</span>
      </div>
      <div class="wb-side-head-tools">
        <input
          class="wb-date-input"
          type="date"
          aria-label="选择日期"
          v-model="dateInput"
          @change="onDateChange"
        />
        <button class="btn btn-sm wb-side-close" title="收起主线分组" @click="emit('update:open', false)"><WorkbenchIcon name="fold" /></button>
      </div>
    </div>

    <div v-if="style.available" class="wb-style">
      <div class="wb-style-top">
        <span class="wb-style-name" :class="styleClass">{{ styleName }}</span>
        <span class="wb-style-confidence">置信度{{ confidenceLabel }}</span>
        <span class="wb-style-amount">{{ amountText }} / 2 万亿</span>
      </div>
      <div class="wb-style-metrics">
        <span>小票占比<b>{{ pctText(style.small_cap_ratio) }}</b></span>
        <span>双创 5 日<b :class="trendClass(style.growth_excess)">{{ pctNum(style.growth_excess) }}</b></span>
        <span>双创单日<b :class="trendClass(style.growth_excess_1d)">{{ pctNum(style.growth_excess_1d) }}</b></span>
      </div>
      <div class="wb-style-playbook">{{ style.playbook || '等待量能或题材信号' }}</div>
      <div class="wb-style-note" v-if="style.data_note">{{ style.data_note }}</div>
    </div>
    <div v-else-if="!loading && !error" class="wb-style">
      <div class="wb-style-playbook">暂无市场风格数据</div>
      <div class="wb-style-note">{{ snapshot.date ? style.data_note : '首次同步进度可在「数据状态」中查看' }}</div>
    </div>

    <div class="wb-side-filter">
      <span class="tiny muted">{{ nodes.length }} 个分组 · 按运行周期排序</span>
      <span class="tiny muted" v-if="loading || refreshing">刷新中…</span>
      <span class="tiny wb-refresh-error" v-else-if="refreshError">{{ refreshError }}</span>
    </div>

    <div class="wb-side-body">
      <div class="wb-loading" v-if="loading && !nodes.length">主线分组加载中…</div>
      <div class="wb-empty" v-else-if="!nodes.length && !error">今日无题材数据</div>
      <div class="wb-error" v-if="error">{{ error }}</div>

      <section class="wb-group" v-for="group in nodes" :key="group.theme">
        <div class="wb-group-head" @click="toggle(group)">
          <div class="wb-group-title">
            <button class="wb-group-caret" :aria-expanded="!!expanded[group.theme]" :aria-label="group.theme" @click.stop="toggle(group)">
              <WorkbenchIcon name="fold" />
            </button>
            <span class="wb-group-name">{{ group.theme }}</span>
            <span class="wb-group-count" v-if="group.zt_count">{{ group.zt_count }}只</span>
            <span class="wb-group-count" v-else-if="Number(group.cycle_days || 0)">周期中</span>
            <button class="wb-board-btn" :disabled="!group.has_index" @click.stop="openTheme(group)">
              <WorkbenchIcon name="chart" />板块 K
            </button>
          </div>
          <div class="wb-group-metrics">
            <span class="badge" :class="stateClass(group.state)">{{ stateLabel(group.state) }}</span>
            <span class="wb-group-cycle" v-if="cycleText(group)">{{ cycleText(group) }}</span>
            <span class="badge" :class="stageClass(group.cycle_stage)" v-if="group.stage_label">{{ group.stage_label }}</span>
            <template v-if="group.zt_count">
              <span>涨停 {{ group.zt_count }}</span>
              <span>最高 {{ group.max_board }}板</span>
              <span>首板 {{ group.first_board_count }}</span>
            </template>
            <span class="wb-group-today" v-else-if="Number(group.cycle_days || 0)">今日分歧 · 周期未结束</span>
            <template v-for="item in leaderTags(group)" :key="item.label">
              <span class="wb-leader-tag" :class="`wb-leader-${item.cls}`">
                <span class="wb-leader-label">{{ item.label }}</span>
                <span class="wb-leader-name">{{ item.name }}<em v-if="item.extra">{{ item.extra }}</em></span>
              </span>
            </template>
          </div>
        </div>

        <div class="wb-group-stocks" v-if="expanded[group.theme]">
          <div class="wb-loading" v-if="loadingTheme === group.theme">核心个股加载中…</div>
          <button
            v-for="stock in groupStocks(group)"
            :key="stock.code"
            class="wb-stock"
            :class="{ 'wb-stock-active': selectedCode === stock.code, 'wb-stock-stale': stock.is_zt === false }"
            @click="selectStock(stock)"
          >
            <div class="wb-stock-head">
              <span class="wb-stock-name">{{ stock.name }}</span>
              <span class="wb-stock-boards" v-if="stock.is_zt && stock.boards">{{ stock.boards }}板</span>
              <span
                class="wb-stock-cycle"
                v-if="Number(stock.cycle_max_boards || 0) > Number(stock.boards || 0)"
              >
                周期{{ stock.cycle_max_boards }}板
              </span>
              <span class="badge" :class="roleClass(tag)" v-for="tag in stockTags(stock)" :key="tag">{{ tag }}</span>
            </div>
            <div class="wb-stock-meta">
              <span class="wb-stock-code">{{ stock.code }}</span>
              <span class="badge info wb-stock-live" v-if="stock.live">盘中</span>
              <span class="badge muted wb-stock-none" v-if="stock.data_note">今日无行情</span>
              <template v-if="!stock.data_note">
                <span>成交 {{ money(stock.amount) }}</span>
              </template>
              <span v-if="stock.phase">{{ stock.phase }}</span>
              <span class="badge danger" v-if="stock.trade_forbidden">禁买</span>
              <span class="badge warn" v-else-if="stock.reg_state && stock.reg_state !== '正常'">{{ stock.reg_state }}</span>
            </div>
            <span v-if="!stock.data_note" class="wb-change" :class="trendClass(stock.pct_chg)">{{ signed(stock.pct_chg) }}%</span>
          </button>
          <div class="wb-empty wb-group-empty" v-if="!loadingTheme && !groupStocks(group).length">暂无核心个股</div>
        </div>
      </section>
    </div>
  </aside>
</template>

<style scoped lang="less">
.wb-backdrop { display: none; }

.wb-sidebar {
  flex: 0 0 clamp(310px, 24vw, 370px);
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  border: 1px solid var(--border);
  border-radius: var(--radius);
  background: var(--panel);
  font-size: 12px;
}
.wb-side-head, .wb-title, .wb-side-head-tools, .wb-style-top, .wb-side-filter, .wb-group-title, .wb-board-btn {
  display: flex;
  align-items: center;
  gap: 6px;
}
.wb-side-head {
  padding: 12px 14px;
  justify-content: space-between;
  border-bottom: 1px solid var(--border);
}
.wb-title { font-size: 15px; font-weight: 600; }
.wb-title svg { color: var(--accent); }
.wb-side-time { font-size: 11px; }
.wb-side-close { padding: 5px; }
.wb-date-input {
  width: 125px;
  padding: 4px 6px;
  height: 28px;
  border: 1px solid var(--border);
  border-radius: 6px;
  background: var(--bg-soft);
  color: var(--text);
  font: inherit;
}
.wb-date-input::-webkit-calendar-picker-indicator { cursor: pointer; opacity: .75; }
.wb-style {
  flex: none;
  padding: 14px;
  max-height: 36%;
  overflow-y: auto;
  border-bottom: 1px solid var(--border);
}
.wb-style-name { font-size: 16px; font-weight: 700; }
.wb-style-tech { color: var(--accent); }
.wb-style-micro { color: var(--warn); }
.wb-style-chaos { color: #bcadff; }
.wb-style-confidence { font-size: 11px; padding: 2px 5px; border-radius: 4px; background: var(--panel-2); }
.wb-style-amount { margin-left: auto; color: var(--muted); }
.wb-style-metrics {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 10px;
  margin: 12px 0;
  color: var(--muted);
  b { display: block; margin-top: 3px; font-size: 15px; font-weight: 600; }
  b:not(.up, .down) { color: var(--text); }
}
.wb-style-playbook { line-height: 1.65; color: #c6d1e0; }
.wb-style-note { margin-top: 4px; color: var(--muted); font-size: 11px; }
.wb-side-filter {
  justify-content: space-between;
  padding: 9px 14px;
  background: var(--bg-soft);
  border-bottom: 1px solid var(--border);
}
.wb-refresh-error { .ellipsis(); color: var(--up); }
.wb-side-body { min-height: 0; overflow-y: auto; flex: 1; }
.wb-loading, .wb-empty, .wb-error { padding: 16px; text-align: center; color: var(--muted); }
.wb-error { color: var(--up); }
.wb-group-head {
  padding: 10px 14px;
  background: var(--panel-2);
  cursor: pointer;
  border-bottom: 1px solid var(--border);
  &:hover { background: #243247; }
}
.wb-group-caret {
  display: flex; padding: 0; cursor: pointer; border: 0; background: transparent;
  color: var(--muted);
  svg { transform: rotate(180deg); }
  &[aria-expanded=true] svg { transform: rotate(-90deg); }
}
.wb-group-name { min-width: 0; font-size: 14px; font-weight: 600; overflow-wrap: anywhere; }
.wb-group-count { color: var(--muted); white-space: nowrap; }
.wb-board-btn {
  margin-left: auto; cursor: pointer; padding: 2px; color: var(--accent);
  background: transparent; border: 0; white-space: nowrap;
  &:disabled { opacity: .5; cursor: not-allowed; }
}
.wb-group-metrics {
  display: flex;
  align-items: center;
  gap: 6px 10px;
  flex-wrap: wrap;
  margin-top: 6px;
  color: var(--muted);
}
.wb-group-metrics .badge { padding: 0 5px; font-size: 11px; }
.wb-group-cycle { color: var(--accent); }
.wb-group-today { color: var(--warn); }
.wb-leader-tag {
  display: inline-flex;
  align-items: baseline;
  gap: 3px;
  max-width: 100%;
  padding: 1px 5px;
  border: 1px solid transparent;
  border-radius: 4px;
  font-size: 10px;
  font-weight: 600;
  line-height: 1.5;
  overflow: hidden;
  white-space: nowrap;
}
.wb-leader-label { flex: none; opacity: 0.78; font-weight: 500; }
.wb-leader-name { min-width: 0; overflow: hidden; text-overflow: ellipsis; }
.wb-leader-name em { margin-left: 2px; font-style: normal; opacity: 0.85; }
.wb-leader-danger { color: #fecaca; background: rgba(239, 68, 68, 0.12); border-color: rgba(239, 68, 68, 0.38); }
.wb-leader-warn { color: #fde68a; background: rgba(245, 158, 11, 0.12); border-color: rgba(245, 158, 11, 0.36); }
.wb-leader-info { color: #bae6fd; background: rgba(56, 189, 248, 0.12); border-color: rgba(56, 189, 248, 0.36); }
.wb-stock {
  width: 100%;
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 5px 6px;
  padding: 10px 14px;
  border: 0;
  border-bottom: 1px solid var(--border);
  background: transparent;
  text-align: left;
  cursor: pointer;
  &:hover { background: var(--panel-2); }
  &.wb-stock-active { background: var(--selected); box-shadow: inset 3px 0 var(--accent); }
  .badge { padding: 1px 5px; font-size: 11px; border: 0; }
}
.wb-stock-head, .wb-stock-meta { display: flex; align-items: center; flex-wrap: wrap; gap: 4px 8px; }
.wb-stock-name { font-size: 14px; font-weight: 600; }
.wb-stock-boards { color: var(--up); }
.wb-stock-cycle, .wb-stock-meta, .wb-stock-stale .wb-stock-name { color: var(--muted); }
.wb-stock-code { letter-spacing: .4px; }
.wb-change { grid-area: 1 / 2 / 3; align-self: center; font-weight: 600; font-size: 15px; }
@media (max-width: 1199px) {
  .wb-backdrop {
    display: block;
    position: fixed;
    inset: 0;
    z-index: 120;
    background: rgba(2, 8, 23, 0.62);
  }
  .wb-sidebar {
    position: fixed;
    left: 0;
    top: 0;
    bottom: 0;
    width: min(340px, 94vw); border-radius: 0;
    height: 100dvh;
    z-index: 121;
    box-shadow: 18px 0 48px rgba(2, 8, 23, 0.62);
  }
}
</style>
