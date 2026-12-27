import { useFlowDraft } from '../lib/useFlowDraft'
import { scalarText } from '../lib/inputText'
import { citations } from '../lib/skillsFlowCitations'
import { useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { articleKey, drafts, readArticle } from '../lib/skillsFlowDrafts'
import { FlowDraftScope } from '../lib/skillsFlowDraftScope'
import type { Fields, Run, Step, Submit } from '../lib/skillsFlow'
import { request } from '../lib/api'
import type { GenerationReport, GenerationResult, GenerationReview } from '../lib/generationContract'
import RequirementsCheck from './RequirementsCheck'
import { CitationPicker } from './SkillsFlowCitations'
import { EditorialChart } from './EditorialChart'
import { Artwork, Suggestions, SummaryFields } from './SkillsFlowArtwork'
import './SkillsFlowEditor.css'

type Draft = Fields & { title:string; paragraphs:string[]; titleRefs?:number[]; refs?:number[][]; sourceNotes?:string[] }
type Review = { reason?:string; pace?:string; issues?:(string|{ where?:string;reason?:string })[] }
type Row = GenerationResult & {
  sourceFooter?:string
  verifiedImages?:{ sha256:string;caption:string;position:number;source:string|{ id:string;label?:string };license:string }[]
  draft:Draft
  reviewDigest:string
  story:Fields & { sources:Fields[] }
  history:{ draft:Draft;review:Review;editorialEdit?:{ action:string } }[]
}

const parts=(body:string)=>body.split(/\r?\n(?:[ \t]*\r?\n)+/)
const originalFields=(row:Row)=>({ summary:row.draft.summary,visual_review:row.draft.visual_review,
  chart:row.story.chart,images:row.story.images,...citations(row.draft,row.draft.paragraphs) })
type CheckedReport=GenerationReport & { generationReviewHistory?:GenerationReview[] }

function Evidence({ row }:{ row:Row }) {
  const [feedback,setFeedback]=useState('')
  const { draft,story }=row
  const used = new Set([...(draft.titleRefs||[]),...(draft.refs||[]).flat()])
  const links = new Map<string,string>()
  for (const [i,source] of story.sources.entries()) {
    if (!used.has(i) || typeof source.url !== 'string' || !/^https?:\/\//i.test(source.url)) continue
    if (!links.has(source.url)) links.set(source.url,scalarText(source.author) || scalarText(source.title) || '原文')
  }
  const notes = row.sourceFooter || ['## 来源','',...Array.from(links,([url,name])=>name+' · '+url)].join('\n')
  async function copy() {
    try {
      await navigator.clipboard.writeText(notes)
      setFeedback('来源尾注已复制。')
    } catch {
      setFeedback('请展开原始材料，选中尾注复制。')
    }
  }
  return <>
    <details>
      <summary>核对原始材料 · {story.sources.length} 条</summary>
      {story.sources.map((source,i)=><section key={i}>
        <h5>{i+1}. {scalarText(source.title) || scalarText(source.author) || '来源'}</h5>
        <p>{scalarText(source.author)} · {scalarText(source.published) ? '发布于 '+scalarText(source.published) : '核对时间 '+(scalarText(source.checked) || '未注明')}</p>
        <p>{scalarText(source.locator)}</p><blockquote>{scalarText(source.text)}</blockquote>
        <p>{scalarText(source.url)}</p>
      </section>)}
      {!!links.size && <pre>{notes}</pre>}
      {draft.sourceNotes?.map((text,i)=><p key={i}>{text}</p>)}
    </details>
    {!!links.size && <div className="sf-row">
      <button type="button" className="btn btn-sm" onClick={()=>void copy()}>复制来源尾注</button>
      {feedback && <span role="status">{feedback}</span>}
    </div>}
  </>
}

function Verdict({ review }:{ review:Review }) {
  return <>
    <p>{scalarText(review.reason)}</p>
    {review.issues?.map((issue,i)=><p key={i}>{typeof issue==='string' ? issue :
      [issue?.where,issue?.reason].filter(Boolean).join(' · ')}</p>)}
    {review.pace && <small>可选润色 · {scalarText(review.pace)}</small>}
  </>
}

function Article({ row,waiting,run,busy,submit,returned,editing,edit,remaining,mark }:{
  mark:(id:string,decision?:GenerationReview)=>void
  row:Row
  waiting:Step
  run:Run
  submit:Submit
  busy:boolean
  returned:boolean
  editing:string
  edit:(id:string)=>void
  remaining:number|null
}) {
  const owner=useContext(FlowDraftScope)
  const key=useMemo(()=>owner && articleKey(owner,run.flowId,run.version,run.id,waiting.waitId!,row.reviewDigest),
    [owner,run.flowId,run.version,run.id,waiting.waitId,row.reviewDigest])
  const [prior]=useState(()=>key && readArticle(key))
  const [title,changeTitle]=useState(prior?.title ?? row.draft.title)
  const [body,changeBody]=useState(prior?.body ?? row.draft.paragraphs.join('\n\n'))
  const [note,changeNote]=useState(prior?.note ?? '')
  const original=useMemo(()=>originalFields(row),[row])
  const [supplements,update]=useState<Fields>(prior?.supplements ?? original)
  const [report,checked]=useState<CheckedReport|null|undefined>(row.generationReport)
  const [restoreError,setRestoreError]=useState('')
  const [reading,setReading]=useState(!!row.generationReport)
  const paragraphs=parts(body)
  const chosen=citations(supplements,paragraphs)
  const needsCitation=[chosen.titleRefs,...chosen.refs].some(group=>!group.length)
  const active=editing===row.reviewDigest
  const [preview,showPreview]=useState(false)
  const bodyField=useRef<HTMLTextAreaElement>(null)
  const editButton=useRef<HTMLButtonElement>(null)
  const previousEdit=useRef(active)
  useLayoutEffect(()=>{
    if (previousEdit.current===active) return
    previousEdit.current=active
    const target=active ? bodyField.current : editButton.current
    target?.focus({ preventScroll:true })
    target?.scrollIntoView({ block:'center' })
  },[active])
  const changed=JSON.stringify(supplements)!==JSON.stringify(original) || title!==row.draft.title || body!==row.draft.paragraphs.join('\n\n')
  const copy=useMemo(()=>changed || note ? { title,body,note,supplements } : undefined,
    [changed,title,body,note,supplements])
  const memoryOnly=useFlowDraft(key ?? undefined,copy)
  const allowed=remaining===null || remaining>=1
  const params=useMemo(()=>({ runId:run.id,waitId:waiting.waitId!,baseDigest:row.reviewDigest }),
    [run.id,waiting.waitId,row.reviewDigest])
  const query={ ...params,accountId:run.accountId }
  const fetchReport=useCallback((review?:GenerationReview,signal?:AbortSignal)=>
    request<CheckedReport>('/api/skills-flow/editorial/check?accountId='+encodeURIComponent(run.accountId),{
      method:'POST',headers:{ 'Content-Type':'application/json' },body:JSON.stringify({ ...params,review }),signal,
    }),[params,run.accountId])
  const applyReport=useCallback((result:CheckedReport)=>{
    checked(result)
    setRestoreError('')
    mark(params.baseDigest,!returned && result.status==='passed' && result.reviewState==='accepted' && result.review || undefined)
  },[mark,params.baseDigest,returned])
  async function recheck(review?:GenerationReview) {
    mark(params.baseDigest,undefined)
    const result=await fetchReport(review)
    applyReport(result)
    if(review && result.status!=='passed' && !(result.status==='review' && result.reviewState==='rework'))
      throw Error('仍有审校项待补，请逐项填写具体且不同的核对结果。')
  }
  const hasReport=!!row.generationReport
  useEffect(()=>{
    if(!hasReport) return
    const controller=new AbortController()
    fetchReport(undefined,controller.signal).then((result)=>{
      if(!controller.signal.aborted) applyReport(result)
    }).catch((e)=>{
      if(!controller.signal.aborted) setRestoreError('读取本版人工审校记录失败。'+e.message)
    }).finally(()=>{if(!controller.signal.aborted) setReading(false)})
    return ()=>controller.abort()
  },[hasReport,fetchReport,applyReport])
  function send() {
    const warning=remaining===null ? '仅重新独审这篇修订稿。' :
      '将向方舟发送这篇修订稿和原有材料，最多调用 1 次模型，按实际用量计费。'
    if (!window.confirm(warning+'保留原稿和手改，复审后仍需人工确认。继续吗？')) return
    const extra=report ? { summary:supplements.summary,visualReview:supplements.visual_review,chart:supplements.chart ?? null,
      images:supplements.images } : {}
    void submit('reviseEditorial',{ ...params,...extra,title,paragraphs,...chosen,confirmed:true })
  }
  function decline() {
    if (!window.confirm('将此稿退回修改？本次不调用模型，旧确认立即失效。')) return
    void submit('returnEditorial',{ ...params,reason:note })
  }
  return <article className="sf-story sf-editorial">
    <small>{returned || report?.reviewState==='rework' ? '待修改' : '待编辑确认'} · 第 {row.history.length} 版</small>
    {!!prior && (changed || note) && <p role="status">已找回本标签页的未提交修改。请核对后再操作。</p>}
    {memoryOnly && <p role="status">此内容只保留在当前标签页内存中，刷新后会丢失。</p>}
    {active ? <>
      <button type="button" className="sm-btn sf-preview-toggle" onClick={()=>{
        showPreview(!preview)
        if (preview) requestAnimationFrame(()=>bodyField.current?.focus())
      }}>{preview ? '继续编辑' : '预览手改'}</button>
      {preview && <div className="sf-edit-preview">
        <small>未提交的文字预览</small>
        <h4>{title}</h4>
        {paragraphs.map((p,i)=><p key={i}>{p}</p>)}
      </div>}
      <div className="sf-edit-fields">
        <label>标题<textarea disabled={busy} rows={2} value={title}
          onChange={(e)=>{changeTitle(e.target.value);update({ ...supplements,titleRefs:[] })}}/></label>
        <label>正文<textarea ref={bodyField} disabled={busy} rows={14} value={body} onChange={(e)=>{
          changeBody(e.target.value)
          update({ ...supplements,refs:parts(e.target.value).map((p,i)=>p===paragraphs[i]?chosen.refs[i]:[]) })
        }}/></label>
        <small>段落之间留一行空白。只复审本篇，不会自动改写。</small>
        <CitationPicker draft={supplements} paragraphs={paragraphs} sources={row.story.sources} update={update} disabled={busy}/>
        {report && <>
          <SummaryFields draft={supplements} update={update}/>
          <EditorialChart story={{ ...supplements,sources:row.story.sources }} update={next=>update({ ...supplements,chart:next.chart })}/>
          <Artwork story={supplements} update={update}/>
        </>}
        <div className="sf-row">
          <button type="button" className="btn btn-sm btn-primary" disabled={busy || !changed || needsCitation || !title.trim() || !body.trim() || !allowed}
            onClick={send}>{busy ? '正在复审…' : '改完再审'}</button>
          <button type="button" className="btn btn-sm" disabled={busy} onClick={()=>{
            if (changed && !window.confirm('放弃未提交的修改？')) return
            changeTitle(row.draft.title)
            changeBody(row.draft.paragraphs.join('\n\n'))
            update(original)
            showPreview(false)
            edit('')
          }}>取消编辑</button>
        </div>
      </div>
    </> : <>
      <h4>{row.draft.title}</h4>
      {row.draft.paragraphs.map((text,i)=><div key={i} className="sf-article-paragraph">
        <p>{text}</p>
        {row.verifiedImages?.filter(image=>image.position===i+1).map(image=><figure key={image.sha256} style={{ margin:0 }}>
          <img src={'/api/skills-flow/editorial/image?'+new URLSearchParams({ ...query,sha256:image.sha256 })}
            style={{ maxWidth:'100%' }} alt={image.caption}/>
          <figcaption>{image.caption}</figcaption>
          <small>{typeof image.source==='string'?image.source:image.source.label || image.source.id} · {image.license}</small>
        </figure>)}
      </div>)}
      {row.sourceFooter && <p style={{ whiteSpace:'pre-wrap',overflowWrap:'anywhere' }}>{row.sourceFooter}</p>}
      <Suggestions draft={row.draft}/>
      {run.source==='ui' && <div className="sf-row">
        <button type="button" className="btn btn-sm" ref={editButton} disabled={busy || !!editing} onClick={()=>edit(row.reviewDigest)}>修改本篇</button>
      </div>}
      {run.source==='ui' && !returned && <details open={!!prior?.note}><summary>退修 · 不调用模型</summary>
        <label>退修意见（可选）<textarea rows={2} maxLength={1000} value={note} onChange={e=>changeNote(e.target.value)}/></label>
        <button type="button" className="btn btn-sm" disabled={busy || !!editing} onClick={decline}>确认退修</button>
      </details>}
    </>}
    {run.source==='ui' && !allowed && <p role="alert">本轮调用额度已用完。可在本标签页继续编辑和暂存，不能发起复审。</p>}
    {restoreError && <p role="alert">{restoreError}</p>}
    {report?.reviewState==='rework' && <p role="status">已保存本版返工意见。修改后请重新独审。</p>}
    {report && !active && <RequirementsCheck generationContract={row.generationContract} generationReport={report}
      generationReviewHistory={report.generationReviewHistory}
      disabled={busy || reading} onCheck={returned || report.reviewState==='rework' ? undefined:recheck}/>}
    <Evidence row={row}/>
    <details open={returned}>
      <summary>审校与改稿历史 · {row.history.length} 条</summary>
      {row.history.map((entry,i)=><section key={i}>
        <h5>第 {i+1} 版 · {entry.editorialEdit?.action==='returnEditorial' ? '人工退修' : entry.editorialEdit ? '人工修改' : '原稿审校'}</h5>
        <Verdict review={entry.review}/>
        <details><summary>{entry.draft.title}</summary>
          {entry.draft.paragraphs.map((p,j)=><p key={j}>{p}</p>)}
        </details>
      </section>)}
    </details>
  </article>
}

export default function SkillsFlowEditor({ run,waiting,busy,submit }:{
  run:Run
  waiting:Step
  busy:boolean
  submit:Submit
}) {
  const owner=useContext(FlowDraftScope)
  const packet=waiting.inputs.editorial as { providerBilling?:{ admitted:number;callLimit:number }; approved:Row[]; needsRevision?:Row[] }
  const budget=packet.providerBilling
  const remaining=budget ? Math.max(0,budget.callLimit-budget.admitted) : null
  const [decisions,record]=useState<Record<string,GenerationReview|undefined>>({})
  const mark=useCallback((id:string,decision?:GenerationReview)=>record(items=>({ ...items,[id]:decision })),[])
  const missing=packet.approved.some(r=>r.generationReport && !decisions[r.reviewDigest])
  const held=packet.needsRevision?.length ?? 0
  const blocked=!packet.approved.length || missing
  const action=held ? '仅交合格稿 · '+packet.approved.length+' 篇' : '确认送入稿库'
  const prompt=held ? '只将已核对的 '+packet.approved.length+' 篇送入稿库待审并结束本轮？另 '+held+' 篇退修稿保留在本轮记录，可带回另开一轮修改。'
    : '确认将本版稿件送入稿件工作室待审？'
  const rows=[...(packet.needsRevision || []),...packet.approved]
  const [editing,edit]=useState(()=>{
    if(!owner || !waiting.waitId) return ''
    return rows.find((row)=>{
      const prior=readArticle(articleKey(owner,run.flowId,run.version,run.id,waiting.waitId!,row.reviewDigest))
      return prior && (prior.title!==row.draft.title || prior.body!==row.draft.paragraphs.join('\n\n') ||
        !!prior.supplements && JSON.stringify(prior.supplements)!==JSON.stringify(originalFields(row)))
    })?.reviewDigest || ''
  })
  const [older]=useState(()=>owner && drafts(owner,'article').find(item=>item.key.flowId===run.flowId &&
    item.key.runId===run.id && item.key.waitId!==waiting.waitId))
  if(!owner || owner.accountId!==run.accountId ||
    (run as Run & { bindingGeneration?:number|null }).bindingGeneration!==owner.generation)
    return <p role="alert">原运行的账号绑定已变化，保留历史，暂停修改和确认。</p>
  return <section className="sf-audit">
    <h3>{packet.needsRevision?.length ? '有稿件需要修改' : missing ? '请核对本版图文' : '确认待交稿件'}</h3>
    <p>确认后送入稿件工作室待审，不自动发布。</p>
    {older && <details><summary>另一窗口已更新审校版本，查看本标签页旧手改</summary>
      <p>旧稿仅供对照，不会提交至本版。</p>
      <h4>{older.data.title}</h4><p style={{ whiteSpace:'pre-wrap' }}>{older.data.body}</p>
      {older.data.note && <p>{older.data.note}</p>}
    </details>}
    {budget && <p>本轮已用 {budget.admitted} / {budget.callLimit} 次，剩余 {remaining} 次。单篇复审最多调用一次，按实际账单核对。</p>}
    {rows.map((row,i)=><Article key={row.reviewDigest} returned={i < (packet.needsRevision?.length || 0)}
      {...{ row,waiting,run,busy,submit,editing,edit,remaining,mark }}/>)}
    <button className="btn btn-sm btn-primary" disabled={busy || blocked || !!editing}
      onClick={()=>{if (window.confirm(prompt)) void submit('confirm',{
        runId:run.id,waitId:run.waitId,editorialReviews:decisions,...(held ? { approvedOnly:true } : {}),
      })}}>{action}</button>
  </section>
}
