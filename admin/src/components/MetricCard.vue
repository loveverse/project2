<script setup lang="ts">
defineProps<{
  label: string
  value?: string | number | null
  foot?: string
  tone?: '' | 'up' | 'down' | 'muted'
  small?: boolean
}>()
</script>

<template>
  <div class="stat">
    <div class="stat-label">{{ label }}</div>
    <div class="stat-value" :class="[tone || '', { small }]">{{ value ?? '-' }}</div>
    <div class="stat-foot" v-if="foot">{{ foot }}</div>
  </div>
</template>
