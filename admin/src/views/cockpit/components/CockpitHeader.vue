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
  <div class="error-box" v-if="error">{{ error }}</div>
  <div class="page-head">
    <div>
      <h1>情绪周期与次日计划</h1>
      <div class="desc" v-if="subtitle">{{ subtitle }}</div>
      <div class="desc">基于盘后数据排列候选股优先级，股数请查看持仓页。</div>
    </div>
    <div class="toolbar">
      <div class="field">
        <label>交易日</label>
        <el-date-picker
          :model-value="date"
          type="date"
          value-format="YYYY-MM-DD"
          format="YYYY-MM-DD"
          placeholder="选择交易日"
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
.cockpit-date { width: 150px; }
</style>
