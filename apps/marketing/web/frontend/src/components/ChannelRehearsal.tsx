import { useState } from 'react'
import { request } from '../lib/api'

type Result = {
  subject: string
  submissions: number
  draftId: string | null
  deliveryId?: string
  publicationPending?: boolean
  publication?: {
    operationId: string
    publishedAt: string
    changes: string
    originalSha256: string
    finalSha256: string
    finalBody: string
  }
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
      setError(e instanceof Error ? e.message : '读取失败，请稍后重查演练结果')
      setWork(undefined)
    } finally {
      setApproved(false)
      setBusy(false)
    }
  }
  return <fieldset disabled={busy} style={{ minWidth: 0, overflowWrap: 'anywhere' }}>
    <legend>离线渠道演练</legend>
    <button className="sm-btn" onClick={() => void read()}>{busy ? '正在核对…' : '查看演练结果与作品'}</button>
    {error && <p role="alert">{error}</p>}
    {work && <>
      <p>模拟身份 {work.subject} · 已模拟提交 {work.submissions} 次
        {work.draftId && ' · 模拟草稿已保存'}</p>
      {work.publicationPending ? <p role="status">已受理，公开待核对。暂未关联反馈。</p> : work.deliveryId ? <>
        {work.publication ? <>
          <p>模拟公开已核实 · {new Date(work.publication.publishedAt).toLocaleString('zh-CN')}</p>
          <p>平台改动 {work.publication.changes}</p>
          <details>
            <summary>核对模拟平台最终稿</summary>
            <p>{work.publication.originalSha256 === work.publication.finalSha256 ? '正文与交接稿相同' : '正文与交接稿有差异'}</p>
            <details><summary>演练编号</summary><code>{work.publication.operationId}</code></details>
            <p style={{ whiteSpace: 'pre-wrap' }}>{work.publication.finalBody}</p>
          </details>
        </> : <p>以下演练反馈来自另行回填的作品链接，不计入经营结果。</p>}
        <p>{work.window.join(' 至 ')} · {Object.entries(work.metrics).map(([name, value]) =>
          name + ' ' + (value ?? '缺失')).join(' · ')}</p>
        <p>模拟评论 · {work.comment}</p>
        {work.reply ? <p role="status">已查回模拟回复 · {work.reply.text}</p> : <>
          <label>模拟回复 <textarea className="sm-field" maxLength={500} value={text}
            onChange={(e) => { setText(e.target.value); setApproved(false) }}/></label>
          <label style={{ display: 'inline-flex', gap: 6, alignItems: 'center', marginRight: 12 }}><input type="checkbox" checked={approved} disabled={!text.trim()}
            onChange={e => setApproved(e.target.checked)}/>仅批准本条演练回复</label>
          <button className="sm-btn" disabled={!approved} onClick={() => void read(true)}>提交模拟回复</button>
        </>}
      </> : <p>请先为原版本完成演练交接，并回填演练作品链接。</p>}
    </>}
  </fieldset>
}
