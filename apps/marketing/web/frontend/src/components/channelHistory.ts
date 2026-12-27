export type Scheduled = {
  scheduleId: string
  operationId: string
  bindingGeneration: number
  state: string
  dueAt: string
  expiresAt: string
  mode?: 'authentication' | 'simulation' | 'manual' | null
  title?: string | null
}
type Receipt = {
  operationId: string
  bindingGeneration: number
  title: string
  at: string
  status: 'queued' | 'unknown' | 'waiting' | 'done' | 'failed'
  result: string
  draftNumber?: string
  historyEvidence?: {
    hasWorkId: boolean
    observation: string
    observedAt: string | null
    source: string
    access: string
    next: string
  }
}

export type OperationHistory = {
  originalOperations: Scheduled[]
  publications?: Receipt[]
  publicationCount?: number
}

export const states: Record<string, string> = {
  dispatching: '执行中',
  unknown: '结果未知 · 写入暂停',
  record_pending: '待补记 · 写入暂停',
  draft: '已存草稿',
  accepted: '已受理 · 待确认',
  published: '已发表',
}
export const modes = { simulation: '离线模拟', authentication: '认证操作', manual: '人工记录' }

export function needsCheck(item: Scheduled | Receipt) {
  return 'state' in item ? !['draft', 'published'].includes(item.state)
    : ['unknown', 'queued', 'waiting'].includes(item.status)
}

export function pendingCount(history: OperationHistory) {
  return history.originalOperations.filter(needsCheck).length + (history.publications?.filter(needsCheck).length ?? 0)
}

export function matchingHistory(row: OperationHistory & { active: boolean; binding: { bindingGeneration: number } | null },
  terms: string[], onlyPending: boolean, returning?: string) {
  const { binding, active, publicationCount } = row
  const publications = active && binding ? row.publications?.filter(item =>
    item.bindingGeneration === binding.bindingGeneration) ?? [] : []
  const originalOperations = active && binding ? row.originalOperations.map(item =>
    item.bindingGeneration === binding.bindingGeneration ? item : { ...item, title: null }) : []
  const pending = pendingCount({ originalOperations, publications })
  const matches = (item: Scheduled | Receipt) => {
    if (returning) return 'status' in item && item.operationId === returning
    if (onlyPending && !needsCheck(item)) return false
    return terms.every(term => [item.operationId, item.title, 'scheduleId' in item ? item.scheduleId : item.draftNumber]
      .some(value => value?.toLowerCase().includes(term)))
  }
  const history = { publications: publications.filter(matches), originalOperations: originalOperations.filter(matches), publicationCount }
  if ((returning || terms.length || onlyPending) && !history.publications.length && !history.originalOperations.length) return null
  return { history, pending }
}
