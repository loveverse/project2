<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { api } from '../../api'

const SECTION_META = [
  { key: 'leader_types', label: '龙头类型', desc: '总龙、周期龙、题材龙、情绪龙、趋势龙、补涨龙等身份定义与识别条件' },
  { key: 'emotion_cycle', label: '情绪周期', desc: '冰点到退潮的阶段信号、操作方式与仓位上限' },
  { key: 'nodes', label: '节点理论', desc: '破局节点、转折节点与情绪修复节点的确认条件' },
  { key: 'ladder', label: '梯队关系', desc: '龙头、中军、前排、后排、补涨、跟风、杂毛的身位关系' },
  { key: 'board_types', label: '板型', desc: '一字板、T字板、换手板、烂板、反包、N+N、首阴' },
  { key: 'entry_patterns', label: '买点', desc: '分歧低吸、弱转强、首阴、二波、1进2、补涨首板、竞价确认' },
  { key: 'exit_patterns', label: '卖点', desc: '爆量、断板、破MA10、监管、退潮、反抽' },
  { key: 'position_rules', label: '仓位规则', desc: '主升、混沌、退潮、监管观察的仓位上限' },
  { key: 'regulation', label: '监管与重点监控', desc: '异常波动、严重异常、停牌核查、重点监控与解除' },
  { key: 'anti_patterns', label: '反模式', desc: '三板组、杂毛、跟风、高位一致加速、退潮反抽' }
]

const FIELD_LABELS: Record<string, string> = {
  definition: '定义',
  identification: '识别',
  operation: '操作',
  signals: '信号',
  confirmations: '确认条件',
  position_cap: '仓位上限',
  stages: '适用阶段',
  priority: '优先级'
}

const HIDDEN_FIELDS = new Set(['id', 'name', 'definition', 'tags', 'applies_to', 'priority', 'tradable'])

const playbook = ref<any>({})
const keyword = ref('')
const busy = ref(false)
const error = ref('')

const sections = computed(() =>
  SECTION_META.map((meta) => ({
    ...meta,
    rules: Array.isArray(playbook.value[meta.key]) ? playbook.value[meta.key] : []
  })).filter((section) => section.rules.length)
)

const visibleSections = computed(() => {
  const term = keyword.value.trim().toLowerCase()
  if (!term) return sections.value
  return sections.value
    .map((section) => ({
      ...section,
      rules: section.rules.filter((rule: any) =>
        JSON.stringify(rule).toLowerCase().includes(term)
      )
    }))
    .filter((section) => section.rules.length)
})

const totalRules = computed(() =>
  sections.value.reduce((sum, section) => sum + section.rules.length, 0)
)
const visibleRules = computed(() =>
  visibleSections.value.reduce((sum, section) => sum + section.rules.length, 0)
)

function formatValue(key: string, value: any): string {
  if (value === null || value === undefined || value === '') return ''
  if (key === 'position_cap' && typeof value === 'number') {
    return `${Math.round(value * 100)}%`
  }
  if (Array.isArray(value)) return value.join(' / ')
  if (typeof value === 'boolean') return value ? '是' : '否'
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}

function detailFields(rule: any) {
  return Object.entries(rule)
    .filter(([key]) => !HIDDEN_FIELDS.has(key))
    .map(([key, value]) => ({
      key,
      label: FIELD_LABELS[key] || key,
      value: formatValue(key, value)
    }))
    .filter((field) => field.value)
}

async function load() {
  busy.value = true
  error.value = ''
  try {
    playbook.value = await api.get('/api/research/playbook')
  } catch (e: any) {
    error.value = e?.message || '知识库加载失败'
    playbook.value = {}
  } finally {
    busy.value = false
  }
}

onMounted(load)
</script>

<template>
  <div>
    <div class="error-box" v-if="error">{{ error }}</div>

    <div class="page-head">
      <div>
        <h1>短线知识库</h1>
        <div class="desc">
          版本 {{ playbook.version || '-' }} · 更新 {{ playbook.updated_at || '-' }} ·
          共 {{ totalRules }} 条规则
          <span v-if="keyword.trim()"> · 匹配 {{ visibleRules }} 条</span>
        </div>
        <div class="desc">
          知识库为只读参考：代码规则用于系统判定，人工参考用于复盘与交易决策。
        </div>
      </div>
      <div class="toolbar">
        <el-input
          v-model="keyword"
          class="knowledge-search"
          placeholder="搜索：总龙 / 补涨 / 重点监控 / 分歧低吸"
          clearable
        />
        <el-button :disabled="busy" @click="load">刷新</el-button>
      </div>
    </div>

    <div class="loading" v-if="busy">加载中...</div>

    <template v-else>
      <div class="empty" v-if="!visibleSections.length">
        {{ keyword.trim() ? `未找到与“${keyword.trim()}”匹配的规则` : '知识库暂无内容' }}
      </div>

      <section class="panel" v-for="section in visibleSections" :key="section.key">
        <div class="panel-head">
          <div class="panel-title">{{ section.label }}</div>
          <span class="tiny muted">{{ section.rules.length }} 条 · {{ section.desc }}</span>
        </div>
        <div class="panel-body">
          <div class="knowledge-grid">
            <article class="knowledge-card" v-for="rule in section.rules" :key="rule.id">
              <div class="knowledge-card-head">
                <span class="knowledge-name">{{ rule.name || rule.id }}</span>
                <div class="knowledge-badges">
                  <span class="badge" :class="rule.applies_to === 'code' ? 'info' : 'muted'">
                    {{ rule.applies_to === 'code' ? '代码规则' : '人工参考' }}
                  </span>
                  <span class="badge muted" v-if="rule.priority !== undefined">
                    优先级 {{ rule.priority }}
                  </span>
                  <span
                    class="badge"
                    :class="rule.tradable ? 'success' : 'danger'"
                    v-if="rule.tradable !== undefined"
                  >
                    {{ rule.tradable ? '可交易' : '不交易' }}
                  </span>
                </div>
              </div>

              <p class="knowledge-def" v-if="rule.definition">{{ rule.definition }}</p>

              <div class="knowledge-fields">
                <div class="knowledge-field" v-for="field in detailFields(rule)" :key="field.key">
                  <span class="knowledge-key">{{ field.label }}</span>
                  <span class="knowledge-value">{{ field.value }}</span>
                </div>
              </div>

              <div class="chips knowledge-tags" v-if="rule.tags && rule.tags.length">
                <span class="chip muted" v-for="tag in rule.tags" :key="tag">{{ tag }}</span>
              </div>
            </article>
          </div>
        </div>
      </section>
    </template>
  </div>
</template>

<style scoped lang="less">
.knowledge-search { width: 300px; }

.knowledge-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.knowledge-card {
  display: flex;
  flex-direction: column;
  gap: 9px;
  padding: 13px 14px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: linear-gradient(180deg, rgba(23, 36, 64, 0.55), rgba(15, 23, 42, 0.45));
}

.knowledge-card-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}

.knowledge-name {
  font-size: 15px;
  font-weight: 800;
  letter-spacing: 0.3px;
}

.knowledge-badges {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 5px;
}

.knowledge-def {
  margin: 0;
  color: #cbd5e1;
  font-size: 12px;
  line-height: 1.7;
}

.knowledge-fields {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.knowledge-field {
  display: grid;
  grid-template-columns: 72px minmax(0, 1fr);
  gap: 8px;
  font-size: 12px;
  line-height: 1.65;
}

.knowledge-key {
  color: var(--muted);
  white-space: nowrap;
}

.knowledge-value {
  color: var(--text);
  word-break: break-word;
}

.knowledge-tags {
  margin-top: 2px;
}

@media (max-width: 980px) {
  .knowledge-grid {
    grid-template-columns: 1fr;
  }

  .knowledge-card-head {
    flex-direction: column;
  }

  .knowledge-badges {
    justify-content: flex-start;
  }
}
</style>
