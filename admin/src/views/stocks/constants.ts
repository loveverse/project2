import type { AdjustMode, ChartMode, WorkspaceTab } from './types'

export const WORKSPACE_TABS: { key: WorkspaceTab; label: string }[] = [
  { key: 'terminal', label: '工作台' },
  { key: 'leaders', label: '找龙头' },
  { key: 'cockpit', label: '驾驶舱' },
  { key: 'anomaly', label: '异动监控' },
  { key: 'lhb', label: '龙虎榜' },
  { key: 'backtest', label: '回测' }
]

export const BOARD_LABELS: Record<string, string> = {
  sh: '沪市',
  sz: '深市',
  cy: '创业板',
  kc: '科创板',
  bj: '北交所'
}

export const CHART_MODE_OPTIONS: { key: ChartMode; label: string }[] = [
  { key: 'daily', label: '日K' },
  { key: 'timeshare', label: '分时' },
  { key: 'm5', label: '5分' },
  { key: 'm15', label: '15分' },
  { key: 'm30', label: '30分' },
  { key: 'm60', label: '60分' }
]

export const MINUTE_PERIOD_MAP: Record<string, number> = { m5: 5, m15: 15, m30: 30, m60: 60 }

export const ADJUST_OPTIONS: { key: AdjustMode; label: string }[] = [
  { key: 'none', label: '不复权' },
  { key: 'qfq', label: '前复权' },
  { key: 'hfq', label: '后复权' }
]

export const ADJUST_LABELS: Record<AdjustMode, string> = { none: '不复权', qfq: '前复权', hfq: '后复权' }

export const SIGNAL_COLORS: Record<string, string> = {
  first_buy: '#ef4444',
  second_buy: '#f97316',
  third_buy: '#fb7185',
  first_sell: '#22c55e',
  second_sell: '#10b981',
  third_sell: '#84cc16'
}

export const COMPARE_COLORS = ['#38bdf8', '#f59e0b', '#a855f7', '#22d3ee', '#f472b6', '#84cc16']

export const INDEX_OPTIONS = [
  { code: 'sh000001', name: '上证指数' },
  { code: 'sz399001', name: '深证成指' },
  { code: 'sz399006', name: '创业板指' },
  { code: 'sh000688', name: '科创50' }
]

export const ACTIVE_TIERS = ['主线', '启动', 'mainline', 'launch']
