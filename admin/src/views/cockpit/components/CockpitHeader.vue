<script setup lang="ts">
withDefaults(
  defineProps<{
    subtitle?: string
    date?: string
    loading?: boolean
    error?: string
  }>(),
  {
    subtitle: '',
    date: '',
    loading: false,
    error: ''
  }
)

const emit = defineEmits<{
  (e: 'change-date', value: string): void
  (e: 'refresh'): void
}>()

function onDateChange(value: string | null) {
  if (!value) return
  emit('change-date', value)
  emit('refresh')
}
</script>

<template>
  <div class="cockpit-tabbar" v-if="subtitle">
    <div class="cockpit-tab-sub tiny muted">{{ subtitle }}</div>
  </div>
  <div class="error-box" v-if="error">{{ error }}</div>
  <div class="page-head">
    <div>
      <h1>情绪周期与次日计划</h1>
      <div class="desc">数据源：盘后 market_daily / theme_daily / signals；候选股数在持仓页给出，本页只给优先级。</div>
    </div>
    <div class="toolbar">
      <div class="field">
        <label>交易日</label>
        <el-date-picker
          :model-value="date"
          type="date"
          value-format="YYYY-MM-DD"
          format="YYYY-MM-DD"
          size="small"
          class="cockpit-date"
          @update:model-value="onDateChange"
        />
      </div>
      <el-button type="primary" :loading="loading" @click="emit('refresh')">
        {{ loading ? '加载中…' : '刷新' }}
      </el-button>
    </div>
  </div>
</template>

<style scoped lang="less">
.cockpit-tabbar {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 12px;
}
.cockpit-tab-sub { line-height: 1.4; }
.cockpit-date { width: 150px; }
</style>
