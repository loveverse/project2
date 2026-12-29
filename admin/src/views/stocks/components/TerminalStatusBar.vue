<script setup lang="ts">
import { computed } from 'vue'
import { num } from '../../../format'

const props = withDefaults(
  defineProps<{
    selected?: any
    profile?: any
    chartMode?: string
    rows?: any[]
    bars?: any
    barsAdjustLabel?: string
    chan?: any
    chanLoading?: boolean
    showChan?: boolean
    strokes?: any[]
    segments?: any[]
    zhongshu?: any[]
    signals?: any[]
    chanError?: string
    adjustWarning?: string
    timeshareData?: any
    timeshareFallback?: boolean
    intradayBars?: any[]
    intradayBarsDate?: string
    timeshareLoading?: boolean
    timeshareError?: string
    intradayBarsError?: string
    minutesData?: any
    minutePeriod?: number
    minuteRows?: any[]
    minutesLoading?: boolean
    minutesError?: string
    deviation?: any
  }>(),
  {
    selected: null,
    profile: null,
    chartMode: 'daily',
    rows: () => [],
    bars: () => ({}),
    barsAdjustLabel: '',
    chan: () => ({}),
    chanLoading: false,
    showChan: true,
    strokes: () => [],
    segments: () => [],
    zhongshu: () => [],
    signals: () => [],
    chanError: '',
    adjustWarning: '',
    timeshareData: () => ({}),
    timeshareFallback: false,
    intradayBars: () => [],
    intradayBarsDate: '',
    timeshareLoading: false,
    timeshareError: '',
    intradayBarsError: '',
    minutesData: () => ({}),
    minutePeriod: 0,
    minuteRows: () => [],
    minutesLoading: false,
    minutesError: '',
    deviation: null
  }
)

// profile 缺失监管/周期对象时整块不渲染
const regulation = computed(() => props.profile?.regulation || null)
const cycle = computed(() => props.profile?.cycle || null)
const deviationLatest = computed(() => props.deviation?.latest || null)
const deviationSimulation = computed(() => props.deviation?.simulation || null)
const deviationBenchmark = computed(() => props.deviation?.benchmark || null)
const regulationTitle = computed(() => {
  const info = regulation.value || {}
  const parts: string[] = []
  if (info.reg_reason) parts.push(`原因 ${info.reg_reason}`)
  if (info.monitor_until) parts.push(`监控至 ${info.monitor_until}`)
  if (info.black_room_until) parts.push(`重点监控至 ${info.black_room_until}`)
  if (info.anchor_health) parts.push(`锚定 ${info.anchor_health}`)
  parts.push('进监管只锚定不交易，监管期间 2-3 个跌停属正常')
  return parts.join(' · ')
})
</script>

<template>
  <div class="terminal-status">
    <span v-if="!selected" class="muted">未选择股票</span>
    <template v-else-if="profile">
      <template v-if="chartMode === 'daily'">
        <span>区间 {{ bars.start || '-' }} ~ {{ bars.end || '-' }}</span>
        <span class="muted">默认展示近 60 根，拖动底部滑块查看更早</span>
        <span>复权口径 {{ barsAdjustLabel }}</span>
        <span>K线 {{ rows.length }} 根（2023 起 {{ num(chan.bar_count) || rows.length }} 根）</span>
        <span v-if="chanLoading">缠论计算中…</span>
        <template v-else-if="showChan">
          <span>
            2023 起：笔 {{ strokes.length }} / 段 {{ segments.length }} / 中枢
            {{ zhongshu.length }} / 信号 {{ signals.length }}
          </span>
          <span v-if="!segments.length && !chanError && rows.length" class="muted">
            当前区间未识别到有效波段
          </span>
        </template>
        <span v-if="chanError" class="down">{{ chanError }}</span>
        <span v-if="bars.factor_missing" class="down">缺因子 {{ num(bars.factor_missing) }} 天</span>
        <span v-if="adjustWarning" style="color: #fde68a">{{ adjustWarning }}</span>
      </template>
      <template v-else-if="chartMode === 'timeshare'">
        <span>分时 {{ timeshareData?.date || '-' }}</span>
        <span>
          数据源 {{ timeshareFallback ? '盘中3分钟回退' : '真实1分钟' }}
        </span>
        <span v-if="timeshareFallback">3 分钟 K {{ intradayBars.length }} 根 · {{ intradayBarsDate || '-' }}</span>
        <span v-else>1 分钟 K {{ (timeshareData?.bars || []).length }} 根</span>
        <span v-if="timeshareLoading">分时加载中…</span>
        <span v-if="timeshareFallback" style="color: #fde68a">数据源不可用，已回退盘中3分钟快照</span>
        <span v-if="timeshareData?.reason" class="muted">{{ timeshareData.reason }}</span>
        <span v-if="timeshareError" class="down">{{ timeshareError }}</span>
        <span v-if="intradayBarsError" class="down">{{ intradayBarsError }}</span>
      </template>
      <template v-else>
        <span>分钟 {{ minutesData?.date || '-' }} · {{ minutePeriod }} 分钟</span>
        <span>数据源 {{ minutesData?.source === 'akshare' ? '真实分钟' : '缓存' }}</span>
        <span>K线 {{ minuteRows.length }} 根</span>
        <span v-if="minutesLoading">分钟 K 加载中…</span>
        <span v-if="minutesData?.reason" class="muted">{{ minutesData.reason }}</span>
        <span v-if="minutesError" class="down">{{ minutesError }}</span>
      </template>
      <template v-if="regulation && regulation.reg_state">
        <span class="reg-flag" :class="{ 'reg-blackroom': regulation.is_black_room }" :title="regulationTitle">
          监管 {{ regulation.reg_state }}
        </span>
        <span v-if="regulation.is_black_room" class="reg-flag reg-blackroom" :title="regulationTitle">重点监控</span>
        <span v-if="regulation.is_black_room && regulation.trade_forbidden" class="reg-flag reg-blackroom">仅锚定</span>
        <span v-if="regulation.monitor_until">监控至 {{ regulation.monitor_until }}</span>
        <span v-if="regulation.next_zt_severe && !deviationLatest" class="zt-severe-flag" :title="regulation.next_zt_reason || '次日涨停将触发严重异动'">
          次日涨停触异动
        </span>
        <span v-if="regulation.next_zt_severe && regulation.next_zt_reason && !deviationLatest" class="zt-severe-reason">
          {{ regulation.next_zt_reason }}
        </span>
        <span v-if="regulation.dev10 != null && !deviationLatest">10日偏离 {{ num(regulation.dev10, 1) }}%</span>
        <span v-if="regulation.dev30 != null && !deviationLatest">30日偏离 {{ num(regulation.dev30, 1) }}%</span>
      </template>
      <template v-if="deviationLatest">
        <span v-if="deviationBenchmark?.name">基准 {{ deviationBenchmark.name }}</span>
        <span v-if="deviationLatest.dev3 != null">3日偏离 {{ num(deviationLatest.dev3, 1) }}%</span>
        <span v-if="deviationLatest.dev10 != null">10日偏离 {{ num(deviationLatest.dev10, 1) }}%</span>
        <span v-if="deviationLatest.dev30 != null">30日偏离 {{ num(deviationLatest.dev30, 1) }}%</span>
        <template v-if="deviationSimulation">
          <span v-if="deviationSimulation.severe" class="zt-severe-flag">T+1触发严重异动</span>
          <span v-else-if="deviationSimulation.severe_down" class="zt-severe-flag down-severe-flag">
            T+1下跌严重异动
          </span>
          <span v-else class="safe-flag">T+1安全</span>
        </template>
      </template>
      <template v-if="cycle && cycle.cycle_peak_boards != null">
        <span>周期峰值 {{ cycle.cycle_peak_boards }}板</span>
        <span v-if="cycle.cycle_zt_count != null">累计涨停 {{ cycle.cycle_zt_count }}</span>
        <span v-if="cycle.cycle_dt_count != null">跌停 {{ cycle.cycle_dt_count }}</span>
        <span v-if="cycle.appear_phase && cycle.appear_phase !== '未出现'">阶段 {{ cycle.appear_phase }}</span>
        <span class="arb-flag" v-if="cycle.is_arbitrage">高波动套利</span>
        <span class="reg-flag reg-blackroom" v-if="cycle.trade_forbidden && !(regulation && regulation.is_black_room)" :title="regulationTitle">仅锚定</span>
      </template>
    </template>
    <span v-else class="muted">加载中…</span>
  </div>
</template>

<style scoped lang="less">
.terminal-status {
  flex: 0 0 auto; display: flex; align-items: center; gap: 12px; flex-wrap: wrap;
  padding: 6px 16px; border-top: 1px solid var(--border);
  background: rgba(10, 17, 32, 0.88); color: var(--muted); font-size: 11px;
}
.reg-flag {
  padding: 1px 7px; border-radius: 999px; font-weight: 700;
  color: #fde68a; background: rgba(245, 158, 11, 0.16);
  border: 1px solid rgba(245, 158, 11, 0.45);
}
.reg-flag.reg-blackroom {
  color: #fecaca; background: rgba(239, 68, 68, 0.2);
  border-color: rgba(239, 68, 68, 0.6);
}
.arb-flag {
  padding: 1px 7px; border-radius: 999px; font-weight: 700;
  color: #fed7aa; background: rgba(249, 115, 22, 0.16);
  border: 1px solid rgba(249, 115, 22, 0.48);
}
.zt-severe-flag {
  padding: 1px 7px; border-radius: 999px; font-weight: 700;
  color: #fff1f2;
  background: linear-gradient(90deg, rgba(239, 68, 68, 0.36), rgba(249, 115, 22, 0.36));
  border: 1px solid rgba(248, 113, 113, 0.85);
}
.zt-severe-reason { color: #fecaca; }
.zt-severe-flag.down-severe-flag {
  color: #ffedd5;
  background: rgba(249, 115, 22, 0.20);
  border-color: rgba(251, 146, 60, 0.7);
}
.safe-flag {
  padding: 1px 7px; border-radius: 999px; font-weight: 700;
  color: #dcfce7; background: rgba(34, 197, 94, 0.16);
  border: 1px solid rgba(34, 197, 94, 0.55);
}
</style>
