import { YuanInput } from './YuanInput'
import { formatFen, parseYuan, yuanText } from '../lib/money'
import RunComposition from './RunComposition'
import { displayName } from '../lib/skillDisplayNames'
import { localMoment } from '../lib/localMoment'
import './WorkRunPanel.css'
import WorkEffectRecovery from './WorkEffectRecovery'
import { listenForRequest } from '../lib/runRequestFocus'
import { pendingCommandKey,readPendingCommand,storePendingCommand } from '../lib/pendingCommand'
import RequirementsCheck from './RequirementsCheck'
import type { GenerationCheck, GenerationContract } from '../lib/generationContract'
import NodeContext from './NodeContext'
import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiError, onAccountBindingChange, onAccountSelectionChange, request } from '../lib/api'
import { StylePreview } from './PackageStyleReferences'
import type { StyleReference } from './PackageStyleReferences'

type Compilation = {
  skill:string
  compileId: string
  outputName: string
  definitionVersion: number
  packageVersion: number
  selectionManifest:{ assetId:string;assetVersion:number }
}
type Manifest = {
  selection?:{ parentManifest?:string }
  references:{ kind:string;key:string;version:number;styleReference?:StyleReference }[]
  manifestId: string
  workId: string
  branch: string
  purpose: string
  ready: boolean
  packageVersion: number
}
type Artifact = { id?:string; name?:string; mime?:string; path?: string; digest?: string; sha256?: string; size?: number; content?: string }
type Ticket = {
  ticketId:string
  notBefore?:number
  quoteCents?:number
  priority:number
  entered:number
  deadline:string
  aging:number
  rank?:number
  urgent:boolean
  weight:number
  recent:number
  used:number
  limit:number|null
  wait:string
  ahead?:string
  href?:string
}
type RunNode = {
  ticket?:Ticket
  reserved?:Ticket & { requestId:string }
  leaseUntil?:number
  lateArtifact?:Artifact
  requestWait?:string
  stageManifestId?:string
  nodeCheck?: { artifactId:string; blocked:boolean; checks:GenerationCheck[]; counts:Record<string,number> }
  kind?:string
  dependsOn?:string[]
  key: string
  label: string
  state: string
  generation: number
  attemptId?: string
  artifact?: Artifact | string | null
  actor?: string
  minutes?: number
  changes?: string
  reason?: string
}
type PriorOutput = { node:string;label:string;generation:number;artifact:Artifact }
type StepChoice = {
  question?:{ id:string;actor:string;reason:string }
  cover?:{ assetId:string;assetVersion:number;sourceSha256:string;frame:string }
}
type Plan = {
  steps?:Record<string,StepChoice>
  answer?:string
  actor?:string
  graph?:Record<string,{ label:string;dependsOn:string[] }>
  reused?:PriorOutput[]
  invalidated?:PriorOutput[]
  supplementManifestId?:string
  newMaterials?:{ kind:string;key:string;version:number }[]
  revision: number
  evidence?: string
  added?: string[]
  affected?: string[]
  budgetCents: number
}
type ExternalRequest = {
  cover?:StepChoice['cover']
  admission?:{
    budgetCents:number|null
    bindingGeneration:number|null
    controlEpoch:number|null
    authorizedAt:string|null
    model:string|null
    ceiling:number|null
  }|null
  planRevision?:number
  stageManifestId?:string
  requestId:string
  node:string
  generation:number
  attemptId?:string
  state:string
  processTreeEnded?:boolean
  reason?:string
  feeStatus?:string
  feeCents?:number|null
  reservedFeeCents?:number|null
  mode?:string
  feeEvidence?:{ actor:string; billLine:string; evidence:string; recordedAt:string }|null
  sessionId?:string
  callId?:string
  turnId?:string
  callIds?:string[]
  modelAttemptId?:string
}
type Slot={ used:number;limit:number|null;wait:string;ceiling?:number;holders:{ href?:string;requestId:string }[] }
type BaselineInputs={
  accountId:string
  bindingGeneration:number
  workId:string
  runId:string
  packageVersion:number
  day:string|null
  blockers:string[]
  assets:{ id:string;name:string;version:number;original:boolean }[]
}
type BaselineSide={
  package:number
  method:number
  skill:string
  assetVersion:number
  assetId:string
  size:number
  pixelBudget:number
  sourceDigest:string
  coverDigest:string
}
type Comparison={
  dependencies?:{ before:BaselineSide|null;after:BaselineSide;packageFields:string[];previousCompileId:string }
  assetNames?:{ before?:string;after?:string }
  compileId?:string
  blockers?:string[]
  canStart?:boolean
  day?:string|null
  digest:string
  outstanding:boolean
  newPrimary:boolean
  newPackage:number
  newMethod:number
  previousManifestId:string
  manifestId:string
  brief?:{ original:number;current:number;changed:string[] }
  creative?:{ id:string;number:number;approved:boolean }
  options:{ node:string;label:string;eligible:boolean;reason:string;artifactId:string|null;name?:string }[]
}
type Run = {
  assetId:string
  cancelled?:{ reason:string }
  outcomes?:{
    id:string
    number:number
    reviewers:string[]
    items:{ delivery:string;publication?:string;simulation:boolean;question?:string;actor?:string;signal?:string }[]
  }[]
  origin?:{
    source:string
    signal:string
    signalRevision:number
    match:string
    opportunity:string
    decision:string
    decisionRevision:number
    allocation:string
    allocationVersion:number
    bindingGeneration:number
  }
  comparison?:Comparison
  carried?:string[]
  baselineManifestId:string
  queue:{
    primaryModel?:string|null
    choices?: { model:string;choice:string;ceiling:number;primary:string;protocol:string;endpointId:string }[]
    deadline:string
    day:string
    reviewMinutes:number
    reservedCents:number
    resumeHref?:string
    model:Slot
    render:Slot
    fence?:string
  }
  control:{ epoch:number;reason?:string }
  previousRun?:string
  baselineReason?:string
  successor?:string
  brief?:{ original?:number;current?:number;changed:string[];blocking:boolean }
  fees:{ actual:number;reserved:number;unbounded:number }
  generationContract?: GenerationContract
  id: string
  workId: string
  accountId: string
  reservationId: string
  compileId: string
  manifestId: string
  branch: string
  packageVersion: number
  methodVersion: number
  revision: number
  budgetCents: number
  unreportedFees?: number
  release?:{ releaseId:string;decisionId?:string;packageVersion?:number;field:string;fieldSha256:string;reservedFen:number }|null
  state: string
  nodes: RunNode[]
  plans: Plan[]
  attempts: object[]
  requests: ExternalRequest[]
  events: object[]
}
type Payload = Record<string,unknown>
type Submit = (payload: Payload) => Promise<void>
const post = (data: unknown) => ({ method:'POST',headers:{ 'Content-Type':'application/json' },body:JSON.stringify(data) })
const message = (e: unknown) => e instanceof Error ? e.message : '读取失败'
const states:Record<string,string> = {
  cancelled:'已取消', needs_image:'等补图', awaiting_reconciliation:'制作结果待核对', active:'进行中', ready:'可领取', pending:'待处理', waiting:'等待前置', claimed:'已领取', running:'执行中',
  complete:'原结果待接管',dispatching:'等待确认接收', completed:'执行完成', adopted:'已采用', failed:'失败', unknown:'结果待核查',
  result_stale:'旧结果已保留', not_submitted:'未发出', simulated:'模拟费用', no_charge:'无费用', recorded:'已记录',
  unreported:'执行结果已返回，费用待核对',operator_reported:'人工已核账',local:'本地处理',
  stopped:'已确认停止', stop_requested:'停止已请求', stopping:'正在确认停止', manual:'待人工接手', handoff:'已交接', superseded:'已由后续运行接替', paused:'已暂停',
}
function missingInput(m:Manifest,c?:Compilation) {
  if (!m.ready) return '上下文缺少有效输入'
  if (!c) return ''
  if (c.packageVersion!==m.packageVersion) return '包版本不同'
  const primary=m.references.find(r=>r.kind==='asset')
  if (primary?.key!==c.selectionManifest.assetId||primary.version!==c.selectionManifest.assetVersion)
    return '素材或版本不同'
  return ''
}
const resultNotes = new Map([
  ['首图字节与原请求已核对，临时工作目录已释放','首图与提交时的原件一致'],
  ['正文已写入并复核摘要','正文已保存并核对'],
  ['已确认本次进程组退出，临时工作目录已释放，原请求和已保存文件保留','制作已停止，已保存的文件仍可查阅'],
  ['受理回执中断，须核对原请求','未确认是否已受理，请查回本次结果，避免重复提交'],
  ['原生请求或费用尚无可读回执','结果或费用待核实，请稍后查回'],
  ['原执行者已退出，未提交模型请求','本次任务已结束，尚未提交给模型'],
  ['原生会话仍在运行','正文仍在制作中'],
  ['核对原 DSH 请求','请核对上次模型提交结果'],
  ['DSH 未接收请求','模型服务尚未接收'],
  ['原进程组仍在运行','本机仍在制作'],
  ['无法核实所属进程组','暂时无法确认本机制作状态'],
  ['终止请求已提交，进程范围未确认退出','已申请停止，仍需确认是否已停止'],
  ['原首图回执、字节或使用资格不符','原首图或授权有变化，请核对后再使用'],
  ['原工作及固定编译、上下文准入','已确认制作方案和原始材料'],
])
const historyLabels:Record<string,string>={
  enqueued:'加入队列',dequeued:'退出队列',claimed:'领取步骤',execute_requested:'提交执行',reconcile_requested:'查询制作结果',receipt:'收到结果',
  stop_requested:'请求停止',human_adopted:'人工提交',adopted:'采用结果',adoption_rejected:'未通过检查',
  plan_revised:'调整计划',admitted:'确认制作版本',candidate_saved:'保留候选',late_evidence:'迟到结果',
  retry:'局部重试',handoff:'交接',fee_recorded:'登记费用',fee_reconciled:'核对费用',
  paused:'暂停',resumed:'恢复',superseded:'切换版本',continued:'后续运行',expired:'领取过期',
  release_pinned:'固定试用版',withdrawn_before_dispatch:'提交前撤回',superseded_receipt:'保留上次结果',
}
function Receipt({ name,items,nodes }:{ name:string;items:object[];nodes:RunNode[] }) {
  const [show,setShow]=useState(false)
  const [limit,setLimit]=useState(12)
  if (!items?.length) return null
  return <details onToggle={(e)=>{if(e.currentTarget===e.target)setShow(e.currentTarget.open)}}>
    <summary>{name}（{items.length}）</summary>
    {show&&items.slice(-limit).reverse().map((value,i)=>{
      const row=value as { kind?:string;state?:string;node?:string;created?:string;generation?:number }
      const code=row.kind||row.state||''
      const attempt=value as { actor?:string;attemptId?:string;leaseUntil?:number;requestId?:string }
      return <details key={items.length-i} className="wr-receipt">
        <summary>{historyLabels[code]||states[code]||'状态更新'} {nodes.find(n=>n.key===row.node)?.label}
          {row.generation?' · 步骤版本 '+row.generation:''}{row.created?' · '+localMoment(row.created):''}
        </summary>
        {!row.kind&&attempt.attemptId&&<>
          <p>执行者 {attempt.actor} · {attempt.leaseUntil?'领取有效至 '+localMoment(attempt.leaseUntil*1000):'领取已失效'}</p>
          {['withdrawn_before_dispatch','expired','claimed'].includes(code)&&<p>尚未提交</p>}
          {['running','unknown','stop_requested','dispatching'].includes(code)&&<p>本次制作仍待核对，请在「执行结果与费用」核查。</p>}
        </>}
        <RawReceipt value={value}/>
      </details>
    })}
    {show&&items.length>limit&&<button type="button" className="sm-btn" onClick={()=>setLimit(n=>n+12)}>查看较早记录</button>}
  </details>
}

function RawReceipt({ value }:{ value:object }){
  const [show,setShow]=useState(false)
  return <details onToggle={e=>setShow(e.currentTarget.open)}><summary>原始记录</summary>
    {show&&<pre>{JSON.stringify(value,null,2)}</pre>}</details>
}

type PreviewProps = { url:string;metadata:Artifact|string;late?:boolean }
function ArtifactPreview(props:PreviewProps) {
  const { url,metadata }=props
  const key=typeof metadata==='string'?metadata:metadata.sha256??metadata.digest??metadata.id
  return <ArtifactContent key={JSON.stringify([url,key])} {...props}/>
}

function ArtifactContent({ url,metadata,late=false }:PreviewProps) {
  const [open,setOpen]=useState(false)
  const [image,setImage]=useState('')
  const [body,setBody]=useState('')
  const [error,setError]=useState('')
  const [refresh,setRefresh]=useState(0)
  useEffect(()=>{
    if(!open)return
    const controller=new AbortController()
    let objectUrl=''
    async function read(){
      const reply=await fetch(url,{ cache:'no-store',signal:controller.signal })
      if(!reply.ok){
        const failure=await reply.json().catch(()=>({}))
        throw new Error(failure.detail||'当前无法读取此产物')
      }
      const blob=await reply.blob()
      if(controller.signal.aborted)return
      if(blob.type.startsWith('image/')){
        objectUrl=URL.createObjectURL(blob);setImage(objectUrl)
      }else if(blob.type.startsWith('text/')){
        const text=await blob.text()
        if(!controller.signal.aborted)setBody(text)
      }
    }
    void read().catch((e)=>{if(!controller.signal.aborted)setError(message(e))})
    const invalidate=()=>{setImage('');setBody('');setError('');setRefresh(n=>n+1)}
    const storage=(e:StorageEvent)=>{if(e.key==='sm_material_rights_change')invalidate()}
    window.addEventListener('storage',storage);window.addEventListener('focus',invalidate)
    const stopSelection = onAccountSelectionChange(invalidate)
    const stopBinding = onAccountBindingChange(invalidate)
    return ()=>{controller.abort();if(objectUrl)URL.revokeObjectURL(objectUrl)
      window.removeEventListener('storage',storage);window.removeEventListener('focus',invalidate)
      stopSelection();stopBinding()}
  },[open,url,refresh])
  return <details onToggle={(e)=>{
    if (e.target !== e.currentTarget) return
    setImage('');setBody('');setError('')
    setOpen(e.currentTarget.open)
  }}><summary>查看本步成果</summary>
    {image && <img src={image} alt={late?'待接管节点图片':'已采用节点图片'} style={{ maxWidth:'100%' }}/>}
    {body && <pre style={{ whiteSpace:'pre-wrap',overflowWrap:'anywhere' }}>{body}</pre>}
    {error && <p role="alert">{error}</p>}
    <a href={url} target="_blank" rel="noreferrer">{late?'下载待接管原件':'下载已采用原件'}</a>
    <details><summary>文件信息</summary>
      {typeof metadata==='object' && <p>{metadata.name}{metadata.size!=null&&' · '+metadata.size+' 字节'}</p>}
      <code>{typeof metadata==='string'?metadata:metadata.sha256}</code>
    </details>
  </details>
}

function NodeActions({ node,submit,artifactUrl,simulation,waiting,trial,locked,queue }: {
  queue:Run['queue']
  locked:boolean
  node:RunNode
  submit:Submit
  artifactUrl:string
  simulation:boolean
  waiting:string[]
  trial:boolean
}) {
  const [actor,setActor]=useState(node.state==='handoff' ? node.actor ?? '' : '')
  const [reason,setReason]=useState('')
  const [changes,setChanges]=useState('')
  const [draftGeneration,pinGeneration]=useState<number>()
  const stale=draftGeneration!==undefined && draftGeneration!==node.generation
  function editDraft(){
    if(node.state==='handoff')pinGeneration(previous=>previous??node.generation)
  }
  const [minutes,setMinutes]=useState('')
  const [content,setContent]=useState('')
  const [file,setFile]=useState<File|null>(null)
  const [fileError,setFileError]=useState('')
  const check=node.nodeCheck
  const candidate=check?.blocked ? artifactUrl+'?candidate='+encodeURIComponent(check.artifactId) : ''
  async function recoverCandidate() {
    try {
      const result=await fetch(candidate,{ cache:'no-store' })
      if(!result.ok)throw new Error('候选暂不可读，请核对工作账号和素材权限')
      const text=await result.text()
      setContent(previous=>previous || text)
      editDraft()
      setFileError('')
    } catch(error){ setFileError(message(error)) }
  }
  const localMode=node.kind==='cover' || node.key==='cover'?'local':'dsh'
  const manualTrial=trial&&localMode==='dsh'
  const [now,setNow]=useState(()=>Date.now())
  useEffect(()=>{
    if(!node.leaseUntil)return
    const delay=node.leaseUntil*1000-Date.now()
    const timer=window.setTimeout(()=>setNow(Date.now()),Math.max(0,delay)+10)
    return ()=>window.clearTimeout(timer)
  },[node.leaseUntil])
  const expired=!!node.leaseUntil&&node.leaseUntil*1000<=now
  const [mode,setMode]=useState(localMode)
  const [priority,setPriority]=useState(0)
  const [due,setDue]=useState('')
  const [quote,setQuote]=useState('')
  const ticket=node.ticket
  const wait=queue.fence||(mode==='simulation'&&localMode!=='local'?'':node.reserved?.wait??(localMode==='local'?queue.render.wait:queue.model.wait))
  const [fault,setFault]=useState('')
  async function handIn() {
    setFileError('')
    if(stale)return
    const common={ node:node.key,generation:draftGeneration??node.generation,action:'human',actor,changes,minutes:Number(minutes) }
    if(localMode!=='local'){await submit({ ...common,content });return}
    if(!file)return
    try{
      const base64=await new Promise<string>((resolve,reject)=>{
        const reader=new FileReader()
        reader.onload=()=>{
          const data=typeof reader.result==='string'?reader.result.split(',')[1]:''
          if(data)resolve(data)
          else reject(new Error('封面文件内容为空，请重新选择'))
        }
        reader.onerror=()=>reject(new Error('封面文件读取失败，请重新选择'))
        reader.readAsDataURL(file)
      })
      await submit({ ...common,mime:file.type,contentBase64:base64 })
    }catch(e){setFileError(message(e))}
  }
  const data={ node:node.key,...(node.generation>0?{ generation:node.generation }:{}) }
  const [route,setRoute]=useState({ id:node.attemptId, choice:'' })
  const choice=route.id===node.attemptId&&mode==='dsh'?route.choice:''
  const chosen=queue.choices?.find(row=>row.choice===choice)
  const unavailable=!!choice&&!chosen
  const needsApproval=mode==='dsh'&&queue.primaryModel!==undefined&&!queue.primaryModel
  const doAction=(action:string,more:Payload={})=>void submit({ ...data,action,
    ...(['claim','handoff','retry'].includes(action)&&!node.generation?{ expectedGeneration:0 }:{}),...more })
  return <section data-run-node={node.key} aria-label={node.label}>
    <h4>{node.label} · {ticket?(ticket.wait?'排队中':'可按队列领取'):states[node.state]||node.state}</h4>
    <p>{node.actor ? '执行者 ' + node.actor : node.state==='adopted'?'已按本次要求核验':'尚未领取'}
      {node.generation>0&&' · 步骤版本 '+node.generation}{node.reason?' · '+(resultNotes.get(node.reason)??node.reason):''}</p>
    {waiting.length>0 && <p>先完成 {waiting.join('、')}</p>}
    {!!node.leaseUntil&&<p>领取有效至 {localMoment(node.leaseUntil*1000)}
      {expired&&(node.state==='claimed'?' · 已过期，可重新领取':' · 已过期，请查询制作结果，返回的结果需接管')}</p>}
    {ticket&&<div role="status">
      <p>{localMode==='local'?'渲染':'模型'}队列{ticket.rank?' · 第 '+ticket.rank+' 位':''} · 占用 {ticket.used}{ticket.limit!=null?' / '+ticket.limit:''} · {['普通','优先','加急'][ticket.priority]}</p>
      <p>{ticket.notBefore!=null?'预约领取 · '+localMoment(ticket.notBefore*1000):'即时排队'}
        {ticket.quoteCents!=null&&' · 报价 '+formatFen(ticket.quoteCents)}</p>
      <p>{ticket.wait||'现在可以领取。领取后还需手动确认执行。'}</p>
      {ticket.href&&<a href={ticket.href}>查看前序工作 · {ticket.ahead}</a>}
      <details><summary>查看排队依据</summary>
        <p>入队 {localMoment(ticket.entered*1000)} · 截止 {localMoment(ticket.deadline)}{ticket.urgent?' · 临近截止，已提级':''}</p>
        <p>每等待 5 分钟提升一级，已提升 {ticket.aging} 级。当前份额权重 {ticket.weight}，过去一小时领取 {ticket.recent} 次。</p>
        <details><summary>排队编号</summary><code>{ticket.ticketId}</code></details>
      </details>
    </div>}
    {node.reserved&&<details><summary>{expired?'排队名额已释放':'已预留一个名额'} · 核对领取记录</summary>
      <p>排队编号 {node.reserved.ticketId}</p><p>预留请求 {node.reserved.requestId} · 尚未提交</p>
    </details>}

    {node.requestWait&&<p>上次结果或费用待确认，请在「执行结果与费用」查回。</p>}
    {node.lateArtifact&&<div>
      <p>之前的结果已返回。核对原件后，请填写接手人和处置理由。</p>
      <ArtifactPreview late metadata={node.lateArtifact} url={artifactUrl+'?late='+node.lateArtifact.id}/>
    </div>}
    {node.changes && <p>实际改动 · {node.changes} · {node.minutes} 分钟</p>}
    {node.artifact && <ArtifactPreview url={artifactUrl} metadata={node.artifact}/>}
    {check && <div role={check.blocked?'alert':'status'}>
      {check.blocked ? <p>候选已保留，尚未采用。{node.state==='handoff'?'修改后再提交。':'可转交人工修订。'}</p> :
        <p>已核对本步{node.key==='body'?'正文 '+check.counts.length+' 字':'成果'}，组版后再核对整稿。</p>}
      {check.checks.filter(c=>c.status!=='passed').map(c=><p key={c.id}>{c.source} · {c.message}</p>)}
      {candidate && <a href={candidate} download>下载未采用候选</a>}
    </div>}
    {node.state==='needs_image'&&<p>请在「计划与版本」选择原问题并补充授权图片。</p>}
    {node.state!=='adopted'&&node.state!=='needs_image'&&<details className="run-actions" open={!locked||!!ticket||!!node.attemptId}>
      <summary>{node.state==='handoff'?'提交人工修改':node.state==='claimed'?'核对执行方式':'任务操作'}</summary>
      <fieldset disabled={locked} className="wr-node-options"><div className="sm-actions">
        <label>执行者 <input className="sm-field" placeholder="填写姓名" value={actor} onChange={e=>setActor(e.target.value)}/></label>
        {ticket?<button type="button" className="sm-btn sm-btn--primary" disabled={!actor.trim()||!!ticket.wait}
          onClick={()=>doAction('claim',{ actor,ticketId:ticket.ticketId })}>按队列领取</button>:
          (node.state==='pending'||(node.state==='claimed'&&expired))&&
        <button type="button" className="sm-btn sm-btn--primary" disabled={!actor.trim()||waiting.length>0||!!node.requestWait} onClick={()=>doAction('claim',{ actor })}>领取任务</button>}
        {node.actor && ['claimed','running'].includes(node.state) && <button type="button" className="sm-btn btn btn-sm"
          disabled={expired||actor!==node.actor} onClick={()=>doAction('renew',{ actor })}>延长领取时间</button>}
      </div>
      {!manualTrial&&(node.state==='pending'||(node.state==='claimed'&&expired))&&!ticket&&!waiting.length&&!node.requestWait&&<details className="wr-queue-options"><summary>预约或加入队列</summary>
        <div className="sm-actions">
          <label>优先级 <select value={priority} onChange={e=>setPriority(Number(e.target.value))}>
            <option value="0">普通</option><option value="1">优先</option><option value="2">加急</option>
          </select></label>
          <details>
            <summary>预约与报价</summary>
            <label>最早领取（本地时间）<input type="datetime-local" className="sm-field" value={due} onChange={e=>setDue(e.target.value)}/></label>
            <label>本步报价（元）<YuanInput maxFen={1e12} className="sm-field" value={quote} onChange={e=>setQuote(e.target.value)}/></label>
            <p>留空即刻排队。预约到时刷新后手动领取，报价用于核对剩余预算。</p>
            {quote && parseYuan(quote,1e12)===null && <p role="status">请填 0 至 100 亿元，最多两位小数。</p>}
          </details>
          <button type="button" className="sm-btn btn btn-sm" disabled={!!quote && parseYuan(quote,1e12)===null}
            onClick={()=>doAction('enqueue',{
            priority,queueGeneration:node.generation,...(due?{ notBefore:new Date(due).toISOString() }:{}),
            ...(quote?{ quoteCents:parseYuan(quote,1e12) }:{}),
          })}>加入{localMode==='local'?'渲染':'模型'}队列</button>
        </div></details>}
      {node.state==='claimed' && <div className="sm-actions">
        {simulation && !manualTrial && <><label>执行模式 <select value={mode} onChange={(e)=>{setMode(e.target.value);setFault('')}}>
          <option value={localMode}>{localMode==='local'?'本机处理图片':'使用已授权模型'}</option><option value="simulation">本地模拟</option></select></label>
        {mode==='simulation' && <label>演练情形 <select value={fault} onChange={e=>setFault(e.target.value)}>
          <option value="">正常完成</option>{localMode==='local'?<option value="hold-after-spawn">启动后保持执行中</option>:
            <option value="unknown-after-send">发出后结果未知</option>}</select></label>}</>}
        {mode==='dsh'&&!manualTrial&&(!!queue.choices?.length||unavailable)&&<label>正文通道
          <select value={choice} onChange={e=>setRoute({ id:node.attemptId, choice:e.target.value })}>
            <option value="">默认 · {queue.choices?.[0]?.primary}</option>
            {unavailable&&<option value={choice} disabled>所选通道已失效，请重新选择</option>}
            {queue.choices?.map((row,index)=><option key={row.choice} value={row.choice}>
              备选 {index+1} · {row.model} · 上限 {formatFen(row.ceiling)}
            </option>)}
          </select>
        </label>}
        {mode==='dsh'&&!manualTrial&&<p role="status">
          {needsApproval?'本号缺少有效正文授权，请联系本机管理员核准默认模型后刷新，或转交人工。':
            unavailable?'所选替代授权已变化，请刷新执行记录并重新选择。':
              chosen?'本次使用 '+chosen.model+' · 单次上限 '+formatFen(chosen.ceiling):
                queue.primaryModel?'当前使用默认模型 '+queue.primaryModel:''}
          {!needsApproval&&!queue.choices?.length&&queue.primaryModel&&
            ' · 暂无其他已授权模型。'}
        </p>}
        {wait&&!manualTrial&&<p role="status">{wait}</p>}
        {manualTrial?<p>限域试用正文由人工交接。提交时记录实际改动并保留成稿。</p>:
          <button type="button" className="sm-btn sm-btn--primary" disabled={expired||!!wait||unavailable||needsApproval}
            onClick={()=>doAction('execute',{ mode,...(choice?{ routeChoice:choice }:{}),...(mode==='simulation'&&fault?{ fault }:{}) })}>开始执行</button>}
      </div>}</fieldset>
      <div className="sm-actions wr-reconcile">
        {ticket&&<button type="button" className="sm-btn btn btn-sm" onClick={()=>doAction('dequeue',{ ticketId:ticket.ticketId })}>退出队列</button>}
        {node.attemptId&&node.state!=='claimed'&&<button type="button" className="sm-btn btn btn-sm" onClick={()=>doAction('reconcile')}>查询制作结果</button>}
      </div>
      <details key={node.state} className="wr-intervene" open={!!node.lateArtifact||['failed','unknown','stopped'].includes(node.state)}>
        <summary>{node.attemptId&&['claimed','running','unknown','stop_requested'].includes(node.state)?'停止或转交人工':'人工接手与重做'}</summary>
        <div className="sm-actions">
          <label>处置理由 <input className="sm-field" placeholder="说明原因" value={reason} onChange={e=>setReason(e.target.value)}/></label>
          {node.lateArtifact&&<button type="button" className="sm-btn sm-btn--primary" disabled={locked||!actor.trim()||!reason.trim()}
            onClick={()=>doAction('accept_late',{ actor,reason,lateArtifact:node.lateArtifact?.id })}>接管并核验原件</button>}
          {['failed','stopped','claimed','handoff'].includes(node.state)&&<button type="button" className="sm-btn btn btn-sm" disabled={locked||!reason.trim()} onClick={()=>doAction('retry',{ reason })}>重新开始本步</button>}
          {node.attemptId&&['claimed','running','unknown','stop_requested'].includes(node.state)&&<button type="button" className="sm-btn btn btn-sm" disabled={!reason.trim()} onClick={()=>doAction('stop',{ reason })}>请求停止</button>}
          <button type="button" className="sm-btn btn btn-sm" disabled={locked||!actor.trim()||!reason.trim()} onClick={()=>doAction('handoff',{ actor,reason })}>转交人工</button>
        </div></details>
      <div className="wr-handoff" data-human-draft={draftGeneration!==undefined&&node.state!=='adopted'} hidden={node.state!=='handoff' && !stale}>
        {candidate && node.kind==='copy' && !content && <button type="button" className="sm-btn"
          onClick={()=>void recoverCandidate()}>从未采用候选继续修改</button>}
        <label>实际改动 <input className="sm-field" value={changes} onChange={(e)=>{editDraft();setChanges(e.target.value)}}/></label>
        <label>人工分钟 <input className="sm-field" type="number" min="1" value={minutes} onChange={(e)=>{editDraft();setMinutes(e.target.value)}}/></label>
        {localMode==='local'?<label>人工封面 <input type="file" accept="image/png,image/jpeg" onChange={(e)=>{editDraft();setFile(e.target.files?.[0]??null)}}/></label>:
          <label className="wr-full">人工结果 <textarea className="sm-field" rows={5} value={content} onChange={(e)=>{editDraft();setContent(e.target.value)}}/></label>}
        {fileError && <p role="alert">{fileError}</p>}
        {node.state==='handoff'&&node.actor&&actor!==node.actor&&<p>请由当前交接人 {node.actor} 提交人工结果。</p>}
        {stale && node.state==='handoff' && <p role="alert">
          以下是步骤版本 {draftGeneration} 的输入。当前为版本 {node.generation}，请确认是否沿用。
          <button type="button" className="sm-btn btn btn-sm" disabled={actor!==node.actor}
            onClick={()=>{if(window.confirm('已核对当前交接要求，沿用此处输入？'))pinGeneration(node.generation)}}>核对后沿用输入</button>
        </p>}
        <button type="button" className="sm-btn sm-btn--primary" disabled={locked||stale||node.state!=='handoff'||!actor.trim()||actor!==node.actor||!changes.trim()||(localMode==='local'?!file:!content.trim())||!Number.isInteger(Number(minutes))||Number(minutes)<1}
          onClick={()=>void handIn()}>提交人工结果</button>
      </div>
    </details>}
    {node.stageManifestId&&<details><summary>本步用料编号</summary><code>{node.stageManifestId}</code></details>}
  </section>
}

function RequestFee({ row,account,record }:{ row:ExternalRequest;account:string;record:Submit }){
  const [amount,setAmount]=useState('')
  const [actor,setActor]=useState('')
  const [line,setLine]=useState('')
  const [evidence,setEvidence]=useState('')
  const fee=parseYuan(amount,1e12)
  const valid=fee!==null && actor.trim() && line.trim() && evidence.trim()
  if(row.feeEvidence)return <p>账单明细 {row.feeEvidence.billLine} · 核账人 {row.feeEvidence.actor} · {row.feeEvidence.evidence}</p>
  if(row.mode!=='dsh' || row.feeStatus!=='unreported' || !['completed','failed','stopped'].includes(row.state))return null
  return <details>
    <summary>补登记制作费用</summary>
    <p>只记录已核对的费用，不重新提交模型。请勿填写密钥或完整账单内容。</p>
    <label>实际费用（元）<YuanInput maxFen={1e12} required value={amount} onChange={e=>setAmount(e.target.value)}/></label>
    {amount && fee===null && <p role="status">请填 0 至 100 亿元，最多两位小数。</p>}
    <label>账单明细编号<input maxLength={180} value={line} onChange={e=>setLine(e.target.value)}/></label>
    <label>核账人<input maxLength={120} value={actor} onChange={e=>setActor(e.target.value)}/></label>
    <label>核账依据<input maxLength={1000} value={evidence} onChange={e=>setEvidence(e.target.value)}/></label>
    <button type="button" className="sm-btn btn btn-sm" disabled={!valid} onClick={()=>{
      if(window.confirm('已核对请求 '+row.requestId+' 的原账单，确认登记 '+formatFen(fee)+'？'))void record({
        accountId:account,requestId:row.requestId,node:row.node,generation:row.generation,confirmed:true,
        feeCents:fee,billLine:line.trim(),actor:actor.trim(),evidence:evidence.trim(),
      })
    }}>确认补账</button>
  </details>
}

const briefFields:Record<string,string>={ goal:'活动目标',success:'验收条件',audience:'受众',facts:'事实依据',deliverables:'交付内容',deadline:'截止时间',budget_cents:'活动预算' }

function QueueStatus({ run }:{ run:Run }){
  const q=run.queue
  const unresolved=run.requests.filter(r=>['unknown','stop_requested'].includes(r.state)||r.feeStatus==='unknown')
  return <>
    {q.resumeHref&&<a href={q.resumeHref}>定位到本次运行</a>}
    {q.fence&&<p role="alert">{q.fence} 请展开「渠道结果与恢复」核对恢复记录。</p>}
    {!!unresolved.length&&<p role="status">有 {unresolved.length} 笔请求的结果、停止状态或费用待确认，请在「执行结果与费用」逐笔核查。</p>}
    <details><summary>资源与等待 · {q.day||'预留待核查'}{q.reviewMinutes!=null?' · 审阅预留 '+q.reviewMinutes+' 分钟':''}</summary>
      <p>工作截止 {q.deadline?localMoment(q.deadline):'待核实'} · 资源预留 {formatFen(q.reservedCents)}</p>
      {(['model','render'] as const).map((key)=>{
        const slot=q[key]
        return <div key={key}>
          <p>{key==='model'?'模型':'本机渲染'} · 占用 {slot.used}{slot.limit!=null?' / '+slot.limit:''}
            {slot.ceiling!=null?' · 每次预留 '+formatFen(slot.ceiling):''}</p>
          {slot.wait&&<p>{slot.wait}</p>}
          {slot.holders.map(h=>h.href&&h.href!==q.resumeHref&&<p key={h.requestId}><a
            href={h.href}>查看正在占用名额的任务</a></p>)}
        </div>
      })}
    </details>
  </>
}

function PlanControl({ run,submit }:{ run:Run;submit:Submit }){
  const [reason,setReason]=useState('')
  const paused=run.state==='paused'
  const replaced=run.state==='superseded'
  return <div>
    {paused && <p role="status">暂停原因 · {run.control.reason}。已提交的请求继续核查，恢复时会重新检查授权、预留和已采用产物。</p>}
    <div className="sm-actions">
      <label>{replaced?'取消':paused?'恢复或取消':'暂停'}原因 <input maxLength={2000} value={reason} onChange={e=>setReason(e.target.value)}/></label>
      {!replaced&&<button type="button" className="sm-btn btn btn-sm" disabled={!reason.trim()||(paused&&run.brief?.blocking)}
        onClick={()=>void submit({ action:paused?'resume':'pause',reason })}>{paused?'核对并恢复运行':'暂停新派发'}</button>}
      {(paused||replaced)&&<button type="button" className="sm-btn" disabled={!reason.trim()} onClick={()=>{
        if(window.confirm('取消当前所选运行？保留已采用的成果和制作记录，请先核对未结费用和结果。'))void submit({ action:'cancel',reason })
      }}>取消所选运行</button>}
    </div>
  </div>
}

const frames:Record<string,string>={ fit:'居中填满',near:'放大中心细节',wide:'完整保留并加白边' }

function ImagePlan({ run,manifests,submit }:{ run:Run;manifests:Manifest[];submit:Submit }){
  const images=run.nodes.filter(n=>n.kind==='cover')
  const [key,select]=useState('')
  const [actor,setActor]=useState('')
  const [reason,setReason]=useState('')
  const [frame,setFrame]=useState('')
  const [selection,setSelection]=useState('')
  const node=images.find(n=>n.key===key)??images.find(n=>n.state==='needs_image')??images[0]
  if(!node)return null
  const current=run.plans.at(-1)?.steps?.[node.key]
  const question=current?.question
  const original=manifests.find(m=>m.manifestId===run.manifestId)
  const sources=manifests.filter(m=>m.ready&&m.branch===run.branch&&m.packageVersion===run.packageVersion&&
    m.purpose===original?.purpose&&(question?m.manifestId!==run.manifestId:m.manifestId===run.manifestId))
  const items=sources.flatMap(m=>m.references.filter(r=>r.kind==='asset'&&
    (!question||!original?.references.some(old=>old.kind==='asset'&&old.key===r.key)))
    .map(r=>({ ...r,mid:m.manifestId,id:m.manifestId+':'+r.key })))
  const chosen=items.find(item=>item.id===selection)??
    (!question?items.find(item=>item.key===(current?.cover?.assetId??run.assetId)):undefined)
  const effect=new Set([node.key])
  for(const k of effect)for(const n of run.nodes)if(n.dependsOn?.includes(k))effect.add(n.key)
  const target={ node:node.key,expectedGeneration:node.generation,actor,evidence:reason,action:'revise' }
  const valid=!!actor.trim()&&!!reason.trim()
  const crop=frame||current?.cover?.frame||'fit'
  return <details open={!!question} className="wr-image-plan">
    <summary>补图与封面构图</summary>
    <div className="wr-image-fields">
      <label>图像步骤<select className="sm-field" value={node.key} onChange={(e)=>{
        select(e.target.value);setSelection('');setFrame('');setReason('')
      }}>{images.map(n=><option key={n.key} value={n.key}>{n.label} · {states[n.state]||n.state}</option>)}</select></label>
      {question&&<p role="status">{question.actor} 需要补图 · 「{question.reason}」</p>}
      <label>决定人<input className="sm-field" maxLength={120} value={actor} onChange={e=>setActor(e.target.value)}/></label>
      <label>{question?'补图说明':'缺图或构图调整原因'}<input className="sm-field" maxLength={2000} value={reason} onChange={e=>setReason(e.target.value)}/></label>
      {!question&&['pending','claimed','failed','stopped'].includes(node.state)&&
      <button type="button" className="sm-btn" disabled={!valid} onClick={()=>void submit({ ...target,change:'ask' })}>等待补图</button>}
      <label>{question?'清单中的新增图片':'封面用图'}<select className="sm-field" value={chosen?.id||''} onChange={e=>setSelection(e.target.value)}>
        <option value="" disabled>选择素材与清单</option>
        {items.map((item,index)=><option key={item.id} value={item.id}>
          {item.key===run.assetId?'主图':'补图'} {index+1} · v{item.version} · 材料单 {manifests.findIndex(m=>m.manifestId===item.mid)+1}
        </option>)}
      </select></label>
      {question&&!items.length&&<p>展开「材料与版本设置」→「选择制作素材和参考资料」，保留原分支、用途和全部原件，添加同款补图。</p>}
      <label>封面构图<select className="sm-field" value={crop} onChange={e=>setFrame(e.target.value)}>
        {Object.entries(frames).map(([k,label])=><option value={k} key={k}>{label}</option>)}
      </select></label>
    </div>
    <p>重做 {run.nodes.filter(n=>effect.has(n.key)).map(n=>n.label).join('、')}。保留 {run.nodes.filter(n=>!effect.has(n.key)&&n.artifact).map(n=>n.label).join('、')||'其他独立步骤'}。重新组版后需重新审阅。</p>
    <p>本机裁切，不调用模型。保留预算 {formatFen(run.budgetCents)}，提交时复核图片授权。</p>
    <button type="button" className="sm-btn sm-btn--primary" disabled={!valid||!chosen} onClick={()=>void submit({
      ...target,change:question?'answer':'cover',frame:crop,coverAssetId:chosen?.key,
      ...(question?{ questionId:question.id,supplementManifestId:chosen?.mid }:{}),
    })}>{question?'确认补图':'更新封面构图'}</button>
  </details>
}

function Revise({ run,submit }:{ run:Run;submit:Submit }) {
  const [reason,setReason]=useState('')
  const [key]=useState(()=>{
    let n=run.nodes.length+1
    while(run.nodes.some(node=>node.key==='step_'+n))n++
    return 'step_'+n
  })
  const [name,setName]=useState('')
  const [kind,setKind]=useState('copy')
  const [depends,setDepends]=useState<string[]>([])
  const [budget,setBudget]=useState(yuanText(run.budgetCents))
  const [change,setChange]=useState('add')
  const [target,setTarget]=useState('')
  const affected=new Set<string>()
  if(change==='replace'&&target){
    affected.add(target)
    for(const k of affected)for(const n of run.nodes)if(n.dependsOn?.includes(k))affected.add(n.key)
  }
  function choose(value:string){
    const node=run.nodes.find(n=>n.key===value)
    setTarget(value);setName(node?.label||'');setDepends(node?.dependsOn||[])
  }
  return <details className="wr-revise"><summary>修订执行计划</summary>
    <div className="wr-image-fields">
      <label>修订方式 <select value={change} onChange={(e)=>{setChange(e.target.value);choose('')}}>
        <option value="add">新增步骤</option><option value="replace">修改并重做步骤</option><option value="budget">只调整预算</option>
      </select></label>
      {change==='add'&&<>
        <label>新增步骤类型 <select value={kind} onChange={e=>setKind(e.target.value)}><option value="copy">文本</option><option value="cover">图像</option></select></label></>}
      {change==='replace'&&<><label>修改步骤 <select value={target} onChange={e=>choose(e.target.value)}>
        <option value="">选择步骤</option>{run.nodes.map(n=><option key={n.key} value={n.key}>{n.label}</option>)}
      </select></label>
      {target&&<p role="status">以下步骤重新领取，旧结果仅留作记录 · {run.nodes.filter(n=>affected.has(n.key)).map(n=>n.label).join('、')}。已提交请求仍按原编号核查。</p>}</>}
      {change!=='budget'&&<><label>步骤名称 <input value={name} onChange={e=>setName(e.target.value)}/></label>
        <label>先完成哪些步骤 <select multiple value={depends} onChange={e=>setDepends(Array.from(e.target.selectedOptions,o=>o.value))}>
          {run.nodes.map(n=><option disabled={affected.has(n.key)} key={n.key} value={n.key}>{n.label}</option>)}</select></label></>}
      <label>修订依据 <input value={reason} onChange={e=>setReason(e.target.value)}/></label>
      <label>修订后预算（元） <YuanInput maxFen={1e12} required value={budget} onChange={e=>setBudget(e.target.value)}/></label>
      {parseYuan(budget,1e12)===null && <p role="status">请填 0 至 100 亿元，最多两位小数。</p>}
    </div>
    <button type="button" className="sm-btn sm-btn--primary"
      disabled={(change!=='budget'&&(!name.trim()||!(change==='replace'?target:key.trim())))||!reason.trim()||parseYuan(budget,1e12)===null}
      onClick={()=>void submit({ action:'revise',change,expectedRevision:run.revision,evidence:reason,
        node:target,addNode:change==='add'?key:'',label:name,nodeKind:kind,dependsOn:depends,
          budgetCents:parseYuan(budget,1e12) })}>提交计划修订</button>
  </details>
}

function BaselineImpact({ comparison,chosen,toggle,source }:{
  comparison:Comparison
  chosen:string[]
  toggle?:(id:string)=>void
  source?:string
}){
  const { brief,creative,dependencies:diff,assetNames }=comparison
  const prior=diff?.before,next=diff?.after
  const rows:[string,string,string,boolean][]=[]
  const method=(side:BaselineSide)=>displayName(side.skill)+' · v'+side.method
  const image=(side:BaselineSide,name?:string)=>(name||'主图')+' · v'+side.assetVersion
  if(next){
    rows.push(['账号包',prior?'v'+prior.package:'无法核验','v'+next.package,prior?.package!==next.package])
    rows.push(['方法',prior?method(prior):'无法核验',method(next),prior?.method!==next.method||prior.skill!==next.skill])
    rows.push(['主图',prior?image(prior,assetNames?.before):'无法核验',image(next,assetNames?.after),comparison.newPrimary])
    rows.push(['首图边长',prior?prior.size+' px':'—',next.size+' px',prior?.size!==next.size])
    if(prior&&prior.pixelBudget!==next.pixelBudget)rows.push(['像素预算',String(prior.pixelBudget),String(next.pixelBudget),true])
  }
  if(brief?.original&&brief.current)rows.push(['简报','v'+brief.original,'v'+brief.current,brief.original!==brief.current])
  return <section className="sm-baseline-impact" aria-label="新旧版本对照">
    <h4>新旧版本对照</h4>
    {next?<table className="wr-comparison"><thead><tr><th>核对项</th><th>原运行</th><th>新版本</th></tr></thead>
      <tbody>{rows.map(([name,from,to,changed])=><tr key={name} data-changed={changed}>
        <th scope="row">{name}</th><td>{from}</td><td>{to}{changed&&<small>有变化</small>}</td>
      </tr>)}</tbody>
    </table>:<p>{comparison.newPrimary?'主素材或版本已变化':'主素材未变'} · 新账号包 v{comparison.newPackage} · 方法 v{comparison.newMethod}</p>}
    {!!diff?.packageFields.length&&<p>账号包变更 · {diff.packageFields.join('、')}</p>}
    {!!brief?.changed.length&&<p>简报变更 · {brief.changed.map(k=>briefFields[k]||k).join('、')}</p>}
    <details><summary>核对用料编号和原件摘要</summary>
      <p>原清单 {comparison.previousManifestId}</p><p>新清单 {comparison.manifestId}</p>
      {diff&&<><p>原方案 {diff.previousCompileId}</p><p>新方案 {comparison.compileId}</p></>}
      {prior&&<><p>原主图 {prior.assetId} · {prior.sourceDigest}</p><p>原首图 {prior.coverDigest}</p></>}
      {next&&<><p>新主图 {next.assetId} · {next.sourceDigest}</p><p>新首图 {next.coverDigest}</p></>}
    </details>
    <h4>{toggle?'选择要沿用的原件':'成果处理记录'}</h4>
    {comparison.options.map((o)=>{
      const selected=!!o.artifactId&&chosen.includes(o.artifactId)
      return <div key={o.node} className="wr-option">
        {toggle&&o.eligible&&o.artifactId?<label>
          <input type="checkbox" checked={selected} onChange={()=>toggle(o.artifactId!)}/> 沿用{o.label}
        </label>:<strong>{o.label} · {selected?'已沿用':'重新制作'}</strong>}
        <span>{o.reason}</span>
        {source&&o.artifactId&&<ArtifactPreview key={o.artifactId} metadata={o.name||o.label}
          url={source+'/artifacts/'+encodeURIComponent(o.node)+'?historical='+encodeURIComponent(o.artifactId)}/>}
      </div>
    })}
    {creative&&<p>原作品 v{creative.number} {creative.approved?'已整稿批准':'未整稿批准'}，保留原稿与人工改动。</p>}
    <p>沿用原件需重新核验，组版后重新审核。保留原排期和提交记录。</p>
    {!!comparison.blockers?.length&&<div role="status">
      <strong>可以比较，尚不能开始新运行</strong>
      {comparison.blockers.map(reason=><p key={reason}>{reason}</p>)}
      <p>条件满足后请重新比较。已采用的原件和原运行保持不变。</p>
    </div>}
    {comparison.outstanding&&<p role="alert">先核查原运行的在途请求或未知费用。</p>}
  </section>
}

function PrepareBaseline({ base,url,run,method,original,onReady }:{
  base:string
  url:string
  run:Run
  method?:Compilation
  original?:Manifest
  onReady:(compilation:Compilation,manifest:Manifest)=>void
}){
  const [policy,setPolicy]=useState<BaselineInputs>()
  const [asset,setAsset]=useState('')
  const [working,setWorking]=useState(false)
  const [issue,setIssue]=useState('')
  const [notice,setNotice]=useState('')
  const active=useRef<AbortController|null>(null)
  const purpose=original?.purpose==='outbound'?'outbound':'production'
  useEffect(()=>()=>active.current?.abort(),[])
  const endpoint=url+'/'+run.id+'/baseline-inputs'
  async function prepare(create:boolean){
    if(working)return
    active.current?.abort()
    const controller=new AbortController()
    active.current=controller
    const { signal }=controller
    setIssue('');setNotice('');setWorking(true)
    try{
      const current=await request<BaselineInputs>(endpoint,{ signal })
      if(current.accountId!==run.accountId||current.workId!==run.workId||current.runId!==run.id)
        throw Error('工作或账号已变化，请重新打开原工作')
      setPolicy(current)
      const selected=current.assets.find(image=>image.id===asset)
      if(!create){
        setAsset((current.assets.find(image=>image.original)||current.assets[0])?.id||'')
        return
      }
      if(!method?.skill||!policy||!selected||policy.bindingGeneration!==current.bindingGeneration||
        current.packageVersion!==policy.packageVersion||!policy.assets.some(image=>image.id===asset&&image.version===selected.version))
        throw Error('账号包、授权或主图已变化，请重新读取候选')
      const methodPath=base+'/methods/'+encodeURIComponent(method.skill)
      const methods=await request<{ versions:{ version:number;definition:{ input:string } }[] }>(methodPath,{ signal })
      const definition=methods.versions.find(item=>item.version===run.methodVersion)
      if(!definition)throw Error('本号缺少原方法 v'+run.methodVersion+'，请先到技能中心恢复或选择新方法')
      const compiled=await request<Compilation&{ accountId:string }>(methodPath+'/compilations',{
        ...post({ version:run.methodVersion,assetId:asset,inputName:definition.definition.input }),signal })
      if(compiled.accountId!==run.accountId||compiled.packageVersion!==current.packageVersion||
        compiled.definitionVersion!==run.methodVersion||compiled.selectionManifest.assetId!==asset||
        compiled.selectionManifest.assetVersion!==selected.version)
        throw Error('试做版本与当前分配不符，请重新读取本号候选')
      const input={ workId:run.workId,branch:run.branch,assetId:asset,purpose,
        bindingGeneration:current.bindingGeneration,packageVersion:current.packageVersion }
      const key=await pendingCommandKey('sm_prepare_baseline',[base,run.id,compiled.compileId,input])
      const commandId=readPendingCommand(key)||crypto.randomUUID()
      storePendingCommand(key,commandId)
      const prepared=await request<Manifest&{ accountId:string;gaps?:{ reason:string }[] }>(base+'/node-context',{
        ...post({ ...input,commandId }),signal })
      storePendingCommand(key,null)
      if(signal.aborted)return
      if(prepared.accountId!==current.accountId||prepared.workId!==run.workId||prepared.branch!==run.branch||
         prepared.purpose!==purpose||missingInput(prepared,compiled))
        throw Error(prepared.gaps?.[0]?.reason||'清单未通过材料和用途检查，请在下方手动准备完整清单')
      onReady(compiled,prepared)
      setNotice('已选中账号包 v'+compiled.packageVersion+' 的方案和材料单。请核对下方新旧版本。')
    }catch(e){if(!signal.aborted)setIssue(message(e))}
    finally{if(!signal.aborted)setWorking(false)}
  }
  return <div>
    <button className="sm-btn" type="button" disabled={working} onClick={()=>void prepare(false)}>
      {working?'正在核对本号候选…':policy?'重新读取本号候选':'按当前账号包准备新版'}
    </button>
    {policy&&<>
      <p>原账号包 v{run.packageVersion} → 本次分配 v{policy.packageVersion} · 原方法 v{run.methodVersion} · {purpose==='outbound'?'对外发布':'仅制作'}</p>
      {policy.blockers.map(reason=><p key={reason}>{reason}</p>)}
      {!method?.skill?<p>原方案缺少技能信息，请到<a href="#/skills">技能中心</a>的账号方法画布试做封面。</p>:
        !policy.assets.length?<p>本次候选没有可用的完整图片，请先核对制作授权和主图版本，再重新匹配。</p>:<>
          <label>本号分配主图<select className="sm-field" value={asset} disabled={working} onChange={(e)=>{setAsset(e.target.value);setNotice('')}}>
            {policy.assets.map(image=><option key={image.id} value={image.id}>{image.name} · v{image.version}{image.original?' · 原主图':''}</option>)}
          </select></label>
          <p>沿用原方法和分支「{run.branch}」，只选一张主图。额外素材和片段请在下方另备完整清单。本地准备不调用模型或启动运行。</p>
          <button className="sm-btn" type="button" disabled={working||!asset} onClick={()=>void prepare(true)}>
            本机试做并生成 v{policy.packageVersion} 清单
          </button>
        </>}
    </>}
    {notice&&<p role="status">{notice}</p>}
    {issue&&<p role="alert">{issue}</p>}
  </div>
}

function BaselineChoice({ run,url,manifest,compileId,submit,start }:{
  run:Run
  url:string
  manifest:Manifest
  compileId:string
  submit:Submit
  start:Submit
}){
  const [comparison,setComparison]=useState<Comparison>()
  const [reuse,setReuse]=useState<string[]>([])
  const [reason,setReason]=useState('')
  const [checking,setChecking]=useState(false)
  const [issue,setIssue]=useState('')
  const selection={ compileId,manifestId:manifest.manifestId,branch:manifest.branch }
  const canSwitch=run.state==='paused'||run.state==='completed'||!!run.cancelled
  const canSupplement=!run.brief?.blocking&&['active','paused'].includes(run.state)&&run.compileId===compileId&&
    run.branch===manifest.branch&&run.manifestId!==manifest.manifestId
  async function compare(){
    setChecking(true);setComparison(undefined);setReuse([]);setIssue('')
    try {setComparison(await request<Comparison>(url+'/'+run.id+'/baseline?'+new URLSearchParams(selection)))}
    catch(e){setIssue(message(e))}
    finally{setChecking(false)}
  }
  return <div>
    <label className="wr-reason">补充材料或更换版本的原因 <input className="sm-field" maxLength={2000} value={reason} onChange={e=>setReason(e.target.value)}/></label>
    {canSupplement&&<>
      <p>仅追加授权素材或片段时，保留已采用结果。待处理步骤按新清单继续，已暂停的运行仍需恢复。</p>
      <button type="button" className="sm-btn" disabled={!reason.trim()||checking}
        onClick={()=>void submit({ action:'revise',change:'supplement',supplementManifestId:manifest.manifestId,evidence:reason })}>补充材料到本次计划</button>
    </>}
    {!canSwitch&&<p>可先比较，采用新版本前需暂停当前运行。</p>}
    <button type="button" className="sm-btn" disabled={checking} onClick={()=>void compare()}>
      {checking?'正在核对原件…':'比较新旧版本'}</button>
    {issue&&<p role="alert">{issue}</p>}
    {comparison&&<>
      <BaselineImpact comparison={comparison} source={url+'/'+run.id} chosen={reuse}
        toggle={id=>setReuse(items=>items.includes(id)?items.filter(v=>v!==id):[...items,id])}/>
      <button type="button" className="sm-btn sm-btn--primary" disabled={!canSwitch||!reason.trim()||comparison.outstanding||comparison.canStart!==true}
        onClick={()=>void start({ ...selection,continueFrom:run.id,expectedRevision:run.revision,expectedEpoch:run.control.epoch,
          expectedComparison:comparison.digest,reuseArtifacts:reuse,reason })}>
        {run.state==='paused'?'结束原运行并按新版本开始':'按新版本开始后续运行'}
      </button>
    </>}
  </div>
}

type WorkspaceProps = {
  account: string
  work: string
  targetRun?: string
  campaign: string
  accountName?: string
  angle?: string
}
function Runs({ account,work,targetRun,campaign,accountName,angle }:WorkspaceProps) {
  const base='/api/operating-accounts/'+account
  const url=base+'/works/'+work+'/runs'
  const [simulation,setSimulation]=useState(false)
  const [runs,setRuns]=useState<Run[]>([])
  const [selected,setSelected]=useState('')
  const [pane,setPane]=useState<'nodes'|'plan'|'resources'>('nodes')
  const [step,setStep]=useState<{ run:string;key:string }>()
  const [isAccount,setIsAccount]=useState<boolean>()
  const [busy,setBusy]=useState(false)
  const [notice,setNotice]=useState('')
  const [compilations,setCompilations]=useState<Compilation[]>([])
  const [manifests,setManifests]=useState<Manifest[]>([])
  const [compileId,setCompileId]=useState('')
  const [manifestId,setManifestId]=useState('')
  const panel=useRef<HTMLFieldSetElement>(null)
  function allowSwitch(){
    const unsaved=Array.from(panel.current?.querySelectorAll<HTMLInputElement|HTMLTextAreaElement>(
      '[data-human-draft="true"] input,[data-human-draft="true"] textarea')||[]).some(field=>field.value)
    return !unsaved||window.confirm('本页有尚未提交的人工修改。切换运行会清空这些输入，确认继续？')
  }
  function switchRun(id:string){if(allowSwitch()){setSelected(id);setStep(undefined);setPane('nodes')}}
  const [creating,setCreating]=useState(false)
  const requestsPanel=useRef<HTMLDetailsElement>(null)
  const desired=selected || targetRun
  const active=desired ? runs.find(r=>r.id===desired) : runs[0]
  useEffect(()=>{
    if(active&&requestsPanel.current)return listenForRequest(account,active.id,requestsPanel.current)
  },[active,account])
  const compile=compilations.find(c=>c.compileId===compileId)
  const manifest=manifests.find(m=>m.manifestId===manifestId)
  const activeManifest=manifests.find(m=>m.manifestId===active?.manifestId)
  const commandKeys=useRef(new Map<string,string>())
  const sending=useRef(new Set<string>())
  const [awaitingWorker,setAwaitingWorker]=useState(0)
  const epoch=useRef(0)
  const selectionEpoch = useRef(0)
  const load=useCallback(async()=>{
    const seq=++epoch.current
    const directory=await request<{ active:string|null }>('/api/operating-accounts')
    if(seq!==epoch.current)return
    if(directory.active!==account){setIsAccount(false);setRuns([]);setCompilations([]);setManifests([]);return}
    const [data,methods,contexts]=await Promise.all([request<{ runs:Run[];simulationEnabled?:boolean }>(url),
      request<Compilation[]>(base+'/method-compilations'),request<Manifest[]>(base+'/node-context')])
    if(seq!==epoch.current)return
    setIsAccount(true);setSimulation(data.simulationEnabled===true);setRuns(data.runs);setCompilations(methods);setManifests(contexts.filter(m=>m.workId===work && !m.selection?.parentManifest && ['production','outbound'].includes(m.purpose)))
  },[account,base,url,work])
  useEffect(()=>{
    const generation=epoch
    const refresh=()=>{void load().catch(e=>setNotice(message(e)))}
    refresh()
    const accountChange=(e:StorageEvent)=>{if(e.key==='sm_material_rights_change')refresh()}
    window.addEventListener('focus',refresh);window.addEventListener('storage',accountChange)
    const invalidate = () => {
      selectionEpoch.current++
      setIsAccount(undefined)
      setRuns([])
      setCompilations([])
      setManifests([])
      setSelected('');setPane('nodes');setStep(undefined)
      setCompileId('')
      setManifestId('')
      setCreating(false)
      setNotice('')
      refresh()
    }
    const stopSelection=onAccountSelectionChange(invalidate)
    const stopBinding=onAccountBindingChange((id)=>{if(id===account)invalidate()})
    return ()=>{generation.current++;window.removeEventListener('focus',refresh);window.removeEventListener('storage',accountChange)
      stopSelection();stopBinding()}
  },[load,account])
  const inProgress=active?.nodes.some(n=>['running','stopping','stop_requested'].includes(n.state))
  useEffect(()=>{
    if((!inProgress&&!awaitingWorker)||busy)return
    const timer=window.setInterval(()=>void load().catch(e=>setNotice(message(e))),3000)
    return ()=>window.clearInterval(timer)
  },[inProgress,awaitingWorker,busy,load])
  async function act(fn:()=>Promise<void>){
    if(busy)return
    setBusy(true);setNotice('')
    try{await fn()}catch(e){setNotice(message(e))}finally{setBusy(false)}
  }
  async function command(path:string,data:Payload){
    const started = selectionEpoch.current
    const fingerprint=JSON.stringify([path,data])
    if(sending.current.has(fingerprint))return
    const worker=data.action==='execute'
    sending.current.add(fingerprint)
    if(worker)setAwaitingWorker(n=>n+1);else setBusy(true)
    setNotice('')
    let pending=''
    function clear(){
      commandKeys.current.delete(fingerprint)
      if(pending)storePendingCommand(pending,null)
    }
    try{
      pending=await pendingCommandKey('sm_work_run',[path,data])
      if(selectionEpoch.current!==started)return
      const key=commandKeys.current.get(fingerprint)??readPendingCommand(pending)??crypto.randomUUID()
      commandKeys.current.set(fingerprint,key)
      storePendingCommand(pending,key)
      const run=await request<Run>(path,post({ ...data,commandId:key }))
      clear()
      if (selectionEpoch.current !== started) return
      setSelected(run.id)
      if(run.id!==active?.id)setPane('nodes')
      setRuns(previous => previous.some(row => row.id === run.id)
        ? previous.map(row => row.id === run.id ? run : row)
        : [...previous, run])
      const confirmed=run.nodes.some(n=>n.key===data.node && n.nodeCheck?.blocked)
        ? '候选未采用，请核对本步检查结果' : ''
      try {
        await load()
        setNotice(confirmed)
      } catch {
        setNotice((confirmed||'操作已记录')+'。请刷新执行记录核对最新状态。')
      }
    }catch(e){
      if (selectionEpoch.current !== started) return
      if (e instanceof ApiError && e.status < 500 && e.status!==408) {
        clear()
        setNotice(message(e))
      } else {
        setNotice('暂时无法确认操作结果。请先刷新执行记录，若没有变化，再按原条件重试。')
      }
    }finally{
      sending.current.delete(fingerprint)
      if(worker)setAwaitingWorker(n=>n-1);else setBusy(false)
    }
  }
  const submit=(data:Payload)=>active?command(url+'/'+active.id+'/commands',
    { expectedRevision:active.revision,expectedEpoch:active.control.epoch,...data }):Promise.resolve()
  const ended=active?.state==='completed'||active?.state==='superseded'
  const paused=active?.state==='paused'
  const steps=active?.nodes||[]
  const currentStep=(step&&step.run===active?.id?steps.find(n=>n.key===step.key):null)
    ||steps.find(n=>['handoff','complete','failed','unknown','stop_requested'].includes(n.state))
    ||steps.find(n=>n.state!=='adopted')||steps[0]
  return <fieldset ref={panel} disabled={busy} style={{ minWidth:0 }}>
    {notice && <p className="wr-notice" role="status">{notice}</p>}
    {isAccount===undefined && !notice && <p role="status">正在核对工作账号…</p>}
    {isAccount===false && <button type="button" className="sm-btn btn btn-sm" onClick={()=>void act(async()=>{
      await request(base+'/select',{ method:'POST' })
    })}>切换至此工作账号</button>}
    {isAccount && <>
      {desired && !active && !busy && <p role="status">未读到指定执行记录，请刷新或手动核对本工作其他记录</p>}
      <div className="wr-title">
        <div>
          <h3>{angle || active?.branch || '准备制作'}</h3>
          {active && <strong>{accountName && accountName+' · '}{active.cancelled?'已取消':states[active.state]||'待确认'}
            {' · '}计划 v{active.revision} · 预算 {formatFen(active.budgetCents)}</strong>}
        </div>
        {active?.state==='completed' && <a className="sm-btn sm-btn--primary"
          href={'#/ideas/compose/'+campaign+'/'+work+'/'+active.id}>前往本号作品与审稿</a>}
      </div>
      {active && <div className="wr-overview">
        <span>已记费用 {formatFen(active.fees.actual)}</span>
        <span>待核预留 {formatFen(active.fees.reserved)}</span>
        {active.fees.unbounded>0&&<span>另有 {active.fees.unbounded} 笔上限待核实</span>}
        <RunComposition key={active.id} account={active.accountId} run={active.id}/>
      </div>}
      <div className="wr-tools">
        {(runs.length>1 || (runs.length>0 && !active)) && <label>执行记录 <select value={active?.id||''} onChange={e=>switchRun(e.target.value)}>
          {!active && <option value="" disabled>选择本工作执行记录</option>}
          {runs.map((r,i)=><option key={r.id}
            value={r.id}>{r.branch} · 方法 v{r.methodVersion} · {r.cancelled?'已取消':states[r.state]||r.state} · 第 {runs.length-i} 次</option>)}</select></label>}
        <details className="wr-admission" open={!runs.length}><summary>{active?'材料与版本设置':'准备制作材料'}</summary>
          {active&&active.id===runs[0]?.id&&<PrepareBaseline key={active.id} base={base} url={url} run={active}
            method={compilations.find(c=>c.compileId===active.compileId)} original={activeManifest} onReady={(compiled,prepared)=>{
              setCompilations(items=>[compiled,...items.filter(c=>c.compileId!==compiled.compileId)])
              setManifests(items=>[prepared,...items.filter(m=>m.manifestId!==prepared.manifestId)])
              setCompileId(compiled.compileId);setManifestId(prepared.manifestId)
            }}/>}
          {active&&<details><summary>如何补料或更换版本</summary>
            <p>补料时沿用原方法、分支「{active.branch}」和用途，追加素材。更换目标或主素材时，选择新清单再比较。</p>
          </details>}
          {!compilations.length && <p>先在账号方法画布试做本号封面。<a href="#/skills">前往技能中心</a></p>}
          <div className="wr-pickers"><label>制作方案 <select className="sm-field" value={compileId} onChange={(e)=>{setCompileId(e.target.value);setManifestId('')}}>
            <option value="">选择已试做的方案</option>{compilations.map((c,index)=><option key={c.compileId} value={c.compileId}>
              {c.outputName} · 方法 v{c.definitionVersion} · 账号包 v{c.packageVersion} · 方案 {index+1}</option>)}</select></label>
          <label>制作材料 <select className="sm-field" value={manifestId} onChange={e=>setManifestId(e.target.value)}>
            <option value="">选择材料清单</option>{manifests.map((m,index)=><option key={m.manifestId} value={m.manifestId}
              disabled={!!missingInput(m,compile)}>{m.branch} · {m.purpose==='outbound'?'对外发布':'仅制作'} · 包 v{m.packageVersion} · {missingInput(m,compile)||'可读'} · 材料单 {index+1}</option>)}</select></label>
          </div>
          <details onToggle={(e)=>{if(e.target===e.currentTarget && e.currentTarget.open)setCreating(true)}}>
            <summary>选择制作素材和参考资料</summary>
            {creating && <NodeContext account={account} fixedWork={work} onCreated={(m)=>{
              if(!['production','outbound'].includes(m.purpose))return
              setManifests(rows=>[m,...rows.filter(item=>item.manifestId!==m.manifestId)])
              if(m.ready && !missingInput(m,compile))setManifestId(m.manifestId)
            }}/>}
          </details>
          {!runs.length?<button type="button" className="sm-btn" disabled={!compile||!manifest||!!missingInput(manifest,compile)}
            onClick={()=>void command(url,{ compileId,manifestId,branch:manifest!.branch })}>固定版本并开始执行</button>:
            active?.id!==runs[0]?.id?<p>请先选择最近一次运行，再补充材料或切换版本。</p>:
              active&&manifest&&compile&&!missingInput(manifest,compile)?
                <BaselineChoice key={[active.id,active.control.epoch,active.revision,active.state,manifestId,compileId].join(':')}
                  run={active} url={url} manifest={manifest} compileId={compileId} submit={submit}
                  start={data=>allowSwitch()?command(url,data):Promise.resolve()}/>:
                <p>选择方案和材料单，补充材料或比较新旧版本。</p>}
        </details>
        {active && <>

          {active.brief?.blocking&&<p role="alert">活动简报变更 · {active.brief.changed.map(k=>briefFields[k]||k).join('、')}。
            {active.state==='completed'?'请按最新简报重新匹配、分配，再从材料与版本设置比较新旧版本。':!ended&&(paused?'请按最新简报重新匹配和分配，再从材料与版本设置选择新版本。':'请暂停新派发，按最新简报重新匹配和分配。')}
            <a href={'#/ideas/campaign/'+campaign}>核对活动简报</a></p>}
          {active.queue.fence&&<p role="alert">{active.queue.fence}</p>}
          {active.cancelled&&<p>取消原因 · {active.cancelled.reason}</p>}
          {active.state==='superseded'&&!active.cancelled&&<details><summary>取消原轮剩余步骤</summary>
            <PlanControl key={active.id} run={active} submit={submit}/></details>}
          {!ended&&<details className="wr-control" open={paused}><summary>{paused?'核对后恢复':'暂停与接管'}</summary>
            <PlanControl key={active.id+active.control.epoch} run={active} submit={submit}/></details>}
        </>}
      </div>
      {active && <>
        {active.state==='active'&&steps.some(n=>n.state==='needs_image')&&<p role="status">
          等待补图 · {steps.filter(n=>n.state==='needs_image').map(n=>n.label).join('、')}
          <button type="button" className="sm-btn" onClick={()=>setPane('plan')}>查看补图问题</button>
        </p>}
        <nav className="wr-views" aria-label="运行工作区">
          {([['nodes','执行步骤'],['plan','计划与版本'],['resources','资源与记录']] as const).map(([key,label])=>
            <button className="sm-btn sm-btn--ghost" key={key} type="button" aria-pressed={pane===key} onClick={()=>setPane(key)}>
              {label}{key==='nodes'?' · '+steps.filter(n=>n.state==='adopted').length+'/'+steps.length:''}
            </button>)}
        </nav>
        <div className="wr-workspace" hidden={pane!=='nodes'}>
          <nav className="wr-step-list" aria-label="选择执行步骤">
            {steps.map((n,i)=><button type="button" className="sm-btn" key={n.key} aria-pressed={currentStep===n}
              onClick={()=>setStep({ run:active.id,key:n.key })}>
              <span>{i+1}. {n.label}</span><small>{n.ticket?(n.ticket.wait?'排队中':'可按队列领取'):states[n.state]||n.state}</small>
            </button>)}
          </nav>
          <div className="wr-inspector">
            {active.nodes.map(n=><div hidden={n!==currentStep} key={active.id+n.key}><NodeActions queue={active.queue} locked={paused||ended||!!active.brief?.blocking} key={active.id+n.key} node={n} submit={submit} simulation={simulation} trial={!!active.release} waiting={(n.dependsOn||[]).filter(k=>active.nodes.find(other=>other.key===k)?.state!=='adopted').map(k=>active.nodes.find(other=>other.key===k)?.label || k)} artifactUrl={url+'/'+active.id+'/artifacts/'+encodeURIComponent(n.key)}/></div>)}
          </div>
        </div>
        <div className="wr-plan" hidden={pane!=='plan'}>
          {active.origin&&<details><summary>工作来源 · 简报 v{active.brief?.original} · 分配 v{active.origin.allocationVersion}</summary>
            <p>{accountName} · {active.branch}</p>
            <p><a href={'#/ideas/campaign/'+campaign}>查活动目标及简报版本</a></p>
            <p><a href={'#/ideas/signal/'+active.origin.signal}>查原{active.origin.source==='trend'?'热点':'信号'} v{active.origin.signalRevision}</a></p>
            <details><summary>来源编号</summary>
              <p>工作 {active.workId} · 运行 {active.id}</p>
              <p>机会 {active.origin.opportunity} · 决策记录 {active.origin.decisionRevision||'尚无人工裁决'}</p>
              <p>匹配 {active.origin.match} · 分配 {active.origin.allocation} · 决定 {active.origin.decision}</p>
              <p>账号 {active.accountId} · 绑定第 {active.origin.bindingGeneration??'未知'} 代</p></details>
          </details>}
          {!ended&&!active.brief?.blocking&&<ImagePlan key={'images:'+active.id+':'+active.revision} run={active} manifests={manifests} submit={submit}/>}
          {active.outcomes?.map(v=><details key={v.id}>
            <summary>作品 v{v.number} · {v.reviewers.length} 条审阅 · {v.items.filter(i=>i.question).length} 个问题</summary>
            <p>审阅人 {v.reviewers.join('、')||'待审'}</p>
            {v.items.map(item=><div key={item.question||item.publication||item.delivery}>
              {item.delivery&&<p>已登记交接</p>}
              {item.publication&&<p>{item.simulation?'演练回填':'人工登记 · 平台未核验'}</p>}
              {item.question&&<p>反馈跟进 · {item.actor||'待处置'}</p>}
              {item.signal&&<a href={'#/ideas/signal/'+item.signal}>查看后续信号</a>}
            </div>)}
          </details>)}
          {active.successor&&<button type="button" className="sm-btn btn btn-sm" onClick={()=>switchRun(active.successor!)}>查看后续运行</button>}
          {active.comparison&&<details><summary>此次切版与重审范围</summary>
            <BaselineImpact comparison={active.comparison} chosen={active.carried||[]}/>
          </details>}
          {active.baselineReason&&<p>更换版本 · {active.baselineReason}</p>}
          {active.previousRun&&<button type="button" className="sm-btn btn btn-sm" onClick={()=>switchRun(active.previousRun!)}>查看上次运行</button>}
          {active.generationContract && <RequirementsCheck label="本次执行要求" generationContract={active.generationContract} />}
          {active.baselineManifestId&&active.manifestId!==active.baselineManifestId&&<p>已补充材料，原版本保留。</p>}
          <details><summary>账号包 v{active.packageVersion} · 方法 v{active.methodVersion} · 相关编号</summary>
            <p>执行 {active.id} · 资源预留 {active.reservationId} · 上下文 {active.manifestId}</p>
            <p>方案 {active.compileId} · 工作 {active.workId}</p>
            {active.nodes.map(node=><p key={node.key}>{node.label} · {node.key}</p>)}
          </details>
          {active.release&&<details>
            <summary>限域试用 · 账号包 v{active.release.packageVersion ?? active.packageVersion}
              {' · '}预算预留 {formatFen(active.release.reservedFen)}</summary>
            <p>试用编号 <code>{active.release.releaseId}</code></p>
            {active.release.decisionId&&<p>原裁决 <code>{active.release.decisionId}</code></p>}
            <p>已固定字段 {active.release.field} · 字段摘要 <code>{active.release.fieldSha256}</code></p>
          </details>}

          {activeManifest?.ready && activeManifest.references.map(({ styleReference })=>
            styleReference && <StylePreview key={JSON.stringify(styleReference)} account={account} reference={styleReference}/>)}
          {!ended&&!active.brief?.blocking&&<Revise key={active.id+':'+active.revision} run={active} submit={submit}/>}
          <details><summary>计划版本与影响范围（{active.plans.length}）</summary>
            {active.plans.map((p,i)=><section className="wr-history-item" key={p.revision}><strong>计划 v{p.revision}</strong>
              {p.actor&&<p>决定人 {p.actor}{p.answer?' · 回答 '+p.answer:''}</p>}
              <div className="wr-plan-map">
                {Object.entries(p.graph||{}).map(([key,n])=>{
                  const choice=p.steps?.[key]
                  const cover=choice?.cover
                  return <div key={key} data-changed={p.affected?.includes(key)}>
                    <strong>{n.label}</strong> · {p.affected?.includes(key)?i?'调整':'起始':'保留'}
                    <div>{n.dependsOn.length?n.dependsOn.map(k=>p.graph?.[k]?.label||k).join('、')+' → '+n.label:'独立步骤'}</div>
                    {choice?.question&&<div>待补图 · {choice.question.reason}</div>}
                    {cover&&<div>{frames[cover.frame]} · 图片 v{cover.assetVersion}</div>}
                  </div>
                })}
              </div>
              {p.supplementManifestId&&<p>已补充 · {p.newMaterials?.map(m=>
                (m.kind==='fragment'?'片段':'素材')+' v'+m.version).join('、')}</p>}
              {p.evidence && <p>修订依据 · {i===0?resultNotes.get(p.evidence)??p.evidence:p.evidence}</p>}
              <p>预算 {i>0&&active.plans[i-1].budgetCents!==p.budgetCents?formatFen(active.plans[i-1].budgetCents)+' → ':''}
                {formatFen(p.budgetCents)}</p>
              {!!p.added?.length && <p>新增步骤 · {p.added.map(key=>p.graph?.[key]?.label||key).join('、')}</p>}
              {!!p.affected?.length && <p>影响范围 · {p.affected.map(key=>p.graph?.[key]?.label||key).join('、')}</p>}

              {(['reused','invalidated'] as const).map(kind=>p[kind]?.map(item=><div key={item.artifact.id} style={{ overflowWrap:'anywhere' }}>
                {kind==='reused'?'沿用':'失效'} · {item.label} · 步骤版本 {item.generation}
                <ArtifactPreview metadata={item.artifact} url={url+'/'+active.id+'/artifacts/'+encodeURIComponent(item.node)+'?historical='+item.artifact.id}/>
              </div>))}
            </section>)}</details>
        </div>
        <div hidden={pane!=='resources'}>
          <QueueStatus run={active}/>
          <Receipt nodes={active.nodes} name="执行尝试" items={active.attempts}/>
          <Receipt nodes={active.nodes} name="事件记录" items={active.events}/>
        </div>
        {!!active.unreportedFees && <p role="status">有 {active.unreportedFees} 笔模型费用待核对。请在「执行结果与费用」补登记原账单。</p>}
        {!!active.requests?.length && <details ref={requestsPanel} className="wr-requests"><summary>执行结果与费用（{active.requests.length}）</summary>
          {active.requests.map(r=><section key={r.requestId} tabIndex={-1} data-run-request={r.requestId}>
            <p>{active.nodes.find(node=>node.key===r.node)?.label || '原步骤'} · 步骤版本 {r.generation} · {states[r.state]||'待核实'}</p>
            <details><summary>操作编号</summary><p>{r.requestId}</p>
              {r.stageManifestId&&<p>计划 v{r.planRevision} · 步骤上下文 {r.stageManifestId}</p>}
              {r.cover&&<p>{frames[r.cover.frame]} · 原图 {r.cover.assetId} v{r.cover.assetVersion} · 文件摘要 {r.cover.sourceSha256}</p>}
              {r.admission && <>
                {r.admission.authorizedAt && <p>放行时间 {localMoment(r.admission.authorizedAt)}</p>}
                {r.admission.bindingGeneration!=null && <p>账号绑定第 {r.admission.bindingGeneration} 代 · 控制版本 {r.admission.controlEpoch}</p>}
                {r.admission.model && <p>授权模型 {r.admission.model}</p>}
                {r.admission.budgetCents!=null && <p>原计划预算 {formatFen(r.admission.budgetCents)}
                  {r.admission.ceiling!=null && <> · 单次上限 {formatFen(r.admission.ceiling)}</>}</p>}
              </>}
              {r.sessionId && <p>会话 {r.sessionId}{r.turnId?' · 轮次 '+r.turnId:''}</p>}
              {(r.callIds?.length||r.callId) && <p>调用 {r.callIds?.length?r.callIds.join('、'):r.callId}</p>}
              {r.modelAttemptId && <p>模型尝试 {r.modelAttemptId}</p>}
            </details>
            {r.reason&&<p>{resultNotes.get(r.reason)??r.reason}</p>}
            <p>{r.feeStatus==='simulated'?'模拟费用':r.feeStatus==='local'?'本机制作'
              :r.feeStatus==='unknown'?'费用待核实':'费用 · '+(states[r.feeStatus||'']||'待核实')}
                {r.feeCents!=null?' · '+formatFen(r.feeCents):''}</p>
            {r.reservedFeeCents!=null && <p>本笔仍预留 {formatFen(r.reservedFeeCents)}，请核对本次制作结果与账单。</p>}
            {['stopped','stop_requested','unknown'].includes(r.state) && <p>{active.nodes.find(n=>n.key===r.node)?.kind==='cover'?'本机制作停止':'平台执行停止'} · {r.processTreeEnded?'已确认':'待核查'}</p>}
            {r.state==='unknown'&&r.processTreeEnded&&active.nodes.find(n=>n.key===r.node)?.kind==='cover'&&
              <p>渲染名额已释放。本号后续渲染仍需先查回本次结果。</p>}
            <RequestFee row={r} account={account} record={payload=>command(url+'/'+active.id+'/request-fees',payload)}/>
            {['dispatching','running','unknown'].includes(r.state)&&<button type="button" className="sm-btn btn btn-sm"
              onClick={()=>void submit({ action:'stop',node:r.node,generation:r.generation,reason:'按原停止本次执行执行' })}>停止本次执行</button>}
            <button type="button" className="sm-btn btn btn-sm" onClick={()=>void submit({ action:'reconcile',node:r.node,generation:r.generation })}>查回本次结果</button>
          </section>)}</details>}
      </>}
    </>}
    <button type="button" className="sm-btn btn btn-sm" onClick={()=>void act(load)}>刷新执行记录</button>
    {isAccount&&<WorkEffectRecovery key={account+work} work={work}/>}
    {awaitingWorker>0 && <p>正在执行，可刷新进度或请求停止。</p>}
  </fieldset>
}

export default function WorkRunPanel({ account,work,targeted,targetRun,campaign,accountName,angle }:
  WorkspaceProps & { targeted?:boolean }) {
  const panel=useRef<HTMLElement>(null)
  useEffect(()=>{
    if(!targeted || !panel.current)return
    panel.current.focus({ preventScroll:true })
    panel.current.scrollIntoView({ block:'start' })
  },[targeted,targetRun])
  return <section ref={panel} className="work-run-panel" aria-label="工作执行与恢复" tabIndex={-1}>
    <Runs key={targetRun} account={account} work={work} targetRun={targetRun} campaign={campaign}
      accountName={accountName} angle={angle}/>
  </section>
}
