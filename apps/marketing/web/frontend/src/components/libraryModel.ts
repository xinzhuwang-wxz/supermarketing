import type { OutputNode } from '../lib/api'

export const isPdf = (name: string) => /\.pdf$/i.test(name)
export const displayName = (node: OutputNode) => node.meta?.title || node.name

export function matchesSearch(node: OutputNode, terms: string[]) {
  const { meta, path, tags } = node
  const text = [path, meta?.title, meta?.summary, meta?.platform, ...(meta?.tags ?? []), ...(tags ?? [])].join(' ').toLowerCase()
  return terms.every(term => text.includes(term))
}

/** Browse one level. Search and kind filters look through its subfolders. */
export function libraryResults(nodes: OutputNode[], query: string, filter: string, sort: string) {
  const terms = query.trim().toLowerCase().split(/\s+/).filter(Boolean)
  const dirs: OutputNode[] = []
  const files: OutputNode[] = []
  const recursive = !!terms.length || filter !== 'all'
  function visit(node: OutputNode) {
    if (node.type === 'dir') {
      if (filter === 'all' && (!terms.length || matchesSearch(node, terms))) dirs.push(node)
      if (recursive) node.children?.forEach(visit)
    } else if ((filter === 'all' || node.kind === filter || (filter === 'text' && isPdf(node.name)))
      && (!terms.length || matchesSearch(node, terms))) files.push(node)
  }
  nodes.forEach(visit)
  const compare = sort === 'name'
    ? (a: OutputNode, b: OutputNode) => displayName(a).localeCompare(displayName(b), 'zh-CN', { numeric: true })
    : (a: OutputNode, b: OutputNode) => (b.mtime ?? 0) - (a.mtime ?? 0)
  return { dirs: dirs.sort(compare), files: files.sort(compare), recursive }
}

export function fileSize(bytes?: number) {
  if (bytes === undefined) return ''
  if (bytes < 1024) return bytes + ' B'
  if (bytes < 1024 ** 2) return (bytes / 1024).toFixed(1) + ' KB'
  if (bytes < 1024 ** 3) return (bytes / 1024 ** 2).toFixed(1) + ' MB'
  return (bytes / 1024 ** 3).toFixed(1) + ' GB'
}

export function updated(seconds?: number) {
  if (!seconds) return ''
  return new Date(seconds * 1000).toLocaleString('zh-CN', { dateStyle: 'short', timeStyle: 'short', hour12: false })
}
