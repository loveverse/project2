<script setup lang="ts">
import { money, num, pctNum } from '../../../format'
import { hasValue } from '../utils'

withDefaults(
  defineProps<{
    dragons?: any[]
  }>(),
  {
    dragons: () => []
  }
)

const emit = defineEmits<{
  (e: 'open-stock', code?: string): void
}>()

const SCORE_PARTS = [
  { key: 'boards', label: '板高' },
  { key: 'rs', label: '强于板块' },
  { key: 'drive', label: '带动性' },
  { key: 'defense', label: '分歧抗跌' },
  { key: 'support', label: '承接强度' }
]

function scoreParts(parts: any) {
  if (!parts || typeof parts !== 'object') return []
  return SCORE_PARTS
    .filter((part) => hasValue(parts[part.key]))
    .map((part) => ({ ...part, value: Number(parts[part.key]) }))
}

function anchorClass(value?: string) {
  if (value === '健康') return 'success'
  if (value === '监管观察') return 'warn'
  if (value === '强负反馈') return 'danger'
  return 'muted'
}
</script>

<template>
  <div class="dragon-grid" v-if="dragons.length">
    <button v-for="d in dragons" :key="d.code" class="dragon-card" @click="emit('open-stock', d.code)">
      <div class="dragon-card-head">
        <span class="strong dragon-name">{{ d.name || d.code }}</span>
        <span class="mono tiny muted">{{ d.code }}</span>
        <span class="badge" :class="d.dragon_type === '总龙' ? 'danger' : 'info'">{{ d.dragon_type || '龙' }}</span>
      </div>
      <div class="dragon-tags">
        <span class="badge info">{{ d.theme_name || '-' }}</span>
        <span class="badge muted">{{ d.role || '-' }}</span>
        <span class="badge warn">{{ d.state || '-' }}</span>
        <span class="badge success" v-if="d.leader_state && d.leader_state !== d.state">{{ d.leader_state }}</span>
        <span class="badge" v-if="hasValue(d.score)">总龙分 {{ num(d.score, 1) }}</span>
        <span v-if="d.boards" class="badge danger">{{ d.boards }}板</span>
        <span v-if="d.cycle_peak_boards" class="badge danger">周期峰值 {{ d.cycle_peak_boards }}板</span>
        <span class="badge danger" v-if="d.is_black_room || d.reg_state === '重点监控'">
          监管<span v-if="d.reg_state"> · {{ d.reg_state }}</span>
        </span>
        <span class="badge warn" v-if="d.appear_phase && d.appear_phase !== '未出现'">阶段 {{ d.appear_phase }}</span>
        <span class="badge" :class="anchorClass(d.anchor_health)" v-if="d.anchor_health">
          锚定 {{ d.anchor_health }}
        </span>
        <span class="badge danger" v-if="d.trade_forbidden || d.is_black_room" title="监管股只锚定不交易">
          仅锚定
        </span>
        <span class="badge warn" v-if="d.is_arbitrage">高波动套利</span>
      </div>
      <div class="dragon-score-parts" v-if="scoreParts(d.score_parts).length">
        <span class="tiny muted">总龙四要素</span>
        <span v-for="part in scoreParts(d.score_parts)" :key="part.key">
          {{ part.label }} <b>{{ part.value }}</b>
        </span>
      </div>
      <div class="dragon-metrics">
        <span>资金分 <b>{{ num(d.money_score, 1) }}</b></span>
        <span>板块分 <b>{{ num(d.sector_score, 1) }}</b></span>
        <span>四象限 <b>{{ d.quadrant || '-' }}</b></span>
        <span>异动安全垫 <b>{{ hasValue(d.anomaly_headroom) ? pctNum(d.anomaly_headroom) : '无样本' }}</b></span>
        <span v-if="d.first_seal">首封 <b>{{ d.first_seal }}</b></span>
        <span v-if="hasValue(d.seal_amount)">封单 <b>{{ money(d.seal_amount) }}</b></span>
      </div>
      <div class="tiny muted" v-if="d.anomaly_state">异动状态 {{ d.anomaly_state }}</div>
    </button>
  </div>
  <div class="empty" v-else>今日无双龙数据</div>
</template>

<style scoped lang="less">
.dragon-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 10px;
}
.dragon-card {
  display: flex;
  flex-direction: column;
  gap: 7px;
  min-width: 0;
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: rgba(8, 15, 28, 0.42);
  color: var(--text);
  text-align: left;
  cursor: pointer;
  font-family: inherit;
  transition: border-color 0.15s ease, background 0.15s ease;

  &:hover {
    border-color: rgba(56, 189, 248, 0.5);
    background: rgba(56, 189, 248, 0.08);
  }
}
.dragon-card-head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  min-width: 0;
}
.dragon-name {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.dragon-tags { display: flex; flex-wrap: wrap; gap: 5px; }
.dragon-score-parts {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 10px;
  color: var(--muted);
  font-size: 11px;
  font-variant-numeric: tabular-nums;

  b { color: var(--text); font-weight: 700; }
}
.dragon-metrics {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 4px 10px;
  color: var(--muted);
  font-size: 11px;
  font-variant-numeric: tabular-nums;

  b { color: var(--text); font-weight: 700; }
}

@media (max-width: 860px) {
  .dragon-grid { grid-template-columns: 1fr; }
}
</style>
