<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api } from '../../../api'
import { num, pct } from '../../../format'

const props = withDefaults(defineProps<{ open?: boolean }>(), { open: false })

const emit = defineEmits<{
  (e: 'update:open', value: boolean): void
  (e: 'update:dataDate', value: string): void
}>()

function onVisible(value: boolean) {
  if (!value) emit('update:open', false)
}

const status = ref<any>({})
const coverage = ref<any>({})
const statusLoading = ref(false)
const statusError = ref('')
const syncBusy = ref(false)
const syncMode = ref('')
const job = ref<any | null>(null)
const syncNote = ref('')
const syncError = ref('')
const startupSync = ref<any>({})
const startupSyncLoading = ref(false)
const startupStopping = ref(false)
let pollTimer: number | undefined
let startupTimer: number | undefined

const startupStatus = computed(() => String(startupSync.value?.status || 'idle'))

const startupStatusText = computed(() => {
  const map: Record<string, string> = {
    idle: '未运行',
    running: '自检中',
    partial: '部分完成',
    done: '已完成',
    cancelled: '已取消',
    failed: '失败'
  }
  return map[startupStatus.value] || startupStatus.value || '未运行'
})

const startupErrorText = computed(() => {
  const text = String(startupSync.value?.error || '')
  return text.length > 180 ? `${text.slice(0, 180)}…` : text
})

const startupPct = computed(() => {
  const total = Number(startupSync.value?.total || 0)
  const done = Number(startupSync.value?.done || 0)
  if (!total || total <= 0) return 0
  return Math.max(0, Math.min(100, Math.round((done / total) * 100)))
})

const fiveMinutes = computed(() => status.value?.coverage?.five_minutes)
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
  startupSyncLoading.value = true
  try {
    const [statusData, coverageData, startupData] = await Promise.all([
      api.get('/api/data/status'),
      api.get('/api/data/coverage'),
      // 启动自检状态单独取，失败不影响覆盖状态展示
      api.get('/api/data/startup-sync').catch(() => null)
    ])
    status.value = statusData
    coverage.value = coverageData
    if (startupData) startupSync.value = startupData
  } catch (e: any) {
    statusError.value = e?.message || '覆盖状态加载失败'
  } finally {
    statusLoading.value = false
    startupSyncLoading.value = false
  }
  syncStartupPolling()
}

function startupBadgeClass(value?: string) {
  const state = String(value || 'idle')
  if (state === 'running') return 'badge warn'
  if (state === 'done') return 'badge success'
  if (state === 'partial') return 'badge warn'
  if (state === 'failed' || state === 'cancelled') return 'badge danger'
  return 'badge muted'
}

function stopStartupPolling() {
  if (startupTimer) {
    window.clearInterval(startupTimer)
    startupTimer = undefined
  }
}

async function pollStartupSync() {
  try {
    const data = await api.get('/api/data/startup-sync')
    startupSync.value = data
  } catch {
    stopStartupPolling()
    return
  }
  if (String(startupSync.value?.status || '') === 'running') return
  // 自检结束后停止轮询，并刷新覆盖状态
  stopStartupPolling()
  await loadStatus()
}

function syncStartupPolling() {
  if (startupStatus.value !== 'running') {
    stopStartupPolling()
    return
  }
  if (startupTimer) return
  startupTimer = window.setInterval(() => void pollStartupSync(), 2500)
}

async function stopStartupSync() {
  if (startupStopping.value) return
  startupStopping.value = true
  syncError.value = ''
  syncNote.value = ''
  try {
    await api.post('/api/data/startup-sync/stop')
    syncNote.value = '已请求停止启动自检，当前批次结束后生效'
  } catch (e: any) {
    syncError.value = e?.message || '停止启动自检失败'
  } finally {
    startupStopping.value = false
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
  if (p.missing_codes != null) parts.push(`剩余缺口 ${num(p.missing_codes)}`)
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
    const written = result.daily_bars ?? result.written ?? result.adj_factors?.written
    const label = String(job.value?.kind || '').includes('adj') ? '复权因子任务' : '补缺口任务'
    syncNote.value = `${label}完成${rangeText}${written != null ? `，写入 ${num(written)} 行` : ''}；覆盖状态已刷新。`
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

async function syncAdj() {
  if (syncBusy.value) return
  syncBusy.value = true
  syncMode.value = 'adj'
  syncError.value = ''
  syncNote.value = ''
  job.value = null
  try {
    const result = await api.post('/api/data/sync', {
      scope: 'adj_factors',
      start: '2023-01-01'
    })
    if (result?.job_id) {
      job.value = result.job || { job_id: result.job_id, status: 'running', progress: {}, result: {} }
      syncNote.value = `已提交复权因子任务 ${result.job_id}，后台执行中…`
      startPolling(result.job_id)
    } else {
      syncNote.value = '复权因子补齐已完成。'
      syncBusy.value = false
      syncMode.value = ''
      await loadStatus()
    }
  } catch (e: any) {
    syncError.value = e?.message || '复权因子任务提交失败'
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
  stopStartupPolling()
})
</script>

<template>
  <el-drawer
    :model-value="props.open"
    direction="rtl"
    size="min(440px, 92vw)"
    title="数据状态"
    append-to-body
    destroy-on-close
    class="data-status-drawer-el"
    @update:model-value="onVisible"
  >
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

      <div class="startup-sync-box">
        <div class="chips" style="margin-bottom: 8px; align-items: center">
          <span class="tiny muted">启动自检</span>
          <span class="badge" :class="startupBadgeClass(startupStatus)">{{ startupStatusText }}</span>
          <span class="tiny muted" v-if="startupSyncLoading">读取中…</span>
          <el-button
            v-if="startupStatus === 'running'"
            size="small"
            :loading="startupStopping"
            :disabled="startupStopping"
            @click="stopStartupSync"
          >
            停止自检
          </el-button>
        </div>
        <div class="tiny muted">
          {{ startupSync.message || '尚未执行' }}<span v-if="startupSync.stage"> · 阶段 {{ startupSync.stage }}</span>
        </div>
        <template v-if="Number(startupSync.total || 0) > 0">
          <el-progress :percentage="startupPct" :stroke-width="8" :show-text="false" style="margin-top: 8px" />
          <div class="tiny muted" style="margin-top: 4px">已处理 {{ num(startupSync.done) }} / {{ num(startupSync.total) }}</div>
        </template>
        <div class="error-box" v-if="startupSync.error" style="margin-top: 8px">{{ startupErrorText }}</div>
      </div>

      <div class="chips" style="margin-bottom: 12px">
        <el-button size="small" :loading="statusLoading" :disabled="statusLoading || syncBusy" @click="loadStatus">
          {{ statusLoading ? '刷新中…' : '刷新' }}
        </el-button>
        <el-button size="small" type="primary" :loading="syncMode === 'daily'" :disabled="syncBusy" @click="syncToday">
          {{ syncMode === 'daily' ? '同步中…' : '同步今日' }}
        </el-button>
        <el-button size="small" :loading="syncMode === 'history'" :disabled="syncBusy" @click="syncHistory">
          {{ syncMode === 'history' ? '补缺口中…' : '补缺口' }}
        </el-button>
        <el-button size="small" :loading="syncMode === 'adj'" :disabled="syncBusy" @click="syncAdj">
          {{ syncMode === 'adj' ? '补因子中…' : '补复权因子' }}
        </el-button>
      </div>

      <div v-if="job" class="advice-item" style="margin-bottom: 12px">
        <div class="grow">
          <div class="name">
            补缺口任务 <span class="mono tiny">{{ job.job_id }}</span>
            <span class="badge" :class="jobStatusClass(job.status)" style="margin-left: 6px">{{ job.status || '-' }}</span>
          </div>
          <div class="reason">{{ jobProgress || job.error || '等待进度…' }}</div>
          <el-progress v-if="progressPct" :percentage="progressPct" :stroke-width="8" :show-text="false" style="margin-top: 8px" />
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

          <div v-if="fiveMinutes" class="startup-sync-box" style="margin-top: 12px">
            <div class="chips">
              <span class="strong">本地 5 分钟归档</span>
              <span v-if="fiveMinutes.available" class="tiny muted">
                {{ fiveMinutes.start }} 至 {{ fiveMinutes.end }} · {{ num(fiveMinutes.days) }} 个交易日
              </span>
            </div>
            <div v-if="fiveMinutes.available" class="tiny" style="margin-top: 4px">
              {{ num(fiveMinutes.codes) }} 只股票 · 可读取 {{ num(fiveMinutes.usable_rows) }} 根
              <span v-if="fiveMinutes.excluded_stock_days" class="muted">
                · 已排除 {{ num(fiveMinutes.excluded_stock_days) }} 个量价待复核的股票日
              </span>
            </div>
            <div v-else class="tiny muted">{{ fiveMinutes.reason }}</div>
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
            启动后端时会自动做一次启动自检（补日线同时补复权因子与派生特征），这里的“补缺口/补复权因子”按钮保留作手动兜底。
            “补缺口”按 2023-01-01 至最新交易日分批回补日线，“补复权因子”单独补齐缺失复权因子。
            任务按批次写入数据库，中断后再次点击会从剩余缺口继续，不会重复下载已完成部分。
          </div>
        </template>
    </div>
  </el-drawer>
</template>

<style scoped lang="less">
.terminal-drawer-body { padding: 0; }

.startup-sync-box {
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 10px 12px;
  margin-bottom: 12px;
  background: rgba(148, 163, 184, 0.05);
}

@media (max-width: 900px) {
  .data-status-drawer-el { width: 100vw !important; }
}
</style>
