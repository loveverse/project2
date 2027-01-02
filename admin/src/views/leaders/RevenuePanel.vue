<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { api, qs } from '@/api'
import { money } from '@/format'
import { message, ratio, type Board, type Company, type Leader, type Summary } from './types'

const props = defineProps<{ board: Board; stock: Leader }>()
const emit = defineEmits<{ summary: [summary: Summary] }>()
const company = ref<Company>()
const error = ref('')
const selected = ref(0)
const retry = ref(0)
const report = computed(() => company.value?.reports[selected.value])
const matched = computed(() => {
  const index = report.value?.match.index
  return index == null ? null : report.value?.items[index]
})
const groups = computed(() => {
  const items = report.value?.items.map((item, index) => ({ ...item, index })) ?? []
  return (['product', 'industry'] as const).map(dimension => ({
    name: dimension === 'industry' ? '分行业' : '分产品',
    items: items.filter(item => item.dimension === dimension)
  })).filter(group => group.items.length)
})
const prefix = computed(() => props.stock.code[0] === '6' ? 'SH' : 'SZ')
const reasonLink = computed(() => 'https://emweb.eastmoney.com/PC_HSF10/CoreConception/Index?type=web&code=' + prefix.value + props.stock.code)
const incomeLink = computed(() => 'https://emweb.eastmoney.com/PC_HSF10/NewFinanceAnalysis/Index?type=web&code=' + prefix.value + props.stock.code)

watch([() => props.stock, () => props.board, retry], async (_, __, cleanup) => {
  const controller = new AbortController()
  cleanup(() => controller.abort())
  company.value = undefined
  selected.value = 0
  error.value = ''
  const path = '/api/leaders/business/' + props.stock.code + qs({ theme: props.board.theme_name })
  try {
    const result = await api.get<Company>(path, controller.signal)
    if (controller.signal.aborted) return
    company.value = result
    emit('summary', result.summary)
  } catch (e) {
    if (!controller.signal.aborted) error.value = message(e)
  }
}, { immediate: true })
</script>

<template>
  <section class="revenue" aria-label="主营构成">
    <div class="row title">
      <h3>{{ stock.name }} · 营收构成</h3>
      <select v-if="company?.reports.length" v-model="selected" class="select" aria-label="报告期">
        <option v-for="(period, i) in company.reports" :key="period.report_date" :value="i">
          {{ period.report_date }}{{ i === 0 ? ' · 最新分项' : '' }}
        </option>
      </select>
    </div>
    <div v-if="error" class="note warn" role="alert">{{ error }}
      <button class="btn btn-sm" @click="retry++">重试</button>
    </div>
    <div v-else-if="!company" class="note" role="status">正在核对主营构成与同期营业收入…</div>
    <template v-else>
      <p v-if="company.summary.stale" class="warn">更新失败，沿用 {{ company.fetched_at }} 的数据。
        <button class="btn btn-sm" @click="retry++">重试</button>
      </p>
      <template v-if="report">
        <div v-if="matched && report.match.status === 'matched'" class="match row">
          <div>
            <strong>{{ matched.name }}</strong>
            <p>分项收入 {{ money(matched.revenue) }}元 ÷ 同期营业收入 {{ money(report.total_revenue) }}元</p>
          </div>
          <b>{{ ratio(matched.revenue_pct) }}</b>
        </div>
        <div v-else class="note">
          <strong v-if="matched">「{{ matched.name }}」金额或分母待核，暂不计算占比。</strong>
          <strong v-else-if="report.match.status === 'conflict'">「{{ board.theme_name }}」有多个同名分项，金额不一致。</strong>
          <strong v-else>本期未匹配到「{{ board.theme_name }}」的独立收入分项。</strong>
          <p v-if="report.match.related.length">相关分项仅供核对，无法确定整个板块的业务占比。</p>
          <p v-else>占比未知。下表保留财报原始分项，不能据此认定相关收入为零。</p>
        </div>
        <div class="row caption">
          <span>营业收入 {{ report.total_revenue == null ? '待核' : money(report.total_revenue) + '元' }}</span>
          <span v-if="report.announced_at">公告日 {{ report.announced_at }}</span>
        </div>
        <div v-for="group in groups" :key="group.name" class="breakdown">
          <div class="line labels"><span>{{ group.name }}</span><span>收入（元）</span><span>营收占比</span></div>
          <div v-for="item in group.items" :key="item.index" class="line" :class="{ hit: item.index === report.match.index }">
            <span>
              {{ item.name }}
              <small v-if="report.match.related.includes(item.index)">待核对</small>
              <i v-if="item.revenue_pct != null" :style="{ width: item.revenue_pct + '%' }"></i>
            </span>
            <span :title="item.revenue?.toLocaleString('zh-CN')">{{ money(item.revenue) }}</span>
            <span>{{ ratio(item.revenue_pct) }}</span>
          </div>
        </div>
        <p class="caption">产品与行业可能重复，部分分项含子项或内部抵销，不可直接相加。</p>
      </template>
      <div v-else class="note">暂未取得该公司分产品或分行业数据，无法核实占比。</div>
      <div class="sources">
        <span>东方财富</span>
        <a :href="company.source_url" target="_blank" rel="noreferrer">主营构成 ↗</a>
        <a :href="incomeLink" target="_blank" rel="noreferrer">合并利润表 ↗</a>
      </div>
    </template>
    <section v-if="board.kind === 'concept'" class="reason">
      <div class="row">
        <strong>入选「{{ board.theme_name }}」的依据</strong>
        <a :href="reasonLink" target="_blank" rel="noreferrer">东财核心题材 ↗</a>
      </div>
      <p>{{ stock.concept_reason || '数据源未列明入选理由。' }}</p>
    </section>
  </section>
</template>

<style scoped lang="less">
.revenue { padding: 16px 18px; font-size: 13px; }
.row, .sources { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.title { margin-bottom: 12px; }
h3 { margin: 0; font-size: 15px; }
.select { padding: 5px 8px; font-size: 12px; }
p { margin: 4px 0 0; line-height: 1.65; }
.match, .note { background: var(--bg-soft); padding: 12px; line-height: 1.6; border-radius: 6px; }
.match { background: #102d3a; border-left: 3px solid var(--accent-2); }
.match b { color: var(--accent-2); font: 600 26px 'SFMono-Regular', Consolas, monospace; }
.note strong { font-weight: 500; color: var(--text); }
.caption, .sources, .labels, .note p, .match p { color: var(--muted); font-size: 12px; }
.caption, .sources { margin-top: 12px; }
.sources { justify-content: flex-start; gap: 16px; }
.breakdown { margin-top: 10px; }
.line {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 26% 21%;
  align-items: center;
  text-align: right;
  padding: 9px 8px;
  gap: 4px;
  border-bottom: 1px solid var(--border);
  overflow-wrap: anywhere;
  span:first-child { position: relative; text-align: left; }
  i { position: absolute; bottom: -6px; left: 0; height: 2px; background: #52709c; }
}
.labels { background: var(--panel-2); padding-block: 6px; border-bottom: none; }
.line.hit { color: var(--accent-2); font-weight: 600; }
.hit i { background: var(--accent-2); }
.warn, small { color: var(--warn); }
small { margin-left: 4px; }
.reason { margin-top: 15px; padding-top: 14px; border-top: 1px solid var(--border); }
.reason p { color: var(--muted); overflow-wrap: anywhere; }
.reason a { font-size: 12px; }
@media (max-width: 550px) {
  .revenue { padding: 13px 10px; }
  .line { padding-inline: 4px; font-size: 12px; }
}
</style>
