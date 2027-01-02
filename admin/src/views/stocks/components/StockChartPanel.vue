<script setup lang="ts">
import { computed, ref } from 'vue'
import EChart from '../../../components/EChart.vue'
import KlineChart from './KlineChart.vue'
import { MINUTE_VISIBLE_BARS } from '../chart/minute'

const props = withDefaults(
  defineProps<{
    selected?: any
    detailLoading?: boolean
    detailError?: string
    barsError?: string
    rows?: any[]
    barsLoading?: boolean
    chartMode?: string
    chartOption?: any
    intradayBarsLoading?: boolean
    intradayBarsError?: string
    intradayBars?: any[]
    timeshareReason?: string
    timeshareError?: string
    timeshareLoading?: boolean
    timeshareHasData?: boolean
    timeshareOption?: any
    minutesLoading?: boolean
    minutesError?: string
    minuteRows?: any[]
    minutesData?: any
    minuteOption?: any
    loadOlder?: (all: boolean) => Promise<boolean>
    historyLoading?: boolean
    verdictSummary?: any
    verdictConfidenceLabel?: string
    chanLoading?: boolean
    chanError?: string
    bars?: any
    profile?: any
    timeshareFallback?: boolean
    intradayBarOption?: any
    timeshareData?: any
    enableKeyboard?: boolean
  }>(),
  {
    selected: null,
    detailLoading: false,
    detailError: '',
    barsError: '',
    rows: () => [],
    barsLoading: false,
    chartMode: 'daily',
    chartOption: null,
    intradayBarsLoading: false,
    intradayBarsError: '',
    intradayBars: () => [],
    timeshareReason: '',
    timeshareError: '',
    timeshareLoading: false,
    timeshareHasData: false,
    timeshareOption: null,
    minutesLoading: false,
    minutesError: '',
    minuteRows: () => [],
    minutesData: () => ({}),
    minuteOption: null,
    verdictSummary: null,
    verdictConfidenceLabel: '',
    chanLoading: false,
    chanError: '',
    bars: () => ({}),
    profile: null,
    timeshareFallback: false,
    intradayBarOption: null,
    timeshareData: () => ({}),
    enableKeyboard: true
  }
)

const sourceNote = computed(() => {
  const timeshare = props.chartMode === 'timeshare'
  if (props.chartMode === 'daily' || props.detailLoading || props.detailError) return ''
  if (timeshare && props.timeshareFallback) {
    return props.intradayBars.length && props.intradayBarsError ? '快照刷新失败，显示上次数据' : ''
  }
  if (timeshare ? !props.timeshareHasData : !props.minuteRows.length) return ''
  const data = timeshare ? props.timeshareData : props.minutesData
  const error = timeshare ? props.timeshareError : props.minutesError
  return [error && '刷新失败，显示上次数据' + (timeshare ? '' : '（' + error + '）'), data?.reason].filter(Boolean).join(' · ')
})

const reasonsOpen = ref(false)
const emit = defineEmits<{ (e: 'chart-click', params: any): void }>()
</script>

<template>
  <div class="terminal-verdict" v-if="selected && !detailError">
    <div class="verdict-main" v-if="verdictSummary">
      <span class="verdict-title">当日研判</span>
      <span class="verdict-date">{{ verdictSummary.date }}</span>
      <span class="verdict-badge" :class="verdictSummary.bias">{{ verdictSummary.label }}</span>
      <span class="verdict-confidence">置信度 {{ verdictConfidenceLabel }}</span>
      <span class="verdict-text">{{ verdictSummary.trend_label }}</span>
      <span class="verdict-meta verdict-zhongshu">{{ verdictSummary.zhongshu_label }}</span>
      <span class="verdict-meta verdict-divergence">{{ verdictSummary.divergence_label }}</span>
      <span class="verdict-score" v-if="verdictSummary.score">评分 {{ verdictSummary.score }}</span>
      <button v-if="verdictSummary.reasons?.length" class="toggle-reasons" :aria-expanded="reasonsOpen"
        @click="reasonsOpen = !reasonsOpen">{{ reasonsOpen ? '收起理由' : '研判理由' }}</button>
    </div>
    <div class="verdict-main" v-else>
      <span class="verdict-title">当日研判</span>
      <span class="verdict-date" v-if="bars.end">{{ bars.end }}</span>
      <span class="verdict-badge neutral">待研判</span>
      <span class="verdict-text" v-if="chanLoading">缠论计算中…</span>
      <span class="verdict-text" v-else-if="detailLoading || barsLoading">行情加载中…</span>
      <span class="verdict-text down" v-else-if="chanError">{{ chanError }}</span>
      <span class="verdict-text muted" v-else>样本不足，暂无法形成缠论研判</span>
    </div>
    <div class="verdict-reasons" v-if="verdictSummary && reasonsOpen">
      <span class="verdict-reason" v-for="(reason, i) in verdictSummary.reasons" :key="i">{{ reason }}</span>
    </div>
    <div class="verdict-disclaimer" v-if="verdictSummary?.disclaimer">{{ verdictSummary.disclaimer }}</div>
  </div>

  <div class="terminal-chart">
    <div v-if="sourceNote" class="chart-note" role="status">{{ sourceNote }}</div>
    <div class="terminal-chart-state" v-if="!selected">
      <div class="empty">
        <div class="big">⌁</div>
        输入代码 / 名称 / 拼音首字母，选择股票开始查看
      </div>
    </div>
    <div class="terminal-chart-state" v-else-if="detailLoading">
      <div class="loading">加载个股资料…</div>
    </div>
    <div class="terminal-chart-state" v-else-if="detailError">
      <div class="error-box" style="margin: 0">{{ detailError }}</div>
    </div>
    <template v-else-if="chartMode === 'daily'">
      <div class="terminal-chart-state" v-if="barsError">
        <div class="error-box" style="margin: 0">{{ barsError }}</div>
      </div>
      <div class="terminal-chart-state" v-else-if="!rows.length && barsLoading">
        <div class="loading">K 线加载中…</div>
      </div>
      <div class="terminal-chart-state" v-else-if="!rows.length">
        <div class="empty">该区间暂无行情数据。</div>
      </div>
      <template v-else>
        <KlineChart
          :option="chartOption"
          :rows="rows"
          :reset-key="`${profile?.code || selected?.code || ''}|${rows.length}`"
          :default-visible-bars="60"
          :enable-keyboard="enableKeyboard"
          @chart-click="emit('chart-click', $event)"
        />
        <div class="terminal-chart-loading" v-if="barsLoading">更新 K 线…</div>
      </template>
    </template>
    <template v-else-if="chartMode === 'timeshare'">
      <template v-if="timeshareFallback">
        <div class="terminal-chart-state" v-if="intradayBarsLoading && !intradayBars.length">
          <div class="loading">盘中 K 加载中…</div>
        </div>
        <div class="terminal-chart-state" v-else-if="!intradayBars.length">
          <div class="empty">数据源不可用，已回退盘中3分钟快照；{{ intradayBarsError || timeshareReason }}</div>
        </div>
        <template v-else>
          <KlineChart
            :option="intradayBarOption"
            :rows="intradayBars"
            :reset-key="`fallback|${profile?.code || selected?.code || ''}|${intradayBars.length}`"
            :is-minute="true"
            :enable-keyboard="enableKeyboard"
          />
          <div class="terminal-chart-loading">数据源不可用，已回退盘中3分钟快照</div>
        </template>
      </template>
      <div class="terminal-chart-state" v-else-if="!timeshareHasData && !timeshareLoading">
        <div class="empty">{{ timeshareReason }}</div>
      </div>
      <template v-else-if="timeshareHasData">
        <EChart
          :option="timeshareOption"
          height="100%"
          :reset-key="`timeshare|${profile?.code || selected?.code || ''}|${timeshareData?.date || ''}`"
        />
        <div class="terminal-chart-loading" v-if="timeshareLoading">更新分时…</div>
      </template>
      <div class="terminal-chart-state" v-else>
        <div class="loading">分时加载中…</div>
      </div>
    </template>
    <template v-else>
      <div class="terminal-chart-state" v-if="(minutesLoading || historyLoading) && !minuteRows.length">
        <div class="loading">分钟 K 加载中…</div>
      </div>
      <div class="terminal-chart-state" v-else-if="minutesError && !minuteRows.length">
        <div class="error-box" style="margin: 0">{{ minutesError }}</div>
      </div>
      <div class="terminal-chart-state" v-else-if="!minuteRows.length">
        <div class="empty">{{ minutesData?.reason || '暂无分钟数据' }}</div>
      </div>
      <KlineChart
        v-else
        :option="minuteOption"
        :rows="minuteRows"
        :reset-key="`minutes|${profile?.code || selected?.code || ''}|${chartMode}`"
        :load-older="loadOlder"
        :has-older="Boolean(minutesData?.older_date)"
        :history-loading="historyLoading"
        :default-visible-bars="MINUTE_VISIBLE_BARS"
        :is-minute="true"
        :enable-keyboard="enableKeyboard"
      />
    </template>
  </div>
</template>

<style scoped lang="less">
.terminal-chart {
  flex: 1 0 340px; min-height: 340px; position: relative; padding: 4px 6px 0;
  display: flex; flex-direction: column; overflow: hidden;

  > .chart, > .kline-chart { flex: 1 1 0; min-height: 0; }
}
.chart-note { padding: 4px 10px; font-size: 12px; color: #fde68a; }
.terminal-chart-state {
  position: absolute; inset: 0; z-index: 1;
  display: grid; place-items: center; padding: 16px;

  .error-box { max-width: 460px; }
}
.terminal-chart-loading {
  position: absolute; top: 38px; right: 18px; z-index: 5;
  padding: 3px 8px; border-radius: 6px; font-size: 10px;
  color: #bae6fd; background: rgba(10, 17, 32, 0.78);
  border: 1px solid rgba(56, 189, 248, 0.28);
  pointer-events: none;
}

.terminal-verdict {
  flex: 0 0 auto;
  display: flex; flex-direction: column; gap: 5px;
  min-height: 34px;
  padding: 6px 16px;
  border-bottom: 1px solid var(--border);
  background: var(--bg-soft);
  font-size: 12px;
}
.verdict-main { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; min-width: 0; line-height: 1.4; }
.verdict-title {
  flex: none; color: var(--accent); font-size: 12px; font-weight: 800; letter-spacing: 0.6px;
}
.verdict-date { color: var(--muted); .tabular-nums(); }
.verdict-badge {
  flex: none; display: inline-flex; align-items: center;
  padding: 2px 9px; border-radius: 5px; font-size: 11px; font-weight: 800; letter-spacing: 0.4px;
  color: #cbd5e1; background: rgba(148, 163, 184, 0.14); border: 1px solid rgba(148, 163, 184, 0.3);

  &.opportunity { color: #fecaca; background: rgba(239, 68, 68, 0.18); border-color: rgba(239, 68, 68, 0.45); }
  &.risk { color: #bbf7d0; background: rgba(34, 197, 94, 0.16); border-color: rgba(34, 197, 94, 0.42); }
  &.neutral { color: #cbd5e1; background: rgba(148, 163, 184, 0.14); border-color: rgba(148, 163, 184, 0.3); }
}
.verdict-confidence {
  flex: none; padding: 1px 7px; border-radius: 999px; font-size: 10px;
  color: #bae6fd; background: rgba(56, 189, 248, 0.10); border: 1px solid rgba(56, 189, 248, 0.25);
}
.verdict-text { min-width: 0; color: #cbd5e1; overflow: hidden; text-overflow: ellipsis; }
.verdict-meta { color: var(--muted); }
.verdict-score { flex: none; color: #fca5a5; .tabular-nums(); }
.verdict-reasons { display: flex; flex-wrap: wrap; gap: 4px 6px; min-width: 0; }
.verdict-reason { color: #bdcce1; line-height: 1.6; }
.verdict-reason::before { content: '•'; color: var(--accent); margin-right: 5px; }
.verdict-disclaimer { font-size: 11px; color: var(--muted); }
.toggle-reasons { margin-left: auto; color: var(--accent); cursor: pointer; padding: 0; border: 0; background: none; }

@media (max-width: 700px) {
  .terminal-verdict { padding: 8px 12px; }
  .verdict-main { gap: 5px 8px; }
}
</style>
