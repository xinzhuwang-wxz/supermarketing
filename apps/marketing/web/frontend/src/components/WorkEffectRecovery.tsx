import { formatFen } from '../lib/money'
import { useCallback, useEffect, useRef, useState } from 'react'
import { PLATFORMS } from '../lib/publicationPlatforms'
import { onAccountBindingChange, onAccountSelectionChange, request } from '../lib/api'
import { calendarScheduleHref } from '../lib/calendarNavigation'
import { billingLabels, type EffectBilling } from '../lib/effectBilling'
import RemoteStopStatus, { type RemoteStop } from './RemoteStopStatus'
import './RecoveryEvidence.css'
import RecoveryEvidenceForm from './RecoveryEvidenceForm'
import RecoveryEvidenceBatch from './RecoveryEvidenceBatch'

type Effect={
  scheduleId:string
  operationId:string
  requestId:string
  workId:string
  versionId:string
  reviewId:string
  platform:string
  subject:string|null
  generation:number
  action:string
  mode:string
  state:string
  reason:string
  replacementScheduleId?:string
  replacesScheduleId?:string
  writeBarrier:boolean
  billing:EffectBilling
  remoteStop:RemoteStop|null
  adoption:{ version:string;review:string;adopted:string }|null
  callbacks:{ id:string;deliveries:number;seen:string }[]
}
type Job = {
  runId:string
  attemptId:string
  node:string
  kind:string
  generation:number
  requestId:string
  state:string
  feeStatus:string
  feeCents:number|null
  ended:number
  reason:string
}
type RecoveryRequest = {
  requestId:string
  operationId:string|null
  generation:number|null
  feeCents:number|null
  outcome:string
  kind:string
  evidenceSeq?:number
}
type Recovery={
  watermark:number|null
  frozen:boolean
  originalRequests:RecoveryRequest[]
  journalUnavailable?:boolean
  accountBatchWorks?:number
  phase?:'source_sealed'|'target_frozen'|'released'|'writer_transferred'|'unavailable'
}
type Overview={ accountId:string;workId:string;effects:Effect[];jobs:Job[];recovery?:Recovery|null }
type OverviewState={ status:'idle'|'loading'|'unavailable' }|{ status:'loaded';overview:Overview }
const jobState:Record<string,string>={
  running:'正在执行',unknown:'结果待确认',stop_requested:'正在确认停止',stopped:'已停止',completed:'已完成',failed:'执行失败',
}
const labels:Record<string,string>={ scheduled:'已排期',dispatching:'发出中',paused:'暂停',missed:'错过窗口',unknown:'结果未知',record_pending:'平台已处理，本地待补记',not_sent:'发出前中断',
  draft:'已存草稿，未公开',accepted:'已受理，公开待确认',published:'已发表',awaiting_handoff:'待人工交接',manual_delivery:'已人工交付',
  superseded:'已改期',withdrawn:'已撤回' }

export default function WorkEffectRecovery({ work }:{ work:string }) {
  const [selection,setSelection]=useState(0)
  useEffect(()=>{
    const reset=()=>setSelection(current=>current+1)
    const stopSelection = onAccountSelectionChange(reset)
    const stopBinding = onAccountBindingChange(reset)
    return ()=>{
      stopSelection();stopBinding()
    }
  },[])
  return <WorkEffectPanel key={JSON.stringify([work,selection])} work={work}/>
}

function WorkEffectPanel({ work }:{ work:string }) {
  const [snapshot,setSnapshot]=useState<OverviewState>({ status:'idle' })
  const overview=snapshot.status==='loaded'?snapshot.overview:null
  const recovery=overview?.recovery
  const writerTransferred=recovery?.phase==='writer_transferred'
  const pendingEvidence=recovery?.originalRequests.some(row=>row.outcome==='awaiting_evidence')
  const canPrepareEvidence=recovery?.frozen&&!recovery.journalUnavailable
    &&(recovery.phase===undefined||recovery.phase==='target_frozen')
  const items=overview?.effects.map(row=>({
    ...row,calendarHref:calendarScheduleHref({ accountId:overview.accountId,scheduleId:row.scheduleId,operationId:row.operationId }),
  }))||[]
  const [message,setMessage]=useState('')
  const [pending,setPending]=useState(false)
  const revision=useRef(0)
  const base='/api/creative-calendar'
  const load=useCallback(async()=>{
    const current=++revision.current
    setSnapshot({ status:'loading' })
    try {
      const rows=await request<Overview>(base+'/works/'+encodeURIComponent(work)+'/effects')
      if(rows.workId!==work)throw new Error('原作业返回了其他作品的状态')
      if(current===revision.current)setSnapshot({ status:'loaded',overview:rows })
    }catch{
      if(current===revision.current)setSnapshot({ status:'unavailable' })
    }
  },[work])
  const [open,setOpen]=useState(false)
  async function jobAction(job:Job,action:string) {
    if(!overview)return
    setPending(true);setMessage('')
    try{
      await request('/api/operating-accounts/'+overview.accountId+'/works/'+work+'/runs/'+job.runId+'/commands',
        { method:'POST',headers:{ 'Content-Type':'application/json' },body:JSON.stringify({ commandId:crypto.randomUUID(),node:job.node,
          generation:job.generation,action,reason:'从作品核查与恢复入口请求处置' }) })
      await load()
    }catch(e){setMessage(e instanceof Error?e.message:String(e))}finally{setPending(false)}
  }
  async function command(row:Effect,action:string) {
    setPending(true);setMessage('')
    try{await request(base+'/'+row.scheduleId+'/'+action,{ method:'POST' });await load()}
    catch(e){setMessage(e instanceof Error?e.message:String(e))}finally{setPending(false)}
  }
  return <details className="work-effects" onToggle={(e)=>{
    if(e.target!==e.currentTarget)return
    setOpen(e.currentTarget.open)
    if(e.currentTarget.open)void load()
  }}><summary>渠道结果与恢复</summary>
    <button type="button" className="btn btn-sm" disabled={pending} onClick={()=>{setMessage('');void load()}}>刷新渠道记录</button>
    {snapshot.status==='loading'&&<p role="status">正在读取渠道记录…</p>}
    {snapshot.status==='unavailable'&&<p role="alert">渠道结果待确认，请刷新重试。</p>}
    {recovery&&<section className="recovery-review" aria-label="备份恢复对账">
      <h4>恢复后对账</h4>
      {recovery.phase==='source_sealed'&&<p role="status">工作区已封存，发布已暂停。</p>}
      {writerTransferred&&<p role="status">发布权限已转移，请在接管的工作区查回原提交记录。</p>}
      {recovery.phase==='released'&&<p role="status">对账已完成，继续前请核对授权和排期。</p>}
      {recovery.phase==='target_frozen'&&<p role="status">{pendingEvidence
        ? '发布已暂停。请逐项核对原记录，下载对账文件交给管理员。核对不会重新发送。'
        : '本作品没有待核记录，恢复期间仍暂停发布。'}</p>}
      {recovery.phase===undefined&&recovery.frozen&&!recovery.journalUnavailable&&
        <p role="status">发布已暂停。请逐项核对原记录，下载对账文件交给管理员。核对不会重新发送。</p>}
      {recovery.journalUnavailable&&<p role="status">暂时无法核对操作记录，已暂停发布。请联系管理员。</p>}
      {open&&canPrepareEvidence&&recovery.watermark!==null&&recovery.originalRequests.filter(
        row=>row.outcome==='awaiting_evidence'&&row.evidenceSeq!==undefined,
      ).length>1&&<RecoveryEvidenceBatch
        key={JSON.stringify([overview.accountId,work,recovery.watermark])}
        endpoint={base+'/works/'+encodeURIComponent(work)+'/recovery-evidence-batch'}
        watermark={recovery.watermark}/>}
      {open&&canPrepareEvidence&&recovery.watermark!==null&&(recovery.accountBatchWorks??0)>1&&<RecoveryEvidenceBatch
        key={JSON.stringify([overview.accountId,recovery.watermark,'account'])}
        endpoint={base+'/recovery-evidence-batch'}
        watermark={recovery.watermark} scope="account"/>}
      {recovery.originalRequests.map((row)=>{
        const cancellation=row.kind==='scheduled_cancel'
        const scheduled=cancellation||row.kind==='scheduled'
        const original=scheduled&&items.find(item=>item.operationId===row.operationId&&(
          cancellation ? !item.remoteStop?.cancelRequestId||item.remoteStop.cancelRequestId===row.requestId
            : item.requestId===row.requestId
        ))
        const status=row.outcome==='confirmed'
          ? (cancellation?'已核对取消回执，仍待确认平台是否停止':'原渠道已确认')
          : row.outcome==='not_sent'?'已核实未发出':'等待原渠道证据'
        return <article key={row.kind+row.requestId}>
          <h4>{original && (PLATFORMS.find(p=>p.key===original.platform)?.label || '原平台')+' · '}
            {cancellation?'取消申请':scheduled?'发布排期':'作品制作'}</h4>
          <details><summary>操作编号</summary><p>{row.requestId}{row.operationId&&' · '+row.operationId}</p></details>
          <p>{status}{row.feeCents!==null&&' · 待核金额 '+formatFen(row.feeCents)}</p>
          {original
            ? <a href={original.calendarHref}>查看原排期</a>
            : scheduled&&<p>当前工作区没有对应排期，请按原编号核查。</p>}
          {open&&canPrepareEvidence&&row.outcome==='awaiting_evidence'
            &&recovery.watermark!==null&&row.evidenceSeq!==undefined&&<RecoveryEvidenceForm
            key={JSON.stringify([overview.accountId,work,recovery.watermark,row.evidenceSeq])}
            endpoint={base+'/works/'+encodeURIComponent(work)+'/recovery-evidence'} watermark={recovery.watermark}
            seq={row.evidenceSeq} requestId={row.requestId} cancellation={cancellation}/>}
        </article>
      })}
    </section>}
    {(overview?.jobs||[]).map(job=><section key={job.requestId} data-effect-job={job.requestId}><h4>{job.kind==='cover'?'本机封面制作':'正文制作'} · 步骤版本 {job.generation}</h4>
      <p>{job.reason || jobState[job.state] || '请核对制作记录'}</p>
      <details><summary>操作编号</summary><code>{job.requestId}</code></details>
      {job.kind==='cover'&&['unknown','stopped','stop_requested'].includes(job.state)&&<p>本机停止制作 · {job.ended?'已确认':'未确认'}</p>}
      {job.kind!=='cover'&&job.state==='unknown'&&<p>模型结果待确认，请先查回本次费用。</p>}
      {!writerTransferred&&['running','unknown','stop_requested'].includes(job.state)&&<>
        <button className="btn btn-sm" disabled={pending} onClick={()=>void jobAction(job,'stop')}>停止本次制作</button>{' '}
        <button className="btn btn-sm" disabled={pending} onClick={()=>void jobAction(job,'reconcile')}>查回制作结果</button>
      </>}
    </section>)}
    {overview&&!items.length&&<p>本工作还没有渠道排期。</p>}
    {items.map(row=><article key={row.operationId} id={'effect-schedule-'+row.scheduleId} data-effect={row.operationId}>
      <h4>{PLATFORMS.find(p=>p.key===row.platform)?.label || '原平台'} · {row.mode==='simulation'?'离线模拟 · ':''}{labels[row.state]||'待核实'}</h4>
      <a href={row.calendarHref}>在日历查看</a>
      {row.replacementScheduleId&&<p><a href={items.find(r=>r.scheduleId===row.replacementScheduleId)?.calendarHref}>查看后续排期</a></p>}
      {row.replacesScheduleId&&<p><a href={items.find(r=>r.scheduleId===row.replacesScheduleId)?.calendarHref}>查看原排期</a></p>}
      <details><summary>操作与账单编号</summary>
        <p>操作 {row.operationId} · 请求 {row.requestId} · 版本 {row.versionId}</p>
        {row.billing.bill&&<p>账单 {row.billing.bill}</p>}
      </details>
      <p>费用 {billingLabels[row.billing.status]||row.billing.status} · 预留 {formatFen(row.billing.quote)}
        {row.billing.actual!==null?' · 实记 '+formatFen(row.billing.actual):''}</p>
      {row.reason&&<p>{row.reason}</p>}
      {row.writeBarrier&&<p>此账号已暂停新提交，可继续查回原结果。</p>}
      {row.remoteStop&&<RemoteStopStatus stop={row.remoteStop}/>}
      {row.callbacks.map(e=><p key={e.id}>平台消息 · 已接收 {e.deliveries} 次</p>)}
      {row.adoption&&<p>已采用到当前作品</p>}
      {!writerTransferred&&<div><button className="btn btn-sm" disabled={pending} onClick={()=>void command(row,'reconcile')}>核对结果与账单</button>{' '}
        {row.mode==='simulation'&&<button className="btn btn-sm" disabled={pending} onClick={()=>void command(row,'callback')}>接收模拟平台结果</button>}{' '}
        {['unknown','dispatching','record_pending','accepted'].includes(row.state)&&<button className="btn btn-sm" disabled={pending} onClick={()=>void command(row,'stop')}>请求平台停止</button>}{' '}
        {['draft','published','manual_delivery'].includes(row.state)&&<button className="btn btn-sm" disabled={pending||!!row.adoption} onClick={()=>void command(row,'adopt')}>采用当前交付结果</button>}
      </div>}
    </article>)}
    {message&&<p role="alert">{message}</p>}
  </details>
}
