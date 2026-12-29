<script setup lang="ts">
import { money, num, signed, trendClass } from '../../../format'
import { hasValue } from '../utils'

withDefaults(
  defineProps<{
    mainlines?: any[]
    coreRows?: any[]
    themes?: string[]
    coreTheme?: string
  }>(),
  {
    mainlines: () => [],
    coreRows: () => [],
    themes: () => [],
    coreTheme: ''
  }
)

const emit = defineEmits<{
  (e: 'select-core-theme', theme: string): void
  (e: 'open-stock', code?: string): void
}>()

function onThemeChange(value: string) {
  emit('select-core-theme', value)
}

function persistenceLabel(row: any) {
  const days = Number(row?.persistence || 0)
  if (row?.persistence_label) return row.persistence_label
  if (days >= 8) return '长周期'
  if (days >= 5) return '持续性强'
  return ''
}

function persistenceClass(row: any) {
  const days = Number(row?.persistence || 0)
  if (days >= 8) return 'danger'
  if (days >= 5) return 'warn'
  return 'muted'
}

function anchorClass(value?: string) {
  if (value === '健康') return 'success'
  if (value === '监管观察') return 'warn'
  if (value === '强负反馈') return 'danger'
  return 'muted'
}

function leaderLabel(row: any) {
  if (!row?.cycle_leader_name) return ''
  const boards = row.cycle_leader_peak_boards ? ` ${row.cycle_leader_peak_boards}板` : ''
  return `周期龙头 ${row.cycle_leader_name}${boards}`
}
</script>

<template>
  <div class="mainline-section-head">
    <span>主线列表</span>
    <span class="tiny muted">仅展示后端确认的主线 / 轮动</span>
  </div>
  <div class="scroll-x">
    <table class="tbl mainline-table" v-if="mainlines.length">
      <thead>
        <tr>
          <th>题材</th>
          <th>阶段</th>
          <th>结构与锚定</th>
          <th class="num">持续天数</th>
          <th class="num">主线分</th>
          <th class="num">家数</th>
          <th class="num">最高板</th>
          <th class="num">20cm</th>
          <th class="num">RS5</th>
          <th class="num">周期</th>
          <th>置信度</th>
        </tr>
      </thead>
      <tbody>
        <tr
          v-for="m in mainlines"
          :key="m.theme_name"
          :class="{ active: coreTheme === m.theme_name, 'mainline-ended': m.ended, 'mainline-negative': m.anchor_health === '强负反馈' }"
          @click="emit('select-core-theme', m.theme_name)"
        >
          <td class="nowrap strong">
            {{ m.theme_name || '-' }}
            <div class="tiny muted" v-if="m.ended">
              已终结<span v-if="m.end_date"> · {{ m.end_date }}</span>
              <span v-if="m.end_reason"> · {{ m.end_reason }}</span>
            </div>
          </td>
          <td>
            <span class="badge" :class="m.tier === '主线' ? 'danger' : 'info'">{{ m.tier || '-' }}</span>
          </td>
          <td class="tiny">
            <span class="badge info" v-if="m.leader_mode">{{ m.leader_mode }}</span>
            <span class="mainline-leader" v-if="leaderLabel(m)">{{ leaderLabel(m) }}</span>
            <span class="badge" :class="anchorClass(m.anchor_health)" v-if="m.anchor_health">
              锚定 {{ m.anchor_health }}
            </span>
            <div class="mainline-sell-only" v-if="m.anchor_health === '强负反馈'">只卖不买</div>
          </td>
          <td class="num">
            {{ hasValue(m.persistence) ? `${num(m.persistence)}天` : '-' }}
            <span class="badge" :class="persistenceClass(m)" v-if="persistenceLabel(m)">
              {{ persistenceLabel(m) }}
            </span>
          </td>
          <td class="num">{{ num(m.score, 1) }}</td>
          <td class="num">{{ num(m.zt_count) }}</td>
          <td class="num">{{ m.max_board ? `${m.max_board}板` : '-' }}</td>
          <td class="num">{{ num(m.zt_20cm) }}</td>
          <td class="num" :class="trendClass(m.rs_5d)">{{ hasValue(m.rs_5d) ? `${signed(m.rs_5d)}%` : '-' }}</td>
          <td class="num">{{ m.theme_days != null ? `${m.theme_days}天` : '-' }}</td>
          <td class="tiny muted">{{ m.confidence || '-' }}</td>
        </tr>
      </tbody>
    </table>
    <div class="empty" v-else>今日无确认主线</div>
  </div>

  <div class="mainline-section-head" style="margin-top:14px">
    <span>核心股强度</span>
    <div class="field">
      <el-select
        :model-value="coreTheme"
        size="small"
        class="core-theme"
        style="width: 160px"
        placeholder="暂无主线"
        @update:model-value="onThemeChange"
      >
        <el-option v-if="!themes.length" label="暂无主线" value="" />
        <el-option v-for="theme in themes" :key="theme" :value="theme" :label="theme" />
      </el-select>
    </div>
  </div>
  <div class="scroll-x">
    <table class="tbl core-table" v-if="coreRows.length">
      <thead>
        <tr>
          <th>名称</th>
          <th>角色</th>
          <th class="num">板高</th>
          <th class="num">首封</th>
          <th class="num">封单/流通市值</th>
          <th class="num">资金/板块</th>
          <th>象限</th>
          <th class="num">RS vs 板块</th>
          <th>强弱</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="c in coreRows" :key="c.code" @click="emit('open-stock', c.code)">
          <td class="nowrap">
            <span class="strong">{{ c.name || c.code }}</span>
            <span class="mono tiny muted" style="margin-left:6px">{{ c.code }}</span>
          </td>
          <td><span class="badge muted">{{ c.role || '-' }}</span></td>
          <td class="num">{{ c.boards ? `${c.boards}板` : '-' }}</td>
          <td class="num tiny">{{ c.first_seal || '-' }}
            <span v-if="c.proxy" class="badge muted" style="margin-left:4px">代理</span>
          </td>
          <td class="num tiny">
            {{ hasValue(c.seal_amount) ? money(c.seal_amount) : '-' }}
            <span class="muted">/ {{ hasValue(c.float_market_cap) ? money(c.float_market_cap) : '-' }}</span>
          </td>
          <td class="num tiny">{{ num(c.money_score, 0) }} / {{ num(c.sector_score, 0) }}</td>
          <td class="tiny muted">{{ c.quadrant || '-' }}</td>
          <td class="num" :class="trendClass(c.rs_diff)">{{ hasValue(c.rs_diff) ? `${signed(c.rs_diff)}%` : '-' }}</td>
          <td>
            <span v-if="c.vs_sector" class="badge" :class="c.vs_sector === '强于板块' ? 'success' : 'warn'">
              {{ c.vs_sector }}
            </span>
            <span v-else class="tiny muted">-</span>
          </td>
        </tr>
      </tbody>
    </table>
    <div class="empty" v-else>该主线暂无核心股角色数据</div>
  </div>
</template>

<style scoped lang="less">
.mainline-section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 6px;
  color: #cbd5e1;
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.5px;
}
.mainline-table {
  min-width: 900px;

  tbody {
    tr { cursor: pointer; }

    tr.active { background: rgba(56, 189, 248, 0.10); }

    tr.mainline-ended {
      opacity: 0.55;
      filter: grayscale(0.7);
    }

    tr.mainline-negative {
      opacity: 0.62;
      filter: grayscale(0.55);
      background: rgba(239, 68, 68, 0.06);
    }
  }
}
.mainline-leader { margin: 0 4px; color: #fed7aa; white-space: nowrap; }
.mainline-sell-only { margin-top: 2px; color: #fecaca; font-weight: 700; }
.core-table {
  min-width: 860px;

  tbody tr { cursor: pointer; }
}
.core-theme { width: 160px; }
</style>
