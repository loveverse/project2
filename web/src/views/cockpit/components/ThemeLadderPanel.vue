<script setup lang="ts">
import { money, num, pctNum, trendClass } from '../../../format'

withDefaults(
  defineProps<{
    themeLadder?: any
    themeItems?: any[]
    total20cm?: number
    filteredStocks?: any[]
    selectedTheme?: string
    only20cm?: boolean
    selectedThemeInfo?: any
  }>(),
  {
    themeLadder: () => ({}),
    themeItems: () => [],
    total20cm: 0,
    filteredStocks: () => [],
    selectedTheme: '全部',
    only20cm: false,
    selectedThemeInfo: () => ({})
  }
)

const emit = defineEmits<{
  (e: 'select-theme', theme: string): void
  (e: 'toggle-only20cm', value: boolean): void
}>()
</script>

<template>
  <div class="panel span-2">
    <div class="panel-head">
      <div class="panel-title">题材梯队</div>
      <div class="tiny muted">
        强势题材 {{ themeLadder.active_themes || 0 }} 个 · 涨停 {{ themeLadder.total_zt || 0 }} · 已过滤弱轮动
      </div>
    </div>
    <div class="panel-body tight">
      <div class="empty" v-if="!themeItems.length">暂无强势题材数据</div>
      <div v-else class="theme-ladder">
        <div class="theme-ladder-left">
          <div class="theme-list-head">
            <span>题材分类</span>
            <span class="num">涨停数</span>
          </div>
          <div class="theme-list">
            <button class="theme-item" :class="{ active: selectedTheme === '全部' }" @click="emit('select-theme', '全部')">
              <span class="theme-name">全部</span>
              <span v-if="total20cm" class="theme-20cm">20cm {{ total20cm }}</span>
              <span class="theme-count">{{ themeLadder.total_zt || 0 }}</span>
            </button>
            <button
              v-for="t in themeItems"
              :key="t.theme"
              class="theme-item"
              :class="{ active: selectedTheme === t.theme }"
              :title="`${t.theme_state} · 近5日涨停 ${t.recent_zt_sum} · 最高 ${t.max_board} 板`"
              @click="emit('select-theme', t.theme)"
            >
              <span class="theme-name">{{ t.label }}</span>
              <span v-if="t.zt_20cm" class="theme-20cm">20cm {{ t.zt_20cm }}</span>
              <span class="theme-count">{{ t.zt_count }}</span>
            </button>
          </div>
        </div>
        <div class="theme-ladder-right">
          <div class="theme-list-head">
            <div>
              <span class="strong">{{ selectedThemeInfo.label }}</span>
              <span class="tiny muted" style="margin-left: 8px">
                {{ selectedThemeInfo.zt_count || 0 }} 家 · {{ selectedThemeInfo.zt_20cm || 0 }} 个20cm
                · 最高 {{ selectedThemeInfo.max_board || 0 }} 板
              </span>
            </div>
            <el-checkbox
              :model-value="only20cm"
              size="small"
              class="theme-only20"
              @update:model-value="emit('toggle-only20cm', $event)"
            >
              只看20cm
            </el-checkbox>
          </div>
          <div class="scroll-y theme-stock-scroll">
            <table class="tbl theme-stock-table" v-if="filteredStocks.length">
              <thead>
                <tr>
                  <th class="rank">#</th>
                  <th>代码</th>
                  <th>名称</th>
                  <th class="num">价格</th>
                  <th class="num">涨幅</th>
                  <th class="num">成交额</th>
                  <th>涨停分析</th>
                  <th class="num">连板</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="(s, idx) in filteredStocks" :key="s.code" :class="{ 'twenty-row': s.is_20cm }">
                  <td class="rank">{{ idx + 1 }}</td>
                  <td class="mono tiny nowrap">{{ s.code }}</td>
                  <td class="nowrap">
                    <span class="strong">{{ s.name }}</span>
                    <span v-if="s.is_20cm" class="badge danger" style="margin-left: 6px">{{ s.board_label }}</span>
                    <span v-if="s.is_one_word" class="badge muted" style="margin-left: 4px">一字</span>
                    <span v-if="s.is_st" class="badge warn" style="margin-left: 4px">ST</span>
                  </td>
                  <td class="num">{{ num(s.close, 2) }}</td>
                  <td class="num" :class="trendClass(s.pct_chg)">{{ pctNum(s.pct_chg) }}</td>
                  <td class="num">{{ money(s.amount) }}</td>
                  <td class="theme-reason" :title="s.reason">{{ s.reason }}</td>
                  <td class="num">
                    <span class="badge" :class="s.boards >= 3 ? 'danger' : (s.boards >= 2 ? 'warn' : 'muted')">
                      {{ s.boards }}板
                    </span>
                  </td>
                </tr>
              </tbody>
            </table>
            <div v-else class="empty">当前筛选下暂无涨停股</div>
          </div>
        </div>
      </div>
    </div>
    <div class="panel-foot">
      筛选口径：批量涨停（≥3家）、有20cm、近5日持续发酵或连续强势；退潮/沉寂和弱轮动不展示。
    </div>
  </div>
</template>

<style scoped lang="less">
.theme-ladder {
  display: grid;
  grid-template-columns: 300px minmax(0, 1fr);
  min-height: 540px;
  overflow: hidden;
  .card-surface();
}

.theme-ladder-left { min-width: 0; border-right: 1px solid var(--border); }
.theme-ladder-right { min-width: 0; }

.theme-list-head {
  .flex-between();
  gap: 10px;
  min-height: 38px; padding: 8px 12px;
  border-bottom: 1px solid var(--border);
  background: rgba(15, 23, 42, 0.72);
  color: var(--muted); font-size: 11px; letter-spacing: 0.4px;
}
.theme-list { .scroll-area(560px); }
.theme-item {
  width: 100%; display: flex; align-items: center; gap: 8px;
  padding: 9px 12px; border: 0; border-bottom: 1px solid rgba(148, 163, 184, 0.08);
  background: transparent; color: var(--text); text-align: left; cursor: pointer; font-family: inherit;

  &:hover { background: rgba(56, 189, 248, 0.08); }
  &.active {
    background: linear-gradient(90deg, rgba(109, 40, 217, 0.72), rgba(76, 29, 149, 0.42));
    box-shadow: inset 3px 0 0 #a855f7;
  }
}
.theme-name {
  flex: 1; min-width: 0; .ellipsis();
  font-size: 12px; font-weight: 600;
}
.theme-count {
  width: 46px; flex: 0 0 46px; text-align: right; font-weight: 800;
  color: #fca5a5; .tabular-nums(); font-size: 12px;
}
.theme-20cm {
  flex: none; padding: 2px 6px; border-radius: 5px; white-space: nowrap;
  color: #fecaca; background: rgba(239, 68, 68, 0.16);
  border: 1px solid rgba(239, 68, 68, 0.38); font-size: 10px; line-height: 1.35;
}
.theme-only20 {
  margin-right: 0;
  white-space: nowrap;

  :deep(.el-checkbox__label) { font-size: 11px; color: var(--muted); }
}
.theme-stock-scroll { .scroll-area(560px); }
.theme-stock-table {
  th, td { padding: 8px 9px; }

  thead th {
    position: sticky; top: 0; z-index: 2;
    background: #101a2e;
  }

  .rank {
    width: 38px; text-align: right; color: var(--muted); font-size: 11px;
    .tabular-nums();
  }

  tr.twenty-row { background: rgba(239, 68, 68, 0.05); }
}
.theme-reason {
  max-width: 300px; .ellipsis();
  color: #cbd5e1; font-size: 12px;
}

@media (max-width: 900px) {
  .theme-ladder { grid-template-columns: 1fr; min-height: 0; }
  .theme-ladder-left { border-right: 0; border-bottom: 1px solid var(--border); }
  .theme-list { max-height: 250px; }
  .theme-stock-scroll { max-height: 430px; }
  .theme-reason { max-width: 170px; }
}
</style>
