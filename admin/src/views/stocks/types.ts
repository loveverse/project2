export type AdjustMode = 'none' | 'qfq' | 'hfq'
export type ChartMode = 'daily' | 'timeshare' | 'm5' | 'm15' | 'm30' | 'm60'
export type TradeSide = 'buy' | 'sell'
export type WorkspaceTab = 'terminal' | 'leaders' | 'cockpit' | 'anomaly' | 'lhb' | 'backtest'

export interface ChanFractal {
  type: 'top' | 'bottom'
  date: string
  price: number
}

export interface ChanStroke {
  index: number
  direction: 'up' | 'down'
  start_date: string
  start_price: number
  end_date: string
  end_price: number
  high: number
  low: number
  change_pct: number
  bars: number
}

export interface ChanSegment {
  index: number
  label: string
  direction: 'up' | 'down'
  start_date: string
  start_price: number
  end_date: string
  end_price: number
  high: number
  low: number
  change_pct: number
  strokes: number
  bars: number
  is_open: boolean
}

export interface ChanZhongshu {
  index: number
  zg: number
  zd: number
  gg: number
  dd: number
  start_date: string
  end_date: string
  strokes: number
  is_open: boolean
  direction: 'range'
}

export interface ChanSignal {
  type: string
  side: 'buy' | 'sell'
  label: string
  date: string
  price: number
  segment_index?: number | null
  zhongshu_index?: number | null
  reason?: string
}

export interface ChanDivergence {
  type: 'top' | 'bottom'
  label: string
  segment_index?: number | null
  date: string
  price: number
  area?: number
  prev_area?: number
  ratio?: number
  confirmed?: boolean
}

export interface ChanSummary {
  date: string
  bias: 'opportunity' | 'risk' | 'neutral'
  label: string
  confidence: 'high' | 'medium' | 'low'
  score: number
  reasons: string[]
  signals?: ChanSignal[]
  trend_label: string
  zhongshu_label: string
  divergence_label: string
  disclaimer: string
}

export interface TimeshareSeries {
  cats: string[]
  prices: (number | null)[]
  avgs: (number | null)[]
  volumes: (number | null)[]
  volumeColors: string[]
  preclose: number | null
  openSpan: [string, string] | null
  closeSpan: [string, string] | null
}

export interface ThemeGroupStock {
  code: string
  name: string
  role?: string
  boards?: number
  is_zt?: boolean
  is_broken?: boolean
  boards_path?: { date: string; boards: number; is_zt: boolean }[]
  first_seal?: string
  seal_amount?: number | null
  float_market_cap?: number | null
  seal_ratio?: number | null
  money_score?: number | null
  sector_score?: number | null
  quadrant?: string
  lifecycle_state?: string
  proxy?: boolean
  identities?: string[]
  primary_identity?: string
  is_early?: boolean
  is_cross?: boolean
  is_anomaly_ok?: boolean
  leader_state?: string
  reg_state?: string
  is_black_room?: boolean
  black_room_until?: string
  trade_forbidden?: boolean
  cycle_peak_boards?: number
  cycle_zt_count?: number
  cycle_dt_count?: number
  cycle_dt_pre_reg?: number
  is_arbitrage?: boolean
  appear_date?: string
  appear_phase?: string
  is_supplement?: boolean
  is_launch_leader?: boolean
  anchor_health?: string
  next_zt_severe?: boolean
  next_zt_reason?: string
}

export interface ThemeGroup {
  theme_name: string
  tier: string
  score?: number | null
  zt_count?: number
  max_board?: number
  zt_20cm?: number
  theme_days?: number | null
  cycle_start_date?: string
  persistence?: number
  persistence_label?: string
  ended?: boolean
  end_date?: string
  end_reason?: string
  leader_mode?: string
  cycle_leader_code?: string
  cycle_leader_name?: string
  cycle_leader_peak_boards?: number
  leader_reg_state?: string
  anchor_health?: string
  stocks: ThemeGroupStock[]
}
