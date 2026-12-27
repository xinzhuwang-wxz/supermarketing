import { useEffect, useEffectEvent, useLayoutEffect, useRef, useState } from 'react'
import { ApiError, onAccountBindingChange, onAccountDirectoryChange, onAccountSelectionChange } from '../lib/api'
import { detailTarget, pageKey, readWindow, updateAttention, type Feed, type WatchAction, type WatchOptions } from '../lib/attention'
import { blankInbox, inboxOwner, taskKey, type InboxView } from '../lib/operationsInbox'
import { forgetInbox, resumeInbox, type Reading } from './inboxResume'

type Visit = { detail: boolean; view: Reading; issue?: string }
type Owner = Awaited<ReturnType<typeof inboxOwner>>
type Watch = (subject: string, action: WatchAction, options?: WatchOptions) => Promise<void>
export type WatchControl = { watch: Watch; pending: boolean; notice: string; issue: string }

const offline = Symbol('offline')

function interrupted(error: unknown) {
  return error === offline || error instanceof TypeError || error instanceof SyntaxError ||
    error instanceof ApiError && (error.status === 408 || error.status >= 500)
}

function denied(error: unknown) {
  return error instanceof ApiError && [401, 403].includes(error.status)
}

function errorText(error: unknown) {
  if (!error) return ''
  if (error === offline) return '当前离线，联网后将自动核对任务'
  if (interrupted(error)) return '工作台连接中断，恢复后将自动核对任务'
  if (denied(error)) return '当前授权已失效，请重新选择账号并核对权限'
  if (error instanceof ApiError) {
    if ([409,412].includes(error.status)) return '任务或账号已有变化，请重新核对'
    return '暂时无法读取任务，请重新核对'
  }
  return error instanceof Error ? error.message : '未能读取任务，请重试'
}

export function useAttentionFeed(embedded: boolean, initial: (next: Visit) => void,
  clear: () => void, read: React.RefObject<Reading>, view: InboxView) {
  const [owner, setOwner] = useState<Owner>()
  const [data, setData] = useState<Feed>()
  const [failure, showError] = useState<unknown>()
  const error = errorText(failure)
  const [loading, setLoading] = useState(true)
  const [revision, reload] = useState(0)
  const [requestVersion, sync] = useState(0)
  const synced = useRef(0)

  const [loadedKey, loaded] = useState('')
  const [pending, setPending] = useState(false)
  const [notice, say] = useState('')
  const [issue, warn] = useState('')
  const [checkedAt, setCheckedAt] = useState(0)
  const latest = useRef<Feed | undefined>(undefined)
  const scope = useRef(0)
  const ownerRequest = useRef<AbortController | undefined>(undefined)
  const pageRequest = useRef<AbortController | undefined>(undefined)
  const busy = useRef(false)
  const retries = useRef(new Map<string,string>())
  const currentKey = pageKey(view)
  const switchingAccount = useRef(false)
  const recovering = interrupted(failure)

  const discard = () => {
    scope.current++
    pageRequest.current?.abort()
    ownerRequest.current?.abort()
    pageRequest.current = ownerRequest.current = undefined
    latest.current = undefined
    setOwner(undefined)
    setData(undefined)
    loaded('')
    setCheckedAt(0)
    say('')
    warn('')
    retries.current.clear()
    busy.current = false
    setPending(false)
    synced.current = requestVersion
    clear()
  }
  const clearScope = useEffectEvent(discard)

  const visit = useEffectEvent((result: Feed, switching: boolean) => {
    const detailPath = embedded ? '#/dashboard/detail' : '#/tasks/detail'
    if (!embedded && !switching && location.hash === '#/tasks/updates') {
      return { view:{ ...blankInbox,queue:'followed' as const,updatesOnly:true },detail:false, redirect:'#/tasks' }
    }
    const direct = !embedded && detailTarget(location.hash, result)
    if (direct !== undefined && direct !== false && !switching) {
      if (!direct) {
        warn('链接属于另一账号或绑定版本，请切回原账号再打开')
        return { view:{ ...blankInbox },detail:false,redirect:'#/tasks' }
      }
      return { view:{ ...blankInbox,selected:direct },detail:true,redirect:detailPath }
    }
    const saved = resumeInbox(result, embedded)
    const detail = !saved.entry && (switching || location.hash === detailPath) ? saved.detail : location.hash === detailPath
    if (detail !== (location.hash === detailPath) || switching && location.hash.startsWith(detailPath + '?')) {
      history.replaceState(history.state, '', detail ? detailPath : embedded ? '#/dashboard' : '#/tasks')
    }
    return { view:saved.view,detail }
  })
  const init = useEffectEvent(initial)

  const boot = useEffectEvent((switching: boolean, verified?: Owner) => {
    switchingAccount.current = switching
    clearScope()
    if (!navigator.onLine) {
      showError(offline)
      setLoading(false)
      return
    }
    const controller = new AbortController()
    ownerRequest.current = controller
    const { signal } = controller
    setLoading(true)
    showError(undefined)
    let checkedOwner = verified
    void (async () => {
      const active = verified ?? await inboxOwner(signal)
      checkedOwner = active
      if (signal.aborted) return
      const first = await readWindow(active,signal,undefined,undefined,embedded)
      if (signal.aborted) return
      const restored = visit(first,switching)
      const next = restored.view
      const atStart = !next.receiptHistory && !next.updatesOnly && !next.selected && !next.query && !next.status && !next.platform &&
        !next.kind &&
        !next.cursor && !next.branch && next.queue === first.queue
      const result = atStart ? first : await readWindow(active,signal,next,undefined,embedded)
      if (signal.aborted) return
      next.cursor = result.cursor
      next.branch = result.branch
      if (restored.redirect) history.replaceState({ ...history.state, inbox:undefined }, '', restored.redirect)
      switchingAccount.current = false
      init(restored)
      latest.current = result
      loaded(pageKey(next))
      setData(result)
      setOwner(active)
      setCheckedAt(result.asOf)
      setLoading(false)
    })().catch((e) => {
      if (!signal.aborted && denied(e)) forgetInbox(checkedOwner)
      if (!signal.aborted) { showError(e); setLoading(false) }
    }).finally(() => {
      if (ownerRequest.current === controller) ownerRequest.current = undefined
    })
  })

  useLayoutEffect(() => {
    const cancelOutstanding = () => {
      scope.current++
      pageRequest.current?.abort()
      ownerRequest.current?.abort()
    }
    boot(switchingAccount.current)
    const offSelect = onAccountSelectionChange(() => boot(true))
    const offBinding = onAccountBindingChange(() => boot(true))
    const offDirectory = onAccountDirectoryChange(() => boot(false))
    const followLink = () => {
      if (!embedded && (location.hash.startsWith('#/tasks/detail?') || location.hash === '#/tasks/updates')) boot(false)
    }
    window.addEventListener('hashchange',followLink)
    const disconnect = () => {
      if (!latest.current && !ownerRequest.current) return
      ownerRequest.current?.abort()
      pageRequest.current?.abort()
      ownerRequest.current = pageRequest.current = undefined
      setLoading(false)
      showError(offline)
    }
    window.addEventListener('offline', disconnect)
    return () => {
      window.removeEventListener('offline', disconnect)
      cancelOutstanding()
      offSelect(); offBinding(); offDirectory()
      window.removeEventListener('hashchange',followLink)
    }
  },[embedded, revision])

  const refreshView = useEffectEvent((result: Feed) => {
    const current = read.current
    const selected = current.selected
    const changePage = (result.cursor || '') !== (current.cursor || '') || (result.branch || '') !== (current.branch || '')
    if (changePage || !!selected && result.items.some(item => taskKey(item) === selected)) {
      init({ detail:location.hash.endsWith('/detail'),view:{ ...current,
        cursor:result.cursor,branch:result.branch,top:changePage ? 0 : current.top } })
    }
  })

  const load = useEffectEvent(async (target: InboxView, quiet: boolean) => {
    if (!owner) return
    pageRequest.current?.abort()
    const controller = new AbortController()
    pageRequest.current = controller
    const { signal } = controller
    const previous = quiet && !error && pageKey(target) === loadedKey ? latest.current : undefined
    const originalSelection = target.selected
    if (!quiet || error) setLoading(true)
    try {
      // A reconnect must validate the active binding before sending any saved cursor.
      let active = owner
      if (error) {
        active = await inboxOwner(signal)
        if (signal.aborted) return
        if (active.accountId !== owner.accountId || active.bindingGeneration !== owner.bindingGeneration) {
          boot(true,active)
          return
        }
      }
      const result = await readWindow(active,signal,target,previous,embedded)
      if (signal.aborted || pageKey(target) !== currentKey) return
      if (quiet && originalSelection !== read.current.selected) return
      showError(undefined)
      setCheckedAt(previous === result ? Math.floor(Date.now()/1000) : result.asOf)
      if (previous !== result) {
        latest.current = result
        if (result.reset) say('任务有更新，已重新定位当前列表')
        setData(result)
        loaded(pageKey({ ...target, cursor:result.cursor, branch:result.branch }))
        refreshView(result)
      }
    } catch (e) {
      if (signal.aborted) return
      // readWindow also rejects a successful response with the wrong scope.
      if (denied(e)) forgetInbox(owner)
      if (!interrupted(e)) { clearScope(); setLoading(false) }
      showError(e)
    } finally {
      if (pageRequest.current === controller) pageRequest.current = undefined
      if (!signal.aborted) setLoading(false)
    }
  })

  useEffect(() => {
    if (!owner && !recovering) return
    let alive = true
    let timer = 0
    const schedule = (delay = 15000) => {
      window.clearTimeout(timer)
      if (alive && !document.hidden && navigator.onLine) timer = window.setTimeout(poll, delay)
    }
    const poll = async () => {
      if (!alive || document.hidden || !navigator.onLine) return
      if ((busy.current && !recovering) || pageRequest.current || ownerRequest.current) return
      if (!owner) {
        reload(n => n+1)
        return
      }
      const requested = synced.current !== requestVersion
      synced.current = requestVersion
      await load(read.current, !requested && currentKey === loadedKey)
      if (alive) schedule()
    }
    const changed = () => schedule(0)
    const requested = synced.current !== requestVersion
    if (owner && (requested || !recovering && currentKey !== loadedKey)) {
      schedule(requested ? 0 : 140)
    } else schedule()
    window.addEventListener('online',changed)
    window.addEventListener('offline',changed)
    document.addEventListener('visibilitychange',changed)
    return () => {
      alive = false
      window.clearTimeout(timer)
      pageRequest.current?.abort()
      pageRequest.current = undefined
      window.removeEventListener('online',changed)
      window.removeEventListener('offline',changed)
      document.removeEventListener('visibilitychange',changed)
    }
  },[owner,currentKey,loadedKey,read,requestVersion,recovering,revision])

  const blocked = pending || !!error || loading || currentKey !== loadedKey
  const watch: Watch = async (subject, action, options={}) => {
    if (!data || !owner || busy.current || !navigator.onLine || blocked) return
    pageRequest.current?.abort()
    pageRequest.current = undefined
    const ticket = scope.current
    busy.current = true
    setPending(true)
    say('')
    warn('')
    const current = data.follows.find(row => row.id === subject)
    const key = JSON.stringify([subject,action,options,current?.revision,action === 'read' ? current?.marker : ''])
    const requestId = retries.current.get(key) || crypto.randomUUID()
    retries.current.set(key, requestId)
    try {
      const receipt = await updateAttention(data,subject,action,options,requestId)
      if (ticket !== scope.current) return
      if (receipt.accountId !== owner.accountId || receipt.bindingGeneration !== owner.bindingGeneration) {
        discard()
        showError(Error('回执账号或绑定与当前任务不一致，请刷新核对'))
        return
      }
      if (receipt.requestId !== requestId) throw Error('回执编号不一致')
      retries.current.delete(key)
      say(({ follow:'已加入关注', remove:'已取消关注', snooze:'已暂缓提醒，工作继续执行',
        resume:'已恢复提醒',read:'已标为已读',cadence:'已更新摘要频率' })[action])
    } catch (e) {
      if (ticket !== scope.current) return
      if (denied(e)) {
        forgetInbox(owner)
        discard()
        showError(e)
      } else if (e instanceof ApiError && !interrupted(e)) {
        retries.current.delete(key)
        warn(errorText(e))
      } else {
        warn('关注操作结果待核对，请查看最新关注设置。未自动重发。')
        if (interrupted(e)) showError(navigator.onLine ? e : offline)
      }
    } finally {
      if (ticket === scope.current) {
        busy.current = false
        setPending(false)
        sync(value=>value+1)
      }
    }
  }
  useEffect(() => {
    if (!data) return
    const { accountId, bindingGeneration, due } = data
    window.dispatchEvent(new CustomEvent('sm:attention-summary', { detail:{ accountId,bindingGeneration,due } }))
  }, [data])

  return { data, error, loading: loading || !!owner && !error && currentKey !== loadedKey,
    checkedAt, loadedKey, watchControl:{ watch, pending:blocked, notice, issue },
    refresh: () => owner ? sync(n => n+1) : reload(n => n+1) }
}
