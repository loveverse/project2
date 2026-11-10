<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { api, qs } from '../../api'
import EChart from '../../components/EChart.vue'
import MetricCard from '../../components/MetricCard.vue'
import { daysAgoIso, formatDate, formatDateTime, formatMonthDay, gradeClass, num, pct, pctNum, signed, strategyLabel, trendClass } from '../../format'

const start = ref('')
const end = ref('')
const capital = ref<number | undefined>(100000)
const adaptive = ref(false)
const auctionMode = ref('archive_first')
const maxPositions = ref<number | undefined>(4)
const maxPerTheme = ref<number | undefined>(2)
const slippageBps = ref<number | undefined>(10)
const allowWeak = ref(true)
const includeGemStar = ref(false)
const strategyFlags = ref<Record<string, boolean>>({
  dragon_capture: true,
  second_wave: true,
  anomaly_second_wave: true,
  first_board_to_second: true,
  high_low_switch: true,
  catch_up: true,
  mainline_swing: true,
  front_row_limit_up: true
})

const runs = ref<any[]>([])
const selected = ref('')
const page = ref(1)
const pageSize = 10
const total = ref(0)
const run = ref<any>({})
const report = ref<any>({})
const equityRows = ref<any[]>([])
const trades = ref<any[]>([])
const busy = ref(false)
const error = ref('')
const note = ref('')
let timer: number | undefined

const running = computed(() => runs.value.some((r) => r.status === 'running' || r.job?.status === 'running'))
const metrics = computed(() => report.value.metrics || run.value.metrics || {})
const recentTrades = computed(() =>
  [...trades.value]
    .sort((a: any, b: any) => {
      const ad = String(a.sell_date || a.buy_date || '')
      const bd = String(b.sell_date || b.buy_date || '')
      return bd.localeCompare(ad) || Number(b.seq || 0) - Number(a.seq || 0)
    })
    .slice(0, 120)
)

async function initDates() {
  let latest = ''
  try {
    const health = await api.get('/api/health')
    latest = formatDate(health?.latest?.daily || health?.latest?.market, '')
  } catch {
    latest = ''
  }
  if (latest) {
    if (!start.value) start.value = daysAgoIso(latest, 365)
    if (!end.value) end.value = latest
  } else if (!start.value) {
    start.value = daysAgoIso(formatDate(new Date()), 365)
  }
}

function toNumber(value: string | number | null | undefined): number | null {
  if (value == null || value === '') return null
  const n = Number(value)
  return Number.isNaN(n) ? null : n
}

function statusClass(status?: string) {
  if (status === 'done') return 'badge success'
  if (status === 'running') return 'badge warn'
  if (status === 'cancelled') return 'badge muted'
  return 'badge danger'
}

async function loadRuns() {
  try {
    const data = await api.get(
      `/api/backtest/runs${qs({ limit: pageSize, offset: (page.value - 1) * pageSize })}`
    )
    runs.value = data.runs || []
    total.value = Number(data.total ?? runs.value.length)
    if (!selected.value && runs.value.length) {
      await selectRun(runs.value[0].run_id)
    } else if (running.value) {
      const current = runs.value.find((r) => r.run_id === selected.value)
      if (current?.status === 'done' && report.value.run_id !== selected.value) {
        await selectRun(selected.value)
      }
    }
  } catch (e: any) {
    error.value = e?.message || '回测列表加载失败'
  }
}

async function changePage(next: number) {
  page.value = next
  await loadRuns()
}

async function selectRun(runId: string) {
  selected.value = runId
  try {
    const [detail, rep, eq, tr] = await Promise.all([
      api.get(`/api/backtest/runs/${runId}`),
      api.get(`/api/backtest/runs/${runId}/report`),
      api.get(`/api/backtest/runs/${runId}/equity`),
      api.get(`/api/backtest/runs/${runId}/trades`)
    ])
    run.value = detail
    report.value = rep
    equityRows.value = eq.rows || []
    trades.value = tr.trades || []
  } catch (e: any) {
    error.value = e?.message || '回测详情加载失败'
  }
}

async function createRun() {
  busy.value = true
  error.value = ''
  note.value = ''
  try {
    const result = await api.post('/api/backtest/runs', {
      start: start.value || null,
      end: end.value || null,
      capital: toNumber(capital.value),
      adaptive: adaptive.value,
      auction_mode: auctionMode.value,
      max_positions: toNumber(maxPositions.value),
      max_per_theme: toNumber(maxPerTheme.value),
      slippage_bps: toNumber(slippageBps.value),
      allow_weak_trade: allowWeak.value,
      include_gem_star: includeGemStar.value,
      strategies: strategyFlags.value
    })
    note.value = `已提交回测 ${result.run_id}（${result.start} ~ ${result.end}），后台执行中…`
    selected.value = result.run_id
    page.value = 1
    await loadRuns()
  } catch (e: any) {
    error.value = e?.message || '提交失败'
  } finally {
    busy.value = false
  }
}

async function cancelRun() {
  if (!selected.value) return
  try {
    const result = await api.post(`/api/backtest/runs/${selected.value}/cancel`)
    note.value = result.note || '已请求取消'
    await loadRuns()
  } catch (e: any) {
    error.value = e?.message || '取消失败'
  }
}

const equityOption = computed(() => {
  const rows = equityRows.value
  return {
    backgroundColor: 'transparent',
    tooltip: { trigger: 'axis', backgroundColor: 'rgba(10,17,32,0.95)', textStyle: { color: '#e6edf7', fontSize: 12 } },
    legend: { top: 0, textStyle: { color: '#93a4bd', fontSize: 11 } },
    grid: { left: 56, right: 48, top: 30, bottom: 26 },
    xAxis: {
      type: 'category', data: rows.map((r) => r.date),
      axisLabel: { color: '#93a4bd', fontSize: 10, formatter: (v: string) => formatMonthDay(v) },
      axisLine: { lineStyle: { color: 'rgba(148,163,184,0.3)' } }
    },
    yAxis: [
      { type: 'value', name: '权益', scale: true, axisLabel: { color: '#93a4bd', fontSize: 10 }, splitLine: { lineStyle: { color: 'rgba(148,163,184,0.10)' } } },
      { type: 'value', name: '回撤%', axisLabel: { color: '#93a4bd', fontSize: 10, formatter: (v: number) => `${(v * 100).toFixed(0)}%` }, splitLine: { show: false } }
    ],
    series: [
      { name: '权益', type: 'line', smooth: true, symbol: 'none', data: rows.map((r) => r.equity), lineStyle: { color: '#38bdf8', width: 2 }, areaStyle: { color: 'rgba(56,189,248,0.10)' } },
      { name: '回撤', type: 'line', yAxisIndex: 1, smooth: true, symbol: 'none', data: rows.map((r) => -(Number(r.drawdown) || 0)), lineStyle: { color: '#ef4444', width: 1 } }
    ]
  }
})

const monthlyOption = computed(() => {
  const monthly = report.value.monthly_returns || {}
  const keys = Object.keys(monthly).sort()
  return {
    backgroundColor: 'transparent',
    tooltip: {
      trigger: 'axis', backgroundColor: 'rgba(10,17,32,0.95)', textStyle: { color: '#e6edf7', fontSize: 12 },
      formatter: (p: any) => `${p[0].name}：${(p[0].value * 100).toFixed(2)}%`
    },
    grid: { left: 48, right: 20, top: 20, bottom: 28 },
    xAxis: {
      type: 'category', data: keys,
      axisLabel: { color: '#93a4bd', fontSize: 10 },
      axisLine: { lineStyle: { color: 'rgba(148,163,184,0.2)' } }
    },
    yAxis: {
      type: 'value',
      axisLabel: { color: '#93a4bd', fontSize: 10, formatter: (v: number) => `${(v * 100).toFixed(0)}%` },
      splitLine: { lineStyle: { color: 'rgba(148,163,184,0.10)' } }
    },
    series: [{
      type: 'bar', data: keys.map((k) => monthly[k]), barMaxWidth: 22,
      itemStyle: { color: (p: any) => (p.value >= 0 ? '#f87171' : '#34d399'), borderRadius: [4, 4, 0, 0] },
      label: { show: true, position: 'top', color: '#cbd5e1', fontSize: 9, formatter: (p: any) => `${(p.value * 100).toFixed(1)}%` }
    }]
  }
})

function startPolling() {
  timer = window.setInterval(() => {
    if (running.value) loadRuns()
  }, 5000)
}

onMounted(async () => {
  await initDates()
  await loadRuns()
  startPolling()
})

onBeforeUnmount(() => {
  if (timer) window.clearInterval(timer)
})
</script>

<template>
  <div>
    <div class="error-box" v-if="error">{{ error }}</div>
    <div class="error-box" v-if="note" style="border-color: rgba(56,189,248,0.45); background: rgba(56,189,248,0.08); color: #bae6fd">{{ note }}</div>

    <div class="page-head">
      <div>
        <h1>回测与参数验证</h1>
        <div class="desc">自研轻量事件回测：T+1、涨跌停不可成交、竞价质量 real/proxy/none 区分；报告附预测方向命中率。</div>
      </div>
      <div class="toolbar">
        <el-button :disabled="busy" @click="loadRuns">刷新列表</el-button>
        <el-button v-if="run.status === 'running'" type="danger" @click="cancelRun">取消回测</el-button>
      </div>
    </div>

    <div class="panel">
      <div class="panel-head">
        <div class="panel-title">新建回测</div>
        <span class="tiny muted">不指定日期时读取配置中的 start/end</span>
      </div>
      <div class="panel-body">
        <el-form class="backtest-form" label-position="top">
          <div class="grid grid-4">
            <el-form-item label="开始日期">
              <el-date-picker v-model="start" type="date" value-format="YYYY-MM-DD" format="YYYY-MM-DD" placeholder="开始日期" />
            </el-form-item>
            <el-form-item label="结束日期">
              <el-date-picker v-model="end" type="date" value-format="YYYY-MM-DD" format="YYYY-MM-DD" placeholder="结束日期" />
            </el-form-item>
            <el-form-item label="初始资金">
              <el-input-number v-model="capital" :min="0" :step="10000" controls-position="right" />
            </el-form-item>
            <el-form-item label="竞价模式">
              <el-select v-model="auctionMode">
                <el-option value="archive_first" label="优先真实归档，缺失用开盘价代理" />
                <el-option value="proxy" label="只用开盘价代理" />
                <el-option value="none" label="关闭竞价过滤" />
              </el-select>
            </el-form-item>
            <el-form-item label="最大持仓数">
              <el-input-number v-model="maxPositions" :min="1" :max="20" controls-position="right" />
            </el-form-item>
            <el-form-item label="单题材上限">
              <el-input-number v-model="maxPerTheme" :min="1" :max="20" controls-position="right" />
            </el-form-item>
            <el-form-item label="滑点（bps）">
              <el-input-number v-model="slippageBps" :min="0" :max="200" controls-position="right" />
            </el-form-item>
            <el-form-item label="自适应参数">
              <el-radio-group v-model="adaptive">
                <el-radio-button :value="false">关闭</el-radio-button>
                <el-radio-button :value="true">开启</el-radio-button>
              </el-radio-group>
            </el-form-item>
          </div>
        </el-form>
        <div class="tiny muted" style="margin-top:4px">选股与一键选强同源：主线强度 Top N；策略开关只影响加分项。</div>
        <div class="strategy-flags" style="margin-top:12px">
          <el-checkbox v-for="(enabled, name) in strategyFlags" :key="name" v-model="strategyFlags[name]" class="strategy-flag">
            {{ strategyLabel(name) }}
          </el-checkbox>
          <el-checkbox v-model="allowWeak" class="strategy-flag">弱市试错（Top3 · 总仓≤10%）</el-checkbox>
          <el-checkbox v-model="includeGemStar" class="strategy-flag">含创业板/科创板</el-checkbox>
        </div>
        <div class="toolbar" style="margin-top:12px">
          <el-button type="primary" :loading="busy" @click="createRun">提交回测</el-button>
          <span class="tiny muted">回测在后台线程执行，可关闭页面后回来查看</span>
        </div>
      </div>
    </div>

    <div class="panel" style="margin-top:16px">
      <div class="panel-head">
        <div class="panel-title">历史回测</div>
        <span class="tiny muted">选中行查看详情与报告</span>
      </div>
      <div class="panel-body tight">
        <div class="scroll-x">
          <table class="tbl" v-if="runs.length">
            <thead><tr><th>Run ID</th><th>创建时间</th><th>区间</th><th class="num">初始资金</th><th>自适应</th><th>状态</th><th class="num">总收益</th><th class="num">胜率</th><th class="num">笔数</th><th class="num">最大回撤</th><th class="num">Sharpe</th></tr></thead>
            <tbody>
              <tr v-for="r in runs" :key="r.run_id" @click="selectRun(r.run_id)" style="cursor:pointer"
                :class="{ highlight: r.run_id === selected }">
                <td class="mono tiny nowrap">{{ r.run_id }}</td>
                <td class="tiny muted nowrap">{{ formatDateTime(r.created_at) }}</td>
                <td class="tiny nowrap">{{ r.start_date }} ~ {{ r.end_date }}</td>
                <td class="num">{{ num(r.capital, 0) }}</td>
                <td><span class="badge" :class="r.adaptive ? 'info' : 'muted'">{{ r.adaptive ? '开' : '关' }}</span></td>
                <td><span :class="statusClass(r.status)">{{ r.status }}</span></td>
                <td class="num" :class="trendClass(r.metrics?.total_return)">{{ pct(r.metrics?.total_return) }}</td>
                <td class="num">{{ pct(r.metrics?.win_rate) }}</td>
                <td class="num">{{ num(r.metrics?.trades) }}</td>
                <td class="num down">{{ pct(r.metrics?.max_drawdown) }}</td>
                <td class="num">{{ num(r.metrics?.sharpe, 2) }}</td>
              </tr>
            </tbody>
          </table>
          <div class="empty" v-else>暂无回测记录，配置参数后提交</div>
        </div>
        <div class="pager" v-if="total > pageSize">
          <el-pagination
            layout="total, prev, pager, next"
            :total="total"
            :page-size="pageSize"
            :current-page="page"
            @current-change="changePage"
          />
        </div>
      </div>
    </div>

    <template v-if="selected && (report.run_id || run.run_id)">
      <div class="grid grid-4" style="margin-top:16px">
        <MetricCard label="总收益" :value="pct(metrics.total_return)" :tone="Number(metrics.total_return) >= 0 ? 'up' : 'down'" :foot="`年化 ${pct(metrics.annual_return)} · 超额 ${pct(metrics.excess_return)}`" />
        <MetricCard label="胜率 / 盈亏比" :value="`${pct(metrics.win_rate)} / ${num(metrics.profit_factor, 2)}`" :foot="`期望 ${pct(metrics.expectancy, 2)} · ${num(metrics.trades)} 笔`" />
        <MetricCard label="最大回撤" :value="pct(metrics.max_drawdown)" :tone="metrics.target_mdd_ok ? 'up' : 'down'" :foot="metrics.target_mdd_ok ? '满足 ≤25% 目标' : '超过 25% 目标'" />
        <MetricCard label="Sharpe / Calmar" :value="`${num(metrics.sharpe, 2)} / ${num(metrics.calmar, 2)}`" :foot="`平均暴露 ${pct(metrics.avg_exposure)} · 持有 ${num(metrics.avg_hold_days, 1)} 日`" />
      </div>

      <div class="grid grid-2" style="margin-top:16px">
        <div class="panel">
          <div class="panel-head">
            <div class="panel-title">权益与回撤</div>
            <span class="tiny muted">{{ equityRows.length }} 个交易日</span>
          </div>
          <div class="panel-body">
            <div class="empty" v-if="!equityRows.length">暂无权益曲线（回测可能仍在运行）</div>
            <EChart v-else :option="equityOption" class="chart" />
          </div>
        </div>
        <div class="panel">
          <div class="panel-head">
            <div class="panel-title">月度收益</div>
            <span class="tiny muted">按自然月</span>
          </div>
          <div class="panel-body">
            <div class="empty" v-if="!Object.keys(report.monthly_returns || {}).length">暂无月度收益</div>
            <EChart v-else :option="monthlyOption" class="chart" />
          </div>
        </div>
      </div>

      <div class="grid grid-3" style="margin-top:16px">
        <div class="panel">
          <div class="panel-head"><div class="panel-title">分策略</div></div>
          <div class="panel-body tight">
            <table class="tbl" v-if="(report.by_strategy || []).length">
              <thead><tr><th>策略</th><th class="num">笔数</th><th class="num">胜率</th><th class="num">期望</th></tr></thead>
              <tbody>
                <tr v-for="g in report.by_strategy" :key="g.key">
                  <td class="nowrap">{{ strategyLabel(g.key) }}</td><td class="num">{{ g.trades }}</td>
                  <td class="num">{{ pct(g.win_rate) }}</td><td class="num" :class="trendClass(g.expectancy)">{{ pct(g.expectancy, 2) }}</td>
                </tr>
              </tbody>
            </table>
            <div class="empty" v-else>暂无成交</div>
          </div>
        </div>
        <div class="panel">
          <div class="panel-head"><div class="panel-title">分情绪阶段</div></div>
          <div class="panel-body tight">
            <table class="tbl" v-if="(report.by_stage || []).length">
              <thead><tr><th>阶段</th><th class="num">笔数</th><th class="num">胜率</th><th class="num">期望</th></tr></thead>
              <tbody>
                <tr v-for="g in report.by_stage" :key="g.key">
                  <td class="nowrap">{{ g.key }}</td><td class="num">{{ g.trades }}</td>
                  <td class="num">{{ pct(g.win_rate) }}</td><td class="num" :class="trendClass(g.expectancy)">{{ pct(g.expectancy, 2) }}</td>
                </tr>
              </tbody>
            </table>
            <div class="empty" v-else>暂无成交</div>
          </div>
        </div>
        <div class="panel">
          <div class="panel-head"><div class="panel-title">竞价质量</div></div>
          <div class="panel-body tight">
            <table class="tbl" v-if="(report.by_auction_quality || []).length">
              <thead><tr><th>质量</th><th class="num">笔数</th><th class="num">胜率</th><th class="num">期望</th></tr></thead>
              <tbody>
                <tr v-for="g in report.by_auction_quality" :key="g.key">
                  <td class="nowrap">{{ g.key || 'none' }}</td><td class="num">{{ g.trades }}</td>
                  <td class="num">{{ pct(g.win_rate) }}</td><td class="num" :class="trendClass(g.expectancy)">{{ pct(g.expectancy, 2) }}</td>
                </tr>
              </tbody>
            </table>
            <div class="empty" v-else>暂无成交</div>
          </div>
        </div>
      </div>

      <div class="panel" style="margin-top:16px">
        <div class="panel-head">
          <div class="panel-title">预测方向命中</div>
          <span class="badge" :class="Number(report.forecast_eval?.accuracy) >= 0.5 ? 'success' : 'warn'">
            命中率 {{ pct(report.forecast_eval?.accuracy) }}
          </span>
        </div>
        <div class="panel-body tight">
          <div class="tiny muted" style="margin-bottom:8px">样本 {{ report.forecast_eval?.samples ?? 0 }} 天；预测概率最大方向 vs 次日实际方向</div>
          <div class="scroll-y" style="max-height:220px">
            <table class="tbl" v-if="(report.forecast_eval?.rows || []).length">
              <thead><tr><th>日期</th><th>预测</th><th>实际</th><th>命中</th><th class="num">样本</th></tr></thead>
              <tbody>
                <tr v-for="r in report.forecast_eval.rows" :key="r.date">
                  <td class="nowrap">{{ r.date }}</td><td>{{ r.predicted }}</td>
                  <td>{{ r.actual }}</td>
                  <td><span class="badge" :class="r.hit ? 'success' : 'muted'">{{ r.hit ? '命中' : '未中' }}</span></td>
                  <td class="num">{{ r.samples }}</td>
                </tr>
              </tbody>
            </table>
            <div class="empty" v-else>暂无预测样本（需要 cycle_forecast 与次日行情）</div>
          </div>
        </div>
      </div>

      <div class="panel" style="margin-top:16px">
        <div class="panel-head">
          <div class="panel-title">成交明细</div>
          <span class="tiny muted">{{ trades.length }} 笔（最近 120 笔，时间倒序）</span>
        </div>
        <div class="panel-body tight">
          <div class="scroll-x">
            <table class="tbl" v-if="trades.length">
              <thead><tr><th class="num">#</th><th>代码</th><th>名称</th><th>策略</th><th>阶段</th><th>买入</th><th>卖出</th><th class="num">买价</th><th class="num">卖价</th><th class="num">收益</th><th class="num">持有</th><th>竞价</th><th>卖出原因</th></tr></thead>
              <tbody>
                <tr v-for="t in recentTrades" :key="`${t.run_id}-${t.seq}`">
                  <td class="num muted">{{ t.seq }}</td>
                  <td class="mono nowrap">{{ t.code }}</td>
                  <td class="nowrap">{{ t.name }}</td>
                  <td class="tiny">{{ strategyLabel(t.strategy) }}</td>
                  <td class="tiny">{{ t.stage }}</td>
                  <td class="tiny nowrap">{{ t.buy_date }}</td>
                  <td class="tiny nowrap">{{ t.sell_date }}</td>
                  <td class="num">{{ num(t.buy_price, 2) }}</td>
                  <td class="num">{{ num(t.sell_price, 2) }}</td>
                  <td class="num" :class="trendClass(t.ret)">{{ signed(t.ret * 100, 2) }}%</td>
                  <td class="num">{{ num(t.hold_days) }}</td>
                  <td><span class="badge muted">{{ t.auction_quality || 'none' }}</span></td>
                  <td class="tiny muted" style="max-width:240px">{{ t.reason }}</td>
                </tr>
              </tbody>
            </table>
            <div class="empty" v-else>暂无成交</div>
          </div>
        </div>
        <div class="panel-foot">
          报告区分真实竞价 / 代理开盘价 / 无竞价，避免把代理口径当成真实竞价业绩；参数版本 {{ report.param_versions ? Object.keys(report.param_versions).length : 0 }} 个。
        </div>
      </div>
    </template>
  </div>
</template>

<style scoped lang="less">
.backtest-form :deep(.el-form-item) { margin-bottom: 0; }
.backtest-form :deep(.el-date-editor),
.backtest-form :deep(.el-input-number),
.backtest-form :deep(.el-select) { width: 100%; }
.backtest-form :deep(.el-radio-group) { display: flex; width: 100%; }
.backtest-form :deep(.el-radio-button) { flex: 1 1 0; }
.backtest-form :deep(.el-radio-button__inner) { width: 100%; }

.strategy-flags { display: flex; flex-wrap: wrap; gap: 6px; }
.strategy-flag {
  --el-checkbox-height: 24px;
  margin-right: 0;
  padding: 3px 10px;
  border: 1px solid rgba(56, 189, 248, 0.22);
  border-radius: 6px;
  background: rgba(56, 189, 248, 0.10);
}
.strategy-flag :deep(.el-checkbox__label) { font-size: 11px; color: #bae6fd; }

.pager { display: flex; justify-content: flex-end; margin-top: 12px; }
</style>
