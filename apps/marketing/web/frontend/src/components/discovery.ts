import type { Idea, TrendItem, TrendGroup } from '../lib/api'

const normalize = (value: string) => value.normalize('NFKD').replace(/\p{M}/gu, '').toLowerCase()

export function discoveryFilter(query = '') {
  const terms = normalize(query).split(/\s+/).filter(Boolean)
  return (...fields: (string | null | undefined)[]) => {
    if (!terms.length) return true
    const text = normalize(fields.join(' '))
    return terms.every(term => text.includes(term))
  }
}

// Carry only an ID for the next in-app visit. The destination reads its own authorized list.
let requestedIdea = ''
export function openSavedIdea(id: Idea['id']) {
  requestedIdea = id
  window.location.hash = '#/ideas'
}
export function takeSavedIdea() {
  const id = requestedIdea
  requestedIdea = ''
  return id
}

export function localDay(now = new Date()) {
  const pad = (n: number) => String(n).padStart(2, '0')
  return [now.getFullYear(), pad(now.getMonth() + 1), pad(now.getDate())].join('-')
}

const plainText = (value: string) => value.replace(/\s+/g, ' ').replace(/[\\`*_[\]<>]/g, '\\$&')

export function trendHeat(item: TrendItem) {
  const heat = item.hot || item.heat.text || item.heat.value?.toString()
  if (!heat) return ''
  return heat.endsWith(item.heat.unit) ? heat : heat + item.heat.unit
}

// Use the displayed snapshot, even if the source refreshes before the idea is opened.
export function trendNote(group: TrendGroup, item: TrendItem, index: number, failed = false) {
  const historical = group.stale || group.error || failed
  const heat = trendHeat(item)
  return [
    `热点来源 · ${plainText(group.label)} · 第 ${index + 1} 位 · ${plainText(heat) || '未提供热度'}`,
    `取得时间 · ${group.fetched_at || '待核实'}${historical ? '（历史快照，使用前请重新核实）' : ''}`,
    `发布时间 · ${item.published_at || '待核实'}`,
    item.url ? `原链 · <${item.url}>` : '未提供原链',
  ].join('\n')
}

export function breakdownNote(analysis: string, original: string) {
  // Keep pasted Markdown as literal source material, including embedded fences.
  let length = 3
  for (const [run] of original.matchAll(/~{3,}/g)) length = Math.max(length, run.length + 1)
  const fence = '~'.repeat(length)
  return `${analysis}\n\n## 拆解原文\n\n${fence}\n${original}\n${fence}`
}
