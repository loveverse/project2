<script setup lang="ts">
import { ref, watch } from 'vue'
import { api, qs } from '../../../api'
import { INDEX_OPTIONS } from '../constants'

const props = withDefaults(
  defineProps<{
    open?: boolean
    bars?: any
    themeOptions?: string[]
  }>(),
  {
    open: false,
    bars: () => ({}),
    themeOptions: () => []
  }
)

const emit = defineEmits<{
  (e: 'update:open', value: boolean): void
  (e: 'update:data', value: any): void
  (e: 'update:indexOn', value: boolean): void
}>()

const compareCodes = ref<string[]>([])
const compareInput = ref('')
const compareIndexOn = ref(true)
const compareIndexCode = ref('sh000001')
const compareThemeOn = ref(false)
const compareTheme = ref('')
const compareData = ref<any>({ dates: [], series: [] })
const compareLoading = ref(false)
const compareError = ref('')
let compareSeq = 0

async function loadCompare() {
  if (!props.open) return
  const bars = props.bars
  const start = bars?.start || ''
  const end = bars?.end || ''
  if (!start || !end) {
    compareData.value = { dates: [], series: [] }
    return
  }
  const seq = ++compareSeq
  compareLoading.value = true
  compareError.value = ''
  try {
    const params: Record<string, any> = {
      include_index: compareIndexOn.value,
      index_code: compareIndexCode.value,
      start,
      end
    }
    if (compareCodes.value.length) params.codes = compareCodes.value.join(',')
    if (compareThemeOn.value && compareTheme.value) params.theme_name = compareTheme.value
    const data = await api.get(`/api/stocks/compare${qs(params)}`)
    if (seq !== compareSeq) return
    compareData.value = data || { dates: [], series: [] }
  } catch (e: any) {
    if (seq !== compareSeq) return
    compareData.value = { dates: [], series: [] }
    compareError.value = e?.message || '叠加数据加载失败'
  } finally {
    if (seq === compareSeq) compareLoading.value = false
  }
}

function addCompareCode() {
  const digits = compareInput.value.replace(/\D/g, '')
  if (!/^\d{6}$/.test(digits)) {
    compareError.value = '请输入 6 位股票代码'
    return
  }
  if (compareCodes.value.includes(digits)) {
    compareInput.value = ''
    return
  }
  if (compareCodes.value.length >= 5) {
    compareError.value = '最多叠加 5 只股票'
    return
  }
  compareCodes.value = [...compareCodes.value, digits]
  compareInput.value = ''
  void loadCompare()
}

function removeCompareCode(code: string) {
  compareCodes.value = compareCodes.value.filter((item) => item !== code)
  void loadCompare()
}

watch(() => props.open, (value) => { if (value) void loadCompare() })
watch(compareIndexOn, (value) => emit('update:indexOn', value), { immediate: true })
watch(compareData, (value) => emit('update:data', value), { immediate: true })

watch(
  () => [compareIndexOn.value, compareIndexCode.value, compareThemeOn.value, compareTheme.value],
  () => {
    if (props.open) void loadCompare()
  }
)

watch(
  () => [props.bars?.start, props.bars?.end],
  () => {
    if (props.open) void loadCompare()
  }
)
</script>

<template>
  <div class="terminal-compare" v-if="open">
    <div class="compare-controls">
      <span class="compare-title">图表叠加</span>
      <label class="overlay-check">
        <input
          type="checkbox"
          :checked="compareIndexOn"
          @change="compareIndexOn = ($event.target as HTMLInputElement).checked"
        />
        大盘
      </label>
      <select
        class="input compare-select"
        :value="compareIndexCode"
        :disabled="!compareIndexOn"
        @change="compareIndexCode = ($event.target as HTMLSelectElement).value"
      >
        <option v-for="idx in INDEX_OPTIONS" :key="idx.code" :value="idx.code">{{ idx.name }}</option>
      </select>
      <label class="overlay-check">
        <input
          type="checkbox"
          :checked="compareThemeOn"
          @change="compareThemeOn = ($event.target as HTMLInputElement).checked"
        />
        板块
      </label>
      <select
        v-if="themeOptions.length"
        class="input compare-select"
        :value="compareTheme"
        :disabled="!compareThemeOn"
        @change="compareTheme = ($event.target as HTMLSelectElement).value"
      >
        <option value="">选择板块</option>
        <option v-for="name in themeOptions" :key="name" :value="name">{{ name }}</option>
      </select>
      <input
        v-else
        class="input compare-input"
        :value="compareTheme"
        :disabled="!compareThemeOn"
        placeholder="输入板块名称"
        @input="compareTheme = ($event.target as HTMLInputElement).value"
      />
      <span class="compare-divider"></span>
      <input
        class="input compare-input"
        :value="compareInput"
        placeholder="个股 6 位代码"
        @input="compareInput = ($event.target as HTMLInputElement).value"
        @keydown.enter.prevent="addCompareCode"
      />
      <button class="btn btn-sm" @click="addCompareCode">叠加个股</button>
      <span class="compare-chip" v-for="code in compareCodes" :key="code">
        {{ code }}
        <button class="compare-chip-x" title="移除" @click="removeCompareCode(code)">×</button>
      </span>
      <button class="btn btn-sm" @click="loadCompare" :disabled="compareLoading">
        {{ compareLoading ? '刷新中…' : '刷新' }}
      </button>
      <span class="tiny down" v-if="compareError">{{ compareError }}</span>
      <span class="tiny muted" v-else>
        区间与上方 K 线一致：{{ bars.start || '-' }} ~ {{ bars.end || '-' }}
      </span>
    </div>
  </div>
</template>

<style scoped lang="less">
.terminal-compare {
  flex: 0 0 auto; display: flex; flex-direction: column; min-height: 0;
  border-top: 1px solid var(--border); background: rgba(8, 15, 28, 0.72);
}
.compare-controls {
  flex: 0 0 auto; display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
  padding: 6px 12px; border-bottom: 1px solid rgba(148, 163, 184, 0.14);
}
.compare-title { color: #c4b5fd; font-size: 11px; font-weight: 800; letter-spacing: 0.5px; }
.overlay-check {
  display: inline-flex; align-items: center; gap: 4px; color: #93a4bd;
  font-size: 11px; cursor: pointer; user-select: none;
  input { accent-color: #38bdf8; }
}
.compare-select { width: 108px; padding: 5px 7px; font-size: 12px; }
.compare-input { width: 120px; padding: 5px 9px; font-size: 12px; }
.compare-divider { width: 1px; height: 16px; background: rgba(148, 163, 184, 0.24); }
.compare-chip {
  display: inline-flex; align-items: center; gap: 4px; padding: 2px 7px; border-radius: 6px;
  border: 1px solid rgba(56, 189, 248, 0.28); background: rgba(56, 189, 248, 0.10);
  color: #bae6fd; font-size: 11px; .tabular-nums();
}
.compare-chip-x {
  border: 0; background: transparent; color: #93a4bd; cursor: pointer;
  font-size: 12px; line-height: 1; padding: 0 2px; font-family: inherit;
  &:hover { color: #fecaca; }
}

@media (max-width: 900px) {
  .terminal-compare { flex-basis: auto; }
  .compare-input { width: 100px; }
}
</style>
