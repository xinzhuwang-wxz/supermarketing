import { useEffect, useState } from 'react'
import { sameAccount } from '../lib/workspaceHome'
import { fetchSchedule, type ScheduleItem } from '../lib/api'

/** Read the calendar rather than running a second scheduler or publishing on a timer. */
export default function ManuscriptReminders({ open, accountId }: { accountId: string; open: (row: ScheduleItem) => void }) {
  const [due, setDue] = useState<ScheduleItem[]>([])
  const [hidden, setHidden] = useState<string[]>([])
  useEffect(() => {
    let alive = true
    let pending = false
    async function refresh() {
      if (pending || document.hidden) return
      pending = true
      try {
        const rows = await fetchSchedule()
        const now = new Date().toLocaleString('sv-SE', { timeZone: 'Asia/Shanghai' }).slice(0, 16)
        if (alive) setDue(rows.filter(row => sameAccount(row, accountId) && row.manuscriptId && row.manuscriptVariantId && !row.sourceBlock
          && row.status === 'scheduled' && row.time && row.date + ' ' + row.time <= now)
          .sort((a,b) => (a.date + a.time).localeCompare(b.date + b.time)))
      } catch {
        if (alive) setDue([])
      } finally { pending = false }
    }
    void refresh()
    const timer = window.setInterval(refresh, 60000)
    window.addEventListener('focus', refresh)
    window.addEventListener('manuscripts-changed', refresh)
    window.addEventListener('manuscript-calendar-updated', refresh)
    document.addEventListener('visibilitychange', refresh)
    return () => {
      alive = false
      window.clearInterval(timer)
      window.removeEventListener('focus', refresh)
      window.removeEventListener('manuscripts-changed', refresh)
      window.removeEventListener('manuscript-calendar-updated', refresh)
      document.removeEventListener('visibilitychange', refresh)
    }
  }, [accountId])
  const entries = due.filter(r => !hidden.includes(r.id + r.date + r.time))
  const first = entries[0]
  if (!first) return null
  const dismiss = () => setHidden(old => [...old, first.id + first.date + first.time])
  return <div className="publishing-mode-bar" role="status">
    <strong>待人工发布 · {entries.length}</strong>
    <span style={{ flex: '1 1 160px', overflow: 'hidden', whiteSpace: 'nowrap', textOverflow: 'ellipsis' }}>
      {first.date} {first.time} · {first.platform} · {first.title}
    </span>
    <button className="btn btn-sm" onClick={() => { open(first); dismiss() }}>核对稿件</button>
    <button className="btn btn-sm" onClick={dismiss}>本次忽略</button>
  </div>
}
