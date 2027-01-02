import { onBeforeUnmount, onMounted, watch } from 'vue'

// 首次加载由各视图负责。快照视图跟随市场条时间，独立分钟源和无快照时按分钟刷新。
export function useMarketRefresh(
  trading: () => boolean,
  refresh: () => void,
  busy = () => false,
  snapshot = () => ''
) {
  let timer: number | undefined
  let pending = false
  let latest = snapshot()

  function update() {
    if (document.hidden) return
    // 普通轮询可以跳过，新的快照或午休/收盘尾点需要等上轮请求完成后再读。
    if (busy()) {
      pending = !trading() || Boolean(snapshot())
      return
    }
    pending = false
    refresh()
  }

  function schedule() {
    window.clearInterval(timer)
    if (!document.hidden && trading() && !snapshot()) timer = window.setInterval(update, 60_000)
  }

  function resume() {
    schedule()
    update()
  }

  watch(busy, (loading) => {
    if (!loading && pending) update()
  })
  watch([trading, snapshot], ([active, ts], [wasActive]) => {
    schedule()
    // 失败切回轮询时保留上次时间，恢复至同一快照不会再次触发请求。
    const changed = ts && ts !== latest
    if (ts) latest = ts
    if (active !== wasActive || changed) update()
  })
  onMounted(() => {
    schedule()
    document.addEventListener('visibilitychange', resume)
  })
  onBeforeUnmount(() => {
    window.clearInterval(timer)
    document.removeEventListener('visibilitychange', resume)
  })
  return update
}
