import { fetchOutputs, request, type OutputNode } from '../lib/api'
import type { Directory } from './workspaceNavigation'

type Scope = { accountId: string; bindingGeneration: number | null }

/** The library checks file permissions server-side. Its tree does not echo the reader. */
export async function dashboardLibrary(scope: Scope) {
  const roots = await fetchOutputs()
  const directory = await request<Directory>('/api/operating-accounts')
  const current = directory.accounts.find(row => row.accountId === directory.active)
  if ((directory.active ?? '') !== scope.accountId || (current?.bindingGeneration ?? null) !== scope.bindingGeneration) {
    throw Error('经营账号或绑定已变化，请刷新')
  }
  const files: OutputNode[] = []
  function visit(node: OutputNode) {
    if (node.type === 'file') files.push(node)
    else node.children?.forEach(visit)
  }
  roots.forEach(visit)
  files.sort((a, b) => (b.mtime ?? 0) - (a.mtime ?? 0))
  return { projects: roots.slice(0, 6), recent: files.slice(0, 6), count: files.length,
    accountId: scope.accountId, bindingGeneration: scope.bindingGeneration }
}

export function libraryHref(path: string) {
  return '#/outputs/' + path.split('/').map(encodeURIComponent).join('/')
}
