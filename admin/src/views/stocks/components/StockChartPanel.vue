<script setup lang="ts">
import EChart from '../../../components/EChart.vue'

withDefaults(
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
    timeshareLoading?: boolean
    timeshareHasData?: boolean
    timeshareOption?: any
    minutesLoading?: boolean
    minutesError?: string
    minuteRows?: any[]
    minutesData?: any
    minuteOption?: any
    verdictSummary?: any
    verdictConfidenceLabel?: string
    chanLoading?: boolean
    chanError?: string
    bars?: any
    profile?: any
    timeshareFallback?: boolean
    intradayBarOption?: any
    timeshareData?: any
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
    timeshareData: () => ({})
  }
)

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
    <div class="verdict-reasons" v-if="verdictSummary">
      <span class="verdict-reason" v-for="(reason, i) in verdictSummary.reasons" :key="i">{{ reason }}</span>
    </div>
    <div class="verdict-disclaimer" v-if="verdictSummary?.disclaimer">{{ verdictSummary.disclaimer }}</div>
  </div>

  <div class="terminal-chart">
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
        <EChart
          :option="chartOption"
          height="100%"
          :reset-key="`${profile?.code || selected?.code || ''}|${rows.length}`"
          @chart-click="emit('chart-click', $event)"
        />
        <div class="terminal-chart-loading" v-if="barsLoading">更新 K 线…</div>
      </template>
    </template>
    <template v-else-if="chartMode === 'timeshare'">
      <template v-if="timeshareFallback">
        <div class="terminal-chart-state" v-if="intradayBarsLoading">
          <div class="loading">盘中 K 加载中…</div>
        </div>
        <div class="terminal-chart-state" v-else-if="!intradayBars.length">
          <div class="empty">数据源不可用，已回退盘中3分钟快照；{{ intradayBarsError || timeshareReason }}</div>
        </div>
        <template v-else>
          <EChart
            :option="intradayBarOption"
            height="100%"
            :reset-key="`fallback|${profile?.code || selected?.code || ''}|${intradayBars.length}`"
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
      <div class="terminal-chart-state" v-if="minutesLoading">
        <div class="loading">分钟 K 加载中…</div>
      </div>
      <div class="terminal-chart-state" v-else-if="minutesError">
        <div class="error-box" style="margin: 0">{{ minutesError }}</div>
      </div>
      <div class="terminal-chart-state" v-else-if="!minuteRows.length">
        <div class="empty">{{ minutesData?.reason || '暂无分钟数据' }}</div>
      </div>
      <EChart
        v-else
        :option="minuteOption"
        height="100%"
        :reset-key="`minutes|${profile?.code || selected?.code || ''}|${chartMode}|${minuteRows.length}`"
      />
    </template>
  </div>
</template>

<style scoped lang="less">
.terminal-chart {
  flex: 1 1 0; min-height: 0; position: relative; padding: 4px 6px 0;
  display: flex; flex-direction: column; overflow: hidden;

  > .chart { flex: 1 1 0; min-height: 0; }
}
.terminal-chart-state {
  position: absolute; inset: 0; z-index: 1;
  display: grid; place-items: center; padding: 16px;

  .error-box { max-width: 460px; }
}
.terminal-chart-loading {
  position: absolute; top: 32px; right: 18px; z-index: 5;
  padding: 3px 8px; border-radius: 6px; font-size: 10px;
  color: #bae6fd; background: rgba(10, 17, 32, 0.78);
  border: 1px solid rgba(56, 189, 248, 0.28);
  pointer-events: none;
}

.terminal-verdict {
  flex: 0 0 auto;
  display: flex; flex-direction: column; gap: 5px;
  min-height: 34px; max-height: 98px; overflow: hidden;
  padding: 6px 16px;
  border-bottom: 1px solid var(--border);
  background: linear-gradient(180deg, rgba(12, 21, 38, 0.92), rgba(10, 17, 32, 0.72));
  font-size: 11px;
}
.verdict-main { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; min-width: 0; line-height: 1.4; }
.verdict-title {
  flex: none; color: #c4b5fd; font-size: 10px; font-weight: 800; letter-spacing: 0.6px;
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
.verdict-reason {
  display: inline-block; max-width: 100%; padding: 1px 7px; border-radius: 5px;
  font-size: 10px; color: #94a3b8; background: rgba(148, 163, 184, 0.08);
  border: 1px solid rgba(148, 163, 184, 0.14);
  .ellipsis();
}
.verdict-disclaimer {
  font-size: 10px; color: #64748b;
  .ellipsis();
}

@media (max-width: 900px) {
  .terminal-verdict { flex-direction: row; align-items: center; flex-wrap: nowrap; padding: 4px 10px; gap: 6px; max-height: none; }
  .verdict-main { flex: 0 1 auto; flex-wrap: nowrap; gap: 6px; overflow: hidden; white-space: nowrap; }
  .verdict-date, .verdict-zhongshu, .verdict-divergence, .verdict-score, .verdict-disclaimer { display: none; }
  .verdict-text { flex: 0 1 auto; }
  .verdict-reasons { flex: 0 1 auto; max-width: 55%; flex-wrap: nowrap; overflow: hidden; }
  .verdict-reason { flex: 0 1 auto; max-width: 50%; }
  .verdict-reason:nth-child(n+3) { display: none; }
}
</style>
