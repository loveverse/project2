import { pct, pctNum } from '../../format'

export function hasValue(value: any) {
  return value !== null && value !== undefined && value !== '' && !Number.isNaN(Number(value))
}

export function moneyValue(value: any, ratio = false) {
  if (!hasValue(value)) return '无样本'
  return ratio ? pct(value) : pctNum(value)
}
