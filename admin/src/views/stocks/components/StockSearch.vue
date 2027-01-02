<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { num, pctNum, trendClass } from '../../../format'
import WorkbenchIcon from './WorkbenchIcon.vue'
import { boardLabel } from '../chart/utils'

withDefaults(
  defineProps<{
    query?: string
    includeDelisted?: boolean
    loading?: boolean
    error?: string
    results?: any[]
    searched?: boolean
    selectedCode?: string
  }>(),
  {
    query: '',
    includeDelisted: false,
    loading: false,
    error: '',
    results: () => [],
    searched: false,
    selectedCode: ''
  }
)

const emit = defineEmits<{
  (e: 'update:query', value: string): void
  (e: 'update:includeDelisted', value: boolean): void
  (e: 'enter'): void
  (e: 'select', row: any): void
  (e: 'focus'): void
}>()

const rootEl = ref<HTMLElement | null>(null)
const open = ref(false)

function close() {
  open.value = false
}

function onFocus() {
  open.value = true
  emit('focus')
}

function onInput(value: string) {
  emit('update:query', value)
  if (value.trim()) open.value = true
}

function onSelect(row: any) {
  open.value = false
  emit('select', row)
}

function onDocumentClick(event: MouseEvent) {
  if (!rootEl.value) return
  if (rootEl.value.contains(event.target as Node)) return
  open.value = false
}

onMounted(() => document.addEventListener('click', onDocumentClick))
onBeforeUnmount(() => document.removeEventListener('click', onDocumentClick))

defineExpose({ rootEl, close })
</script>

<template>
  <div class="terminal-search" ref="rootEl">
    <el-input
      :model-value="query"
      aria-label="搜索股票"
      class="terminal-search-input"
      placeholder="代码 / 名称 / 拼音首字母"
      @input="onInput"
      @focus="onFocus"
      @keydown.enter.prevent="emit('enter')"
      @keydown.esc="close"
    >
      <template #prefix><WorkbenchIcon name="search" /></template>
    </el-input>
    <div class="terminal-search-results" v-if="open && query.trim()">
      <div class="loading" v-if="loading">搜索中…</div>
      <div class="error-box" v-else-if="error" style="margin: 8px">{{ error }}</div>
      <div class="empty" v-else-if="!results.length" style="padding: 16px">
        {{ searched ? '未找到匹配股票。' : '输入代码、名称或拼音首字母开始搜索。' }}
      </div>
      <div v-else>
        <div
          v-for="r in results.slice(0, 20)"
          :key="r.code"
          class="terminal-search-item"
          :class="{ active: selectedCode === r.code }"
          @click="onSelect(r)"
        >
          <span class="code mono">{{ r.code }}</span>
          <span class="name">
            {{ r.name }}
            <span class="badge danger" v-if="r.is_st">ST</span>
            <span class="badge muted" v-if="r.is_delisted">退市</span>
          </span>
          <span class="board">{{ boardLabel(r.board) }}</span>
          <span class="price" :title="r.quote?.ts || r.quote?.date || r.last_date">
            {{ num(r.quote?.price ?? r.last_close, 2) }}
          </span>
          <span class="chg" :class="trendClass(r.quote ? r.quote.pct_chg : r.pct_chg)">{{ pctNum(r.quote ? r.quote.pct_chg : r.pct_chg) }}</span>
        </div>
      </div>
      <div class="terminal-search-foot">
        <el-checkbox
          :model-value="includeDelisted"
          size="small"
          class="terminal-search-check"
          @update:model-value="emit('update:includeDelisted', $event)"
        >
          包含退市
        </el-checkbox>
        <span>按 Enter 选择第一条</span>
      </div>
    </div>
  </div>
</template>

<style scoped lang="less">
.terminal-search {
  position: relative; flex: 0 1 310px; min-width: 0; margin-right: 6px;
  :deep(.el-input__wrapper) { border-radius: 7px; }
  :deep(.el-input__inner::placeholder) { color: var(--muted); }

  .terminal-search-input { width: 100%; }
}
.terminal-search-results {
  position: absolute; left: 0; top: calc(100% + 6px);
  width: max(100%, 340px); max-width: calc(100vw - 24px);
  .scroll-area(360px);
  background: var(--panel); border: 1px solid rgba(148, 163, 184, 0.28);
  border-radius: 10px; box-shadow: 0 18px 44px rgba(2, 8, 23, 0.62);
  z-index: 60;
}
.terminal-search-item {
  display: flex; align-items: center; gap: 8px;
  padding: 7px 10px; cursor: pointer;
  border-bottom: 1px solid rgba(148, 163, 184, 0.08);
  font-size: 12px;

  &:hover { background: rgba(56, 189, 248, 0.08); }
  &.active { background: rgba(56, 189, 248, 0.12); }
}
.terminal-search-item .code { flex: none; width: 54px; font-size: 11px; color: var(--muted); }
.terminal-search-item .name {
  flex: 1; min-width: 0; .ellipsis();
  font-weight: 600;

  .badge { margin-left: 4px; padding: 1px 6px; font-size: 10px; }
}
.terminal-search-item .board { flex: none; font-size: 10px; color: var(--muted); }
.terminal-search-item .price { flex: none; .tabular-nums(); }
.terminal-search-item .chg { flex: none; width: 56px; text-align: right; .tabular-nums(); font-size: 11px; }
.terminal-search-foot {
  position: sticky; bottom: 0; z-index: 2;
  .flex-between();
  gap: 8px;
  padding: 6px 10px; border-top: 1px solid rgba(148, 163, 184, 0.14);
  background: var(--panel); color: var(--muted); font-size: 10px;
}
.terminal-search-check {
  margin-right: 0;

  :deep(.el-checkbox__label) { font-size: 10px; color: var(--muted); }
}

@media (max-width: 940px) {
  .terminal-search { flex: 1 1 100%; min-width: 0; }
  .terminal-search-results { max-height: min(360px, 60dvh); }
  .terminal-search-item .board { display: none; }
}
</style>
