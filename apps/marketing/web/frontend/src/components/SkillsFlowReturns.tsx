import { scalarText } from '../lib/inputText'
import { useContext, useState } from 'react'
import { FlowDraftScope } from '../lib/skillsFlowDraftScope'
import { articleKey } from '../lib/skillsFlowDrafts'
import { candidate, returnReason } from '../lib/skillsFlowReturns'
import { ReturnDraft, ReturnImages, ReturnSource } from './SkillsFlowReturnDraft'
import './SkillsFlowReturns.css'
import RequirementsCheck from './RequirementsCheck'
import { Suggestions } from './SkillsFlowArtwork'
import type { GenerationResult } from '../lib/generationContract'
import type { Fields, Run } from '../lib/skillsFlow'

const rows = (value:unknown):Fields[] => Array.isArray(value)
  ? value.filter((item):item is Fields => !!item && typeof item === 'object' && !Array.isArray(item)) : []
const field = (value:unknown):Fields => rows([value])[0] || {}
const lines = (value:unknown):string[] => Array.isArray(value) ? value.filter(x => typeof x === 'string') : []

function reasonText(review:Fields) {
  const reason=returnReason(review)
  if(!reason.startsWith('待补件'))return reason
  return reason.replaceAll('图片数（body）','正文图数量').replaceAll('图片数（cover）','封面图数量')
}

function Evidence({ story }:{ story:Fields }) {
  const sources = rows(story.sources)
  return <details>
    <summary>核对原始材料 · {sources.length} 条</summary>
    {sources.map((source,index) => <section key={index}>
      <strong>{index+1}. {scalarText(source.title) || scalarText(source.author) || '原文'}</strong>
      <p>{scalarText(source.author)} · {scalarText(source.published) ? '发布于 '+scalarText(source.published) : '核对时间 '+(scalarText(source.checked) || '时间待核')}</p>
      <p>{scalarText(source.locator)}</p>
      <blockquote>{scalarText(source.text)}</blockquote>
      <ReturnSource value={source.url} number={index+1} full />
    </section>)}
  </details>
}

function Reasons({ review }:{ review:Fields }) {
  const checks = rows(review.findings)
  const issues = rows(review.issues)
  return <>
    <p>{scalarText(review.reason) || '请核对本版审校记录'}</p>
    {checks.length > 0 && <ul>{checks.map((x,i) => <li key={i}>
      {scalarText(x.field)} {scalarText(x.claim) ? '「'+scalarText(x.claim)+'」' : ''} · {scalarText(x.reason)}
      {Array.isArray(x.sourceRefs) && x.sourceRefs.length > 0 &&
        <small> · 对照来源 {x.sourceRefs.map(n => Number(n)+1).join('、')}</small>}
    </li>)}</ul>}
    {!checks.length && lines(review.issues).filter(text => text !== review.reason).map((text,i) => <p key={i}>{text}</p>)}
    {issues.map((x,i) => <p key={i}>{scalarText(x.where)} {scalarText(x.reason)}</p>)}
    {typeof review.pace === 'string' && review.pace && <p>可选润色 · {review.pace}</p>}
  </>
}

export default function SkillsFlowReturns({ run,repair,busy }:{
  run:Run
  repair:(data:Fields)=>void
  busy:boolean
}) {
  const owner = useContext(FlowDraftScope)
  const [openHistory, setOpenHistory] = useState<Record<string, boolean>>({})
  const waiting = run.steps.find(s => s.waitId && s.waitId === run.waitId && s.status === 'waiting')
  const packet = field(waiting?.inputs.editorial)
  const receipt = waiting?.inputs.editorialRef
  const current = owner?.accountId === run.accountId && owner.generation === (run as Run & { bindingGeneration?:number }).bindingGeneration
  const liveReview = !run.trial && packet.stage === 'review' && field(packet.config).method === 'article'
  const steps = run.steps.filter(s => s.status === 'completed' && s.flowId === run.flowId)
  const previous = (kind:string) => field(steps.findLast(s => run.snapshot.nodes?.[s.nodeId]?.kind === kind)?.output?.editorial)
  const reviewed = previous('editorial.review')
  const delivered = previous('editorial.deliver')
  const result = liveReview ? packet : Array.isArray(delivered.returned) ? delivered : reviewed
  const budget = field(result.providerBilling)
  const returned = rows(result.returned)
  const drafts = rows(previous('editorial.write').drafts)
  if (!returned.length) return null
  if (liveReview && !current) return <p role="alert">账号或绑定已变化，请回原账号核对退稿。</p>
  return <section className="sf-audit sf-returns">
    <h3>{run.trial?'试运行检查':'待补件或返修'} · {returned.length} 篇</h3>
    {liveReview ? <>
      <small>核图和手改不调用模型，不写入稿库。</small>
      {typeof budget.admitted === 'number' && typeof budget.callLimit === 'number' &&
        <small>已用 {budget.admitted} / {budget.callLimit} 次{budget.admitted >= budget.callLimit && ' · 本轮额度已用完，仍可手改'}</small>}
    </> : <p>以下为本轮记录。修改后需另开一轮核对。</p>}
    {returned.map((row,i) => {
      const original = drafts.find(d => field(d.story).event === row.event)
      const story = field(row.story || original?.story)
      const history = rows(row.history)
      const last = history.at(-1)
      const draft = field(last?.draft || original?.draft)
      const reason = field(last?.review)
      const record = liveReview && current && typeof receipt === 'string' && typeof row.event === 'string'
        ? { run, receipt, event: row.event, sources: rows(story.sources) } : undefined
      const storage = record && owner && articleKey(owner,run.flowId,run.version,run.id,run.waitId,
        'returned:' + receipt + ':' + record.event + ':' + history.length)
      return <article key={storage?.digest || i} className="sf-story">
        <h4>{scalarText(draft.title) || scalarText(story.topic) || '第 '+(i+1)+' 篇'}</h4>
        {record && <small>原审稿 · 第 {history.length} 版</small>}
        {record ? <p>退回原因 · {reasonText(reason)}</p> : <Reasons review={last ? reason : { reason:row.reason }}/>}
        {record && <ReturnImages record={record} review={reason} revision={history.length}/>}
        {storage && Array.isArray(draft.paragraphs) && draft.paragraphs.length > 0 &&
          draft.paragraphs.every(line=>typeof line==='string') && Array.isArray(story.sources) &&
          story.sources.length > 0 && rows(story.sources).length===story.sources.length &&
          <ReturnDraft storage={storage} draft={draft} story={story} busy={busy} repair={repair}/>}
        {record && <details>
          <summary>独审原文与修改建议</summary>
          <Reasons review={reason}/>
        </details>}
        <Suggestions draft={draft}/>
        {reason.generationReport ? <RequirementsCheck {...(reason as GenerationResult)}
          label={record ? '原交稿检查（只读）' : '交稿检查'} defaultOpen={false}/> : null}
        <Evidence story={story}/>
        <details onToggle={(e) => {
          const open = e.currentTarget.open
          if (storage) setOpenHistory(current => ({ ...current, [storage.digest!]: open }))
        }}>
          <summary>稿件与审校历史 · {history.length} 版</summary>
          {history.map((item,j) => <section key={j}>
            <h4>第 {j+1} 版 · {scalarText(field(item.draft).title) || '未命名'}</h4>
            {lines(field(item.draft).paragraphs).map((p,k) => <p key={k}>{p}</p>)}
            {record && storage?.digest && openHistory[storage.digest] && j < history.length-1 &&
              <ReturnImages record={record} review={field(item.review)} revision={j+1}/>}
            <Reasons review={field(item.review)}/>
          </section>)}
        </details>
        {!liveReview && !!rows(story.sources).length && <button className="btn btn-sm" type="button" disabled={busy}
          onClick={() => repair(candidate(story, draft))}>带回此篇修改和补证</button>}
      </article>
    })}
  </section>
}
