import { localMoment } from '../lib/localMoment'
import { useEffect, useRef, useState } from 'react'
import { request } from '../lib/api'

export type GapSeed={ id:string;revision:number;gap:string;rework:boolean }
type Source={
  account:string
  inline?:boolean
  correctionOf?:string
  correctionRevision?:number
  versionId?:string
  publicationId?:string
  reportId?:string
  onTrial?:(seed:GapSeed|null)=>void
}
type Preview={
  bindingGeneration:number
  digest:string
  text:string
  subject:string
  gap:string
  purpose:string
  reviewIds?:string[]
  observationId?:string
  eventId?:string
  reportVersion?:number
  workId?:string
  campaignId?:string
  saved?:{ id:string;revision:number;status:string;state:string;end:number;conditions:string;counterexample?:string }
}
function post(data:object) {
  return { method:'POST',headers:{ 'Content-Type':'application/json' },body:JSON.stringify(data) }
}
export default function FeedbackLearning(props:Source){
  return <Learning key={[props.account,props.versionId,props.reportId,props.publicationId].join('/')} {...props}/>
}
function Learning({ account,inline,versionId,publicationId,reportId,onTrial,correctionOf,correctionRevision }:Source){
  const [open,setOpen]=useState(!!inline)
  const [source,setSource]=useState<Preview|null>(null)
  const [notice,setNotice]=useState('')
  const [saving,setSaving]=useState(false)
  const [loading,setLoading]=useState(!!inline)
  const [now,setNow]=useState(Date.now)
  const busy=saving||loading
  const [refresh,reload]=useState(0)
  const [reason,setReason]=useState('')
  const [conditions,setConditions]=useState('')
  const [days,setDays]=useState(7)
  const pending=useRef(new Map<string,string>())
  useEffect(()=>{
    if(!open)return
    let live=true
    request<Preview>('/api/feedback/learning/preview',post({ accountId:account,versionId,publicationId,reportId }))
      .then((data)=>{if(live){setNow(Date.now());setSource(data);setNotice('')}})
      .catch((e)=>{if(live){setSource(null);setNotice(e instanceof Error?e.message:String(e))}})
      .finally(()=>{if(live)setLoading(false)})
    return ()=>{live=false}
  },[open,account,versionId,publicationId,reportId,refresh])
  function refreshSource(){
    setLoading(true);setSource(null);reload(v=>v+1)
  }
  async function apply(action?:'activate'|'withdraw'|'challenge'){
    if(!source||busy)return
    const saved=source.saved
    if(action==='activate'&&saved&&saved.end*1000<=Date.now()){
      setNow(Date.now());setNotice('短期经验已到期，请重新核对依据');return
    }
    const path=action&&saved?'/api/operating-accounts/'+account+'/node-context/memories/'+saved.id:'/api/feedback/learning'
    const payload={ bindingGeneration:source.bindingGeneration,...(action&&saved?{ action,reason,revision:saved.revision }:
      { accountId:account,versionId,publicationId,reportId,conditions,days,sourceDigest:source.digest,correctionOf,correctionRevision }) }
    const signature=JSON.stringify([path,payload])
    const commandId=pending.current.get(signature)??crypto.randomUUID()
    pending.current.set(signature,commandId)
    setSaving(true)
    try{
      await request(path,post({ ...payload,commandId }))
      pending.current.delete(signature)
      setReason('');setSource(null)
      onTrial?.(null)
      refreshSource()
      try {localStorage.setItem('sm_material_rights_change',crypto.randomUUID())} catch { /* The operation is durable. */ }
    }catch(e){
      setNotice((e instanceof Error?e.message:String(e))+'。请刷新核对原记录')
    }finally{setSaving(false)}
  }
  const saved=source?.saved
  const deadline=saved && saved.end*1000
  useEffect(()=>{
    if(!deadline||deadline<=now)return
    const timer=window.setTimeout(()=>setNow(Date.now()),Math.min(2147483647,Math.max(1,deadline-Date.now())))
    return ()=>window.clearTimeout(timer)
  },[deadline,now])
  const title=correctionOf?'复核更正后的依据并重提':versionId?'从审稿返工提炼短期经验':'从本篇反馈提炼短期经验'
  return <section className="fw-learning" aria-label={title}>
    <div className="fw-row">
      {inline?<h3>短期经验</h3>:<button type="button" className="sm-btn" aria-expanded={open} onClick={()=>{if(!open)refreshSource();setOpen(!open)}}>{title}</button>}
      {open&&<button type="button" className="sm-btn sm-btn--ghost" disabled={busy}
        onClick={()=>{onTrial?.(null);refreshSource()}}>重新核对依据</button>}
    </div>
    {open&&<fieldset disabled={busy}><div className="fw-stack">
      {busy&&<p role="status">正在核对依据…</p>}
      {notice&&<p role="status">{notice}</p>}
      {source&&saved?.status!=='forgotten'&&<>
        {correctionOf&&<p>原经验第 {correctionRevision} 版已失效。请按新依据重新确认条件，原提案、审批和试用不会随之恢复。</p>}
        <p className="fw-lead">{source.text}</p>
        <details><summary>查看原始依据</summary>
          {source.observationId&&<p>报告 v{source.reportVersion} · 原事件 {source.eventId} · 观察 {source.observationId} ·{' '}
            <a href={'/api/feedback/reports/'+reportId+'/reproduce'} target="_blank" rel="noreferrer">查看冻结依据与复算</a></p>}
          {!!source.reviewIds?.length&&<p>返工意见编号 {source.reviewIds.join('、')}</p>}
          {versionId&&source.campaignId&&<a href={'#/ideas/campaign/'+source.campaignId+'/'+source.workId+'/'+versionId}>定位原审稿版本</a>}
        </details>
        <div><h4>待核差距</h4><p>{source.gap}</p></div>
        <p>本号{source.purpose==='review'?'审核':'复盘'}阶段可参考。单篇观察只用于提出假设，仍需独立比较。</p>
        {!saved&&<>
          <div className="fw-grid"><label>适用条件 <input className="sm-field" value={conditions} maxLength={400} onChange={e=>setConditions(e.target.value)}/></label>
            <label>候选有效天数 <input className="sm-field" type="number" value={days} min={1} max={30} onChange={e=>setDays(Number(e.target.value))}/></label></div>
          <button type="button" className="sm-btn sm-btn--primary" disabled={!conditions.trim()||!Number.isInteger(days)||days<1||days>30} onClick={()=>void apply()}>登记短期候选</button>
        </>}
      </>}
      {saved&&<><p role="status">{saved.state} · v{saved.revision} · 至 {localMoment(saved.end*1000)}</p>
        <details><summary>经验编号</summary><p>{saved.id}</p></details>
        {saved.counterexample&&<p>反例依据 · {saved.counterexample}</p>}
        {saved.conditions&&<p>适用条件 · {saved.conditions}</p>}
        {['candidate','active','suspended'].includes(saved.status)&&<>
          <label>决定依据 <input className="sm-field" value={reason} maxLength={300} onChange={e=>setReason(e.target.value)}/></label>
          {saved.status==='active'&&<button type="button" className="sm-btn" disabled={!reason.trim()} onClick={()=>void apply('challenge')}>登记反例并隔离</button>}
          {['candidate','suspended'].includes(saved.status)&&<button type="button" className="sm-btn" disabled={!reason.trim()||saved.end*1000<=now} onClick={()=>void apply('activate')}>确认仅作本号短期参考</button>}
          <button type="button" className="sm-btn" disabled={!reason.trim()} onClick={()=>void apply('withdraw')}>撤回经验</button>
        </>}
        {onTrial&&source?.workId&&saved.state==='已生效'&&<button type="button" className="sm-btn" onClick={()=>onTrial({
          id:saved.id,revision:saved.revision,gap:source.gap,rework:(source.reviewIds?.length??0)>1,
        })}>带入独立比较</button>}
        <p><a href="#/profile">画像</a> → 节点有效上下文 → 本号经验与纠错，可按经验编号查回。</p>
      </>}
    </div></fieldset>}
  </section>
}
