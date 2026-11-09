<script setup lang="ts">
import { ref } from 'vue'
import { money, num, pct, pctNum, trendClass } from '../../../format'
import { ADJUST_OPTIONS, CHART_MODE_OPTIONS, WORKSPACE_TABS } from '../constants'
import { boardLabel } from '../chart/utils'
import type { AdjustMode, ChartMode, WorkspaceTab } from '../types'
import StockSearch from './StockSearch.vue'

withDefaults(
  defineProps<{
    workspaceTab?: WorkspaceTab
    themeGroupsOpen?: boolean
    positionOpen?: boolean
    picksOpen?: boolean
    compareOpen?: boolean
    query?: string
    includeDelisted?: boolean
    searchLoading?: boolean
    searchError?: string
    results?: any[]
    searched?: boolean
    selectedCode?: string
    profile?: any
    currentPosition?: any
    canSell?: boolean
    chartMode?: ChartMode
    adjust?: AdjustMode
    showChan?: boolean
    showStrokes?: boolean
    showSegments?: boolean
    showZhongshu?: boolean
    showSignals?: boolean
    barsLoading?: boolean
  }>(),
  {
    workspaceTab: 'terminal',
    themeGroupsOpen: false,
    positionOpen: false,
    picksOpen: false,
    compareOpen: false,
    query: '',
    includeDelisted: false,
    searchLoading: false,
    searchError: '',
    results: () => [],
    searched: false,
    selectedCode: '',
    profile: null,
    currentPosition: null,
    canSell: false,
    chartMode: 'daily',
    adjust: 'qfq',
    showChan: true,
    showStrokes: true,
    showSegments: true,
    showZhongshu: true,
    showSignals: true,
    barsLoading: false
  }
)

const emit = defineEmits<{
  (e: 'select-workspace-tab', tab: WorkspaceTab): void
  (e: 'toggle-groups'): void
  (e: 'update:chartMode', mode: ChartMode): void
  (e: 'update:adjust', mode: AdjustMode): void
  (e: 'toggle-chan'): void
  (e: 'toggle-stroke'): void
  (e: 'toggle-segment'): void
  (e: 'toggle-zhongshu'): void
  (e: 'toggle-signal'): void
  (e: 'buy'): void
  (e: 'sell'): void
  (e: 'toggle-position'): void
  (e: 'open-intraday'): void
  (e: 'toggle-picks'): void
  (e: 'toggle-compare'): void
  (e: 'open-status'): void
  (e: 'open-position'): void
  (e: 'update:query', value: string): void
  (e: 'update:includeDelisted', value: boolean): void
  (e: 'search-enter'): void
  (e: 'select-stock', row: any): void
  (e: 'search-focus'): void
}>()

const searchRef = ref<{ close: () => void } | null>(null)

function closeSearch() {
  searchRef.value?.close()
}

defineExpose({ closeSearch })
</script>

<template>
  <div class="terminal-bar">
    <div class="workspace-tabs">
      <button
        v-for="tab in WORKSPACE_TABS"
        :key="tab.key"
        class="workspace-tab"
        :class="{ active: workspaceTab === tab.key }"
        @click="emit('select-workspace-tab', tab.key)"
      >
        {{ tab.label }}
      </button>
    </div>

    <template v-if="workspaceTab === 'terminal'">
      <button
        class="btn btn-sm terminal-groups-toggle"
        :class="{ active: themeGroupsOpen }"
        :title="themeGroupsOpen ? '收起主线分组' : '展开主线分组'"
        @click="emit('toggle-groups')"
      >
        主线分组
      </button>

      <StockSearch
      ref="searchRef"
      :query="query"
      :include-delisted="includeDelisted"
      :loading="searchLoading"
      :error="searchError"
      :results="results"
      :searched="searched"
      :selected-code="selectedCode"
      @update:query="emit('update:query', $event)"
      @update:include-delisted="emit('update:includeDelisted', $event)"
      @enter="emit('search-enter')"
      @select="emit('select-stock', $event)"
      @focus="emit('search-focus')"
    />

    <div class="terminal-quote" v-if="profile">
      <span class="code mono">{{ profile.code }}</span>
      <span class="name">{{ profile.name }}</span>
      <span class="badge info">{{ boardLabel(profile.board) }}</span>
      <span class="badge danger" v-if="profile.is_st">ST</span>
      <span class="badge muted" v-if="profile.is_delisted">已退市</span>
      <span class="price">{{ num(profile.last_close, 2) }}</span>
      <span class="chg" :class="trendClass(profile.latest_pct_chg)">{{ pctNum(profile.latest_pct_chg) }}</span>
      <span class="tiny muted terminal-quote-amount">成交额 {{ money(profile.latest_amount) }}</span>
      <button
        v-if="currentPosition"
        class="terminal-holding"
        title="打开持仓面板"
        @click="emit('open-position')"
      >
        持仓 {{ num(currentPosition.shares) }} 股 ·
        <b :class="trendClass(currentPosition.pnl_pct)">浮盈 {{ pct(currentPosition.pnl_pct) }}</b>
      </button>
    </div>

    <div class="terminal-actions">
      <div class="tabs">
        <button
          v-for="opt in CHART_MODE_OPTIONS"
          :key="opt.key"
          class="tab"
          :class="{ active: chartMode === opt.key }"
          @click="emit('update:chartMode', opt.key)"
        >
          {{ opt.label }}
        </button>
      </div>
      <div class="tabs" v-if="chartMode === 'daily'">
        <button
          v-for="opt in ADJUST_OPTIONS"
          :key="opt.key"
          class="tab"
          :class="{ active: adjust === opt.key }"
          :disabled="barsLoading"
          @click="emit('update:adjust', opt.key)"
        >
          {{ opt.label }}
        </button>
      </div>
      <button class="tab" :class="{ active: showChan }" v-if="chartMode === 'daily'" @click="emit('toggle-chan')">缠论</button>
      <div class="chan-subtabs" v-if="showChan && chartMode === 'daily'">
        <button class="chan-subtab" :class="{ active: showStrokes }" @click="emit('toggle-stroke')">
          笔
        </button>
        <button class="chan-subtab" :class="{ active: showSegments }" @click="emit('toggle-segment')">
          段
        </button>
        <button class="chan-subtab" :class="{ active: showZhongshu }" @click="emit('toggle-zhongshu')">
          中枢
        </button>
        <button class="chan-subtab" :class="{ active: showSignals }" @click="emit('toggle-signal')">
          信号
        </button>
      </div>
      <button class="btn btn-sm btn-primary" :disabled="!profile" @click="emit('buy')">买入</button>
      <button
        class="btn btn-sm btn-danger"
        :disabled="!currentPosition || !canSell"
        @click="emit('sell')"
      >
        卖出
      </button>
      <button class="btn btn-sm" :class="{ active: positionOpen }" @click="emit('toggle-position')">持仓</button>
      <button class="btn btn-sm" :disabled="!profile" @click="emit('open-intraday')">分时</button>
      <button class="btn btn-sm btn-primary picks-toggle" :class="{ active: picksOpen }" @click="emit('toggle-picks')">
        一键选强势
      </button>
      <button class="btn btn-sm terminal-compare-toggle" :class="{ active: compareOpen }" @click="emit('toggle-compare')">
        叠加
      </button>
      <button class="btn btn-sm" @click="emit('open-status')">数据状态</button>
      </div>
    </template>
  </div>
</template>

<style scoped lang="less">
.terminal-bar {
  flex: 0 0 auto; display: flex; align-items: center; gap: 10px; flex-wrap: wrap;
  min-height: 60px; padding: 10px 16px;
  border-bottom: 1px solid var(--border);
  background: rgba(10, 17, 32, 0.88);
  position: relative; z-index: 30;

  .tab { padding: 5px 9px; font-size: 11px; }
  .btn-sm { padding: 5px 9px; }
  .tabs { flex-wrap: nowrap; }
}
.workspace-tabs { flex: none; display: flex; align-items: center; gap: 4px; }
.workspace-tab {
  flex: none; padding: 5px 11px; font-size: 11px; line-height: 1.2;
  font-family: inherit; border-radius: 8px; cursor: pointer;
  border: 1px solid var(--border); background: rgba(15, 23, 42, 0.6);
  color: var(--muted); transition: all 0.15s ease;
}
.workspace-tab:hover { color: var(--text); border-color: rgba(56, 189, 248, 0.4); }
.workspace-tab:focus { outline: none; }
.workspace-tab:focus-visible { outline: 2px solid rgba(56, 189, 248, 0.45); outline-offset: 1px; }
.workspace-tab.active {
  color: #e0f2fe; border-color: rgba(56, 189, 248, 0.55);
  background: rgba(56, 189, 248, 0.14);
}

.terminal-quote {
  display: flex; align-items: baseline; gap: 8px; flex-wrap: wrap; min-width: 0;

  .code { font-size: 11px; color: var(--muted); }
  .name { font-size: 14px; font-weight: 700; }
  .price { font-size: 18px; font-weight: 800; .tabular-nums(); }
  .chg { font-size: 12px; font-weight: 700; .tabular-nums(); }
}
.terminal-quote-amount { .tabular-nums(); }

.terminal-actions { margin-left: auto; display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }

.chan-subtabs { display: flex; align-items: center; gap: 4px; flex-wrap: nowrap; min-width: 0; }
.chan-subtab {
  flex: none; padding: 4px 8px; font-size: 10px; line-height: 1.2;
  border: 1px solid rgba(148, 163, 184, 0.22); border-radius: 6px;
  background: rgba(148, 163, 184, 0.06); color: var(--muted);
  cursor: pointer; font-family: inherit;

  &:hover { color: #ddd6fe; border-color: rgba(168, 85, 247, 0.4); }
  &.active {
    color: #e9d5ff; border-color: rgba(168, 85, 247, 0.55);
    background: rgba(168, 85, 247, 0.16);
  }
}

.terminal-groups-toggle.active,
.terminal-compare-toggle.active,
.terminal-actions .btn.active,
.picks-toggle.active {
  color: #bae6fd;
  border-color: rgba(56, 189, 248, 0.5);
  background: rgba(56, 189, 248, 0.12);
}
.terminal-holding {
  display: inline-flex; align-items: baseline; gap: 5px; padding: 2px 8px;
  border-radius: 999px; border: 1px solid rgba(56, 189, 248, 0.4);
  background: rgba(56, 189, 248, 0.10); color: #bae6fd;
  font-size: 11px; cursor: pointer; font-family: inherit;
  &:hover { border-color: rgba(56, 189, 248, 0.72); }
}

@media (max-width: 900px) {
  .terminal-bar { padding: 8px 10px; gap: 8px; }
  .terminal-actions { margin-left: 0; flex: 1 1 100%; }
  .terminal-quote-amount { display: none; }
  .chan-subtabs { flex-wrap: wrap; }
}
</style>
