import { YuanInput } from './YuanInput'
import { formatFen, parseYuan, yuanText } from '../lib/money'
import { useEffect, useState } from 'react'
import { formText } from '../lib/inputText'
import { amount, localField } from './insightMetrics'
import { entryIssue, labels, remember, restore, selectPage, type Position, type Progress } from './feedbackReconciliationState'
import './FeedbackReconciliation.css'

type Reading = {
  metric:string
  issue:string
  eventId?:string
  revision?:number
  late?:boolean
  value?:number|null
  denominatorValue?:number|null
  recordedAt?:string
  observedAt?:string
  sourceReceivedAt?:string
}
type Task = {
  taskId:string
  publicationId:string
  actualTitle:string
  simulation:boolean
  state:Progress
  planId:string
  windowStart:string
  windowEnd:string
  hours:number
  overdue:boolean
  readings:Reading[]
}
type Plan = {
  legacy?:boolean
  timezone:string
  unknownZone:string|null
  hours:number[]
  metrics:string[]
  defaultHours:boolean
  defaultMetric:boolean
  delayHours:number
  policyVersion?:number
  definitions:Record<string,{ name:string;unit:string;denominator:string;version:number }>
}
export type Queue = Plan & {
  plans:Record<string,Plan>
  items:Task[]
  asOf:string
  counts:Partial<Record<Progress,number>>
  simulationCounts:Partial<Record<Progress,number>>
}
export type QueueActions = {
  scope:string
  openWork:(id:string,clock:boolean)=>void
  saveReading:(data:Record<string,unknown>,task:string)=>Promise<boolean|undefined>
}

function Entry({ task,row,saveReading,close }:{ task:Task;row:Reading;saveReading:QueueActions['saveReading'];close:()=>void }) {
  const [eventId] = useState(()=>crypto.randomUUID())
  const [openedAt] = useState(()=>localField(new Date().toISOString()))
  const money = row.metric.endsWith('_fen')
  const ratio = row.metric==='engagement_rate'
  const [issue,setIssue]=useState<ReturnType<typeof entryIssue>>(null)
  const errorId='entry-error-'+eventId
  function invalid(field:string){
    return issue?.field===field?{ 'aria-invalid':true,'aria-describedby':errorId }:undefined
  }
  function hint(field:string){
    return issue?.field===field?<span role="alert" id={errorId}>{issue.message}</span>:null
  }
  return <form onInput={()=>setIssue(null)} aria-label={row.eventId?'更正窗口指标':'补录窗口指标'} onSubmit={async (event)=>{
    event.preventDefault()
    const data=new FormData(event.currentTarget)
    const text=(key:string)=>formText(data,key).trim()
    const problem=entryIssue(text,task.windowEnd)
    if(problem){
      setIssue(problem)
      const field=event.currentTarget.elements.namedItem(problem.field)
      if(field instanceof HTMLInputElement)field.focus()
      return
    }
    const saved=await saveReading({
      publicationId:task.publicationId,scope:'work',source:task.simulation?'simulation':'manual',
      windowStart:task.windowStart,windowEnd:task.windowEnd,metric:row.metric,
      eventId:text('event')||eventId,revision:(row.revision??0)+1,supersedes:row.eventId??'',reason:text('reason'),
      observedAt:new Date(text('observed')).toISOString(),sourceReceivedAt:text('received')?new Date(text('received')).toISOString():null,
      value:money?parseYuan(text('value'),1e15):text('value')?Number(text('value')):null,
        denominatorValue:text('denominator')?Number(text('denominator')):null,
      evidence:text('evidence'),missingReason:text('missing'),
    },task.taskId)
    if(saved)close()
  }}>
    <p>{task.simulation?'仅作演练':'人工记录'} · 按本机时区 {Intl.DateTimeFormat().resolvedOptions().timeZone} 填写。{row.eventId&&'更正后保留原记录。'}</p>
    {money?<label>金额（元，可填 0）<YuanInput className="sm-field" name="value" maxFen={1e15}
      defaultValue={yuanText(row.value)}/></label>:
      <label>{ratio?'互动次数':'区间值'}（可填 0）<input className="sm-field" name="value" type="number" min="0"/></label>}
    {ratio&&<label>曝光次数<input className="sm-field" name="denominator" type="number" min="0"/></label>}
    <label>缺失原因<input className="sm-field" name="missing" maxLength={1000} placeholder="无读数时填写" {...invalid('missing')}/>{hint('missing')}</label>
    <label>观察时间<input className="sm-field" name="observed" type="datetime-local" step="any" required defaultValue={openedAt} {...invalid('observed')}/>{hint('observed')}</label>
    <label>来源接收时间<input className="sm-field" name="received" type="datetime-local" step="any" {...invalid('received')}/>{hint('received')}</label>
    <label>来源编号（选填）<input className="sm-field" name="event" maxLength={180}/></label>
    <label>来源凭据<input className="sm-field" name="evidence" required maxLength={2000}/></label>
    {row.eventId&&<label>更正原因<input className="sm-field" name="reason" required maxLength={2000}/></label>}
    <div className="sm-actions"><button className="sm-btn sm-btn--primary">{row.eventId?'保存更正':'保存补录'}</button>
      <button className="sm-btn" type="button" onClick={close}>取消</button></div>
  </form>
}

function describe(policy:Plan) {
  return policy.legacy?'历史记录 · 默认口径':policy.policyVersion?'账号包 v'+policy.policyVersion:'默认口径'
}

function zoneFor(policy:Plan) {
  try { new Intl.DateTimeFormat('zh-CN',{ timeZone:policy.timezone });return policy.timezone }
  catch { return 'UTC' }
}
function stamp(instant:string,zone:string) {
  return new Date(instant).toLocaleString('zh-CN',{ timeZone:zone,hour12:false })
}

function windowLabel(start:string,end:string,zone:string) {
  const from=new Date(start),until=new Date(end)
  const showYear=from.getFullYear()!==until.getFullYear()||from.getFullYear()!==new Date().getFullYear()
  const format=(time:Date,day:boolean)=>time.toLocaleString('zh-CN',{
    timeZone:zone,hour12:false, hour:'2-digit',minute:'2-digit',second:time.getSeconds()?'2-digit':undefined,
    ...(day?{ year:showYear?'numeric':undefined,month:'numeric',day:'numeric' }:{}),
  })
  return format(from,true)+' – '+format(until,from.toDateString()!==until.toDateString())
}

export default function FeedbackReconciliation({ queue,openWork,saveReading,scope }:{ queue:Queue }&QueueActions) {
  const [position,setPosition]=useState(()=>restore(scope))
  const { demo,query }=position
  const counts=demo?queue.simulationCounts:queue.counts
  const state=position.filter??(['pending','clock','scheduled','done'] as const).find(key=>counts[key])??'pending'
  const [editing,setEditing]=useState('')
  const { rows,total,page,pages }=selectPage(queue.items,position,state)
  const anchor=rows[0]?.taskId??''
  useEffect(()=>remember(scope,{ ...position,page,anchor }),[scope,position,page,anchor])
  function change(patch:Partial<Position>){
    setPosition({ ...position,page:0,anchor:'',...patch })
    setEditing('')
  }
  const currentZone=zoneFor(queue)
  const localZone=Intl.DateTimeFormat().resolvedOptions().timeZone
  const all=Object.values(counts).reduce((sum,n)=>sum+(n??0),0)
  return <section className="fw-stack fw-reconcile" aria-label="作品窗口">
    <div className="fq-filter">
      <div className="fw-options" role="group" aria-label="窗口进度">{(Object.keys(labels) as (keyof typeof labels)[]).map(key=>
        <button type="button" key={key} aria-pressed={state===key} onClick={()=>change({ filter:key })}>{labels[key]} {key==='all'?all:counts[key]??0}</button>)}</div>
      <input className="sm-field" type="search" value={query} aria-label="搜索作品窗口" placeholder="搜索作品、窗口或事件号"
        onChange={e=>change({ query:e.target.value,filter:e.target.value&&!query?'all':state })}/>
      <label><input type="checkbox" checked={demo} onChange={e=>change({ demo:e.target.checked,filter:undefined,query:'' })}/>仅看演练</label>
    </div>
    {(queue.unknownZone||currentZone!==queue.timezone)&&<p role="alert">无法识别时区 {queue.unknownZone||queue.timezone}，按 UTC 显示。</p>}
    {(pages>1||query)&&<div className="fw-row fw-pages">
      <span>匹配 {total} / {all} · 第 {page+1} / {pages} 页</span>
      {pages>1&&<div className="sm-actions">
        <button className="sm-btn" type="button" disabled={!page} onClick={()=>change({ page:page-1 })}>上一页</button>
        <button className="sm-btn" type="button" disabled={page+1===pages} onClick={()=>change({ page:page+1 })}>下一页</button>
      </div>}
    </div>}
    {!rows.length&&<p>{demo?'演练':'当前账号'}暂无「{labels[state]}」记录。</p>}
    {rows.map((task)=>{
      const policy=queue.plans[task.planId]??queue
      const zone=zoneFor(policy)
      return <article key={task.taskId} className="fq-work">
        <div className="fq-work-name">
          <div className="fq-line"><h4>{task.actualTitle}</h4>
            <span className="fw-tag">{task.overdue?'已超期':labels[task.state]}</span></div>
          {task.state!=='clock'&&<p>{task.hours} 小时 · {windowLabel(task.windowStart,task.windowEnd,localZone)} · {localZone}</p>}
        </div>
        <div className="fq-readings">
          {task.readings.map((row)=>{
            const id=task.taskId+':'+task.publicationId+':'+row.metric+':'+(row.eventId??'')
            const metric=policy.definitions[row.metric]
            const scheduled=task.state==='scheduled'
            return <div key={id} className="fq-reading">
              <span>{metric.name}</span>
              <strong>{row.issue?(scheduled?'未到期':'缺失'):row.metric==='engagement_rate'?
                amount(100*row.value!/row.denominatorValue!)+'%'
                  :row.metric.endsWith('_fen')?formatFen(row.value):amount(row.value)+' '+metric.unit}</strong>
              <div className="fq-flags">
                {row.issue&&!scheduled&&row.issue!=='尚未入账'&&<span>{row.issue}</span>}
                {row.late&&<span>迟到</span>}{(row.revision??0)>1&&<span>已更正 v{row.revision}</span>}
              </div>
              {!scheduled&&<button type="button" className="sm-btn" aria-expanded={editing===id}
                onClick={()=>setEditing(editing===id?'':id)}>{row.eventId?'更正':'补录'}</button>}
            </div>
          })}
        </div>
        <div className="fq-actions">
          <button className="fw-link" type="button" onClick={()=>openWork(task.publicationId,task.state==='clock')}>{task.state==='clock'?'补记发表时间':'打开原作品'}</button>
          {task.state!=='clock'&&<details>
            <summary>窗口详情</summary>
            <div className="fq-proof">
              <p>{describe(policy)} · 宽限 {policy.delayHours} 小时 · {stamp(task.windowStart,zone)} 至 {stamp(task.windowEnd,zone)} · {zone}</p>
              {(policy.unknownZone||zone!==policy.timezone)&&<p>原时区无法识别，按 UTC 显示。</p>}
              {task.readings.map((row)=>{
                const d=policy.definitions[row.metric]
                return <div key={row.metric}>
                  <p>{d.name} · {row.metric.endsWith('_fen')?'元':d.unit} · {d.denominator} · v{d.version}</p>
                  {row.metric==='engagement_rate'&&row.eventId&&<p>互动 {amount(row.value)} · 曝光 {amount(row.denominatorValue)}</p>}
                  {row.eventId&&<>
                    <p>观察 {row.observedAt&&stamp(row.observedAt,zone)} · 接收 {row.sourceReceivedAt?stamp(row.sourceReceivedAt,zone):'未知'}
                      · 入账 {row.recordedAt&&stamp(row.recordedAt,zone)}</p></>}
                </div>
              })}
            </div>
          </details>}
        </div>
        {task.readings.map((row)=>{
          const id=task.taskId+':'+task.publicationId+':'+row.metric+':'+(row.eventId??'')
          return editing===id&&<Entry key={id} task={task} row={row} saveReading={saveReading} close={()=>setEditing('')}/>
        })}
      </article>})}
    <details className="fq-policy"><summary>窗口策略与指标口径</summary>
      <p>新登记作品 · {queue.defaultHours?'默认窗口':'发表后'} {queue.hours.length>4?queue.hours.length+' 个窗口':queue.hours.join(' / ')+' 小时'} · {queue.defaultMetric?'默认':''}{queue.metrics.map(m=>queue.definitions[m].name).join('、')}</p>
      <p>{queue.policyVersion?'当前账号包 v'+queue.policyVersion:'默认设置'} · 截至 {stamp(queue.asOf,currentZone)} · {currentZone}。从确认时刻按实际经过小时计算。历史窗口沿用首次确认时的约定。</p>
      {queue.hours.length>4&&<p>发表后 {queue.hours.join(' / ')} 小时</p>}
      <p>超过窗口截止{queue.delayHours?' '+queue.delayHours+' 小时':''}收到记为迟到，来源接收时间缺失时按入账时间判断。迟到读数仍可补齐。</p>
      {queue.metrics.map((key)=>{const d=queue.definitions[key];return <p
        key={key}>{d.name} · {key.endsWith('_fen')?'元':d.unit} · {d.denominator} · v{d.version}</p>})}
      <p>可在账号包度量窗口填写「发表后 24 小时、72 小时，阅读量、互动率」，对账约定可写「允许延迟 2 小时，时区 Asia/Shanghai」。作品区间值可人工补录或导入。</p>
    </details>
  </section>
}
