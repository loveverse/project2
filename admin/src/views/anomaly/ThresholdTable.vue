<script setup lang="ts">
import { ref } from 'vue'
import { trendClass } from '../../format'
import { pct, type Match, type Stock, type Rule } from './monitor'

const props = defineProps<{ items: Match[]; next: boolean; live: boolean }>()
const emit = defineEmits<{ 'open-stock': [stock: { code: string; name: string }] }>()
const expanded = ref('')
function toggle(code: string) {
  expanded.value = expanded.value === code ? '' : code
}
function gap(rule: Rule) {
  if (!rule.reachable) return '超涨停价'
  if (rule.hit) return props.next ? '平盘可达' : '已达线'
  return pct(rule.remaining_pct)
}

// 以昨收为中点，右端为涨停价。用同一比例绘制参考价圆点和触发价刻度。
function position(stock: Stock, price: number) {
  const ratio = (price - stock.preclose) / (stock.limit_price - stock.preclose)
  return Math.max(0, Math.min(100, 50 * (1 + ratio))) + '%'
}
</script>

<template>
  <table aria-label="上涨异动测算">
    <thead>
      <tr>
        <th class="left">股票</th>
        <th aria-sort="ascending">还需涨幅 ↑</th>
        <th>触发价<small>相对昨收</small></th>
        <th>{{ live ? '现价' : '收盘价' }}<small>当日涨幅</small></th>
        <th class="scale"><span>●</span> 参考价　<b>│</b>触发价</th>
        <th class="scale">涨停价</th>
        <th class="left window">触发规则</th>
        <th class="benchmark">基准指数</th>
      </tr>
    </thead>
    <tbody v-for="{ stock, rule } in items" :key="stock.code">
      <tr class="quote" :class="{ active: expanded === stock.code }" @click="toggle(stock.code)">
        <td class="left">
          <div class="identity">
            <button class="chevron" :aria-label="'查看' + (stock.name || stock.code) + '测算明细'"
              :aria-expanded="expanded === stock.code" @click.stop="toggle(stock.code)">
              <svg width="14" height="14" viewBox="0 0 16 16" fill="none" aria-hidden="true">
                <path d="M5 3L10 8 5 13" stroke="currentColor" stroke-width="1.8" />
              </svg>
            </button>
            <button class="name" :title="'打开' + stock.code + '个股行情'"
              @click.stop="emit('open-stock', { code: stock.code, name: stock.name })">
              {{ stock.name || stock.code }}
              <small>{{ stock.code }} <span class="board">{{ stock.board_label }}</span></small>
            </button>
          </div>
        </td>
        <td>
          <strong :class="{ reached: rule.hit, muted: !rule.reachable }">{{ gap(rule) }}</strong>
          <small class="compact" :class="{ severe: rule.kind !== 'normal' }">{{ rule.label }}</small>
        </td>
        <td><b>{{ rule.trigger_price.toFixed(2) }}</b><small>{{ pct(rule.trigger_pct) }}</small></td>
        <td>{{ stock.price.toFixed(2) }}<small :class="trendClass(stock.pct_chg)">{{ pct(stock.pct_chg) }}</small></td>
        <td class="scale">
          <div v-if="rule.reachable" class="axis" :title="'中点为昨收 ' + stock.preclose.toFixed(2) + '，右端为涨停价'">
            <i :style="{ left: position(stock, rule.trigger_price) }" />
            <span :style="{ left: position(stock, stock.price) }" />
          </div>
          <span v-else class="muted">—</span>
        </td>
        <td class="scale">{{ stock.limit_price.toFixed(2) }}</td>
        <td class="left window" :class="{ severe: rule.kind !== 'normal' }">
          {{ rule.label }}
          <small>偏离 {{ pct(rule.deviation) }} / {{ rule.threshold }}%</small>
        </td>
        <td class="benchmark">{{ stock.benchmark }}<small :class="trendClass(stock.index_pct)">{{ pct(stock.index_pct) }}</small></td>
      </tr>
      <tr v-if="expanded === stock.code" class="details">
        <td colspan="8">
          <div class="facts">
            <b>{{ stock.board_label }}</b>
            <span>{{ stock.benchmark }} {{ pct(stock.index_pct) }}</span>
            <span>测算日昨收 {{ stock.preclose.toFixed(2) }}</span>
            <span>涨停价 {{ stock.limit_price.toFixed(2) }}</span>
            <span>前 9 个交易日上涨异动约 {{ stock.events }} 次</span>
          </div>
          <table :aria-label="stock.code + '各规则触发价'">
            <thead>
              <tr>
                <th class="left">规则 / 区间</th>
                <th>偏离 / 阈值</th>
                <th>触发价</th>
                <th>还需涨幅</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="item in stock.rules" :key="item.kind" :class="{ muted: !item.reachable }">
                <td class="left">{{ item.label }}<small>取 {{ item.days }} 个交易日</small></td>
                <td>{{ pct(item.deviation) }}<small>≥ {{ item.threshold }}%</small></td>
                <td>{{ item.trigger_price.toFixed(2) }}<small>{{ pct(item.trigger_pct) }}</small></td>
                <td :class="{ reached: item.hit }">{{ gap(item) }}</td>
              </tr>
            </tbody>
          </table>
        </td>
      </tr>
    </tbody>
  </table>
</template>

<style scoped lang="less">
table {
  width: 100%;
  border-spacing: 0;
  background: var(--panel);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  font-size: 13px;
  line-height: 1.4;
}
th, td { text-align: right; padding: 8px clamp(8px, 1.2vw, 20px); }
.left { text-align: left; }
th {
  background: var(--bg-soft); color: var(--muted); font-weight: 500; font-size: 12px;
  position: sticky; top: 0; z-index: 1;
  &:first-child { border-top-left-radius: var(--radius); }
  &:last-child { border-top-right-radius: var(--radius); }
}
td { border-top: 1px solid var(--border); }
small { display: block; font-size: 12px; font-weight: 400; }
small:not(.up, .down, .severe) { color: var(--muted); }
.quote {
  cursor: pointer;
  &:hover { background: var(--panel-2); }
  &.active { background: var(--selected); }
}
.identity { display: flex; align-items: center; }
button { padding: 0; border: none; background: none; cursor: pointer; text-align: left; }
.chevron {
  padding: 9px 7px 9px 0; display: flex; color: var(--muted);
  &[aria-expanded=true] svg { transform: rotate(90deg); }
}
.name { font-size: 14px; font-weight: 600; }
button:hover { color: var(--accent); }
.board { margin-left: 5px; }
strong { font-size: 16px; color: var(--accent-2); }
strong.muted { color: var(--muted); font-size: 13px; }
.reached { color: var(--up); }
.severe { color: var(--warn); }
.scale {
  &:first-of-type { white-space: nowrap; }
  &:nth-child(5) { width: 16%; min-width: 150px; text-align: center; }
}
th.scale span { color: var(--accent-2); }
th.scale b { color: var(--warn); }
.axis {
  position: relative;
  height: 2px;
  background: var(--border);
  &::before, &::after, span, i {
    position: absolute;
    content: '';
    top: 50%;
    transform: translate(-50%, -50%);
  }
  &::before, &::after { height: 8px; width: 1px; background: var(--muted); }
  &::before { left: 50%; }
  &::after { right: -1px; }
  span { width: 8px; height: 8px; border-radius: 50%; background: var(--accent-2); }
  i { height: 16px; width: 2px; background: var(--warn); }
}
.details > td { padding: 12px 4%; background: var(--bg-soft); }
.facts { display: flex; flex-wrap: wrap; gap: 6px 18px; color: var(--muted); font-size: 12px; margin-bottom: 10px; }
.details table { background: var(--bg-soft); }
.details th { position: static; }
.compact { display: none; }
@media (max-width: 1030px) {
  .scale { display: none; }
}
@media (max-width: 770px) {
  .benchmark, .board { display: none; }
}
@media (max-width: 600px) {
  .window { display: none; }
  .compact { display: block; }
  th, td { padding: 8px 4px; }
  th:last-child, td:last-child, .quote td:nth-child(4), thead th:nth-child(4) { padding-right: 8px; }
  .details > td { padding: 10px 4px; }
  .chevron { padding-right: 2px; }
  .name { font-size: 13px; }
  .facts { padding: 0 4px; gap: 4px 10px; }
  .details table, small { font-size: 11px; }
  strong { font-size: 14px; }
}
</style>
