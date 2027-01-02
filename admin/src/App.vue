<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { api } from './api'
import { formatTime } from './format'

const route = useRoute()
const health = ref<any>(null)
const healthError = ref('')
let timer: number | undefined

const nav = [
  { to: '/stocks', label: '工作台', sub: '主线分组 · 行情终端 · 驾驶舱 · 回测' }
]

const title = computed(() => (route.meta.title as string) || '短线情绪周期')
watch(title, (value) => { document.title = `${value} · 量化工作台` }, { immediate: true })
const isFullscreen = computed(() => Boolean(route.meta.fullscreen))
const latestDaily = computed(() => health.value?.latest?.daily || health.value?.latest?.market || '-')
const latestIntraday = computed(() => health.value?.latest?.intraday || '')
// 全局有效数据日：优先展示较新的（盘中日期通常晚于或等于盘后日期）
const dataDate = computed(() => {
  const day = latestIntraday.value > latestDaily.value ? latestIntraday.value : latestDaily.value
  return day || '-'
})
const intraday = computed(() => health.value?.intraday || {})
const liveTime = computed(() => formatTime(intraday.value.ts, ''))
// 盘中数据比盘后数据更新时，才在全局提示中展示盘中实时信息
const hasLiveIntraday = computed(() => Boolean(latestIntraday.value && latestIntraday.value > latestDaily.value))
const ready = computed(() => Boolean(health.value?.ready))
const schedulerRunning = computed(() => Boolean(health.value?.scheduler?.running))

let checkingHealth = false
async function loadHealth() {
  // 全屏工作台使用自己的市场条和数据抽屉，不渲染全局健康栏。
  if (isFullscreen.value || document.hidden || checkingHealth) return
  checkingHealth = true
  try {
    health.value = await api.get('/api/health', AbortSignal.timeout(30_000))
    healthError.value = ''
  } catch (e: any) {
    healthError.value = e?.message || '服务不可用'
  } finally {
    checkingHealth = false
  }
}

onMounted(() => {
  loadHealth()
  // 轮询缩短到 20 秒，确保数据日与盘中状态能自动更新
  timer = window.setInterval(loadHealth, 20_000)
})

onBeforeUnmount(() => {
  if (timer) window.clearInterval(timer)
})
</script>

<template>
  <div class="app-shell" :class="{ 'app-fullscreen': isFullscreen }">
    <main class="main" :class="{ 'main-fullscreen': isFullscreen }">
      <div class="topbar" v-if="!isFullscreen">
        <div class="topbar-left">
          <div class="topbar-brand">
            <div class="brand-mark">QD</div>
            <span class="brand-name">量化工作台</span>
          </div>
          <nav class="topbar-nav">
            <RouterLink
              v-for="item in nav"
              :key="item.to"
              :to="item.to"
              class="top-nav-link"
              :class="{ active: route.path === item.to }"
              :title="item.sub"
            >
              {{ item.label }}
            </RouterLink>
          </nav>
        </div>
        <div class="topbar-right">
          <span class="health" :style="{ color: healthError ? '#fecaca' : undefined }">
            <span class="dot" :class="{ bad: !ready || healthError }"></span>
            {{ healthError ? 'API 离线' : (ready ? `数据就绪 · ${dataDate}` : '数据库为空') }}
          </span>
          <span class="health" v-if="hasLiveIntraday && !healthError">
            <span class="dot live-dot"></span>
            盘中 {{ liveTime }} · 涨停 {{ intraday.zt_count ?? '-' }}
          </span>
          <span class="health warn" v-if="health && !healthError && !schedulerRunning">
            调度器未启动
          </span>
          <a class="btn btn-sm" href="/docs" target="_blank" rel="noreferrer">API 文档</a>
        </div>
      </div>

      <RouterView />
    </main>
  </div>
</template>

<style scoped lang="less">
.topbar { margin-bottom: 18px; }
.topbar-left { gap: 20px; }
.topbar-brand { display: flex; align-items: center; gap: 8px; }
.topbar-brand .brand-name { font-size: 14px; font-weight: 700; letter-spacing: 0.5px; }
.topbar-nav { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.top-nav-link {
  padding: 6px 13px; border-radius: 8px; font-size: 12px;
  color: var(--muted); border: 1px solid transparent; transition: all 0.15s ease;

  &:hover { color: var(--text); background: rgba(56, 189, 248, 0.08); }

  &.active {
    color: #fff;
    background: linear-gradient(90deg, rgba(56, 189, 248, 0.22), rgba(168, 85, 247, 0.08));
    border-color: rgba(56, 189, 248, 0.35);
  }
}

@media (max-width: 860px) {
  .topbar-left { flex-direction: column; align-items: flex-start; gap: 8px; }
  .topbar-nav { width: 100%; }
}
</style>
