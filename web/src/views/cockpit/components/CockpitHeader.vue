<script setup lang="ts">
withDefaults(
  defineProps<{
    activeTab?: 'today' | 'review'
    subtitle?: string
    date?: string
    loading?: boolean
    error?: string
  }>(),
  {
    activeTab: 'today',
    subtitle: '',
    date: '',
    loading: false,
    error: ''
  }
)

const emit = defineEmits<{
  (e: 'select-tab', tab: 'today' | 'review'): void
  (e: 'change-date', value: string): void
  (e: 'refresh'): void
}>()

function onDateChange(event: Event) {
  emit('change-date', (event.target as HTMLInputElement).value)
  emit('refresh')
}
</script>

<template>
  <div class="cockpit-tabbar">
    <div class="tabs">
      <button class="tab" :class="{ active: activeTab === 'today' }" @click="emit('select-tab', 'today')">当天驾驶舱</button>
      <button class="tab" :class="{ active: activeTab === 'review' }" @click="emit('select-tab', 'review')">当天复盘</button>
    </div>
    <div class="cockpit-tab-sub tiny muted">{{ subtitle }}</div>
  </div>
  <div v-show="activeTab === 'today'">
    <div class="error-box" v-if="error">{{ error }}</div>
    <div class="page-head">
      <div>
        <h1>情绪周期与次日计划</h1>
        <div class="desc">数据源：盘后 market_daily / theme_daily / signals；候选股数在持仓页给出，本页只给优先级。</div>
      </div>
      <div class="toolbar">
        <div class="field">
          <label>交易日</label>
          <input class="input" type="date" :value="date" @change="onDateChange" />
        </div>
        <button class="btn btn-primary" @click="emit('refresh')" :disabled="loading">{{ loading ? '加载中…' : '刷新' }}</button>
      </div>
    </div>
  </div>
</template>

<style scoped lang="less">
.cockpit-tabbar {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 16px;
}
.cockpit-tab-sub { line-height: 1.4; }
</style>
