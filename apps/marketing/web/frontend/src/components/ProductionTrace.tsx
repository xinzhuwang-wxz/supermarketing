import { useState } from 'react'
import { localMoment } from '../lib/localMoment'
import { request } from '../lib/api'

type Trace = {
  name: string
  runId: string
  roundId: string
  manuscriptId: string
  actionId: string
  deliveries: { messageId: string; scheduledAt: string; deliveredAt: string }[]
}

export default function ProductionTrace({ schedule, account }: { schedule: string; account: string }) {
  const [trace, show] = useState<Trace>()
  const [busy, setBusy] = useState(false)
  const [error, report] = useState('')
  async function lookup() {
    setBusy(true)
    report('')
    show(undefined)
    try {
      show(await request<Trace>('/api/skills-flow/production/' + schedule + '/trace?accountId=' + encodeURIComponent(account)))
    } catch (e) {
      report(e instanceof Error ? e.message : '暂时无法核对生产记录')
    } finally {
      setBusy(false)
    }
  }
  return <div style={{ overflowWrap: 'anywhere' }}>
    <button className="sm-btn" disabled={busy} onClick={() => void lookup()}>{busy ? '正在核对…' : '核对定时生产原稿'}</button>
    {error && <p role="status">{error}</p>}
    {trace && <>
      <p>{trace.name} · 定时制作</p>
      {trace.deliveries.map((d,i) => <p key={d.messageId}>
        第 {i+1} 次投递 · 计划 {localMoment(d.scheduledAt)} · {d.deliveredAt?'收到于 '+localMoment(d.deliveredAt):'尚未确认送达'}
      </p>)}
      <p>制作已完成</p>
      <p>已入稿库 · <a href={'#/manuscripts/' + trace.manuscriptId}>核对原稿</a></p>
      <details><summary>操作编号</summary>
        <p>计划 {trace.roundId} · 制作 {trace.runId} · 入库 {trace.actionId}</p>
        {trace.deliveries.map(d=><p key={d.messageId}>投递 {d.messageId}</p>)}
      </details>
    </>}
  </div>
}
