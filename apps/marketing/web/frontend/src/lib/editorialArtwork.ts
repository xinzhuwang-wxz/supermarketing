/** Persist only IDs, scope and input digest for a potentially billable cover request. */
import { ApiError, request } from './api'
import { pendingCommandKey } from './pendingCommand'
import type { ManuscriptTools } from '../components/ManuscriptStudio'

type ArtScope = { subjectId: string; revision: string; accountId: string; bindingGeneration?: number; platform: string }
type Ticket = ArtScope & { operationId: string; digest: string; retry?: boolean }
type ArtFields = { title: string; body: string; visual: string; coverTitle: string; accent: string }
type ArtReceipt = { state: 'succeeded'; media: string[]; operationId: string; method: string; square?: string }

/** An updated text version must still find an unconfirmed operation on the same variant. */
export function artScope(draft: Pick<ManuscriptTools, 'sourceId' | 'variantId' | 'revision' | 'accountId' | 'bindingGeneration' | 'platform'>) {
  const { sourceId: subjectId, variantId, revision, accountId, platform } = draft
  const key = JSON.stringify(['sm:art', location.pathname, subjectId, variantId || 'new', accountId, platform])
  const scope: ArtScope = { subjectId, revision: variantId ? variantId + '-' + revision : 'original', accountId, platform }
  if (accountId && draft.bindingGeneration != null) scope.bindingGeneration = draft.bindingGeneration
  return { key, scope }
}

function ticket(key: string, scope: ArtScope): Ticket | undefined {
  const raw = localStorage.getItem(key)
  if (!raw) return
  const data = JSON.parse(raw)
  if (!data || data.accountId !== scope.accountId || data.subjectId !== scope.subjectId ||
    data.platform !== scope.platform || typeof data.revision !== 'string' || typeof data.operationId !== 'string') {
    throw Error('出图记录与当前稿件归属不匹配，请先核对本机操作记录')
  }
  return { ...scope, operationId: data.operationId, revision: data.revision, digest: data.digest, retry: data.retry === true }
}

export function artPending(key: string, scope: ArtScope) {
  try { return ticket(key, scope) }
  catch { return { operationId: '无法核对本机出图记录', retry: false } }
}

/** Concurrent attempts may look up the original result but must not create a second request. */
export async function artwork(key: string, scope: ArtScope, fields: ArtFields | undefined, signal: AbortSignal, retryId?: string, currentFields = fields) {
  const digest = currentFields ? await pendingCommandKey('cover', { scope, fields: currentFields }) : ''
  const claim = () => {
    const stored = ticket(key, scope)
    if (stored && !retryId) return { current: stored, lookupOnly: true }
    if (!fields) throw Error('没有待查出图请求，请核对当前稿件')
    if (retryId && (stored?.operationId !== retryId || !stored?.retry || stored.digest !== digest)) {
      throw Error('出图输入或请求状态已变化，请按原条件核对')
    }
    const current: Ticket = { ...scope, operationId: retryId || crypto.randomUUID(), digest }
    localStorage.setItem(key, JSON.stringify(current))
    return { current, lookupOnly: false }
  }
  if (!navigator.locks) throw Error('浏览器无法协调多窗口操作，请用本机 Chrome 打开工作室')
  const { current, lookupOnly } = await navigator.locks.request(key, { signal }, claim)
  const { operationId, revision } = current
  const update = (allowRetry: boolean) => navigator.locks.request(key, () => {
    if (ticket(key, scope)?.operationId !== operationId) return
    if (allowRetry) localStorage.setItem(key, JSON.stringify({ ...current, retry: true }))
    else localStorage.removeItem(key)
  })
  try {
    const result = await request<ArtReceipt>('/api/manuscripts/art', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, signal,
      body: JSON.stringify({ ...scope, operationId, revision, ...lookupOnly ? { lookupOnly } : fields }),
    })
    if (result.operationId !== operationId || result.state !== 'succeeded' || !result.media?.[0]) {
      throw Error('未收到完整出图回执')
    }
    await update(false)
    return { result, revision, lookupOnly, matches: current.digest === digest }
  } catch (error) {
    if (error instanceof ApiError && (error.artState === 'rejected' ||
      (!lookupOnly && (error.artState === 'not_submitted' || error.status === 422 && !error.artState)))) {
      await update(false)
      throw error
    }
    if (error instanceof ApiError && error.artState === 'not_submitted' && lookupOnly && error.status === 404) {
      await update(true)
      throw Error('尚未查到出图记录。核对原稿及构图要求后，可按原编号重试')
    }
    throw Error('出图结果待确认，已暂停再次生成。请查回原请求，或继续使用本地素材', { cause: error })
  }
}
