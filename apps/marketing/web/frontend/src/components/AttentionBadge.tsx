import { useEffect, useState } from 'react'
import { request } from '../lib/api'

type Summary = { accountId: string; bindingGeneration: number | null; due: number }
type Props = { accountId: string; generation?: number; close: () => void }

/** The task pane publishes its own fresh result. Elsewhere, read counts only while visible. */
export default function AttentionBadge({ accountId, generation, close }: Props) {
  const [due,setDue] = useState(0)
  useEffect(() => {
    const query = new URLSearchParams({ accountId })
    if (generation != null) query.set('bindingGeneration', String(generation))
    const current = (data:Summary) => data.accountId === accountId && data.bindingGeneration === (generation ?? null)
    let timer = 0
    let pending:AbortController | undefined
    const cancel = () => {
      window.clearTimeout(timer)
      pending?.abort()
    }
    const refresh = async () => {
      cancel()
      if (document.hidden || !navigator.onLine) return
      pending = new AbortController()
      const { signal } = pending
      try {
        const data = await request<Summary & { following:boolean }>('/api/operations-inbox/attention/summary?' + query, { signal })
        if (signal.aborted || !current(data)) return
        setDue(data.due)
        if (data.following) timer = window.setTimeout(refresh, 60000)
      } catch {
        if (signal.aborted) return
        setDue(0)
        timer = window.setTimeout(refresh, 60000)
      }
    }
    const receive = (event:Event) => {
      const data = (event as CustomEvent<Summary>).detail
      if (!data || !current(data)) return
      cancel()
      setDue(data.due)
      timer = window.setTimeout(refresh, 60000)
    }
    timer = window.setTimeout(refresh, 1200)
    window.addEventListener('sm:attention-summary', receive)
    window.addEventListener('online', refresh)
    document.addEventListener('visibilitychange', refresh)
    return () => {
      cancel()
      window.removeEventListener('sm:attention-summary', receive)
      window.removeEventListener('online', refresh)
      document.removeEventListener('visibilitychange', refresh)
    }
  }, [accountId, generation])
  if (!due) return null
  const label = '查看关注更新，' + due + ' 项'
  return <a className="nav-inbox-count" aria-label={label} title={label} href="#/tasks/updates" onClick={close}>
    <span>{due>99 ? '99+' : due}</span>
  </a>
}
