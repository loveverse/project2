<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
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
const loading = ref(false)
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
        <div class="panel-title">主线分组</div>
        <span class="wb-side-time tiny muted">{{ timeText }}</span>
      </div>
      <div class="wb-side-head-tools">
        <input
          class="wb-date-input"
          type="date"
          aria-label="选择日期"
          v-model="dateInput"
          @change="onDateChange"
        />
        <button class="btn btn-sm wb-side-close" title="收起主线分组" @click="emit('update:open', false)">‹</button>
      </div>
    </div>

    <div class="wb-style">
      <div class="wb-style-top">
        <span class="wb-style-name" :class="styleClass">{{ styleName }}</span>
        <span class="wb-style-confidence">{{ style.confidence || 'low' }}</span>
        <span class="wb-style-amount">{{ amountText }} / 2 万亿</span>
      </div>
      <div class="wb-style-metrics">
        <span>小票 {{ pctText(style.small_cap_ratio) }}</span>
        <span>双创 5 日 {{ pctNum(style.growth_excess) }}</span>
        <span>双创单日 {{ pctNum(style.growth_excess_1d) }}</span>
      </div>
      <div class="wb-style-playbook">{{ style.playbook || '等待量能或题材信号' }}</div>
      <div class="wb-style-note" v-if="style.data_note">{{ style.data_note }}</div>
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
            <span class="wb-group-kind">题材</span>
            <span class="wb-group-name">{{ group.theme }}</span>
            <span class="wb-group-count" v-if="group.zt_count">{{ group.zt_count }}只</span>
            <span class="wb-group-count" v-else-if="Number(group.cycle_days || 0)">周期中</span>
            <button class="wb-board-btn" :disabled="!group.has_index" @click.stop="openTheme(group)">
              板块K
            </button>
            <span class="wb-group-caret">{{ expanded[group.theme] ? '▾' : '▸' }}</span>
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
              <span class="wb-stock-code">{{ stock.code }}</span>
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
              <span class="badge info wb-stock-live" v-if="stock.live">盘中</span>
              <span class="badge muted wb-stock-none" v-if="stock.data_note">今日无行情</span>
              <template v-if="!stock.data_note">
                <span :class="trendClass(stock.pct_chg)">{{ signed(stock.pct_chg) }}%</span>
                <span>成交 {{ money(stock.amount) }}</span>
              </template>
              <span v-if="stock.phase">{{ stock.phase }}</span>
              <span class="badge danger" v-if="stock.trade_forbidden">禁买</span>
              <span class="badge warn" v-else-if="stock.reg_state && stock.reg_state !== '正常'">{{ stock.reg_state }}</span>
            </div>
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
  flex: 0 0 300px;
  width: 300px;
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
  position: relative;
  z-index: 20;
  border-right: 1px solid var(--border);
  background: linear-gradient(180deg, rgba(15, 23, 42, 0.97), rgba(10, 17, 32, 0.97));
}
.wb-side-head {
  flex: none;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  min-width: 0;
  padding: 8px 12px;
  border-bottom: 1px solid var(--border);
}
.wb-side-head-main { min-width: 0; display: flex; flex-direction: column; gap: 1px; }
.wb-side-time {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 10px;
  font-variant-numeric: tabular-nums;
}
.wb-side-head-tools { flex: 0 1 auto; min-width: 0; display: flex; align-items: center; gap: 6px; }
.wb-side-close { flex: none; padding: 2px 9px; font-size: 14px; line-height: 1.2; }
.wb-date-input {
  width: 110px;
  min-width: 0;
  height: 24px;
  padding: 0 5px;
  border: 1px solid rgba(148, 163, 184, 0.28);
  border-radius: 6px;
  background: rgba(8, 15, 28, 0.9);
  color: var(--text);
  font-family: inherit;
  font-size: 11px;
  line-height: 22px;
  color-scheme: dark;
  box-sizing: border-box;
}
.wb-date-input:focus { outline: none; border-color: rgba(56, 189, 248, 0.6); }
.wb-date-input::-webkit-calendar-picker-indicator { cursor: pointer; opacity: 0.7; }

.wb-style {
  flex: none;
  padding: 9px 12px;
  border-bottom: 1px solid var(--border);
  background: rgba(8, 15, 28, 0.55);
}
.wb-style-top { display: flex; align-items: baseline; gap: 7px; }
.wb-style-name { font-size: 18px; font-weight: 900; letter-spacing: 0.5px; }
.wb-style-tech { color: #38bdf8; }
.wb-style-micro { color: #f59e0b; }
.wb-style-chaos { color: #a855f7; }
.wb-style-confidence { color: var(--muted); font-size: 10px; }
.wb-style-amount { margin-left: auto; color: var(--muted); font-size: 10px; }
.wb-style-metrics { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 5px; color: var(--muted); font-size: 10px; }
.wb-style-playbook { margin-top: 5px; color: var(--text); font-size: 11px; line-height: 1.5; }
.wb-style-note { margin-top: 4px; color: var(--muted); font-size: 10px; }

.wb-side-filter {
  flex: none;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 5px 12px;
  border-bottom: 1px solid var(--border);
  font-size: 10px;
}
.wb-refresh-error {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: #fca5a5;
  text-align: right;
}
.wb-side-body {
  flex: 1 1 0;
  min-height: 0;
  overflow-y: auto;
  overflow-x: hidden;
  padding: 4px 8px 20px;
}
.wb-loading, .wb-empty {
  color: var(--muted);
  font-size: 11px;
  padding: 16px 10px;
  text-align: center;
}
.wb-error {
  margin: 8px 4px;
  padding: 8px;
  border: 1px solid rgba(239, 68, 68, 0.4);
  border-radius: 8px;
  color: #fecaca;
  font-size: 11px;
}

.wb-group {
  margin: 6px 2px 10px;
  border: 1px solid rgba(56, 189, 248, 0.16);
  border-radius: 10px;
  background: rgba(56, 189, 248, 0.035);
  overflow: hidden;
}
.wb-group-head {
  width: 100%;
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding: 8px 10px 8px 9px;
  border-left: 3px solid rgba(56, 189, 248, 0.65);
  background: linear-gradient(90deg, rgba(56, 189, 248, 0.14), rgba(56, 189, 248, 0.02));
  color: var(--text);
  cursor: pointer;
  box-sizing: border-box;
}
.wb-group-head:hover { background: linear-gradient(90deg, rgba(56, 189, 248, 0.22), rgba(56, 189, 248, 0.05)); }
.wb-group-title { display: flex; align-items: center; gap: 6px; min-width: 0; }
.wb-group-kind {
  flex: none;
  padding: 1px 5px;
  border-radius: 4px;
  font-size: 9px;
  font-weight: 700;
  color: #bae6fd;
  background: rgba(56, 189, 248, 0.2);
  border: 1px solid rgba(56, 189, 248, 0.45);
}
.wb-group-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 13px;
  font-weight: 800;
  color: #e0f2fe;
}
.wb-group-count { flex: none; color: var(--muted); font-size: 10px; }
.wb-group-caret { flex: none; color: var(--muted); font-size: 10px; }
.wb-board-btn {
  flex: none;
  height: 19px;
  padding: 0 6px;
  border: 1px solid rgba(56, 189, 248, 0.35);
  border-radius: 5px;
  background: rgba(8, 15, 28, 0.75);
  color: #bae6fd;
  font-family: inherit;
  font-size: 9px;
  line-height: 17px;
  cursor: pointer;
}
.wb-board-btn:hover:not(:disabled) { border-color: rgba(56, 189, 248, 0.7); background: rgba(56, 189, 248, 0.16); }
.wb-board-btn:disabled { opacity: 0.4; cursor: not-allowed; }
.wb-group-metrics {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  color: var(--muted);
  font-size: 10px;
  font-variant-numeric: tabular-nums;
}
.wb-group-metrics .badge { padding: 1px 6px; font-size: 10px; }
.wb-group-cycle { color: #7dd3fc; font-weight: 600; }
.wb-group-today { color: #fbbf24; }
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
.wb-group-stocks { padding: 5px 6px 7px 14px; }
.wb-group-empty { padding: 6px 4px; text-align: left; }

.wb-stock {
  width: 100%;
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 6px 8px 7px;
  margin-top: 4px;
  border: 1px solid rgba(148, 163, 184, 0.10);
  border-radius: 7px;
  background: rgba(10, 17, 32, 0.55);
  color: var(--text);
  text-align: left;
  cursor: pointer;
  font-family: inherit;
  box-sizing: border-box;
  min-width: 0;
  overflow: hidden;
}
.wb-stock:hover { background: rgba(56, 189, 248, 0.1); border-color: rgba(56, 189, 248, 0.32); }
.wb-stock-active { background: rgba(56, 189, 248, 0.14); border-color: rgba(56, 189, 248, 0.45); box-shadow: inset 2px 0 0 var(--accent); }
.wb-stock-stale { opacity: 0.68; border-style: dashed; }
.wb-stock-stale:hover { opacity: 1; }
.wb-stock-head { display: flex; align-items: center; flex-wrap: wrap; gap: 3px 6px; min-width: 0; }
.wb-stock-code {
  flex: none;
  padding: 0 4px;
  border-radius: 4px;
  color: var(--muted);
  background: rgba(148, 163, 184, 0.12);
  font-size: 9px;
  line-height: 1.6;
}
.wb-stock-name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 12px; font-weight: 600; }
.wb-stock-boards { flex: none; color: #fca5a5; font-size: 10px; font-weight: 700; }
.wb-stock-cycle { flex: none; color: var(--muted); font-size: 9px; }
.wb-stock-meta {
  display: flex;
  align-items: center;
  gap: 7px;
  flex-wrap: wrap;
  color: var(--muted);
  font-size: 10px;
  font-variant-numeric: tabular-nums;
}
.wb-stock-live { padding: 1px 5px; font-size: 9px; }
.wb-stock-none { padding: 1px 5px; font-size: 9px; }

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
    width: min(310px, 88vw);
    height: 100vh;
    z-index: 121;
    box-shadow: 18px 0 48px rgba(2, 8, 23, 0.62);
  }
}
</style>
