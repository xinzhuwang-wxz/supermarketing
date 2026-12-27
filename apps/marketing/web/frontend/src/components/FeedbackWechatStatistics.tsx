import { useEffect, useState } from 'react'
import { request } from '../lib/api'
import { amount } from './insightMetrics'
import './FeedbackWechatStatistics.css'

type Reading = {
  workId:string
  total_read_uv:number
  ref_date:string
  begin_timestamp:number
  end_timestamp:number
  source:string
  pages:number
  trendDate:string|null
}
type Result = {
  requestId:string
  start:string
  end:string
  requestedAt:string
  observedAt:string|null
  state:'observed'|'reused'|'failed'|'running'|'unknown'
  error:string|null
  observationId:string|null
  revision:number|null
  reading:Reading|null
  responseDigest:string|null
}
type Report = {
  accountId:string
  bindingGeneration:number
  publicationId:string
  start:string
  end:string
  days:number
  items:Result[]
  blockedReason:string
  maxPages:number
  timeoutSeconds:number
  policy:{ reconcile?:string }
  reuseSeconds:number
}
type Props = { account:string;generation:number;publication:string }
const stamp=(instant:string|number)=>new Date(instant).toLocaleString('zh-CN',{ timeZone:'Asia/Shanghai',hour12:false })
const states={ observed:'已读取',reused:'复用',failed:'未取得',running:'查询中',unknown:'待核对' }

export default function FeedbackWechatStatistics({ account,generation,publication }:Props){
  const [days,setDays]=useState(7)
  const [view,setView]=useState<Report>()
  const [epoch,refresh]=useState(0)
  const [loading,setLoading]=useState(true)
  const [busy,setBusy]=useState(false)
  const [error,setError]=useState('')
  const [notice,setNotice]=useState('')
  const path='/api/feedback/publications/'+encodeURIComponent(publication)+'/wechat-statistics'
  function reload(){
    setLoading(true)
    setError('')
    refresh(n=>n+1)
  }
  useEffect(()=>{
    const controller=new AbortController()
    const params=new URLSearchParams({ accountId:account,bindingGeneration:String(generation),days:String(days) })
    request<Report>(path+'?'+params,{ signal:controller.signal }).then((result)=>{
      if(controller.signal.aborted)return
      if(result.publicationId!==publication||result.accountId!==account||result.bindingGeneration!==generation||result.days!==days)
        throw Error('账号或作品已变化，请重新打开原作品')
      setView(result)
    }).catch((cause)=>{
      if(!controller.signal.aborted){setView(undefined);setError(cause instanceof Error?cause.message:'读取本地结果失败')}
    }).finally(()=>{if(!controller.signal.aborted)setLoading(false)})
    return ()=>controller.abort()
  },[path,account,generation,publication,days,epoch])
  const active=view?.days===days?view:undefined
  const rows=active?.items??[]
  const running=rows.some(item=>item.state==='running')
  useEffect(()=>{
    if(!running||loading||busy)return
    const timer=window.setTimeout(()=>refresh(n=>n+1),3000)
    return ()=>window.clearTimeout(timer)
  },[active,running,loading,busy])
  const recent=rows.find(item=>item.start===active?.start&&item.end===active?.end&&item.reading)
  const pending=loading||busy||running
  async function query(force=false){
    if(!active||pending||active.blockedReason)return
    const requestId=crypto.randomUUID()
    setBusy(true);setNotice('')
    try {
      const result=await request<Result>(path,{ method:'POST',headers:{ 'Content-Type':'application/json' },
        body:JSON.stringify({ accountId:account,bindingGeneration:generation,days,requestId,refresh:force }) })
      if(result.requestId!==requestId)throw Error('请求编号不一致')
      setNotice(result.error??(result.state==='reused'?'沿用一分钟内的查询，未访问平台。':result.state==='observed'?'本次报表已保存。':'请刷新本地结果查看查询进度。'))
    } catch(cause) {
      setNotice((cause instanceof Error?cause.message:'暂时无法确认结果')+'。请先查回本地记录，勿重复查询。原请求 '+requestId)
    } finally {setBusy(false);reload()}
  }
  return <section className="fw-stack fw-uv" aria-label="公众号阅读人数">
    <div className="fw-row">
      <h3>公众号阅读人数 <span className="fw-tag">UV</span></h3>
      <button type="button" className="sm-btn sm-btn--ghost" disabled={busy||loading} onClick={()=>{setNotice('');reload()}}>刷新本地结果</button>
    </div>
    <div className="fw-row">
      <div>
        <strong>{recent?.reading?amount(recent.reading.total_read_uv)+' 人':'暂无读数'}</strong>
        {active&&<p>{active.start} 至 {active.end} · 北京时间</p>}
        {recent?.observedAt&&<p>最近成功读取 {stamp(recent.observedAt)} · 数据覆盖待确认</p>}
      </div>
      <div className="sm-actions">
        <label>已结束自然日<select className="sm-field" value={days} disabled={busy} onChange={(e)=>{
          setDays(Number(e.target.value));setNotice('');reload()
        }}>{Array.from({ length:31 },(_,i)=><option key={i+1} value={i+1}>最近 {i+1} 天</option>)}</select></label>
        <button type="button" className="sm-btn sm-btn--primary" disabled={!active||pending||!!active.blockedReason} onClick={()=>query(!!recent)}>
          {busy||running?'查询中…':recent?'重新读取平台报表':'读取本篇平台报表'}</button>
      </div>
    </div>
    {loading&&<p role="status">正在查回本地记录…</p>}
    {error&&<p role="alert">{error}</p>}
    {active?.blockedReason&&<p role="alert">{active.blockedReason}</p>}
    {notice&&<p role="status">{notice}</p>}
    {!notice&&rows[0]?.error&&<p>最近一次查询 · {rows[0].error}</p>}
    {active&&<p>每次最多 {active.maxPages} 页 · 平台未提供费用。{active.policy.reconcile}</p>}
    <p>来源为公众号后台单篇报表。跨日去重方式和末日覆盖未知，人数单列，不计入阅读次数或曝光量。</p>
    {active&&<details><summary>查询记录与口径 · 最近 {rows.length} 次</summary>
      <p>仅点击读取时访问平台。每次最多 {active.maxPages} 页、{active.timeoutSeconds} 秒，相同查询 {active.reuseSeconds} 秒内可复用，点击重新读取会再次访问平台。所有时间为北京时间。</p>
      {rows.map(row=><article key={row.requestId}>
        <div className="fw-row"><span>{row.start} 至 {row.end}</span>
          <span>{row.reading?amount(row.reading.total_read_uv)+' 人 · v'+row.revision:states[row.state]}</span></div>
        <p>请求 {stamp(row.requestedAt)}</p>
        {row.error&&<p>{row.error}</p>}
        {row.reading&&<>
          <p>平台实际范围 {stamp(row.reading.begin_timestamp*1000)} 至 {stamp(row.reading.end_timestamp*1000)}</p>
          <p>平台参考日 {row.reading.ref_date} · 共 {row.reading.pages} 页</p>
          <p>{row.requestId!==row.observationId?'沿用原读数':'读数凭据'} · 读取于 {stamp(row.observedAt!)}</p>
          <details><summary>操作记录</summary>
            <p>请求 {row.requestId} · 读数 {row.observationId}</p>
            <p>校验值 {row.responseDigest}</p>
          </details>
        </>}
      </article>)}
    </details>}
  </section>
}
