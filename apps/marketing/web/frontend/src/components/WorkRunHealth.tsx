import { formatFen } from '../lib/money'
import { localMoment } from '../lib/localMoment'
import './WorkRunHealth.css'
import RecoveryHealth from './RecoveryHealth'
import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiError,onAccountBindingChange,onAccountSelectionChange,request } from '../lib/api'
import { focusRunRequest } from '../lib/runRequestFocus'

type Slot = { own:number; used:number; limit:number|null; blocked:boolean }
type Row = {
  bucket:string
  mode:string
  human:boolean
  actionRequired:boolean
  id:string
  kind:string
  status:string
  requestId?:string
  href?:string
  generation?:number
  operationId?:string
  bindingGeneration?:number|null
  resources?:string[]
  waitSeconds?:number
  priority?:number
  risk?:'soon'|'overdue'
  deadline?:string
  drafts?:number
  delivered?:number
  deliveries?:number
  revision?:number
  unbilled?:boolean
  simulation?:boolean
  quote?:number
}
type Pressure = {
  key:string
  mode:string
  resource:string
  first:number
  total:number
  actions:number
  human:number
  failed:number
  queued:number
  timed:number
  p50:number|null
  p95:number|null
  longest:number|null
  deadlines:number
  earliest:string|null
  soon:number
  overdue:number
}
type Snapshot = {
  pressure:Pressure[]
  channelFees?:Record<'live'|'simulation',{ billed:number;fees:number }>
  otherBindings?:number
  billed?:number
  unbounded?:number
  simulations?:number
  selected:true
  accountId:string
  generation:number
  checkedAt:string
  issues:string[]
  frozen:boolean
  slots?:{ model:Slot;render:Slot }
  rows:Row[]
  fees?:number
  reserved?:number
  pending?:number
}
const names:Record<string,string>={ work:'制作工作',model:'模型请求',simulation:'模拟请求',render:'本机渲染',channel:'渠道排期',schedule:'调度轮次',copy:'文案',other:'其他步骤',flow:'工作流' }
const advice:Record<string,string>={
  needs_image:'等待补图，请到原工作「计划与版本」补答',
  ready:'前置步骤已满足，打开工作核对领取条件',claimed:'已领取，等待派发',
  stopped:'制作已停止，请核对后续安排',dispatching:'提交中，等待平台确认',delivery:'任务已完成，送达待核实',
  window:'排期时间不完整，请核查原窗口',
  unknown:'结果待确认，先查提交记录',returned:'已收到结果，请核查',expired:'领取已过期，核查结果后接管',
  reclaim:'领取已过期，尚未派发，可重新领取',late:'原件待接管，请核对后采用',invoice:'费用待登记，请核对原账单',
  fee:'费用待核实，请查对应账单',paused:'已暂停，核对条件后恢复',allocation:'分配或截止已变化，请重评资源',
  brief:'简报变化，暂停后重新匹配',handoff:'待人工交接',stopping:'已请求停止，待确认结果',missed:'错过执行窗口，请核对排期',
  waiting:'等待确认，请查看原步骤',failed:'执行失败，先核查原记录',queued:'已排队，等待执行',running:'执行中，查看进度',
}
function statusAdvice(row:Row){
  return row.kind==='work'&&row.status==='queued'?'已排队，打开原工作查看顺序并手动领取':advice[row.status]
}
function elapsed(seconds:number){
  if(seconds<60)return seconds+' 秒'
  if(seconds<3600)return Math.floor(seconds/60)+' 分钟'
  return Math.floor(seconds/3600)+' 小时 '+Math.floor(seconds%3600/60)+' 分'
}
const modes:Record<string,string>={
  live:'正式',manual:'人工',simulation:'模拟',trial:'试运行',scheduled:'定时',triggered:'手动',
  plan:'制作计划',local:'本机',dsh:'实际',unknown:'方式未登记',
}
function groupName(group:Pressure){
  const resource=group.resource==='work'?'':group.resource.split('+').map(k=>names[k]).join('与')
  if(group.mode==='local'||group.resource==='simulation')return resource
  return [modes[group.mode],resource].filter(Boolean).join(' · ')
}
function PressureList({ data,selected,select }:{ data:Snapshot;selected?:Pressure;select:(key:string)=>void }){
  const details=useRef<HTMLDetailsElement>(null)
  const first=data.pressure?.[0]
  if(!first)return null
  const top=data.rows[first.first]
  function locate(key:string){
    select(key)
    if(details.current){
      details.current.open=false
      details.current.querySelector('summary')?.focus()
    }
  }
  return <>
    <div className="run-next">
      <div><strong>{top.actionRequired?'优先处理':top.risk?'留意截止':'观察进度'} · {groupName(first)}</strong>
        <p>{statusAdvice(top)}{top.risk&&' · '+localMoment(top.deadline)}</p>
      </div>
      <button type="button" className="sm-btn" onClick={()=>locate(first.key)}>定位记录</button>
    </div>
    <details className="run-cost run-pressure" ref={details}>
      <summary>按任务与资源查看 · {data.pressure.length} 组</summary>
      {data.pressure.map(g=><div className="pressure-line" key={g.key}>
        <div>
          <strong>{groupName(g)} · {g.total} 条</strong>
          <p>{g.actions?'待处理 '+g.actions:'暂时无需操作'} · 人工 {g.human} · 失败 {g.failed} · 排队 {g.queued}</p>
          {!!g.queued&&<p className="foot-note">可计时 {g.timed} / {g.queued}
            {g.p50!=null&&g.p95!=null&&g.longest!=null
              ?' · 中位 '+elapsed(g.p50)+' · P95 '+elapsed(g.p95)+' · 最久 '+elapsed(g.longest)
              :' · 等待起点未知'}</p>}
          <p className={g.soon||g.overdue?'run-risk':'foot-note'}>
            {g.deadlines?'有截止时间 '+g.deadlines+' / '+g.total+' · 一小时内 '+g.soon+' · 已逾期 '+g.overdue+' · 最早 '+localMoment(g.earliest):'无可用截止时间'}
          </p>
        </div>
        <button className="sm-btn" type="button" aria-label={'筛选'+groupName(g)} aria-pressed={selected?.key===g.key}
          onClick={()=>locate(g.key)}>只看这组</button>
      </div>)}
      <details className="run-detail"><summary>统计范围与排队时长</summary>
        <p className="foot-note">按在途和待处理记录计数。调度和工作流分列，同一任务可有多条记录。人工包括待确认的工作流与待交接记录。失败和逾期可以重叠。</p>
        <p className="foot-note">只统计当前排队时长。调度从开轮、工作流从创建、渠道从到期算起。缺失、无时区或未来起点不计时。等待时长从短到长排列，取 50% 和 95% 对应名次，向上取整。</p>
      </details>
    </details>
  </>
}
function amount(count?:number,fees?:number){
  if(count==null)return '账单笔数未知'
  return count ? count+' 笔 · '+formatFen(fees) : '暂无已核账单'
}
function capacity(slot:Slot){
  return '本号 '+slot.own+' · 本机 '+slot.used+(slot.limit===null?'（未设并发上限）':' / '+slot.limit)+(slot.blocked?' · 暂停新派发':'')
}

export default function WorkRunHealth({ close,busy }:{ close:()=>boolean;busy:boolean }){
  const [snapshot,setSnapshot]=useState<Snapshot|{ selected:false }>()
  const [error,setError]=useState(false)
  const [loading,setLoading]=useState(true)
  const [limit,setLimit]=useState(10)
  const [filter,setFilter]=useState('all')
  const [bucket,setBucket]=useState('')
  const [query,setQuery]=useState('')
  const generation=useRef(0)
  const firstRecord=useRef<HTMLElement>(null)
  const load=useCallback(async(clear=false)=>{
    const seq=++generation.current
    if(clear){setSnapshot(undefined);setBucket('');setFilter('all');setQuery('');setLimit(10)}
    setLoading(true);setError(false)
    try{
      const result=await request<Snapshot|{ selected:false }>('/api/operating-accounts/run-health',{ cache:'no-store' })
      if(seq===generation.current)setSnapshot(result)
    }catch(e){
      if(seq!==generation.current)return
      if(e instanceof ApiError&&[401,403,409].includes(e.status))setSnapshot(undefined)
      setError(true)
    }finally{if(seq===generation.current)setLoading(false)}
  },[])
  useEffect(()=>{
    const current=generation
    const invalidate=()=>void load(true)
    const stop=onAccountSelectionChange(invalidate)
    const stopBinding=onAccountBindingChange(invalidate)
    const refresh=()=>void load()
    window.addEventListener('focus',refresh)
    invalidate()
    return ()=>{current.current++;stop();stopBinding();window.removeEventListener('focus',refresh)}
  },[load])
  const data=snapshot?.selected?snapshot:undefined
  const selected=data?.pressure?.find(g=>g.key===bucket)
  const all=data?.rows||[]
  const rows=selected?all.filter(r=>r.bucket===selected.key):all
  function selectBucket(key:string){
    setBucket(key);choose('all');setQuery('')
    if(key)requestAnimationFrame(()=>firstRecord.current?.focus())
  }
  const queue=rows.filter(row=>row.status==='queued')
  const longest=queue.reduce((max,row)=>Math.max(max,row.waitSeconds??-1),-1)
  const groups:Record<string,Row[]>={
    all:rows,check:rows.filter(row=>row.priority===0),queue,
    risk:rows.filter(row=>row.risk),active:rows.filter(row=>['running','dispatching','claimed','ready'].includes(row.status)),
    blocked:rows.filter(row=>row.actionRequired),
    human:rows.filter(row=>row.human),failed:rows.filter(row=>row.status==='failed'),
    fees:rows.filter(row=>row.unbilled),
  }
  const term=query.trim().toLowerCase()
  const overdue=groups.risk.filter(r=>r.risk==='overdue').length
  const imminent=groups.risk.length-overdue
  const matches=groups[filter].filter(row=>
    [row.id,row.requestId,row.operationId,names[row.kind],modes[row.mode],statusAdvice(row),row.simulation?'模拟':undefined,
      ...(row.resources??[]).map(k=>names[k])].some(text=>text?.toLowerCase().includes(term)))
  const lead=selected&&all[selected.first]
  const visible=lead&&matches.includes(lead)?[lead,...matches.filter(r=>r!==lead)]:matches
  function choose(key:string){
    setFilter(key);setLimit(10)
  }
  function open(row:Row){
    if(!row.href||!data||!close())return
    if(row.requestId)focusRunRequest(data.accountId,row.id,row.requestId)
    window.location.assign(row.href.startsWith('#')?row.href:'#'+row.href)
  }
  return <section aria-label="后台运行诊断">
    <RecoveryHealth busy={busy} key={data?data.accountId+':'+data.generation:'local'}/>
    <div className="sm-actions run-health-head">
      <h3>运行与费用</h3>
      <button type="button" className="sm-btn" disabled={loading} onClick={()=>void load()}>刷新运行记录</button>
      {loading&&<span role="status">正在读取任务与费用…</span>}
      {data&&<span className="foot-note">当前账号 · {data.generation?'已绑定':'未绑定'} · {localMoment(data.checkedAt)}</span>}
    </div>
    {error&&<p role="alert">当前无法读取运行记录。{data?'显示上次读取的结果，请刷新后再处理。':'请稍后刷新。'}</p>}
    {snapshot&&!snapshot.selected&&<p className="settings-message">请先在工作台选择经营账号。</p>}
    {data&&<>
      {!!data.issues.length&&<p role="alert">{data.issues.map(k=>names[k]).join('、')}的记录暂不可读，以下结果不完整。</p>}
      {!!data.otherBindings&&<p className="foot-note">另有 {data.otherBindings} 条重新绑定前的记录，未计入本号结果，仍可能占用本机名额。</p>}
      {data.frozen&&<p role="alert">恢复对账期间已暂停新派发。请回原工作核查平台结果。</p>}
      <PressureList data={data} selected={selected} select={selectBucket}/>
      {selected&&<div className="run-next" role="status">
        <strong>筛选中 · {groupName(selected)} · {selected.total} 条</strong>
        <button type="button" className="sm-btn" onClick={()=>selectBucket('')}>查看全部分组</button>
      </div>}
      <div className="run-metrics" role="group" aria-label="按处理顺序筛选">
        {[
          ['check','优先核查',groups.check.length?'核查结果后再操作':'暂无紧急核查'],
          ['risk','截止风险',[overdue?overdue+' 条已逾期':'',imminent?imminent+' 条一小时内截止':''].filter(Boolean).join(' · ')||'一小时内无到期记录'],
          ['queue','排队中',longest>=0?'已知最久 '+elapsed(longest):queue.length?'等待起点未知':data.issues.length?'仅读取到部分记录':'暂无排队记录'],
          ['active','制作与执行',groups.active.length?groups.active.filter(r=>r.status==='running').length+' 条执行中':'暂无进行中任务'],
        ].map(([key,label,detail])=><button key={key} type="button" aria-pressed={filter===key}
          onClick={()=>choose(filter===key?'all':key)}>
          <span>{label}</span><strong>{groups[key].length}</strong><small>{detail}</small>
        </button>)}
      </div>
      <details className="run-cost">
        <summary>本机名额与账号账单{data.slots&&' · 模型待核 '+data.pending+' 笔'}
          {data.slots?.model.blocked&&' · 模型暂停派发'}{data.slots?.render.blocked&&' · 渲染暂停派发'}</summary>
        {data.slots&&<>
          <p>模型名额　{capacity(data.slots.model)}</p>
          <p>渲染名额　{capacity(data.slots.render)}</p>
          <p>模型核账　{amount(data.billed,data.fees)} · 模拟制作 {data.simulations??'未知'} 笔另计</p>
          {!!data.pending&&<p>待核 {data.pending} 笔 · {data.unbounded===data.pending?'预留金额未知':'已知预留 '+formatFen(data.reserved)}
            {data.unbounded?' · '+data.unbounded+' 笔未登记上限':''}</p>}
        </>}
        {data.channelFees&&<>{(['live','simulation'] as const).map(k=>
          <p key={k}>{k==='live'?'真实渠道':'模拟渠道'}　{amount(data.channelFees![k].billed,data.channelFees![k].fees)}</p>)}</>}
        <p className="foot-note">待核实的任务仍可能占用名额。制作和渠道账单分开统计，含绑定信息缺失的旧记录。</p>
      </details>
      <div className="health-filter" role="group" aria-label="筛选运行记录">
        <input type="search" className="sm-field" placeholder="类型、状态或编号" aria-label="查找任务记录" value={query} onChange={(e)=>{setQuery(e.target.value);setLimit(10)}}/>
        {[['all','全部'],['blocked','待处理'],['human','待人工'],['failed','失败'],['fees','待核费用']].map(([key,label])=>
          <button key={key} type="button" className="sm-btn" aria-pressed={key===filter} onClick={()=>choose(key)}>{label} {groups[key].length}</button>)}
      </div>
      {filter==='queue'&&<p className="foot-note">调度轮从开轮算起，工作流从创建算起，渠道排期从到期算起。制作步骤从加入队列算起，领取后另列。</p>}
      {filter==='fees'&&<p className="foot-note">按制作任务或平台提交列出，含模拟记录。报价与预留金额均未计入实付。</p>}
      {!visible.length&&<p className="foot-note">{data.issues.length?'已读取的记录中暂无匹配项。':'当前筛选下没有待处理或在途记录。'}</p>}
      {visible.slice(0,limit).map((row,index)=><article tabIndex={-1} ref={index===0?firstRecord:undefined} key={row.kind+row.id+(row.requestId||'')} className="settings-field health-row">
        <div className="settings-field-label">{row.kind==='simulation'||row.mode==='local'||row.mode==='plan'?'':modes[row.mode]}{names[row.kind]}<div className="foot-note">第 {index+1} 条{row.revision?' · v'+row.revision:''}</div></div>
        <div className="settings-field-body">
          <div className="run-facts">
            <p>{statusAdvice(row)||'请核查运行记录'}</p>
            {row.deadline&&<p className={row.risk?'run-risk':'foot-note'}>
              {row.risk==='overdue'?'已过截止时间':row.risk==='soon'?'一小时内截止':'截止'} · {localMoment(row.deadline)}
            </p>}
            {row.status==='queued'&&<p className="foot-note">{row.waitSeconds==null?'等待起点未知':'已等待 '+elapsed(row.waitSeconds)}</p>}
            <details className="run-detail"><summary>记录详情</summary>
              {row.drafts!=null&&<p className="foot-note">{row.deliveries!=null?'确认送达 '+row.delivered+' / '+row.deliveries+' · ':''}已入稿库 {row.drafts} 篇</p>}
              {row.unbilled&&!['fee','invoice'].includes(row.status)&&<p className="foot-note">费用待核对</p>}
              {row.quote!=null&&<p className="foot-note">渠道报价 {formatFen(row.quote)} · 实际金额待核</p>}
              <p className="foot-note">{row.resources?.length?row.resources.map(k=>names[k]).join('、')+' · ':''}
                {row.bindingGeneration==null?'原绑定信息缺失':row.bindingGeneration===data.generation?'当前绑定':'原绑定已变化'}
                {row.generation?' · 步骤版本 '+row.generation:''}</p>
              {!row.href&&<p className="foot-note">暂时无法定位原任务</p>}
              <details><summary>操作编号</summary><code>{row.requestId||row.id}</code></details>
            </details>
          </div>
          {row.href&&<button type="button" className="sm-btn" disabled={busy||error||loading} onClick={()=>open(row)}>
            {row.requestId?'查询制作结果':row.kind==='channel'?'打开原排期':row.kind==='work'?'打开原工作':row.kind==='schedule'?'核对原调度':'查看原运行'}
          </button>}
        </div>
      </article>)}
      {visible.length>limit&&<button className="sm-btn run-more" type="button" onClick={()=>setLimit(limit+10)}>
        再看 {Math.min(10,visible.length-limit)} 条 · 剩余 {visible.length-limit} 条
      </button>}
    </>}
  </section>
}
