<script setup lang="ts">
import { num, pctNum, trendClass } from '../../../format'

withDefaults(
  defineProps<{
    marketAnchor?: any
    prevAnchors?: any[]
    themeAnchors?: any[]
    total20cm?: number
    themeLadder?: any
    selectedTheme?: string
    selectedThemeInfo?: any
  }>(),
  {
    marketAnchor: () => ({}),
    prevAnchors: () => [],
    themeAnchors: () => [],
    total20cm: 0,
    themeLadder: () => ({}),
    selectedTheme: '全部',
    selectedThemeInfo: () => ({})
  }
)

const emit = defineEmits<{
  (e: 'select-theme', theme: string): void
}>()

function anchorStateClass(state?: string) {
  if (state === '断板' || state === '补跌') return 'badge danger'
  if (state === '分歧') return 'badge warn'
  if (state === '加速') return 'badge danger'
  return 'badge muted'
}
</script>

<template>
  <div class="panel">
    <div class="panel-head">
      <div class="panel-title">锚定面板</div>
      <span class="badge" :class="anchorStateClass(marketAnchor.state)">{{ marketAnchor.state || '无锚' }}</span>
    </div>
    <div class="panel-body">
      <div class="anchor-hero">
        <div class="anchor-hero-main">
          <div class="anchor-hero-name">
            {{ marketAnchor.name || marketAnchor.code || '-' }}
            <span class="mono tiny muted">{{ marketAnchor.code }}</span>
          </div>
          <div class="anchor-hero-tags">
            <span class="badge danger">{{ marketAnchor.boards || 0 }}板</span>
            <span v-if="marketAnchor.is_20cm" class="badge danger">20cm</span>
            <span v-if="marketAnchor.is_one_word" class="badge muted">一字</span>
            <span class="badge info">{{ marketAnchor.theme || '-' }}</span>
          </div>
          <div class="anchor-hero-meta">
            今日 <span :class="trendClass(marketAnchor.pct_chg)">{{ pctNum(marketAnchor.pct_chg, 2) }}</span>
            · 最高板回落 {{ num(marketAnchor.max_board_drop) }}
          </div>
        </div>
        <div class="anchor-hero-state">
          <div class="anchor-hero-label">市场总锚</div>
          <div class="anchor-hero-state-text">{{ marketAnchor.broken ? '断板' : (marketAnchor.is_zt ? '涨停' : '未涨停') }}</div>
        </div>
      </div>
      <div class="anchor-prev-line">
        前锚 {{ marketAnchor.prev_name || marketAnchor.prev_code || '-' }}
        <span v-if="marketAnchor.prev_theme"> · {{ marketAnchor.prev_theme }}</span>
        <span class="badge" :class="anchorStateClass(marketAnchor.prev_state)" style="margin-left: 6px">{{ marketAnchor.prev_state || '-' }}</span>
      </div>

      <div class="anchor-section-head">
        <span>强势题材锚</span>
        <span class="tiny muted">点击切换左侧题材</span>
      </div>
      <div class="scroll-y anchor-theme-list">
        <button
          class="anchor-theme-row"
          :class="{ active: selectedTheme === '全部' }"
          @click="emit('select-theme', '全部')"
        >
          <span class="anchor-theme-name">全部强势题材</span>
          <span v-if="total20cm" class="theme-20cm">20cm {{ total20cm }}</span>
          <span class="anchor-theme-stock">{{ themeLadder.active_themes || 0 }} 个题材</span>
          <span class="anchor-theme-count">{{ themeLadder.total_zt || 0 }}</span>
        </button>
        <button
          v-for="t in themeAnchors"
          :key="t.theme"
          class="anchor-theme-row"
          :class="{ active: selectedTheme === t.theme }"
          @click="emit('select-theme', t.theme)"
        >
          <span class="anchor-theme-name">{{ t.label }}</span>
          <span v-if="t.zt_20cm" class="theme-20cm">20cm {{ t.zt_20cm }}</span>
          <span class="anchor-theme-stock">
            {{ t.leader_name || t.leader_code || '-' }}
            <span v-if="t.leader_boards"> · {{ t.leader_boards }}板</span>
            <span v-if="t.leader_is_20cm" class="badge danger" style="margin-left: 4px">20cm</span>
          </span>
          <span class="anchor-theme-count">{{ t.zt_count }}</span>
        </button>
        <div class="empty" v-if="!themeAnchors.length">暂无强势题材锚</div>
      </div>

      <div class="anchor-section-head">
        <span>断板 / 分歧观察</span>
        <span class="tiny muted">风险锚</span>
      </div>
      <div class="anchor-risk-list">
        <div v-for="a in prevAnchors" :key="a.code + a.state" class="list-row anchor-risk-row">
          <span class="nowrap">
            <strong>{{ a.name || a.code }}</strong>
            <span class="tiny muted" style="margin-left: 5px">{{ a.code }}</span>
          </span>
          <span class="badge" :class="anchorStateClass(a.state)">{{ a.state || '-' }}</span>
          <span :class="trendClass(a.pct_chg)">{{ pctNum(a.pct_chg, 2) }}</span>
        </div>
        <div class="empty" v-if="!prevAnchors.length">暂无断板/分歧锚</div>
      </div>
      <div class="note" style="margin-top:10px">
        市场总锚代表最高板核心；题材锚代表强势题材龙一；断板/分歧用于观察风险传导。
      </div>
    </div>
  </div>

  <div class="panel">
    <div class="panel-head">
      <div class="panel-title">当前题材强度</div>
      <span class="badge info">{{ selectedThemeInfo.theme_state || '-' }}</span>
    </div>
    <div class="panel-body">
      <div class="kv" style="grid-template-columns:84px 1fr">
        <span class="k">题材</span><span class="v strong">{{ selectedThemeInfo.label || '-' }}</span>
        <span class="k">涨停 / 20cm</span><span class="v">{{ selectedThemeInfo.zt_count || 0 }} / {{ selectedThemeInfo.zt_20cm || 0 }}</span>
        <span class="k">最高板</span><span class="v">{{ selectedThemeInfo.max_board || 0 }} 板</span>
        <span class="k">近5日涨停</span><span class="v">{{ selectedThemeInfo.recent_zt_sum || 0 }} 家</span>
        <span class="k">题材龙头</span><span class="v">{{ selectedThemeInfo.leader_code || '-' }}{{ selectedThemeInfo.leader_boards ? ` · ${selectedThemeInfo.leader_boards}板` : '' }}</span>
        <span class="k">助攻家数</span><span class="v">{{ selectedThemeInfo.assist_count || 0 }}</span>
      </div>
      <div class="note" style="margin-top:12px">
        短线只看强势题材：左侧按涨停家数排序；右侧按连板高度排序，20cm 标的单独标记。
      </div>
    </div>
  </div>
</template>

<style scoped lang="less">
.anchor-hero {
  display: flex; align-items: flex-start; justify-content: space-between; gap: 12px;
  padding: 13px 14px; border-radius: 10px;
  border: 1px solid rgba(56, 189, 248, 0.28);
  background: linear-gradient(135deg, rgba(56, 189, 248, 0.12), rgba(168, 85, 247, 0.08));
}
.anchor-hero-main { min-width: 0; }
.anchor-hero-name {
  font-size: 20px; font-weight: 800; letter-spacing: 0.3px;

  .mono { font-weight: 400; margin-left: 6px; }
}
.anchor-hero-tags { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
.anchor-hero-meta { color: var(--muted); font-size: 11px; margin-top: 8px; }
.anchor-hero-state {
  text-align: right; flex: none; min-width: 76px;
}
.anchor-hero-state-text { margin-top: 8px; color: #fca5a5; font-size: 16px; font-weight: 800; }
.anchor-hero-label { color: var(--muted); font-size: 10px; letter-spacing: 1px; }

.anchor-prev-line {
  display: flex; align-items: center; flex-wrap: wrap; gap: 4px;
  margin-top: 8px; color: var(--muted); font-size: 11px;
}
.anchor-section-head {
  .flex-between();
  gap: 8px;
  margin: 14px 0 6px; color: #cbd5e1; font-size: 11px; font-weight: 700;
  letter-spacing: 0.5px;
}
.anchor-theme-list {
  .scroll-area(270px);
  border: 1px solid var(--border); border-radius: 9px; background: rgba(8, 15, 28, 0.35);
}
.anchor-theme-row {
  width: 100%; display: flex; align-items: center; gap: 7px;
  padding: 8px 9px; border: 0; border-bottom: 1px solid rgba(148, 163, 184, 0.08);
  background: transparent; color: var(--text); text-align: left; cursor: pointer; font-family: inherit;

  &:hover { background: rgba(56, 189, 248, 0.08); }
  &.active {
    background: linear-gradient(90deg, rgba(109, 40, 217, 0.72), rgba(76, 29, 149, 0.38));
    box-shadow: inset 3px 0 0 #a855f7;
  }
}
.anchor-theme-name {
  flex: 1; min-width: 0; .ellipsis();
  font-size: 12px; font-weight: 600;
}
.anchor-theme-stock {
  max-width: 46%; .ellipsis();
  color: var(--muted); font-size: 10px;
}
.anchor-theme-count {
  flex: 0 0 30px; width: 30px; text-align: right; color: #fca5a5;
  font-weight: 800; font-size: 11px; .tabular-nums();
}
.anchor-risk-list { .scroll-area(150px); border-top: 1px dashed rgba(148, 163, 184, 0.14); }
.anchor-risk-row {
  align-items: center; gap: 8px;

  > span:first-child { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; }
}
.theme-20cm {
  flex: none; padding: 2px 6px; border-radius: 5px; white-space: nowrap;
  color: #fecaca; background: rgba(239, 68, 68, 0.16);
  border: 1px solid rgba(239, 68, 68, 0.38); font-size: 10px; line-height: 1.35;
}
</style>
