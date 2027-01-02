<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api } from '../../api'
import { daysAgoIso } from '../../format'
import { message, type SyncState } from './types'

const props = defineProps<{
  open: boolean; initial: SyncState; closed: string; calendarStart: string; range?: {start: string; end: string}
}>()
const emit = defineEmits<{ finished: []; open: [] }>()
const start = ref(daysAgoIso(props.closed, 29))
const end = ref(props.closed)
const force = ref(false)
const state = ref(props.initial)
const sending = ref(false)
const running = computed(() => state.value.status === 'running')
const error = ref('')
const statuses = {idle: '', running: '同步中', done: '同步完成', failed: '同步失败', partial: '部分失败', cancelled: '已停止'}
let timer: number | undefined
let disposed = false
watch(() => props.range, range => {
  if (running.value) return
  start.value = range?.start || daysAgoIso(props.closed, 29)
  end.value = range?.end || props.closed
})

function schedule() {
  window.clearTimeout(timer)
  if (!disposed && running.value) timer = window.setTimeout(() => run('poll'), 1500)
}
async function run(action: 'start' | 'cancel' | 'poll') {
  if (sending.value) return
  sending.value = true
  error.value = ''
  try {
    const path = '/api/lhb/sync'
    state.value = action === 'start'
      ? await api.post<SyncState>(path, { start: start.value, end: end.value, force: force.value })
      : action === 'cancel' ? await api.del<SyncState>(path) : await api.get<SyncState>(path)
    if (!running.value) {
      force.value = false
      emit('finished')
    }
  } catch (e) {
    error.value = message(e)
  } finally {
    sending.value = false
    schedule()
  }
}
onMounted(schedule)
onBeforeUnmount(() => { disposed = true; window.clearTimeout(timer) })
</script>

<template>
  <section v-if="open" class="surface sync">
    <form class="line" @submit.prevent="run('start')">
      <strong>按交易日回补</strong>
      <input type="date" class="input" aria-label="同步开始日期" v-model="start" required :max="end" :disabled="running" />
      至
      <input type="date" class="input" aria-label="同步结束日期" v-model="end" required :max="closed" :min="start" :disabled="running" />
      <label><input type="checkbox" v-model="force" :disabled="running" /> 重新抓取已有日期</label>
      <button v-if="!running" class="btn btn-primary btn-sm" :disabled="sending">开始同步</button>
      <button v-else class="btn btn-sm" type="button" :disabled="sending || state.stopping" @click="run('cancel')">
        {{ state.stopping ? '正在停止…' : '停止同步' }}
      </button>
    </form>
    <p class="note">截至已收盘交易日 {{ closed }}。未披露或核对失败时保留原榜单，可稍后再次同步。</p>
    <p class="warn" v-if="!calendarStart">交易日历为空，暂按工作日抓取，节假日可能返回空榜。</p>
    <p class="warn" v-else-if="start < calendarStart">本地交易日历从 {{ calendarStart }} 开始，更早日期不在本次同步范围内。</p>
    <div v-if="state.status !== 'idle'" role="status" class="line">
      <b>{{ statuses[state.status] }}</b>
      <template v-if="state.total">
        {{ state.completed }} / {{ state.total }} 日 · 写入 {{ state.written }} · 跳过 {{ state.skipped }} · 失败 {{ state.failed }}
        <span v-if="running">{{ state.date }}</span>
      </template>
      <span v-if="state.error" class="warn">{{ state.error }}</span>
    </div>
    <details v-if="state.errors?.length" class="warn">
      <summary>查看失败日期与原因</summary>
      <div v-for="row in state.errors" :key="row.date">{{ row.date }} · {{ row.error }}</div>
    </details>
    <div v-if="error" class="warn" role="alert">{{ error }}</div>
  </section>
  <button v-else-if="running" class="link" @click="emit('open')">龙虎榜同步中 {{ state.completed || 0 }} / {{ state.total || '…' }} 日 · 查看进度</button>
</template>
