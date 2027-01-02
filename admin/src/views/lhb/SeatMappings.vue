<script setup lang="ts">
import { computed, ref } from 'vue'
import { api, qs } from '../../api'
import { message, type Mapping, type Subject } from './types'

const props = defineProps<{ mappings: Mapping[]; seats: string[]; seat: string; create: boolean }>()
const emit = defineEmits<{ updated: []; track: [target: Subject] }>()
const search = ref(props.seat)
const saving = ref(false)
const error = ref('')
const editing = ref(false)
const draft = ref<Mapping>()
const rows = computed(() => props.mappings.filter(m => (m.alias + m.seat).includes(search.value.trim())))
const allSeats = computed(() => [...new Set([...props.seats, ...props.mappings.map(m => m.seat)])])
const aliases = computed(() => [...new Set(props.mappings.map(m => m.alias))])
const duplicate = computed(() => !editing.value && props.mappings.some(m =>
  m.alias === draft.value?.alias.trim() && m.seat === draft.value?.seat.trim()))
function edit(m?: Mapping, seat = '') {
  error.value = ''
  editing.value = !!m
  draft.value = m ? { ...m } : {
    seat, alias: '', source: '', note: '', valid_from: null, valid_to: null,
    enabled: true, builtin: false, edited: false
  }
}
if (props.create) edit(undefined, props.seat)
async function save(m: Mapping, reset = false) {
  if (saving.value) return
  saving.value = true
  error.value = ''
  try {
    if (reset) {
      await api.del('/api/lhb/mapping' + qs({ seat: m.seat, alias: m.alias }))
    } else {
      await api.put('/api/lhb/mapping', { ...m, valid_from: m.valid_from || null, valid_to: m.valid_to || null })
    }
    if (draft.value && !editing.value) search.value = m.seat.trim()
    draft.value = undefined
    emit('updated')
  } catch (e) {
    error.value = message(e)
  } finally { saving.value = false }
}
function remove(m: Mapping) {
  const action = m.builtin ? '恢复预置关联' : '删除自定义关联'
  if (window.confirm(action + '「' + m.alias + ' · ' + m.seat + '」？')) void save(m, true)
}
</script>

<template>
  <section class="surface mappings">
    <div class="actions line">
      <strong>{{ aliases.length }} 个标签 · {{ rows.length }} 条关联</strong>
      <input class="input search" v-model="search" type="search" placeholder="输入席位标签或席位全名" aria-label="筛选关联" />
      <button class="btn btn-sm" @click="search = ''" v-if="search">全部关联</button>
      <button class="btn btn-sm btn-primary push" @click="edit(undefined, allSeats.includes(search) ? search : '')">＋ 新增关联</button>
    </div>
    <div class="panel-foot note">按营业部全名和披露日匹配。标签来自公开资料或个人备注，含游资称谓和交易风格。无期限时按当前标签回溯全部历史，修改后立即重算关联。</div>
    <div v-if="error" role="alert" class="error-box">{{ error }}</div>
    <form v-if="draft" class="editor" @submit.prevent="save(draft)">
      <label class="field">营业部全名
        <input class="input" v-model.trim="draft.seat" list="lhb-names" minlength="2" maxlength="150" :disabled="editing" required />
      </label>
      <datalist id="lhb-names"><option v-for="s in allSeats" :key="s" :value="s"/></datalist>
      <label class="field">席位标签
        <input class="input" v-model.trim="draft.alias" list="lhb-aliases" maxlength="40" :disabled="editing" required />
      </label>
      <datalist id="lhb-aliases"><option v-for="a in aliases" :key="a" :value="a"/></datalist>
      <label class="field">适用起日（可选）<input class="input" type="date" v-model="draft.valid_from" :max="draft.valid_to || undefined" /></label>
      <label class="field">适用止日（可选）<input class="input" type="date" v-model="draft.valid_to" :min="draft.valid_from || undefined" /></label>
      <label class="field">来源链接（可选）
        <input class="input" v-model.trim="draft.source" type="url" placeholder="https://" maxlength="600" />
      </label>
      <label class="field">依据或备注（可选）<input class="input" v-model="draft.note" maxlength="300" /></label>
      <div class="line">
        <label><input type="checkbox" v-model="draft.enabled" /> 启用</label>
        <button class="btn btn-sm" type="button" @click="draft = undefined">取消</button>
        <button class="btn btn-sm btn-primary" :disabled="duplicate || saving || !draft.seat || !draft.alias">保存关联</button>
        <span v-if="duplicate" class="warn">关联已存在，请编辑原记录</span>
      </div>
    </form>
    <div class="scroller">
      <table class="tbl">
        <thead><tr><th>席位标签</th><th>对应席位</th><th>适用披露日</th><th>依据与备注</th><th>管理</th></tr></thead>
        <tbody><tr v-for="m in rows" :key="m.seat + m.alias">
          <td>
            <button class="tag" @click="emit('track', { kind: 'alias', label: m.alias, subject: m.alias })">{{ m.alias }} ↗</button>
            <small>{{ !m.enabled ? '已停用' : m.edited ? '自定义' : '预置' }}</small>
          </td>
          <td><button class="plain seat-name" @click="emit('track', { kind: 'seat', label: m.seat, subject: m.seat })">{{ m.seat }}</button></td>
          <td class="nowrap tiny">
            <template v-if="m.valid_from && m.valid_to">{{ m.valid_from }} 至 {{ m.valid_to }}</template>
            <template v-else-if="m.valid_from">{{ m.valid_from }} 起</template>
            <template v-else-if="m.valid_to">截至 {{ m.valid_to }}</template>
            <template v-else>未限定</template>
          </td>
          <td class="note">{{ m.note || '未填写依据' }}
            <a v-if="m.source" :href="m.source" target="_blank" rel="noreferrer noopener">查看来源 ↗</a>
          </td>
          <td class="nowrap">
            <button class="link" :disabled="saving" @click="edit(m)">编辑</button>
            <button class="link" :disabled="saving" @click="save({...m, enabled: !m.enabled})">{{ m.enabled ? '停用' : '启用' }}</button>
            <button v-if="m.edited" class="link" :disabled="saving" @click="remove(m)">{{ m.builtin ? '恢复' : '删除' }}</button>
          </td>
        </tr></tbody>
      </table>
      <div v-if="!rows.length" class="empty">暂无关联，可以按营业部全名添加。</div>
    </div>
  </section>
</template>
