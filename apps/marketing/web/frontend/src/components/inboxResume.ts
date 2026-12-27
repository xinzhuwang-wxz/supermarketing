import { restoreInbox, type InboxView, type loadInbox } from '../lib/operationsInbox'

type Data = Awaited<ReturnType<typeof loadInbox>>
type Scope = Pick<Data, 'accountId' | 'bindingGeneration'>
export type Reading = InboxView & { detailTop?: number; detailRevision?: string; receipts?: boolean }
type Saved = Reading & Scope & { embedded: boolean; detail: boolean; stamp: string }

function key(data: Scope, embedded: boolean) {
  return 'sm.inbox.v1:' + JSON.stringify([location.pathname.replace(/index\.html$/, ''), embedded, data.accountId, data.bindingGeneration])
}

function scoped(value: Saved | undefined, data: Scope, embedded: boolean) {
  return value?.accountId === data.accountId && value.bindingGeneration === data.bindingGeneration &&
    value.embedded === embedded ? value : undefined
}

export function resumeInbox(data: Data, embedded: boolean) {
  // Earlier builds stored the view only on this history entry, without an embedded flag.
  const previous = history.state?.inbox
  const entry = scoped(previous && { embedded, ...previous }, data, embedded)
  let recent: Saved | undefined
  try {
    recent = scoped(JSON.parse(sessionStorage.getItem(key(data, embedded)) || 'null'), data, embedded)
  } catch { /* History still works without session storage. */ }
  // Browser Back owns the exact entry. Scrolling updates only its tab-local copy.
  const saved = entry && (!entry.stamp || entry.stamp !== recent?.stamp) ? entry : recent ?? entry
  const view: Reading = restoreInbox(saved ?? null, data, embedded)
  if (!entry) view.fromList = false
  if (saved && view.selected) {
    view.detailTop = Number.isFinite(saved.detailTop) ? Math.max(0, saved.detailTop!) : 0
    view.detailRevision = typeof saved.detailRevision === 'string' ? saved.detailRevision : ''
    view.receipts = saved.receipts === true
  }
  return { view, detail: !!saved?.detail && !!view.selected, entry: !!entry }
}

export function rememberInbox(data: Scope, embedded: boolean, view: Reading, detail: boolean, scrolling = false) {
  // Whitelist navigation fields. Neither the task nor the preview belongs in browser storage.
  const { query, kind, status, platform, filters, queue, limit, selected, top, fromList, detailTop, detailRevision, receipts } = view
  const stamp = scrolling ? history.state?.inbox?.stamp : String(performance.timeOrigin + performance.now())
  const saved: Saved = { accountId: data.accountId, bindingGeneration: data.bindingGeneration, embedded,
    query, kind, status, platform, filters, queue, limit, selected, top, fromList, detailTop, detailRevision, receipts, detail, stamp,
    branch: view.branch, cursor: view.cursor, updatesOnly: view.updatesOnly, receiptHistory: view.receiptHistory }
  try { sessionStorage.setItem(key(data, embedded), JSON.stringify(saved)) } catch { /* Private browsing or quota. */ }
  if (!scrolling) history.replaceState({ ...history.state, inbox: saved }, '')
}
