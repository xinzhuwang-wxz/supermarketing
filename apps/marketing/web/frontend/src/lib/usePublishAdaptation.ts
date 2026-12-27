/** One unresolved rewrite per publishing editor and account scope. No token is a draft edit. */
import { useCallback, useLayoutEffect, useRef, useState } from 'react'
import { fetchLastTurn, stopChat, streamChat } from './api'
import { pendingCommandKey } from './pendingCommand'
import type { usePublishDraft } from './usePublishDraft'

type ReviewRef = { sessionId: string; turnId: string; source?: string }
type Ticket = ReviewRef & { input: string; stopped?: boolean; reviews?: ReviewRef[] }
type State = {
  ticket?: Ticket
  review?: boolean
  transferred?: boolean
  phase: 'ready' | 'checking' | 'running' | 'unknown' | 'done' | 'stopped' | 'blocked'
  notice: string
  text?: string
}
type Editor = ReturnType<typeof usePublishDraft>
const blocked: State = { phase: 'blocked', notice: '无法核对本地排版记录，请保留当前页面并检查浏览器权限。' }
const checking: State = { phase: 'checking', notice: '正在核对排版记录…' }
const stopped: State = { phase: 'stopped', notice: '原排版任务已确认停止。' }

function sessionFor(turnId: string, scope?: string) {
  return scope ? 'smc_' + scope + '_' + turnId.replaceAll('-', '') : 'publish-adapt-' + turnId
}

export function readTicket(key: string, scope?: string): Ticket | undefined {
  const raw = localStorage.getItem(key)
  if (raw === null) return
  const ticket = JSON.parse(raw)
  const valid = (item: ReviewRef) => item && typeof item.turnId==='string' &&
    /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(item.turnId) && item.sessionId===sessionFor(item.turnId, scope) &&
    (item.source===undefined || typeof item.source==='string' && /^source:[a-f0-9]{64}$/.test(item.source))
  if (!valid(ticket) || ticket.reviews!==undefined && (!Array.isArray(ticket.reviews) || !ticket.reviews.every(valid))) throw Error()
  if (typeof ticket.input !== 'string'
    || !/^draft:[a-f0-9]{64}$/.test(ticket.input) || (ticket.stopped !== undefined && ticket.stopped !== true)) throw Error()
  return ticket
}

function writeTicket(key: string, ticket: Ticket) {
  const raw = JSON.stringify(ticket)
  localStorage.setItem(key, raw)
  if (localStorage.getItem(key) !== raw) throw Error()
}

export async function reserveAdaptation(key: string, input: string, prior: string | undefined, current: () => boolean,
  scope?: string, source?: string, transfer = false) {
  return navigator.locks.request(key, () => {
    const ticket = readTicket(key, scope)
    if (ticket?.turnId !== prior || !current()) return
    const turnId = crypto.randomUUID()
    const reviews = [...(ticket?.reviews ?? [])]
    if (ticket && transfer) reviews.push({ sessionId: ticket.sessionId, turnId: ticket.turnId, source: ticket.source })
    if (source && reviews.some(row => row.source === source)) throw Error('原稿仍待核查')
    const next = { turnId, sessionId: sessionFor(turnId, scope), input, source, reviews }
    writeTicket(key, next)
    return next
  })
}

export async function adaptationResult(ticket: Ticket): Promise<State> {
  const unknown: State = { ticket, phase: 'unknown', notice: '原排版结果待核实，请查回原任务，避免重复生成。' }
  if (ticket.stopped) return { ...stopped, ticket }
  try {
    const result = await fetchLastTurn(ticket.sessionId, ticket.turnId)
    if (result.turn_id !== ticket.turnId) return unknown
    if (result.status === 'running') return { ticket, phase: 'running', notice: '正在排版，可离开后查回。' }
    if (result.status !== 'done') return unknown
    if (result.stop_reason === 'stop_unconfirmed' && result.turnEnded === true && result.processRangeConfirmed === false) {
      const previous = result.stopReview
      const transferred = previous?.turnId===ticket.turnId && previous.sessionId===ticket.sessionId &&
        previous.status==='needs_verification' && !!previous.requestId
      return { ticket, phase:'unknown', review:true, transferred, notice:transferred
        ? '已交接核查，仍可手动编辑。新稿需单独确认排版，原稿不会重发。'
        : '排版已结束，仍需确认是否停止。请交接核查，已保留你的修改。' }
    }
    if (result.stop_reason === 'stop_unconfirmed' || result.processRangeConfirmed === false || result.turnEnded === false) {
      return { ticket, phase: 'unknown', notice: '停止尚未确认，请继续查回原任务。' }
    }
    if (result.stop_reason === 'user_stopped' || result.stop_reason === 'stopped') return { ...stopped, ticket }
    if (['shutdown', 'timeout', 'cancelled'].includes(result.stop_reason || '')) return unknown
    if (!result.clean_end || !result.text?.trim()) return { ticket, phase: 'done', notice: '原轮次已结束，未取得完整排版。原稿已保留。' }
    return { ticket, phase: 'done', text: result.text, notice: '排版已完成，请核对候选稿。' }
  } catch { return unknown }
}

export function adaptationSections(text: string, targets: readonly { key: string; label: string }[]) {
  const parts = text.split(/^\s*={2,}\s*(.+?)\s*={2,}\s*$/m)
  const selected: Record<string, string> = {}
  for (let i = 1; i + 1 < parts.length; i += 2) {
    const platform = targets.find(row => row.label === parts[i].trim())
    if (platform && parts[i + 1].trim()) selected[platform.key] = parts[i + 1].trim()
  }
  return selected
}

export function usePublishAdaptation(mode: 'manual' | 'automated', persona: string, editor: Editor,
  platforms: readonly { key: string; label: string }[], accountKeys: Record<string, string> = {}, authorized = true, workspace?: string) {
  const { draft } = editor
  const identity = JSON.stringify(accountKeys)
  const hasAccounts = Object.keys(accountKeys).length > 0
  const input = hasAccounts ? { draft, accountKeys } : draft
  const scope = JSON.stringify([location.pathname, mode, persona, draft.manualDraftSource?.id,
    mode === 'manual' ? draft.manualAccounts : draft.douyinTarget])
  const [state, setState] = useState<State>(checking)
  const context = JSON.stringify([scope, identity, authorized, workspace])
  const [previous, setPrevious] = useState(context)
  if (context !== previous) {
    setPrevious(context)
    setState(checking)
  }
  const legacyAddress = useRef('')
  const ticketKey = useRef('')
  const controller = useRef<AbortController | null>(null)
  const epoch = useRef(0)
  const active = useRef(editor)
  useLayoutEffect(() => { active.current = editor })
  const lookup = useCallback(async (key: string) => {
    const id = ++epoch.current
    try {
      const ticket = readTicket(key, legacyAddress.current===key ? undefined : workspace)
      const result: State = ticket ? await adaptationResult(ticket) : { phase: 'ready', notice: '' }
      if (id === epoch.current) setState(result)
    } catch { if (id === epoch.current) setState(blocked) }
  }, [workspace])
  useLayoutEffect(() => {
    const stream = controller
    const version = epoch
    const id = ++version.current
    ticketKey.current = ''
    legacyAddress.current = ''
    if (!authorized) return
    void pendingCommandKey('sm:publish-adapt', scope).then(async legacy => {
      const key = workspace ? await pendingCommandKey('sm:publish-adapt', [scope, workspace]) : legacy
      if (workspace && localStorage.getItem(key) === null && localStorage.getItem(legacy) !== null &&
          (workspace==='local' || hasAccounts)) {
        // Legacy requests have no workspace in the browser key. Only read back using the original server scope.
        if (epoch.current !== id) return
        const ticket = readTicket(legacy)
        if (!ticket) throw Error()
        // A named legacy ticket can only return with the exact workspace that admitted it.
        const prior = await adaptationResult(ticket)
        if (id !== epoch.current) return
        if (!['done','stopped'].includes(prior.phase) || prior.text) {
          legacyAddress.current = legacy
          ticketKey.current = legacy
          setState(prior.review ? { ...prior, notice:prior.notice+' 无法核对旧稿，请继续手动编辑。' } : prior)
          return
        }
      }
      if (epoch.current !== id) return
      ticketKey.current = key
      return lookup(key)
    }).catch(() => { if (epoch.current === id) setState(blocked) })
    return () => {
      version.current++
      const previousStream = stream.current
      stream.current = null
      previousStream?.abort()
    }
  }, [scope, identity, hasAccounts, authorized, workspace, lookup])
  useLayoutEffect(() => {
    const changed = (event: StorageEvent) => {
      if (event.key === ticketKey.current) void lookup(ticketKey.current)
    }
    window.addEventListener('storage', changed)
    return () => window.removeEventListener('storage', changed)
  }, [lookup])

  const ready = ['ready', 'done', 'stopped'].includes(state.phase) || !!(state.transferred && state.ticket?.source)
  const key = () => ticketKey.current
  async function start(prompt: string) {
    if (!ready || !key()) return
    const id = ++epoch.current
    const current = () => epoch.current === id && active.current.draft === draft && editor.current()
    const address = key()
    try {
      setState(checking)
      const digest = await pendingCommandKey('draft', input)
      const source = await pendingCommandKey('source', [draft.title?.trim() ?? '', draft.body?.trim() ?? ''])
      if (!current()) {
        if (id===epoch.current) setState({ ...state, notice:'母版已变化，请重新核对。' })
        return
      }
      if (state.ticket?.reviews?.some(item=>item.source===source) || (state.transferred && state.ticket?.source===source)) {
        setState({ ...state,notice:'这份母版的原排版仍待核查。请继续手动编辑，或改用另一份新稿。' })
        return
      }
      if (state.transferred && !window.confirm('确认按当前新稿单独排版？将另计用量，原请求继续待核查。')) {
        setState(state)
        return
      }
      const migrate = legacyAddress.current===address
      const destination = migrate ? await pendingCommandKey('sm:publish-adapt', [scope, workspace]) : address
      const ticket = await reserveAdaptation(destination, digest, migrate ? undefined : state.ticket?.turnId, current,
        workspace, source, state.transferred)
      if (migrate && epoch.current===id && current()) {
        legacyAddress.current=''
        ticketKey.current=destination
      }
      if (epoch.current !== id) return
      if (!ticket) {
        if (!current()) {
          setState({ ...state, notice: '草稿已变化，请核对内容后再排版。' })
          return
        }
        await lookup(destination)
        return
      }
      setState({ phase: 'running', ticket, notice: '正在排版，手动修改会保留。' })
      const recover = () => { if (controller.current === stream && ticketKey.current === destination) void lookup(destination) }
      const stream = streamChat(prompt, persona, ticket.sessionId, () => {}, recover, recover,
        undefined, undefined, undefined, ticket.turnId, false, recover)
      controller.current = stream
    } catch { if (epoch.current === id) setState(blocked) }
  }
  async function stop() {
    const { ticket } = state
    if (!ticket || !key()) return
    const address = key()
    const id = ++epoch.current
    setState({ ...checking, ticket, notice: '正在请求停止排版…' })
    try {
      const result = await stopChat(ticket.sessionId, ticket.turnId)
      if (result.stopped && result.turnEnded !== false && result.processRangeConfirmed !== false) {
        await navigator.locks.request(address, () => {
          if (readTicket(address, legacyAddress.current===address ? undefined : workspace)?.turnId === ticket.turnId) writeTicket(address, { ...ticket, stopped: true })
        })
        if (id === epoch.current) {
          const stoppedStream = controller.current
          controller.current = null
          stoppedStream?.abort()
          setState({ ...stopped, ticket })
        }
        return
      }
      if (result.turnEnded && result.processRangeConfirmed === false && id===epoch.current) {
        await lookup(address)
        return
      }
    } catch { /* The stop response may have been lost. Keep the original ticket. */ }
    if (id === epoch.current) setState({ ticket, phase: 'unknown', notice: '停止尚未确认，请查回原排版任务。' })
  }
  async function apply() {
    const { ticket, text } = state
    if (!ticket || !text || !key()) return
    const id = epoch.current
    try {
      const digest = await pendingCommandKey('draft', input)
      if (epoch.current !== id) return
      const selected = adaptationSections(text, platforms.filter(p => draft.platforms.includes(p.key)))
      if (digest !== ticket.input || active.current.draft !== draft || !editor.current() || readTicket(key(), legacyAddress.current===key() ? undefined : workspace)?.turnId !== ticket.turnId) {
        setState({ ...state, notice: '原稿或账号已变化，已保留当前编辑。可从候选稿复制需要的段落。' })
      } else if (!Object.keys(selected).length) {
        setState({ ...state, notice: '未找到对应平台段落，可从候选稿复制正文。' })
      } else {
        const shared: Record<string, string> = {}
        const copies = { ...draft.accountCopies }
        let named = false
        for (const [platform, body] of Object.entries(selected)) {
          const id = accountKeys[platform]
          if (id) {
            copies[id] = { ...copies[id], body }
            named = true
          } else shared[platform] = body
        }
        if (named) editor.update('accountCopies')(copies)
        if (Object.keys(shared).length) editor.update('overrides')({ ...draft.overrides, ...shared })
        setState({ ...state, text: undefined, notice: '已采用候选稿，请逐个平台审核。' })
      }
    } catch { if (epoch.current === id) setState(blocked) }
  }
  return {
    ...state, ready, start, stop, apply,
    running: state.phase === 'running',
    lookup: () => { if (key()) return lookup(key()) },
  }
}
