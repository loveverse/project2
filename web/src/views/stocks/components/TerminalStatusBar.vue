<script setup lang="ts">
import { num } from '../../../format'

withDefaults(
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
    minutesError: ''
  }
)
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
</style>
