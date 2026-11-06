<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import EChart from '../../../components/EChart.vue'
import { api, qs } from '../../../api'
import { formatTime, money, num, pct, pctNum, stageColor, trendClass } from '../../../format'

const props = withDefaults(
  defineProps<{
    date?: string
    refreshToken?: number
  }>(),
  {
    date: '',
    refreshToken: 0
  }
)

const data = ref<any>({ available: false, market: {}, themes: [], stocks: [] })
const history = ref<any[]>([])
const loading = ref(false)
const error = ref('')
const theme = ref<{ code: string; name: string }>({ code: '', name: '' })
const collapsed = ref(true)
let timer: number | undefined

async function load() {
  loading.value = true
  error.value = ''
  try {
    const [status, hist] = await Promise.all([
      api.get(`/api/intraday/status${qs({ date: props.date })}`),
      api.get(`/api/intraday/history${qs({ date: props.date })}`)
    ])
    data.value = status || { available: false, market: {}, themes: [], stocks: [] }
    history.value = (hist && hist.rows) || []
    collapsed.value = !data.value.available
  } catch (e: any) {
    // 盘中接口失败只提示，不影响主驾驶舱
    error.value = e?.message || '盘中数据加载失败'
  } finally {
    loading.value = false
  }
}

function selectTheme(item: any) {
  theme.value = { code: item.theme_code || '', name: item.theme_name || '' }
}

const market = computed(() => data.value.market || {})
const themes = computed(() => (data.value.themes || []).slice(0, 10))
const stocks = computed(() => (data.value.stocks || []).slice(0, 10))
const time = computed(() => formatTime(data.value.ts, ''))
const next = computed(() => formatTime(data.value.next_sync))
const trading = computed(() => {
  const status = data.value.market_status
  return status === '交易中' || status === '集合竞价'
})
const show = computed(() => Boolean(data.value.available) || trading.value)

function statusClass(status?: string) {
  if (status === '交易中') return 'badge success'
  if (status === '集合竞价') return 'badge warn'
  return 'badge muted'
}

function stateClass(state?: string) {
  if (state === '加强') return 'badge success'
  if (state === '发酵') return 'badge danger'
  if (state === '分歧') return 'badge warn'
  return 'badge muted'
}

function stockState(stock: any) {
  if (stock.is_dt) return { label: '跌停', cls: 'badge success' }
  if (stock.is_zt) return { label: '涨停', cls: 'badge danger' }
  if (stock.is_broken) return { label: '炸板', cls: 'badge warn' }
  const pct = Number(stock.pct_chg)
  if (!Number.isNaN(pct) && pct >= 5) return { label: '强势', cls: 'badge danger' }
  if (!Number.isNaN(pct) && pct <= -5) return { label: '弱势', cls: 'badge success' }
  return { label: '普通', cls: 'badge muted' }
}

const option = computed(() => {
  const rows = history.value || []
  const times = rows.map((r: any) => formatTime(r.ts))
  return {
    backgroundColor: 'transparent',
    tooltip: {
      trigger: 'axis',
      backgroundColor: 'rgba(10,17,32,0.95)',
      borderColor: 'rgba(148,163,184,0.3)',
      textStyle: { color: '#e6edf7', fontSize: 12 },
      formatter: (params: any[]) => {
        const row = rows[params[0]?.dataIndex ?? 0] || {}
        return `${formatTime(row.ts)}　<b>${row.stage_est || '-'}</b><br/>涨停 ${num(row.zt_count)} / 炸板 ${num(row.broken_count)} / 跌停 ${num(row.dt_count)}<br/>上涨 ${num(row.up_count)} / 下跌 ${num(row.down_count)}<br/>热度 ${num(row.heat, 1)}　成交额 ${money(row.total_amount)}`
      }
    },
    legend: { top: 0, textStyle: { color: '#93a4bd', fontSize: 11 } },
    grid: { left: 40, right: 42, top: 32, bottom: 24 },
    xAxis: {
      type: 'category',
      data: times,
      axisLine: { lineStyle: { color: 'rgba(148,163,184,0.3)' } },
      axisLabel: { color: '#93a4bd', fontSize: 10 }
    },
    yAxis: [
      {
        type: 'value', name: '家数',
        nameTextStyle: { color: '#93a4bd', fontSize: 10 },
        axisLabel: { color: '#93a4bd', fontSize: 10 },
        splitLine: { lineStyle: { color: 'rgba(148,163,184,0.10)' } }
      },
      {
        type: 'value', name: '热度', max: 100,
        nameTextStyle: { color: '#93a4bd', fontSize: 10 },
        axisLabel: { color: '#93a4bd', fontSize: 10 },
        splitLine: { show: false }
      }
    ],
    series: [
      {
        name: '涨停',
        type: 'bar',
        yAxisIndex: 0,
        data: rows.map((r: any) => r.zt_count),
        itemStyle: { color: 'rgba(239,68,68,0.42)' },
        barMaxWidth: 7
      },
      {
        name: '炸板',
        type: 'bar',
        yAxisIndex: 0,
        data: rows.map((r: any) => r.broken_count),
        itemStyle: { color: 'rgba(245,158,11,0.45)' },
        barMaxWidth: 7
      },
      {
        name: '热度',
        type: 'line',
        yAxisIndex: 1,
        smooth: true,
        symbol: 'circle',
        symbolSize: 4,
        data: rows.map((r: any) => r.heat),
        lineStyle: { color: '#38bdf8', width: 2 },
        itemStyle: { color: '#38bdf8' }
      }
    ]
  }
})

watch(() => [props.date, props.refreshToken], () => { void load() })

onMounted(() => {
  void load()
  // 交易时段每 30 秒刷新盘中面板；收盘后不自动轮询
  timer = window.setInterval(() => {
    if (trading.value) void load()
  }, 30_000)
})

onBeforeUnmount(() => {
  if (timer) window.clearInterval(timer)
})
</script>

<template>
  <div class="panel intraday-panel" v-if="show">
    <div class="panel-head intraday-head">
      <div class="panel-title">
        盘中实时
        <button class="btn btn-sm intraday-toggle" @click="collapsed = !collapsed">
          {{ collapsed ? '展开' : '收起' }}
        </button>
      </div>
      <div class="intraday-head-meta tiny muted">
        <span class="badge" :class="statusClass(data.market_status)">
          <span class="live-dot" :class="{ off: !trading }"></span>
          {{ data.market_status || '休市' }}
        </span>
        <span>最近 {{ time || '-' }}</span>
        <span>下次 {{ next }}</span>
        <span v-if="loading" class="tiny muted">刷新中…</span>
      </div>
    </div>
    <div class="panel-body" v-show="!collapsed">
      <div class="empty" v-if="!data.available">
        暂无盘中数据：交易时段每 3 分钟自动抓取，需确保调度器已启动（一键启动会自动启用）
      </div>
      <template v-else>
        <div class="intraday-metrics">
          <div class="metric">
            <span class="k">涨停</span>
            <span class="v up">{{ num(market.zt_count) }}</span>
          </div>
          <div class="metric">
            <span class="k">跌停</span>
            <span class="v down">{{ num(market.dt_count) }}</span>
          </div>
          <div class="metric">
            <span class="k">炸板</span>
            <span class="v">{{ num(market.broken_count) }}</span>
          </div>
          <div class="metric">
            <span class="k">上涨 / 下跌</span>
            <span class="v small">
              <span class="up">{{ num(market.up_count) }}</span>
              /
              <span class="down">{{ num(market.down_count) }}</span>
            </span>
          </div>
          <div class="metric">
            <span class="k">成交额</span>
            <span class="v small">{{ money(market.total_amount) }}</span>
          </div>
          <div class="metric">
            <span class="k">热度</span>
            <span class="v">{{ num(market.heat, 1) }}</span>
          </div>
          <div class="metric">
            <span class="k">预估阶段</span>
            <span class="v small" :style="{ color: stageColor(market.stage_est) }">
              {{ market.stage_est || '-' }}
            </span>
          </div>
          <div class="metric">
            <span class="k">最高板</span>
            <span class="v">{{ num(market.max_board) }}</span>
          </div>
          <div class="metric">
            <span class="k">昨涨停对比</span>
            <span class="v small">{{ pct(market.zt_ratio) }}</span>
            <span class="k" v-if="market.prev_zt_count != null">昨涨停 {{ num(market.prev_zt_count) }} 家</span>
          </div>
        </div>

        <div class="intraday-grid">
          <div class="intraday-chart-card">
            <div class="intraday-subhead">
              <span>盘中走势</span>
              <span class="tiny muted">涨停 / 炸板（家数） · 热度（右轴）</span>
            </div>
            <div class="empty" v-if="!history.length">暂无盘中走势</div>
            <EChart v-else :option="option" class="intraday-chart" />
          </div>

          <div class="intraday-theme-list">
            <div class="intraday-subhead">
              <span>板块强度</span>
              <span class="tiny muted">{{ theme.name ? `已选 ${theme.name}` : '点击题材高亮' }}</span>
            </div>
            <div class="intraday-theme-row intraday-list-head">
              <span>题材</span>
              <span class="num">涨停</span>
              <span class="num">最高板</span>
              <span class="num">强度</span>
              <span class="num">动量</span>
              <span>状态</span>
            </div>
            <div class="intraday-theme-body">
              <button
                v-for="t in themes"
                :key="t.theme_code || t.theme_name"
                class="intraday-theme-row"
                :class="{ active: theme.code === t.theme_code }"
                @click="selectTheme(t)"
              >
                <span class="theme-cell" :title="t.theme_name">{{ t.theme_name }}</span>
                <span class="num up">{{ num(t.zt_count) }}</span>
                <span class="num">{{ t.max_board ? `${t.max_board}板` : '-' }}</span>
                <span class="num">{{ num(t.strength, 1) }}</span>
                <span class="num">{{ t.momentum > 0 ? `+${t.momentum}` : num(t.momentum) }}</span>
                <span><span :class="stateClass(t.theme_state)">{{ t.theme_state || '-' }}</span></span>
              </button>
              <div class="empty" v-if="!themes.length">暂无板块强度数据</div>
            </div>
          </div>

          <div class="intraday-stock-card">
            <div class="intraday-subhead">
              <span>活跃个股</span>
              <span class="tiny muted">前 10 只</span>
            </div>
            <div class="scroll-x">
              <table class="tbl intraday-stock-table" v-if="stocks.length">
                <thead>
                  <tr>
                    <th>代码</th>
                    <th>名称</th>
                    <th class="num">现价</th>
                    <th class="num">涨幅</th>
                    <th class="num">板数</th>
                    <th>状态</th>
                    <th class="num">成交额</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="s in stocks" :key="s.code">
                    <td class="mono tiny nowrap">{{ s.code }}</td>
                    <td class="nowrap strong">{{ s.name }}</td>
                    <td class="num">{{ num(s.price, 2) }}</td>
                    <td class="num" :class="trendClass(s.pct_chg)">{{ pctNum(s.pct_chg) }}</td>
                    <td class="num">
                      <span v-if="s.boards" class="badge" :class="s.boards >= 3 ? 'danger' : (s.boards >= 2 ? 'warn' : 'muted')">
                        {{ s.boards }}板
                      </span>
                      <span v-else class="muted">-</span>
                    </td>
                    <td>
                      <span :class="stockState(s).cls">{{ stockState(s).label }}</span>
                    </td>
                    <td class="num">{{ money(s.amount) }}</td>
                  </tr>
                </tbody>
              </table>
              <div class="empty" v-else>暂无活跃个股</div>
            </div>
          </div>
        </div>
      </template>
    </div>
    <div class="panel-foot" :style="error ? { color: '#fecaca' } : undefined">
      {{ error || '盘中数据每 3 分钟自动抓取；涨幅/金额为盘中快照，盘后以收盘数据为准。' }}
    </div>
  </div>
</template>

<style scoped lang="less">
.intraday-toggle { margin-left: 10px; }

.intraday-panel {
  .panel-body { padding: 14px 16px; }
}
.intraday-head {
  flex-wrap: wrap;
}
.intraday-head-meta {
  display: flex; align-items: center; gap: 10px; flex-wrap: wrap;

  .badge { gap: 6px; }
}

.intraday-metrics {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(96px, 1fr));
  gap: 8px;

  .metric {
    display: flex;
    flex-direction: column;
    gap: 4px;
    min-width: 0;
    padding: 8px 10px;
    border: 1px solid var(--border);
    border-radius: 9px;
    background: rgba(8, 15, 28, 0.4);

    .k {
      color: var(--muted);
      font-size: 10px;
      letter-spacing: 0.4px;
      .ellipsis();
    }

    .v {
      font-size: 18px;
      font-weight: 800;
      line-height: 1.15;
      .tabular-nums();
      .ellipsis();

      &.small { font-size: 14px; }
    }
  }
}

.intraday-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.25fr) minmax(0, 1fr) minmax(0, 1.15fr);
  gap: 12px;
  margin-top: 12px;
  align-items: start;
}
.intraday-chart-card,
.intraday-theme-list,
.intraday-stock-card {
  min-width: 0;
  overflow: hidden;
  .card-surface();
}
.intraday-subhead {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 10px;
  border-bottom: 1px solid var(--border);
  background: rgba(15, 23, 42, 0.72);
  color: #cbd5e1;
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.4px;

  .tiny { font-weight: 400; }
}
.intraday-chart { height: 220px; }
.intraday-chart-card,
.intraday-stock-card {
  .empty { padding: 24px 12px; }
}

.intraday-theme-row {
  display: grid;
  grid-template-columns: minmax(0, 2.4fr) 34px 40px 40px 34px 46px;
  align-items: center;
  gap: 4px;
  padding: 7px 10px;
  font-size: 11px;
  .tabular-nums();

  .theme-cell {
    min-width: 0;
    .ellipsis();
    font-weight: 600;
  }

  .num { text-align: right; }
  .badge { padding: 1px 6px; font-size: 10px; }
}
.intraday-list-head {
  color: var(--muted);
  font-size: 10px;
  letter-spacing: 0.4px;
  border-bottom: 1px solid var(--border);
  background: rgba(15, 23, 42, 0.5);
}
.intraday-theme-body {
  .scroll-area(190px);

  .intraday-theme-row {
    width: 100%;
    border: 0;
    border-bottom: 1px solid rgba(148, 163, 184, 0.08);
    background: transparent;
    color: var(--text);
    text-align: left;
    cursor: pointer;
    font-family: inherit;

    &:hover { background: rgba(56, 189, 248, 0.08); }
    &.active {
      background: linear-gradient(90deg, rgba(109, 40, 217, 0.55), rgba(76, 29, 149, 0.28));
      box-shadow: inset 3px 0 0 #a855f7;
    }
  }
}

.intraday-stock-card {
  .scroll-x { max-height: 250px; overflow-y: auto; }
}
.intraday-stock-table {
  th,
  td { padding: 7px 8px; font-size: 11px; }

  thead th { position: sticky; top: 0; z-index: 2; background: #101a2e; }
  .badge { padding: 1px 6px; font-size: 10px; }

  th.num,
  td.num { white-space: nowrap; }
}

@media (max-width: 1280px) {
  .intraday-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .intraday-chart-card { grid-column: span 2; }
  .intraday-chart { height: 200px; }
}
@media (max-width: 900px) {
  .intraday-grid { grid-template-columns: 1fr; }
  .intraday-chart-card { grid-column: span 1; }
  .intraday-metrics { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .intraday-head { align-items: flex-start; }
}
@media (max-width: 520px) {
  .intraday-metrics { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
</style>
