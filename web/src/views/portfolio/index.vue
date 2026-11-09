<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { api, qs } from '../../api'
import EChart from '../../components/EChart.vue'
import MetricCard from '../../components/MetricCard.vue'
import { actionClass, actionLabel, formatMonthDay, gradeClass, money, num, pct, pctNum, signed, trendClass } from '../../format'

const date = ref('')
const text = ref('')
const cash = ref('')
const totalEquity = ref('')
const source = ref('text')

const preview = ref<any>(null)
const needsConfirm = ref(false)
const busy = ref(false)
const error = ref('')
const note = ref('')

const positions = ref<any>({ positions: [], summary: {} })
const analysis = ref<any>({ advice: [], openings: [], summary: {} })
const equityRows = ref<any[]>([])
const reconcileResult = ref<any>(null)
const tab = ref<'advice' | 'opening' | 'position'>('advice')

const holdingRows = computed(() => positions.value.positions || [])
const advice = computed(() => analysis.value.advice || [])
const openings = computed(() => analysis.value.openings || [])

function toNumber(value: string): number | null {
  if (value === '' || value === null || value === undefined) return null
  const n = Number(value)
  return Number.isNaN(n) ? null : n
}

function payload(force = false) {
  return {
    trade_date: date.value || null,
    text: text.value || null,
    cash: toNumber(cash.value),
    total_equity: toNumber(totalEquity.value),
    source: source.value || 'text',
    force
  }
}

async function loadAll() {
  error.value = ''
  try {
    const [posData, adviceData, equityData] = await Promise.all([
      api.get(`/api/portfolio/positions${qs({ date: date.value })}`),
      api.get(`/api/portfolio/analysis${qs({ date: date.value })}`),
      api.get('/api/portfolio/equity')
    ])
    positions.value = posData
    analysis.value = adviceData
    equityRows.value = equityData.rows || []
    if (!date.value && posData.date) date.value = posData.date
  } catch (e: any) {
    error.value = e?.message || '加载失败'
  }
}

async function parsePreview() {
  busy.value = true
  error.value = ''
  note.value = ''
  try {
    preview.value = await api.post('/api/portfolio/parse', payload())
    needsConfirm.value = Boolean(preview.value.needs_confirm)
    note.value = needsConfirm.value ? '解析完成但置信度不足，请核对后强制入库' : '解析完成，确认无误后保存'
  } catch (e: any) {
    error.value = e?.message || '解析失败'
  } finally {
    busy.value = false
  }
}

async function saveSnapshot(force = false) {
  busy.value = true
  error.value = ''
  note.value = ''
  try {
    const result = await api.post('/api/portfolio/snapshots', payload(force))
    preview.value = null
    needsConfirm.value = false
    reconcileResult.value = result.reconcile || null
    note.value = '已入库并完成对账'
    await loadAll()
  } catch (e: any) {
    const detail = e?.detail
    if (detail?.preview) {
      preview.value = detail.preview
      needsConfirm.value = true
      note.value = '需要人工确认：勾选下方强制入库'
    } else {
      error.value = e?.message || '保存失败'
    }
  } finally {
    busy.value = false
  }
}

async function reconcile() {
  busy.value = true
  error.value = ''
  try {
    reconcileResult.value = await api.post('/api/portfolio/reconcile', { date: positions.value.date || null })
    note.value = '对账完成（成交按当日价格估算）'
    await loadAll()
  } catch (e: any) {
    error.value = e?.message || '对账失败'
  } finally {
    busy.value = false
  }
}

const equityOption = computed(() => {
  const rows = equityRows.value
  return {
    backgroundColor: 'transparent',
    tooltip: { trigger: 'axis', backgroundColor: 'rgba(10,17,32,0.95)', textStyle: { color: '#e6edf7', fontSize: 12 } },
    legend: { top: 0, textStyle: { color: '#93a4bd', fontSize: 11 } },
    grid: { left: 52, right: 48, top: 30, bottom: 26 },
    xAxis: {
      type: 'category', data: rows.map((r) => r.date),
      axisLabel: { color: '#93a4bd', fontSize: 10, formatter: (v: string) => formatMonthDay(v) },
      axisLine: { lineStyle: { color: 'rgba(148,163,184,0.3)' } }
    },
    yAxis: [
      { type: 'value', name: '净值', scale: true, axisLabel: { color: '#93a4bd', fontSize: 10 }, splitLine: { lineStyle: { color: 'rgba(148,163,184,0.10)' } } },
      { type: 'value', name: '回撤%', axisLabel: { color: '#93a4bd', fontSize: 10, formatter: (v: number) => `${(v * 100).toFixed(0)}%` }, splitLine: { show: false } }
    ],
    series: [
      {
        name: '净值', type: 'line', smooth: true, symbol: 'none',
        data: rows.map((r) => r.total_equity), lineStyle: { color: '#38bdf8', width: 2 },
        areaStyle: { color: 'rgba(56,189,248,0.10)' }
      },
      {
        name: '回撤', type: 'line', yAxisIndex: 1, smooth: true, symbol: 'none',
        data: rows.map((r) => -(Number(r.drawdown) || 0)), lineStyle: { color: '#ef4444', width: 1 }
      }
    ]
  }
})

function warningText(warnings?: string[]) {
  return (warnings || []).join('；')
}

onMounted(loadAll)
</script>

<template>
  <div>
    <div class="error-box" v-if="error">{{ error }}</div>
    <div class="error-box" v-if="note" style="border-color: rgba(56,189,248,0.45); background: rgba(56,189,248,0.08); color: #bae6fd">{{ note }}</div>

    <div class="page-head">
      <div>
        <h1>实盘持仓与次日建议</h1>
        <div class="desc">粘贴券商持仓 → 预览 → 入库 → 对账 → 建议；建议不落库，避免把预览当成已成交。</div>
      </div>
      <div class="toolbar">
        <div class="field">
          <label>持仓日期</label>
          <el-date-picker
            v-model="date"
            type="date"
            value-format="YYYY-MM-DD"
            format="YYYY-MM-DD"
            size="small"
            class="portfolio-date"
            @change="loadAll"
          />
        </div>
        <el-button :disabled="busy" @click="loadAll">刷新</el-button>
        <el-button :disabled="busy || !positions.available" @click="reconcile">对账</el-button>
      </div>
    </div>

    <div class="grid grid-2">
      <div class="panel">
        <div class="panel-head">
          <div class="panel-title">粘贴持仓</div>
          <div class="chips">
            <button class="tab" :class="{ active: source === 'text' }" @click="source = 'text'">文本</button>
            <button class="tab" :class="{ active: source === 'ocr' }" @click="source = 'ocr'">截图识别</button>
          </div>
        </div>
        <div class="panel-body">
          <el-input
            v-model="text"
            type="textarea"
            :rows="6"
            placeholder="示例：&#10;平安银行 000001 1000股 成本 10.50&#10;东方财富 300059 500股 成本 15.20 止损 14.00&#10;可用资金 5000"
          />
          <div class="grid grid-3" style="margin-top:10px">
            <el-form-item label="可用资金" class="portfolio-field">
              <el-input v-model="cash" placeholder="如 5000" />
            </el-form-item>
            <el-form-item label="总资产（可选）" class="portfolio-field">
              <el-input v-model="totalEquity" placeholder="如 21000" />
            </el-form-item>
            <el-form-item label="来源标记" class="portfolio-field">
              <el-input v-model="source" />
            </el-form-item>
          </div>
          <div class="toolbar" style="margin-top:12px">
            <el-button :disabled="busy || !text" @click="parsePreview">解析预览</el-button>
            <el-button type="primary" :disabled="busy || !text" @click="saveSnapshot(false)">保存入库</el-button>
            <el-button v-if="needsConfirm" type="danger" :disabled="busy" @click="saveSnapshot(true)">强制确认入库</el-button>
          </div>
          <div class="note" style="margin-top:8px">
            支持“代码 名称 股数 成本 止损”等常见格式；识别不全时系统会要求人工确认，避免错误基准污染仓位计算。
          </div>
        </div>
      </div>

      <div class="panel">
        <div class="panel-head">
          <div class="panel-title">解析预览</div>
          <span class="badge" :class="preview?.needs_confirm ? 'warn' : 'success'" v-if="preview">
            {{ preview.needs_confirm ? '需确认' : '可入库' }}
          </span>
        </div>
        <div class="panel-body">
          <div class="empty" v-if="!preview">先在左侧粘贴持仓并点击「解析预览」。</div>
          <template v-else>
            <div class="grid grid-3">
              <MetricCard label="市值" :value="num(preview.totals?.market_value, 2)" />
              <MetricCard label="成本" :value="num(preview.totals?.cost_value, 2)" />
              <MetricCard label="总资产" :value="num(preview.totals?.total_equity, 2)" :foot="`现金 ${num(preview.totals?.cash, 2)}`" />
            </div>
            <div class="error-box" v-if="(preview.errors || []).length" style="margin-top:10px">
              {{ (preview.errors || []).join('；') }}
            </div>
            <div class="chips" v-if="(preview.warnings || []).length" style="margin-top:8px">
              <span class="chip muted" v-for="w in preview.warnings" :key="w">{{ w }}</span>
            </div>
            <div class="scroll-y" style="max-height:250px;margin-top:10px">
              <table class="tbl">
                <thead><tr><th>代码</th><th>名称</th><th class="num">股数</th><th class="num">成本</th><th class="num">现价</th><th>题材</th></tr></thead>
                <tbody>
                  <tr v-for="h in (preview.snapshot?.holdings || [])" :key="h.code">
                    <td class="mono">{{ h.code }}</td>
                    <td>{{ h.name }}</td>
                    <td class="num">{{ num(h.shares) }}</td>
                    <td class="num">{{ num(h.cost_price, 2) }}</td>
                    <td class="num">{{ num(h.current_price, 2) }}</td>
                    <td class="tiny muted">{{ h.theme || '-' }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </template>
        </div>
      </div>
    </div>

    <div class="panel" style="margin-top:16px">
      <div class="panel-head">
        <div class="panel-title">组合风险与建议</div>
        <div class="tabs">
          <button class="tab" :class="{ active: tab === 'advice' }" @click="tab = 'advice'">持仓建议 {{ advice.length }}</button>
          <button class="tab" :class="{ active: tab === 'opening' }" @click="tab = 'opening'">开仓建议 {{ openings.length }}</button>
          <button class="tab" :class="{ active: tab === 'position' }" @click="tab = 'position'">持仓明细 {{ holdingRows.length }}</button>
        </div>
      </div>
      <div class="panel-body">
        <div class="empty" v-if="!analysis.available && !holdingRows.length">
          暂无持仓快照。请先在左侧导入券商持仓，系统会给出 STOP/EXIT/REDUCE/ADD/HOLD 与目标股数。
        </div>
        <template v-else>
          <div class="grid grid-4" style="margin-bottom:14px">
            <MetricCard label="总资产" :value="num(analysis.equity ?? positions.equity, 2)" :foot="`现金 ${num(analysis.cash ?? positions.cash, 2)}`" />
            <MetricCard label="总仓位" :value="pct(analysis.gross_exposure ?? positions.gross_exposure)" :foot="`刹车 ×${num(analysis.exposure_mult ?? 1, 2)}`" />
            <MetricCard label="单票最大" :value="pct(positions.single_max)" :foot="'上限 30%'" :tone="Number(positions.single_max) > 0.3 ? 'down' : ''" />
            <MetricCard label="题材最大" :value="pct(positions.theme_max)" :foot="'上限 50%'" :tone="Number(positions.theme_max) > 0.5 ? 'down' : ''" />
          </div>

          <div class="scroll-x" v-if="tab === 'advice'">
            <table class="tbl" v-if="advice.length">
              <thead>
                <tr><th>动作</th><th>代码</th><th>名称</th><th class="num">持股</th><th class="num">目标</th><th class="num">权重</th><th class="num">现价</th><th class="num">止损</th><th class="num">距止损</th><th class="num">浮盈亏</th><th>理由</th></tr>
              </thead>
              <tbody>
                <tr v-for="a in advice" :key="a.code" :class="{ highlight: a.action === 'STOP' || a.action === 'EXIT' }">
                  <td><span :class="actionClass(a.action)">{{ actionLabel(a.action) }}</span></td>
                  <td class="mono nowrap">{{ a.code }}</td>
                  <td class="nowrap">{{ a.name }}</td>
                  <td class="num">{{ num(a.shares) }}</td>
                  <td class="num strong">{{ num(a.target_shares) }}</td>
                  <td class="num">{{ pct(a.current_weight) }}</td>
                  <td class="num">{{ num(a.price, 2) }}</td>
                  <td class="num down">{{ num(a.stop_price, 2) }}</td>
                  <td class="num">{{ pctNum(a.stop_distance == null ? null : a.stop_distance * 100) }}</td>
                  <td class="num" :class="trendClass(a.pnl_pct)">{{ a.pnl_pct == null ? '-' : signed(a.pnl_pct * 100) + '%' }}</td>
                  <td class="tiny muted" style="max-width:340px">{{ a.reason }}</td>
                </tr>
              </tbody>
            </table>
            <div class="empty" v-else>暂无建议（可能未导入持仓或未生成计划）</div>
          </div>

          <div class="scroll-x" v-if="tab === 'opening'">
            <table class="tbl" v-if="openings.length">
              <thead>
                <tr><th>代码</th><th>名称</th><th>等级</th><th>题材</th><th>策略</th><th class="num">评分</th><th class="num">目标股数</th><th class="num">参考价</th><th class="num">止损</th><th class="num">预算</th><th>买入条件</th></tr>
              </thead>
              <tbody>
                <tr v-for="o in openings" :key="o.code">
                  <td class="mono nowrap">{{ o.code }}</td>
                  <td class="nowrap">{{ o.name }}</td>
                  <td><span :class="gradeClass(o.grade)">{{ o.grade }}</span></td>
                  <td class="nowrap">{{ o.theme }}</td>
                  <td class="tiny muted">{{ o.strategy }}</td>
                  <td class="num">{{ num(o.score, 1) }}</td>
                  <td class="num strong">{{ num(o.target_shares) }}</td>
                  <td class="num">{{ num(o.ref_price, 2) }}</td>
                  <td class="num down">{{ num(o.stop_price, 2) }}</td>
                  <td class="num">{{ money(o.estimated_value) }}</td>
                  <td class="tiny muted" style="max-width:260px">{{ o.buy_condition }}</td>
                </tr>
              </tbody>
            </table>
            <div class="empty" v-else>暂无新开仓建议（可能已满仓、禁止开仓或预算不足）</div>
          </div>

          <div class="scroll-x" v-if="tab === 'position'">
            <table class="tbl" v-if="holdingRows.length">
              <thead>
                <tr><th>代码</th><th>名称</th><th class="num">持股</th><th class="num">可用</th><th class="num">成本</th><th class="num">现价</th><th class="num">市值</th><th class="num">权重</th><th class="num">盈亏%</th><th class="num">止损</th><th>题材</th><th>提示</th></tr>
              </thead>
              <tbody>
                <tr v-for="h in holdingRows" :key="h.code">
                  <td class="mono nowrap">{{ h.code }}</td>
                  <td class="nowrap">{{ h.name }}</td>
                  <td class="num">{{ num(h.shares) }}</td>
                  <td class="num">{{ num(h.available_shares) }}</td>
                  <td class="num">{{ num(h.cost_price, 2) }}</td>
                  <td class="num">{{ num(h.current_price, 2) }}</td>
                  <td class="num">{{ num(h.market_value, 2) }}</td>
                  <td class="num">{{ pct(h.weight) }}</td>
                  <td class="num" :class="trendClass(h.pnl_pct)">{{ h.pnl_pct == null ? '-' : signed(h.pnl_pct * 100) + '%' }}</td>
                  <td class="num down">{{ num(h.stop_price, 2) }}</td>
                  <td class="nowrap">{{ h.theme || '-' }}</td>
                  <td class="tiny muted">{{ warningText(h.warnings) || '-' }}</td>
                </tr>
              </tbody>
            </table>
            <div class="empty" v-else>暂无持仓明细</div>
          </div>
        </template>
      </div>
      <div class="panel-foot">
        快照日 {{ positions.date || analysis.date || '-' }} · {{ positions.partial ? '部分持仓（仓位百分比会失真）' : '完整快照' }} · 建议在收盘后生成，次日竞价再微调
      </div>
    </div>

    <div class="grid grid-2" style="margin-top:16px">
      <div class="panel">
        <div class="panel-head">
          <div class="panel-title">实际净值曲线</div>
          <span class="tiny muted">{{ equityRows.length }} 个快照日</span>
        </div>
        <div class="panel-body">
          <div class="empty" v-if="!equityRows.length">暂无净值记录，导入至少两个持仓快照后生成</div>
          <EChart v-else :option="equityOption" class="chart" />
        </div>
      </div>
      <div class="panel">
        <div class="panel-head">
          <div class="panel-title">最近对账</div>
          <span class="badge info">{{ reconcileResult ? '已执行' : '未执行' }}</span>
        </div>
        <div class="panel-body">
          <div class="empty" v-if="!reconcileResult">点击右上角「对账」对比相邻快照与计划执行情况。</div>
          <template v-else>
            <div class="kv">
              <span class="k">日期</span><span class="v">{{ reconcileResult.date }}</span>
              <span class="k">上一快照</span><span class="v">{{ reconcileResult.previous_date || '-' }}</span>
              <span class="k">推断买入</span><span class="v">{{ reconcileResult.summary?.buys ?? 0 }}</span>
              <span class="k">推断卖出</span><span class="v">{{ reconcileResult.summary?.sells ?? 0 }}</span>
              <span class="k">违约止损</span><span class="v down">{{ reconcileResult.summary?.violated_stop ?? 0 }}</span>
              <span class="k">仓位超限</span><span class="v down">{{ reconcileResult.summary?.violated_cap ?? 0 }}</span>
            </div>
            <div class="scroll-y" style="max-height:200px;margin-top:10px">
              <div v-for="t in (reconcileResult.trades || [])" :key="t.trade_id" class="list-row">
                <span>{{ t.side === 'buy' ? '买入' : '卖出' }} {{ t.code }}</span>
                <span class="muted">{{ num(t.shares) }} 股 @ {{ num(t.price, 2) }} {{ t.amount_estimated ? '（估算）' : '' }}</span>
              </div>
              <div class="empty" v-if="!(reconcileResult.trades || []).length">无推断成交</div>
            </div>
          </template>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped lang="less">
.portfolio-date { width: 150px; }
.portfolio-field { margin-bottom: 0; }
</style>
