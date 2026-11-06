<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api } from '../../../api'
import { num, pct } from '../../../format'

const props = withDefaults(defineProps<{ open?: boolean }>(), { open: false })

const emit = defineEmits<{
  (e: 'update:open', value: boolean): void
  (e: 'update:dataDate', value: string): void
}>()

const status = ref<any>({})
const coverage = ref<any>({})
const statusLoading = ref(false)
const statusError = ref('')
const syncBusy = ref(false)
const syncMode = ref('')
const job = ref<any | null>(null)
const syncNote = ref('')
const syncError = ref('')
let pollTimer: number | undefined

const coverageSummary = computed(() => coverage.value?.summary || status.value?.coverage?.daily || {})
const badDays = computed<any[]>(() => coverage.value?.bad_days || status.value?.coverage?.bad_days || [])
const quality = computed(() => status.value?.quality || {})
const poolTables = computed(() => Object.entries<any[]>(quality.value.pool_quality || {}))
const indexQuality = computed<Record<string, string>>(() => quality.value.index_quality || {})
const recentMissing = computed<string[]>(() => status.value?.gaps?.recent_missing_days || [])
const dataDate = computed(() =>
  String(coverageSummary.value?.end || status.value?.coverage?.market?.latest || '')
)

async function loadStatus() {
  statusLoading.value = true
  statusError.value = ''
  try {
    const [statusData, coverageData] = await Promise.all([
      api.get('/api/data/status'),
      api.get('/api/data/coverage')
    ])
    status.value = statusData
    coverage.value = coverageData
  } catch (e: any) {
    statusError.value = e?.message || '覆盖状态加载失败'
  } finally {
    statusLoading.value = false
  }
}

function jobStatusClass(value?: string) {
  if (value === 'done') return 'badge success'
  if (value === 'failed' || value === 'error') return 'badge danger'
  if (value === 'running' || value === 'queued') return 'badge warn'
  return 'badge muted'
}

const jobProgress = computed(() => {
  const p = job.value?.progress || {}
  const parts: string[] = []
  if (p.stage) parts.push(`阶段 ${p.stage}`)
  if (p.done != null) {
    parts.push(`完成 ${num(p.done)}${p.total != null ? ` / ${num(p.total)}` : ''}`)
  }
  if (p.written != null) parts.push(`写入 ${num(p.written)}`)
  if (p.failed != null) parts.push(`失败 ${num(p.failed)}`)
  if (p.message) parts.push(String(p.message))
  return parts.join(' · ')
})

const progressPct = computed(() => {
  const p = job.value?.progress || {}
  const total = Number(p.total || 0)
  const done = Number(p.done || 0)
  if (!total || total <= 0) return 0
  return Math.max(0, Math.min(100, Math.round((done / total) * 100)))
})

function stopPolling() {
  if (pollTimer) {
    window.clearInterval(pollTimer)
    pollTimer = undefined
  }
}

function finishJob(statusValue: string) {
  stopPolling()
  syncBusy.value = false
  syncMode.value = ''
  const result = job.value?.result || {}
  if (statusValue === 'failed' || statusValue === 'error') {
    syncError.value = job.value?.error || job.value?.progress?.message || '补缺口任务失败'
  } else if (statusValue === 'done') {
    const rangeText = result.start && result.end ? `（${result.start} ~ ${result.end}）` : ''
    const written = result.daily_bars ?? result.written
    syncNote.value = `补缺口任务完成${rangeText}${written != null ? `，写入 ${num(written)} 行` : ''}；覆盖状态已刷新。`
  } else {
    syncNote.value = `补缺口任务状态：${statusValue || '未知'}`
  }
  void loadStatus()
}

async function pollJob(jobId: string) {
  try {
    const data = await api.get(`/api/data/sync/jobs/${jobId}`)
    if (!job.value || job.value.job_id !== jobId) return
    job.value = data
    const state = String(data.status || '')
    if (['done', 'failed', 'error', 'cancelled'].includes(state)) finishJob(state)
  } catch (e: any) {
    stopPolling()
    syncBusy.value = false
    syncMode.value = ''
    syncError.value = e?.message || '任务进度查询失败'
  }
}

function startPolling(jobId: string) {
  stopPolling()
  pollTimer = window.setInterval(() => pollJob(jobId), 2500)
}

async function syncToday() {
  if (syncBusy.value) return
  syncBusy.value = true
  syncMode.value = 'daily'
  syncError.value = ''
  syncNote.value = ''
  job.value = null
  try {
    const result = await api.post('/api/data/sync', { scope: 'daily' })
    const counts = result.sync || {}
    syncNote.value = `今日同步完成（${counts.date || result.date || '-'}），日线写入 ${num(counts.daily_bars)} 行。`
    await loadStatus()
  } catch (e: any) {
    syncError.value = e?.message || '同步今日失败'
  } finally {
    syncBusy.value = false
    syncMode.value = ''
  }
}

async function syncHistory() {
  if (syncBusy.value) return
  syncBusy.value = true
  syncMode.value = 'history'
  syncError.value = ''
  syncNote.value = ''
  job.value = null
  try {
    const result = await api.post('/api/data/sync', {
      scope: 'history',
      start: '2023-01-01'
    })
    if (result?.job_id) {
      job.value = result.job || { job_id: result.job_id, status: 'running', progress: {}, result: {} }
      syncNote.value = `已提交补缺口任务 ${result.job_id}，后台执行中…`
      startPolling(result.job_id)
    } else {
      syncNote.value = '补缺口已完成。'
      syncBusy.value = false
      syncMode.value = ''
      await loadStatus()
    }
  } catch (e: any) {
    syncError.value = e?.message || '补缺口任务提交失败'
    syncBusy.value = false
    syncMode.value = ''
  }
}

watch(dataDate, (value) => emit('update:dataDate', value), { immediate: true })

onMounted(() => {
  void loadStatus()
})

onBeforeUnmount(() => {
  stopPolling()
})
</script>

<template>
  <div class="data-status-drawer">
    <div class="terminal-drawer-backdrop" v-if="props.open" @click="emit('update:open', false)"></div>
    <aside class="terminal-drawer" v-if="props.open">
      <div class="terminal-drawer-head">
        <div class="panel-title">数据状态</div>
        <button class="btn btn-sm" @click="emit('update:open', false)">关闭</button>
      </div>
      <div class="terminal-drawer-body">
        <div class="error-box" v-if="statusError">{{ statusError }}</div>
        <div class="error-box" v-if="syncError">{{ syncError }}</div>
        <div
          class="error-box"
          v-if="syncNote"
          style="border-color: rgba(56, 189, 248, 0.45); background: rgba(56, 189, 248, 0.08); color: #bae6fd"
        >
          {{ syncNote }}
        </div>

        <div class="chips" style="margin-bottom: 12px">
          <button class="btn btn-sm" @click="loadStatus" :disabled="statusLoading || syncBusy">
            {{ statusLoading ? '刷新中…' : '刷新' }}
          </button>
          <button class="btn btn-sm btn-primary" @click="syncToday" :disabled="syncBusy">
            {{ syncMode === 'daily' ? '同步中…' : '同步今日' }}
          </button>
          <button class="btn btn-sm" @click="syncHistory" :disabled="syncBusy">
            {{ syncMode === 'history' ? '补缺口中…' : '补缺口' }}
          </button>
        </div>

        <div v-if="job" class="advice-item" style="margin-bottom: 12px">
          <div class="grow">
            <div class="name">
              补缺口任务 <span class="mono tiny">{{ job.job_id }}</span>
              <span class="badge" :class="jobStatusClass(job.status)" style="margin-left: 6px">{{ job.status || '-' }}</span>
            </div>
            <div class="reason">{{ jobProgress || job.error || '等待进度…' }}</div>
            <div class="riskbar" v-if="progressPct" style="margin-top: 8px">
              <span :style="{ width: progressPct + '%' }"></span>
            </div>
            <div class="tiny muted" v-if="job.result?.daily_bars != null" style="margin-top: 4px">
              写入 {{ num(job.result.daily_bars) }} 行
            </div>
          </div>
        </div>

        <div class="loading" v-if="statusLoading && !status.ready">覆盖状态加载中…</div>
        <template v-else>
          <div class="grid grid-4">
            <div class="stat">
              <div class="stat-label">数据范围</div>
              <div class="stat-value small">{{ coverageSummary.start || '-' }}</div>
              <div class="stat-foot">至 {{ coverageSummary.end || '-' }}</div>
            </div>
            <div class="stat">
              <div class="stat-label">股票总数</div>
              <div class="stat-value small">{{ num(status.counts?.stock_basic) }}</div>
              <div class="stat-foot">有行情 {{ num(status.coverage?.universe?.distinct_codes) }} 只</div>
            </div>
            <div class="stat">
              <div class="stat-label">平均覆盖率</div>
              <div class="stat-value small">{{ pct(coverageSummary.avg_coverage) }}</div>
              <div class="stat-foot">
                最低 {{ pct(coverageSummary.min_coverage) }} · 阈值 {{ pct(coverageSummary.threshold) }}
              </div>
            </div>
            <div class="stat">
              <div class="stat-label">坏交易日</div>
              <div class="stat-value small" :class="badDays.length ? 'down' : ''">{{ num(coverageSummary.bad_days) }}</div>
              <div class="stat-foot">{{ num(coverageSummary.days) }} 个交易日</div>
            </div>
          </div>

          <div class="grid grid-4" style="margin-top: 12px">
            <div>
              <div class="tiny muted">复权因子缺失</div>
              <div class="strong" style="margin-top: 4px">{{ num(quality.adj_factors_missing) }}</div>
            </div>
            <div>
              <div class="tiny muted">OHLC 非法</div>
              <div class="strong" style="margin-top: 4px">{{ num(quality.ohlc_invalid) }}</div>
            </div>
            <div>
              <div class="tiny muted">pct_chg 异常</div>
              <div class="strong" style="margin-top: 4px">{{ num(quality.pct_chg_mismatch) }}</div>
            </div>
            <div>
              <div class="tiny muted">近 120 日行情缺口</div>
              <div class="strong" style="margin-top: 4px">{{ recentMissing.length }} 天</div>
            </div>
          </div>

          <div class="tiny muted" style="margin-top: 14px">情绪池质量</div>
          <div class="chips" style="margin-top: 6px" v-if="poolTables.length">
            <template v-for="[table, items] in poolTables" :key="table">
              <span class="chip muted" v-for="it in items" :key="table + '-' + it.quality">
                {{ table }} · {{ it.quality || '-' }} {{ num(it.n) }}
              </span>
            </template>
          </div>
          <div class="tiny muted" v-else style="margin-top: 4px">暂无情绪池分布数据。</div>

          <div class="tiny muted" style="margin-top: 12px">指数质量</div>
          <div class="chips" style="margin-top: 6px">
            <span class="chip muted" v-for="(value, code) in indexQuality" :key="code">{{ code }} · {{ value }}</span>
          </div>

          <div class="panel" style="margin-top: 16px">
            <div class="panel-head">
              <div class="panel-title">坏交易日与缺口</div>
              <span class="tiny muted">{{ badDays.length }} 天</span>
            </div>
            <div class="panel-body tight">
              <div class="scroll-x">
                <table class="tbl" v-if="badDays.length">
                  <thead>
                    <tr>
                      <th>日期</th>
                      <th class="num">应覆盖</th>
                      <th class="num">已覆盖</th>
                      <th class="num">覆盖率</th>
                      <th class="num">缺口数</th>
                      <th>缺失代码</th>
                      <th>原因</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="row in badDays" :key="row.date">
                      <td class="nowrap">{{ row.date }}</td>
                      <td class="num">{{ num(row.expected) }}</td>
                      <td class="num">{{ num(row.covered) }}</td>
                      <td class="num down">{{ pct(row.coverage) }}</td>
                      <td class="num">{{ num(row.missing_count) }}</td>
                      <td class="tiny muted">
                        {{ (row.missing_codes || []).slice(0, 10).join(' ') || '-' }}
                        <span v-if="(row.missing_codes || []).length > 10">…</span>
                      </td>
                      <td class="tiny muted">{{ row.reason || '-' }}</td>
                    </tr>
                  </tbody>
                </table>
                <div class="empty" v-else>无坏交易日。</div>
              </div>
            </div>
          </div>

          <div class="chips" style="margin-top: 12px" v-if="recentMissing.length">
            <span class="chip muted" v-for="d in recentMissing.slice(0, 12)" :key="d">{{ d }}</span>
          </div>
          <div class="note" style="margin-top: 10px">
            “补缺口”按 2023-01-01 至最新交易日执行历史回补；长任务在后台运行，完成后自动刷新覆盖状态。
          </div>
        </template>
      </div>
    </aside>
  </div>
</template>

<style scoped lang="less">
.terminal-drawer-backdrop { position: fixed; inset: 0; z-index: 100; background: rgba(2, 8, 23, 0.62); }
.terminal-drawer {
  position: fixed; right: 0; top: 0; z-index: 101;
  height: 100vh; width: min(440px, 92vw);
  overflow-y: auto; background: #0c1526;
  border-left: 1px solid var(--border);
  box-shadow: -18px 0 48px rgba(2, 8, 23, 0.62);
}
.terminal-drawer-head {
  position: sticky; top: 0; z-index: 2;
  .flex-between();
  gap: 10px;
  padding: 14px 16px; border-bottom: 1px solid var(--border);
  background: #0c1526;
}
.terminal-drawer-body { padding: 14px 16px 32px; }

@media (max-width: 900px) {
  .terminal-drawer { width: 100vw; }
}
</style>
