<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { api } from './api'

const route = useRoute()
const health = ref<any>(null)
const healthError = ref('')
let timer: number | undefined

const nav = [
  { to: '/cockpit', label: '今日驾驶舱', sub: '情绪 · 计划 · 建议' },
  { to: '/auction', label: '竞价页', sub: '9:15–9:26 微调' },
  { to: '/portfolio', label: '持仓页', sub: '导入 · 对账 · 建议' },
  { to: '/learn', label: '学习页', sub: '校准 · 影子 · 画像' },
  { to: '/backtest', label: '回测页', sub: '绩效 · 分策略' },
  { to: '/review', label: '复盘页', sub: '历史 · 个股' },
  { to: '/stocks', label: '股票库', sub: '搜索 · K线 · 覆盖' }
]

const title = computed(() => (route.meta.title as string) || '短线情绪周期')
watch(title, (value) => { document.title = `${value} · 擒龙工作台` }, { immediate: true })
const subtitle = computed(
  () => (route.meta.sub as string) || '收盘后生成次日计划，竞价阶段只分析候选池并微调'
)
const isFullscreen = computed(() => Boolean(route.meta.fullscreen))
const latestMarket = computed(() => health.value?.latest?.daily || health.value?.latest?.market || '-')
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
  timer = window.setInterval(loadHealth, 60_000)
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
          <div class="brand-name">擒龙工作台</div>
          <div class="brand-sub">短线情绪周期 · T+1</div>
        </div>
      </div>
      <nav class="nav">
        <div class="nav-group">决策</div>
        <RouterLink v-for="item in nav.slice(0, 3)" :key="item.to" :to="item.to" class="nav-link"
          :class="{ active: route.path === item.to }" :title="item.sub">
          <span>{{ item.label }}</span>
        </RouterLink>
        <div class="nav-group">研究</div>
        <RouterLink v-for="item in nav.slice(3)" :key="item.to" :to="item.to" class="nav-link"
          :class="{ active: route.path === item.to }" :title="item.sub">
          <span>{{ item.label }}</span>
        </RouterLink>
      </nav>
      <div class="sidebar-foot">
        <div>数据日：{{ latestMarket }}</div>
        <div>调度器：{{ schedulerRunning ? '运行中' : '未启动' }}</div>
        <div>盘后批处理 · 盘中只抓候选</div>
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
            {{ healthError ? 'API 离线' : (ready ? `数据就绪 · ${latestMarket}` : '数据库为空') }}
          </span>
          <a class="btn btn-sm" href="/docs" target="_blank" rel="noreferrer">API 文档</a>
        </div>
      </div>

      <RouterView />
    </main>
  </div>
</template>
