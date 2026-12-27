import type { Idea } from '../lib/api'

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
