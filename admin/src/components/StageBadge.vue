<script setup lang="ts">
import { computed } from 'vue'
import { stageColor } from '../format'

const props = defineProps<{ stage?: string; size?: 'lg' | 'md' }>()
const color = computed(() => stageColor(props.stage))
</script>

<template>
  <span class="stage-badge" :class="{ lg: size === 'lg' }" :style="{ color }">
    <span class="stage-dot"></span>{{ props.stage || '未知' }}
  </span>
</template>
