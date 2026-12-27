import { scalarText } from '../lib/inputText'
import { useEffect, useState } from 'react'
import { request } from '../lib/api'

export type ReviewStage = 'delivery' | 'preview' | 'technical' | 'design'
export type DecisionRecord = {
  reviewId: string
  decision: 'approve' | 'changes'
  created?: string
  stage?: ReviewStage | 'component'
  part: string
  approvalScopeId?: string
  approvalScope?: {
    filesDigest?: string
    fileSha256?: string
    previewSha256?: string
    contentDigest?: string
    fileCount?: number
    bindingGeneration?: number
  }
}
export type ReviewState = {
  accountId: string
  workId: string
  versionId: string
  head: boolean
  reviewRevision: number
  reviews: DecisionRecord[]
  deliveryStatus: { eligible: boolean; reason?: string; reviewId?: string }
}

export function ReviewStageControl({ stage, choose, previewAvailable = true, individual }: {
  stage: ReviewStage
  choose: (stage: ReviewStage) => void
  individual?: boolean
  previewAvailable?: boolean
}) {
  return <div className="review-stage" role="group" aria-label="审阅范围">
    {individual && <button type="button" className="sm-btn" aria-pressed={stage === 'design'}
      onClick={() => choose('design')}>方案与分镜</button>}
    <button className="sm-btn" type="button" aria-pressed={stage === 'preview'} disabled={!previewAvailable}
      onClick={() => choose('preview')}>仅审预览</button>
    {individual && <button type="button" className="sm-btn" aria-pressed={stage === 'technical'}
      onClick={() => choose('technical')}>实物检查</button>}
    <button className="sm-btn" type="button" aria-pressed={stage === 'delivery'}
      onClick={() => choose('delivery')}>组合成品</button>
  </div>
}

function partName(record: Pick<DecisionRecord, 'part' | 'stage'>) {
  if (record.stage === 'preview' || record.part === 'preview') return '预览'
  if (record.stage === 'design') return '方案与分镜'
  if (record.stage === 'technical') return '实物检查'
  if (record.part === 'whole') return '组合成品'
  if (/^(audio|video)-/.test(record.part)) return (record.part.startsWith('audio') ? '音频' : '视频') +
    '第 ' + record.part.split('-')[1] + ' 段'
  if (record.part === 'cover') return '封面'
  const [kind, index] = record.part.split(':')
  return (kind === 'paragraph' ? '正文第 ' : '图卡第 ') + (Number(index) + 1) + (kind === 'paragraph' ? ' 段' : ' 张')
}
export function ReviewLocation({ note }: { note: Record<string, unknown> }) {
  const part = String(note.part)
  if (note.stage === 'design' || note.stage === 'technical') return <>{partName({ part, stage: note.stage })}</>
  const range = note.timeRange as { start: number; end: number } | undefined
  const source = (note.approvalScope as { sourceSeconds?: number[] } | undefined)?.sourceSeconds
  if (range) return <>{partName({ part })} · {range.start} 至 {range.end} 秒
    {source && ' · 对应原片约 ' + source.join(' 至 ') + ' 秒'}</>
  return <>{partName({ part })}{note.region ? ' · ' + scalarText(note.region) : ''}</>
}
const when = (value?: string) => value ? new Date(value).toLocaleString('zh-CN', { hour12: false }) : '时间未记录'

export function ReviewSummary({ state, notes }: { state: ReviewState; notes?: Record<string,unknown>[] }) {
  const preview = state.reviews.findLast(r => r.stage === 'preview')
  const final = state.reviews.findLast(r => r.part === 'whole' && (!r.stage || r.stage === 'delivery'))
  const label = (item?: DecisionRecord) => !item ? '未审阅' : item.decision === 'approve' ? '已批准' : '要求修改'
  return <div className="creative-review-state">
    <dl>
      <div><dt>预览</dt><dd>{label(preview)}</dd></div>
      <div><dt>组合成品</dt><dd>{final?.decision === 'approve' && !state.deliveryStatus.eligible ? '曾批准' : label(final)}</dd></div>
      <div><dt>交付状态</dt><dd>{!state.head ? '历史版本' : state.deliveryStatus.eligible ? '可交接' : '暂不可交接'}</dd></div>
      <div><dt>正式外发</dt><dd>单独授权</dd></div>
    </dl>
    {!state.head ? <p>此处保留当时的审稿决定。新交付请切回当前版本。</p>
      : !state.deliveryStatus.eligible && final?.decision === 'approve' && <p role="alert">{state.deliveryStatus.reason}</p>}
    {!!state.reviews.length && <details className="creative-evidence">
      <summary>本版审稿记录 <small>{state.reviewRevision} 次</small></summary>
      {state.reviews.slice().reverse().map((r) => {
        const detail = notes?.find(n => n.reviewId === r.reviewId)
        return <section key={r.reviewId}>
          <strong>{detail ? <ReviewLocation note={detail}/> : partName(r)} · {label(r)}</strong>
          <p>{detail?.actor ? scalarText(detail.actor) + ' · ' : ''}{when(r.created)}</p>
          {!!detail?.note && <p>{scalarText(detail.note)}</p>}
          <details className="review-ids"><summary>操作编号与文件校验</summary>
            <small>审稿凭据 {r.reviewId}</small>
            {r.approvalScope?.fileSha256 && <small>部件摘要 {r.approvalScope.fileSha256}</small>}
            {r.approvalScope?.previewSha256 && <small>预览摘要 {r.approvalScope.previewSha256}</small>}
            {r.stage === 'technical' && <small>{r.approvalScope?.fileCount} 份实物 · 清单摘要 {r.approvalScope?.filesDigest}</small>}
            {r.stage === 'design' ? <small>方案摘要 {r.approvalScope?.contentDigest}</small> : r.approvalScope?.contentDigest && <small>{r.approvalScope.fileCount} 份成品 · 组合摘要 {r.approvalScope.contentDigest}</small>}
            {r.approvalScopeId && <small>审阅范围 {r.approvalScopeId}</small>}
          </details>
        </section>
      })}
    </details>}
  </div>
}

export function BatchReviewStatus({ account, work, version, receipt }: {
  account: string
  work: string
  version: string
  receipt: string
}) {
  const [state, setState] = useState<ReviewState>()
  const [error, setError] = useState('')
  const [open, setOpen] = useState(false)
  useEffect(() => {
    if (!open) return
    const controller = new AbortController()
    const { signal } = controller
    request<ReviewState>('/api/creatives/versions/' + version + '/review-state', { signal }).then((data) => {
      if (signal.aborted) return
      if (data.versionId !== version || data.workId !== work || data.accountId !== account ||
          !data.reviews.some(row => row.reviewId === receipt)) throw Error('未匹配原批次审阅，请核对账号和版本。')
      setState(data)
    }).catch((e) => { if (!signal.aborted) setError(e.message) })
    return () => controller.abort()
  }, [open, account, work, version, receipt])
  return <details onToggle={(e) => { if (e.currentTarget !== e.target) return
    setState(undefined)
    setError('')
    setOpen(e.currentTarget.open) }}>
    <summary>核对本版审稿和交接资格</summary>
    {state ? <ReviewSummary state={state}/> : error ? <p role="alert">{error}</p> : <p role="status">正在读取原审稿凭据…</p>}
  </details>
}
