<script setup lang="ts">
withDefaults(
  defineProps<{
    relations?: any[]
  }>(),
  {
    relations: () => []
  }
)

const emit = defineEmits<{
  (e: 'open-stock', code?: string): void
}>()

function relationClass(relation: string) {
  if (relation === '总龙') return 'danger'
  if (relation === '板块龙') return 'warn'
  if (relation === '补涨龙') return 'info'
  if (relation === '卡位') return 'success'
  return 'muted'
}
</script>

<template>
  <div class="relation-list" v-if="relations.length">
    <div class="relation-row" v-for="rel in relations" :key="rel.theme_id">
      <div class="relation-head">
        <span class="badge info">{{ rel.theme_name }}</span>
        <span class="tiny muted" v-if="rel.cycle_start_date">周期 {{ rel.cycle_start_date }} 起</span>
        <span class="tiny muted" v-if="rel.cycle_id">· {{ rel.cycle_id }}</span>
      </div>
      <div class="relation-chain">
        <template v-for="(item, index) in rel.chain" :key="`${item.code}-${item.relation}`">
          <span v-if="index" class="relation-arrow">→</span>
          <button class="relation-chip" @click="emit('open-stock', item.code)">
            <span class="badge" :class="relationClass(item.relation)">{{ item.relation }}</span>
            <span>{{ item.name || item.code }}</span>
            <span class="badge muted" v-if="item.primary_identity">{{ item.primary_identity }}</span>
            <span class="tiny muted">{{ item.boards ? `${item.boards}板` : '' }}</span>
          </button>
        </template>
      </div>
    </div>
  </div>
  <div class="empty" v-else>暂无线索关系链（需先重算角色与龙头）</div>
</template>

<style scoped lang="less">
.relation-list { display: flex; flex-direction: column; gap: 10px; }
.relation-row {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: rgba(8, 15, 28, 0.42);
}
.relation-head { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.relation-chain { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.relation-arrow { color: var(--muted); font-size: 12px; }
.relation-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 8px;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: transparent;
  color: var(--text);
  font-family: inherit;
  font-size: 12px;
  cursor: pointer;

  &:hover {
    border-color: rgba(56, 189, 248, 0.5);
    background: rgba(56, 189, 248, 0.08);
  }
}
</style>
