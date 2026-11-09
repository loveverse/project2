<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { api, qs } from '../../../api'
import MainlineTable from './MainlineTable.vue'
import RelationList from './RelationList.vue'
import DragonGrid from './DragonGrid.vue'

const props = withDefaults(
  defineProps<{
    day?: string
    refreshToken?: number
  }>(),
  {
    day: '',
    refreshToken: 0
  }
)

const emit = defineEmits<{
  (e: 'open-stock', code?: string): void
}>()

const mainline = ref<any>({ date: null, regime: null, mainline_theme: null, mainlines: [], dragons: [], relations: [] })
const loading = ref(false)
const error = ref('')
const coreTheme = ref('')
let seq = 0

const mainlineThemes = computed(() =>
  (mainline.value.mainlines || []).map((t: any) => t.theme_name).filter(Boolean)
)
const coreRows = computed(() => {
  const row = (mainline.value.mainlines || []).find((item: any) => item.theme_name === coreTheme.value)
  return row?.core || []
})
const mainlineRelations = computed(() => mainline.value.relations || [])
const sortedMainlines = computed(() => {
  const rows = mainline.value.mainlines || []
  const active = rows.filter((item: any) => !item.ended)
  const ended = rows.filter((item: any) => item.ended)
  return [...active, ...ended]
})

async function load() {
  const current = ++seq
  loading.value = true
  error.value = ''
  try {
    const result = await api.get(`/api/research/mainline${qs({ date: props.day })}`)
    if (current !== seq) return
    mainline.value = result
    if (!mainlineThemes.value.includes(coreTheme.value)) {
      coreTheme.value = mainlineThemes.value[0] || ''
    }
  } catch (e: any) {
    if (current !== seq) return
    mainline.value = { date: null, regime: null, mainline_theme: null, mainlines: [], dragons: [], relations: [] }
    error.value = e?.message || '主线数据加载失败'
  } finally {
    if (current === seq) loading.value = false
  }
}

watch(() => props.day, (value) => {
  if (value) void load()
})
watch(() => props.refreshToken, () => { void load() })

onMounted(() => {
  if (props.day) void load()
})
</script>

<template>
  <div class="panel" style="margin-top:16px">
    <div class="panel-head">
      <div class="panel-title">主线与双龙</div>
      <div class="tiny muted">
        {{ mainline.date || '-' }}
        <span v-if="mainline.regime"> · {{ mainline.regime }}</span>
        <span v-if="mainline.mainline_theme"> · 主线 {{ mainline.mainline_theme }}</span>
        <span v-if="loading"> · 加载中…</span>
        <span v-if="error" style="color:#fecaca"> · {{ error }}</span>
      </div>
    </div>
    <div class="panel-body">
      <MainlineTable
        :mainlines="sortedMainlines"
        :core-rows="coreRows"
        :themes="mainlineThemes"
        :core-theme="coreTheme"
        @select-core-theme="coreTheme = $event"
        @open-stock="emit('open-stock', $event)"
      />

      <div class="mainline-section-head" style="margin-top:14px">
        <span>龙头关系链</span>
        <span class="tiny muted">仅主线内：总龙 → 板块龙 → 补涨龙 → 卡位 / 跟风 / 伴生</span>
      </div>
      <RelationList :relations="mainlineRelations" @open-stock="emit('open-stock', $event)" />

      <div class="mainline-section-head" style="margin-top:14px">
        <span>双龙</span>
        <span class="tiny muted">点击卡片打开股票终端</span>
      </div>
      <DragonGrid :dragons="mainline.dragons || []" @open-stock="emit('open-stock', $event)" />
    </div>
    <div class="panel-foot">
      主线 / 轮动按后端 tier 展示；双龙资金分、板块分、四象限与异动安全垫来自双轴与生命周期特征。
      强负反馈题材置灰并提示只卖不买；监管龙头只作锚定，不进入买入候选。
    </div>
  </div>
</template>

<style scoped lang="less">
.mainline-section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 6px;
  color: #cbd5e1;
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.5px;
}
</style>
