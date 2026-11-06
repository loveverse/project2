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
  { to: '/stocks', label: '股票库', sub: '行情 · 选股 · 持仓' },
  { to: '/cockpit', label: '驾驶舱', sub: '当天驾驶舱 · 当天复盘' },
  { to: '/backtest', label: '回测', sub: '绩效 · 分策略' },
  { to: '/learn', label: '学习', sub: '校准 · 影子 · 画像' }
]

const title = computed(() => (route.meta.title as string) || '短线情绪周期')
watch(title, (value) => { document.title = `${value} · 擒龙工作台` }, { immediate: true })
const subtitle = computed(
  () => (route.meta.sub as string) || '收盘后生成次日计划，竞价阶段只分析候选池并微调'
)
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
const marketStatus = computed(() => intraday.value.market_status || '')
// 盘中数据比盘后数据更新时，才在全局提示中展示盘中实时信息
const hasLiveIntraday = computed(() => Boolean(latestIntraday.value && latestIntraday.value > latestDaily.value))
const ready = computed(() => Boolean(health.value?.ready))
const schedulerRunning = computed(() => Boolean(health.value?.scheduler?.running))

async function loadHealth() {
  try {
    health.value = await api.get('/api/health')
    healthError.value = ''
  } catch (e: any) {
    healthError.value = e?.message || '服务不可用'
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
    <aside class="sidebar" v-if="!isFullscreen">
      <div class="brand">
        <div class="brand-mark">QD</div>
        <div>
          <div class="brand-name">量化工作台</div>
          <div class="brand-sub">短线情绪周期 · T+1</div>
        </div>
      </div>
      <nav class="nav">
        <div class="nav-group">决策</div>
        <RouterLink v-for="item in nav.slice(0, 2)" :key="item.to" :to="item.to" class="nav-link"
          :class="{ active: route.path === item.to }" :title="item.sub">
          <span>{{ item.label }}</span>
        </RouterLink>
        <div class="nav-group">研究</div>
        <RouterLink v-for="item in nav.slice(2)" :key="item.to" :to="item.to" class="nav-link"
          :class="{ active: route.path === item.to }" :title="item.sub">
          <span>{{ item.label }}</span>
        </RouterLink>
      </nav>
      <div class="sidebar-foot">
        <div>数据日：{{ dataDate }}</div>
        <div v-if="hasLiveIntraday">盘中数据：{{ liveTime }} · 涨停 {{ intraday.zt_count ?? '-' }}</div>
        <div>市场：{{ marketStatus || '休市' }}</div>
        <div>调度器：{{ schedulerRunning ? '运行中' : '未启动' }}</div>
        <div>盘后批处理 · 盘中自动抓取</div>
      </div>
    </aside>

    <main class="main" :class="{ 'main-fullscreen': isFullscreen }">
      <div class="topbar" v-if="!isFullscreen">
        <div class="topbar-left">
          <div>
            <div class="page-title">{{ title }}</div>
            <div class="page-sub">{{ subtitle }}</div>
          </div>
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
