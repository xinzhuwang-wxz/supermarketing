import FeedbackReconciliation, { type Queue, type QueueActions } from './FeedbackReconciliation'
import { formText } from '../lib/inputText'
import { useEffect, useState } from 'react'
import { request } from '../lib/api'
import { readinessHint } from './feedbackReadiness'
import type { Readiness } from './AnalyticsReadiness'
import { amount, localTime } from './insightMetrics'
import { useFeedbackPage } from './useFeedbackPage'

type Result = {
  error?: string
  correction?: string
  publicationId?: string
  reportIds?: string[]
  conflicts?: { metric:string; before:number; after:number; event:string }[]
}
type Receipt = {
  receiptId:string
  producer:string
  sourceEventId:string
  receivedAt:string
  observedAt:string
  responseDigest:string
  schema:number
  simulation:boolean
  status:string
  attempt:number
  history:{ seq:number;at:string;status:string;error?:string }[]
  counts:Record<string,number|null>|null
  result:Result
}
type Inbox = {
  reconciliation:Queue
  accountId:string
  bindingGeneration:number
  items:Receipt[]
  policy:{ activeRead:boolean;version?:number;feedbackMode?:string;measurement?:string;reconcile?:string }
}
const labels:Record<string,string>={ followers:'粉丝',likes:'获赞',posts:'作品' }
const states:Record<string,string>={ pending:'待处理',done:'已入账',failed:'处理失败',conflict:'数值待核对' }

export default function FeedbackInbox({ accountId,generation,manual,refresh,report,openWork,saveReading,scope,epoch }:QueueActions & {
  epoch:number
  accountId:string
  generation:number
  manual:()=>void
  refresh:()=>void
  report:(id:string)=>void
}) {
  const [data,setData]=useState<Inbox>()
  const [ready,setReady]=useState<Readiness>()
  const [loading,setLoading]=useState(true)
  const [message,setMessage]=useState('')
  const [error,setError]=useState('')
  const [revision,reload]=useState(0)
  const [todo,setTodo]=useState(false)
  const [busy,setBusy]=useState(false)
  function reloadInbox(){
    setLoading(true)
    setReady(undefined)
    reload(n=>n+1)
  }
  const path='/api/operating-accounts/'+encodeURIComponent(accountId)
  useEffect(()=>{
    const controller=new AbortController()
    const { signal }=controller
    Promise.all([
      request<Inbox>('/api/feedback/inbox?accountId='+encodeURIComponent(accountId)+'&generation='+generation,{ signal }),
      request<Readiness>(path+'/analytics-readiness?generation='+generation,{ signal }).catch(()=>undefined),
    ]).then(([view,check])=>{
      if(signal.aborted)return
      if(view.accountId!==accountId||view.bindingGeneration!==generation)throw Error('请切回原账号查看接收记录')
      setData(view)
      if(check?.accountId===accountId&&check.generation===generation)setReady(check)
    }).catch((e)=>{if(!signal.aborted){setError(e.message);setData(undefined)}})
      .finally(()=>{if(!signal.aborted)setLoading(false)})
    return ()=>controller.abort()
  },[accountId,generation,path,revision,epoch])
  useEffect(()=>{
    const queue=data?.reconciliation
    if(!queue||busy||loading||error)return
    const next=queue.items.find(item=>item.state==='scheduled')
    if(!next)return
    const delay=Date.parse(next.windowEnd)-Date.parse(queue.asOf)+100
    const timer=window.setTimeout(()=>reload(n=>n+1),Math.min(2147483647,Math.max(1000,delay)))
    return ()=>window.clearTimeout(timer)
  },[data,loading,busy,error])
  const pending=data?.items.filter(row=>row.status!=='done')||[]
  const { rows,pager,resetPage }=useFeedbackPage(todo?pending:data?.items||[])
  async function run(row?:Receipt,reason?:string) {
    if(busy||loading)return
    setError('');setMessage('');setBusy(true)
    try {
      if(!row){
        if(ready?.status!=='ready')return
        await request(path+'/analytics?generation='+generation)
        setMessage('统计已接收。核对采集时点和数值后，再计入账号报告。')
      }else{
        const result=await request<Result>('/api/feedback/inbox/process',{
          method:'POST',headers:{ 'Content-Type':'application/json' },
          body:JSON.stringify({ accountId,bindingGeneration:generation,receiptId:row.receiptId,
            correction:row.result.correction||'',reason:reason||'' }),
        })
        setMessage(result.conflicts?'同一时点已有不同读数，请核对后决定是否更正。':'已完成本地对账，原始记录保留。')
        if(!result.conflicts)refresh()
      }
    }catch(cause){setError(cause instanceof Error?cause.message:'无法确认处理结果，请刷新原记录')}
    finally{setBusy(false);reloadInbox()}
  }
  const policy=data?.policy
  const mode=policy?.feedbackMode
  const canRead=ready?.status==='ready'&&(ready.mode==='simulation'||policy?.activeRead)
  return <section className="fw-stack fw-inbox" aria-label="采集对账">
    <div className="fw-row"><h3>作品窗口</h3>
      <div className="sm-actions">
        <button type="button" className="sm-btn" disabled={busy} onClick={manual}>人工导入</button>
        <button type="button" className="sm-btn sm-btn--ghost" disabled={busy||loading} onClick={()=>{setError('');reloadInbox()}}>刷新接收记录</button>
      </div>
    </div>
    {loading&&<p role="status">正在核对接收记录…</p>}
    {error&&<p role="alert">{error}</p>}{message&&<p role="status">{message}</p>}
    {data?.reconciliation&&<fieldset disabled={loading||busy}>
      <FeedbackReconciliation scope={scope} queue={data.reconciliation} openWork={openWork} saveReading={saveReading}/>
    </fieldset>}
    <details className="fq-receipts">
      <summary>平台采集与接收记录 · 已接收 {data?.items.length??0} · 待处理 {pending.length}</summary>
      <div className="fw-stack">
        <p>{mode?'账号包偏好 · '+mode:'未设置采集偏好'} · <a href="#/profile?package=delivery">查看反馈设置</a></p>
        {policy&&(policy.measurement||policy.reconcile)&&<details><summary>窗口与对账约定</summary>
          <p>{policy.measurement}</p><p>{policy.reconcile}</p></details>}
        <p>{ready&&(canRead||ready.status==='blocked')?readinessHint(ready):'本页未启用平台主动读取，请使用人工导入。'}</p>
        {canRead&&<button type="button" className="sm-btn sm-btn--primary" disabled={busy||loading} onClick={()=>run()}>
          {ready.mode==='simulation'?'读取演练数据':'读取本号平台统计'}</button>}
        <p>账号总量按采集时点单列。本地对账不会再次访问平台。</p>
        {data&&<>
          <div className="fw-row">
            <label><input type="checkbox" checked={todo} onChange={(e)=>{setTodo(e.target.checked);resetPage()}}/>只看待处理</label></div>
          {pager}
          {!rows.length&&<p>{todo?'没有待处理事件。':'当前绑定暂无已验证的接收记录。'}</p>}
          {rows.map(item=><article key={item.receiptId} className="fw-stack">
            <div className="fw-row"><h4>{item.simulation?'本地演练':item.counts?'平台统计':'已核实发表回执'} · {localTime(item.observedAt)}</h4>
              <span>{states[item.status]}</span></div>
            {item.counts&&<p>{Object.entries(item.counts).map(([k,v])=>labels[k]+' '+amount(v)).join(' · ')}</p>}
            <details><summary>接收依据 · {localTime(item.receivedAt)}</summary>
              <p>处理 {item.attempt} 次</p>
              <p>来源事件 {item.sourceEventId}</p><p>接收编号 {item.receiptId}</p><p>内容摘要 {item.responseDigest}</p>
              <p>来源未提供独立发生时刻，以上为观察和接收时间。</p>
              {item.history.map(event=><p
                key={event.seq}>第 {event.seq} 次 · {localTime(event.at)} · {states[event.status]} {event.error}</p>)}
            </details>
            {item.result.error&&<p role="alert">{item.result.error}</p>}
            {item.result.conflicts?<form onSubmit={(event)=>{event.preventDefault();void run(item,formText(new FormData(event.currentTarget),'reason'))}}>
              {item.result.conflicts.map(c=><p key={c.metric}>{labels[c.metric.replace('point_','')]} · 原值 {amount(c.before)} → 新值 {amount(c.after)}</p>)}
              <label>更正依据<input name="reason" className="sm-field" required maxLength={500}/></label>
              <button disabled={busy||loading} className="sm-btn">确认更正并重算</button>
            </form>:item.status!=='done'&&<button disabled={busy||loading} type="button" className="sm-btn" onClick={()=>run(item)}>
              {item.status==='failed'?'重试本地处理':'核对并入账'}</button>}
            {item.result.publicationId&&<a href={'#/improvements/publication/'+item.result.publicationId}>打开原作品</a>}
            {!!item.result.reportIds?.length&&<div className="sm-actions">{item.result.reportIds.map((id,index)=>
              <button key={id} className="sm-btn" disabled={busy} onClick={()=>report(id)}>报告 {index+1}</button>)}</div>}
          </article>)}
        </>}
      </div>
    </details>
  </section>
}
