import { request } from './api'
import type { InboxView, Queue, inboxOwner, loadInbox } from './operationsInbox'

export type Follow = {
  id: string; kind: string; name: string; revision: number; pending: number; total: number
  cadence: 'immediate' | 'daily' | 'weekly'; mutedUntil: number; changed: boolean
  alert: boolean; marker: string; nextDigestAt?: number; changedCount: number; dueCount: number
}
export type Feed = Awaited<ReturnType<typeof loadInbox>> & {
  branch: string; queue: Queue; follows: Follow[]; total: number; counts: Record<Queue, number>
  offset: number; limit: number; next: string; previous: string; cursor: string; reset: boolean
  due: number; matchingUpdates: number; updatesOnly: boolean; resultCount: number
  olderReceipts?: {total:number; grouped:number; days:number; platforms:Record<string,number>} | null
  receiptPlatforms?:string[]
  receiptClues?: Record<string, { withWorkId: number; withoutWorkId: number }>
  asOf: number; outside: boolean; watermark: string; unchanged: false
}
type Owner = Awaited<ReturnType<typeof inboxOwner>>
type Unchanged = Pick<Feed, 'accountId' | 'bindingGeneration' | 'asOf' | 'watermark'> & {unchanged: true}
export type WatchAction = 'follow' | 'remove' | 'snooze' | 'resume' | 'cadence' | 'read'
export type WatchOptions = {seconds?: number; cadence?: Follow['cadence']}

export function pageKey(view: Pick<InboxView, 'query' | 'kind' | 'platform' | 'status' | 'queue' | 'cursor' | 'branch' | 'updatesOnly' | 'receiptHistory'>) {
  const {query, kind, platform, status, queue, cursor, branch} = view
  return JSON.stringify([query.trim(), kind, platform, status, queue, cursor || '', branch || '',
    queue === 'followed' && !!view.updatesOnly, !!view.receiptHistory])
}

export function detailTarget(hash: string, owner: Pick<Owner,'accountId'|'bindingGeneration'>) {
  if (!hash.startsWith('#/tasks/detail?')) return
  const params = new URLSearchParams(hash.split('?')[1])
  const key = params.get('item')
  if (!key || key.length > 640 || params.get('account') !== owner.accountId ||
      params.get('generation') !== String(owner.bindingGeneration ?? '')) return null
  return key
}

export async function readWindow(owner: Owner, signal: AbortSignal, view?: InboxView,
  last?: Feed, embedded = false): Promise<Feed> {
  const {accountId, bindingGeneration} = owner
  const params = new URLSearchParams({accountId, queue: view?.queue ?? (embedded ? 'auto' : 'all'),
    receipts: view?.receiptHistory ? 'history' : 'group'})
  if (bindingGeneration != null) params.set('bindingGeneration', String(bindingGeneration))
  if (view) {
    if (view.queue === 'followed' && view.updatesOnly) params.set('updatesOnly','true')
    const {query, kind, status, platform, cursor, branch, selected} = view
    for (const [name, value] of Object.entries({query:query.trim(), kind, status, platform, cursor, branch, anchor:selected})) {
      if (value) params.set(name,value)
    }
  }
  if (last) params.set('since',last.watermark)
  const data = await request<Feed | Unchanged>('/api/operations-inbox/window?' + params, {signal})
  if (accountId !== data.accountId || bindingGeneration !== data.bindingGeneration) {
    throw Error('任务归属已变化，请刷新工作台')
  }
  if (data.unchanged) {
    if (!last || data.watermark !== last.watermark) throw Error('读取范围已改变，请重新载入')
    return last
  }
  return {...data,selected:owner.selected}
}

export function updateAttention(data: Feed, subject: string, action: WatchAction, options: WatchOptions,
  requestId: string) {
  const current = data.follows.find(value => value.id === subject)
  return request<{accountId:string;bindingGeneration:number|null;requestId:string}>('/api/operations-inbox/attention',{
    method: 'POST', headers: {'Content-Type':'application/json'},
    body: JSON.stringify({accountId:data.accountId, bindingGeneration:data.bindingGeneration,
      subject, action, ...options, revision:current?.revision ?? 0, requestId,
      ...(action === 'read' ? {marker:current?.marker} : {})}),
  })
}
