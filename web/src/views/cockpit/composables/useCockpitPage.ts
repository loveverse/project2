import { computed, ref } from 'vue'
import { api, qs } from '../../../api'
import { daysAgoIso } from '../../../format'

export function useCockpitPage() {
  const date = ref('')
  const loading = ref(false)
  const error = ref('')

  const cycle = ref<any>({})
  const history = ref<any[]>([])
  const themeLadder = ref<any>({ themes: [], stocks: [] })
  const selectedTheme = ref('全部')
  const only20cm = ref(false)
  const planTab = ref<'core' | 'alt' | 'watch'>('core')
  const anchors = ref<any>({})
  const plan = ref<any>({})
  const forecast = ref<any>({})
  const analysis = ref<any>({})

  const metrics = computed(() => cycle.value.metrics || {})
  const marketIndices = computed(() => cycle.value.indices || [])
  const candidates = computed(() => plan.value[planTab.value] || [])
  const themeItems = computed(() => themeLadder.value.themes || [])
  const activeStocks = computed(() => themeLadder.value.stocks || [])
  const filteredStocks = computed(() => {
    let rows = activeStocks.value
    if (selectedTheme.value !== '全部') {
      rows = rows.filter((s: any) => s.theme === selectedTheme.value)
    }
    if (only20cm.value) rows = rows.filter((s: any) => s.is_20cm)
    return rows
  })
  const total20cm = computed(() => themeItems.value.reduce((n: number, t: any) => n + Number(t.zt_20cm || 0), 0))
  const selectedThemeInfo = computed(() => {
    if (selectedTheme.value === '全部') {
      return {
        label: '全部强势题材',
        zt_count: themeLadder.value.total_zt || 0,
        zt_20cm: total20cm.value,
        max_board: Math.max(0, ...themeItems.value.map((t: any) => Number(t.max_board || 0))),
        theme_state: `${themeLadder.value.active_themes || 0} 个题材`,
        recent_zt_sum: themeItems.value.reduce((n: number, t: any) => n + Number(t.recent_zt_sum || 0), 0),
        leader_code: '',
        assist_count: 0
      }
    }
    return themeItems.value.find((t: any) => t.theme === selectedTheme.value) || {}
  })

  function stockByCode(code?: string) {
    if (!code) return null
    return activeStocks.value.find((s: any) => s.code === code) || null
  }

  const marketAnchor = computed(() => anchors.value.market_anchor || {})
  const prevAnchors = computed(() =>
    (anchors.value.anchors || []).filter((a: any) => a.role === 'prev_anchor').slice(0, 4)
  )
  const themeAnchors = computed(() =>
    themeItems.value.map((t: any) => {
      const leader = stockByCode(t.leader_code)
      return {
        ...t,
        leader_name: leader?.name || '',
        leader_pct_chg: leader?.pct_chg,
        leader_is_20cm: Boolean(leader?.is_20cm)
      }
    })
  )

  async function load(onLoaded?: (day: string) => void) {
    loading.value = true
    error.value = ''
    try {
      cycle.value = await api.get(`/api/market/cycle${qs({ date: date.value })}`)
      const day = cycle.value.date || ''
      if (!day) {
        plan.value = {}
        history.value = []
        onLoaded?.('')
        return
      }
      const [hist, ladderData, anchorData, planData, forecastData, analysisData] = await Promise.all([
        api.get(`/api/market/history${qs({ start: daysAgoIso(day, 150), end: day })}`),
        api.get(`/api/themes/ladder${qs({ date: day })}`),
        api.get(`/api/anchors${qs({ date: day })}`),
        api.get(`/api/plan${qs({ date: day })}`),
        api.get(`/api/forecast${qs({ date: day })}`),
        api.get('/api/portfolio/analysis')
      ])
      history.value = hist.rows || []
      themeLadder.value = ladderData
      if (!themeItems.value.some((t: any) => t.theme === selectedTheme.value)) {
        selectedTheme.value = '全部'
      }
      anchors.value = anchorData
      plan.value = planData
      forecast.value = forecastData
      analysis.value = analysisData
      onLoaded?.(day)
    } catch (e: any) {
      error.value = e?.message || '加载失败'
    } finally {
      loading.value = false
    }
  }

  const risk = computed(() => analysis.value || {})
  const exposureMult = computed(() => Number(risk.value.exposure_mult ?? 1))
  const stageForbidden = computed(() => Boolean(plan.value.forbidden))
  const canOpen = computed(() => !stageForbidden.value && exposureMult.value > 0)
  const adviceTop = computed(() => (risk.value.advice || []).slice(0, 3))

  return {
    date,
    loading,
    error,
    cycle,
    history,
    themeLadder,
    selectedTheme,
    only20cm,
    planTab,
    anchors,
    plan,
    forecast,
    analysis,
    metrics,
    marketIndices,
    candidates,
    themeItems,
    filteredStocks,
    total20cm,
    selectedThemeInfo,
    marketAnchor,
    prevAnchors,
    themeAnchors,
    risk,
    exposureMult,
    stageForbidden,
    canOpen,
    adviceTop,
    load
  }
}
