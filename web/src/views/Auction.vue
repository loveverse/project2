<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { api, qs } from '../api'
import MetricCard from '../components/MetricCard.vue'
import StageBadge from '../components/StageBadge.vue'
import { actionClass, actionLabel, gradeClass, money, num, pctNum } from '../format'

const date = ref('')
const loading = ref(false)
const capturing = ref(false)
const error = ref('')
const note = ref('')
const live = ref<any>({ rows: [], summary: {} })
const decisions = ref<any>({ decisions: [], summary: {} })

const rows = computed(() => live.value.rows || [])
const items = computed(() => decisions.value.decisions || [])
const stage = computed(() => decisions.value.stage || live.value.stage || '')
const stageAllowed = computed(() => decisions.value.stage_allowed !== false)
const summary = computed(() => live.value.summary || {})

function qualityLabel(q?: string) {
  if (q === 'real') return '真实'
  if (q === 'proxy') return '代理'
  return q || '无'
}

function qualityClass(q?: string) {
  if (q === 'real') return 'badge success'
  if (q === 'proxy') return 'badge warn'
  return 'badge muted'
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    const [liveData, decisionData] = await Promise.all([
      api.get(`/api/auction/live${qs({ date: date.value })}`),
      api.get(`/api/auction/decisions${qs({ date: date.value })}`)
    ])
    live.value = liveData
    decisions.value = decisionData
    if (!date.value && liveData.date) date.value = liveData.date
  } catch (e: any) {
    error.value = e?.message || '加载失败'
  } finally {
    loading.value = false
  }
}

async function capture(finalize: boolean) {
  capturing.value = true
  error.value = ''
  note.value = ''
  try {
    const body: any = { finalize, date: date.value || null }
    const result = await api.post('/api/auction/capture', body)
    const cap = result.capture || result
    note.value = finalize
      ? `定稿完成：抓取 ${cap.captured ?? 0}/${cap.requested ?? 0} 只，决策 ${result.decisions?.decisions?.length ?? 0} 条`
      : `抓取完成：${cap.captured ?? 0}/${cap.requested ?? 0} 只候选，日期 ${cap.date || '-'}`
    if (cap.date) date.value = cap.date
    await load()
  } catch (e: any) {
    error.value = e?.message || '抓取失败'
  } finally {
    capturing.value = false
  }
}

onMounted(load)
</script>

<template>
  <div>
    <div class="error-box" v-if="error">{{ error }}</div>
    <div class="error-box" v-if="note" style="border-color: rgba(56,189,248,0.45); background: rgba(56,189,248,0.08); color: #bae6fd">{{ note }}</div>

    <div class="page-head">
      <div>
        <h1>竞价分析与微调</h1>
        <div class="desc">只在 9:15–9:26 分析候选池（≤30 只），不扫全市场；竞价强弱只微调昨日计划，不推翻盘后决策。</div>
      </div>
      <div class="toolbar">
        <div class="field">
          <label>交易日</label>
          <input class="input" type="date" v-model="date" @change="load" />
        </div>
        <button class="btn" @click="load" :disabled="loading">{{ loading ? '加载中…' : '刷新' }}</button>
        <button class="btn" @click="capture(false)" :disabled="capturing">{{ capturing ? '抓取中…' : '抓取竞价' }}</button>
        <button class="btn btn-primary" @click="capture(true)" :disabled="capturing">9:26 定稿</button>
      </div>
    </div>

    <div class="panel">
      <div class="panel-body">
        <div class="grid grid-4" style="align-items:center">
          <div>
            <div class="muted tiny">计划日阶段</div>
            <div style="margin-top:10px"><StageBadge :stage="stage || '未知'" size="lg" /></div>
            <div class="tiny" :class="stageAllowed ? 'muted' : 'down'" style="margin-top:10px">
              {{ stageAllowed ? '允许按计划执行' : '冰点/退潮：竞价通过也不开新仓' }}
            </div>
          </div>
          <MetricCard label="强买" :value="num(summary.direct_buy)" tone="up" foot="竞价高开、路径上行为主、题材强度高" />
          <MetricCard label="等待" :value="num(summary.wait)" foot="信号不弱但未达到强买阈值，盘中观察" />
          <MetricCard label="放弃" :value="num(summary.cancel)" tone="down" foot="低开/砸盘/封单不足，取消买入" />
        </div>
      </div>
      <div class="panel-foot">
        计划日 {{ live.plan_date || decisions.plan_date || '-' }} · 竞价数据日 {{ live.date || '-' }} · 真实竞价 {{ num(summary.real || 0) }} 只 · 抓取窗口 {{ (live.capture_times || []).join(' / ') || '09:15–09:26' }}
      </div>
    </div>

    <div class="panel" style="margin-top:16px">
      <div class="panel-head">
        <div class="panel-title">候选竞价清单</div>
        <div class="chips">
          <span class="chip">计划 {{ items.length }} 只</span>
          <span class="chip muted">只展示盘后候选</span>
        </div>
      </div>
      <div class="panel-body tight">
        <div class="scroll-x">
          <table class="tbl" v-if="items.length">
            <thead>
              <tr>
                <th>代码</th><th>名称</th><th>题材</th><th>策略</th><th>等级</th>
                <th class="num">计划分</th><th class="num">竞价涨幅</th>
                <th>决策</th><th>理由</th><th class="num">参考</th><th class="num">止损</th><th class="num">目标</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="r in items" :key="r.code" :class="{ highlight: r.action === 'direct_buy' }">
                <td class="mono nowrap">{{ r.code }}</td>
                <td class="nowrap">{{ r.name || '-' }}</td>
                <td class="nowrap">{{ r.theme || '-' }}</td>
                <td class="tiny muted nowrap">{{ r.strategy || '-' }}</td>
                <td><span :class="gradeClass(r.grade)">{{ r.grade || '-' }}</span></td>
                <td class="num strong">{{ num(r.score, 1) }}</td>
                <td class="num" :class="Number(r.auction_pct) >= 0 ? 'up' : 'down'">{{ pctNum(r.auction_pct) }}</td>
                <td><span :class="actionClass(r.action)">{{ actionLabel(r.action) }}</span></td>
                <td class="tiny muted" style="max-width:320px">{{ r.reason || '-' }}</td>
                <td class="num">{{ num(r.ref_price, 2) }}</td>
                <td class="num down">{{ num(r.stop_price, 2) }}</td>
                <td class="num up">{{ num(r.target_price, 2) }}</td>
              </tr>
            </tbody>
          </table>
          <div class="empty" v-else>
            暂无竞价决策。9:15 后点击「抓取竞价」，9:26 点击「定稿」生成强买/等待/放弃清单。
          </div>
        </div>
      </div>
    </div>

    <div class="panel" style="margin-top:16px">
      <div class="panel-head">
        <div class="panel-title">竞价原始指标</div>
        <div class="tiny muted">量比 = 竞价额 / 昨日成交额；路径斜率与回撤来自 09:15–09:26 快照</div>
      </div>
      <div class="panel-body tight">
        <div class="scroll-x">
          <table class="tbl" v-if="rows.length">
            <thead>
              <tr>
                <th>代码</th><th>名称</th><th class="num">竞价涨幅</th><th class="num">竞价额</th>
                <th class="num">量能比</th><th class="num">路径斜率</th><th class="num">路径回撤</th>
                <th class="num">题材强度</th><th>质量</th><th>决策</th><th class="num">快照数</th><th>最后快照</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="r in rows" :key="r.code">
                <td class="mono nowrap">{{ r.code }}</td>
                <td class="nowrap">{{ r.name || '-' }}</td>
                <td class="num" :class="Number(r.auction_pct) >= 0 ? 'up' : 'down'">{{ pctNum(r.auction_pct) }}</td>
                <td class="num">{{ money(r.auction_amount) }}</td>
                <td class="num">{{ num(r.prev_amount_ratio, 2) }}</td>
                <td class="num">{{ num(r.path_slope, 3) }}</td>
                <td class="num down">{{ num(r.path_drawdown, 3) }}</td>
                <td class="num">{{ num(r.theme_strength, 1) }}</td>
                <td><span :class="qualityClass(r.quality)">{{ qualityLabel(r.quality) }}</span></td>
                <td><span :class="actionClass(r.action)">{{ actionLabel(r.action) }}</span></td>
                <td class="num">{{ num(r.ticks) }}</td>
                <td class="tiny muted">{{ r.last_ts || '-' }}</td>
              </tr>
            </tbody>
          </table>
          <div class="empty" v-else>暂无竞价快照。盘中抓取后这里会显示候选的竞价路径指标。</div>
        </div>
      </div>
      <div class="panel-foot">
        微调规则：高开且路径上行 + 题材强度高 → 强买；低开/砸盘/量能不足 → 放弃；其余等待。冰点/退潮一律不新开仓。
      </div>
    </div>
  </div>
</template>
