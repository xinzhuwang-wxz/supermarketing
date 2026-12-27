import { useState } from 'react'
import { request } from '../lib/api'

type Result = {
  subject: string
  submissions: number
  draftId: string | null
  deliveryId?: string
  metrics: Record<string, number | null>
  window: string[]
  commentId: string
  comment: string
  reply?: { receiptId: string; text: string }
}

export default function ChannelRehearsal({ schedule }: { schedule: string }) {
  const [work, setWork] = useState<Result>()
  const [text, setText] = useState('')
  const [approved, setApproved] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function read(send = false) {
    setBusy(true)
    setError('')
    try {
      const url = '/api/creative-calendar/' + schedule + '/rehearsal'
      if (send && work && approved) {
        const hash = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text))
        const approvedVersion = Array.from(new Uint8Array(hash), b => b.toString(16).padStart(2, '0')).join('')
        await request(url, { method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ commentId: work.commentId, text, approvedVersion }) })
      }
      setWork(await request<Result>(url))
    } catch (e) {
      setError(e instanceof Error ? e.message : '读取失败，请核查原操作')
      setWork(undefined)
    } finally {
      setApproved(false)
      setBusy(false)
    }
  }
  return <fieldset disabled={busy} style={{ minWidth: 0, overflowWrap: 'anywhere' }}>
    <legend>离线渠道演练</legend>
    <button className="sm-btn" onClick={() => void read()}>{busy ? '正在核对…' : '查回模拟回执和作品'}</button>
    {error && <p role="alert">{error}</p>}
    {work && <>
      <p>模拟身份 {work.subject} · 原操作提交 {work.submissions} 次
        {work.draftId && ' · 草稿 ' + work.draftId}</p>
      {work.deliveryId ? <>
        <p>演练交付 {work.deliveryId} · 以下反馈来自另行回填的作品链接，不计入经营结果。</p>
        <p>{work.window.join(' 至 ')} · {Object.entries(work.metrics).map(([name, value]) =>
          name + ' ' + (value ?? '缺失')).join(' · ')}</p>
        <p>模拟评论 {work.commentId} · {work.comment}</p>
        {work.reply ? <p role="status">已查回模拟回复 {work.reply.receiptId} · {work.reply.text}</p> : <>
          <label>模拟回复 <textarea className="sm-field" maxLength={500} value={text}
            onChange={e => { setText(e.target.value); setApproved(false) }}/></label>
          <label style={{ display: "inline-flex", gap: 6, alignItems: "center", marginRight: 12 }}><input type="checkbox" checked={approved} disabled={!text.trim()}
            onChange={e => setApproved(e.target.checked)}/>仅批准本条演练回复</label>
          <button className="sm-btn" disabled={!approved} onClick={() => void read(true)}>提交模拟回复</button>
        </>}
      </> : <p>请先为原版本完成演练交接，并回填演练作品链接。</p>}
    </>}
  </fieldset>
}
