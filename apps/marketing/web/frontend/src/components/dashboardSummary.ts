import type { Task } from '../lib/operationsInbox'
import type { TrendGroup } from '../lib/api'

export function trendFailures(groups: TrendGroup[]) {
  const failures = new Map<string, Set<string>>()
  for (const group of groups) {
    const message = group.error?.message.trim()
    if (!message) continue
    const sources = failures.get(message) ?? new Set()
    sources.add(group.label)
    failures.set(message, sources)
  }
  return Array.from(failures, ([message, labels]) => ({ message, sources: [...labels].join('、') }))
}

export function nextWeek(today: Date) {
  return Array.from({ length: 7 }, (_, index) => {
    const day = new Date(today.getFullYear(), today.getMonth(), today.getDate() + index)
    const month = day.getMonth() + 1
    const date = day.getDate()
    const stamp = [day.getFullYear(), String(month).padStart(2, '0'), String(date).padStart(2, '0')].join('-')
    return { stamp, date, month, label: index ? '周' + '日一二三四五六'[day.getDay()] : '今天' }
  })
}


/** Preserve the inbox priority and exact owner links; never project completed work as pending. */
export function editorialQueue(items: Task[]) {
  return items.filter(item => ['manuscript', 'version', 'run', 'art', 'capture'].includes(item.kind) &&
    ['unknown', 'failed', 'waiting', 'running'].includes(item.status))
}
