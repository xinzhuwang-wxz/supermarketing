import { useEffectEvent, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { mediaUrl, savePublishReviewReport, streamChat } from './api'
import { pendingCommandKey } from './pendingCommand'
import { adaptationResult, readTicket, reserveAdaptation } from './usePublishAdaptation'
import { IncompleteReview, reviewResults } from './reviewResults'

type Part = 'general' | 'persona'
type Review = { scope: string; draft: string; persona: string; automatic: boolean; signal: AbortSignal }

async function address(review: Review, part: Part) {
  const input = await pendingCommandKey('draft', [
    location.pathname, review.automatic, review.scope, review.persona, review.draft, part,
  ])
  return { key: 'sm:publish-review:' + input, input }
}

// A reader can only recover the original turn. Only an explicit check supplies
// a prompt, and only the window which durably reserved it can send that prompt.
export async function reviewPart(review: Review, part: Part, prompt?: string) {
  const { scope, signal } = review
  const { key, input } = await address(review, part)
  signal.throwIfAborted()
  let created, ticket
  try {
    created = prompt && await reserveAdaptation(key, input, undefined, () => !signal.aborted, scope)
    ticket = created || readTicket(key, scope)
  } catch { throw Error('无法确认原检查记录，请核对浏览器存储和权限。') }
  signal.throwIfAborted()
  if (!ticket || ticket.input !== input) throw Error('未能核对原检查记录，请保留本页并检查浏览器存储。')
  if (created && prompt) {
    await new Promise<void>(resolve => {
      const finish = () => {
        signal.removeEventListener('abort', detach)
        resolve()
      }
      const detach = () => { stream.abort(); finish() }
      const stream = streamChat(prompt, part === 'persona' ? review.persona : undefined,
        ticket.sessionId, () => {}, finish, finish, undefined, undefined, detach, ticket.turnId, false, finish)
      signal.addEventListener('abort', detach, { once: true })
    })
  }
  signal.throwIfAborted()
  const result = await adaptationResult(ticket)
  signal.throwIfAborted()
  if (!result.text) {
    const state = result.phase === 'running' ? '仍在进行' : '未取得完整结果'
    throw Error(`原检查${state}，请查回原轮次 ${ticket.turnId}。未重复调用模型。`)
  }
  return { response: result.text }
}

// The archive endpoint creates a new file on every POST. Keep just the path
// and a write-ahead marker, never a cached report that could bypass a scope check.
async function archiveOnce(review: Review, report: string) {
  const key = (await address(review, 'general')).key + ':archive'
  const unknown = report + '\n\n报告保存状态待核实，请在内容库查找文字内审报告。'
  return navigator.locks.request(key, async () => {
    review.signal.throwIfAborted()
    let path = localStorage.getItem(key)
    if (path === null) {
      localStorage.setItem(key, 'pending')
      if (localStorage.getItem(key) !== 'pending') return unknown
      try {
        path = (await savePublishReviewReport(report)).path
        localStorage.setItem(key, path)
      } catch { return unknown }
    }
    return /^文字内审-[a-f0-9]{12}\/文字内审报告\.md$/.test(path)
      ? report + '\n\n[打开已保存的文字内审报告](' + mediaUrl(path) + ')' : unknown
  })
}

export async function recover(review: Review) {
  const { key } = await address(review, 'general')
  const second = review.persona && await address(review, 'persona')
  review.signal.throwIfAborted()
  if (!readTicket(key, review.scope) && !(second && readTicket(second.key, review.scope))) return ''
  const report = await reviewResults(reviewPart(review, 'general'),
    second ? reviewPart(review, 'persona') : null, review.automatic)
  return archiveOnce(review, report)
}

export function usePublishReview(mode: 'manual' | 'automatic', draft: string, scope: string | undefined, persona: string) {
  // A return to the same draft still needs a fresh permission check. Associate
  // displayed text with this visit, never just the serialized draft string.
  const visit = useMemo(() => scope ? { draft, scope, persona, automatic: mode === 'automatic' } : undefined,
    [draft, mode, persona, scope])
  const active = useRef<(Review & { visit: typeof visit }) | undefined>(undefined)
  const [result, setResult] = useState<{ visit: typeof visit; text: string }>()
  const lookupVersion = useRef(0)

  function display(text: string) {
    if (!text && !result) return
    setResult(previous => {
      if (!text) return undefined
      return previous?.visit === visit && previous?.text === text ? previous : { visit, text }
    })
  }
  async function lookup(current: Review) {
    const version = ++lookupVersion.current
    const text = await recover(current).catch(error => error instanceof IncompleteReview
      ? error.message : '无法读取原检查记录，请核对浏览器存储。')
    if (!current.signal.aborted && lookupVersion.current === version) display(text)
  }
  const restore = useEffectEvent(lookup)
  useLayoutEffect(() => {
    if (!visit) return
    const controller = new AbortController()
    const current = { ...visit, visit, signal: controller.signal }
    active.current = current
    void restore(current)
    return () => {
      active.current = undefined
      controller.abort()
    }
  }, [visit])

  function context() {
    const current = active.current
    if (!current || current.visit !== visit) throw Error('稿件或账号已变化，请核对当前版本。')
    return current
  }
  return {
    available: !!visit,
    checkResult: result && result.visit === visit ? result.text : '',
    lookupReview: () => lookup(context()),
    setCheckResult: (text: string) => {
      if (visit && active.current?.visit === visit) {
        lookupVersion.current++
        display(text)
      }
    },
    runAgent: (prompt: string) => reviewPart(context(), 'general', prompt),
    executeSkill: (skill: 'persona-check', prompt: string) =>
      reviewPart(context(), 'persona', `请执行 /${skill}，内容如下：\n\n${prompt}`),
    archiveReviewReport: (report: string) => archiveOnce(context(), report),
  }
}
