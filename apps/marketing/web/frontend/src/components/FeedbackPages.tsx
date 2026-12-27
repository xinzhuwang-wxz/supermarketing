import { formatFen } from '../lib/money'
import { useEffect, useState } from 'react'
import { request } from '../lib/api'
import { amount, localTime } from './insightMetrics'

type Publication = {
  publicationId:string
  actualTitle:string
  source:string
  bindingGeneration?:number
  publishedAt?:string
  simulatedAt?:string
}
type Reading = { value:number|null; missingReason?:string; revision:number; eventId:string }
type Group = {
  group:string
  title:string
  spec:{ publicationId:string;windowStart:string;windowEnd:string }
  readings:Record<string,Reading>
}
type Frozen = { study:string;revision:number;hypothesis:string;basis:string;groups:Group[];at:string }
type Receipt = {
  cursor:number
  received:string
  parsed?:string
  merged?:string
  booked?:string
  result:{ event:string;value:number|null;duplicate:boolean }[]
}
type Data = { stream:string;spec:{ operationId:string;windowStart:string;windowEnd:string };pages:Receipt[];frozen:Frozen[] }
type Write = (path:string,body:Record<string,unknown>)=>Promise<boolean|undefined>

function ratio(count?:number|null,base?:number|null,roi=false) {
  return count==null||base==null?'缺报':base===0?'分母为零':amount((count/base-(roi?1:0))*100)+'%'
}

function Snapshot({ item, repeat }:{ item:Frozen;repeat:()=>void }) {
  const [filter,setFilter]=useState('')
  const maximum=Math.max(0,...item.groups.map(g=>g.readings.plays?.value??0))
  const covered=item.groups.filter(g=>g.readings.plays?.value!=null).length
  return <details>
    <summary>{item.hypothesis} · v{item.revision} · {item.basis==='simulation'?'演练':'观察'} · {localTime(item.at)}</summary>
    <p>全组播放覆盖 {covered}/{item.groups.length}</p>
    <label>展示组别<select className="sm-field" value={filter} onChange={e=>setFilter(e.target.value)}>
      <option value="">全部</option><option>甲</option><option>乙</option>
    </select></label>
    {item.groups.filter(g=>!filter||g.group===filter).map((g)=>{
      const r=g.readings
      return <article key={g.group}>
        <h4>{g.group} · <a href={'#/improvements/publication/'+g.spec.publicationId}>{g.title}</a></h4>
        <p>{localTime(g.spec.windowStart)} 至 {localTime(g.spec.windowEnd)}</p>
        {r.plays?.value!=null&&maximum>0&&<meter className="fw-plays" min={0} max={maximum}
          value={r.plays.value} aria-label={g.group+'组播放量'}/>}
        <p>播放 {amount(r.plays?.value)} · 收藏 {amount(r.saves?.value)} · 收藏率 {ratio(r.saves?.value,r.plays?.value)}</p>
        <p>成本 {formatFen(r.cost_fen?.value)} · 收入 {formatFen(r.revenue_fen?.value)} · ROI {ratio(
          r.revenue_fen?.value,r.cost_fen?.value,true)}</p>
        <details><summary>查看读数来源</summary>
          {Object.values(r).map(v=><p key={v.eventId}>{v.eventId} · v{v.revision} {v.missingReason}</p>)}
        </details>
      </article>
    })}
    <button type="button" className="sm-btn" onClick={repeat}>按原分组采纳最新读数</button>
  </details>
}

export default function FeedbackPages({ accountId,generation,pub,works,write,busy }:{
  accountId:string
  generation:number
  pub:Publication
  works:Publication[]
  write:Write
  busy:boolean
}) {
  const [open,setOpen]=useState(false)
  const [hours,setHours]=useState(24)
  const [data,setData]=useState<Data>()
  const [error,setError]=useState('')
  const publicationId=pub.publicationId
  const input={ accountId,generation,publicationId,hours }
  useEffect(()=>{
    if(!open)return
    let live=true
    const params=new URLSearchParams({ accountId,generation:String(generation),publicationId,hours:String(hours) })
    request<Data>('/api/feedback/pages?'+params).then((d)=>{if(live){setData(d);setError('')}})
      .catch((e)=>{if(live)setError(String(e))})
    return ()=>{live=false}
  },[accountId,generation,publicationId,hours,open,works])
  const peers=works.filter(w=>w.bindingGeneration===generation&&w.publicationId!==publicationId&&(w.simulatedAt||w.publishedAt))
  function step(cursor:number,action:string){
    void write('/pages',{ ...input,cursor,action,stream:data?.stream })
  }
  return <details onToggle={e=>setOpen(e.currentTarget.open)}>
    <summary>分页收件与分组复盘</summary>
    <fieldset className="fw-stack" disabled={busy}>
      <label>发表后窗口<select className="sm-field" value={hours} onChange={(e)=>{setData(undefined);setHours(Number(e.target.value))}}>
        {[24,48,72].map(n=><option key={n} value={n}>{n} 小时</option>)}</select></label>
      {error?<p role="alert">{error}</p>:!data?<p>读取中…</p>:<>
        <p>{localTime(data.spec.windowStart)} 至 {localTime(data.spec.windowEnd)}</p>
        <details><summary>本机演练接收 · 下页 {data.pages.length+1}</summary>
          <p>按页接收本号的演练数据。</p>
          <button type="button" className="sm-btn" onClick={()=>step(data.pages.length+1,'receive')}>接收第 {data.pages.length+1} 页</button>
          {data.pages.map(page=><article key={page.cursor}>
            <h4>第 {page.cursor} 页 · {page.booked?'已入账':page.merged?'已归并':page.parsed?'已解析':'已接收'}</h4>
            <p>收件 {localTime(page.received)} {page.parsed&&' · 解析 '+localTime(page.parsed)} {page.merged&&' · 归并 '+localTime(page.merged)} {page.booked&&' · 入账 '+localTime(page.booked)}</p>
            {page.result.map(r=><p key={r.event}>读数 {amount(r.value)} {r.duplicate?'已去重':''}</p>)}
            <div className="sm-actions">
              {!page.booked&&<button type="button" className="sm-btn" onClick={()=>step(page.cursor,!page.parsed?'parse':!page.merged?'merge':'book')}>
                {!page.parsed?'解析本页':!page.merged?'归并本页':'本页入账'}</button>}
              <button type="button" className="sm-btn" onClick={()=>step(page.cursor,'receive')}>复核原页</button>
            </div>
          </article>)}
        </details>
        {peers.length>0?<form onSubmit={(e)=>{
          e.preventDefault()
          void write('/comparison',{ ...input,...Object.fromEntries(new FormData(e.currentTarget)) })
        }}>
          <p>甲组为当前作品，各组按各自发表时刻起算。自然发表仅作探索性比较。</p>
          <label>乙组作品<select className="sm-field" name="other">{peers.map(w=><option key={w.publicationId} value={w.publicationId}>{w.actualTitle}</option>)}</select></label>
          <label>数据口径<select name="basis" className="sm-field">{pub.source!=='simulation'&&<option value="observed">作品观察</option>}<option value="simulation">本机演练</option></select></label>
          <label>比较假设<input name="hypothesis" className="sm-field" required maxLength={240}/></label>
          <button className="sm-btn">冻结两组读数</button>
        </form>:<p>再登记一件有发表时间的作品可作分组比较。</p>}
        {data.frozen.map(item=><Snapshot key={item.study+item.revision} item={item}
          repeat={()=>void write('/comparison',{ ...input,other:item.groups[1].spec.publicationId,hypothesis:item.hypothesis,basis:item.basis,previous:item.study })}/>)}
      </>}
    </fieldset>
  </details>
}
