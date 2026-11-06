<script setup lang="ts">
import { num } from '../../../format'

withDefaults(
  defineProps<{
    open?: boolean
    trade?: any
    account?: any
    availableShares?: number
    amount?: number
    feeBreakdown?: any
    cashAfter?: number
  }>(),
  {
    open: false,
    trade: () => ({}),
    account: () => ({}),
    availableShares: 0,
    amount: 0,
    feeBreakdown: () => ({ commission: 0, transfer: 0, stamp: 0, total: 0 }),
    cashAfter: 0
  }
)

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'update:price', value: number): void
  (e: 'update:shares', value: string): void
  (e: 'fraction', ratio: number): void
  (e: 'submit'): void
}>()
</script>

<template>
  <div class="trade-dialog-backdrop" v-if="open" @click="emit('close')"></div>
  <div class="trade-dialog" v-if="open" role="dialog" aria-modal="true">
    <div class="trade-dialog-head">
      <div class="trade-dialog-title">
        <span class="trade-side-label" :class="trade.side === 'buy' ? 'up' : 'down'">
          {{ trade.side === 'buy' ? '买入' : '卖出' }}
        </span>
        <span class="mono tiny muted">{{ trade.code }}</span>
        <span class="strong">{{ trade.name }}</span>
      </div>
      <button class="btn btn-sm" :disabled="trade.busy" @click="emit('close')">关闭</button>
    </div>
    <div class="trade-dialog-body">
      <div class="trade-fields">
        <div class="field">
          <label>价格</label>
          <input
            class="input"
            type="number"
            step="0.01"
            min="0.01"
            :value="trade.price"
            @input="emit('update:price', Number(($event.target as HTMLInputElement).value))"
          />
        </div>
        <div class="field">
          <label>股数</label>
          <input
            class="input"
            type="number"
            min="1"
            :step="trade.side === 'buy' ? 100 : 1"
            :value="trade.shares"
            @input="emit('update:shares', ($event.target as HTMLInputElement).value)"
          />
        </div>
      </div>
      <div class="trade-quick">
        <button class="btn btn-sm" @click="emit('fraction', 0.25)">1/4</button>
        <button class="btn btn-sm" @click="emit('fraction', 1 / 3)">1/3</button>
        <button class="btn btn-sm" @click="emit('fraction', 0.5)">1/2</button>
        <button class="btn btn-sm" @click="emit('fraction', 1)">全部</button>
      </div>
      <div class="trade-info">
        <span>可用现金 <b>{{ num(account.cash, 2) }}</b></span>
        <span>可卖股数 <b>{{ num(availableShares) }}</b></span>
      </div>
      <div class="trade-info">
        <span>预估金额 <b>{{ num(amount, 2) }}</b></span>
        <span>预估费用 <b>{{ num(feeBreakdown.total, 2) }}</b></span>
      </div>
      <div class="trade-info">
        <span>
          佣金 {{ num(feeBreakdown.commission, 2) }} · 过户
          {{ num(feeBreakdown.transfer, 2) }} · 印花 {{ num(feeBreakdown.stamp, 2) }}
        </span>
      </div>
      <div class="trade-info">
        <span>成交后现金 <b>{{ num(cashAfter, 2) }}</b></span>
      </div>
      <div class="trade-hint tiny muted">买入股数需为 100 的整数倍；卖出不超过可用股数。</div>
      <div class="trade-error" v-if="trade.error">{{ trade.error }}</div>
      <div class="trade-actions">
        <button class="btn" :disabled="trade.busy" @click="emit('close')">取消</button>
        <button class="btn btn-primary" :disabled="trade.busy" @click="emit('submit')">
          {{ trade.busy ? '提交中…' : trade.side === 'buy' ? '确认买入' : '确认卖出' }}
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped lang="less">
.trade-dialog-backdrop {
  position: fixed; inset: 0; z-index: 150; background: rgba(2, 8, 23, 0.68);
}
.trade-dialog {
  position: fixed; z-index: 151; left: 50%; top: 50%; transform: translate(-50%, -50%);
  width: min(430px, 94vw); max-height: 92vh; overflow-y: auto;
  border: 1px solid rgba(148, 163, 184, 0.28); border-radius: 12px;
  background: #0c1526; box-shadow: 0 24px 64px rgba(2, 8, 23, 0.72);
}
.trade-dialog-head {
  position: sticky; top: 0; z-index: 2; .flex-between(); gap: 10px;
  padding: 10px 14px; border-bottom: 1px solid var(--border); background: rgba(15, 23, 42, 0.95);
}
.trade-dialog-title { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.trade-dialog-body { display: flex; flex-direction: column; gap: 10px; padding: 12px 14px 16px; }
.trade-side-label { font-size: 14px; font-weight: 800; letter-spacing: 0.5px; }
.trade-fields { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
.trade-quick {
  display: flex; gap: 6px;
  .btn { flex: 1 1 0; }
}
.trade-info {
  display: flex; align-items: baseline; justify-content: space-between; gap: 10px;
  color: var(--muted); font-size: 11px;
  b { color: var(--text); .tabular-nums(); }
}
.trade-hint { line-height: 1.5; }
.trade-error {
  padding: 6px 9px; border: 1px solid rgba(239, 68, 68, 0.45); border-radius: 6px;
  background: rgba(239, 68, 68, 0.10); color: #fecaca; font-size: 11px;
}
.trade-actions { display: flex; justify-content: flex-end; gap: 8px; }
</style>
