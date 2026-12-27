import { useCallback, useEffect, useRef, useState } from 'react'
import { onAccountSelectionChange, request } from '../lib/api'
import { calendarScheduleHref } from '../lib/calendarNavigation'
import { billingLabels, type EffectBilling } from '../lib/effectBilling'
import RemoteStopStatus, { type RemoteStop } from './RemoteStopStatus'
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
const labels:Record<string,string>={ scheduled:'已排期',dispatching:'发出中',paused:'暂停',missed:'错过窗口',unknown:'结果未知',record_pending:'回执已取得，本地待补记',not_sent:'发出前中断',
  draft:'已存草稿',accepted:'已受理',published:'已发表',awaiting_handoff:'待人工交接',manual_delivery:'已人工交付',
  superseded:'已改期',withdrawn:'已撤回' }

export default function WorkEffectRecovery({ work }:{ work:string }) {
  const [selection,setSelection]=useState(0)
  useEffect(()=>{
    const reset=()=>setSelection(current=>current+1)
    const stopSelection = onAccountSelectionChange(reset)
    return ()=>{
      stopSelection()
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
  return <details className="work-effects" onToggle={e=>{
    if(e.target!==e.currentTarget)return
    setOpen(e.currentTarget.open)
    if(e.currentTarget.open)void load()
  }}><summary>原作业、回执与费用</summary>
    <button type="button" className="btn btn-sm" disabled={pending} onClick={()=>{setMessage('');void load()}}>刷新渠道原作业</button>
    {snapshot.status==='loading'&&<p role="status">正在读取渠道原作业…</p>}
    {snapshot.status==='unavailable'&&<p role="alert">渠道原作业状态未确认，请刷新重试。</p>}
    {recovery&&<section aria-label="备份恢复对账">
      <h4>{recovery.watermark===null?'备份恢复对账':'共同恢复水位 '+recovery.watermark}</h4>
      {recovery.phase==='source_sealed'&&<p role="status">源端已封存，外发保持暂停。</p>}
      {writerTransferred&&<p role="status">当前实例不再持有外发写权。请在接管实例核查原操作。</p>}
      {recovery.phase==='released'&&<p role="status">恢复对账已释放，后续执行仍需核对当前授权和排期。</p>}
      {recovery.phase==='target_frozen'&&<p role="status">{pendingEvidence
        ? '外发已暂停，等待原请求对账。'
        : '当前作品没有待核原请求，外发仍处于恢复冻结。'}</p>}
      {recovery.phase===undefined&&recovery.frozen&&!recovery.journalUnavailable&&
        <p role="status">外发已暂停，等待原请求对账。</p>}
      {recovery.journalUnavailable&&<p role="status">独立操作日志暂不可读。外发保持暂停，请联系管理员核对日志与原回执。</p>}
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
          ? (cancellation?'已核对原取消回执，远端停止仍未确认':'原渠道已确认')
          : row.outcome==='not_sent'?'已核实未发出':'等待原渠道证据'
        return <article key={row.kind+row.requestId}>
          <p>{cancellation?'原取消请求':'原请求'} {row.requestId}{row.operationId&&' · 原操作 '+row.operationId}
            {row.generation!==null&&' · 代次 '+row.generation}</p>
          <p>{status}{row.feeCents!==null&&' · 原费用义务 '+row.feeCents+' 分'}</p>
          {original
            ? <a href={original.calendarHref}>查看原排期</a>
            : scheduled&&<p>当前副本没有对应的原排期，可按原请求编号核查独立记录。</p>}
          {open&&canPrepareEvidence&&row.outcome==='awaiting_evidence'
            &&recovery.watermark!==null&&row.evidenceSeq!==undefined&&<RecoveryEvidenceForm
            key={JSON.stringify([overview.accountId,work,recovery.watermark,row.evidenceSeq])}
            endpoint={base+'/works/'+encodeURIComponent(work)+'/recovery-evidence'} watermark={recovery.watermark}
            seq={row.evidenceSeq} requestId={row.requestId} cancellation={cancellation}/>}
        </article>
      })}
    </section>}
    {(overview?.jobs||[]).map(job=><section key={job.requestId} data-effect-job={job.requestId}><h4>{job.node} · {job.kind==='cover'?'本地进程作业':'模型作业'}</h4>
      <p>原请求 {job.requestId} · 代次 {job.generation} · {job.reason||job.state}</p>
      {job.kind==='cover'&&['unknown','stopped','stop_requested'].includes(job.state)&&<p>本地进程树停止 · {job.ended?'已确认':'未确认'}</p>}
      {job.kind!=='cover'&&job.state==='unknown'&&<p>远端作业结果未知，费用待原回执核对。</p>}
      {!writerTransferred&&['running','unknown','stop_requested'].includes(job.state)&&<>
        <button className="btn btn-sm" disabled={pending} onClick={()=>void jobAction(job,'stop')}>请求停止本代作业</button>{' '}
        <button className="btn btn-sm" disabled={pending} onClick={()=>void jobAction(job,'reconcile')}>核查本代执行器</button>
      </>}
    </section>)}
    {overview&&!items.length&&<p>本工作还没有渠道排期。</p>}
    {items.map(row=><article key={row.operationId} id={'effect-schedule-'+row.scheduleId} data-effect={row.operationId}>
      <h4>{row.platform} · {row.mode==='simulation'?'离线模拟 · ':''}{labels[row.state]||row.state}</h4>
      <p>原操作 {row.operationId} · 原请求 {row.requestId} · <a href={row.calendarHref}>在日历查看</a></p>
      {row.replacementScheduleId&&<p>新排期 <a href={'#effect-schedule-'+row.replacementScheduleId}>{row.replacementScheduleId}</a></p>}
      {row.replacesScheduleId&&<p>原排期 <a href={'#effect-schedule-'+row.replacesScheduleId}>{row.replacesScheduleId}</a></p>}
      <p>绑定 {row.subject||'未绑定'} · 代次 {row.generation} · 版本 {row.versionId}</p>
      <p>费用 {billingLabels[row.billing.status]||row.billing.status} · 预留 {row.billing.quote} 分{row.billing.actual!==null?' · 实记 '+row.billing.actual+' 分':''}</p>
      {row.billing.bill&&<p>账单 {row.billing.bill}</p>}
      {row.reason&&<p>{row.reason}</p>}
      {row.writeBarrier&&<p>同目标新写入已暂停；可继续核查原操作。</p>}
      {row.remoteStop&&<RemoteStopStatus stop={row.remoteStop}/>}
      {row.callbacks.map(e=><p key={e.id}>渠道事件 {e.id} · 已接收 {e.deliveries} 次</p>)}
      {row.adoption&&<p>已采用到当前作品 · {row.adoption.version}</p>}
      {!writerTransferred&&<div><button className="btn btn-sm" disabled={pending} onClick={()=>void command(row,'reconcile')}>核查原作业与账单</button>{' '}
        {row.mode==='simulation'&&<button className="btn btn-sm" disabled={pending} onClick={()=>void command(row,'callback')}>接收原渠道回调</button>}{' '}
        {['unknown','dispatching','record_pending','accepted'].includes(row.state)&&<button className="btn btn-sm" disabled={pending} onClick={()=>void command(row,'stop')}>请求停止远端作业</button>}{' '}
        {['draft','published','manual_delivery'].includes(row.state)&&<button className="btn btn-sm" disabled={pending||!!row.adoption} onClick={()=>void command(row,'adopt')}>采用当前交付结果</button>}
      </div>}
    </article>)}
    {message&&<p role="alert">{message}</p>}
  </details>
}
