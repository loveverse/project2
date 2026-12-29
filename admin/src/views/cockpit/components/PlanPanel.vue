<script setup lang="ts">
import { actionClass, actionLabel, gradeClass, num, pct, pctNum, strategyLabel } from '../../../format'

withDefaults(
  defineProps<{
    plan?: any
    planTab?: 'core' | 'alt' | 'watch'
    candidates?: any[]
    risk?: any
    adviceTop?: any[]
  }>(),
  {
    plan: () => ({}),
    planTab: 'core',
    candidates: () => [],
    risk: () => ({}),
    adviceTop: () => []
  }
)

const emit = defineEmits<{
  (e: 'select-plan-tab', tab: 'core' | 'alt' | 'watch'): void
}>()

function entryLabel(mode?: string) {
  if (mode === 'limit_seal') return '打板'
  if (mode === 'auction') return '竞价'
  if (mode === 'open') return '低吸'
  return '不可买'
}

function entryClass(mode?: string) {
  if (mode === 'limit_seal') return 'badge danger'
  if (mode === 'auction') return 'badge warn'
  if (mode === 'open') return 'badge success'
  return 'badge muted'
}
</script>

<template>
  <div style="margin-top:16px">
    <div class="panel">
      <div class="panel-head">
        <div class="panel-title">次日候选（收盘后计划）</div>
        <span class="badge warn" v-if="plan.weak_market">
          弱市试错 · 总仓≤{{ pct(plan.position_cap) }} · 单票≤{{ pct(plan.single_cap) }}
        </span>
        <div class="tabs">
          <button class="tab" :class="{ active: planTab === 'core' }" @click="emit('select-plan-tab', 'core')">核心 {{ plan.summary?.core || 0 }}</button>
          <button class="tab" :class="{ active: planTab === 'alt' }" @click="emit('select-plan-tab', 'alt')">备选 {{ plan.summary?.alt || 0 }}</button>
          <button class="tab" :class="{ active: planTab === 'watch' }" @click="emit('select-plan-tab', 'watch')">观察 {{ plan.summary?.watch || 0 }}</button>
        </div>
      </div>
      <div class="panel-body tight">
        <div class="error-box" v-if="plan.forbidden" style="margin:8px">{{ plan.forbidden_reason }}</div>
        <div class="scroll-x">
          <table class="tbl" v-if="candidates.length">
            <thead>
              <tr>
                <th>代码</th><th>名称</th><th>等级</th><th class="num">评分</th><th>题材</th><th>策略</th>
                <th>买点</th><th>触发区间</th><th class="num">股数</th><th>竞价</th>
                <th>买入条件</th><th class="num">参考</th><th class="num">止损</th><th class="num">目标</th><th>理由</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="c in candidates" :key="c.code">
                <td class="mono nowrap">{{ c.code }}</td>
                <td class="nowrap">{{ c.name }}</td>
                <td><span :class="gradeClass(c.grade)">{{ c.grade }}</span></td>
                <td class="num strong">{{ num(c.score, 1) }}</td>
                <td class="nowrap">{{ c.theme || '-' }}</td>
                <td class="nowrap tiny muted">{{ (c.strategies || []).map(strategyLabel).join(' / ') }}</td>
                <td><span :class="entryClass(c.entry_mode)">{{ entryLabel(c.entry_mode) }}</span></td>
                <td class="tiny nowrap">{{ num(c.trigger_low, 2) }} ~ {{ num(c.trigger_high, 2) }}</td>
                <td class="num">{{ num(c.shares) }}</td>
                <td class="tiny nowrap">
                  {{ actionLabel(c.auction_action || 'pending') }}
                  <span class="muted" v-if="c.auction_pct !== undefined && c.auction_pct !== null"> {{ pctNum(c.auction_pct) }}</span>
                </td>
                <td class="tiny">{{ c.buy_condition || '-' }}</td>
                <td class="num">{{ num(c.ref_price, 2) }}</td>
                <td class="num down">{{ num(c.stop_price, 2) }}</td>
                <td class="num up">{{ num(c.target_price, 2) }}</td>
                <td class="tiny muted" style="max-width:260px">{{ (c.reasons || []).join('；') }}</td>
              </tr>
            </tbody>
          </table>
          <div class="empty" v-else>
            {{ plan.block_reason || '当前分组暂无候选' }}
          </div>
        </div>
      </div>
      <div class="panel-foot">
        计划 {{ plan.date || '-' }} · 竞价日 {{ plan.auction_date || '-' }} · 共 {{ plan.summary?.count || 0 }} 只 · 最高分 {{ num(plan.summary?.max_score, 1) }} · 股数与预算在持仓页生成
      </div>
    </div>

    <div class="panel">
      <div class="panel-head">
        <div class="panel-title">持仓建议摘要</div>
        <span class="badge info">{{ risk.available ? '已导入持仓' : '未导入' }}</span>
      </div>
      <div class="panel-body">
        <div class="empty" v-if="!adviceTop.length">
          {{ risk.available ? '当前无紧急建议' : '请先在持仓页粘贴/导入券商持仓，系统会给出 HOLD/ADD/REDUCE/EXIT/STOP 与目标股数。' }}
        </div>
        <div class="advice-list" v-else>
          <div v-for="a in adviceTop" :key="a.code" class="advice-item">
            <span :class="actionClass(a.action)">{{ actionLabel(a.action) }}</span>
            <div class="grow">
              <div class="name">{{ a.code }} {{ a.name }}</div>
              <div class="reason">{{ a.reason }} · 当前权重 {{ pct(a.current_weight) }} → 目标 {{ a.target_shares }} 股</div>
            </div>
            <span class="tiny muted">止损 {{ num(a.stop_price, 2) }}</span>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
