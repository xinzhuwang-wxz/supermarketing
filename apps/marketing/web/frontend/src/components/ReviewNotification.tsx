import { shanghaiTime } from '../lib/receiptTime'
import { useState } from 'react'
import { request } from '../lib/api'

export type NoticeEvent = { id: string; at: string; status: string }
const states: Record<string, string> = {
  sending: '开始投递', interrupted: '连接中断', failed: '未收到确认', accepted: '渠道已受理', unconfirmed: '原批次待核查',
}

export function NoticeHistory({ events }: { events: NoticeEvent[] }) {
  return <ol style={{ overflowWrap: 'anywhere' }}>{events.map((event, i) => <li key={i}>
    {shanghaiTime(event.at) || event.at} · {states[event.status] || '待核对'}
  </li>)}</ol>
}

export default function ReviewNotification({ id }: { id: string }) {
  const [result, setResult] = useState<{ status: string; events: NoticeEvent[] }>()
  const [error, report] = useState('')
  const [busy, setBusy] = useState(false)
  async function lookup() {
    report('')
    setResult(undefined)
    setBusy(true)
    try {
      setResult(await request<{ status: string; events: NoticeEvent[] }>('/api/skills-flow/notifications/' + encodeURIComponent(id)))
    } catch (e) {
      report(e instanceof Error ? e.message : '提醒记录暂时不可读')
    } finally {
      setBusy(false)
    }
  }
  return <div>
    <button type="button" className="sm-btn" disabled={busy} onClick={() => void lookup()}>
      {busy ? '正在查回…' : '查回审稿提醒'}
    </button>
    {error && <p role="alert">{error}</p>}
    {result && <>
      <p role="status">当前提醒 · {states[result.status] ?? result.status}</p>
      {result.events.length > 0 && <NoticeHistory events={result.events}/>}
    </>}
  </div>
}
