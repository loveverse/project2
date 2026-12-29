<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { api, qs } from '../../../api'
import { money, num, pctNum, trendClass } from '../../../format'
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

const planData = ref<any>({})
const planLoading = ref(false)
const planError = ref('')
const planDate = ref('')
const gradeFilter = ref('')
const entryFilter = ref('')
const actionFilter = ref('')
const onlyMainline = ref(false)
const includeGemStar = ref(false)
const regenerating = ref(false)
let planSeq = 0
let planTimer: number | undefined

const candidates = computed<any[]>(() =>
  Array.isArray(planData.value?.candidates) ? planData.value.candidates : []
)
const planTitle = computed(() => {
  const date = planData.value?.date || planDate.value || '-'
  const auction = planData.value?.auction_date
  return auction ? `${date} 收盘 → ${auction} 竞价` : `${date} 收盘计划`
})
const weakMarket = computed(() => Boolean(planData.value?.weak_market))
const positionCap = computed(() => Number(planData.value?.position_cap) || 0)
const singleCap = computed(() => Number(planData.value?.single_cap) || 0)
const topN = computed(() => Number(planData.value?.top_n) || 0)
const blockReason = computed(() => String(planData.value?.block_reason || ''))
const auctionSummary = computed(() => planData.value?.auction_summary || {})

const filtered = computed(() => {
  return candidates.value
    .filter((item) => {
      if (gradeFilter.value && String(item.grade || '') !== gradeFilter.value) return false
      if (entryFilter.value && String(item.entry_mode || '') !== entryFilter.value) return false
      const action = String(item.auction_action || 'pending')
      if (actionFilter.value && action !== actionFilter.value) return false
      if (onlyMainline.value && String(item.theme_tier || '') !== '主线') return false
      return true
    })
    .sort((a, b) => Number(a.priority || 99) - Number(b.priority || 99))
})

function entryLabel(item: any): string {
  const mode = String(item.entry_mode || '')
  if (mode === 'limit_seal') return '打板'
  if (mode === 'auction') return '竞价'
  if (mode === 'open') return '低吸'
  return '不可买'
}

function entryClass(item: any): string {
  const mode = String(item.entry_mode || '')
  if (mode === 'limit_seal') return 'entry-seal'
  if (mode === 'auction') return 'entry-auction'
  if (mode === 'open') return 'entry-open'
  return 'entry-none'
}

function actionLabel(item: any): string {
  const action = String(item.auction_action || 'pending')
  if (action === 'direct_buy') return '可买'
  if (action === 'wait') return '等待'
  if (action === 'cancel') return '放弃'
  return '待定'
}

function actionClass(item: any): string {
  const action = String(item.auction_action || 'pending')
  if (action === 'direct_buy') return 'action-buy'
  if (action === 'wait') return 'action-wait'
  if (action === 'cancel') return 'action-cancel'
  return 'action-pending'
}

function gradeClass(item: any): string {
  const grade = String(item.grade || '')
  if (grade === '核心') return 'grade-core'
  if (grade === '备选') return 'grade-alt'
  if (grade === '观察') return 'grade-watch'
  return 'grade-other'
}

function buyPrice(item: any): number {
  const mode = String(item.entry_mode || '')
  if (mode === 'limit_seal') return Number(item.limit_up_price) || Number(item.ref_price) || 0
  if (mode === 'auction') return Number(item.auction_price) || Number(item.ref_price) || 0
  return Number(item.trigger_low) || Number(item.ref_price) || 0
}

async function loadPlan() {
  const seq = ++planSeq
  planLoading.value = true
  planError.value = ''
  try {
    const data = await api.get(`/api/plan${qs({ date: planDate.value || undefined, include_gem_star: includeGemStar.value })}`)
    if (seq !== planSeq) return
    planData.value = data || {}
  } catch (e: any) {
    if (seq !== planSeq) return
    planData.value = {}
    planError.value = e?.message || '次日计划加载失败'
  } finally {
    if (seq === planSeq) planLoading.value = false
  }
}

async function regeneratePlan() {
  if (!props.open || regenerating.value) return
  regenerating.value = true
  planError.value = ''
  try {
    await api.post('/api/data/sync', {
      scope: 'plan',
      date: planDate.value || undefined,
      include_gem_star: includeGemStar.value
    })
    await loadPlan()
  } catch (e: any) {
    planError.value = e?.message || '重新生成计划失败'
  } finally {
    regenerating.value = false
  }
}

function viewPick(item: any) {
  if (!item?.code) return
  emit('view', item)
  if (window.innerWidth < 900) emit('update:open', false)
}

function buyPick(item: any) {
  if (!item?.code || item.entry_mode === 'none') return
  emit('buy', {
    ...item,
    buy_price: buyPrice(item),
    buy_shares: Number(item.shares) || 0
  })
}

watch(
  () => props.open,
  (value) => {
    if (value) void loadPlan()
  }
)

watch([planDate], () => {
  if (props.open) void loadPlan()
})

watch(includeGemStar, () => {
  void regeneratePlan()
})

function stopPlanTimer() {
  if (planTimer) {
    window.clearInterval(planTimer)
    planTimer = undefined
  }
}

function syncPlanTimer() {
  stopPlanTimer()
  if (!props.open || !props.marketTrading) return
  planTimer = window.setInterval(() => {
    if (props.open && props.marketTrading) void loadPlan()
  }, 60_000)
}

watch([() => props.open, () => props.marketTrading], syncPlanTimer)

onBeforeUnmount(() => {
  stopPlanTimer()
})
</script>

<template>
  <div class="side-backdrop" v-if="open" @click="emit('update:open', false)"></div>
  <aside class="terminal-side picks-sidebar" v-if="open">
    <div class="terminal-side-head">
      <div class="picks-title">
        <div class="panel-title">主线选强 · 次日计划</div>
        <span class="badge badge-same">与回测同源</span>
      </div>
      <div class="terminal-side-tools">
        <span class="tiny muted">{{ planTitle }}</span>
        <button class="btn btn-sm" :disabled="planLoading" @click="loadPlan">
          {{ planLoading ? '刷新中…' : '刷新' }}
        </button>
        <button class="btn btn-sm terminal-side-close" title="关闭主线选强" @click="emit('update:open', false)">×</button>
      </div>
    </div>

    <div class="picks-weak" v-if="weakMarket">
      弱市降仓试错：总仓≤{{ (positionCap * 100).toFixed(0) }}%、单票≤{{ (singleCap * 100).toFixed(0) }}%、Top {{ topN }}
    </div>

    <div class="picks-filters">
      <label class="picks-filter">
        计划日
        <el-date-picker
          v-model="planDate"
          type="date"
          value-format="YYYY-MM-DD"
          format="YYYY-MM-DD"
          size="small"
          class="picks-date"
          style="width: 120px"
        />
      </label>
      <el-select v-model="gradeFilter" size="small" class="picks-select" style="width: 92px">
        <el-option label="全部等级" value="" />
        <el-option label="核心" value="核心" />
        <el-option label="备选" value="备选" />
        <el-option label="观察" value="观察" />
      </el-select>
      <el-select v-model="entryFilter" size="small" class="picks-select" style="width: 92px">
        <el-option label="全部买点" value="" />
        <el-option label="打板" value="limit_seal" />
        <el-option label="竞价" value="auction" />
        <el-option label="低吸" value="open" />
        <el-option label="不可买" value="none" />
      </el-select>
      <el-select v-model="actionFilter" size="small" class="picks-select" style="width: 92px">
        <el-option label="全部竞价" value="" />
        <el-option label="可买" value="direct_buy" />
        <el-option label="等待" value="wait" />
        <el-option label="放弃" value="cancel" />
        <el-option label="待定" value="pending" />
      </el-select>
      <el-checkbox v-model="onlyMainline" size="small" class="picks-check">只看主线</el-checkbox>
      <el-checkbox v-model="includeGemStar" size="small" class="picks-check" :disabled="regenerating">
        {{ regenerating ? '生成中…' : '含创业板/科创板' }}
      </el-checkbox>
    </div>

    <div class="picks-summary tiny muted">
      候选 {{ planData.summary?.count || 0 }} ·
      可买 {{ planData.summary?.buyable || 0 }} ·
      竞价可买 {{ auctionSummary.direct_buy || 0 }} /
      等待 {{ auctionSummary.wait || 0 }} /
      放弃 {{ auctionSummary.cancel || 0 }} /
      待定 {{ auctionSummary.pending || 0 }}
    </div>

    <div class="picks-body">
      <div class="error-box" v-if="planError">{{ planError }}</div>
      <div class="loading" v-if="planLoading && !candidates.length">次日计划加载中…</div>
      <div class="empty picks-empty" v-else-if="!filtered.length && !planError">
        {{ blockReason || '今日无符合条件的计划候选' }}
      </div>
      <div class="pick-card" v-for="item in filtered" :key="item.code" @click="viewPick(item)">
        <div class="pick-head">
          <span class="pick-rank">{{ item.priority }}</span>
          <span class="pick-name">{{ item.name }}</span>
          <span class="mono tiny muted">{{ item.code }}</span>
          <span class="pick-score">{{ num(item.score, 1) }}</span>
          <span class="badge" :class="gradeClass(item)">{{ item.grade || '观察' }}</span>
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
          <span class="badge pick-entry" :class="entryClass(item)">{{ entryLabel(item) }}</span>
          <span class="badge pick-action" :class="actionClass(item)">{{ actionLabel(item) }}</span>
        </div>
        <div class="tiny pick-theme" v-if="item.theme">题材 {{ item.theme }} · {{ item.setup || '主线选强' }}</div>
        <div class="pick-trigger tiny">
          <span>触发 {{ num(item.trigger_low, 2) }}~{{ num(item.trigger_high, 2) }}</span>
          <span>止损 {{ num(item.stop_price, 2) }}</span>
          <span>目标 {{ num(item.target_price, 2) }}</span>
          <span v-if="item.shares">建议 {{ num(item.shares) }} 股</span>
        </div>
        <div class="pick-auction tiny" v-if="item.auction_price">
          <span>竞价 {{ num(item.auction_price, 2) }}</span>
          <span :class="trendClass(item.auction_pct)">{{ pctNum(item.auction_pct) }}</span>
          <span v-if="item.prev_amount_ratio != null">量比 {{ (Number(item.prev_amount_ratio) * 100).toFixed(1) }}%</span>
          <span v-if="item.path_drawdown != null">回撤 {{ num(item.path_drawdown, 1) }}%</span>
        </div>
        <div class="pick-meta tiny muted">
          <span>现价 {{ num(item.ref_price, 2) }}</span>
          <span>成交额 {{ money(item.amount) }}</span>
          <span v-if="item.position_hint">建议仓位 {{ (Number(item.position_hint) * 100).toFixed(0) }}%</span>
        </div>
        <div class="pick-reasons" v-if="(item.reasons || []).length">
          <span class="verdict-reason" v-for="(reason, i) in (item.reasons || []).slice(0, 3)" :key="i">{{ reason }}</span>
        </div>
        <div class="pick-actions">
          <button class="btn btn-sm" @click.stop="viewPick(item)">查看</button>
          <button
            class="btn btn-sm btn-primary"
            :disabled="item.entry_mode === 'none'"
            @click.stop="buyPick(item)"
          >
            {{ item.entry_mode === 'limit_seal' ? '打板' : item.entry_mode === 'auction' ? '竞价买入' : '低吸买入' }}
          </button>
        </div>
      </div>
    </div>
  </aside>
</template>

<style scoped lang="less">
.side-backdrop { display: none; }

.terminal-side {
  flex: 0 0 360px; width: 360px; height: 100%; min-height: 0;
  display: flex; flex-direction: column; position: relative; z-index: 20;
  border-left: 1px solid var(--border);
  background: linear-gradient(180deg, rgba(15, 23, 42, 0.96), rgba(10, 17, 32, 0.96));
}
.terminal-side-head {
  flex: none; .flex-between(); gap: 8px; padding: 10px 12px;
  border-bottom: 1px solid var(--border);
}
.picks-title { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.badge-same { color: #bae6fd; background: rgba(56, 189, 248, 0.14); border-color: rgba(56, 189, 248, 0.42); font-size: 10px; }
.terminal-side-tools { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; justify-content: flex-end; }
.terminal-side-close { padding: 2px 9px; font-size: 14px; line-height: 1.2; }

.picks-weak {
  flex: none; padding: 6px 12px; font-size: 11px; color: #fde68a;
  background: rgba(245, 158, 11, 0.12); border-bottom: 1px solid rgba(245, 158, 11, 0.35);
}
.picks-filters {
  flex: none; display: flex; flex-wrap: wrap; gap: 6px 8px; padding: 8px 12px;
  border-bottom: 1px solid var(--border); background: rgba(15, 23, 42, 0.5);
  color: var(--muted); font-size: 11px;
}
.picks-filter { display: inline-flex; align-items: center; gap: 4px; white-space: nowrap; }
.picks-filter .picks-date { width: 120px; }
.picks-filters .picks-select { width: 92px; }
.picks-filters .picks-select :deep(.el-select__wrapper) { min-height: 24px; }
.picks-check { margin-right: 0; white-space: nowrap; }
.picks-check :deep(.el-checkbox__label) { font-size: 11px; color: var(--muted); }
.picks-summary { flex: none; padding: 4px 12px 6px; border-bottom: 1px solid var(--border); }
.picks-body {
  flex: 1 1 0; min-height: 0; overflow-y: auto; display: flex; flex-direction: column;
  gap: 8px; padding: 8px 10px 20px;
}
.picks-body .error-box { margin: 4px 0; }
.picks-empty { padding: 22px 10px; font-size: 12px; }

.pick-card {
  .card-surface();
  display: flex; flex-direction: column; gap: 5px; min-width: 0; padding: 8px 9px;
}
.pick-head { display: flex; align-items: baseline; gap: 6px; min-width: 0; }
.pick-rank { flex: none; color: var(--muted); font-size: 10px; }
.pick-name { flex: 1 1 auto; min-width: 0; .ellipsis(); font-size: 13px; font-weight: 700; }
.pick-score { flex: none; color: #fca5a5; font-weight: 800; .tabular-nums(); }
.pick-tags { display: flex; align-items: center; flex-wrap: wrap; gap: 5px; }
.pick-tags .badge { padding: 1px 6px; font-size: 10px; }
.pick-theme { color: var(--muted); .ellipsis(); }
.pick-trigger { display: flex; flex-wrap: wrap; gap: 8px; color: var(--muted); .tabular-nums(); }
.pick-auction { display: flex; flex-wrap: wrap; gap: 8px; color: #bae6fd; .tabular-nums(); }
.pick-meta { display: flex; flex-wrap: wrap; gap: 10px; .tabular-nums(); }
.pick-reasons { display: flex; flex-wrap: wrap; gap: 4px; }
.pick-actions { display: flex; justify-content: flex-end; gap: 6px; }

.badge.grade-core { color: #fecaca; background: rgba(239, 68, 68, 0.18); border-color: rgba(239, 68, 68, 0.5); }
.badge.grade-alt { color: #fde68a; background: rgba(245, 158, 11, 0.14); border-color: rgba(245, 158, 11, 0.42); }
.badge.grade-watch { color: #cbd5e1; background: rgba(148, 163, 184, 0.14); border-color: rgba(148, 163, 184, 0.32); }
.badge.grade-other { color: var(--muted); background: rgba(148, 163, 184, 0.10); border-color: var(--border); }
.badge.pick-entry.entry-seal { color: #fecaca; background: rgba(239, 68, 68, 0.2); border-color: rgba(239, 68, 68, 0.55); }
.badge.pick-entry.entry-auction { color: #bae6fd; background: rgba(56, 189, 248, 0.16); border-color: rgba(56, 189, 248, 0.48); }
.badge.pick-entry.entry-open { color: #bbf7d0; background: rgba(34, 197, 94, 0.14); border-color: rgba(34, 197, 94, 0.42); }
.badge.pick-entry.entry-none { color: var(--muted); background: rgba(148, 163, 184, 0.10); border-color: var(--border); }
.badge.pick-action.action-buy { color: #bbf7d0; background: rgba(34, 197, 94, 0.16); border-color: rgba(34, 197, 94, 0.5); }
.badge.pick-action.action-wait { color: #fde68a; background: rgba(245, 158, 11, 0.16); border-color: rgba(245, 158, 11, 0.48); }
.badge.pick-action.action-cancel { color: #fecaca; background: rgba(239, 68, 68, 0.18); border-color: rgba(239, 68, 68, 0.5); }
.badge.pick-action.action-pending { color: var(--muted); background: rgba(148, 163, 184, 0.10); border-color: var(--border); }

.badge.tier-mainline { color: #fecaca; background: rgba(239, 68, 68, 0.16); border-color: rgba(239, 68, 68, 0.45); }
.badge.tier-rotation { color: #fde68a; background: rgba(245, 158, 11, 0.14); border-color: rgba(245, 158, 11, 0.4); }
.badge.tier-weak { color: var(--muted); background: rgba(148, 163, 184, 0.10); border-color: var(--border); }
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
.badge.stock-role.role-theme { color: #fed7aa; background: rgba(249, 115, 22, 0.18); border-color: rgba(249, 115, 22, 0.5); }
.badge.stock-role.role-trend { color: #bae6fd; background: rgba(14, 165, 233, 0.16); border-color: rgba(14, 165, 233, 0.46); }
.badge.stock-role.role-emotion { color: #fbcfe8; background: rgba(236, 72, 153, 0.18); border-color: rgba(236, 72, 153, 0.5); }
.badge.stock-role.role-supplement { color: #bbf7d0; background: rgba(34, 197, 94, 0.16); border-color: rgba(34, 197, 94, 0.46); }
.badge.stock-role.role-reg { color: #fecaca; background: rgba(239, 68, 68, 0.22); border-color: rgba(239, 68, 68, 0.62); }
.badge.stock-role.role-blackroom { color: #fecaca; background: rgba(190, 18, 60, 0.26); border-color: rgba(190, 18, 60, 0.7); }
.badge.stock-role.role-arbitrage { color: #fde68a; background: rgba(245, 158, 11, 0.18); border-color: rgba(245, 158, 11, 0.5); }

@media (max-width: 900px) {
  .side-backdrop {
    display: block; position: fixed; inset: 0; z-index: 120; background: rgba(2, 8, 23, 0.62);
  }
  .terminal-side {
    position: fixed; right: 0; top: 0; bottom: 0;
    width: min(360px, 94vw); height: 100vh; z-index: 121;
    border-left: 1px solid var(--border); box-shadow: -18px 0 48px rgba(2, 8, 23, 0.62);
  }
}
</style>
