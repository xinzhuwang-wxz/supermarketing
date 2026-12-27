import { YuanInput } from './YuanInput'
import { formatFen, parseYuan } from '../lib/money'
import { useEffect, useState, type FormEvent } from 'react'
import { request } from '../lib/api'
import { chatScope } from '../lib/store'
import { amount, localTime } from './insightMetrics'

type Entry = {
  digest:string
  title:string
  link:string
  basis:string
  operationId:string|null
  publicationId:string
  published:string
  start:string
  end:string
  readings:Record<string,{ event:string;value:number|null;revision:number }>
  samples?:{ id:string;content:string }[]
}
type Artifact = {
  id:string
  at:string
  entry:Entry
  request:{ skill:string;ad?:number;labor?:number;production?:number;proof:string }
  result:{
    summary?:{ avg_score:number }
    total?:number
    month?:string
    account_snapshot?:{ post_count:number;avg_engagement_rate_pct?:number }
    metrics?:{ roi_pct:number;revenue:number;total_cost:number }
  }|string
}
type Ledger = { accountId:string;generation:number;entries:Entry[];results:Artifact[] }
const sources=['skill-publish-log','skill-data-tracker','skill-post-scorer','skill-comment-insights','skill-social-performance-review','roi-calculator']
const names:Record<string,string>={ plays:'播放',views:'阅读',impressions:'曝光',work_likes:'点赞',saves:'收藏',cost_fen:'成本',revenue_fen:'收入' }
const path='/api/feedback/skill-results'

function Result({ item,current }:{ item:Artifact;current:boolean }) {
  const r=item.result
  const req=item.request
  return <article>
    <p>{current?'本窗结果':'历史输入'} · {localTime(item.at)}</p>
    {typeof r==='string'?<p>播放量 · {amount(item.entry.readings.plays.value)}</p>:<>
      {r.summary&&<p>互动分 {amount(r.summary.avg_score)} · 点赞 + 评论 × 3</p>}
      {r.total!=null&&<p>已复核评论 {r.total} 条</p>}
      {r.account_snapshot&&<p>{r.month} · 纳入 {r.account_snapshot.post_count} 件 · 平均互动率 {r.account_snapshot.avg_engagement_rate_pct==null?'缺失':amount(r.account_snapshot.avg_engagement_rate_pct)+'%'}</p>}
      {r.metrics&&<p>投放 {formatFen(req.ad)} + 制作 {formatFen(req.production)} + 人工 {formatFen(req.labor)} · 成本 {amount(
        r.metrics.total_cost)} 元 · 收入 {amount(r.metrics.revenue)} 元 · ROI {amount(r.metrics.roi_pct)}%</p>}
    </>}
    <details><summary>查看计算记录与原始数据</summary>
      {req.skill==='roi-calculator'&&<p>原始记录中收支及费用分项以分保存，计算结果中的成本、收入以元表示。</p>}
      <pre style={{ whiteSpace:'pre-wrap',overflowWrap:'anywhere' }}>{JSON.stringify(item,null,2)}</pre>
      <a download={req.skill+'-'+item.id.slice(0,10)+'.json'} href={'data:application/json;charset=utf-8,'+encodeURIComponent(JSON.stringify(item,null,2))}>下载结果与依据</a>
    </details>
  </article>
}

export default function FeedbackSkill({ skill,scope }:{ skill:string;scope:string }) {
  const [open,setOpen]=useState(false)
  const [busy,setBusy]=useState(false)
  const [ledger,setLedger]=useState<Ledger>()
  const [error,setError]=useState('')
  const [choice,setChoice]=useState('')
  const [tick,setTick]=useState(0)
  const [notice,setNotice]=useState('')
  useEffect(()=>{
    if(!open)return
    let live=true
    request<Ledger>(path+'?skill='+skill).then((d)=>{
      if(!live)return
      if(chatScope(d.accountId,d.generation)!==scope)throw new Error('账号已变化，请重新打开技能')
      setLedger(d);setError('')
    }).catch((e)=>{if(live){setError(String(e));setLedger(undefined)}})
    return ()=>{live=false}
  },[skill,scope,open,tick])
  if(!sources.includes(skill)||scope==='local')return null
  const entry=ledger?.entries.find(e=>e.digest===choice)??ledger?.entries[0]
  const monthly=skill==='skill-social-performance-review'
  const insights=skill==='skill-comment-insights'
  const score=skill==='skill-post-scorer'
  const cost=skill==='roi-calculator'
  async function calculate(e:FormEvent<HTMLFormElement>){
    e.preventDefault()
    if(!ledger||!entry||busy)return
    const values=new FormData(e.currentTarget)
    const labels=Object.fromEntries((entry.samples??[]).map(s=>[s.id,values.get(s.id)]))
    const counts=Object.fromEntries(['comments','shares','ad','production','labor'].filter(key=>values.get(key))
      .map(key=>[key,cost?parseYuan(String(values.get(key)),1e15):Number(values.get(key))]))
    setBusy(true);setError('');setNotice('')
    try{
      const item=await request<Artifact>(path,{ method:'POST',headers:{ 'Content-Type':'application/json' },
        body:JSON.stringify({ accountId:ledger.accountId,generation:ledger.generation,digest:entry.digest,skill,labels,
          ...counts,proof:values.get('proof')??'' }) })
      setLedger({ ...ledger,results:[item,...ledger.results.filter(r=>r.id!==item.id)] })
      setNotice('已按冻结输入查回结果')
    }catch(err){setError(String(err))}finally{setBusy(false)}
  }
  return <details className="panel" onToggle={e=>setOpen(e.currentTarget.open)} style={{ overflowWrap:'anywhere' }}>
    <summary>从本号发布日志{skill==='skill-publish-log'?'查看作品':'选取窗口计算'}</summary>
    <button type="button" className="sm-btn" disabled={busy} onClick={()=>{setTick(n=>n+1);setNotice('')}}>重读窗口</button>
    {error&&<p role="alert">{error}</p>}
    {notice&&<p role="status">{notice}</p>}
    {!ledger&&!error&&<p>正在读取…</p>}
    {ledger&&!entry&&<p>请在作品复盘登记发表时间及作品观察。</p>}
    {ledger&&entry&&<>
      <label>作品与窗口<select className="sm-field" style={{ maxWidth:'100%' }} value={entry.digest}
        onChange={(e)=>{setChoice(e.target.value);setNotice('');setError('')}} disabled={busy}>
        {ledger.entries.map(row=><option key={row.digest} value={row.digest}>{row.title} · {row.basis==='simulation'?'演练':'观察'} · {localTime(row.start)} 至 {localTime(row.end)}</option>)}
      </select></label>
      <p>发表 {localTime(entry.published)} · {entry.basis==='simulation'?'本机演练':'作品观察'}</p>
      <details><summary>操作记录</summary>{entry.operationId??entry.publicationId}</details>
      <p>观察期 {localTime(entry.start)} 至 {localTime(entry.end)}</p>
      <p>{Object.entries(entry.readings).map(([k,v])=>(names[k]??k)+' '
        +(k.endsWith('_fen')?formatFen(v.value):amount(v.value))+' v'+v.revision).join(' · ')}</p>
      <a href={'#/improvements/publication/'+entry.publicationId}>查看原作品复盘</a>
      {skill!=='skill-publish-log'&&<form key={entry.digest} onSubmit={calculate}>
        <fieldset disabled={busy} style={{ display:'grid',gap:8,minWidth:0,paddingBlock:12 }}>
          {cost&&<><p>按元核对投放账单，费用分项之和须等于窗口成本。</p>
            {['ad','production','labor'].map((key,i)=><label key={key}>{['投放费用（元）','制作费用（元）','人工费用（元）'][i]}
              <YuanInput name={key} className="sm-field" maxFen={1e15} required/></label>)}</>}
          {monthly&&<p>以 UTC 发表月份复盘当前一件作品。缺失互动项不补零。</p>}
          {(monthly||score)&&<label>同窗评论总数<input name="comments" className="sm-field" required type="number" min="0"/></label>}
          {monthly&&<label>同窗分享总数<input name="shares" className="sm-field" type="number" min="0"/></label>}
          {(cost||monthly||score)&&<label>人工补充分项依据<input name="proof" className="sm-field" required maxLength={300}/></label>}
          {insights&&<p>复核带时区且在窗口内的有效评论（含起点，不含终点），共 {entry.samples?.length} 条。</p>}
          {entry.samples?.map(s=><label key={s.id}>{s.content}<select name={s.id} className="sm-field" required>
            <option value="">选择分类</option><option value="question">提问</option><option value="praise">认可</option>
            <option value="improvement">改进</option><option value="complaint">投诉</option><option value="other">其他</option></select></label>)}
          <button className="sm-btn" disabled={insights&&!entry.samples?.length}>{busy?'计算中…':'运行本地复盘'}</button>
        </fieldset>
      </form>}
      {ledger.results.filter(r=>r.entry.publicationId===entry.publicationId&&r.entry.start===entry.start
        &&r.entry.end===entry.end&&r.entry.basis===entry.basis)
        .map(r=><Result key={r.id} item={r} current={r.entry.digest===entry.digest}/>)}
    </>}
  </details>
}
