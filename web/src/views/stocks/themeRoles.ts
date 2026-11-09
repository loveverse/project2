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
    '题材龙',
    '趋势龙',
    '情绪龙',
    '补涨龙',
    '补涨',
    '穿越龙',
    '板块龙',
    '先于',
    '卡位',
    '情绪先锋',
    '前排',
    '中军',
    '跟风',
    '伴生',
    '锚定/监管',
    '监管',
    '高波动套利',
    '绕异动'
  ]
  return known.find((item) => value.startsWith(item)) || value
}

export function roleClass(role?: string) {
  const label = roleLabel(role)
  if (label === '总龙') return 'role-dragon'
  if (label === '题材龙') return 'role-theme'
  if (label === '趋势龙') return 'role-trend'
  if (label === '情绪龙') return 'role-emotion'
  if (label === '补涨龙') return 'role-supplement'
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
  if (label === '锚定/监管' || label === '监管') return 'role-reg'
  if (label === '高波动套利') return 'role-arbitrage'
  if (label === '绕异动') return 'role-anomaly'
  return ''
}

export function anchorHealthClass(value?: string) {
  const text = String(value || '')
  if (text === '强负反馈') return 'anchor-negative'
  if (text === '监管观察') return 'anchor-watch'
  if (text === '健康') return 'anchor-healthy'
  return 'anchor-neutral'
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
  const roleText = String(stock.role || '')
  const isAnchorRole = roleText.includes('锚定') || roleText.includes('监管')
  const flags: string[] = []
  if (stock.is_early && !labels.includes('先于')) flags.push('先于')
  if (stock.is_cross && !labels.includes('穿越龙')) flags.push('穿越')
  if (stock.is_anomaly_ok && !labels.includes('绕异动')) flags.push('绕异动')
  const regActive =
    Boolean(stock.is_black_room) ||
    Boolean(stock.trade_forbidden) ||
    Boolean(stock.reg_state && stock.reg_state !== '正常')
  if (regActive && !isAnchorRole && !labels.includes('监管')) {
    flags.push('监管')
  }
  if (stock.is_arbitrage && !labels.includes('高波动套利')) flags.push('高波动套利')
  if (
    stock.is_supplement &&
    !roleText.includes('补涨') &&
    !labels.includes('补涨') &&
    !labels.includes('补涨龙')
  ) {
    flags.push('补涨')
  }
  if (stock.next_zt_severe && !labels.includes('次日涨停触异动')) flags.push('次日涨停触异动')
  if (stock.appear_phase && stock.appear_phase !== '未出现') flags.push(stock.appear_phase)
  return flags
}

export function boardsPathLabel(stock: ThemeGroupStock) {
  const path = stock.boards_path || []
  if (!path.length) return '-'
  return path.map((item) => (item.is_zt && item.boards ? String(item.boards) : '-')).join('→')
}
