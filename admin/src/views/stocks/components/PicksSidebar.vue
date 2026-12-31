<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { api, qs } from '../../../api'
import { money, num, pct, pctNum, trendClass } from '../../../format'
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

const router = useRouter()
const viewMode = ref('anchor_relay')
const singleMode = computed(() => ['mainline_only', 'mainline_handover'].includes(viewMode.value))
const modes = [
  ['mainline_only', '单主线'], ['mainline_focus', '竞价看锚'], ['mainline_attack', '主线进攻'],
  ['anchor_relay', '主线锚定'], ['anchor_divergence', '分歧选强'], ['dragon_leader', '龙头战法'],
  ['dragon_cycle', '龙头周期'], ['ultra_relay', '主线超短'], ['plan', '次日计划']
]
function compareProfile() {
  router.push({ path: '/stocks', query: { view: 'backtest', profile: viewMode.value, end: planDate.value || undefined, gem: includeGemStar.value ? '1' : '0' } })
}
const research = computed(() => viewMode.value !== 'plan')
const leaderMode = computed(() => research.value && viewMode.value !== 'ultra_relay')
const planData = ref<any>({})
const cycle = computed(() => planData.value.cycle)
const live = computed(() => planData.value.live)
function turnover(amount: number) {
  return amount > 0 ? (amount / 1e12).toFixed(2) + ' 万亿' : '—'
}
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
    const path = research.value ? '/api/plan/relay' : '/api/plan'
    const query = qs({
      date: planDate.value || undefined,
      include_gem_star: String(includeGemStar.value),
      profile: research.value ? viewMode.value : undefined
    })
    const data = await api.get(path + query)
    if (leaderMode.value && data.profile !== viewMode.value) {
      throw new Error('后端尚未加载当前龙头策略，请重启后端再试。')
    }
    if (seq !== planSeq) return
    planData.value = data || {}
  } catch (e: any) {
    if (seq !== planSeq) return
    planData.value = {}
    const missingProfile = research.value && ['Not Found', '未知的超短研究档案'].includes(e?.message)
    planError.value = missingProfile
      ? '当前后端还没有加载该研究策略，请在同步任务完成后重启后端。'
      : e?.message || '次日计划加载失败'
  } finally {
    if (seq === planSeq) planLoading.value = false
  }
}

async function regeneratePlan() {
  if (!props.open || regenerating.value) return
  if (research.value) return loadPlan()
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
}

function buyPick(item: any) {
  if (research.value || !item?.code || item.entry_mode === 'none') return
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

watch(viewMode, () => {
  gradeFilter.value = entryFilter.value = actionFilter.value = ''
  onlyMainline.value = false
})
watch([planDate, viewMode], () => {
  planData.value = {}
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
    if (props.open && props.marketTrading && (!research.value || !planDate.value) && !planLoading.value) void loadPlan()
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

    <div class="plan-tabs">
      <button v-for="[key, label] in modes" :key="key" :aria-pressed="viewMode === key || (key === 'mainline_only' && singleMode)" @click="viewMode = key">{{ label }}</button>
    </div>
    <div v-if="singleMode" class="handover-toggle">
      <el-checkbox :model-value="viewMode === 'mainline_handover'" @change="value => viewMode = value ? 'mainline_handover' : 'mainline_only'">
        连续领强时切换主线
      </el-checkbox>
      <div class="tiny muted" v-if="viewMode === 'mainline_handover'">新题材连续两日领先，至少两股连板且高度不降，原主线高度和宽度均未增长时切换。</div>
    </div>
    <div class="picks-weak" v-if="!research && weakMarket">
      弱市降仓试错：总仓≤{{ (positionCap * 100).toFixed(0) }}%、单票≤{{ (singleCap * 100).toFixed(0) }}%、Top {{ topN }}
    </div>

    <div class="picks-filters">
      <label class="picks-filter">
        计划日
        <el-date-picker
          v-model="planDate"
          :placeholder="planData.date || '最新'"
          type="date"
          value-format="YYYY-MM-DD"
          format="YYYY-MM-DD"
          size="small"
          class="picks-date"
          style="width: 120px"
        />
      </label>
      <el-select v-model="gradeFilter" placeholder="全部等级" size="small" class="picks-select" style="width: 92px">
        <el-option label="全部等级" value="" />
        <el-option label="核心" value="核心" />
        <el-option label="备选" value="备选" />
        <el-option label="观察" value="观察" />
      </el-select>
      <el-select v-if="!research" v-model="entryFilter" size="small" class="picks-select" style="width: 92px">
        <el-option label="全部买点" value="" />
        <el-option label="打板" value="limit_seal" />
        <el-option label="竞价" value="auction" />
        <el-option label="低吸" value="open" />
        <el-option label="不可买" value="none" />
      </el-select>
      <el-select v-if="!research" v-model="actionFilter" size="small" class="picks-select" style="width: 92px">
        <el-option label="全部竞价" value="" />
        <el-option label="可买" value="direct_buy" />
        <el-option label="等待" value="wait" />
        <el-option label="放弃" value="cancel" />
        <el-option label="待定" value="pending" />
      </el-select>
      <el-checkbox v-if="!research" v-model="onlyMainline" size="small" class="picks-check">只看主线</el-checkbox>
      <el-checkbox v-model="includeGemStar" size="small" class="picks-check" :disabled="regenerating">
        {{ regenerating ? '生成中…' : '含创业板/科创板' }}
      </el-checkbox>
    </div>

    <div v-if="!research" class="picks-summary tiny muted">
      候选 {{ planData.summary?.count || 0 }} ·
      可买 {{ planData.summary?.buyable || 0 }} ·
      竞价可买 {{ auctionSummary.direct_buy || 0 }} /
      等待 {{ auctionSummary.wait || 0 }} /
      放弃 {{ auctionSummary.cancel || 0 }} /
      待定 {{ auctionSummary.pending || 0 }}
    </div>

    <div class="picks-body">
      <section v-if="research && cycle" class="relay-view">
        <div v-if="live" class="relay-live">
          <strong>{{ live.ts.slice(11, 16) }} 盘中 · {{ live.action }}</strong>
          <div>全天线性估算 {{ turnover(live.projected_amount) }} · 最高 {{ live.height }} 板 {{ live.theme }}</div>
          <div v-for="(premium, code) in live.opening_anchors" :key="code">
            竞价锚 {{ code }} · {{ premium == null ? '缺竞价，等待' : pctNum(Number(premium)) }}
          </div>
          <div v-if="live.watch.length">
            盘中观察 <span v-for="stock in live.watch" :key="stock.code">{{ stock.name }} {{ stock.score }} 分 </span>
          </div>
          <div v-else>盘中暂无确认标的</div>
          <small>下方保留收盘原始评分</small>
        </div>
        <div class="relay-heading">
          <strong>{{ cycle.phase }} · {{ cycle.mode }}</strong>
          <span>{{ turnover(cycle.amount) }}</span>
          <button class="btn btn-sm" @click="compareProfile">同策略回测</button>
        </div>
        <div v-if="cycle.focus" class="leader-history">
          <div class="relay-heading">
            <b>{{ cycle.focus.state }}</b>
            <span><template v-if="cycle.focus.previous && cycle.focus.previous !== cycle.focus.theme">{{ cycle.focus.previous }} → </template>{{ cycle.focus.theme || '观望' }}</span>
          </div>
          <div v-if="cycle.focus.leader && cycle.focus.leader !== cycle.focus.theme">日榜领先 {{ cycle.focus.leader }} · 不参与轮动</div>
          <div v-if="cycle.focus.theme" class="muted">{{ singleMode ? '仅看主线首选，首选未成交则放弃。' : '仅在同一主线顺序递补，每天最多新开一只。' }}</div>
        </div>
        <div v-if="cycle.rotation" class="relay-line">
          <b>{{ cycle.rotation.state }}</b>
          <span>
            <template v-if="cycle.rotation.old && cycle.rotation.old !== cycle.rotation.new">{{ cycle.rotation.old }} → </template>
            {{ cycle.rotation.new || '—' }}
          </span>
        </div>
        <div class="relay-facts">
          <span>最高板 <b>{{ cycle.height }}</b></span>
          <span>晋级 <b>{{ pct(cycle.promotion) }}</b></span>
          <span>昨板反馈 <b :class="trendClass(cycle.feedback)">{{ pctNum(cycle.feedback) }}</b></span>
        </div>
        <div class="relay-line" v-for="line in cycle.mainlines" :key="line.theme">
          <b>{{ line.theme }}</b><span>{{ line.breadth }} 涨停 · {{ line.relay }} 连板 · 最高 {{ line.height }} 板</span>
        </div>
        <details>
          <summary>近 10 日情绪复盘 · 点日期回看</summary>
          <div class="relay-row muted"><span>日期</span><span>阶段</span><span>高度</span><span>万亿</span><span>{{ cycle.focus ? '锁定主线' : '首位题材' }}</span></div>
          <button v-for="d in [...planData.timeline].reverse()" :key="d.date" class="relay-row"
                  :title="d.date" @click="planDate = d.date">
            <span>{{ d.date.slice(5) }}</span><span>{{ d.phase }}</span><span>{{ d.height }}</span>
            <span>{{ (d.amount / 1e12).toFixed(2) }}</span><span>{{ d.rotation?.state === '切换确认' ? '↗ ' : '' }}{{ d.mainlines[0]?.theme || '—' }}</span>
          </button>
        </details>
        <details v-if="planData.wave_watch?.length">
          <summary>二波观察 · {{ planData.wave_watch.length }} 只</summary>
          <div class="muted">追踪前波高标，只有下方正式候选进入次日计划。</div>
          <div v-for="stock in planData.wave_watch" :key="stock.code" class="leader-history">
            <div class="relay-heading"><b>{{ stock.name }} · {{ stock.theme }}</b><span>{{ stock.state }}</span></div>
            <div>{{ stock.peak_day }} 达 {{ stock.peak_height }} 板 · 断板 {{ stock.gap }} 日 · 较前高 {{ pct(stock.change) }}</div>
            <div class="muted">{{ stock.reason }}</div>
          </div>
        </details>
        <details v-if="leaderMode && planData.excluded?.length" class="leader-exclusions">
          <summary>龙头筛选 · 排除 {{ planData.excluded.length }} 项</summary>
          <div class="relay-line" v-for="stock in planData.excluded" :key="stock.code || stock.theme">
            <b>{{ stock.code ? stock.name || stock.code : '题材' }}</b>
            <span>{{ stock.theme }} · {{ stock.reason }}</span>
          </div>
        </details>
        <div class="muted">有效归因 {{ cycle.attributed }} 家 · 候选 {{ candidates.length }} 只 · 仅供研究</div>
        <div v-if="cycle.backfilled" class="muted">其中 {{ cycle.backfilled }} 家为事后回填，仅供历史复盘</div>
        <button v-if="!cycle.attributed && planData.last_source_date && planData.last_source_date !== cycle.date"
                class="btn btn-sm" @click="planDate = planData.last_source_date">
          回看有来源归因的 {{ planData.last_source_date }}
        </button>
        <button v-if="planDate" class="btn btn-sm" @click="planDate = ''">返回最新</button>
      </section>
      <div class="error-box" v-if="planError">{{ planError }}</div>
      <div class="loading" v-if="planLoading && !candidates.length">次日计划加载中…</div>
      <div class="empty picks-empty" v-else-if="!filtered.length && !planError">
        {{ blockReason || '今日无符合条件的计划候选' }}
      </div>
      <div class="pick-card" v-for="item in filtered" :key="item.code" @click="viewPick(item)">
        <div class="pick-head">
          <span class="pick-rank">{{ research ? candidates.indexOf(item) + 1 : item.priority }}</span>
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
          <span v-if="!research" class="badge pick-action" :class="actionClass(item)">{{ actionLabel(item) }}</span>
        </div>
        <div class="tiny pick-theme" v-if="item.theme">题材 {{ item.theme }} · {{ item.setup || '主线选强' }}</div>
        <div v-if="item.anchor" class="leader-history tiny">
          <strong>{{ item.anchor.state }}</strong> · 昨板同伴 {{ item.anchor.rising }}/{{ item.anchor.sample }} 上涨 · 中位 {{ pctNum(item.anchor.median) }}
          <div>成交额锚 {{ item.anchor.capacity || '—' }} {{ pctNum(item.anchor.capacity_pct) }} · 剔除自身</div>
          <div>{{ item.buy_condition }}</div>
        </div>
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
          <span>{{ research ? "收盘" : "现价" }} {{ num(item.ref_price, 2) }}</span>
          <span>成交额 {{ money(item.amount) }}</span>
          <span v-if="!research && item.position_hint">建议仓位 {{ (Number(item.position_hint) * 100).toFixed(0) }}%</span>
        </div>
        <div class="pick-reasons" v-if="(item.reasons || []).length">
          <span class="verdict-reason" v-for="(reason, i) in (item.reasons || []).slice(0, 3)" :key="i">{{ reason }}</span>
        </div>
        <details v-if="research" class="relay-detail" @click.stop>
          <summary>归因与因子分解</summary>
          <div>{{ item.source }} · {{ item.reason_timing }} · {{ item.reason_tags }}</div>
          <div v-if="leaderMode && item.leadership" class="leader-history">
            <div>首封 {{ item.leadership.first }} · 最后封板 {{ item.leadership.last }}</div>
            <div>开板 {{ item.leadership.opens }} 次 · 同板高 {{ item.leadership.tied }} 家</div>
            <div v-if="item.leadership.previous_last">
              前日最后封板 {{ item.leadership.previous_last }} · 开板 {{ item.leadership.previous_opens }} 次
            </div>
            <div v-if="item.leadership.failed_peers?.length">昨日同身位断板 · {{ item.leadership.failed_peers.join('、') }}</div>
            <div v-if="item.leadership.first_divergence">连板以来首次开板 · 成交额为昨日 {{ item.leadership.amount_ratio }} 倍</div>
            <div v-if="item.leadership.lead_day">前波领涨 {{ item.leadership.lead_day }} · 回流 {{ item.leadership.restart_day }}</div>
            <div v-if="item.leadership.peak_close">前高收盘 {{ num(item.leadership.peak_close, 2) }} 元 · 整理期最大回落 {{ pct(item.leadership.pullback) }}</div>
            <div v-if="item.leadership.peak_day">
              前波 {{ item.leadership.peak_day }} 达 {{ item.leadership.peak_height }} 板 · 间隔 {{ item.leadership.gap }} 日
            </div>
            <div class="muted">同题材 {{ item.leadership.timed }} 家有首封时间，先后顺序仅供参考</div>
          </div>
          <div class="relay-line" v-for="(points, key) in item.score_breakdown" :key="key">
            <span>{{ key }}</span><b>{{ points }}</b>
          </div>
        </details>
        <div class="pick-actions">
          <button class="btn btn-sm" @click.stop="viewPick(item)">查看</button>
          <button
            v-if="!research" class="btn btn-sm btn-primary"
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
.handover-toggle { padding: 0 12px 5px; line-height: 1.5; }
.plan-tabs {
  display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); flex: none; padding: 6px 10px 0; gap: 3px;
  button {
    flex: 1; padding: 6px 1px; background: transparent; border-radius: 5px; color: inherit;
    font-size: 12px; cursor: pointer; border: 1px solid transparent;
    &[aria-pressed="true"] { background: rgba(64, 144, 234, .14); border-color: rgba(64, 144, 234, .4); }
  }
}
.leader-history { padding: 6px 8px; margin: 6px 0; background: rgba(64, 144, 234, .08); border-radius: 5px; }
.leader-exclusions .relay-line { gap: 10px; b { flex: none; } span { text-align: right; } }
.relay-view, .relay-detail { font-size: 12px; line-height: 1.75; overflow-wrap: anywhere; }
.relay-view { padding: 4px 4px 10px; flex: none; }
.relay-view details, .relay-detail { padding: 6px 0; }
.relay-view summary, .relay-detail summary { cursor: pointer; font-weight: 500; }
.relay-heading, .relay-line, .relay-facts { display: flex; align-items: baseline; justify-content: space-between; gap: 4px; }
.relay-heading { font-size: 14px; }
.relay-facts { margin: 4px 0; font-variant-numeric: tabular-nums; }
.relay-line, .relay-row { border-top: 1px solid var(--border); padding: 3px 0; }
.relay-live { padding: 6px 10px; border-radius: 6px; background: rgba(64, 144, 234, .12); margin-bottom: 8px; }
.relay-row {
  display: grid; grid-template-columns: 48px 42px 36px 42px 1fr; width: 100%; text-align: left;
  font: inherit; background: none; color: inherit; border-width: 1px 0 0;
  span:last-child { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
}
button.relay-row { cursor: pointer; &:hover { background: rgba(64, 144, 234, .12); } }

.terminal-side {
  flex: 0 0 360px; width: 360px; height: 100%; min-height: 0;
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

@media (max-width: 1499px) {
  .side-backdrop {
    display: block; position: fixed; inset: 0; z-index: 120; background: rgba(2, 8, 23, 0.62);
  }
  .terminal-side {
    position: fixed; right: 0; top: 0; bottom: 0;
    width: min(360px, 94vw); height: 100dvh; z-index: 121; border-radius: 0;
    border-left: 1px solid var(--border); box-shadow: -18px 0 48px rgba(2, 8, 23, 0.62);
  }
}
</style>
