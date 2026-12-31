<script setup lang="ts">
import { formatMonthDay, formatTime, money, num, pct, signed, trendClass } from '../../../format'

withDefaults(
  defineProps<{
    open?: boolean
    account?: any
    positionLoading?: boolean
    positionError?: string
    positionRows?: any[]
    tradesLoading?: boolean
    tradesError?: string
    tradeRows?: any[]
    settingsCash?: string | number
    settingsDirty?: boolean
    settingsBusy?: boolean
    settingsError?: string
    importBusy?: boolean
    tradeNote?: string
  }>(),
  {
    open: false,
    account: () => ({}),
    positionLoading: false,
    positionError: '',
    positionRows: () => [],
    tradesLoading: false,
    tradesError: '',
    tradeRows: () => [],
    settingsCash: '',
    settingsDirty: false,
    settingsBusy: false,
    settingsError: '',
    importBusy: false,
    tradeNote: ''
  }
)

function tradeTime(trade: any) {
  return formatTime(trade?.ts, '') || formatMonthDay(trade?.trade_date)
}

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'refresh'): void
  (e: 'select-stock', row: any): void
  (e: 'sell', position: any): void
  (e: 'delete-trade', trade: any): void
  (e: 'update:settingsCash', value: string): void
  (e: 'save-settings'): void
  (e: 'import-snapshot'): void
  (e: 'update:settingsDirty', value: boolean): void
}>()

function onCashInput(value: number | null | undefined) {
  emit('update:settingsCash', value == null ? '' : String(value))
  emit('update:settingsDirty', true)
}
</script>

<template>
  <div class="side-backdrop" v-if="open" @click="emit('close')"></div>
  <aside class="terminal-side position-sidebar" v-if="open">
    <div class="terminal-side-head">
      <div class="panel-title">持仓</div>
      <div class="terminal-side-tools">
        <span class="tiny muted" v-if="account.trade_date">{{ account.trade_date }}</span>
        <button class="btn btn-sm" :disabled="positionLoading" @click="emit('refresh')">
          {{ positionLoading ? '刷新中…' : '刷新' }}
        </button>
        <button class="btn btn-sm terminal-side-close" title="收起持仓" @click="emit('close')">×</button>
      </div>
    </div>

    <div class="position-summary">
      <div class="position-stat">
        <span class="k">总资产</span>
        <span class="v">{{ num(account.total_equity, 2) }}</span>
      </div>
      <div class="position-stat">
        <span class="k">可用现金</span>
        <span class="v">{{ num(account.cash, 2) }}</span>
      </div>
      <div class="position-stat">
        <span class="k">持仓市值</span>
        <span class="v">{{ num(account.market_value, 2) }}</span>
      </div>
      <div class="position-stat">
        <span class="k">浮动盈亏</span>
        <span class="v" :class="trendClass(account.float_pnl)">{{ signed(account.float_pnl) }}</span>
      </div>
      <div class="position-stat">
        <span class="k">已实现盈亏</span>
        <span class="v" :class="trendClass(account.realized_pnl)">{{ signed(account.realized_pnl) }}</span>
      </div>
      <div class="position-stat">
        <span class="k">今日盈亏</span>
        <span class="v" :class="trendClass(account.today_pnl)">{{ signed(account.today_pnl) }}</span>
      </div>
    </div>
    <div class="position-ratio">总仓位 {{ pct(account.gross_exposure) }}</div>
    <div class="position-warnings" v-if="(account.warnings || []).length">
      <span class="tiny" v-for="(warning, i) in account.warnings" :key="i">{{ warning }}</span>
    </div>

    <div class="position-body">
      <div class="error-box" v-if="positionError">{{ positionError }}</div>
      <div class="loading" v-if="positionLoading && !positionRows.length">持仓加载中…</div>
      <div class="empty position-empty" v-else-if="!positionRows.length && !positionError">
        暂无持仓，可在行情条或今日强势中买入
      </div>
      <div
        class="position-row"
        v-for="pos in positionRows"
        :key="pos.code"
        @click="emit('select-stock', { code: pos.code, name: pos.name })"
      >
        <div class="position-row-head">
          <span class="position-name">{{ pos.name }}</span>
          <span class="mono tiny muted">{{ pos.code }}</span>
          <span class="tiny muted position-weight">占 {{ pct(pos.weight) }}</span>
          <button
            class="btn btn-sm btn-danger position-sell-btn"
            @click.stop="emit('sell', pos)"
          >
            卖出
          </button>
        </div>
        <div class="position-row-line">
          <span>股数 {{ num(pos.shares) }} / 可用 {{ num(pos.available_shares) }}</span>
          <span>成本 {{ num(pos.avg_cost, 2) }}</span>
          <span>现价 {{ num(pos.last_price, 2) }}</span>
        </div>
        <div class="position-row-line">
          <span>市值 {{ money(pos.market_value) }}</span>
          <span :class="trendClass(pos.pnl)">浮盈亏 {{ signed(pos.pnl) }}（{{ pct(pos.pnl_pct) }}）</span>
          <span :class="trendClass(pos.today_pnl)">今 {{ signed(pos.today_pnl) }}</span>
        </div>
      </div>

      <div class="position-trades-head">
        <span>最近成交</span>
        <span class="tiny muted" v-if="tradesLoading">刷新中…</span>
      </div>
      <div class="error-box" v-if="tradesError">{{ tradesError }}</div>
      <div class="empty position-trade-empty" v-if="!tradeRows.length && !tradesError">暂无成交记录</div>
      <div class="trade-row" v-for="trade in tradeRows.slice(0, 10)" :key="trade.trade_id">
        <span class="trade-time">
          {{ tradeTime(trade) }}
        </span>
        <span class="mono trade-code">{{ trade.code }}</span>
        <span class="trade-side" :class="trade.side === 'buy' ? 'up' : 'down'">
          {{ trade.side === 'buy' ? '买' : '卖' }}
        </span>
        <span>{{ num(trade.shares) }}</span>
        <span>{{ num(trade.price, 2) }}</span>
        <span class="tiny muted">{{ num(trade.fee, 2) }}</span>
        <button class="trade-del" title="撤销这笔成交" @click.stop="emit('delete-trade', trade)">撤</button>
      </div>
    </div>

    <div class="position-foot">
      <div class="position-foot-line">
        <span class="tiny muted">初始资金</span>
        <el-input-number
          class="position-cash-input"
          :model-value="settingsCash === '' ? undefined : Number(settingsCash)"
          :min="0"
          :step="1000"
          controls-position="right"
          @update:model-value="onCashInput"
        />
        <el-button size="small" :loading="settingsBusy" @click="emit('save-settings')">
          {{ settingsBusy ? '保存中…' : '保存' }}
        </el-button>
      </div>
      <button
        class="btn btn-sm position-import"
        v-if="!tradeRows.length"
        :disabled="importBusy"
        @click="emit('import-snapshot')"
      >
        {{ importBusy ? '导入中…' : '从最近持仓快照导入底仓' }}
      </button>
      <div class="error-box position-foot-error" v-if="settingsError">{{ settingsError }}</div>
      <div class="position-note" v-if="tradeNote">{{ tradeNote }}</div>
    </div>
  </aside>
</template>

<style scoped lang="less">
.side-backdrop { display: none; }

.terminal-side {
  flex: 0 0 340px; width: 340px; height: 100%; min-height: 0;
  display: flex; flex-direction: column; position: relative; z-index: 20;
  border: 1px solid var(--border);
  border-radius: var(--radius);
  overflow: hidden;
  background: var(--panel);
}
.terminal-side-head {
  flex: none; .flex-between(); gap: 8px; padding: 10px 12px;
  border-bottom: 1px solid var(--border);
}
.terminal-side-tools { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; justify-content: flex-end; }
.terminal-side-close { padding: 2px 9px; font-size: 14px; line-height: 1.2; }

.position-summary {
  flex: none; display: grid; grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px; padding: 10px 12px 6px;
}
.position-stat {
  display: flex; flex-direction: column; gap: 2px; min-width: 0;
  padding: 6px 8px; border: 1px solid var(--border); border-radius: 8px;
  background: rgba(8, 15, 28, 0.4);
  .k { color: var(--muted); font-size: 10px; }
  .v { font-size: 13px; font-weight: 800; .tabular-nums(); .ellipsis(); }
}
.position-ratio {
  flex: none; padding: 2px 12px 8px; color: var(--muted); font-size: 11px;
  border-bottom: 1px solid var(--border);
}
.position-warnings {
  flex: none; display: flex; flex-direction: column; gap: 2px;
  padding: 6px 12px 0; color: #fde68a;
}
.position-body {
  flex: 1 1 0; min-height: 0; overflow-y: auto; padding: 6px 10px 14px;
  > .error-box { margin: 6px 0; }
}
.position-empty, .position-trade-empty { padding: 22px 10px; font-size: 12px; }

.position-row {
  display: flex; flex-direction: column; gap: 3px; padding: 7px 4px 8px;
  border-bottom: 1px dashed rgba(148, 163, 184, 0.16); cursor: pointer;
  &:hover { background: rgba(56, 189, 248, 0.06); }
}
.position-row-head { display: flex; align-items: center; gap: 6px; min-width: 0; }
.position-row-line {
  display: flex; align-items: center; gap: 10px; flex-wrap: wrap;
  color: var(--muted); font-size: 10px; .tabular-nums();
}
.position-name { flex: 1 1 auto; min-width: 0; .ellipsis(); font-size: 12px; font-weight: 700; }
.position-weight { flex: none; }
.position-sell-btn { flex: none; padding: 1px 8px; font-size: 11px; }

.position-trades-head {
  display: flex; align-items: center; justify-content: space-between; gap: 8px;
  margin-top: 10px; padding: 4px 2px 6px; color: #c4b5fd; font-size: 11px;
  font-weight: 800; letter-spacing: 0.4px; border-bottom: 1px solid rgba(148, 163, 184, 0.14);
}

.trade-row {
  display: grid; grid-template-columns: 38px 50px 22px 40px 46px 44px 22px;
  align-items: center; gap: 4px; padding: 4px 2px;
  border-bottom: 1px solid rgba(148, 163, 184, 0.08); font-size: 11px; .tabular-nums();
}
.trade-time { color: var(--muted); font-size: 10px; }
.trade-code { color: var(--muted); font-size: 10px; }
.trade-side { font-weight: 700; text-align: center; }
.trade-del {
  padding: 0; border: 1px solid rgba(239, 68, 68, 0.4); border-radius: 4px;
  background: transparent; color: #fca5a5; font-size: 10px; line-height: 1.4;
  cursor: pointer; font-family: inherit;
  &:hover { background: rgba(239, 68, 68, 0.14); }
}

.position-foot {
  flex: none; padding: 8px 12px 12px; border-top: 1px solid var(--border);
  background: rgba(8, 15, 28, 0.5);
}
.position-foot-line { display: flex; align-items: center; gap: 6px; }
.position-cash-input { flex: 1 1 auto; min-width: 0; padding: 5px 8px; font-size: 12px; }
.position-import { width: 100%; margin-top: 6px; }
.position-foot-error { margin: 6px 0 0; }
.position-note { margin-top: 6px; color: #bae6fd; font-size: 11px; }

@media (max-width: 1499px) {
  .side-backdrop {
    display: block; position: fixed; inset: 0; z-index: 120; background: rgba(2, 8, 23, 0.62);
  }
  .terminal-side {
    position: fixed; right: 0; top: 0; bottom: 0;
    width: min(340px, 92vw); height: 100dvh; z-index: 121; border-radius: 0;
    border-left: 1px solid var(--border); box-shadow: -18px 0 48px rgba(2, 8, 23, 0.62);
  }
}
</style>
