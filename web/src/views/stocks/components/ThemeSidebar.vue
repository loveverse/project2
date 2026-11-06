<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api, qs } from '../../../api'
import { money, num } from '../../../format'
import type { ThemeGroup, ThemeGroupStock } from '../types'
import {
  boardsPathLabel,
  identityFlags,
  isActiveTier,
  persistenceClass,
  persistenceLabel,
  roleClass,
  roleLabel,
  tierClass
} from '../themeRoles'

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
  (e: 'update:groups', value: ThemeGroup[]): void
  (e: 'select-stock', stock: ThemeGroupStock): void
}>()

const themeGroups = ref<ThemeGroup[]>([])
const groupsDate = ref('')
const loading = ref(false)
const error = ref('')
const includeWeak = ref(false)
const collapsedGroups = ref<Record<string, boolean>>({})
const isWideScreen = ref(true)
let groupsSeq = 0
let wideMedia: MediaQueryList | undefined

const sortedGroups = computed(() => {
  const active = themeGroups.value.filter((group) => !group.ended)
  const ended = themeGroups.value.filter((group) => group.ended)
  return [...active, ...ended]
})

async function loadThemeGroups() {
  const seq = ++groupsSeq
  loading.value = true
  error.value = ''
  try {
    const data = await api.get(
      `/api/research/theme-groups${qs({
        date: props.dataDate,
        include_weak: includeWeak.value ? 'true' : undefined
      })}`
    )
    if (seq !== groupsSeq) return
    themeGroups.value = Array.isArray(data.groups) ? data.groups : []
    groupsDate.value = String(data.date || '')
    const next: Record<string, boolean> = { ...collapsedGroups.value }
    themeGroups.value.forEach((group) => {
      if (!(group.theme_name in next)) next[group.theme_name] = !isActiveTier(group.tier)
    })
    collapsedGroups.value = next
  } catch (e: any) {
    if (seq !== groupsSeq) return
    themeGroups.value = []
    error.value = e?.message || '主线分组加载失败'
  } finally {
    if (seq === groupsSeq) loading.value = false
  }
}

function toggleThemeGroup(group: ThemeGroup) {
  collapsedGroups.value = {
    ...collapsedGroups.value,
    [group.theme_name]: !collapsedGroups.value[group.theme_name]
  }
}

function selectGroupStock(stock: ThemeGroupStock) {
  if (!stock?.code) return
  emit('select-stock', stock)
  if (!isWideScreen.value) emit('update:open', false)
}

function onWideScreenChange(event: MediaQueryListEvent) {
  isWideScreen.value = event.matches
  if (!event.matches) emit('update:open', false)
}

watch(themeGroups, (value) => emit('update:groups', value), { immediate: true })
watch(includeWeak, () => loadThemeGroups())
watch(() => props.dataDate, (value) => {
  if (!value || value === groupsDate.value) return
  loadThemeGroups()
})

onMounted(() => {
  void loadThemeGroups()
  wideMedia = window.matchMedia('(min-width: 1200px)')
  isWideScreen.value = wideMedia.matches
  if (!wideMedia.matches) emit('update:open', false)
  wideMedia.addEventListener('change', onWideScreenChange)
})

onBeforeUnmount(() => {
  if (wideMedia) wideMedia.removeEventListener('change', onWideScreenChange)
})
</script>

<template>
  <div class="theme-groups-backdrop" v-if="open" @click="emit('update:open', false)"></div>
  <aside class="theme-sidebar" v-if="open">
    <div class="theme-sidebar-head">
      <div class="panel-title">主线分组</div>
      <div class="theme-sidebar-head-tools">
        <span class="tiny muted" v-if="groupsDate">{{ groupsDate }}</span>
        <button class="btn btn-sm theme-sidebar-close" title="收起主线分组" @click="emit('update:open', false)">‹</button>
      </div>
    </div>
    <div class="theme-sidebar-filter">
      <label class="theme-sidebar-check">
        <input
          type="checkbox"
          :checked="includeWeak"
          @change="includeWeak = ($event.target as HTMLInputElement).checked"
        />
        显示弱题材
      </label>
      <span class="tiny muted" v-if="loading">刷新中…</span>
      <span class="tiny muted" v-else>{{ themeGroups.length }} 个分组</span>
    </div>
    <div class="theme-sidebar-body">
      <div class="loading" v-if="loading && !themeGroups.length">主线分组加载中…</div>
      <div class="error-box theme-sidebar-error" v-else-if="error">{{ error }}</div>
      <div class="empty" v-else-if="!themeGroups.length">今日无确认主线</div>
      <section
        class="theme-group"
        :class="{ 'theme-group-ended': group.ended }"
        v-for="(group, groupIndex) in sortedGroups"
        :key="`${group.theme_name}-${groupIndex}`"
      >
        <button class="theme-group-head" @click="toggleThemeGroup(group)">
          <div class="theme-group-title">
            <span class="theme-group-name">{{ group.theme_name }}</span>
            <span class="theme-group-caret">{{ collapsedGroups[group.theme_name] ? '▸' : '▾' }}</span>
          </div>
          <div class="theme-group-metrics">
            <span class="badge" :class="tierClass(group.tier)">{{ group.tier || '弱题材' }}</span>
            <span>主线 <b class="theme-score">{{ num(group.score, 1) }}</b></span>
            <span>涨停 {{ num(group.zt_count) }}</span>
            <span>最高 {{ num(group.max_board) }}板</span>
            <span>20cm {{ num(group.zt_20cm) }}</span>
            <span>周期 {{ group.theme_days != null ? `${group.theme_days}天` : '-' }}</span>
            <span
              class="badge persistence-badge"
              :class="persistenceClass(group)"
              v-if="persistenceLabel(group)"
            >{{ persistenceLabel(group) }}</span>
            <span class="badge muted theme-ended-badge" v-if="group.ended">
              已终结<span v-if="group.end_date"> · {{ group.end_date }}</span>
            </span>
          </div>
        </button>
        <div class="theme-group-stocks" v-if="!collapsedGroups[group.theme_name]">
          <button
            v-for="stock in group.stocks || []"
            :key="stock.code"
            class="theme-stock-row"
            :class="{ active: selectedCode === stock.code }"
            :title="`${stock.code} ${stock.name}`"
            @click="selectGroupStock(stock)"
          >
            <div class="theme-stock-main">
              <span class="theme-stock-code mono">{{ stock.code }}</span>
              <span class="theme-stock-name">{{ stock.name }}</span>
              <span class="badge stock-role" :class="roleClass(stock.role)" v-if="stock.role">
                {{ roleLabel(stock.role) }}
              </span>
              <span
                v-for="identity in stock.identities || []"
                :key="identity"
                class="badge stock-role"
                :class="[roleClass(identity), { 'stock-role-primary': identity === stock.primary_identity }]"
              >{{ identity }}</span>
              <span class="stock-boards" v-if="stock.boards">{{ num(stock.boards) }}板</span>
              <span class="badge danger" v-if="stock.is_zt">涨停</span>
              <span class="badge warn" v-if="stock.is_broken">断板</span>
              <span class="badge stock-flag" v-for="flag in identityFlags(stock)" :key="flag">{{ flag }}</span>
              <span class="badge muted" v-if="stock.proxy" title="历史首封/原因由规则推断">代理数据</span>
            </div>
            <div class="theme-stock-meta">
              <span>资金 {{ num(stock.money_score, 1) }}</span>
              <span>板块 {{ num(stock.sector_score, 1) }}</span>
              <span class="stock-leader-state" v-if="stock.leader_state">{{ stock.leader_state }}</span>
              <span v-if="stock.first_seal">首封 {{ stock.first_seal }}</span>
              <span v-if="stock.seal_amount">封单 {{ money(stock.seal_amount) }}</span>
              <span v-if="stock.float_market_cap">流通 {{ money(stock.float_market_cap) }}</span>
              <span>近3日 {{ boardsPathLabel(stock) }}</span>
              <span class="theme-stock-quadrant" v-if="stock.quadrant">{{ stock.quadrant }}</span>
            </div>
            <div class="theme-stock-ended-hint" v-if="group.ended">题材已终结，反抽即离场</div>
          </button>
          <div class="theme-stock-empty" v-if="!(group.stocks || []).length">暂无角色股</div>
        </div>
      </section>
    </div>
  </aside>
</template>

<style scoped lang="less">
.theme-groups-backdrop { display: none; }

.theme-sidebar {
  flex: 0 0 288px; width: 288px; height: 100%; min-height: 0;
  display: flex; flex-direction: column; position: relative; z-index: 20;
  border-right: 1px solid var(--border);
  background: linear-gradient(180deg, rgba(15, 23, 42, 0.96), rgba(10, 17, 32, 0.96));
}
.theme-sidebar-head {
  flex: none; .flex-between(); gap: 8px; padding: 10px 12px;
  border-bottom: 1px solid var(--border);
}
.theme-sidebar-head-tools { display: flex; align-items: center; gap: 8px; }
.theme-sidebar-close { padding: 2px 9px; font-size: 14px; line-height: 1.2; }
.theme-sidebar-filter {
  flex: none; .flex-between(); gap: 8px; padding: 6px 12px;
  border-bottom: 1px solid var(--border); background: rgba(15, 23, 42, 0.5); font-size: 11px;
}
.theme-sidebar-check {
  display: inline-flex; align-items: center; gap: 5px; cursor: pointer;
  white-space: nowrap; color: var(--muted);
  input { accent-color: var(--accent); }
}
.theme-sidebar-body {
  flex: 1 1 0; min-height: 0; overflow-y: auto; padding: 4px 8px 20px;
  > .empty, > .loading { padding: 22px 10px; }
}
.theme-sidebar-error { margin: 8px 4px; }

.theme-group {
  border-bottom: 1px solid rgba(148, 163, 184, 0.10);
}
.theme-group-head {
  width: 100%; display: flex; flex-direction: column; gap: 4px; padding: 8px 8px 7px;
  border: 0; background: transparent; color: var(--text); text-align: left;
  cursor: pointer; font-family: inherit;
  &:hover { background: rgba(56, 189, 248, 0.06); }
}
.theme-group-title { display: flex; align-items: center; gap: 6px; min-width: 0; }
.theme-group-name { flex: 1; min-width: 0; .ellipsis(); font-size: 12px; font-weight: 700; }
.theme-group-caret { flex: none; color: var(--muted); font-size: 10px; }
.theme-group-metrics {
  display: flex; align-items: center; gap: 6px; flex-wrap: wrap;
  color: var(--muted); font-size: 10px; .tabular-nums();
  .badge { padding: 1px 6px; font-size: 10px; }
}
.theme-group-stocks { padding-bottom: 4px; }
.theme-group-ended {
  opacity: 0.62; filter: grayscale(0.7);
  .theme-group-name { color: var(--muted); text-decoration: line-through; }
}

.theme-score { color: #fca5a5; font-weight: 700; }

.badge {
  &.tier-mainline { color: #fecaca; background: rgba(239, 68, 68, 0.16); border-color: rgba(239, 68, 68, 0.45); }
  &.tier-rotation { color: #fde68a; background: rgba(245, 158, 11, 0.14); border-color: rgba(245, 158, 11, 0.4); }
  &.tier-weak { color: var(--muted); background: rgba(148, 163, 184, 0.10); border-color: var(--border); }
}

.theme-stock-row {
  width: 100%; display: flex; flex-direction: column; gap: 3px; padding: 6px 8px 7px;
  border: 0; border-top: 1px dashed rgba(148, 163, 184, 0.14);
  background: transparent; color: var(--text); text-align: left; cursor: pointer; font-family: inherit;
  &:hover { background: rgba(56, 189, 248, 0.08); }
  &.active { background: rgba(56, 189, 248, 0.12); box-shadow: inset 2px 0 0 var(--accent); }
}
.theme-stock-main { display: flex; align-items: center; gap: 6px; min-width: 0; }
.theme-stock-code { flex: none; color: var(--muted); font-size: 10px; }
.theme-stock-name { flex: 1; min-width: 0; .ellipsis(); font-size: 12px; font-weight: 600; }

.badge.stock-role { flex: none; padding: 1px 5px; font-size: 10px; }
.badge.stock-role.role-pioneer { color: #fecaca; background: rgba(239, 68, 68, 0.16); border-color: rgba(239, 68, 68, 0.45); }
.badge.stock-role.role-front { color: #fde68a; background: rgba(245, 158, 11, 0.14); border-color: rgba(245, 158, 11, 0.4); }
.badge.stock-role.role-core { color: #bae6fd; background: rgba(56, 189, 248, 0.13); border-color: rgba(56, 189, 248, 0.4); }
.badge.stock-role.role-follow { color: #ddd6fe; background: rgba(168, 85, 247, 0.14); border-color: rgba(168, 85, 247, 0.4); }
.badge.stock-role.role-catchup { color: #bbf7d0; background: rgba(34, 197, 94, 0.13); border-color: rgba(34, 197, 94, 0.4); }
.badge.stock-role.role-dragon { color: #fecaca; background: rgba(239, 68, 68, 0.22); border-color: rgba(239, 68, 68, 0.6); }
.badge.stock-role.role-cross { color: #fbcfe8; background: rgba(236, 72, 153, 0.16); border-color: rgba(236, 72, 153, 0.45); }
.badge.stock-role.role-sector { color: #fed7aa; background: rgba(249, 115, 22, 0.16); border-color: rgba(249, 115, 22, 0.45); }
.badge.stock-role.role-early { color: #c7d2fe; background: rgba(99, 102, 241, 0.16); border-color: rgba(99, 102, 241, 0.45); }
.badge.stock-role.role-card { color: #a7f3d0; background: rgba(16, 185, 129, 0.15); border-color: rgba(16, 185, 129, 0.42); }
.badge.stock-role.role-companion { color: #e9d5ff; background: rgba(192, 132, 252, 0.14); border-color: rgba(192, 132, 252, 0.4); }
.badge.stock-role.role-anomaly { color: #bae6fd; background: rgba(14, 165, 233, 0.14); border-color: rgba(14, 165, 233, 0.4); }
.badge.stock-role.stock-role-primary { font-weight: 700; box-shadow: 0 0 0 1px currentColor inset; }

.badge.stock-flag {
  flex: none; padding: 1px 5px; font-size: 10px;
  color: #fde68a; background: rgba(245, 158, 11, 0.14); border-color: rgba(245, 158, 11, 0.4);
}

.stock-leader-state { color: #fca5a5; font-weight: 600; }
.theme-stock-ended-hint { margin-top: 3px; color: #fca5a5; font-size: 10px; }

.badge.persistence-badge {
  &.persistence-strong { color: #bbf7d0; background: rgba(34, 197, 94, 0.14); border-color: rgba(34, 197, 94, 0.42); }
  &.persistence-long { color: #fde68a; background: rgba(245, 158, 11, 0.16); border-color: rgba(245, 158, 11, 0.48); }
}

.stock-boards { flex: none; color: #fca5a5; font-size: 10px; font-weight: 700; }

.theme-stock-meta {
  display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
  color: var(--muted); font-size: 10px; .tabular-nums();
}
.theme-stock-quadrant {
  padding: 0 5px; border-radius: 4px; color: #94a3b8;
  background: rgba(148, 163, 184, 0.10); border: 1px solid rgba(148, 163, 184, 0.18);
}
.theme-stock-empty { padding: 8px 10px; color: var(--muted); font-size: 10px; }

@media (max-width: 1199px) {
  .theme-groups-backdrop {
    display: block; position: fixed; inset: 0; z-index: 120; background: rgba(2, 8, 23, 0.62);
  }
  .theme-sidebar {
    position: fixed; left: 0; top: 0; bottom: 0;
    width: min(300px, 88vw); height: 100vh; z-index: 121;
    box-shadow: 18px 0 48px rgba(2, 8, 23, 0.62);
  }
}
</style>
