import { formatFen } from '../lib/money'
import CaptureFollowup from './CaptureFollowup'
import { useCallback,useEffect,useRef,useState } from 'react'
import { request,sendSignal } from '../lib/api'
import { localStamp } from './signalView'
import './CampaignReview.css'

type Counts={
  simulatedDeliveries:number
  simulatedPublications:number
  simulatedChannels:number
  works:number
  versions:number
  deliveries:number
  published:number
  publications:number
  observed:number
}
type Run={
  id:string
  minutes:number|null
  state:string
  revision:number
  brief?:{
    original:number
    blocking:boolean
    changed:string[]
  }
  nodes:{ label:string;state:string }[]
}
type Metric={
  id:string
  metric:string
  value:number|null
  unit:string
  start:string
  end:string
  basis:string
  source:string
  revision:number
  reason:string
}
type ReviewScope = { approved:boolean; reviewId?:string|null; previewReviewId?:string|null; eligibilityReason?:string|null }
type Work={
  id:string
  signal:string
  title:string
  owned:boolean
  state:string
  assignedBrief?:number
  gap?:string
  runs:Run[]
  shots:{ id:string;action:string;accepted:boolean;simulation:boolean }[]
  versions:({ id:string;number:number;title:string;rework:number;run:string } & ReviewScope)[]
  deliveries:{ id:string;version:string;state:string;simulation:boolean }[]
  channels:{ id:string;state:string;mode:string;operation:string }[]
  publications:{ id:string;title:string;source:string;metrics:Metric[] }[]
}
type Summary={
  account:string|null
  generation:number
  brief:number
  goal:string
  success:string
  counts:Counts
  works:Work[]
  at:string
  historical:number
  digest:string
  pending:{ href:string;title:string;reason:string }[]
  archives:{
    at:string
    goal:string
    digest:string
    brief:number
    note:string
    counts:Counts
    observations:string[]
    metrics:Metric[]
    versions?:Record<string,number>
    adopted?:string[]
    reviewSnapshots?:Record<string,ReviewScope>
    pins:Record<string,{ versions:string[];publications:string[] }>
  }[]
}

const labels:Record<string,string>={
  ready:'待制作',waiting:'待补材料',expired:'已过期',deferred:'已延后',needs_reevaluation:'待复评',adopted:'已采用',
  active:'制作中',paused:'已暂停',completed:'制作完成',superseded:'已被接替',handoff:'已交接，待确认',unknown:'结果待核查',
  pending:'待处理',running:'执行中',claimed:'已领取',complete:'待接管',failed:'失败',stopped:'已停止',manual:'待人工接手',
  awaiting_reconciliation:'等待核账',dispatching:'正在递交，请勿重发',scheduled:'已排期',missed:'已错过窗口',withdrawn:'已撤回',
  record_pending:'回执待核对',draft:'已存草稿',accepted:'平台已受理',published:'已发表',manual_delivery:'已人工交接',
  awaiting_handoff:'待交接',not_sent:'未发出',prepared:'已生成交付包',confirmed:'人工已确认并补链',missing_link:'人工已确认，待补链',
  simulation:'演练',import:'导入',callback:'平台回调',api:'接口读取',operation:'平台操作',manualEntry:'人工登记',
}
const source=(value:string)=>value==='manual'?labels.manualEntry:labels[value]||value
function showMetric(m:Metric){
  return <p key={m.id}>{m.basis==='simulation'?'演练 · ':m.basis==='observed'?'':'范围待核 · '}{m.metric} {
    m.value===null?'缺失':m.unit==='分'?formatFen(m.value):Number(m.value.toFixed(2))+m.unit}
    {' · '+source(m.source)} v{m.revision} · {localStamp(m.start)} 至 {localStamp(m.end)} {m.reason}</p>
}
function totals(c:Counts){
  return <>
    <dl className="review-counts">
      <div><dt>本号工作</dt><dd>{c.works}</dd></div>
      <div><dt>作品版本</dt><dd>{c.versions}</dd></div>
      <div><dt>人工交付包</dt><dd>{c.deliveries}</dd></div>
      <div><dt>平台确认发表</dt><dd>{c.published}</dd></div>
    </dl>
    {!!(c.simulatedDeliveries||c.simulatedChannels||c.simulatedPublications)&&
      <p>演练记录 · 交付包 {c.simulatedDeliveries??0} 份（计入包总数）
        · 模拟发表 {c.simulatedChannels??0} 次 · 反馈 {c.simulatedPublications??0} 份</p>}
  </>
}
function reviewLabel(scope:ReviewScope) {
  if (scope.approved) return '可交接'
  if (scope.reviewId) return '曾批准，待复核'
  if (scope.previewReviewId) return '仅预览已批准'
  return '整稿待审'
}
function next(w:Work){
  if(!w.owned)return labels[w.state]||w.state
  if(w.channels.some(c=>['unknown','record_pending','dispatching'].includes(c.state)))return '先核查原操作'
  if(w.runs.some(r=>r.state!=='superseded' && r.brief?.blocking))return '核对简报变化'
  if(w.shots.some(s=>!s.accepted)||w.gap)return '待补材料'
  if(w.state==='needs_reevaluation')return '重新匹配'
  const version=w.versions[0]
  if(version&&!version.approved)return version.reviewId || version.previewReviewId ? reviewLabel(version) :
    version.rework?'待返工或重审':'待审核'
  if(w.deliveries.some(d=>d.state!=='confirmed'))return '待核对交付'
  if(w.publications.length) {
    if(w.publications.every(p=>p.source==='simulation'))return '查看演练反馈'
    return w.publications.some(p=>p.metrics.some(m=>m.basis==='observed'&&m.value!==null))?'查看反馈':'待补实际观察'
  }
  if(w.channels.length)return labels[w.channels[0].state]||'核对渠道'
  if(w.deliveries.length)return '待核对发表内容'
  if(version)return '可交接'
  if(w.runs.length)return w.runs[0].state==='completed'?'待制作成品':labels[w.runs[0].state]||w.runs[0].state
  return labels[w.state]||w.state
}

export default function CampaignReview({ active,cid,account,generation,fields }:{
  active:boolean
  cid:string
  account:string
  generation:number
  fields:Record<string,string>
}){
  const [review,setReview]=useState<Summary>()
  const [busy,setBusy]=useState(active)
  const [error,setError]=useState('')
  const [archive,setArchive]=useState(false)
  const [note,setNote]=useState('')
  const seq=useRef(0)
  const path='/campaigns/'+cid+'/review'
  const read = useCallback((note?:string, digest?:string) => {
    const id=++seq.current
    const pending=note===undefined ? request<Summary>('/api/marketing-signals'+path):
      sendSignal<Summary>(path,{ account,generation,digest,note })
    return pending.then((result)=>{
      if(id!==seq.current)return
      if((result.account||'')!==account||result.generation!==generation)throw new Error('账号或绑定已变化，请回到原账号重新读取。')
      setReview(result)
      if(note!==undefined)setNote('')
    }).catch((e)=>{if(id===seq.current)setError(e instanceof Error?e.message:'复盘读取失败')})
      .finally(()=>{if(id===seq.current)setBusy(false)})
  },[account,generation,path])
  const [wasActive,setWasActive]=useState(active)
  if(wasActive!==active){
    setWasActive(active)
    if(active){setBusy(true);setError('')}
  }
  function refresh(note?:string,digest?:string){
    if(busy)return
    setBusy(true);setError('')
    void read(note,digest)
  }
  useEffect(()=>{
    const counter=seq
    if(active)void read()
    return ()=>{counter.current++}
  },[active,read])
  return <section className="campaign-review" hidden={!active}>
    <div className="signal-tools">
      <h4>{archive?'复盘归档':'本号进展'}</h4>
      <div className="sm-actions">
        {review && account && (review.counts.works>0 || !!review.archives.length) && <button type="button"
          className="sm-btn" onClick={()=>setArchive(!archive)}>{archive?'返回本号进展':'复盘归档 · '+review.archives.length}</button>}
        <button className="sm-btn sm-btn--ghost" type="button" disabled={busy} onClick={()=>refresh()}>刷新复盘</button>
      </div>
    </div>
    {busy && <p role="status">正在核对原记录…</p>}
    {error&&<p role="alert">{error}</p>}
    {review&&<>
      <p>简报 v{review.brief} · {review.success} · 读取于 {localStamp(review.at)}</p>
      <div hidden={archive}>
        {totals(review.counts)}
        <p>共 {review.counts.publications} 份反馈，含实测数据 {review.counts.observed} 份。</p>
        {review.historical>0&&<p>另有 {review.historical} 份原账号授权下的交付，未计入当前范围。</p>}
        {!!review.pending.length && <h5>待处理</h5>}
        {review.pending.map(p=><p key={p.href}><a href={p.href}>{p.reason} · {p.title}</a></p>)}
        {!review.works.length&&<p>尚无可见的逐号工作。请到关联信号匹配账号并分配工作。</p>}
        {review.works.some(w=>w.owned)&&<h5>逐项查看</h5>}
        {review.works.filter(w=>w.owned).map((w)=>{
          const link='#/ideas/signal/'+w.signal+'/'+w.id
          const versionLink=(v:string)=>'#/ideas/campaign/'+cid+'/'+w.id+'/'+v
          return <details className="campaign-work" key={w.id}>
            <summary><span>{w.versions[0]?.title||w.title}</span><small>{next(w)}</small></summary>
            <p><a href={link}>打开原工作</a> · {labels[w.state]||w.state} · 分配依据 {w.assignedBrief?'v'+w.assignedBrief:'待核对'}</p>
            {w.gap&&<p>缺口 · {w.gap}</p>}
            {w.shots.map(s=><p key={s.id}><a href={'#/outputs?shot='+s.id}>{s.simulation&&'演练 · '}{s.accepted?'已验收':'待回传或验收'} · {s.action}</a></p>)}
            {!!w.runs.length&&<details><summary>任务进展 · {w.runs.length} 项</summary>
              {w.runs.map(r=><p key={r.id}><a href={link+'/'+r.id}>计划 v{r.revision} · {labels[r.state]||r.state}</a>
                {r.brief?.original?' · 沿用简报 v'+r.brief.original:' · 原简报待核对'}
                {r.brief?.blocking&&' · 已变更 '+r.brief.changed.map(k=>fields[k]||k).join('、')}
                {r.minutes!==null&&' · 人工接管登记 '+r.minutes+' 分钟'}
                {r.state!=='superseded'&&r.nodes.map(n=>' · '+n.label+'（'+(labels[n.state]||n.state)+'）')}</p>)}
            </details>}
            {w.versions.map(v=><div key={v.id} className="review-version">
              <a href={versionLink(v.id)}>第 {v.number} 版 · {v.title||'未命名'}</a>
              <span data-eligible={v.approved}>{reviewLabel(v)}{v.rework > 0 && ' · 返工意见 ' + v.rework + ' 次'}</span>
              {!v.approved && v.reviewId && v.eligibilityReason && <small>{v.eligibilityReason}</small>}
            </div>)}
            {w.versions.filter(v=>v.rework>0).map(v=><CaptureFollowup key={v.id} version={v.id} account={account}
              generation={generation} label={'根据第 '+v.number+' 版退改意见补拍'}/>)}
            {w.deliveries.map(d=><p key={d.id}><a href={versionLink(d.version)}>{d.simulation&&'演练 · '}人工交付 · {labels[d.state]}</a></p>)}
            {w.channels.map(c=><p key={c.id}><a href={'#/calendar/schedule/'+account+'/'+c.id+'/'+c.operation}>
              {c.mode==='simulation'?'演练':'渠道'} · {labels[c.state]||c.state} · 核查原操作</a></p>)}
            {w.publications.map(p=><section key={p.id}><a href={'#/improvements/publication/'+p.id}>{p.title} · {source(p.source)}反馈</a>
              {!p.metrics.length&&<p>尚无作品观察</p>}
              {p.metrics.map(showMetric)}
            </section>)}
          </details>
        })}
        {review.works.some(w=>!w.owned)&&<details><summary>其他账号的可见分配 · 切到对应账号查看成果</summary>
          {review.works.filter(w=>!w.owned).map(w=><p key={w.id}>{w.title} · {next(w)}</p>)}</details>}
      </div>
      {account&&<div hidden={!archive}>
        <p>固定本次范围和依据。原工作照常进行，后续更正可另存复盘。</p>
        {review.archives.some(a=>a.digest===review.digest)?<p>当前范围已归档。</p>:
          <form onSubmit={(e)=>{e.preventDefault();refresh(note,review.digest)}} className="signal-fields">
            <label>复盘结论与后续决定<textarea className="sm-field" name="note" required maxLength={500} value={note} onChange={e=>setNote(e.target.value)}/></label>
            <button className="sm-btn sm-btn--primary" disabled={!!error||busy||!note.trim()}>保存本次复盘</button>
          </form>}
        {review.archives.map(a=><section key={a.digest}><strong>{localStamp(a.at)} · 简报 v{a.brief} · {a.goal}</strong>
          <p>{a.note}</p>{totals(a.counts)}
          <details><summary>查看当时的作品与观察依据</summary>
            {Object.entries(a.pins).map(([id,pin])=><p key={id}>{review.works.find(w=>w.id===id)?.title}
              {pin.versions.map(v=><a key={v} href={'#/ideas/campaign/'+cid+'/'+id+'/'+v}>
                · 第 {a.versions?.[v]??'待核'} 版
                {a.reviewSnapshots?.[v] ? '（当时' + reviewLabel(a.reviewSnapshots[v]) + '）' : a.adopted?.includes(v) && '（当时已批准）'}
              </a>)}
              {pin.publications.map((p,i)=><a key={p} href={'#/improvements/publication/'+p}> · 反馈 {i+1}</a>)}</p>)}
            {a.metrics.map(showMetric)}
            {a.metrics.length<a.observations.length&&<p>部分原观察已不可用。</p>}
            {!!a.observations.length&&<details><summary>原数据编号</summary><p>{a.observations.join('、')}</p></details>}
          </details>
        </section>)}
      </div>}
    </>}
  </section>
}
