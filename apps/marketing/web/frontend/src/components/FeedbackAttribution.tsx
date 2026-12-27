import { formatFen } from '../lib/money'
import { useEffect, useState, type FormEvent } from 'react'
import { request } from '../lib/api'
import { amount, localTime } from './insightMetrics'

type Rating = { purpose:string;decision:string;revision:number;reason:string;state:string }
type Use = {
  key:string
  role:string
  name?:string
  assetId?:string
  assetVersion?:number
  accessVersion?:string
  fragment?:number|null
  state:string
  history?:Rating[]
  production?:boolean
  outputs:string[]
}
type Trace = {
  versionId:string
  number:number
  run:string
  packageVersion:number
  method?:{ skill:string;version:number;compileId:string }
  checks:string[]
  minutes:number
  changes:number
  summary:string
  uses:Use[]
  publication:{
    source:string
    textState:string
    windows:{
      start:string
      end:string
      reportId:string
      metric:string
      numerator:number|null
      unit:string
      basis:string
      revision:number
    }[]
  }
}
const rank:Record<string,number>={ '采纳':0,'限制':2,'拒绝':3 }
const labels=['优先','待评价','降权','隔离']

export default function FeedbackAttribution({ accountId,generation,pid,refresh }:{
  accountId:string
  generation:number
  pid:string
  refresh:string
}) {
  const [open,setOpen]=useState(false)
  const [data,setData]=useState<Trace>()
  const [error,setError]=useState('')
  const [purpose,setPurpose]=useState('教程示范')
  const [filter,setFilter]=useState('')
  const [busy,setBusy]=useState(false)
  const [tick,setTick]=useState(0)
  useEffect(()=>{
    if(!open)return
    let live=true
    request<Trace>('/api/feedback/attribution/'+pid+'?accountId='+accountId+'&generation='+generation)
      .then((d)=>{if(live){setData(d);setError('')}}).catch((e)=>{if(live){setError(String(e));setData(undefined)}})
    return ()=>{live=false}
  },[open,pid,accountId,generation,refresh,tick])
  function priority(u:Use) {
    if(u.state!=='available'||!u.production)return 3
    const rating=u.history?.find(h=>h.purpose===purpose&&h.state!=='历史')
    return rating?.state==='待重评'?3:rank[rating?.decision??'']??1
  }
  const results=data?.uses.filter(u=>[u.name,u.role].some(s=>s?.includes(filter.trim()))).sort((a,b)=>priority(a)-priority(b))??[]
  async function rate(e:FormEvent<HTMLFormElement>,u:Use){
    e.preventDefault()
    if(!data||busy)return
    const fields=Object.fromEntries(new FormData(e.currentTarget))
    setBusy(true)
    try{
      await request('/api/sku-library/assets/'+u.assetId+'/assessments',{ method:'POST',headers:{ 'Content-Type':'application/json' },
        body:JSON.stringify({ ...fields,commandId:crypto.randomUUID(),accountId,bindingGeneration:generation,
          assetVersion:u.assetVersion,accessVersion:u.accessVersion,usage:'research',fragment:u.fragment??null,purpose,
          expected:u.history?.find(r=>r.purpose===purpose)?.revision??0,dimension:'用途相关性',
          scope:'账号包 v'+data.packageVersion+' · '+u.role+' · '+purpose,evidence:'作品 '+pid+' · 创意 '+data.versionId+' · '+u.role }) })
      setTick(n=>n+1)
    }catch(err){setError(String(err))}finally{setBusy(false)}
  }
  return <details onToggle={e=>setOpen(e.currentTarget.open)}>
    <summary>按交付版本复盘素材与方法</summary>
    {error&&<p role="alert">{error}</p>}
    {open&&!data&&!error&&<p>读取原交付…</p>}
    {data&&<div className="fw-stack">
      <p>{data.publication.source==='simulation'?'本机演练 · ':''}账号包 v{data.packageVersion} · 创意 v{data.number}</p>
      {data.publication.textState!=='same'&&<p>实际正文与交付稿未确认一致，选材仅按交付稿展示。</p>}
      <p>{data.method?'制作方法第 '+data.method.version+' 版':'制作方法待核'} · 人工 {data.minutes} 分钟 · 审核返工 {data.changes} 次 {data.summary}</p>
      <details><summary>制作与授权记录</summary>
        <p>制作方法 {data.method?.skill??'待核'}</p>
        <details><summary>操作记录</summary>
          <p>运行 {data.run} · 编译 {data.method?.compileId} · 版本 {data.versionId}</p>
        </details>
        {data.checks.map((c,i)=><p key={i}>{c}</p>)}
      </details>
      <details><summary>作品表现 · {data.publication.windows.length} 条报告输入</summary>
        <p>各窗口保留原观察，作品读数未分摊到单项素材。</p>
        {data.publication.windows.map(w=><p key={w.reportId}>{localTime(w.start)} 至 {localTime(w.end)}
          {' · '}{w.basis==='simulation'?'演练':'观察'} · {w.metric}{' '}
            {w.unit==='分'?formatFen(w.numerator):amount(w.numerator)+' '+w.unit} · v{w.revision}{' · '}
              <a href={'/api/feedback/reports/'+w.reportId+'/reproduce'} target="_blank" rel="noreferrer">复算</a></p>)}
      </details>
      <div className="fw-grid">
        <label>复用目的<select className="sm-field" value={purpose} onChange={e=>setPurpose(e.target.value)}><option>教程示范</option><option>品牌封面</option></select></label>
        <label>检索本版素材<input className="sm-field" value={filter} onChange={e=>setFilter(e.target.value)}/></label>
      </div>
      <p>本号内部筛选，按用途和片段排序。撤权、需重评和拒绝的素材单列隔离。</p>
      {!results.length&&<p>未找到匹配素材。</p>}
      {results.map(u=><article key={u.key} className="fw-stack">
        <h4>{labels[priority(u)]} · {u.role} · {u.name??'原件不可用'}</h4>
        <p>{u.state==='available'?u.production?'具备制作用途权限':'仅可研究':'来源变化或不可用，请重新核对'} · 产物 {u.outputs.join('、')}</p>
        {u.history?.filter(r=>r.purpose===purpose).map(r=><p key={r.revision}>{r.state} v{r.revision} · {r.decision} · {r.reason}</p>)}
        {u.state==='available'&&u.accessVersion&&<details><summary>复评{u.role}</summary>
          <form key={purpose+':'+u.history?.length} onSubmit={e=>void rate(e,u)}>
            <label>本号判断<select className="sm-field" name="decision"><option>采纳</option><option>限制</option><option>拒绝</option></select></label>
            <label>判断理由<input className="sm-field" name="reason" required maxLength={500}/></label>
            <button className="sm-btn" disabled={busy}>保存并重排</button>
          </form>
        </details>}
      </article>)}
    </div>}
  </details>
}
