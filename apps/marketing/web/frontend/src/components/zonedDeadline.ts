import type { ScheduleItem } from '../lib/api'

export function dayInZone(timeZone: string, offset = 0) {
  const current = new Intl.DateTimeFormat('sv-SE', { timeZone }).format(new Date())
  const date = new Date(current + 'T00:00:00Z')
  date.setUTCDate(date.getUTCDate() + offset)
  return date.toISOString().slice(0, 10)
}

export function scheduleStamp(item: ScheduleItem) {
  const local = [item.date, item.time, item.timeZone].filter(Boolean).join(' ')
  if (!item.scheduledUtc) return local
  const instant = new Date(item.scheduledUtc)
  return local + ' · UTC ' + instant.toISOString().slice(0, 16).replace('T', ' ')
}

export const deviceZone = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'

export function wallTime(instant: string, timeZone: string) {
  if (!instant) return ''
  return new Intl.DateTimeFormat('sv-SE', {
    timeZone, year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
  }).format(new Date(instant)).replace(' ', 'T')
}

// Probe both sides of a possible offset transition, then require a unique round trip.
export function resolveWall(value: string, zone: string) {
  if (!value) return ''
  const wall = value.length === 16 ? value + ':00' : value
  const stamp = Date.parse(wall + 'Z')
  if (!Number.isFinite(stamp)) return ''
  const matches = new Set<string>()
  for (const shift of [-36, 0, 36]) {
    const sample = stamp + shift * 3600000
    const offset = Date.parse(wallTime(new Date(sample).toISOString(), zone) + 'Z') - sample
    const candidate = new Date(stamp - offset).toISOString()
    if (wallTime(candidate, zone) === wall) matches.add(candidate)
  }
  return matches.size === 1 ? [...matches][0] : ''
}

export function zonedStamp(iso: string, zone = deviceZone) {
  return wallTime(iso, zone).replace('T', ' ') + ' ' + zone
}
