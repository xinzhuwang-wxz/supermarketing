import { useEffect, useRef, useState } from 'react'
import { ApiError, onAccountBindingChange, onAccountSelectionChange, request } from '../lib/api'
import { locationLabel, type Discussion } from '../lib/chatObject'
import { editorial, onEditorialRevocation, rejected, type EditResult } from '../lib/editorial'
import { channels, type Channel } from '../lib/manuscripts'
import { IdeaDialog } from './IdeaDraft'

type Review = {
  authorized: boolean
  revision: number
  platform: Channel
  requestId: string
  preview?: string
  originalParagraph?: string
  stale?: boolean
  diff?: { field: 'title' | 'body' | 'source'; before: string; after: string }
  receipt?: EditResult
}

export default function ChatEditorial({ discussion, account, title }: {
  discussion: Discussion
  account: string
  title: string
}) {
  const { objectRef: ref } = discussion
  const [open, setOpen] = useState(false)
  const [review, setReview] = useState<Review>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [source, setSource] = useState('')
  const [adding, setAdding] = useState(false)
  const epoch = useRef(0)
  const { receipt, diff } = review ?? {}
  const conflict = receipt?.status === 'conflict'
  const destination = '#/manuscripts/' + encodeURIComponent(ref.reference) + '/' + encodeURIComponent(ref.id) +
    '?focus=collaboration&revision=' + (review?.revision ?? ref.revision)

  useEffect(() => {
    if (!open) return
    function reset() {
      epoch.current++
      setReview(undefined)
      setSource('')
      setBusy(false)
      setOpen(false)
    }
    const selection = onAccountSelectionChange(reset)
    const binding = onAccountBindingChange((id) => { if (id === ref.accountId) reset() })
    const revoke = onEditorialRevocation((id) => {
      if (id !== ref.id) return
      epoch.current++
      setReview(undefined)
      setBusy(false)
      setSource('')
      setAdding(false)
      setError('单稿授权已撤销，已清除待写入的内容。请重新核对。')
    })
    return () => { selection(); binding(); revoke() }
  }, [open, ref.accountId, ref.id])

  async function check(action: 'read' | 'preview' | 'confirm' | 'grant' | 'revoke') {
    if (busy) return
    const sequence = ++epoch.current
    const confirmed = action === 'confirm'
    const changing = action === 'grant' || action === 'revoke'
    const link = action !== 'revoke' && (action === 'preview' || (adding && action !== 'read')) ? source.trim() : ''
    setOpen(true)
    setBusy(true)
    setError('')
    if (action === 'read' || action === 'revoke') {
      setAdding(false)
      setSource('')
      setReview(undefined)
    }
    try {
      if (changing && review) {
        await editorial.submit(ref.reference, ref.id, {
          action: 'grant', enabled: action === 'grant', requestId: crypto.randomUUID(),
          baseRevision: review.revision, rationale: '',
        })
        if (sequence !== epoch.current) return
      }
      const data = await request<Review>('/api/chat/editorial', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...discussion, confirmed, source: link,
          ...(confirmed ? { requestId: review?.requestId, preview: review?.preview } : {}) }),
      })
      if (sequence !== epoch.current) return
      setReview(data)
      if (data.receipt) setAdding(false)
    } catch (cause) {
      if (sequence !== epoch.current) return
      if (cause instanceof ApiError && [403, 404].includes(cause.status)) {
        setSource('')
        setAdding(false)
        setReview(undefined)
      } else if (changing || confirmed) setReview(undefined)
      setError((changing || confirmed) && !rejected(cause)
        ? '操作结果待查回。请先查回本轮记录，系统不会自动重发。'
        : cause instanceof Error ? cause.message : '暂时无法核对稿件，请查回原操作。')
    } finally {
      if (sequence === epoch.current) setBusy(false)
    }
  }

  function close() {
    setOpen(false)
    setSource('')
    setAdding(false)
    if (!receipt) setReview(undefined)
  }
  const platform = review && channels[review.platform].label
  const named = platform && account.split(/[·｜|]/).some(part =>
    part.trim() === platform || (review?.platform === 'wechat-oa' && part.trim() === '微信公众号'))
  const shown = adding ? diff?.field === 'source' && diff.after === '出处：' + source.trim() : diff?.field !== 'source'
  return <>
    <button className="sm-btn sm-btn--ghost" type="button" aria-haspopup="dialog" onClick={() => check('read')}>
      {receipt ? '查回改稿 · v' + receipt.revision : '核对改稿与出处'}
    </button>
    {open && <IdeaDialog title={receipt ? '本轮改稿记录' : '核对改稿与出处'} close={close} busy={busy}>
      <div className="chat-editorial">
        <p>{account}{platform && !named && ' · ' + platform}</p>
        <strong>{title} · 讨论时 v{ref.revision}</strong>
        {ref.location && (review?.originalParagraph
          ? <details><summary>查看讨论时的{locationLabel(ref.location)}</summary><pre>{review.originalParagraph}</pre></details>
          : <p>{locationLabel(ref.location)}</p>)}
        {review && <fieldset disabled={busy}>
          <div className="chat-editorial-scope">
            <span>{review.authorized ? '已授权此平台稿' : '只读'} · 当前 v{review.revision}</span>
            {review.authorized && <button type="button" className="sm-btn" onClick={() => check('revoke')}>撤销单稿授权</button>}
          </div>
          {review.stale ? <p role="status">所选位置属于旧版，请在原稿的新版本中重新选择。</p> : receipt ? <p role="status">
            {conflict ? '修改有冲突，已保留双方版本。请回原稿决定。'
              : receipt.status === 'unchanged' ? '原稿内容相同，未新增版本。'
                : (receipt.status === 'merged' ? '已合并到' : '已写入') + ' v' + receipt.revision + '，请重新审核。'}
          </p> : <>
            {!adding && !diff && <p>本轮没有明确的替换建议。可请 Agent 给出一个建议标题，或逐行写出原句和改法。</p>}
            {adding && <label className="field-label">已核实的原文链接
              <input className="field sm-field" type="url" placeholder="https://" value={source}
                onChange={(event) => { setSource(event.target.value); setError('') }} />
            </label>}
            {shown && diff && <div className="chat-editorial-diff">
              <strong>{{ title: '替换标题', body: '替换正文中的原句', source: '在首段后补出处' }[diff.field]}</strong>
              {diff.before && <p>原文<br /><del>{diff.before}</del></p>}
              <p>拟写入<br /><ins>{diff.after}</ins></p>
            </div>}
            <div className="chat-editorial-scope">
              <button className="sm-btn" type="button" onClick={() => {
                if (adding) void check('read')
                else setAdding(true)
              }}>{adding ? '返回改稿建议' : '补充已核实的出处'}</button>
              {adding && !shown && <button type="button" className="sm-btn" disabled={!source.trim()}
                onClick={() => check('preview')}>预览出处</button>}
            </div>
            <p>每轮可采纳一项改动，写入后需重新审核。{ref.location ? '版本变化后需重新选择位置。' : '如果其他人也改了同一处，请回到原稿处理冲突。'}</p>
            {!review.authorized && <p>单稿授权允许持有授权的 Agent 读取和修改此稿，持续到撤销或账号权限变化。审核与发布仍由人决定。</p>}
          </>}
          <details>
            <summary>查看操作记录</summary>
            {review.requestId}
          </details>
        </fieldset>}
        {busy && <p role="status">正在核对原稿与操作记录…</p>}
        {error && <p role="alert">{error}</p>}
        <footer>
          <a href={destination} onClick={close}>{conflict ? '回原稿处理冲突' : '查看原稿'}</a>
          <button type="button" className="sm-btn" disabled={busy} onClick={() => check('read')}>查回本轮</button>
          {review && !receipt && shown && diff && <button type="button" className="sm-btn sm-btn--primary" disabled={busy}
            onClick={() => check(review.authorized ? 'confirm' : 'grant')}>
            {review.authorized ? '确认写入此稿' : '开启单稿授权'}
          </button>}
        </footer>
      </div>
    </IdeaDialog>}
  </>
}
