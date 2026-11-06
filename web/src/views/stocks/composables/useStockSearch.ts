import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api, qs } from '../../../api'

interface StockSearchDeps {
  selectStock: (row: any) => Promise<void> | void
}

export function useStockSearch(deps: StockSearchDeps) {
  const query = ref('')
  const includeDelisted = ref(false)
  const searchLoading = ref(false)
  const searchError = ref('')
  const results = ref<any[]>([])
  const searched = ref(false)
  const selected = ref<any | null>(null)
  const searchBox = ref<HTMLElement | null>(null)
  const searchOpen = ref(false)
  let searchTimer: number | undefined
  let searchSeq = 0
  let searchTask: { q: string; seq: number; promise: Promise<any[]> } | null = null

  async function runSearch(): Promise<any[]> {
    const q = query.value.trim()
    if (!q) {
      results.value = []
      searched.value = false
      searchError.value = ''
      searchLoading.value = false
      searchTask = null
      return []
    }
    const seq = ++searchSeq
    searchLoading.value = true
    searchError.value = ''
    const promise = (async () => {
      try {
        const data = await api.get(
          `/api/stocks/search${qs({
            q,
            limit: 20,
            include_delisted: includeDelisted.value ? 'true' : 'false'
          })}`
        )
        if (seq !== searchSeq) return []
        results.value = data.items || []
        searched.value = true
        searchOpen.value = true
        return results.value as any[]
      } catch (e: any) {
        if (seq !== searchSeq) return []
        results.value = []
        searched.value = true
        searchError.value = e?.message || '搜索失败'
        return []
      } finally {
        if (seq === searchSeq) searchLoading.value = false
      }
    })()
    searchTask = { q, seq, promise }
    return promise
  }

  function scheduleSearch() {
    if (searchTimer) window.clearTimeout(searchTimer)
    searchSeq++
    const q = query.value.trim()
    if (!q) {
      results.value = []
      searched.value = false
      searchError.value = ''
      searchLoading.value = false
      return
    }
    searchTimer = window.setTimeout(runSearch, 280)
  }

  async function onEnter() {
    if (searchTimer) {
      window.clearTimeout(searchTimer)
      searchTimer = undefined
    }
    const input = query.value.trim()
    if (!input) return
    let items: any[] = []
    const task = searchTask
    if (task && task.q === input && task.seq === searchSeq) {
      // 等待防抖触发的在途请求，避免重复发起导致 searchSeq 竞态
      items = await task.promise
      if (query.value.trim() !== input) items = await runSearch()
    } else {
      items = await runSearch()
    }
    searchOpen.value = true
    const first = items.find((item) => item?.code)
    if (first) {
      await deps.selectStock(first)
      return
    }
    // 搜索结果为空时，6 位代码可直接兜底查询个股资料
    const code = query.value.trim()
    if (/^\d{6}$/.test(code)) await deps.selectStock({ code })
  }

  watch(query, () => {
    searchOpen.value = true
    scheduleSearch()
  })
  watch(includeDelisted, () => {
    if (query.value.trim()) scheduleSearch()
  })

  function onDocumentClick(event: MouseEvent) {
    if (!searchBox.value) return
    if (searchBox.value.contains(event.target as Node)) return
    searchOpen.value = false
  }

  onMounted(() => {
    document.addEventListener('click', onDocumentClick)
  })

  onBeforeUnmount(() => {
    if (searchTimer) window.clearTimeout(searchTimer)
    document.removeEventListener('click', onDocumentClick)
  })

  return {
    query,
    includeDelisted,
    searchLoading,
    searchError,
    results,
    searched,
    selected,
    searchBox,
    searchOpen,
    runSearch,
    scheduleSearch,
    onEnter
  }
}
