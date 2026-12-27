import { formText } from '../lib/inputText'
import { ReviewStageControl, BatchReviewStatus, type ReviewStage } from './CreativeReviewState'
import { useEffect, useRef, useState } from 'react'
import { ApiError, request } from '../lib/api'
import { pendingCommandKey, readPendingCommand, storePendingCommand } from '../lib/pendingCommand'

type Version = {
  files?: { key: string; url: string }[]
  versionId: string
  number: number
  title: string
  head: boolean
  approved: boolean
}
type Work = { workId: string; accountName: string; accountId: string; versions: Version[] }
type Target = { workId: string; versionId: string }
type Scope = Target & {
  approvalScopeId: string
  number: number
  accountId: string
  accountRevision: number
  bindingGeneration: number
  contentDigest: string
  permissionDigest: string
  reviewDigest: string
  fileCount: number
  state: 'pending' | 'done' | 'conflict' | 'denied' | 'expired' | 'failed'
  attempts?: number
  reviewId?: string
  reviewedAt?: string
  message?: string
}
type Batch = {
  stage?: ReviewStage
  batchId: string
  accountId: string
  campaignId: string
  preparedAt: string
  expiresAt: string
  actor: string
  note: string
  decision: 'approve' | 'changes'
  items: Scope[]
}
type Props = { open: boolean; account: string; campaign: string; works: Work[]; refresh: () => void }
const states = { pending: '待确认', done: '已处理', conflict: '冲突', denied: '权限变化', expired: '已失效', failed: '失败' }
function actionLabel(batch: Batch) {
  if (batch.stage === 'preview') return batch.decision === 'approve' ? '批准预览' : '提出预览修改'
  return batch.decision === 'approve' ? '批准组合成品' : '提出修改'
}
const when = (value: string) => new Date(value).toLocaleString('zh-CN', { hour12: false })
const post = (data: unknown) => ({ method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) })

export default function CreativeReviewBatch({ open, account, campaign, works, refresh }: Props) {
  const base = '/api/creatives/campaigns/' + campaign + '/review-batches'
  const owned = works.filter(work => work.accountId === account)
  const candidates = owned.flatMap(w => w.versions.filter(v => v.head).map(v => ({ ...v, workId: w.workId })))
  const canPreview = (version: Version) => version.files?.some(f => f.key === 'preview')
  const [stage, setStage] = useState<ReviewStage>('delivery')
  const [history, setHistory] = useState<Batch[]>([])
  const [selected, setSelected] = useState<Target[]>([])
  const [batchId, setBatchId] = useState('')
  const [skipped, setSkipped] = useState<string[]>([])
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(open)
  const [wasOpen, setWasOpen] = useState(open)
  if (wasOpen !== open) {
    setWasOpen(open)
    if (open) setBusy(true)
  }
  const [reload, setReload] = useState(0)
  const serial = useRef(0)
  const draft = useRef<HTMLFormElement>(null)
  const batch = history.find(item => item.batchId === batchId)
  const stale = selected.some(t => !candidates.some(c => c.versionId === t.versionId && (stage !== 'preview' || canPreview(c))))
  useEffect(() => {
    if (!open) return
    const controller = new AbortController()
    const { signal } = controller
    const counter = serial
    const seq = ++counter.current
    request<Batch[]>(base, { signal }).then((items) => {
      if (!signal.aborted && seq === serial.current) {
        if (items.some(item => item.accountId !== account || item.campaignId !== campaign)) throw Error('请重新核对经营账号')
        setHistory(items)
        setError('')
      }
    }).catch((e) => { if (!signal.aborted) setError(e.message) })
      .finally(() => { if (seq === serial.current) setBusy(false) })
    return () => { controller.abort(); counter.current++ }
  }, [base, account, campaign, open, reload])

  function choose(id: string) {
    setBatchId(id)
    setSkipped([])
    setError('')
  }
  async function run(task: () => Promise<Batch>) {
    if (busy) return
    const seq = ++serial.current
    setBusy(true)
    setError('')
    try {
      const result = await task()
      if (seq !== serial.current) return
      if (result.accountId !== account || result.campaignId !== campaign) throw Error('请在原账号查回审稿记录')
      setHistory(old => [result, ...old.filter(item => item.batchId !== result.batchId)])
      setBatchId(result.batchId)
      if (!batchId) { setSelected([]); draft.current?.reset() }
      refresh()
    } catch (cause) {
      if (seq === serial.current) setError(cause instanceof ApiError && cause.status < 500
        ? cause.message : '审稿结果尚未核实，请刷新批次并查回原记录。')
    } finally { if (seq === serial.current) setBusy(false) }
  }
  async function freeze(form: FormData) {
    const body = { stage, accountId: account, items: selected, actor: formText(form, 'actor'), note: formText(form, 'note'), decision: formText(form, 'decision') }
    const signature = await pendingCommandKey('sm_pending_creative_batch', [campaign, body])
    const commandId = readPendingCommand(signature) ?? crypto.randomUUID()
    storePendingCommand(signature, commandId)
    const result = await request<Batch>(base, post({ ...body, commandId }))
    storePendingCommand(signature, null)
    return result
  }
  function confirm(state: 'pending' | 'failed') {
    if (!batch) return
    const scopeIds = batch.items.filter(i => i.state === state && !skipped.includes(i.approvalScopeId)).map(i => i.approvalScopeId)
    if (!scopeIds.length) return
    void run(() => request<Batch>(base + '/' + batch.batchId + '/confirm', post({ accountId: account, scopeIds, confirmed: true })))
  }
  const link = (item: Target) => '#/ideas/campaign/' + campaign + '/' + item.workId + '/' + item.versionId
  const [now, setNow] = useState(Date.now)
  useEffect(() => {
    if (!batch) return
    const timer = window.setTimeout(() => setNow(Date.now()), Math.max(0, Date.parse(batch.expiresAt) - Date.now()))
    return () => window.clearTimeout(timer)
  }, [batch])
  const expired = !!batch && Date.parse(batch.expiresAt) <= now
  const targets = batch?.items.filter(i => !skipped.includes(i.approvalScopeId)) ?? []
  const pending = targets.filter(i => i.state === 'pending').length
  const failed = targets.filter(i => i.state === 'failed').length
  if (!owned.length) return null
  return <section className="creative-batch" hidden={!open}>
    <h4>批量审稿 · {owned[0].accountName}</h4>
    <p>每批只处理本号所选版本。确认前请逐件核对原稿，审稿不会发布或计费。</p>
    <fieldset disabled={!open || busy}>
      <div className="sm-actions">
        <label>审稿批次<select className="sm-field" value={batchId} onChange={e => choose(e.target.value)}>
          <option value="">新建批次</option>
          {history.map(b => <option key={b.batchId} value={b.batchId}>
            {when(b.preparedAt)} · {actionLabel(b)} · {b.items.length} 件 · {b.batchId.slice(0, 8)}
          </option>)}
        </select></label>
        <button type="button" className="sm-btn" onClick={() => { setBusy(true); setReload(n => n + 1); refresh() }}>刷新批次</button>
      </div>
      {error && <p role="alert">{error}</p>}
      {busy && <p role="status">正在核对批次…</p>}
      <form ref={draft} hidden={!!batch} onSubmit={(event) => {
        event.preventDefault()
        const form = new FormData(event.currentTarget)
        void run(() => freeze(form))
      }}>
        <ReviewStageControl stage={stage} choose={setStage} previewAvailable={candidates.some(canPreview)}/>
        <p>{stage === 'preview' ? '逐件确认预览文件。此批次不会产生组合成品批准或交接资格。' : '每件成品均需通过自己的审校和素材权限检查。正式外发仍须另行授权。'}</p>
        {!candidates.length && <p>本号暂时没有可选成品。</p>}
        {candidates.map(item => <div className="creative-batch-row" key={item.versionId}>
          <label><input type="checkbox" checked={selected.some(t => t.versionId === item.versionId)}
            disabled={stage === 'preview' && !canPreview(item) && !selected.some(t => t.versionId === item.versionId)}
            onChange={e => setSelected(e.target.checked ? [...selected, { workId: item.workId, versionId: item.versionId }]
              : selected.filter(t => t.versionId !== item.versionId))}/>
          {item.title} · v{item.number} · {stage === 'preview' ? canPreview(item) ? '预览文件' : '无预览文件' : item.approved ? '可交接' : '待审阅'}</label>
          {stage === 'preview' && canPreview(item)
            ? <a href={item.files?.find(f => f.key === 'preview')?.url} target="_blank" rel="noreferrer">查看预览</a>
            : <a href={link(item)} target="_blank" rel="noreferrer">查看成品</a>}
        </div>)}
        {selected.length > 100 && <p role="alert">每批最多 100 件，请缩小范围。</p>}
        {stale && <p role="alert">所选版本已变化或缺少预览文件。<button type="button" className="sm-btn" onClick={() => setSelected([])}>清空重选</button></p>}
        <label>统一决定<select key={stage} name="decision" className="sm-field"><option value="changes">提出修改</option><option value="approve">{stage === 'preview' ? '批准预览' : '批准组合成品'}</option></select></label>
        <label>审稿人<input name="actor" className="sm-field" required maxLength={160}/></label>
        <label>本次审稿意见<textarea name="note" className="sm-field" required maxLength={2000} placeholder="请填写适用于所选各版本的审阅依据"/></label>
        <button className="sm-btn sm-btn--primary" disabled={stale || !selected.length || selected.length > 100}>{stage === 'preview' ? '冻结预览' : '冻结所选'} {selected.length} 件</button>
      </form>
      {batch && <>
        <h4>{actionLabel(batch)} · {batch.actor}</h4>
        <details><summary>冻结于 {when(batch.preparedAt)}</summary><small>批次 {batch.batchId}</small></details>
        <p>{batch.note}</p>
        <p role="status">已处理 {batch.items.filter(i => i.state === 'done').length} / {batch.items.length} 件 · 确认期限至 {when(batch.expiresAt)}</p>
        {batch.items.map((item) => {
          const versions = owned.find(w => w.workId === item.workId)?.versions
          const version = versions?.find(v => v.versionId === item.versionId)
          const head = versions?.find(v => v.head)
          const checked = !skipped.includes(item.approvalScopeId)
          return <section key={item.approvalScopeId}>
            <div className="creative-batch-row">
              <label>{!expired && ['pending','failed'].includes(item.state) && <input type="checkbox" checked={checked}

                onChange={() => setSkipped(checked ? [...skipped,
                  item.approvalScopeId] : skipped.filter(id => id !== item.approvalScopeId))}/>}
              {version?.title || '原作品'} · v{item.number} · {states[item.state]}</label>
              <a href={link(item)} target="_blank" rel="noreferrer">查看原版</a>
            </div>
            {item.message && <p>{item.message}</p>}
            {head && head.versionId !== item.versionId
              ? <p>已换版，原决定不适用于新版。<a href={link({ workId: item.workId, versionId: head.versionId })}>查看当前 v{head.number}</a></p>
              : version?.head && <p>当前版本 · {version.approved ? '可交接' : '暂不可交接'}</p>}
            {item.reviewId && <BatchReviewStatus key={item.reviewId} account={account} work={item.workId} version={item.versionId}
              receipt={item.reviewId}/>}
            <details>
              <summary>{item.fileCount} 份文件 · 绑定代次 {item.bindingGeneration} · {item.contentDigest.slice(0, 12)}</summary>
              <p>账号 {item.accountId} · 修订 {item.accountRevision}<br/>工作 {item.workId}<br/>版本 {item.versionId}<br/>
                组合摘要 {item.contentDigest}<br/>素材权限摘要 {item.permissionDigest}<br/>审校记录摘要 {item.reviewDigest}<br/>
                确认范围 {item.approvalScopeId}</p>
              {item.reviewId && <p>审稿凭据 {item.reviewId}<br/>处理时间 {when(item.reviewedAt!)}</p>}
            </details>
          </section>
        })}
        {expired && batch.items.some(i => i.state === 'pending' || i.state === 'failed') && <p>本次确认期限已过，请新建批次重新选择。</p>}
        <div className="sm-actions">
          {!expired && pending > 0 && <button type="button" className="sm-btn sm-btn--primary" onClick={() => confirm('pending')}>确认{actionLabel(batch)} · {pending} 件</button>}
          {!expired && failed > 0 && <button type="button" className="sm-btn" onClick={() => confirm('failed')}>仅重试所选失败项 · {failed} 件</button>}
          <button type="button" className="sm-btn" onClick={() => choose('')}>新建批次</button>
        </div>
      </>}
    </fieldset>
  </section>
}
