<script setup lang="ts">
import { computed, defineAsyncComponent, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, qs } from '../../api'
import { dailyChartOption as buildDailyChartOption } from './chart/daily'
import { useMarketRefresh } from './composables/useMarketRefresh'
import { useIntraday } from './composables/useIntraday'
import { useStockDetail } from './composables/useStockDetail'
import { useStockSearch } from './composables/useStockSearch'
import { useTrading } from './composables/useTrading'
import type { ThemeGroup, WorkspaceTab } from './types'
import CompareToolbar from './components/CompareToolbar.vue'
import DataStatusDrawer from './components/DataStatusDrawer.vue'
import DeviationPanel from './components/DeviationPanel.vue'
import IndexChartPanel from './components/IndexChartPanel.vue'
import IntradayDialog from './components/IntradayDialog.vue'
import MarketStrip from './components/MarketStrip.vue'
import PicksSidebar from './components/PicksSidebar.vue'
import PositionSidebar from './components/PositionSidebar.vue'
import StockChartPanel from './components/StockChartPanel.vue'
import TerminalStatusBar from './components/TerminalStatusBar.vue'
import WorkspaceHeader from './components/WorkspaceHeader.vue'
import StockSearch from './components/StockSearch.vue'
import TerminalToolbar from './components/TerminalToolbar.vue'
import ThemeChartPanel from './components/ThemeChartPanel.vue'
import WorkbenchSidebar from './components/WorkbenchSidebar.vue'
import TradeDialog from './components/TradeDialog.vue'

// 非终端工作区按需加载。
const CockpitView = defineAsyncComponent(() => import('../cockpit/index.vue'))
const AnomalyView = defineAsyncComponent(() => import('../anomaly/index.vue'))
const LeadersView = defineAsyncComponent(() => import('../leaders/index.vue'))
const LhbView = defineAsyncComponent(() => import('../lhb/index.vue'))
const BacktestView = defineAsyncComponent(() => import('../backtest/index.vue'))

const route = useRoute()
const router = useRouter()

// 组件状态桥接
const marketTrading = ref(false)
const marketTs = ref('')
const dataDate = ref('')
const drawerOpen = ref(false)
const themeGroupsOpen = ref(window.matchMedia('(min-width: 1200px)').matches)
const themeGroups = ref<ThemeGroup[]>([])
const compareOpen = ref(false)
const compareData = ref<any>({ dates: [], series: [] })
const deviationLatest = ref<any>(null)
const compareIndexOn = ref(true)
const picksOpen = ref(false)
const themeMode = ref(false)
const selectedTheme = ref<any>(null)
const themeBars = ref<any>(null)
const themeLoading = ref(false)
const themeError = ref('')
let themeSeq = 0
const indexMode = ref(false)
const selectedIndex = ref<any>(null)
const indexBars = ref<any>(null)
const indexLoading = ref(false)
const indexError = ref('')
const indexChan = ref<any>(null)
const indexChanLoading = ref(false)
const indexChanError = ref('')
let indexSeq = 0
const themeOptions = computed(() => themeGroups.value.map((group) => group.theme_name))

const WORKSPACE_VIEWS: WorkspaceTab[] = ['leaders', 'cockpit', 'anomaly', 'lhb', 'backtest']
const workspaceTab = computed<WorkspaceTab>(() => {
  const view = String(route.query.view || '') as WorkspaceTab
  return WORKSPACE_VIEWS.includes(view) ? view : 'terminal'
})
const leadersMatchedOnly = computed({
  get: () => route.query.matched === '1',
  set: (checked: boolean) => {
    void router.replace({ query: { ...route.query, matched: checked ? '1' : undefined } })
  }
})
function selectWorkspaceTab(tab: WorkspaceTab) {
  if (tab === workspaceTab.value) return
  // 离开个股终端前先关闭持仓、数据状态等浮层，避免残留到其他工作区
  if (tab !== 'terminal') closeTerminalOverlays()
  const query = { ...route.query }
  delete query.anomalyCode
  delete query.matched
  if (tab === 'terminal') delete query.view
  else query.view = tab
  void router.replace({ query })
}

// 惰性变量：先声明，供 setup 期内的回调引用，避免循环依赖的 TDZ。
let detail!: ReturnType<typeof useStockDetail>
let intraday!: ReturnType<typeof useIntraday>

const search = useStockSearch({ selectStock: onSelectStock })
const { query, includeDelisted, searchLoading, searchError, results, searched, selected, searchOpen, onEnter } = search

watch(
  () => selected.value?.code,
  () => {
    // 切换个股时先清空偏离摘要，避免新股票加载完成前显示上一只股票的旧值。
    deviationLatest.value = null
  }
)

detail = useStockDetail({ selected, searchOpen, getIntraday: () => intraday })
const { profile, bars, chan, detailLoading, barsLoading, chanLoading, detailError, barsError, chanError, adjust, showChan, showStrokes, showSegments, showZhongshu, showSignals, chartMode, rows, barsAdjustLabel, fractals, strokes, segments, zhongshu, signals, divergences, verdictSummary, verdictConfidenceLabel, adjustWarning, selectStock, setAdjust, setChartMode } = detail

intraday = useIntraday({
  selected, profile, chartMode, marketTrading, getRows: () => rows.value,
  active: computed(() => workspaceTab.value === 'terminal' && !indexMode.value && !themeMode.value)
})
const { intradayBars, intradayBarsDate, intradayBarsLoading, intradayBarsError, timeshareData, timeshareLoading, timeshareError, timeshareFallback, minutesData, minutesLoading, minutesError, intradayBarOption, timeshareOption, timeshareHasData, timeshareReason, minuteRows, minutePeriod, minuteOption, historyLoading, loadOlderMinutes, intradayDialog, dialogCanRefresh, dialogSummary, dialogHasData, dialogWarnings, dialogOption, loadIntradayDialog, openIntradayDialog, closeIntradayDialog, onChartClick } = intraday

const trading = useTrading({ selected, profile, marketTrading, closePicks: () => { picksOpen.value = false }, openIntradayDialog })
const { account, tradeRows, positionOpen, positionLoading, positionError, tradesLoading, tradesError, tradeNote, settingsCash, settingsDirty, settingsBusy, settingsError, importBusy, positionRows, currentPosition, canSell, loadPositions, openPositionPanel, togglePosition, tradeDialog, tradeAmount, tradeFeeBreakdown, tradeCashAfter, tradeAvailableShares, openTrade, buyCurrent, sellCurrent, setTradeFraction, closeTrade, submitTrade, deleteTradeRow, importSnapshot, saveSettings, openTodayIntraday } = trading

let themeGroupsOpenBefore = themeGroupsOpen.value

// 关闭个股终端内已打开的所有浮层（持仓、选强、数据状态、对比、交易、分时、搜索）
function closeTerminalOverlays() {
  drawerOpen.value = false
  positionOpen.value = false
  picksOpen.value = false
  compareOpen.value = false
  searchOpen.value = false
  closeTrade()
  closeIntradayDialog()
}

watch(
  workspaceTab,
  (tab, prev) => {
    // 切到其他工作区时自动收起左侧主线分组和终端浮层，回到个股终端时恢复主线分组状态
    if (tab !== 'terminal') {
      if (prev === 'terminal' || prev === undefined) themeGroupsOpenBefore = themeGroupsOpen.value
      themeGroupsOpen.value = false
      closeTerminalOverlays()
      return
    }
    if (prev && prev !== 'terminal') themeGroupsOpen.value = themeGroupsOpenBefore
  },
  { immediate: true }
)

const chartOption = computed(() =>
  buildDailyChartOption({
    rows: rows.value,
    fractals: fractals.value,
    strokes: strokes.value,
    segments: segments.value,
    zhongshu: zhongshu.value,
    signals: signals.value,
    divergences: divergences.value,
    summary: verdictSummary.value,
    confidenceLabel: verdictConfidenceLabel.value,
    showChan: showChan.value,
    showStrokes: showStrokes.value,
    showSegments: showSegments.value,
    showZhongshu: showZhongshu.value,
    showSignals: showSignals.value,
    compareOpen: compareOpen.value,
    compareData: compareData.value,
    compareIndexOn: compareIndexOn.value
  })
)

const searchRef = ref<{ close: () => void } | null>(null)
watch(searchOpen, (value) => { if (!value) searchRef.value?.close() })

const chartKeyboardEnabled = computed(
  () =>
    workspaceTab.value === 'terminal' &&
    !intradayDialog.value.open &&
    !tradeDialog.value.open &&
    !drawerOpen.value &&
    !searchOpen.value
)

function togglePicks() {
  if (picksOpen.value) {
    picksOpen.value = false
    return
  }
  positionOpen.value = false
  picksOpen.value = true
}

async function openTheme(group: any) {
  if (!group?.theme) return
  if (window.matchMedia('(max-width: 1199px)').matches) themeGroupsOpen.value = false
  indexMode.value = false
  selectedTheme.value = group
  themeMode.value = true
  themeBars.value = null
  await loadTheme(group)
}

async function loadTheme(group: any) {
  themeLoading.value = true
  themeError.value = ''
  const seq = ++themeSeq
  try {
    const data = await api.get(
      `/api/themes/${encodeURIComponent(group.theme)}/bars${qs({ start: group.cycle_start || undefined })}`
    )
    if (seq !== themeSeq) return
    themeBars.value = data
  } catch (err: any) {
    if (seq !== themeSeq) return
    themeError.value = err?.message || '板块 K 线加载失败'
  } finally {
    if (seq === themeSeq) themeLoading.value = false
  }
}

const defaultIndex = ref<any>(null)
watch([defaultIndex, workspaceTab], ([idx, tab]) => {
  if (idx && tab === 'terminal' && !selected.value && !themeMode.value && !indexMode.value) {
    void openIndex(idx)
  }
}, { flush: 'post' })

async function openIndex(idx: any) {
  if (!idx?.code) return
  if (workspaceTab.value !== 'terminal') selectWorkspaceTab('terminal')
  themeMode.value = false
  selectedIndex.value = idx
  indexMode.value = true
  indexBars.value = null
  indexChan.value = null
  await loadIndex(idx)
}

async function loadIndex(idx: any) {
  indexError.value = ''
  indexChanError.value = ''
  indexLoading.value = true
  indexChanLoading.value = true
  const seq = ++indexSeq
  const code = encodeURIComponent(idx.code)
  const [barsResult, chanResult] = await Promise.allSettled([
    api.get(`/api/market/index/${code}/bars${qs({ limit: 160 })}`),
    api.get(`/api/market/index/${code}/chan`)
  ])
  if (seq !== indexSeq) return
  if (barsResult.status === 'fulfilled') {
    indexBars.value = barsResult.value
  } else {
    indexError.value = barsResult.reason?.message || '指数 K 线加载失败'
  }
  if (chanResult.status === 'fulfilled') {
    indexChan.value = chanResult.value
  } else {
    indexChanError.value = chanResult.reason?.message || '指数缠论加载失败'
  }
  indexLoading.value = false
  indexChanLoading.value = false
}

const refreshMarketChart = useMarketRefresh(
  () => marketTrading.value,
  () => {
    if (workspaceTab.value !== 'terminal') return
    if (indexMode.value) void loadIndex(selectedIndex.value)
    else if (themeMode.value) void loadTheme(selectedTheme.value)
  },
  () => indexMode.value ? indexLoading.value : themeMode.value && themeLoading.value,
  () => (indexMode.value ? indexError.value || indexChanError.value : themeError.value) ? '' : marketTs.value
)
watch(workspaceTab, (tab) => {
  if (tab === 'terminal') refreshMarketChart()
})

async function openAnchorStock(stock: any) {
  await router.replace({ path: '/stocks' })
  await onSelectStock(stock)
}

function onSelectStock(stock: any) {
  if (window.matchMedia('(max-width: 1499px)').matches) {
    picksOpen.value = false
    positionOpen.value = false
  }
  themeMode.value = false
  indexMode.value = false
  return selectStock(stock)
}

async function onBuyPick(item: any) {
  if (!item?.code) return
  await onSelectStock({ code: item.code, name: item.name })
  openTrade(
    item.code,
    item.name,
    'buy',
    Number(item.buy_price ?? item.price) || 0,
    Number(item.buy_shares) || 0
  )
}

function onSellPosition(pos: any) {
  openTrade(pos.code, pos.name, 'sell', pos.last_price)
}
function setTradePrice(value: number) {
  tradeDialog.value.price = value
}
function setTradeShares(value: string) {
  tradeDialog.value.shares = value
}

onMounted(() => {
  if (String(route.query.panel || '') === 'position') openPositionPanel()
})
</script>

<template>
  <div class="workspace">
    <WorkspaceHeader
      :workspace-tab="workspaceTab" :theme-groups-open="themeGroupsOpen"
      :position-open="positionOpen" :picks-open="picksOpen"
      @select-workspace-tab="selectWorkspaceTab"
      @toggle-groups="themeGroupsOpen = !themeGroupsOpen" @toggle-position="togglePosition"
      @toggle-picks="togglePicks" @open-status="drawerOpen = true"
    >
      <StockSearch
        ref="searchRef" v-model:query="query" v-model:include-delisted="includeDelisted"
        :loading="searchLoading" :error="searchError" :results="results"
        :searched="searched" :selected-code="selected?.code"
        @enter="onEnter" @select="onSelectStock" @focus="searchOpen = true"
      />
    </WorkspaceHeader>
    <MarketStrip
      :compact="workspaceTab !== 'terminal'"
      :active-code="workspaceTab === 'terminal' && indexMode ? selectedIndex?.code : ''"
      @update:market-ts="marketTs = $event" @update:market-trading="marketTrading = $event" @select-index="openIndex" @initial-index="defaultIndex = $event"
    />
    <div class="stock-terminal" :class="{ 'is-terminal': workspaceTab === 'terminal' }">
      <WorkbenchSidebar
        v-model:open="themeGroupsOpen"
        :market-ts="marketTs"
        :market-trading="marketTrading"
        :data-date="dataDate"
        :selected-code="selected?.code"
        @update:data-date="dataDate = $event"
        @update:groups="themeGroups = $event"
        @select-stock="onSelectStock"
        @open-theme="openTheme"
      />

      <div class="terminal-main">
        <template v-if="workspaceTab === 'terminal'">
          <IndexChartPanel
            v-if="indexMode"
            :index="selectedIndex" :has-stock="!!selected"
            :bars="indexBars"
            :loading="indexLoading"
            :error="indexError"
            :chan="indexChan"
            :chan-loading="indexChanLoading"
            :chan-error="indexChanError"
            :enable-keyboard="chartKeyboardEnabled"
            @back="indexMode = false"
          />
          <ThemeChartPanel
            v-else-if="themeMode"
            :theme="selectedTheme"
            :bars="themeBars"
            :loading="themeLoading"
            :error="themeError"
            :enable-keyboard="chartKeyboardEnabled"
            @back="themeMode = false"
          />
          <template v-else>
            <TerminalToolbar
              :market-ts="marketTs"
              :market-trading="marketTrading"
              :compare-open="compareOpen" :profile="profile"
              :current-position="currentPosition" :can-sell="canSell" :chart-mode="chartMode" :adjust="adjust"
              :show-chan="showChan" :show-strokes="showStrokes" :show-segments="showSegments" :show-zhongshu="showZhongshu"
              :show-signals="showSignals" :bars-loading="barsLoading"
              @update:chart-mode="setChartMode" @update:adjust="setAdjust"
              @toggle-chan="showChan = !showChan" @toggle-stroke="showStrokes = !showStrokes" @toggle-segment="showSegments = !showSegments"
              @toggle-zhongshu="showZhongshu = !showZhongshu" @toggle-signal="showSignals = !showSignals"
              @buy="buyCurrent" @sell="sellCurrent" @open-position="openPositionPanel"
              @open-intraday="openTodayIntraday" @toggle-compare="compareOpen = !compareOpen"
            />
            <StockChartPanel
              :selected="selected" :detail-loading="detailLoading" :detail-error="detailError" :bars-error="barsError"
              :rows="rows" :bars-loading="barsLoading" :chart-mode="chartMode" :chart-option="chartOption"
              :intraday-bars-loading="intradayBarsLoading" :intraday-bars-error="intradayBarsError" :intraday-bars="intradayBars"
              :timeshare-reason="timeshareReason" :timeshare-error="timeshareError" :timeshare-loading="timeshareLoading" :timeshare-has-data="timeshareHasData"
              :timeshare-option="timeshareOption" :minutes-loading="minutesLoading" :minutes-error="minutesError"
              :minute-rows="minuteRows" :minutes-data="minutesData" :minute-option="minuteOption"
              :load-older="loadOlderMinutes" :history-loading="historyLoading"
              :verdict-summary="verdictSummary" :verdict-confidence-label="verdictConfidenceLabel"
              :chan-loading="chanLoading" :chan-error="chanError" :bars="bars" :profile="profile"
              :timeshare-fallback="timeshareFallback" :intraday-bar-option="intradayBarOption" :timeshare-data="timeshareData"
              :enable-keyboard="chartKeyboardEnabled"
              @chart-click="onChartClick"
            />

            <DeviationPanel
              v-if="chartMode === 'daily' && (profile?.code || selected?.code)"
              :code="profile?.code || selected?.code"
              :name="profile?.name || selected?.name"
              @update:latest="deviationLatest = $event"
            />

            <CompareToolbar
              v-model:open="compareOpen"
              :bars="bars"
              :theme-options="themeOptions"
              @update:data="compareData = $event"
              @update:index-on="compareIndexOn = $event"
            />

            <TerminalStatusBar
              :selected="selected" :profile="profile" :chart-mode="chartMode" :rows="rows" :bars="bars"
              :bars-adjust-label="barsAdjustLabel" :chan="chan" :chan-loading="chanLoading" :show-chan="showChan"
              :strokes="strokes" :segments="segments" :zhongshu="zhongshu" :signals="signals" :chan-error="chanError"
              :adjust-warning="adjustWarning" :timeshare-data="timeshareData" :timeshare-fallback="timeshareFallback"
              :intraday-bars="intradayBars" :intraday-bars-date="intradayBarsDate" :timeshare-loading="timeshareLoading"
              :timeshare-error="timeshareError" :intraday-bars-error="intradayBarsError" :minutes-data="minutesData"
              :minute-period="minutePeriod" :minute-rows="minuteRows" :minutes-loading="minutesLoading" :minutes-error="minutesError"
              :deviation="chartMode === 'daily' ? deviationLatest : null"
            />

            <IntradayDialog
              :open="intradayDialog.open" :dialog="intradayDialog" :summary="dialogSummary" :warnings="dialogWarnings"
              :can-refresh="dialogCanRefresh" :has-data="dialogHasData" :option="dialogOption"
              @close="closeIntradayDialog" @refresh="loadIntradayDialog"
            />
          </template>

          <DataStatusDrawer v-model:open="drawerOpen" />
        </template>

        <LeadersView v-else-if="workspaceTab === 'leaders'" v-model:matched-only="leadersMatchedOnly" @open-stock="openAnchorStock" />
        <div class="workspace-scroll" v-else>
          <div class="workspace-content">
            <CockpitView v-if="workspaceTab === 'cockpit'" :market-trading="marketTrading" @open-stock="openAnchorStock" />
            <AnomalyView v-else-if="workspaceTab === 'anomaly'" :market-trading="marketTrading"
              :market-ts="marketTs" :initial-code="String(route.query.anomalyCode || '')" @open-stock="openAnchorStock" />
            <LhbView v-else-if="workspaceTab === 'lhb'" :stock="selected ?? undefined" @open-stock="openAnchorStock" />
            <BacktestView v-else-if="workspaceTab === 'backtest'" />
          </div>
        </div>
      </div>

      <PositionSidebar
        :open="positionOpen" :account="account" :position-loading="positionLoading" :position-error="positionError"
        :position-rows="positionRows" :trades-loading="tradesLoading" :trades-error="tradesError" :trade-rows="tradeRows"
        :settings-cash="settingsCash" :settings-dirty="settingsDirty" :settings-busy="settingsBusy"
        :settings-error="settingsError" :import-busy="importBusy" :trade-note="tradeNote"
        @close="positionOpen = false" @refresh="loadPositions" @select-stock="onSelectStock" @sell="onSellPosition"
        @delete-trade="deleteTradeRow" @update:settings-cash="settingsCash = $event" @save-settings="saveSettings"
        @import-snapshot="importSnapshot" @update:settings-dirty="settingsDirty = $event"
      />

      <PicksSidebar
        v-model:open="picksOpen"
        :market-trading="marketTrading"
        @view="onSelectStock"
        @buy="onBuyPick"
      />
    </div>

    <TradeDialog
      :open="tradeDialog.open" :trade="tradeDialog" :account="account" :available-shares="tradeAvailableShares"
      :amount="tradeAmount" :fee-breakdown="tradeFeeBreakdown" :cash-after="tradeCashAfter"
      @close="closeTrade" @update:price="setTradePrice" @update:shares="setTradeShares"
      @fraction="setTradeFraction" @submit="submitTrade"
    />
  </div>
</template>

<style scoped lang="less">
.workspace {
  height: 100dvh;
  display: flex;
  flex-direction: column;
  background: var(--bg);
}
.stock-terminal {
  display: flex;
  flex: 1;
  min-height: 0;
  &.is-terminal { gap: 10px; padding: 10px; }
}
.terminal-main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  overflow: auto;
}
.is-terminal .terminal-main {
  border: 1px solid var(--border);
  border-radius: var(--radius);
  background: var(--bg-soft);
}
.workspace-scroll {
  flex: 1;
  min-height: 0;
  overflow: auto;
}
// 留白随内容滚走，吸顶表头才能紧贴行情栏。
.workspace-content {
  padding: 20px clamp(12px, 2vw, 36px) 40px;
}
@media (max-width: 700px) {
  .stock-terminal.is-terminal { padding: 0; }
  .is-terminal .terminal-main { border: none; border-radius: 0; }
}
</style>
