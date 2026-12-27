import { publicationWindows } from './insightMetrics'

type Snapshot = Parameters<typeof publicationWindows>[0] & { simulatedAt?: string }
type Row = {
  accountId: string; publicationId: string | null; observationBasis?: string; metric: string
  revision: number; windowStart: string; windowEnd: string; observedAt: string; scope: string
}

/** Rehearsal clocks never populate publishedAt or feed the real calendar. */
export function feedbackPeriods(work: Snapshot, now = Date.now()) {
  if (work.source !== 'simulation') return publicationWindows(work, now)
  const start = Date.parse(work.simulatedAt || '')
  if (!Number.isFinite(start) || start > now) return []
  return [24,168].map(hours => {
    const end = start + hours * 3600000
    return {label: hours === 24 ? '24 小时' : '7 天', start: new Date(start).toISOString(),
      end: new Date(end).toISOString(), ready: end <= now}
  })
}

export function rehearsalWindow<T extends Row>(work: Snapshot, rows: T[], start: string, end: string) {
  const latest = new Map<string,T>()
  const from = Date.parse(start), until = Date.parse(end)
  if (!(from < until) || work.source !== 'simulation') return { latest, issue: '请核对演练快照和起止时间。' }
  for (const row of rows) {
    if (work.accountId !== row.accountId || row.publicationId !== work.publicationId || row.scope !== 'work' ||
      row.observationBasis !== 'simulation' || Date.parse(row.windowStart) !== from || Date.parse(row.windowEnd) !== until) continue
    if (row.revision > (latest.get(row.metric)?.revision ?? 0)) latest.set(row.metric, row)
  }
  for (const [metric,row] of latest) if (!(Date.parse(row.observedAt) >= until)) latest.delete(metric)
  return {latest, issue: ''}
}
