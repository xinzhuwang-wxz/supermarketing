export const windows = [
  ['last', '较上次'], ['day', '24 小时'], ['week', '7 天'], ['month', '30 天'], ['year', '365 天'],
] as const
export const metrics = [['followers', '粉丝'], ['likes', '获赞'], ['posts', '作品']] as const
export type WindowKey = (typeof windows)[number][0]
type MetricKey = (typeof metrics)[number][0]
type Metrics = Record<MetricKey, number | null>
export type Sample = {
  accountId: string
  generation: number
  subject: string
  count: number
  source: string
  current: Metrics & { observedAt: string; observationId: string }
  growth: Record<WindowKey, (Metrics & { since_days: number }) | null>
}

export function amount(value: number | null | undefined) {
  if (value == null) return '缺失'
  if (value > 0 && value < 0.000001) return '<0.000001'
  return value.toLocaleString('zh-CN', { maximumFractionDigits: 6 })
}

export function localTime(time: string) {
  return new Date(time).toLocaleString('zh-CN', { hour12: false })
}

// Each column compares the same metric across windows. A missing observation is never a zero.
export function change(growth: Sample['growth'], window: WindowKey, key: MetricKey) {
  const baseline = growth[window]
  const value = baseline?.[key]
  if (value == null) return { text: baseline ? '缺失' : '无基线' }
  const peak = Math.max(...windows.map(([w]) => Math.abs(growth[w]?.[key] ?? 0)))
  return {
    text: (value > 0 ? '+' : '') + amount(value),
    direction: value > 0 ? 'up' : value < 0 ? 'down' : 'flat',
    width: peak ? 50 * Math.abs(value) / peak : 0,
  }
}

export function interval(days: number) {
  return days === 0 ? '不足 0.1 天' : days + ' 天'
}

export const originLabels: Record<string, string> = { manual: '人工记录', import: '来源导入', simulation: '本地演练' }
export function reportSources(inputs: { source: string }[]) {
  return [...new Set(inputs.map(i => originLabels[i.source] ?? '来源待核对'))].join('、') || '无输入'
}

// Report versions arrive newest first. Never imply that another work's report belongs to the selected one.
export function selectReport<T extends {
  reportId: string
  inputManifest: { inputs: { publicationId: string | null }[] }
}>(reports: T[], choice: string, publicationId?: string) {
  return reports.find(r => r.reportId === choice) ?? (publicationId
    ? reports.find(r => r.inputManifest.inputs.some(i => i.publicationId === publicationId))
    : reports[0])
}

// Keep the same local wall clock as the observation form, including DST changes.
export function completedWeek(now = new Date()) {
  const midnight = (offset: number) => {
    const date = new Date(now.getFullYear(), now.getMonth(), now.getDate() + offset)
    return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16)
  }
  return { start: midnight(-7), end: midnight(0), through: midnight(-1).slice(0, 10) }
}

type WorkSnapshot = {
  accountId: string
  publicationId: string
  deliveryId: string | null
  source: string
  publishedAt?: string
}
type WorkReading = {
  accountId: string
  publicationId: string | null
  deliveryId?: string | null
  scope: string
  source: string
  observationBasis?: string
  metric: string
  revision: number
  windowStart: string
  windowEnd: string
  observedAt: string
}

export function workWindow<T extends WorkReading>(
  account: string, work: WorkSnapshot, publications: WorkSnapshot[], observations: T[], start: string, end: string,
) {
  const from = Date.parse(start), until = Date.parse(end)
  const latest = new Map<string, T>()
  if (!(from < until)) return { latest, issue: '请填写起止时间，结束须晚于开始。' }
  if (account !== work.accountId || !['manual', 'import'].includes(work.source))
    return { latest, issue: '仅统计本号实际作品，演练快照不计入。' }
  if (work.publishedAt && Date.parse(work.publishedAt) >= until)
    return { latest, issue: '窗口结束时作品尚未发表。' }

  // The server revisions a delivery across snapshots. A correction can move it to another snapshot.
  const actual = new Set(publications.filter(p => p.accountId === account && ['manual', 'import'].includes(p.source)
    && (p.publicationId === work.publicationId || (work.deliveryId && work.deliveryId === p.deliveryId)))
    .map(p => p.publicationId))
  for (const row of observations) {
    if (row.accountId !== account || row.scope !== 'work' || !['manual', 'import'].includes(row.source)
      || (row.observationBasis && row.observationBasis !== 'observed')
      || !row.publicationId || !actual.has(row.publicationId)
      || Date.parse(row.windowStart) !== from || Date.parse(row.windowEnd) !== until) continue
    if (row.revision > (latest.get(row.metric)?.revision ?? 0)) latest.set(row.metric, row)
  }
  for (const [metric, row] of latest) {
    if (row.publicationId !== work.publicationId || !(Date.parse(row.observedAt) >= until)) latest.delete(metric)
  }
  return { latest, issue: '' }
}

/** Elapsed hours from an evidenced publication, independent of local midnight and DST. */
export function publicationWindows(work: WorkSnapshot, now = Date.now()) {
  const start = Date.parse(work.publishedAt ?? '')
  if (!Number.isFinite(start) || start > now || !['manual', 'import'].includes(work.source)) return []
  return [24, 168].map((hours) => {
    const end = start + hours * 3600000
    return { label: hours === 24 ? '24 小时' : '7 天', start: new Date(start).toISOString(),
      end: new Date(end).toISOString(), ready: end <= now }
  })
}

export function localField(instant: string) {
  const d = new Date(instant)
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 23)
}

export function zonedInput(localTime: string) {
  const offset = -new Date(localTime).getTimezoneOffset()
  const pair = (number: number) => String(Math.abs(number)).padStart(2, '0')
  return localTime + (offset < 0 ? '-' : '+') + pair(Math.trunc(offset / 60)) + ':' + pair(offset % 60)
}
