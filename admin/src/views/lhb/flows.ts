import type { BoardRow, Seat } from './types'

export const channels = { all: '全部席位', org: '机构专用', connect: '沪深股通', tagged: '关联席位' }
export type Channel = keyof typeof channels

export function matches(s: Seat, channel: Channel) {
  switch (channel) {
    case 'org': return s.seat === '机构专用'
    case 'connect': return s.seat === '沪股通专用' || s.seat === '深股通专用'
    case 'tagged': return s.aliases.length > 0
    case 'all': return true
  }
}

// 一个席位可以有多个标签，同一条披露只计一次。未上榜和净额为零分开。
export function seatNet(row: BoardRow, channel: Channel) {
  if (channel === 'all') return row.net
  const seats = row.seats.filter(s => matches(s, channel))
  return seats.length ? seats.reduce((n, s) => n + Math.round(s.net * 100), 0) / 100 : null
}
