<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { dailyChartOption as buildDailyChartOption } from './chart/daily'
import { useIntraday } from './composables/useIntraday'
import { useStockDetail } from './composables/useStockDetail'
import { useStockSearch } from './composables/useStockSearch'
import { useTrading } from './composables/useTrading'
import type { ThemeGroup } from './types'
import CompareToolbar from './components/CompareToolbar.vue'
import DataStatusDrawer from './components/DataStatusDrawer.vue'
import IntradayDialog from './components/IntradayDialog.vue'
import MarketStrip from './components/MarketStrip.vue'
import PicksSidebar from './components/PicksSidebar.vue'
import PositionSidebar from './components/PositionSidebar.vue'
import StockChartPanel from './components/StockChartPanel.vue'
import TerminalStatusBar from './components/TerminalStatusBar.vue'
import TerminalToolbar from './components/TerminalToolbar.vue'
import ThemeSidebar from './components/ThemeSidebar.vue'
import TradeDialog from './components/TradeDialog.vue'

// 组件状态桥接
const marketTrading = ref(false)
const dataDate = ref('')
const drawerOpen = ref(false)
const themeGroupsOpen = ref(true)
const themeGroups = ref<ThemeGroup[]>([])
const compareOpen = ref(false)
const compareData = ref<any>({ dates: [], series: [] })
const compareIndexOn = ref(true)
const picksOpen = ref(false)
const themeOptions = computed(() => themeGroups.value.map((group) => group.theme_name))

// 惰性变量：先声明，供 setup 期内的回调引用，避免循环依赖的 TDZ。
let detail!: ReturnType<typeof useStockDetail>
let intraday!: ReturnType<typeof useIntraday>

const search = useStockSearch({ selectStock: (row) => detail.selectStock(row) })
const { query, includeDelisted, searchLoading, searchError, results, searched, selected, searchOpen, onEnter } = search

detail = useStockDetail({ selected, searchOpen, getIntraday: () => intraday })
const { profile, bars, chan, detailLoading, barsLoading, chanLoading, detailError, barsError, chanError, adjust, showChan, showStrokes, showSegments, showZhongshu, showSignals, chartMode, rows, barsAdjustLabel, fractals, strokes, segments, zhongshu, signals, divergences, verdictSummary, verdictConfidenceLabel, adjustWarning, selectStock, setAdjust, setChartMode } = detail

intraday = useIntraday({ selected, profile, chartMode, marketTrading, getRows: () => rows.value })
const { intradayBars, intradayBarsDate, intradayBarsLoading, intradayBarsError, timeshareData, timeshareLoading, timeshareError, timeshareFallback, minutesData, minutesLoading, minutesError, intradayBarOption, timeshareOption, timeshareHasData, timeshareReason, minuteRows, minutePeriod, minuteOption, intradayDialog, dialogCanRefresh, dialogSummary, dialogHasData, dialogWarnings, dialogOption, loadIntradayDialog, openIntradayDialog, closeIntradayDialog, onChartClick } = intraday

const trading = useTrading({ selected, profile, marketTrading, closePicks: () => { picksOpen.value = false }, openIntradayDialog })
const { account, tradeRows, positionOpen, positionLoading, positionError, tradesLoading, tradesError, tradeNote, settingsCash, settingsDirty, settingsBusy, settingsError, importBusy, positionRows, currentPosition, canSell, loadPositions, openPositionPanel, togglePosition, tradeDialog, tradeAmount, tradeFeeBreakdown, tradeCashAfter, tradeAvailableShares, openTrade, buyCurrent, sellCurrent, setTradeFraction, closeTrade, submitTrade, deleteTradeRow, importSnapshot, saveSettings, openTodayIntraday } = trading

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

const toolbarRef = ref<{ closeSearch: () => void } | null>(null)
watch(searchOpen, (value) => { if (!value) toolbarRef.value?.closeSearch() })

function togglePicks() {
  if (picksOpen.value) {
    picksOpen.value = false
    return
  }
  positionOpen.value = false
  picksOpen.value = true
}

async function onBuyPick(item: any) {
  if (!item?.code) return
  await selectStock({ code: item.code, name: item.name })
  openTrade(item.code, item.name, 'buy', Number(item.price) || 0)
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
</script>

<template>
  <div class="stock-terminal">
    <ThemeSidebar
      v-model:open="themeGroupsOpen"
      :data-date="dataDate"
      :selected-code="selected?.code"
      @update:groups="themeGroups = $event"
      @select-stock="selectStock"
    />

    <div class="terminal-main">
      <MarketStrip @update:market-trading="marketTrading = $event" />

      <TerminalToolbar
        ref="toolbarRef"
        :theme-groups-open="themeGroupsOpen" :position-open="positionOpen" :picks-open="picksOpen" :compare-open="compareOpen"
        :query="query" :include-delisted="includeDelisted" :search-loading="searchLoading" :search-error="searchError"
        :results="results" :searched="searched" :selected-code="selected?.code" :profile="profile"
        :current-position="currentPosition" :can-sell="canSell" :chart-mode="chartMode" :adjust="adjust"
        :show-chan="showChan" :show-strokes="showStrokes" :show-segments="showSegments" :show-zhongshu="showZhongshu"
        :show-signals="showSignals" :bars-loading="barsLoading"
        @toggle-groups="themeGroupsOpen = !themeGroupsOpen" @update:chart-mode="setChartMode" @update:adjust="setAdjust"
        @toggle-chan="showChan = !showChan" @toggle-stroke="showStrokes = !showStrokes" @toggle-segment="showSegments = !showSegments"
        @toggle-zhongshu="showZhongshu = !showZhongshu" @toggle-signal="showSignals = !showSignals"
        @buy="buyCurrent" @sell="sellCurrent" @toggle-position="togglePosition" @open-position="openPositionPanel"
        @open-intraday="openTodayIntraday" @toggle-picks="togglePicks" @toggle-compare="compareOpen = !compareOpen"
        @open-status="drawerOpen = true"
        @update:query="query = $event" @update:include-delisted="includeDelisted = $event" @search-enter="onEnter"
        @select-stock="selectStock" @search-focus="searchOpen = true"
      />

      <StockChartPanel
        :selected="selected" :detail-loading="detailLoading" :detail-error="detailError" :bars-error="barsError"
        :rows="rows" :bars-loading="barsLoading" :chart-mode="chartMode" :chart-option="chartOption"
        :intraday-bars-loading="intradayBarsLoading" :intraday-bars-error="intradayBarsError" :intraday-bars="intradayBars"
        :timeshare-reason="timeshareReason" :timeshare-loading="timeshareLoading" :timeshare-has-data="timeshareHasData"
        :timeshare-option="timeshareOption" :minutes-loading="minutesLoading" :minutes-error="minutesError"
        :minute-rows="minuteRows" :minutes-data="minutesData" :minute-option="minuteOption"
        :verdict-summary="verdictSummary" :verdict-confidence-label="verdictConfidenceLabel"
        :chan-loading="chanLoading" :chan-error="chanError" :bars="bars" :profile="profile"
        :timeshare-fallback="timeshareFallback" :intraday-bar-option="intradayBarOption" :timeshare-data="timeshareData"
        @chart-click="onChartClick"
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
      />

      <IntradayDialog
        :open="intradayDialog.open" :dialog="intradayDialog" :summary="dialogSummary" :warnings="dialogWarnings"
        :can-refresh="dialogCanRefresh" :has-data="dialogHasData" :option="dialogOption"
        @close="closeIntradayDialog" @refresh="loadIntradayDialog"
      />

      <DataStatusDrawer
        v-model:open="drawerOpen"
        @update:data-date="dataDate = $event"
      />
    </div>

    <PositionSidebar
      :open="positionOpen" :account="account" :position-loading="positionLoading" :position-error="positionError"
      :position-rows="positionRows" :trades-loading="tradesLoading" :trades-error="tradesError" :trade-rows="tradeRows"
      :settings-cash="settingsCash" :settings-dirty="settingsDirty" :settings-busy="settingsBusy"
      :settings-error="settingsError" :import-busy="importBusy" :trade-note="tradeNote"
      @close="positionOpen = false" @refresh="loadPositions" @select-stock="selectStock" @sell="onSellPosition"
      @delete-trade="deleteTradeRow" @update:settings-cash="settingsCash = $event" @save-settings="saveSettings"
      @import-snapshot="importSnapshot" @update:settings-dirty="settingsDirty = $event"
    />

    <PicksSidebar
      v-model:open="picksOpen"
      :market-trading="marketTrading"
      @view="selectStock"
      @buy="onBuyPick"
    />

    <TradeDialog
      :open="tradeDialog.open" :trade="tradeDialog" :account="account" :available-shares="tradeAvailableShares"
      :amount="tradeAmount" :fee-breakdown="tradeFeeBreakdown" :cash-after="tradeCashAfter"
      @close="closeTrade" @update:price="setTradePrice" @update:shares="setTradeShares"
      @fraction="setTradeFraction" @submit="submitTrade"
    />
  </div>
</template>

<style scoped lang="less">
.stock-terminal {
  height: 100vh;
  display: flex;
  flex-direction: row;
  overflow: hidden;
  background: var(--bg);
}

.terminal-main {
  flex: 1 1 0;
  min-width: 0;
  min-height: 0;
  height: 100%;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
</style>
