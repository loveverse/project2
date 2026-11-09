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

function onPrice(value: number | null | undefined) {
  emit('update:price', Number(value) || 0)
}

function onShares(value: number | null | undefined) {
  emit('update:shares', value == null ? '' : String(value))
}

function onVisible(value: boolean) {
  if (!value) emit('close')
}
</script>

<template>
  <el-dialog
    :model-value="open"
    width="430px"
    align-center
    append-to-body
    :close-on-click-modal="false"
    :close-on-press-escape="!trade.busy"
    :show-close="!trade.busy"
    class="trade-dialog-el"
    @update:model-value="onVisible"
  >
    <template #header>
      <div class="trade-dialog-title">
        <span class="trade-side-label" :class="trade.side === 'buy' ? 'up' : 'down'">
          {{ trade.side === 'buy' ? '买入' : '卖出' }}
        </span>
        <span class="mono tiny muted">{{ trade.code }}</span>
        <span class="strong">{{ trade.name }}</span>
      </div>
    </template>

    <div class="trade-dialog-body">
      <el-form label-position="top" class="trade-form" @submit.prevent>
        <div class="trade-fields">
          <el-form-item label="价格">
            <el-input-number
              :model-value="trade.price"
              :min="0.01"
              :step="0.01"
              :precision="2"
              controls-position="right"
              @update:model-value="onPrice"
            />
          </el-form-item>
          <el-form-item label="股数">
            <el-input-number
              :model-value="trade.shares === '' ? undefined : Number(trade.shares)"
              :min="trade.side === 'buy' ? 100 : 1"
              :step="trade.side === 'buy' ? 100 : 1"
              :precision="0"
              controls-position="right"
              @update:model-value="onShares"
            />
          </el-form-item>
        </div>
      </el-form>

      <div class="trade-quick">
        <el-button size="small" @click="emit('fraction', 0.25)">1/4</el-button>
        <el-button size="small" @click="emit('fraction', 1 / 3)">1/3</el-button>
        <el-button size="small" @click="emit('fraction', 0.5)">1/2</el-button>
        <el-button size="small" @click="emit('fraction', 1)">全部</el-button>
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

      <el-alert
        v-if="trade.error"
        :title="trade.error"
        type="error"
        :closable="false"
        show-icon
        class="trade-error"
      />
    </div>

    <template #footer>
      <div class="trade-actions">
        <el-button :disabled="trade.busy" @click="emit('close')">取消</el-button>
        <el-button type="primary" :loading="trade.busy" @click="emit('submit')">
          {{ trade.busy ? '提交中…' : trade.side === 'buy' ? '确认买入' : '确认卖出' }}
        </el-button>
      </div>
    </template>
  </el-dialog>
</template>

<style scoped lang="less">
.trade-dialog-title { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.trade-dialog-body { display: flex; flex-direction: column; gap: 10px; }
.trade-side-label { font-size: 14px; font-weight: 800; letter-spacing: 0.5px; }
.trade-fields { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }

.trade-form :deep(.el-form-item) {
  margin-bottom: 0;
}
.trade-form :deep(.el-input-number) {
  width: 100%;
}

.trade-quick {
  display: flex; gap: 6px;
  :deep(.el-button) { flex: 1 1 0; margin-left: 0; }
}
.trade-info {
  display: flex; align-items: baseline; justify-content: space-between; gap: 10px;
  color: var(--muted); font-size: 11px;
  b { color: var(--text); .tabular-nums(); }
}
.trade-hint { line-height: 1.5; }
.trade-error { margin-top: 2px; }
.trade-actions { display: flex; justify-content: flex-end; gap: 8px; }
</style>
