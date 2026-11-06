import { ACTIVE_TIERS } from './constants'
import type { ThemeGroup, ThemeGroupStock } from './types'

export function isActiveTier(tier?: string) {
  return ACTIVE_TIERS.includes(String(tier || ''))
}

export function tierClass(tier?: string) {
  const value = String(tier || '')
  if (value === '主线' || value === 'mainline') return 'tier-mainline'
  if (value === '轮动' || value === 'rotation') return 'tier-rotation'
  return 'tier-weak'
}

export function roleLabel(role?: string) {
  const value = String(role || '')
  if (!value) return ''
  const known = [
    '总龙',
    '穿越龙',
    '板块龙',
    '先于',
    '卡位',
    '情绪先锋',
    '前排',
    '中军',
    '跟风',
    '补涨',
    '伴生',
    '绕异动'
  ]
  return known.find((item) => value.startsWith(item)) || value
}

export function roleClass(role?: string) {
  const label = roleLabel(role)
  if (label === '总龙') return 'role-dragon'
  if (label === '穿越龙') return 'role-cross'
  if (label === '板块龙') return 'role-sector'
  if (label === '先于') return 'role-early'
  if (label === '卡位') return 'role-card'
  if (label === '情绪先锋') return 'role-pioneer'
  if (label === '前排') return 'role-front'
  if (label === '中军') return 'role-core'
  if (label === '跟风') return 'role-follow'
  if (label === '补涨') return 'role-catchup'
  if (label === '伴生') return 'role-companion'
  if (label === '绕异动') return 'role-anomaly'
  return ''
}

export function persistenceClass(group: ThemeGroup) {
  const days = Number(group.persistence || group.theme_days || 0)
  if (days >= 8) return 'persistence-long'
  if (days >= 5) return 'persistence-strong'
  return ''
}

export function persistenceLabel(group: ThemeGroup) {
  if (group.persistence_label) return group.persistence_label
  const days = Number(group.persistence || group.theme_days || 0)
  if (days >= 8) return '长周期'
  if (days >= 5) return '持续性强'
  return ''
}

export function identityFlags(stock: ThemeGroupStock) {
  const labels = stock.identities || []
  const flags: string[] = []
  if (stock.is_early && !labels.includes('先于')) flags.push('先于')
  if (stock.is_cross && !labels.includes('穿越龙')) flags.push('穿越')
  if (stock.is_anomaly_ok && !labels.includes('绕异动')) flags.push('绕异动')
  return flags
}

export function boardsPathLabel(stock: ThemeGroupStock) {
  const path = stock.boards_path || []
  if (!path.length) return '-'
  return path.map((item) => (item.is_zt && item.boards ? String(item.boards) : '-')).join('→')
}
