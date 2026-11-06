<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { api, qs } from '../../../api'
import { formatTime, money, num, pctNum, trendClass } from '../../../format'
import { roleClass, roleLabel, tierClass } from '../themeRoles'

const props = withDefaults(
  defineProps<{
    open?: boolean
    marketTrading?: boolean
  }>(),
  {
    open: false,
    marketTrading: false
  }
)

const emit = defineEmits<{
  (e: 'update:open', value: boolean): void
  (e: 'view', item: any): void
  (e: 'buy', item: any): void
}>()

const picksData = ref<any>({})
const picksLoading = ref(false)
const picksError = ref('')
const picksMinPct = ref(3)
const picksMinAmountYi = ref(1)
const picksMainlineOnly = ref(false)
let picksSeq = 0
let picksFilterTimer: number | undefined
let picksTimer: number | undefined

const picksItems = computed<any[]>(() =>
  Array.isArray(picksData.value?.items) ? picksData.value.items : []
)
const picksModeLabel = computed(() => {
  const info = picksData.value || {}
  if (String(info.mode) === 'intraday') {
    const time = formatTime(info.ts, '')
    return time ? `盘中口径 ${time}` : '盘中口径'
  }
  return info.date ? `盘后口径 ${info.date}` : '盘后口径'
})

async function loadPicks() {
  const seq = ++picksSeq
  picksLoading.value = true
  picksError.value = ''
  try {
    const minAmount = Math.max(0, Number(picksMinAmountYi.value) || 0) * 1e8
    const data = await api.get(
      `/api/stocks/picks${qs({
        min_pct: Number(picksMinPct.value) || 0,
        min_amount: Math.round(minAmount),
        mainline_only: picksMainlineOnly.value ? 'true' : 'false',
        limit: 20
      })}`
    )
    if (seq !== picksSeq) return
    picksData.value = data || {}
  } catch (e: any) {
    if (seq !== picksSeq) return
    picksData.value = { items: [], reason: '' }
    picksError.value = e?.message || '强势股加载失败'
  } finally {
    if (seq === picksSeq) picksLoading.value = false
  }
}

function viewPick(item: any) {
  if (!item?.code) return
  emit('view', item)
  if (window.innerWidth < 900) emit('update:open', false)
}

function buyPick(item: any) {
  if (!item?.code) return
  emit('buy', item)
}

watch(
  () => props.open,
  (value) => {
    if (value) void loadPicks()
  }
)

watch([picksMinPct, picksMinAmountYi, picksMainlineOnly], () => {
  if (!props.open) return
  if (picksFilterTimer) window.clearTimeout(picksFilterTimer)
  picksFilterTimer = window.setTimeout(() => {
    picksFilterTimer = undefined
    void loadPicks()
  }, 320)
})

function stopPicksTimer() {
  if (picksTimer) {
    window.clearInterval(picksTimer)
    picksTimer = undefined
  }
}

function syncPicksTimer() {
  stopPicksTimer()
  if (!props.open || !props.marketTrading) return
  picksTimer = window.setInterval(() => {
    if (props.open && props.marketTrading) void loadPicks()
  }, 60_000)
}

watch([() => props.open, () => props.marketTrading], syncPicksTimer)

onBeforeUnmount(() => {
  if (picksFilterTimer) window.clearTimeout(picksFilterTimer)
  stopPicksTimer()
})
</script>

<template>
  <div class="side-backdrop" v-if="open" @click="emit('update:open', false)"></div>
  <aside class="terminal-side picks-sidebar" v-if="open">
    <div class="terminal-side-head">
      <div class="panel-title">今日强势</div>
      <div class="terminal-side-tools">
        <span class="tiny muted">{{ picksModeLabel }}</span>
        <button class="btn btn-sm" :disabled="picksLoading" @click="loadPicks">
          {{ picksLoading ? '刷新中…' : '刷新' }}
        </button>
        <button class="btn btn-sm terminal-side-close" title="关闭今日强势" @click="emit('update:open', false)">×</button>
      </div>
    </div>

    <div class="picks-filters">
      <label class="picks-filter">
        涨幅≥
        <input
          class="input"
          type="number"
          min="0"
          step="0.5"
          :value="picksMinPct"
          @input="picksMinPct = Number(($event.target as HTMLInputElement).value)"
        />
        %
      </label>
      <label class="picks-filter">
        成交额≥
        <input
          class="input"
          type="number"
          min="0"
          step="0.5"
          :value="picksMinAmountYi"
          @input="picksMinAmountYi = Number(($event.target as HTMLInputElement).value)"
        />
        亿
      </label>
      <label class="picks-check">
        <input
          type="checkbox"
          :checked="picksMainlineOnly"
          @change="picksMainlineOnly = ($event.target as HTMLInputElement).checked"
        />
        只看主线
      </label>
    </div>

    <div class="picks-body">
      <div class="error-box" v-if="picksError">{{ picksError }}</div>
      <div class="loading" v-if="picksLoading && !picksItems.length">强势股加载中…</div>
      <div class="empty picks-empty" v-else-if="!picksItems.length && !picksError">
        {{ picksData.reason || '暂无符合条件的强势股' }}
      </div>
      <div class="pick-card" v-for="item in picksItems" :key="item.code" @click="viewPick(item)">
        <div class="pick-head">
          <span class="pick-name">{{ item.name }}</span>
          <span class="mono tiny muted">{{ item.code }}</span>
          <span class="pick-pct" :class="trendClass(item.pct_chg)">{{ pctNum(item.pct_chg) }}</span>
          <span class="pick-price tiny muted">{{ num(item.price, 2) }}</span>
        </div>
        <div class="pick-tags">
          <span class="stock-boards" v-if="item.boards">{{ num(item.boards) }}板</span>
          <span class="badge danger" v-if="item.is_zt">涨停</span>
          <span class="badge warn" v-if="item.is_broken">断板</span>
          <span class="badge" :class="tierClass(item.theme_tier)" v-if="item.theme_tier">
            {{ item.theme_tier }}
          </span>
          <span class="badge stock-role" :class="roleClass(item.role)" v-if="item.role">
            {{ roleLabel(item.role) }}
          </span>
        </div>
        <div class="tiny pick-theme" v-if="item.theme">题材 {{ item.theme }}</div>
        <div class="pick-meta tiny muted">
          <span>成交额 {{ money(item.amount) }}</span>
          <span>评分 {{ num(item.score, 1) }}</span>
        </div>
        <div class="pick-reasons" v-if="(item.reasons || []).length">
          <span class="verdict-reason" v-for="(reason, i) in item.reasons" :key="i">{{ reason }}</span>
        </div>
        <div class="pick-actions">
          <button class="btn btn-sm" @click.stop="viewPick(item)">查看</button>
          <button class="btn btn-sm btn-primary" @click.stop="buyPick(item)">买入</button>
        </div>
      </div>
    </div>
  </aside>
</template>

<style scoped lang="less">
.side-backdrop { display: none; }

.terminal-side {
  flex: 0 0 340px; width: 340px; height: 100%; min-height: 0;
  display: flex; flex-direction: column; position: relative; z-index: 20;
  border-left: 1px solid var(--border);
  background: linear-gradient(180deg, rgba(15, 23, 42, 0.96), rgba(10, 17, 32, 0.96));
}
.terminal-side-head {
  flex: none; .flex-between(); gap: 8px; padding: 10px 12px;
  border-bottom: 1px solid var(--border);
}
.terminal-side-tools { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; justify-content: flex-end; }
.terminal-side-close { padding: 2px 9px; font-size: 14px; line-height: 1.2; }

.picks-filters {
  flex: none; display: flex; flex-wrap: wrap; gap: 6px 10px; padding: 8px 12px;
  border-bottom: 1px solid var(--border); background: rgba(15, 23, 42, 0.5);
  color: var(--muted); font-size: 11px;
}
.picks-filter {
  display: inline-flex; align-items: center; gap: 4px;
  .input { width: 54px; padding: 3px 6px; font-size: 11px; }
}
.picks-check {
  display: inline-flex; align-items: center; gap: 5px; cursor: pointer; white-space: nowrap;
  input { accent-color: var(--accent); }
}
.picks-body {
  flex: 1 1 0; min-height: 0; overflow-y: auto; display: flex; flex-direction: column;
  gap: 8px; padding: 8px 10px 20px;
  > .error-box { margin: 4px 0; }
}
.picks-empty { padding: 22px 10px; font-size: 12px; }

.pick-card {
  .card-surface();
  display: flex; flex-direction: column; gap: 5px; min-width: 0; padding: 8px 9px;
}
.pick-head { display: flex; align-items: baseline; gap: 6px; min-width: 0; }
.pick-name { flex: 1 1 auto; min-width: 0; .ellipsis(); font-size: 13px; font-weight: 700; }
.pick-pct { flex: none; font-weight: 800; .tabular-nums(); }
.pick-price { flex: none; .tabular-nums(); }
.pick-tags {
  display: flex; align-items: center; flex-wrap: wrap; gap: 5px;
  .badge { padding: 1px 6px; font-size: 10px; }
}
.pick-theme { color: var(--muted); .ellipsis(); }
.pick-meta { display: flex; gap: 10px; .tabular-nums(); }
.pick-reasons { display: flex; flex-wrap: wrap; gap: 4px; }
.pick-actions { display: flex; justify-content: flex-end; gap: 6px; }

.badge {
  &.tier-mainline { color: #fecaca; background: rgba(239, 68, 68, 0.16); border-color: rgba(239, 68, 68, 0.45); }
  &.tier-rotation { color: #fde68a; background: rgba(245, 158, 11, 0.14); border-color: rgba(245, 158, 11, 0.4); }
  &.tier-weak { color: var(--muted); background: rgba(148, 163, 184, 0.10); border-color: var(--border); }
}
.stock-boards { flex: none; color: #fca5a5; font-size: 10px; font-weight: 700; }
.badge.stock-role { flex: none; padding: 1px 5px; font-size: 10px; }
.badge.stock-role.role-pioneer { color: #fecaca; background: rgba(239, 68, 68, 0.16); border-color: rgba(239, 68, 68, 0.45); }
.badge.stock-role.role-front { color: #fde68a; background: rgba(245, 158, 11, 0.14); border-color: rgba(245, 158, 11, 0.4); }
.badge.stock-role.role-core { color: #bae6fd; background: rgba(56, 189, 248, 0.13); border-color: rgba(56, 189, 248, 0.4); }
.badge.stock-role.role-follow { color: #ddd6fe; background: rgba(168, 85, 247, 0.14); border-color: rgba(168, 85, 247, 0.4); }
.badge.stock-role.role-catchup { color: #bbf7d0; background: rgba(34, 197, 94, 0.13); border-color: rgba(34, 197, 94, 0.4); }
.badge.stock-role.role-dragon { color: #fecaca; background: rgba(239, 68, 68, 0.22); border-color: rgba(239, 68, 68, 0.6); }
.badge.stock-role.role-cross { color: #fbcfe8; background: rgba(236, 72, 153, 0.16); border-color: rgba(236, 72, 153, 0.45); }
.badge.stock-role.role-sector { color: #fed7aa; background: rgba(249, 115, 22, 0.16); border-color: rgba(249, 115, 22, 0.45); }
.badge.stock-role.role-early { color: #c7d2fe; background: rgba(99, 102, 241, 0.16); border-color: rgba(99, 102, 241, 0.45); }
.badge.stock-role.role-card { color: #a7f3d0; background: rgba(16, 185, 129, 0.15); border-color: rgba(16, 185, 129, 0.42); }
.badge.stock-role.role-companion { color: #e9d5ff; background: rgba(192, 132, 252, 0.14); border-color: rgba(192, 132, 252, 0.4); }
.badge.stock-role.role-anomaly { color: #bae6fd; background: rgba(14, 165, 233, 0.14); border-color: rgba(14, 165, 233, 0.4); }

@media (max-width: 900px) {
  .side-backdrop {
    display: block; position: fixed; inset: 0; z-index: 120; background: rgba(2, 8, 23, 0.62);
  }
  .terminal-side {
    position: fixed; right: 0; top: 0; bottom: 0;
    width: min(340px, 92vw); height: 100vh; z-index: 121;
    border-left: 1px solid var(--border); box-shadow: -18px 0 48px rgba(2, 8, 23, 0.62);
  }
}
</style>
