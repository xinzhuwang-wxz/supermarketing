import PublicationResearch from './PublicationResearch'
import ManuscriptFeedback from './ManuscriptFeedback'
import { formText } from '../lib/inputText'
import { useFeedbackPage } from './useFeedbackPage'
import CommunityPanel from './CommunityPanel'
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { taskDestination } from '../lib/pageNavigation'
import { onAccountBindingChange, request } from '../lib/api'
import ImprovementTrials from './ImprovementTrials'
import FeedbackLearning, { type GapSeed } from './FeedbackLearning'
import ReportIdeaLink from './ReportIdeaLink'
import { amount, completedWeek, localField, zonedInput, localTime, originLabels, reportSources, selectReport, workWindow } from './insightMetrics'
import FeedbackInbox from './FeedbackInbox'
import FeedbackWechat from './FeedbackWechat'
import FeedbackWechatStatistics from './FeedbackWechatStatistics'
import { markActive, scopeKey, wasActive } from './feedbackReconciliationState'
import FeedbackImport, { ReviseReading, type Reading } from './FeedbackImport'
import { feedbackPeriods, rehearsalWindow } from './feedbackWindows'
import SettingsSelect from './SettingsSelect'
import { IconPlus, IconRefresh } from './icons'
import './Insights.css'
import './FeedbackWorkspace.css'

type Metric={ name:string;unit:string;denominator:string;aggregation:string }
type Publication={
  manuscriptId?:string
  manuscriptVariantId?:string
  manuscriptRevision?:number
  reviewedRevision?:number
  manualPublishedOn?:string
  declaredSubject?:string
  observedAt?:string
  simulatedAt?:string
  timeHistory?:{
    revision:number
    reportedAt:string
    evidence:string
    recordedAt:string
  }[]
  accountId:string
  accountName?:string
  platform:string
  publishedAt?:string
  publicationId:string
  deliveryId:string|null
  workId:string|null
  versionId:string|null
  actualTitle:string
  actualBodySha256:string|null
  actualText:string|null
  sameAsDelivered:boolean|null
  originalGeneration?:number
  readbackSha256?:string
  platformWorkId?:string
  deliveredTitle:string
  deliveredBodySha256:string
  workLink:string
  source:string
  evidence:string
  operationId?:string
  payloadSha256?:string
  bindingGeneration?:number
}
type Observation=Reading & {
  accountId:string
  deliveryId?:string|null
  observationBasis?:string
  observationId:string
  supersedes:string
  eventId:string
  revision:number
  scope:string
  publicationId:string|null
  externalRef:string
  metric:string
  value:number|null
  denominatorValue:number|null
  windowStart:string
  source:string
  evidence:string
  reason:string
  observedAt:string
  windowEnd:string
  recordedAt:string
  sourceReceivedAt:string|null
}
type Result={
  value:number|null
  known:number
  included:number
  missing:number
  coverage:number|null
  denominator:number|null
  interpretation:string
}
type Ref={
  observationId:string
  supersedes?:string
  eventId:string
  revision:number
  source:string
  evidence:string
  workId:string|null
  publicationId:string|null
  sha256:string
}
type Report={
  reportId:string
  observationBasis:'observed'|'simulation'|'mixed'
  version:number
  changedByEvent:string
  reason:string
  previousReportId:string|null
  inputManifestSha256:string
  inputManifest:{ scope:string;windowStart:string;windowEnd:string;definition:Metric;inputs:Ref[] }
  result:Result
}
type Routed={ action:string;signalId:string;workId:string|null;opportunityId:string|null;actor:string;reason:string }
type Question={
  questionId:string
  questionKey:string
  publicationId:string
  workId:string
  text:string
  evidence:string
  disposition:Routed|null
}
type View={
  platform?:string
  bindingGeneration:number
  accountName:string
  accountId:string
  metrics:Record<string,Metric>
  deliveries:{
    manualPublishedOn?:string
    simulation?:boolean
    deliveryId:string
    title:string
    workLink:string
    manualConfirmed:boolean
  }[]
  publications:Publication[]
  observations:Observation[]
  reports:Report[]
  questions:Question[]
}
const readingSources:Record<string,string> = { ...originLabels,platform:'平台本人采集' }
const basisLabels = { observed:'实际观察',simulation:'本地演练',mixed:'历史混合口径' }
const labelScope:Record<string,string>={ work:'作品',account:'账号汇总',unmapped:'未映射' }
const val=(data:FormData,key:string)=>formText(data,key).trim()
const time=(data:FormData,key:string)=>new Date(val(data,key)).toISOString()
const num=(data:FormData,key:string)=>val(data,key)===''?null:Number(val(data,key))


function ObservationSourceFields({ simulation=false, onChange }:{ simulation?:boolean;onChange?:(source:string)=>void }) {
  if(simulation)return <><input type="hidden" name="source" value="simulation"/><p className="feedback-simulated">仅作本地演练，不计入实际表现。</p>
    <label>来源凭据 <input className="sm-field" name="evidence" required maxLength={2000}/></label></>
  return <><label>来源类别 <select className="sm-field" name="source" onChange={event=>onChange?.(event.currentTarget.value)}><option value="manual">人工记录</option><option value="import">来源导入</option><option value="simulation">本地演练</option></select></label>
    <label>来源凭据 <input className="sm-field" name="evidence" required maxLength={2000}/></label></>
}
function localDateTime(){
  const d=new Date()
  return new Date(d.getTime()-d.getTimezoneOffset()*60000).toISOString().slice(0,16)
}

type Props = { account: string; deliveryId?: string; direct?: boolean; openStudy?:(id:string,version:number)=>void }
const panels = ['指标概览','评论','窗口报告','记录与更正','改进试验'] as const
const shortPanel = { '指标概览':'指标','评论':'评论','窗口报告':'报告','记录与更正':'记录','改进试验':'改进' }
const recording = ['手动录入','批量导入','观察历史','采集对账'] as const
function Switcher<T extends string>({ label, items, value, choose }:{
  label:string
  items:readonly T[]
  value:T
  choose:(next:T)=>void
}) {
  return <div role="group" aria-label={label} className="fw-options">
    {items.map(item=><button type="button" key={item} aria-pressed={item===value} onClick={()=>choose(item)}>{item}</button>)}
  </div>
}
function rangeLabel(start:string,end:string) {
  const from = new Date(start), to = new Date(end)
  if (!Number.isFinite(from.getTime()) || !Number.isFinite(to.getTime())) return ''
  const year = from.getFullYear() !== to.getFullYear() || from.getFullYear() !== new Date().getFullYear()
  const stamp = (d:Date, day:boolean) => d.toLocaleString('zh-CN',{
    ...(day?{ year:year?'numeric':undefined, month:'numeric', day:'numeric' }:{}),
    hour:'2-digit', minute:'2-digit', second:d.getSeconds()?'2-digit':undefined, hour12:false,
  })
  const offset = (d:Date)=>new Intl.DateTimeFormat('en',{ timeZoneName:'shortOffset' }).formatToParts(d)
    .find(part=>part.type==='timeZoneName')?.value.replace('GMT','UTC')
  const sameZone=from.getTimezoneOffset()===to.getTimezoneOffset()
  return stamp(from,true)+(sameZone?'':' '+offset(from))+' – '+stamp(to,from.toDateString()!==to.toDateString())+' · '+offset(to)
}

function labelDate(time?:string) {
  return time ? new Date(time).toLocaleString('zh-CN',{ month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false }) : ''
}


export default function FeedbackPanel({
  account, deliveryId, direct, bindingGeneration, openStudy,
}: Props & { bindingGeneration?: number }) {
  const [revision, setRevision] = useState(0)
  useLayoutEffect(() => {
    if (bindingGeneration !== undefined) return
    return onAccountBindingChange((accountId) => {
      if (accountId === account) setRevision(revision => revision + 1)
    })
  }, [account, bindingGeneration])
  return <FeedbackPanelContent key={account + ':' + (bindingGeneration ?? revision) + ':' + (deliveryId ?? '')} account={account} deliveryId={deliveryId} direct={direct} bindingGeneration={bindingGeneration} openStudy={openStudy}/>
}

function FeedbackPanelContent({ account,deliveryId,direct,bindingGeneration,openStudy }: Props & { bindingGeneration?:number }) {
  const target = deliveryId ? undefined : taskDestination(window.location.hash)?.publication
  const embedded = !!(target || deliveryId || direct)
  const panel = useRef<HTMLElement>(null)
  const queueScope=deliveryId?'':scopeKey(account,bindingGeneration)
  const [resumeQueue]=useState(()=>!target&&wasActive(queueScope))
  const [tab, setTab] = useState<typeof panels[number]>(resumeQueue?'记录与更正':'指标概览')
  const [section, setSection] = useState<typeof recording[number]>(resumeQueue?'采集对账':'手动录入')
  useEffect(()=>markActive(queueScope,tab==='记录与更正'&&section==='采集对账'),[queueScope,tab,section])
  const [tool, setTool] = useState<'snapshot'|'original'|'time'|'none'>('none')
  const [communitySeen,setCommunitySeen]=useState(false)
  const [review,setReview]=useState<'独立比较'|'短期经验'>('独立比较')
  const [newRecord,setNewRecord]=useState(0)
  const [newSnapshot,setNewSnapshot]=useState(0)
  const [trialsSeen,setTrialsSeen]=useState(false)
  function go(next:typeof panels[number]){
    setTool('none');setTab(next);setStatus('')
    if(next==='评论')setCommunitySeen(true)
    if(next==='改进试验')setTrialsSeen(true)
  }
  function record(next:typeof recording[number]){setSection(next);go('记录与更正')}

  const notice = useRef<HTMLParagraphElement>(null)
  const [open,setOpen]=useState(embedded)
  useEffect(() => {
    if (!target || !panel.current) return
    panel.current.focus({ preventScroll:true })
  }, [target])
  const [view,setView]=useState<View|null>(null)
  const [refresh,setRefresh]=useState(0)
  const panelIdentity = useRef(Symbol())
  useEffect(()=>{
    if (!open) return
    const changed = (event: Event) => {
      const { owner, sender } = (event as CustomEvent<{ owner:string;sender:symbol }>).detail
      if (owner === account && sender !== panelIdentity.current) setRefresh(n => n + 1)
    }
    const otherTab = (event: StorageEvent) => {
      if(event.key === 'sm:feedback-change' && event.newValue?.startsWith(account + ':')) setRefresh(n => n + 1)
    }
    window.addEventListener('sm:feedback-change',changed)
    window.addEventListener('storage',otherTab)
    return () => {
      window.removeEventListener('sm:feedback-change',changed)
      window.removeEventListener('storage',otherTab)
    }
  },[account,open])
  const [loaded,setLoaded]=useState(-1)
  const reading=open&&loaded!==refresh
  const [now,refreshClock]=useState(Date.now)

  const [requiresRefresh,setRequiresRefresh]=useState(false)
  const [status,setStatus]=useState('')
  useEffect(() => {
    if (status && open) notice.current?.scrollIntoView({ block:'nearest' })
  }, [status,open])
  const [busy,setBusy]=useState(false)
  const [same,setSame]=useState(true)
  const [snapshotSource,setSnapshotSource]=useState('manual')
  const [delivery,setDelivery]=useState(deliveryId || '')
  const [scope,setScope]=useState('work')
  const [metric,setMetric]=useState('valid_questions')
  const [pub,setPub]=useState(target || '')
  const [choice,setChoice]=useState('')
  const [previousTarget,setPreviousTarget]=useState(target)
  if(previousTarget!==target){
    setPreviousTarget(target)
    if(target){
      setPub(target);setChoice('');setOpen(true);setTab('指标概览');setTool('none')
      setRefresh(n=>n+1)
    }
  }
  const [learning,setLearning]=useState<{ publicationId:string;reportId:string;seed:GapSeed }|null>(null)
  const [verified,setVerified]=useState<string|null>(null)
  useEffect(()=>{
    let live=true
    if(!open)return
    request<View>('/api/feedback').then((res)=>{
      if(!live)return
      if(res.accountId!==account||bindingGeneration!=null&&res.bindingGeneration!==bindingGeneration){
        setView(null);setStatus('当前经营账号已切换，请切回原账号后重新读取')
        return
      }
      setView(res);setRequiresRefresh(false);setStatus('')
    }).catch((e)=>{if(live)setStatus(e instanceof Error?e.message:String(e))})
      .finally(()=>{if(live){setLoaded(refresh);refreshClock(Date.now())}})
    return ()=>{live=false}
  },[open,account,bindingGeneration,refresh])
  async function write(path:string,body:Record<string,unknown>,reconciliationTask?:string):Promise<boolean|undefined>{
    if(busy)return
    setBusy(true);setStatus('')
    let saved=false
    try{
      const params=new URLSearchParams()
      if(deliveryId&&path.startsWith('/observations'))params.set('deliveryId',deliveryId)
      if(path==='/observations'&&view)params.set('generation',String(view.bindingGeneration))
      if(reconciliationTask)params.set('reconciliationTask',reconciliationTask)
      const query=params.size?'?'+params.toString():''
      const result=await request<{ duplicate?:boolean;accepted?:number;duplicates?:number;unmapped?:number;reportIds?:string[];publicationId?:string;report?:Report }>('/api/feedback'+path+query,{
        method:'POST',headers:{ 'Content-Type':'application/json' },body:JSON.stringify({ ...body,accountId:account }),
      })
      saved=true
      window.dispatchEvent(new CustomEvent('sm:feedback-change',{ detail:{ owner:account,sender:panelIdentity.current } }))
      try {localStorage.setItem('sm:feedback-change',account+':'+crypto.randomUUID())} catch { /* Other panels in this tab were notified. */ }
      const data=await request<View>('/api/feedback')
      if(data.accountId!==account||data.bindingGeneration!==view?.bindingGeneration){setView(null);setStatus('反馈已保存。当前经营账号已切换，请切回原账号后重新读取');return}
      setView(data);refreshClock(Date.now())
      if(result.publicationId){setPub(result.publicationId);setChoice('')}
      if(result.report)setChoice(result.report.reportId)
      if(result.reportIds?.length)setChoice(result.reportIds.at(-1)!)
      if(path.startsWith('/publications')){setTool('none');setTab('指标概览');setSame(true);setSnapshotSource('manual');setNewSnapshot(n=>n+1)}
      if(path==='/observations' || path==='/observations/assign' || path==='/observations/table'){
        if(path==='/observations')setNewRecord(n=>n+1)
        if(reconciliationTask)setSection('采集对账')
        else if(result.report||result.reportIds?.length)setTab('窗口报告')
        else {setTab('记录与更正');setSection('观察历史')}
      }
      setVerified(null)
      setStatus(result.accepted!==undefined?'已导入 '+result.accepted+' 条，重复 '+result.duplicates+' 条，待关联 '+(result.unmapped??0)+' 条':result.duplicate?'重复事件已识别，报告未新增版本':'反馈记录已保存')
      return true
    }catch(e){
      if(saved)setRequiresRefresh(true)
      setStatus(saved?'反馈已保存，暂时无法读回。请重新读取反馈。':e instanceof Error?e.message:String(e))
    }finally{setBusy(false)}
  }
  async function reproduce(id:string){
    setBusy(true);setStatus('');setVerified(null)
    try{
      const r=await request<{ verified:boolean;reproduced:Result }>('/api/feedback/reports/'+id+'/reproduce')
      if(r.verified)setVerified(id)
      else setStatus('复算结果不一致，请核对冻结输入')
    }catch(e){setStatus(e instanceof Error?e.message:String(e))}finally{setBusy(false)}
  }
  const deliveries=(view?.deliveries??[]).filter(d=>!deliveryId||d.deliveryId===deliveryId)
  const publications=(view?.publications??[]).filter(p=>p.accountId===account&&(!deliveryId||p.deliveryId===deliveryId))
  const chosenDelivery=deliveries.find(d=>d.deliveryId===delivery) ?? deliveries.find(d=>d.manualConfirmed&&d.workLink)
  const practice=!!chosenDelivery?.simulation
  const rehearsalSnapshot=practice||snapshotSource==='simulation'
  const canRegister=deliveries.some(d=>d.manualConfirmed&&d.workLink)
  const publicationIds=new Set(publications.map(p=>p.publicationId))
  const observations=(view?.observations??[]).filter(o=>!deliveryId||(
    o.scope==='work'&&o.publicationId!==null&&publicationIds.has(o.publicationId)
  ))
  const reports=(view?.reports??[]).filter(r=>!deliveryId||r.inputManifest.inputs.some(i=>i.publicationId!==null&&
    publicationIds.has(i.publicationId)))
  const observationScope=deliveryId?'work':scope
  const chosen=publications.find(p=>p.publicationId===pub)??(pub ? undefined : publications[0])
  const simulated = chosen?.source === 'simulation'
  const declaredDay = chosen?.manualPublishedOn ?? deliveries.find(item=>item.deliveryId===chosen?.deliveryId)?.manualPublishedOn
  const seen = chosen?.observedAt ? Date.parse(chosen.observedAt) : NaN
  const latestTime = localField(new Date(Number.isFinite(seen) ? Math.min(seen,now) : now).toISOString()).slice(0,19)
  const dateConflict = !!declaredDay && latestTime.slice(0,10) < declaredDay
  const upperTime = declaredDay && declaredDay < latestTime.slice(0,10) ? declaredDay + 'T23:59:59' : latestTime
  const related = chosen?.deliveryId ? publications.filter(p=>p.deliveryId===chosen.deliveryId) : []
  const nextClose = chosen && open ? feedbackPeriods(chosen,now).find(period => !period.ready)?.end : undefined
  useEffect(() => {
    if (!nextClose) return
    const timer = window.setTimeout(() => refreshClock(Date.now()), Math.max(1, Date.parse(nextClose) - now + 1))
    return () => window.clearTimeout(timer)
  }, [nextClose,now])
  const missing = target && view && !publicationIds.has(target)
  const report=selectReport(reports, choice, chosen?.publicationId)
  const priorReport=report&&reports.find(row=>row.reportId===report.previousReportId)
  const nextReport=report&&reports.find(row=>row.previousReportId===report.reportId)
  const chosenInReport=chosen&&report?.inputManifest.inputs.some(i=>i.publicationId===chosen.publicationId)
  const wechat=view?.platform==='wechat-oa'
  const originalLabel=wechat?'公众号原操作':view?.platform==='douyin'?'抖音原操作':''
  const historical=chosen?.platform==='wechat-oa'&&!!chosen.operationId
  const timestamp = simulated ? chosen?.simulatedAt : chosen?.publishedAt
  const duplicateTitle = new Set(publications.map(p=>p.actualTitle)).size !== publications.length
  const blocked = busy||reading||requiresRefresh
  const newLabel = practice ? '登记演练发表快照' : '登记实际发表快照'
  const caption = (p:Publication,i:number) => {
    const tag = p.source==='simulation'?'演练':p.platform==='wechat-oa'&&p.operationId?'历史发表':'实发'
    const title = deliveryId ? '快照 '+(publications.length-i) : p.actualTitle
    return [title, !deliveryId || practice!== (p.source==='simulation') ? tag : '', labelDate(p.observedAt),
      !deliveryId && duplicateTitle ? '第 '+(publications.length-i)+' 份' : ''].filter(Boolean).join(' · ')
  }
  const clockAction = timestamp ? '更正时间' : simulated?'补记演练发表时间':'补记实际发表时间'
  const clock = historical&&timestamp?<span className="fw-tag">发表记录 {labelDate(timestamp)}</span>:chosen&&<button type="button" className="fw-link fw-clock" aria-label={clockAction}
    title={timestamp?localTime(timestamp)+' · '+clockAction:clockAction} disabled={blocked} aria-expanded={tool==='time'}
    onClick={()=>setTool(tool==='time'?'none':'time')}>
    {timestamp?<><span>{simulated?'演练':'发表'} {labelDate(timestamp)}</span> 更正</>:clockAction}
  </button>
  return <section ref={panel} tabIndex={-1} aria-label="作品复盘" className="feedback-panel fw" data-delivery={!!deliveryId} data-direct={embedded}>
    {!embedded&&<button type="button" className="sm-btn" aria-expanded={open} onClick={()=>{if(!open)setRefresh(n=>n+1);setOpen(!open)}}>作品反馈与窗口报告</button>}
    {open&&<>
      {chosen&&(!deliveryId||publications.length>1||simulated!==practice)&&<div className="fw-identity">
        {publications.length>1?<SettingsSelect label="切换作品快照" disabled={blocked} className="fw-picker" value={chosen.publicationId}
          title={chosen.actualTitle} options={publications.map((p,i)=>({ value:p.publicationId,label:caption(p,i) }))}
          onChange={(id)=>{refreshClock(Date.now());setPub(id);setChoice('');setStatus('');setTool('none');setCommunitySeen(tab==='评论');setTrialsSeen(tab==='改进试验');setReview('独立比较')}}/> :
          <>{!deliveryId&&<h2 title={chosen.actualTitle}>{chosen.actualTitle}</h2>}
            <span className="fw-tag">{simulated?'演练快照':historical?'历史发表':chosen.manuscriptId?'人工声明 · 未核验':'实际发表'}</span></>}
      </div>}
      <div className="fw-header">
        {chosen?<nav aria-label="作品复盘分区" className="fw-nav">
          {panels.map(name=><button type="button" aria-label={name} title={name} disabled={blocked} aria-pressed={tab===name}
            key={name} onClick={()=>go(name)}><span>{name}</span><span>{shortPanel[name]}</span></button>)}
        </nav>:<h2>作品反馈</h2>}
        <div className="fw-actions">
          {chosen&&wechat&&!deliveryId&&<button type="button" className="sm-btn" disabled={blocked} onClick={()=>setTool('original')}>关联公众号原操作</button>}
          {chosen&&<button className="sm-btn sm-btn--ghost" aria-label="登记快照" title="登记快照" type="button" disabled={blocked}
            onClick={()=>setTool(tool==='snapshot'?'none':'snapshot')}><IconPlus size={16}/><span>登记快照</span></button>}
          <button className="sm-btn sm-btn--ghost" aria-label="重新读取反馈" title="重新读取反馈" type="button" disabled={busy||reading}
            onClick={()=>{setStatus('');setRefresh(value=>value+1)}}><IconRefresh size={16}/></button>
        </div>
      </div>
      {reading&&<p role="status">正在读取反馈…</p>}
      {busy&&<p role="status">正在核对反馈记录…</p>}
      {status&&<p ref={notice} role="status">{status}</p>}
      {missing&&<p role="alert">当前账号未找到指定作品。请核对账号或<a href="#/improvements">查看全部作品</a>。</p>}
      {view&&!missing&&<fieldset className="fw-content" disabled={blocked}>
        {!deliveryId&&(!chosen||tool==='snapshot')&&<ManuscriptFeedback key={refresh} account={account} generation={view.bindingGeneration}/>}
        {!chosen&&<section className="fw-first">
          <h3>{canRegister?'交付已回填，下一步登记作品快照':'还没有可复盘的作品'}</h3>
          <p>{canRegister?'核对平台上的标题和正文，记录实际采用的版本。':'已在日历登记的稿件可从上方核对快照。成品交付请在原交付确认发表并填写链接。'}</p>
          <div className="sm-actions">
            {canRegister&&<button type="button" className="sm-btn sm-btn--primary" onClick={()=>setTool('snapshot')}>{newLabel}</button>}
            {!deliveryId&&<>{originalLabel&&<button type="button" className="sm-btn" onClick={()=>setTool('original')}>关联{originalLabel}</button>}
              <button type="button" className="sm-btn" onClick={()=>record('批量导入')}>导入指标</button></>}
          </div>
        </section>}
        {tool!=='none'&&<div className="fw-toolhead">
          {tool!=='time'&&!deliveryId&&originalLabel&&<Switcher label="快照来源" items={['人工交付',originalLabel] as const}
            value={tool==='snapshot'?'人工交付':originalLabel} choose={value=>setTool(value==='人工交付'?'snapshot':'original')}/>}
          <button type="button" className="sm-btn sm-btn--ghost" onClick={()=>setTool('none')}>收起</button>
        </div>}
        <section className="fw-editor" hidden={tool!=='snapshot'} key={'snapshot:'+String(newSnapshot)}>
          <h3>{rehearsalSnapshot?'登记演练发表快照':'登记实际发表快照'}</h3>
          {!canRegister && <p>暂无已确认并回填链接的交付。</p>}
          <form aria-label="登记作品快照" onSubmit={(e)=>{e.preventDefault();const f=new FormData(e.currentTarget)
            void write('/publications',{ deliveryId:val(f,'delivery'),snapshotKey:val(f,'key'),observedAt:time(f,'at'),source:val(f,'source'),evidence:val(f,'evidence'),
              sameAsDelivered:same,actualTitle:same?'':val(f,'title'),actualText:same?'':val(f,'text') })}}>
            {!deliveryId?<label>原人工交付 <select className="sm-field" name="delivery" value={chosenDelivery?.deliveryId??''} onChange={(e)=>{setDelivery(e.target.value);setSnapshotSource('manual');setSame(true);setNewSnapshot(n=>n+1)}} required>{deliveries.map(d=><option value={d.deliveryId} key={d.deliveryId} disabled={!d.manualConfirmed||!d.workLink}>{d.simulation?'演练 · ':''}{d.title} · {d.manualConfirmed&&d.workLink?'已回填':'尚无发表链接'}</option>)}</select></label>:<input type="hidden" name="delivery" value={deliveryId}/>}
            <label>快照来源编号 <input className="sm-field" name="key" required/></label><label>快照观察时间 <input className="sm-field" name="at" type="datetime-local" required defaultValue={localDateTime()}/></label>
            <ObservationSourceFields simulation={practice} onChange={setSnapshotSource}/><label><input type="checkbox" checked={same} onChange={e=>setSame(e.target.checked)}/>观察到的标题和正文与交付稿一致</label>
            {!same&&<><label>实际发表标题 <input className="sm-field" name="title" required/></label><label>实际发表正文 <textarea className="sm-field" name="text" required/></label></>}
            <button disabled={!canRegister} className="sm-btn sm-btn--primary">{rehearsalSnapshot?'保存演练快照':'保存实际快照'}</button>
          </form>
        </section>
        {!deliveryId&&wechat&&tool==='original'&&<FeedbackWechat account={account} generation={view.bindingGeneration}
          linked={new Set(publications.flatMap(p=>p.operationId?[p.operationId]:[]))}
          submit={operationId=>void write('/publications/from-operation',{ operationId,bindingGeneration:view.bindingGeneration })}/>}
        {!deliveryId&&view.platform==='douyin'&&<section className="fw-editor" hidden={tool!=='original'}>
          <h3>关联已确认的抖音原发布操作</h3>
          <form onSubmit={(e)=>{e.preventDefault();const form=new FormData(e.currentTarget)
            void write('/publications/from-operation',{ operationId:val(form,'operation') })}}>
            <label>原发布操作编号 <input className="sm-field" name="operation" pattern="[0-9a-f]{32}" required/></label>
            <button className="sm-btn">关联原发布操作</button>
          </form>
        </section>}
        {chosen && <section className="fw-editor" hidden={tool!=='time'} key={'time:' + chosen.publicationId + ':' + chosen.timeHistory?.length}>
          <h3>{simulated ? chosen.simulatedAt ? '演练时间凭据与更正' : '补记演练发表时间' : chosen.publishedAt ? '实发时间凭据与更正' : '补记实际发表时间'}</h3>
          <p>{simulated?'演练时刻仅用于演练回访。':'依据平台作品页的实际发表时刻。'}按本机时区填写，更正会重新计算参考窗口，原报告和登记保留。</p>
          {related.length>1&&<p>{simulated?'本次只更正当前快照的演练时间。':'同一交付的实际快照共用发表时刻。'}</p>}
          {declaredDay && <p>首次登记日期 <strong>{declaredDay}</strong> · 请在这一天内填写{simulated?'演练':'实发'}时刻。</p>}
          <p>最晚可填 {upperTime.replace('T',' ')} · {Intl.DateTimeFormat().resolvedOptions().timeZone}（不晚于快照观察时间与当前时间）</p>
          {dateConflict && <p role="alert">快照观察时间早于首次登记日期，请核对原交付和快照。</p>}
          {!!chosen.timeHistory?.length&&
            <details><summary>历次时间凭据 · {chosen.timeHistory.length}</summary>{chosen.timeHistory.map(item => <p
              key={item.revision}>v{item.revision} · {item.reportedAt} · {item.evidence} · 登记于 {localTime(item.recordedAt)}</p>)}</details>}
          <form onSubmit={(e) => {
            e.preventDefault()
            const f = new FormData(e.currentTarget)
            void write(simulated?'/publications/simulation-time':'/publications/time',{ publicationId: chosen.publicationId, bindingGeneration: chosen.bindingGeneration,
              baseRevision: chosen.timeHistory?.[0]?.revision ?? 0, publishedAt: zonedInput(val(f,'published')), evidence: val(f,'evidence') })
          }}>
            <label>{simulated?'演练发表时间':'实际发表时间'} <input className="sm-field" type="datetime-local" name="published" step="1" required
              min={declaredDay ? declaredDay+'T00:00:00' : undefined}
              max={upperTime}/></label>
            <label>{simulated?'演练时间凭据':'实发时间凭据'} <input className="sm-field" name="evidence" required maxLength={2000}/></label>
            <button className="sm-btn sm-btn--primary" disabled={dateConflict}>{simulated?'确认演练时间':chosen.publishedAt ? '确认更正时间' : '确认实发时间'}</button>
          </form>
        </section>}
        {!chosen&&<nav className="fw-nav" aria-label="反馈记录">
          {(['记录与更正','窗口报告'] as const).map(name=><button key={name} type="button"
            aria-pressed={tab===name} onClick={()=>go(name)}>{name}</button>)}
        </nav>}
        {chosen&&<div hidden={tab!=='指标概览'} className="fw-pane">
          {historical&&tab==='指标概览'&&<FeedbackWechatStatistics key={chosen.publicationId+':'+view.bindingGeneration}
            account={account} generation={view.bindingGeneration} publication={chosen.publicationId}/>}
          <WorkWindow clock={clock} key={'window:' + chosen.publicationId + ':' + (chosen.timeHistory?.[0]?.revision ?? 0) + ':' + (observations[0]?.observationId || '')} work={chosen} view={view}/>
          <div className="sm-actions">
            <button type="button" className="sm-btn sm-btn--primary" onClick={()=>record('手动录入')}><IconPlus size={16}/>录入指标</button>
            <button type="button" className="sm-btn" onClick={()=>record('批量导入')}>批量导入</button>
            <button type="button" className="sm-btn sm-btn--ghost" onClick={()=>record('观察历史')}>观察历史 · {observations.length}</button>
          </div>
          {chosen&&<details><summary>{simulated?'演练来源与交付版本':'来源与交付版本'}</summary><p>快照 {chosen.publicationId}{chosen.observedAt&&' · '+localTime(chosen.observedAt)}</p><p>{originLabels[chosen.source]} · {chosen.evidence} · {simulated?<span>演练链接 {chosen.workLink}</span>:<a href={chosen.workLink} target="_blank" rel="noreferrer">作品链接</a>}</p>
            {chosen.manuscriptId?<>
              <p>日历人工登记 · 平台未核验 · 第 {chosen.bindingGeneration} 代 {chosen.declaredSubject} · 审核 v{
                chosen.reviewedRevision
              } · 登记 v{chosen.manuscriptRevision}</p>
              <a href={'#/manuscripts/'+chosen.manuscriptId+'/'+chosen.manuscriptVariantId}>查看原稿</a>
              <pre style={{ whiteSpace:'pre-wrap' }}>{chosen.actualText}</pre>
              <p>登记正文摘要 {chosen.actualBodySha256}</p>
            </>:chosen.operationId?<>
              <p>原发布操作 {chosen.operationId} · 绑定代次 {chosen.bindingGeneration}</p>
              <p>原提交标题 {chosen.deliveredTitle}</p><p>原请求载荷摘要 {chosen.payloadSha256}</p>
              {historical?<><p>公众号作品 {chosen.platformWorkId} · 原存稿第 {chosen.originalGeneration} 代 · 核实第 {chosen.bindingGeneration} 代</p>
                <p>仅确认后台历史发表记录和标题。公众可访问性、正文一致性和发布人均未核实。</p>
                <p>核实摘要 {chosen.readbackSha256}</p></>:<p>平台回执确认已发表。平台正文尚未采集。</p>}
            </>:<>
              <p>原工作 {chosen.workId} · 交付版本 {chosen.versionId}</p><p>交付标题 {chosen.deliveredTitle} · {simulated?'演练':'实发'}标题 {chosen.actualTitle}</p>
              <a href={'/api/creatives/versions/'+chosen.versionId+'/files/body'} target="_blank" rel="noreferrer">打开交付原文</a>
              {chosen.sameAsDelivered?<p>本次观察声明{simulated?'演练':'实发'}正文与交付原文一致。</p>:<pre style={{ whiteSpace:'pre-wrap' }}>{chosen.actualText}</pre>}
              <p>交付摘要 {chosen.deliveredBodySha256}</p><p>{simulated?'演练':'实发'}摘要 {chosen.actualBodySha256}</p>
            </>}</details>}
        </div>}
        <div className="fw-pane" hidden={tab!=='记录与更正'}>
          <Switcher label="记录方式" items={deliveryId?recording.slice(0,3):recording} value={section} choose={setSection}/>
          {!deliveryId&&section==='采集对账'&&tab==='记录与更正'&&<FeedbackInbox key={view.bindingGeneration} accountId={account}
            generation={view.bindingGeneration} manual={()=>record('批量导入')} refresh={()=>setRefresh(n=>n+1)}
            scope={queueScope} epoch={refresh+newRecord} saveReading={(body,task)=>write('/observations',body,task)}
            openWork={(id,clock)=>{
              setPub(id);setChoice('');setReview('独立比较');go('指标概览')
              if(clock)setTool('time')
              panel.current?.scrollIntoView({ block:'start' })
            }}
            report={(id)=>{setChoice(id);go('窗口报告')}}/>}
          <div hidden={section!=='手动录入'}>
            <p>按来源凭据填写起止时间和区间值。已有记录请从「观察历史」更正。</p>
            <form key={'manual:' + chosen?.publicationId + ':' + newRecord} onSubmit={(e)=>{e.preventDefault();const f=new FormData(e.currentTarget);void write('/observations',{
              eventId:val(f,'event'),revision:Number(val(f,'revision')),supersedes:val(f,'supersedes'),reason:val(f,'reason'),scope:observationScope,
              publicationId:observationScope==='work'?chosen?.publicationId:null,externalRef:observationScope==='unmapped'?val(f,'ref'):'',metric,
              windowStart:time(f,'start'),windowEnd:time(f,'end'),observedAt:time(f,'at'),sourceReceivedAt:val(f,'received')?time(f,'received'):null,
              value:num(f,'value'),missingReason:val(f,'missing'),denominatorValue:metric==='engagement_rate'?num(f,'denominator'):null,source:val(f,'source'),evidence:val(f,'evidence') })}}>
              {deliveryId?null:<label>观察归属 <select className="sm-field" value={scope} onChange={(e)=>{
                setScope(e.target.value)
                if(e.target.value==='work'&&metric==='followers')setMetric('valid_questions')
              }}>{Object.entries(labelScope).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label>}
              {observationScope==='unmapped'&&<label>待映射的外部标识 <input className="sm-field" name="ref" required/></label>}
              <label>指标口径 <select className="sm-field" value={metric} onChange={e=>setMetric(e.target.value)}>{Object.entries(view.metrics).filter(([key])=>!key.startsWith('point_')&&(observationScope!=='work'||key!=='followers')).map(([k,v])=><option key={k} value={k}>{v.name} · {v.unit}</option>)}</select></label>
              {observationScope==='work'&&!chosen && <p>先登记或选择作品快照，才能保存作品指标。</p>}
              {observationScope==='unmapped' && <p>未映射的观察保留在列表中，暂不计入窗口报告。</p>}
              <div className="fw-presets sm-actions">{observationScope==='work'&&chosen&&<button type="button" className="sm-btn" onClick={(e)=>{
                const form=e.currentTarget.form!
                const { start,end }=completedWeek();
                (form.elements.namedItem('start') as HTMLInputElement).value=start;
                (form.elements.namedItem('end') as HTMLInputElement).value=end
              }}>填入最近7个已结束自然日</button>}
              {observationScope === 'work' && chosen && feedbackPeriods(chosen,now).map(period =>
                <button key={period.label} type="button" className="sm-btn" disabled={!period.ready}
                  onClick={(event) => {
                    const form = event.currentTarget.form!
                    for (const key of ['start','end'] as const) {
                      const field = form.elements.namedItem(key) as HTMLInputElement
                      field.value = localField(period[key])
                    }
                  }}>填入{simulated?'演练':'发表后'} {period.label}{!period.ready && '（未结束）'}</button>)}
              </div>
              <label>窗口开始 <input className="sm-field" name="start" type="datetime-local" step="any" required/></label><label>窗口结束 <input className="sm-field" name="end" type="datetime-local" step="any" required/></label>
              <label>观察时间 <input className="sm-field" name="at" type="datetime-local" required defaultValue={localDateTime()}/></label><label>来源接收时间 <input className="sm-field" name="received" type="datetime-local"/></label>
              <label>来源事件编号 <input className="sm-field" name="event" required placeholder="来源中唯一的记录编号"/></label>
              <input type="hidden" name="revision" value="1"/>
              <label>{metric==='engagement_rate'?'互动次数':'指标值'}（空白表示缺失） <input className="sm-field" name="value" type="number" min="0"/></label>
              <label>缺失原因<input className="sm-field" name="missing" placeholder="缺数时填写，真实零值请填 0" maxLength={1000}/></label>
              {metric==='engagement_rate'&&<label>曝光分母 <input className="sm-field" name="denominator" type="number" min="0"/></label>}
              <ObservationSourceFields simulation={observationScope==='work'&&simulated}/><button className="sm-btn sm-btn--primary"  disabled={observationScope==='work'&&!chosen}>保存指标观察</button>
            </form>
          </div>
          <div hidden={section!=='批量导入'}>
            <FeedbackImport key={'import:'+account+':'+view.bindingGeneration} accountId={account} accountName={view.accountName}
              bindingGeneration={view.bindingGeneration} deliveryId={deliveryId} write={write} metrics={view.metrics}
              publications={publications}/>
          </div>
          <div hidden={section!=='观察历史'}>
            <ObservationList deliveryId={deliveryId} observations={observations} metrics={view.metrics} publications={publications}
              bindingGeneration={view.bindingGeneration} write={write}/>
          </div>
        </div>
        {communitySeen&&chosen&&<div hidden={tab!=='评论'} className="fw-pane" key={'community:'+chosen.publicationId}>
          <CommunityPanel account={account} publication={chosen.publicationId}/>
          {chosen?.workId&&<details><summary>{simulated&&'演练 · '}读者问题与后续工作</summary>
            <form onSubmit={(e)=>{e.preventDefault();const f=new FormData(e.currentTarget)
              void write('/questions',{ publicationId:chosen.publicationId,questionKey:val(f,'key'),text:val(f,'text'),
                observedAt:time(f,'at'),source:val(f,'source'),evidence:val(f,'evidence') })}}>
              <label>问题来源编号 <input className="sm-field" name="key" required/></label><label>问题原文 <textarea className="sm-field" name="text" required/></label>
              <label>收到问题时间 <input className="sm-field" name="at" type="datetime-local" defaultValue={localDateTime()} required/></label>
              <ObservationSourceFields simulation={simulated}/><button className="sm-btn">保存读者问题</button>
            </form>
            {view.questions.filter(q=>q.publicationId===chosen.publicationId).map(q=><article key={q.questionId}
              data-reader-question={q.questionKey}>
              <p>{q.text} · {q.evidence} · 原工作 {q.workId}</p>
              {q.disposition?<p>{q.disposition.action==='continue'?'已续接原工作 '+q.disposition.workId:'已建新机会 '+q.disposition.opportunityId} · {q.disposition.actor} · {q.disposition.reason}</p>:
                <form onSubmit={(e)=>{e.preventDefault();const f=new FormData(e.currentTarget)
                  void write('/questions/'+q.questionId+'/route',{ action:val(f,'action'),actor:val(f,'actor'),reason:val(f,'reason') })}}>
                  <label>后续归属 <select className="sm-field" name="action"><option value="continue">续接原工作</option><option value="opportunity">建立衍生机会</option></select></label>
                  <label>处置人 <input className="sm-field" name="actor" required/></label><label>选择理由 <input className="sm-field" name="reason" required/></label><button className="sm-btn">确认问题归属</button>
                </form>}
            </article>)}
          </details>}
        </div>}
        <section aria-label="窗口报告" hidden={tab!=='窗口报告'&&tab!=='改进试验'} className="fw-pane">
          {!reports.length?<div className="fw-first"><h3>暂无窗口报告</h3><p>先录入一条作品观察，保存后即可核对报告和原始依据。</p>
            <button className="sm-btn" type="button" onClick={()=>record('手动录入')}>录入指标</button></div>:
            <><SettingsSelect label="报告版本" value={report?.reportId??''} onChange={setChoice}
              options={[...(!report?[{ value:'',label:'选择其他窗口报告' }]:[]),...reports.map(r=>({ value:r.reportId,
                label:[r.inputManifest.definition.name,labelDate(r.inputManifest.windowEnd)+' 截止',basisLabels[r.observationBasis],'v'+r.version].join(' · ') }))]}/>
            {report&&<>
              <div hidden={tab!=='窗口报告'} className="fw-pane">
                {chosen && !chosenInReport && <p role="status">此报告未纳入当前作品。</p>}
                <div className="sm-actions">
                  {priorReport&&<button className="sm-btn" type="button" onClick={()=>setChoice(priorReport.reportId)}>查看上一版 · v{priorReport.version}</button>}
                  {nextReport&&<button className="sm-btn" type="button" onClick={()=>setChoice(nextReport.reportId)}>查看下一版 · v{nextReport.version}</button>}
                </div>
                <ReportOverview report={report} publications={view.publications} observations={view.observations}/>
                <button type="button" className="sm-btn" onClick={()=>void reproduce(report.reportId)}>按原输入复算</button>
                {verified===report.reportId&&<p role="status">已按冻结输入复算一致</p>}
                {!deliveryId&&chosen&&!simulated&&report.observationBasis==='observed'&&chosenInReport&&<ReportIdeaLink key={report.reportId+':'+chosen.publicationId}
                  account={account} reportId={report.reportId} publicationId={chosen.publicationId}/>}
                {openStudy&&chosen&&chosenInReport&&report.inputManifest.scope==='work'&&<PublicationResearch
                  key={report.reportId+':'+chosen.publicationId} account={account} generation={view.bindingGeneration}
                  reportId={report.reportId} publicationId={chosen.publicationId} openStudy={openStudy}
                  inputs={report.inputManifest.inputs.filter(i=>i.publicationId===chosen.publicationId)}/>}
                {chosenInReport&&chosen?.workId&&<button type="button" className="sm-btn sm-btn--primary" onClick={()=>go('改进试验')}>从这份报告改进</button>}
              </div>
              {trialsSeen&&<div hidden={tab!=='改进试验'} className="fw-pane">
                {chosenInReport&&!simulated&&report.observationBasis==='observed'&&<Switcher label="改进路径"
                  items={['独立比较','短期经验'] as const} value={review} choose={setReview}/>}
                {!chosen?.workId&&<p>平台原操作需关联创意工作后才能开展独立比较。</p>}
                {review==='短期经验'&&<>
                  {chosen&&!simulated&&report.observationBasis==='observed'&&chosenInReport&&<FeedbackLearning account={account} publicationId={chosen.publicationId} reportId={report.reportId}
                    onTrial={(seed)=>{setLearning(seed?{ publicationId:chosen.publicationId,reportId:report.reportId,seed }:null);if(seed)setReview('独立比较')}} inline/>}
                </>}
                {(review==='独立比较'||simulated||report.observationBasis!=='observed')&&<>
                  {chosen?.workId&&(chosenInReport
                    ? <ImprovementTrials key={account+':'+report.reportId+':'+chosen.publicationId+':'+(learning?.seed.id??'')}

                      seed={learning?.reportId===report.reportId&&
                        learning.publicationId===chosen.publicationId?learning.seed:undefined} account={account}
                      publication={chosen.publicationId} report={report.reportId} questions={view.questions}/>
                    : <p>请选择包含当前作品的报告，或切换到报告中的作品，再提出改进。</p>)}
                </>}
              </div>}
            </>}</>}
        </section>
      </fieldset>}
    </>}
  </section>
}

function WorkWindow({ work, view, clock }: { work: Publication; view: View; clock: React.ReactNode }) {
  const demo = work.source === 'simulation'
  const recent = view.observations.find(row=>row.scope==='work'&&row.publicationId===work.publicationId&&
    (row.observationBasis==='simulation')===demo&&Date.parse(row.observedAt)>=Date.parse(row.windowEnd))
  const [period, setPeriod] = useState(recent?'最近记录':'近 7 个自然日')
  const [custom,setCustom]=useState(completedWeek)
  const [, refreshDay] = useState(0)
  const week = completedWeek()
  useEffect(() => {
    const midnight = new Date()
    midnight.setHours(24, 0, 0, 0)
    const timer = window.setTimeout(()=>refreshDay(day=>day+1), midnight.getTime()-Date.now())
    return ()=>window.clearTimeout(timer)
  }, [week.end])
  const periods = feedbackPeriods(work)
  const active=periods.find(p=>p.label===period)
  const { start,end }=period==='自定义'?custom:period==='最近记录'&&recent?{ start:recent.windowStart,end:recent.windowEnd }:active??week
  const { latest, issue } = demo ? rehearsalWindow(work, view.observations, start, end) : workWindow(view.accountId, work,
    view.publications, view.observations, start, end)
  return <section aria-label={demo?'单篇演练观察':'单篇实际观察'} className="fw-window">
    <div className="fw-window-bar">
      <SettingsSelect label="观察窗口" className="fw-period" value={period} onChange={setPeriod} options={[
        ...(recent?[{ label:'最近记录',value:'最近记录' }]:[]),
        ...periods.map(row=>({ label:(demo?'演练后 ':'发表后 ')+row.label+(row.ready?'':' · 观察中'),value:row.label })),
        { label:'近 7 个自然日',value:'近 7 个自然日' },{ label:'自定义区间',value:'自定义' },
      ]}/>
      <p className="fw-range-copy" title={localTime(start)+' 至 '+localTime(end)}>{rangeLabel(start,end)}</p>
      {clock}
    </div>
    {period==='自定义'&&<div className="fw-range">
      <label>查询开始<input className="sm-field" type="datetime-local" step="any" value={start} onChange={e=>setCustom({ ...custom,start:e.target.value })}/></label>
      <label>查询结束（不含）<input className="sm-field" type="datetime-local" step="any" value={end} onChange={e=>setCustom({ ...custom,end:e.target.value })}/></label>
    </div>}
    {active&&!active.ready?<p role="status">观察中，窗口将在 {labelDate(active.end)} 结束。</p>:issue?<p role="alert">{issue}</p>:<>
      <dl className="fw-kpis">
        {['views','impressions','engagement_rate','valid_questions'].filter(key=>view.metrics[key]).map((key)=>{
          const definition=view.metrics[key]
          const row=latest.get(key)
          const rate=definition.aggregation==='pooled_percent'
          const value=rate && row?.value!=null ? (row.denominatorValue ? 100*row.value/row.denominatorValue : null) : row?.value
          const unavailable=rate&&row?.denominatorValue===0
          return <div key={key}>
            <dt>{definition.name}</dt>
            <dd data-empty={value==null} aria-label={unavailable?'曝光为零，比率无定义':value==null?'缺失':undefined}>
              {unavailable?'无定义':value==null?'—':amount(value)+(rate?'%':'')}</dd>
            {row?.missingReason&&<p className="fw-missing" title={row.missingReason}>{row.missingReason}</p>}
            {rate&&row&&<p>互动 {amount(row.value)} / 曝光 {amount(row.denominatorValue)}</p>}
          </div>
        })}
      </dl>
      {!latest.size?<p>暂无完整观察。横线表示缺失，实测零值显示为 0。</p>:
        <details className="fw-evidence"><summary>指标依据 · {latest.size} 项</summary>
          {[...latest].map(([key,row])=><p
            key={key}>{view.metrics[key]?.name||key} · {originLabels[row.source]} · v{row.revision} · {row.evidence}
            {row.missingReason&&' · '+row.missingReason} · {localTime(row.observedAt)} · {row.eventId}</p>)}
        </details>}
    </>}
  </section>
}

function ReportOverview({ report, publications, observations }: {
  report: Report
  publications: Publication[]
  observations: Observation[]
}) {
  const { inputManifest: manifest, result } = report
  const { inputs, definition } = manifest
  const records = new Map(observations.map(row => [row.observationId,row]))
  const titles = new Map(publications.map(p => [p.publicationId, p.actualTitle]))
  const rate = definition.aggregation === 'pooled_percent'
  const point = definition.aggregation==='point'
  const sources = point ? report.observationBasis==='simulation'?'本地演练快照':'绑定账号平台采集' : reportSources(inputs)
  const simulated = new Set(publications.filter(p => p.source === 'simulation').map(p => p.publicationId))
  const hasSimulatedWork = inputs.some(i => i.publicationId && simulated.has(i.publicationId))
  return <>
    <h3 className="sm-section-title">{basisLabels[report.observationBasis]} · {definition.name} · {labelScope[manifest.scope]} · v{report.version}</h3>
    {report.observationBasis === 'mixed' && <p role="status">该历史报告合并了实际与演练数据。原结果可复算，请按各自口径查看后续报告。</p>}
    <p>{point?'采集时点 '+localTime(manifest.windowStart):localTime(manifest.windowStart)+' 至 '+localTime(manifest.windowEnd)}（本机时间）</p>
    <p className={hasSimulatedWork || inputs.some(i => i.source === 'simulation') ? 'feedback-simulated' : ''}>
      观察来源 · {sources}{hasSimulatedWork && ' · 含演练作品'} · {manifest.scope === 'work' ? '合计 ' + inputs.length + ' 件作品' : '账号汇总'}
    </p>
    <dl className="insight-metrics" data-long={amount(result.value).length > 8}>
      <div><dt>结果</dt>{' '}<dd>{rate && result.denominator === 0 ? '无定义' : amount(result.value)}{result.value != null && <small> {definition.unit}</small>}</dd></div>
      <div><dt>有值 / 纳入</dt><dd>{result.known} / {result.included}</dd></div>
      <div><dt>缺失</dt><dd>{result.missing}</dd></div>
    </dl>
    {point?<p>账号时点总量，不参与作品区间汇总。</p>:<p>分母 {amount(result.denominator)}（{definition.denominator}） · {rate ? '合计互动次数 ÷ 合计曝光次数' : '有值记录求和'}</p>}
    {rate && !result.denominator && <p>{result.denominator===0?'曝光分母为 0，互动率无定义。':'缺少有效曝光分母，无法计算互动率。'}</p>}
    <p>{report.reason} · {result.interpretation}</p>
    <details>
      <summary>冻结的报告输入</summary>
      <p>修订事件 {report.changedByEvent} · 报告 {report.reportId}</p>
      {report.previousReportId && <p>上一报告 {report.previousReportId}</p>}
      <p>{manifest.windowStart} 至 {manifest.windowEnd}</p>
      <p>清单摘要 {report.inputManifestSha256}</p>
      {inputs.map(i => <article key={i.observationId}>
        <h4>{i.publicationId ? titles.get(i.publicationId) ?? '作品' : '账号级'} · {readingSources[i.source]}</h4>
        <p>{i.eventId} v{i.revision}{i.supersedes && ' · 更正 ' + i.supersedes} · {i.evidence}</p>
        {records.has(i.observationId)&&<p>原记录 {amount(records.get(i.observationId)?.value)}
          {rate && ' / 曝光 ' + amount(records.get(i.observationId)?.denominatorValue)}
          {records.get(i.observationId)?.missingReason && ' · ' + records.get(i.observationId)?.missingReason}</p>}
        {i.publicationId && <p>作品快照 {i.publicationId}</p>}
        <p>输入摘要 {i.sha256}</p>
      </article>)}
    </details>
  </>
}

function ObservationList({ deliveryId, observations, metrics, publications, write, bindingGeneration }:
  Pick<View, 'observations'|'metrics'|'publications'|'bindingGeneration'> & {
    deliveryId?:string
    write:(path:string,body:Record<string,unknown>)=>Promise<boolean|undefined>
  }) {
  const [pendingOnly,setPendingOnly] = useState(false)
  const superseded = new Set(observations.map(row=>row.supersedes).filter(Boolean))
  const linked = new Map(observations.filter(row=>row.mappedFrom).map(row=>[row.mappedFrom!.observationId,row]))
  const current = (row:Observation) => !superseded.has(row.eventId)&&!linked.has(row.observationId)
  const pending = observations.filter(row=>row.scope==='unmapped'&&current(row))
  const [query, setQuery] = useState('')
  const [source, setSource] = useState('')
  const titles = new Map(publications.map(p => [p.publicationId, p.actualTitle]))
  const matches = (pendingOnly?pending:observations).filter(o => (!source || source === o.source) &&
    [o.eventId, o.externalRef, o.evidence, metrics[o.metric]?.name, labelScope[o.scope], o.publicationId && titles.get(o.publicationId)]
      .some(s => s?.toLowerCase().includes(query.trim().toLowerCase())))
  const { rows,pager,resetPage } = useFeedbackPage(matches)
  return <section className="fw-history">
    <h3>{deliveryId?'本次交付的观察':'观察列表与未映射项'}（{observations.length}）{pending.length>0&&' · '+pending.length+' 条待关联'}</h3>
    {!observations.length ? <p>暂无记录，可手动录入或批量导入表格。</p> : <>
      <div className="sm-actions matrix-filter">
        {!deliveryId&&<button className="sm-btn" aria-pressed={pendingOnly} onClick={()=>{resetPage();setPendingOnly(!pendingOnly)}}>
          {pendingOnly?'显示全部观察':'只看待关联（'+pending.length+'）'}</button>}
        <input className="sm-field" type="search" aria-label="搜索指标观察" placeholder="作品、指标、事件或凭据" value={query} onChange={(e) => {resetPage();setQuery(e.target.value)}}/>
        <select className="sm-field" aria-label="按来源筛选观察" value={source} onChange={(e) => {resetPage();setSource(e.target.value)}}>
          <option value="">全部来源</option>
          {Object.entries(readingSources).map(([key, name]) => <option value={key} key={key}>{name}</option>)}
        </select>
      </div>
      {pager}
      {!matches.length ? <p role="status">无匹配观察，请修改搜索词或来源。</p> :
        <table className="insight-table feedback-observations" aria-label="指标观察明细">
          <thead><tr><th scope="col">归属与指标</th><th scope="col">观察值</th><th scope="col">来源与凭据</th></tr></thead>
          <tbody>{rows.map(o => <tr key={o.observationId} data-feedback-event={o.eventId}>
            <th scope="row">{metrics[o.metric]?.name}<p>{labelScope[o.scope]}{o.publicationId ? ' · ' + (titles.get(o.publicationId) ?? o.publicationId) : o.externalRef && ' · ' + o.externalRef}</p></th>
            <td>{o.metric === 'engagement_rate' ? '互动 ' + amount(o.value) + ' / 曝光 ' + amount(o.denominatorValue) : amount(o.value)}
              {o.metric==='engagement_rate'&&o.denominatorValue===0&&<p>比率无定义</p>}
              {o.missingReason&&<p>缺失 · {o.missingReason}</p>}</td>
            <td><details>
              <summary>{o.observationBasis==='simulation'?'演练 · ':''}{readingSources[o.source]} · v{o.revision}</summary>
              {o.importReceipt&&<p>导入人 {o.importReceipt.actor} · 行 {o.importReceipt.row} · 文件摘要 {o.importReceipt.sheetSha256}</p>}
              {o.mappedFrom&&<p>由 {o.mappedFrom.actor} 从 {o.mappedFrom.eventId} 关联 · {o.mappedFrom.reason}</p>}
              <p>{o.eventId}{o.supersedes && ' · 更正 ' + o.supersedes} · {o.evidence} {o.reason}</p>
              <p>{o.metric.startsWith('point_')?'账号时点 '+o.observedAt:'窗口 '+o.windowStart+' 至 '+o.windowEnd}</p>
              <p>观察 {o.observedAt} · 来源接收 {o.sourceReceivedAt??'未知'} · 本地入账 {o.recordedAt}
                {!o.metric.startsWith('point_') && o.sourceReceivedAt && Date.parse(o.sourceReceivedAt)>Date.parse(o.windowEnd) ? ' · 窗口结束后收到' : ''}</p>
            </details>
            {linked.has(o.observationId)&&<p>已关联 · {titles.get(linked.get(o.observationId)!.publicationId!)}</p>}
            {superseded.has(o.eventId)&&<p>已有更新修订</p>}
            {current(o)&&!o.metric.startsWith('point_')&&<ReviseReading row={o} all={observations} publications={publications} write={write}
              bindingGeneration={bindingGeneration}/>}
            </td>
          </tr>)}</tbody>
        </table>}
    </>}
  </section>
}
