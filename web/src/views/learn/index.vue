<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { api, qs } from '../../api'
import MetricCard from '../../components/MetricCard.vue'
import StageBadge from '../../components/StageBadge.vue'
import { formatDateTime, num, pct, pctNum, signed } from '../../format'

const date = ref('')
const busy = ref(false)
const error = ref('')
const note = ref('')

const status = ref<any>({})
const profile = ref<any>({ stages: [] })
const paramsList = ref<any[]>([])
const calibrations = ref<any[]>([])
const shadows = ref<any[]>([])
const report = ref<any>({ text: '' })
const rollbackVersion = ref('')
const rollbackReason = ref('manual')

const strategies = computed(() => Object.entries(status.value.params?.strategies || {}) as [string, any][])
const stageCaps = computed(() => Object.entries(status.value.params?.stage_position_cap || {}) as [string, any][])
const regime = computed(() => status.value.regime || {})

async function load() {
  busy.value = true
  error.value = ''
  try {
    const [s, p, v, c, sh, rp] = await Promise.all([
      api.get(`/api/learn/status${qs({ date: date.value })}`),
      api.get('/api/learn/profile'),
      api.get('/api/learn/params'),
      api.get('/api/learn/calibrations'),
      api.get('/api/learn/shadows'),
      api.get(`/api/learn/report${qs({ date: date.value })}`)
    ])
    status.value = s
    profile.value = p
    paramsList.value = v.versions || []
    calibrations.value = c.calibrations || []
    shadows.value = sh.shadows || []
    report.value = rp
    if (!date.value && s.date) date.value = s.date
  } catch (e: any) {
    error.value = e?.message || '加载失败'
  } finally {
    busy.value = false
  }
}

async function recalibrate(apply: boolean) {
  busy.value = true
  error.value = ''
  note.value = ''
  try {
    const result = await api.post('/api/learn/recalibrate', {
      date: date.value || null,
      mode: 'manual',
      shadow: true,
      apply,
      force: false
    })
    note.value = result.applied
      ? `已应用新版本 ${result.version}（样本 ${result.samples ?? 0}）`
      : `未应用：${result.reason || '参数无变化'}（版本 ${result.version || '-'}）`
    await load()
  } catch (e: any) {
    error.value = e?.message || '校准失败'
  } finally {
    busy.value = false
  }
}

async function toggleLock() {
  busy.value = true
  error.value = ''
  try {
    const result = await api.post('/api/learn/lock', { locked: !status.value.locked })
    note.value = result.locked ? '已锁定参数，自动校准暂停' : '已解锁参数'
    status.value.locked = result.locked
  } catch (e: any) {
    error.value = e?.message || '锁定失败'
  } finally {
    busy.value = false
  }
}

async function rollback() {
  busy.value = true
  error.value = ''
  note.value = ''
  try {
    const result = await api.post('/api/learn/rollback', {
      to_version: rollbackVersion.value || null,
      reason: rollbackReason.value || 'manual'
    })
    note.value = `已回滚到 ${result.version}（原 ${result.rollback_version || '-'}）`
    await load()
  } catch (e: any) {
    error.value = e?.message || '回滚失败'
  } finally {
    busy.value = false
  }
}

function shadowMetrics(shadow: any, side: 'old' | 'new') {
  return shadow.metrics?.[side] || {}
}

onMounted(load)
</script>

<template>
  <div>
    <div class="error-box" v-if="error">{{ error }}</div>
    <div class="error-box" v-if="note" style="border-color: rgba(56,189,248,0.45); background: rgba(56,189,248,0.08); color: #bae6fd">{{ note }}</div>

    <div class="page-head">
      <div>
        <h1>自适应学习与参数</h1>
        <div class="desc">只用已实现成交做校准，按阶段画像与 regime 调整；影子验证不通过不生效，可回滚与锁定。</div>
      </div>
      <div class="toolbar">
        <div class="field">
          <label>截止日期</label>
          <el-date-picker
            v-model="date"
            type="date"
            value-format="YYYY-MM-DD"
            format="YYYY-MM-DD"
            size="small"
            class="learn-date"
            @change="load"
          />
        </div>
        <el-button :disabled="busy" @click="load">刷新</el-button>
        <el-button :disabled="busy || status.locked" @click="recalibrate(false)">仅评估</el-button>
        <el-button type="primary" :disabled="busy || status.locked" @click="recalibrate(true)">校准并应用</el-button>
        <el-button :disabled="busy" @click="toggleLock">{{ status.locked ? '解锁参数' : '锁定参数' }}</el-button>
      </div>
    </div>

    <div class="grid grid-4">
      <MetricCard label="生效参数版本" :value="status.active_version || 'default'" :small="true" :foot="status.locked ? '已锁定，自动校准暂停' : '未锁定'" />
      <MetricCard label="已实现样本" :value="num(status.samples)" foot="回测已平仓成交笔数" />
      <MetricCard label="阶段画像" :value="num(status.profile_stages)" :foot="`阶段数（版本 ${profile.version || '-'}）`" />
      <MetricCard label="最近校准" :value="status.last_calibration?.version || '-'" :small="true" :foot="status.last_calibration?.created_at || '尚无校准记录'" />
    </div>

    <div class="grid grid-2" style="margin-top:16px">
      <div class="panel">
        <div class="panel-head">
          <div class="panel-title">市场 regime</div>
          <span class="badge info">{{ regime.height_state || '中' }}</span>
        </div>
        <div class="panel-body">
          <div class="empty" v-if="!Object.keys(regime).length">暂无 regime 数据，先运行特征构建</div>
          <div class="kv" v-else>
            <span class="k">高度</span><span class="v">{{ regime.height_state }} · ratio {{ num(regime.height_ratio, 2) }}（20/60 中枢 {{ num(regime.height_center_20, 1) }}/{{ num(regime.height_center_60, 1) }}）</span>
            <span class="k">量能</span><span class="v">{{ regime.amount_state }} · ratio {{ num(regime.amount_ratio, 2) }}</span>
            <span class="k">赚钱效应</span><span class="v">{{ regime.premium_state }} · 差值 {{ num(regime.premium_ratio, 2) }}</span>
            <span class="k">EWMA 高度</span><span class="v">{{ num(regime.ewma_height, 2) }}</span>
            <span class="k">EWMA 涨停</span><span class="v">{{ num(regime.ewma_zt, 2) }}</span>
            <span class="k">EWMA 溢价</span><span class="v">{{ num(regime.ewma_premium, 2) }}</span>
          </div>
        </div>
      </div>

      <div class="panel">
        <div class="panel-head">
          <div class="panel-title">生效策略参数</div>
          <span class="tiny muted">{{ strategies.length }} 个策略</span>
        </div>
        <div class="panel-body tight">
          <div class="scroll-x">
            <table class="tbl" v-if="strategies.length">
              <thead><tr><th>策略</th><th>启用</th><th class="num">分数下限</th><th class="num">止损</th><th class="num">目标</th><th class="num">最长持有</th><th class="num">Top N</th></tr></thead>
              <tbody>
                <tr v-for="[name, p] in strategies" :key="name">
                  <td class="strong">{{ name }}</td>
                  <td><span class="badge" :class="p.enabled ? 'success' : 'muted'">{{ p.enabled ? '启用' : '停用' }}</span></td>
                  <td class="num">{{ num(p.score_min, 1) }}</td>
                  <td class="num down">{{ pct(p.stop) }}</td>
                  <td class="num up">{{ pct(p.target) }}</td>
                  <td class="num">{{ num(p.max_hold) }}</td>
                  <td class="num">{{ num(p.top_n) }}</td>
                </tr>
              </tbody>
            </table>
            <div class="empty" v-else>暂无参数</div>
          </div>
          <div class="chips" style="margin-top:10px" v-if="stageCaps.length">
            <span class="chip muted" v-for="[stage, cap] in stageCaps" :key="stage">{{ stage }} 上限 {{ pct(cap) }}</span>
          </div>
        </div>
      </div>
    </div>

    <div class="panel" style="margin-top:16px">
      <div class="panel-head">
        <div class="panel-title">阶段画像</div>
        <span class="tiny muted">阈值来自历史同阶段分位，不是全市场固定数字</span>
      </div>
      <div class="panel-body tight">
        <div class="scroll-x">
          <table class="tbl" v-if="(profile.stages || []).length">
            <thead><tr><th>阶段</th><th class="num">样本</th><th class="num">热度 p50</th><th class="num">涨停 p50</th><th>涨停阈值 p20/p80</th><th class="num">溢价 p50</th><th>溢价下限 p20</th><th class="num">高度 p50</th><th>高度 p80</th><th class="num">炸板 p80</th></tr></thead>
            <tbody>
              <tr v-for="s in profile.stages" :key="s.stage">
                <td><StageBadge :stage="s.stage" /></td>
                <td class="num">{{ num(s.samples) }}</td>
                <td class="num">{{ num(s.metrics?.heat?.p50, 1) }}</td>
                <td class="num">{{ num(s.metrics?.zt_count?.p50, 0) }}</td>
                <td class="tiny muted">{{ num(s.metrics?.zt_count?.p20, 0) }} / {{ num(s.metrics?.zt_count?.p80, 0) }}</td>
                <td class="num">{{ pctNum(s.metrics?.prev_zt_median_ret?.p50) }}</td>
                <td class="num">{{ pctNum(s.metrics?.prev_zt_median_ret?.p20) }}</td>
                <td class="num">{{ num(s.metrics?.max_board?.p50, 0) }}</td>
                <td class="num">{{ num(s.metrics?.max_board?.p80, 0) }}</td>
                <td class="num">{{ pct(s.metrics?.broken_rate?.p80) }}</td>
              </tr>
            </tbody>
          </table>
          <div class="empty" v-else>暂无阶段画像（样本不足或尚未生成）</div>
        </div>
      </div>
    </div>

    <div class="grid grid-2" style="margin-top:16px">
      <div class="panel">
        <div class="panel-head">
          <div class="panel-title">校准记录</div>
          <span class="tiny muted">最近 {{ calibrations.length }} 条</span>
        </div>
        <div class="panel-body tight">
          <div class="scroll-y" style="max-height:320px">
            <table class="tbl" v-if="calibrations.length">
              <thead><tr><th>时间</th><th>版本</th><th>模式</th><th class="num">样本</th><th>影子</th><th>依据</th></tr></thead>
              <tbody>
                <tr v-for="c in calibrations" :key="c.calib_id">
                  <td class="tiny muted nowrap">{{ formatDateTime(c.created_at) }}</td>
                  <td class="mono">{{ c.version }}</td>
                  <td><span class="badge muted">{{ c.mode }}</span></td>
                  <td class="num">{{ num(c.samples) }}</td>
                  <td><span class="badge" :class="c.shadow?.passed ? 'success' : 'danger'">{{ c.shadow?.passed ? '通过' : '未通过' }}</span></td>
                  <td class="tiny muted" style="max-width:260px">{{ c.basis }}</td>
                </tr>
              </tbody>
            </table>
            <div class="empty" v-else>暂无校准记录</div>
          </div>
        </div>
      </div>

      <div class="panel">
        <div class="panel-head">
          <div class="panel-title">影子回测</div>
          <span class="tiny muted">新旧参数同窗口对比</span>
        </div>
        <div class="panel-body tight">
          <div class="scroll-y" style="max-height:260px">
            <table class="tbl" v-if="shadows.length">
              <thead><tr><th>影子</th><th>区间</th><th>结果</th><th class="num">旧收益</th><th class="num">新收益</th><th class="num">旧胜率</th><th class="num">新胜率</th></tr></thead>
              <tbody>
                <tr v-for="s in shadows" :key="s.shadow_id">
                  <td class="mono tiny">{{ s.shadow_id }}</td>
                  <td class="tiny muted nowrap">{{ s.start_date }} ~ {{ s.end_date }}</td>
                  <td><span class="badge" :class="s.passed ? 'success' : 'danger'">{{ s.passed ? '通过' : '未通过' }}</span></td>
                  <td class="num">{{ pct(shadowMetrics(s, 'old').total_return) }}</td>
                  <td class="num">{{ pct(shadowMetrics(s, 'new').total_return) }}</td>
                  <td class="num">{{ pct(shadowMetrics(s, 'old').win_rate) }}</td>
                  <td class="num">{{ pct(shadowMetrics(s, 'new').win_rate) }}</td>
                </tr>
              </tbody>
            </table>
            <div class="empty" v-else>暂无影子回测</div>
          </div>
          <div class="toolbar" style="margin-top:12px">
            <el-input v-model="rollbackVersion" placeholder="回滚到版本（留空=上一个）" class="learn-rollback-input" />
            <el-input v-model="rollbackReason" placeholder="原因" class="learn-rollback-input" />
            <el-button type="danger" :disabled="busy" @click="rollback">回滚</el-button>
          </div>
        </div>
      </div>
    </div>

    <div class="panel" style="margin-top:16px">
      <div class="panel-head">
        <div class="panel-title">学习日报</div>
        <span class="badge info">{{ report.date || '-' }}</span>
      </div>
      <div class="panel-body">
        <div class="empty" v-if="!report.text">暂无日报。运行 `qd learn-report` 或点击刷新生成。</div>
        <div class="pre" v-else>{{ report.text }}</div>
      </div>
      <div class="panel-foot">目标：最大回撤 ≤25%；回撤逐级降仓；连亏 3 笔减半、5 笔暂停 2 日。</div>
    </div>
  </div>
</template>

<style scoped lang="less">
.learn-date { width: 150px; }
.learn-rollback-input { width: 210px; }
</style>
