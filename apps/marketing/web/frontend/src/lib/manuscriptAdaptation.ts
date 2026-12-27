import { ApiError, request } from './api'
import { pendingCommandKey } from './pendingCommand'
import type { TextMedia } from './manuscripts'
import type { GenerationResult } from './generationContract'

export type RewriteCandidate = TextMedia & GenerationResult & { tags: string; generationOperationId?: string }
export type AdaptedCopy = RewriteCandidate & { operationId: string; recovered: boolean }

/** Keep recovery tokens for interrupted model calls without storing manuscript text. */
export async function adaptPreview(fields: object, signal?: AbortSignal) {
  const key = await pendingCommandKey('sm:adapt', [location.pathname, fields])
  const claim = () => {
    const pending = localStorage.getItem(key)
    const operationId = pending?.replace(/^retry:/, '') || crypto.randomUUID()
    localStorage.setItem(key, operationId)
    return { operationId, lookupOnly: !!pending && !pending.startsWith('retry:') }
  }
  if (!navigator.locks) throw Error('当前浏览器无法协调多窗口改写，请用本机 Chrome 打开工作室')
  const { operationId, lookupOnly } = await navigator.locks.request(key, { signal }, claim)
  const settle = (retry: boolean) => navigator.locks.request(key, () => {
    if (localStorage.getItem(key) !== operationId) return
    if (retry) localStorage.setItem(key, 'retry:' + operationId)
    else localStorage.removeItem(key)
  })
  try {
    const result = await request<AdaptedCopy>('/api/manuscript-adapt', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, signal,
      body: JSON.stringify({ ...fields, operationId, lookupOnly }),
    })
    if (result.operationId !== operationId || (result.generationOperationId && result.generationOperationId !== operationId) || !result.body) throw Error('改写回执不完整，请按原条件查回')
    await settle(false)
    return result
  } catch (error) {
    if (error instanceof ApiError) {
      if (error.status === 404 && lookupOnly) await settle(true)
      if (error.status === 422) await settle(false)
      if (error.status >= 500) {
        throw Error('改写响应未确认，请保留原条件再次点击生成以查回原编号。' + error.message, { cause: error })
      }
      throw error
    }
    throw Error('改写结果尚未确认。请用原条件再次点击生成以查回原请求，原文已保留。', { cause: error })
  }
}
