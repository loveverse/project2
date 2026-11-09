<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import Review from './components/Review.vue'
import CockpitHeader from './components/CockpitHeader.vue'
import IndexStrip from './components/IndexStrip.vue'
import StageSummary from './components/StageSummary.vue'
import IntradayPanel from './components/IntradayPanel.vue'
import MoneyEffectPanel from './components/MoneyEffectPanel.vue'
import MainlinePanel from './components/MainlinePanel.vue'
import ThemeLadderPanel from './components/ThemeLadderPanel.vue'
import AnchorPanel from './components/AnchorPanel.vue'
import ForecastRiskPanel from './components/ForecastRiskPanel.vue'
import PlanPanel from './components/PlanPanel.vue'
import { useCockpitPage } from './composables/useCockpitPage'

const router = useRouter()
const subtitle = '情绪周期 · 次日计划 · 盘中实时 · 锚定面板 · 复盘质检'

const {
  date, loading, error, cycle, themeLadder, selectedTheme, only20cm, planTab,
  plan, forecast, metrics, marketIndices, candidates, themeItems, filteredStocks,
  total20cm, selectedThemeInfo, marketAnchor, prevAnchors, themeAnchors,
  risk, exposureMult, stageForbidden, canOpen, adviceTop, load: loadPage
} = useCockpitPage()

const day = computed(() => cycle.value?.date || date.value || '')
const refreshToken = ref(0)
let firstLoad = true

function load() {
  if (firstLoad) firstLoad = false
  else refreshToken.value += 1
  void loadPage()
}

function openStock(code?: string) {
  if (!code) return
  router.push(`/stocks?code=${encodeURIComponent(code)}`)
}

function openPortfolio() {
  void router.push('/portfolio')
}

onMounted(() => {
  load()
})
</script>

<template>
  <div>
    <CockpitHeader
      :subtitle="subtitle"
      :date="date"
      :loading="loading"
      :error="error"
      @change-date="date = $event"
      @refresh="load"
    />
    <div>
      <IndexStrip :indices="marketIndices" :metrics="metrics" />
      <IntradayPanel :date="date" :refresh-token="refreshToken" />
      <StageSummary
        :cycle="cycle"
        :metrics="metrics"
        :can-open="canOpen"
        :exposure-mult="exposureMult"
        :stage-forbidden="stageForbidden"
      />
      <MoneyEffectPanel :day="day" :refresh-token="refreshToken" />
      <MainlinePanel :day="day" :refresh-token="refreshToken" @open-stock="openStock" />
      <div class="grid grid-2" style="margin-top:16px">
        <ThemeLadderPanel
          :theme-ladder="themeLadder"
          :theme-items="themeItems"
          :total-20cm="total20cm"
          :filtered-stocks="filteredStocks"
          :selected-theme="selectedTheme"
          :only-20cm="only20cm"
          :selected-theme-info="selectedThemeInfo"
          @select-theme="selectedTheme = $event"
          @toggle-only-20cm="only20cm = $event"
        />
        <AnchorPanel
          :market-anchor="marketAnchor"
          :prev-anchors="prevAnchors"
          :theme-anchors="themeAnchors"
          :total-20cm="total20cm"
          :theme-ladder="themeLadder"
          :selected-theme="selectedTheme"
          :selected-theme-info="selectedThemeInfo"
          @select-theme="selectedTheme = $event"
        />
      </div>
      <ForecastRiskPanel
        :forecast="forecast"
        :risk="risk"
        :exposure-mult="exposureMult"
        :can-open="canOpen"
        @open-portfolio="openPortfolio"
      />
      <PlanPanel
        :plan="plan"
        :plan-tab="planTab"
        :candidates="candidates"
        :risk="risk"
        :advice-top="adviceTop"
        @select-plan-tab="planTab = $event"
      />
      <Review :date="date" :refresh-token="refreshToken" />
    </div>
  </div>
</template>
