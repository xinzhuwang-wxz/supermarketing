import type { Idea } from '../lib/api'

const identifier = /\b(?:[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}|[\da-f]{32,64})\b/gi
const compact = (value: string) => value.normalize('NFKC').replace(/[\s\p{P}\p{S}]/gu, '').toLowerCase()

/** Compact source labels never replace the original title, note or reference. */
export function ideaSource(value?: string) {
  const raw = value?.trim()
  if (!raw) return '手动选题'
  if (/^https?:\/\//i.test(raw)) {
    try { return new URL(raw).hostname.replace(/^www\./, '') } catch { return '外部链接' }
  }
  return raw.replace(identifier, '').replace(/[\s·:：/#_-]+$/, '') || '外部来源'
}

export function ideaPreview(idea: Pick<Idea, 'title'|'note'|'source'>) {
  const source = ideaSource(idea.source)
  const community = /^(?:演练\s*·\s*)?社区评论/.test(source)
  const title = (community ? idea.title.replace(/^(?:演练\s*·\s*)?[^·\n]{1,40}\s*·\s*/, '') : idea.title)
    .replace(identifier, '').trim() || '查看选题'
  const key = compact(title)
  const lines = (idea.note || '').split(/\r?\n/).map(line => line.trim())
  const excerpt = lines.map(line => line
    .replace(/^(?:演练评论\s*·\s*|#+\s*|[-*>]\s+)/, '')
    .replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
    .replace(identifier, '').replace(/[*_`]/g, '').trim())
    .find(line => {
      if (!line || /^(?:原作品\s+|https?:\/\/|#?\/?improvements\/publication\/|#\/)/i.test(line)) return false
      const text = compact(line)
      return !!text && !key.includes(text) && !text.startsWith(key)
    })
  return { title, source, excerpt: excerpt?.slice(0,160) || '' }
}
