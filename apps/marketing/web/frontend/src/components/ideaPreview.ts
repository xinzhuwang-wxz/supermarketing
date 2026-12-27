import type { Idea } from '../lib/api'

const identifier = /\b(?:[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}|[\da-f]{32,64})\b/gi
const compact = (value: string) => value.normalize('NFKC').replace(/[\s\p{P}\p{S}]/gu, '').toLowerCase()

/** Compact source labels never replace the original title, note or reference. */
export function ideaSource(value?: string) {
  const raw = value?.trim()
  if (!raw) return '手动选题'
  const plan = /^内容策略 · 第 \d+ 代 · (v\d+) · 候选 (\d+)$/.exec(raw)
  if (plan) return '周计划 ' + plan[1] + ' · 第 ' + plan[2] + ' 项'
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
    .find((line) => {
      if (!line || /^(?:原作品\s+|https?:\/\/|#?\/?improvements\/publication\/|#\/)/i.test(line)) return false
      const text = compact(line)
      return !!text && !key.includes(text) && !text.startsWith(key)
    })
  return { title, source, excerpt: excerpt?.slice(0,160) || '' }
}

/** Keep exact source timestamps in the editable note. Format only recognized generated citations. */
export function ideaNote(idea: Pick<Idea, 'source'|'note'>) {
  const note = idea.note || ''
  const show = (value:string) => new Date(value).toLocaleString('zh-CN', {
    year:'numeric', month:'long', day:'numeric', hour:'2-digit', minute:'2-digit', second:'2-digit', timeZoneName:'short',
  })
  if (note.startsWith('热点来源 · ')) {
    const rows = note.split('\n')
    if (!/^热点来源 · .+ · 第 \d+ 位 · /.test(rows[0]) || !/^原链 · <https?:\/\/|^未提供原链$/.test(rows[3])) return note
    const stamp = /^(取得时间|发布时间) · (\d{4}-\d\d-\d\dT[\d:.]+(?:Z|[+-]\d\d:\d\d))(（历史快照，使用前请重新核实）)?$/
    for (const i of [1, 2]) {
      const time = stamp.exec(rows[i])
      if (time && Number.isFinite(Date.parse(time[2]))) {
        rows[i] = time[1] + ' · ' + show(time[2]) + (time[3] ? '（上次结果，使用前请重新核实）' : '')
      }
    }
    return rows.join('\n')
  }
  if (idea.source !== '研究样本') return note
  const lines = note.split('\n')
  const recorded = /^发生 (\d{4}-\d\d-\d\dT[\d:.]+Z) · 取数 (\d{4}-\d\d-\d\dT[\d:.]+Z)$/
  const citation = /^\[查看原信号 · 取用 v(\d+)\]\((#\/ideas\/signal\/[a-f0-9-]{36})\)$/
  for (let i = 1; i < lines.length; i++) {
    const source = citation.exec(lines[i])
    const times = source && recorded.exec(lines[i-1])
    if (!source || !times || !Number.isFinite(Date.parse(times[1])) || !Number.isFinite(Date.parse(times[2]))) continue
    lines[i-1] = '发生 ' + show(times[1]) + (times[1] === times[2] ? ' · 同时采集' : ' · 采集 ' + show(times[2]))
    lines[i] = '[查看研究来源 · v' + source[1] + '](' + source[2] + ')'
  }
  return lines.join('\n')
}
