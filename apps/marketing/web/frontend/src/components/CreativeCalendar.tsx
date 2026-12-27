import ChannelRehearsal from "./ChannelRehearsal"
import { InstantInput, ZoneChoice } from './IdeaTimeZone'
import { deviceZone, zonedStamp } from './zonedDeadline'
import { accountChoices } from './accountChoices'
import { useCallback, useEffect, useRef, useState } from 'react'
import { onAccountSelectionChange, ApiError, onAccountBindingChange, request } from '../lib/api'
import { billingLabels, type EffectBilling } from '../lib/effectBilling'
import type { CalendarTarget } from '../lib/calendarNavigation'
import { calendarScheduleHref } from '../lib/calendarNavigation'
import RemoteStopStatus, { type RemoteStop } from './RemoteStopStatus'
import WeChatDraftPreparation from './WeChatDraftPreparation'

type Account={ accountId:string;displayName:string;platform:string;bindingGeneration:number;bound:boolean }
type Version={ versionId:string;workId:string;reviewId:string;number:number;title:string }
export type CreativeEntry=Version & {
  accountId?:string
  scheduleId:string
  campaignId?:string
  briefRevision?:number
  currentBrief?:{campaignId:string;briefRevision:number}
  preflight?:string[]
  operationId:string
  requestId:string
  dueAt:string
  onTimeUntil:string
  expiresAt:string
  generation:number
  platform:string
  state:string
  reason:string
  mode:string
  action:string
  writeBarrier:boolean
  maxFeeCents:number
  billing:EffectBilling
  remoteStop?:RemoteStop|null
  receipt:{ effect:string;readbackVerified?:boolean;channelReceiptId?:string }|null
  manualPackage:{ delivery:string;digest:string;downloaded:number }|null
  decisions:{ kind:string;at:string;detail:string }[]
  replacementScheduleId?:string
  replacesScheduleId?:string
}
type ChannelAvailability={ available:boolean;reason:string;executionBlock:string|null;grantExpiresAt:string|null }
type Calendar={
  account:Account
  preferences?:{deliveryMode?:string;feedbackMode?:string;version?:number}
  authorization?:{state:string;actions:string[]}
  approved:Version[]
  items:CreativeEntry[]
  fixture:boolean
  rehearsal?:boolean
  now:string
  channelAvailability:ChannelAvailability
  recoveryReadOnly?:boolean
  recoveryReadOnlyReason?:string
}
const unavailableChannelReason='当前账号的渠道排期不可用。'
const calendarReadOnlyLabels:Record<string,string>={
  source_sealed:'源端已封存，已审作品排期仅供查看。',
  writer_transferred:'当前实例不再持有外发写权。请在接管实例核查原操作。',
  unavailable:'暂时无法核对独立操作日志的排期写权限。已审作品排期仅供查看。',
}
const grantWindowWarning='排期窗口超出当前渠道授权有效期。执行时将重新检查授权。'
function channelAvailable(snapshot:Calendar){
  return snapshot.fixture&&snapshot.channelAvailability?.available===true
}
const deadlineFields=[['dueAt','到期时间'],['onTimeUntil','正常窗口截至'],['expiresAt','最晚执行时间']] as const
type Deadlines=Record<(typeof deadlineFields)[number][0],string>
type Adjustment={ scheduleId:string;kind:'reschedule';confirmedBriefRevision?:number;deadlines:Deadlines }|{ scheduleId:string;kind:'withdraw' }
const base='/api/creative-calendar'
const stateLabels:Record<string,string>={ scheduled:'已排期',paused:'已暂停',missed:'错过窗口',dispatching:'正在执行',
  unknown:'结果未知',record_pending:'远端成功，待补本地记录',draft:'已存草稿',accepted:'渠道已受理',
  published:'已发表',awaiting_handoff:'已备包，待人工交接',manual_delivery:'已人工交付',not_sent:'未发出',
  superseded:'已改期',withdrawn:'已撤回' }
const actionLabels:Record<string,string>={ manual:'人工交付',draft:'存草稿',submit:'递交待受理',publish:'发表' }
const receiptLabels:Record<string,string>={
  draft:'渠道已存草稿',accepted:'渠道已受理 · 发表待确认',
  published:'渠道已确认发表',manual_delivery:'已确认人工交接',
}
const decisions:Record<string,string>={ scheduled:'排期',early:'未到期',due:'正常到期',late:'迟到',missed:'错过',duplicate:'重复触发',
  paused:'暂停',unknown:'结果未知',record_pending:'等待补记',recorded:'交付已记账',archive_served:'已传送交接包',not_sent:'未发出',dispatching:'执行中',
  superseded:'原排期已替换',rescheduled:'改期',withdrawn:'撤回',recovery_review:'旧水位待确认' }
const post=(body?:unknown):RequestInit=>({ method:'POST',headers:{ 'Content-Type':'application/json' },body:body===undefined?undefined:JSON.stringify(body) })
const msg=(e:unknown)=>e instanceof Error?e.message:String(e)

function calendarState(row:CreativeEntry){return (row.mode==='simulation'?'离线模拟 · ':'')+(stateLabels[row.state]??row.state)}
function canAdjust(row:CreativeEntry){return row.state==='scheduled'||row.state==='paused'}
function deadlineError(deadlines:Deadlines){
  const due=Date.parse(deadlines.dueAt),normal=Date.parse(deadlines.onTimeUntil),end=Date.parse(deadlines.expiresAt)
  if(![due,normal,end].every(Number.isFinite))return '请填写三个有效的排期时间'
  if(due>normal||normal>end)return '请按到期、正常窗口截至、最晚执行时间排序'
  return ''
}

function ManualHandoff({ archiveUrl,downloaded,busy,onConfirm }:{
  archiveUrl:string
  downloaded:boolean
  busy:boolean
  onConfirm:(actor:string,recipient:string)=>void
}){
  const [actor,setActor]=useState('')
  const [recipient,setRecipient]=useState('')
  return <p><a href={archiveUrl} download>领取已审人工包</a>{' '}
    <span>{downloaded?'完整 ZIP 已传送。':'可在原作品或日历下载完整 ZIP。'}</span>{' '}
    <label>交接记录人 <input className="sm-field" value={actor} onChange={e=>setActor(e.target.value)}/></label>{' '}
    <label>人工接收人 <input className="sm-field" value={recipient} onChange={e=>setRecipient(e.target.value)}/></label>{' '}
    <button className="sm-btn" disabled={busy||!actor.trim()||!recipient.trim()} onClick={()=>onConfirm(actor,recipient)}>确认实际交接</button></p>
}

export default function CreativeCalendar({ inspect,onItems,target,onTargetHandled }:{
  inspect?:string
  onItems:(rows:CreativeEntry[])=>void
  target?:CalendarTarget
  onTargetHandled:()=>void
}) {
  const [accounts,setAccounts]=useState<Account[]>([]),[account,setAccount]=useState('')
  const [data,setData]=useState<Calendar|null>(null),[version,setVersion]=useState('')
  const [action,setAction]=useState('manual'),[fee,setFee]=useState(0),[fault,setFault]=useState('')
  const [zone, setZone] = useState(deviceZone)
  const localMoment = (value: string) => zonedStamp(value, zone)
  const [due,setDue]=useState(''),[normal,setNormal]=useState(''),[end,setEnd]=useState('')
  const [busy,setBusy]=useState(false),[error,setError]=useState('')
  const [adjustment,setAdjustment]=useState<Adjustment|null>(null)
  const [noActiveAccount,setNoActiveAccount]=useState(false)
  const [targetNotice,setTargetNotice]=useState('')
  const [focus,setFocus]=useState('')
  const [search,setSearch]=useState('')
  const [stateFilter,setStateFilter]=useState('')
  const [writing,setWriting]=useState(false)
  const [mobileDetail,setMobileDetail]=useState(false)
  const directoryRef=useRef<HTMLElement>(null)
  const [reveal,setReveal]=useState<{id:string;original:boolean}>()
  function openRow(id:string,original=false){
    setFocus(id);setMobileDetail(true);setWriting(false)
    if(original){setStateFilter('');setSearch('')}
    setReveal({id,original})
  }
  const availableRow=!!reveal&&data?.items.some(row=>row.scheduleId===reveal.id)
  useEffect(()=>{
    if(!reveal||!availableRow)return
    const card=document.getElementById('schedule-'+reveal.id)
    if(!card||card.hidden)return
    if(reveal.original)card.querySelector('details[data-original-operation]')?.setAttribute('open','')
    card.focus({preventScroll:true});card.scrollIntoView({block:'nearest'})
  },[reveal,availableRow])
  const [inspected,setInspected]=useState<string>()
  if(inspect!==inspected&&(!inspect||data)){
    setInspected(inspect)
    if(inspect&&data?.items.some(r=>r.scheduleId===inspect))openRow(inspect,true)
  }
  const pending=useRef(new Map<string,string>())
  const pendingAdjustments=useRef(new Map<string,string>())
  const loadedAccount=useRef('')
  const loadedGeneration=useRef<number | undefined>(undefined)
  const running=useRef<number | undefined>(undefined)
  const [renderedScope,setRenderedScope]=useState(0)
  const sequence=useRef(0)
  const scopeVersion=useRef(0)
  const resetPending=useRef(false)
  const invalidateRequests = useCallback(() => {
    ++sequence.current;++scopeVersion.current
  }, [])
  const clearCalendar = useCallback(() => {
    setAction('manual');setFault('');setFee(0);setReveal(undefined);setTargetNotice('')
    setFocus('');setSearch('');setWriting(false);setStateFilter('');setMobileDetail(false)
    setAdjustment(null);setError('');setData(null);onItems([])
    resetPending.current=true
  }, [onItems])
  const invalidateScope = useCallback(() => {
    invalidateRequests()
    loadedAccount.current=''
    loadedGeneration.current=undefined
    clearCalendar()
    setBusy(false)
  }, [clearCalendar, invalidateRequests])
  const load = useCallback(async (reset=false) => {
    const seq=++sequence.current
    return request<{ active:string|null;accounts:Account[] }>('/api/operating-accounts').then(async directory=>{
      if(seq!==sequence.current)return
      const binding=directory.accounts.find(entry=>entry.accountId===directory.active)
      if(reset)resetPending.current=true
      if(loadedAccount.current!==(directory.active||'')||loadedGeneration.current!==binding?.bindingGeneration){
        if(loadedAccount.current){
          ++scopeVersion.current
          setBusy(false)
        }
        loadedAccount.current=directory.active||''
        loadedGeneration.current=binding?.bindingGeneration
        clearCalendar()
      }
      setAccounts(directory.accounts);setAccount(directory.active||'')
      setNoActiveAccount(!directory.active)
      if(!directory.active){setData(null);onItems([]);return}
      if(!binding)throw Error('请重新核对排期账号')
      const snapshot=await request<Calendar>(base)
      if(seq!==sequence.current)return
      if(snapshot.account.accountId!==directory.active||snapshot.account.bindingGeneration!==binding.bindingGeneration){
        invalidateScope()
        setError('账号或绑定已变化，请重新核对排期')
        return
      }
      setRenderedScope(scopeVersion.current)
      setData(snapshot);onItems(snapshot.items.map(item => ({ ...item, accountId: snapshot.account.accountId })))
      if(!channelAvailable(snapshot)){setAction('manual');setFault('')}
      setAdjustment(old => !snapshot.recoveryReadOnly && old && snapshot.items.some(row =>
        row.scheduleId === old.scheduleId && canAdjust(row)) ? old : null)
      setVersion(old=>snapshot.approved.some(v=>v.versionId===old)?old:(snapshot.approved[0]?.versionId||''))
      if(resetPending.current){
        resetPending.current=false
        setVersion(snapshot.approved[0]?.versionId||'');setAction('manual');setFault('')
        const t=new Date(snapshot.now).getTime()+300000
        const start = Math.floor(t / 1000) * 1000
        setDue(new Date(start).toISOString())
        setNormal(new Date(start + 60000).toISOString())
        setEnd(new Date(start + 3600000).toISOString())
      }
    }).catch(e=>{
      if(seq===sequence.current)setError(msg(e))
    })
  }, [clearCalendar, invalidateScope, onItems])
  useEffect(()=>{
    void load(true)
    const timer=window.setInterval(()=>{void load()},8000)
    const accountSelected=()=>{
      invalidateScope()
      void load(true)
    }
    const stopSelection = onAccountSelectionChange(accountSelected)
    const stopBindingListener=onAccountBindingChange((accountId)=>{
      if(!loadedAccount.current||accountId===loadedAccount.current)accountSelected()
    })
    return ()=>{
      invalidateRequests()
      clearInterval(timer)
      stopSelection()
      stopBindingListener()
    }
  }, [invalidateRequests, invalidateScope, load])
  const [handled,setHandled]=useState<CalendarTarget>()
  if(!target&&handled)setHandled(undefined)
  if(target&&target!==handled&&(data||noActiveAccount)){
    setHandled(target)
    const original=data?.account.accountId===target.accountId&&data.items.find(
      row=>row.scheduleId===target.scheduleId&&row.operationId===target.operationId,
    )
    if(original){
      openRow(original.scheduleId,true)
      setTargetNotice('')
    }else{
      setTargetNotice('当前经营账号无法打开该原排期。请核对所选账号和原操作。')
    }
  }
  useEffect(()=>{
    if(target&&target===handled)onTargetHandled()
  },[handled,onTargetHandled,target])
  async function run(fn:()=>Promise<unknown>,reset=false){
    const scope=scopeVersion.current
    if(running.current===scope)return
    running.current=scope
    setBusy(true);setError('')
    try{await fn();if(scope===scopeVersion.current)await load(reset)}
    catch(e){if(scope===scopeVersion.current)setError(msg(e))}
    finally{
      if(running.current===scope)running.current=undefined
      if(scope===scopeVersion.current)setBusy(false)
    }
  }
  async function create(){
    const current=data?.approved.find(v=>v.versionId===version)
    if(!current||!data||data.account.accountId!==loadedAccount.current)return
    if(action!=='manual'&&!channelAvailable(data))throw new Error(data.channelAvailability?.reason||unavailableChannelReason)
    const body={ workId:current.workId,versionId:version,reviewId:current.reviewId,generation:data.account.bindingGeneration,
      action,maxFeeCents:fee,fault:action==='manual'?'':fault,dueAt:new Date(due).toISOString(),
      onTimeUntil:new Date(normal).toISOString(),expiresAt:new Date(end).toISOString() }
    const signature=JSON.stringify([data.account.accountId,body])
    const intent=pending.current.get(signature)??crypto.randomUUID()
    const scope=scopeVersion.current
    pending.current.set(signature,intent)
    try{
      const saved=await request<CreativeEntry>(base,post({ ...body,intentId:intent }))
      if(scope===scopeVersion.current&&saved.scheduleId)openRow(saved.scheduleId,true)
      if(saved.scheduleId&&pending.current.get(signature)===intent)pending.current.delete(signature)
    }catch(e){
      if(action!=='manual'&&scope===scopeVersion.current)await load()
      throw e
    }
  }
  async function applyAdjustment(edit:Adjustment){
    const url=base+'/'+edit.scheduleId+'/'+edit.kind
    const activeScope=scopeVersion.current
    if(edit.kind==='withdraw'){
      await request<CreativeEntry>(url,post())
    }else{
      const validation=deadlineError(edit.deadlines)
      if(validation)throw new Error(validation)
      const body={
        confirmedBriefRevision:edit.confirmedBriefRevision,
        dueAt:new Date(edit.deadlines.dueAt).toISOString(),
        onTimeUntil:new Date(edit.deadlines.onTimeUntil).toISOString(),
        expiresAt:new Date(edit.deadlines.expiresAt).toISOString(),
      }
      const signature=JSON.stringify([edit.scheduleId,body])
      const intentId=pendingAdjustments.current.get(signature)??crypto.randomUUID()
      pendingAdjustments.current.set(signature,intentId)
      try{
        const saved=await request<CreativeEntry>(url,post({ ...body,intentId }))
        if(activeScope===scopeVersion.current&&saved.scheduleId)openRow(saved.scheduleId)
        pendingAdjustments.current.delete(signature)
      }catch(e){
        if(e instanceof ApiError&&e.status>=400&&e.status<500&&e.status!==408){
          pendingAdjustments.current.delete(signature)
        }
        throw e
      }
    }
    setAdjustment(current=>current===edit?null:current)
  }
  const archiveUrl=(id:string)=>window.location.pathname.replace(/\/index\.html$/,'').replace(/\/$/,'')+base+'/'+id+'/manual-archive'
  const availability=data?.channelAvailability
  const available=Boolean(data&&channelAvailable(data))
  const grantExpiry=availability?.grantExpiresAt
  const grantExpiryTime=grantExpiry?Date.parse(grantExpiry):NaN
  const afterGrantExpiry=available&&action!=='manual'&&Date.parse(end)>=grantExpiryTime
  const selectedVersion=data?.approved.find(item=>item.versionId===version)
  const recoveryReadOnly=data?.recoveryReadOnly===true
  const pendingRows=data?.items.filter(r=>r.preflight?.length||r.writeBarrier||['unknown','record_pending','missed','awaiting_handoff'].includes(r.state))??[]
  const matches=(data?.items??[]).filter(row=>(!stateFilter||row.state===stateFilter||stateFilter==='attention'&&pendingRows.includes(row))&&
    [row.title,row.scheduleId,row.operationId,row.reason,calendarState(row)].join(' ').toLowerCase().includes(search.trim().toLowerCase()))
  const current=matches.find(row=>row.scheduleId===focus)??matches[0]
  const editing=writing||!data?.items.length
  return <section className="approved-schedules" aria-label="已审作品排期">
    <div className="schedule-heading">
      <h2>已审作品排期</h2>
      {data&&<button className="sm-btn" disabled={busy} onClick={()=>void run(async()=>{})}>刷新排期状态</button>}
      {data&&!!data.items.length&&!recoveryReadOnly&&<button className="sm-btn sm-btn--primary" onClick={()=>setWriting(!writing)}>
        {writing?'返回排期列表':'安排已审作品'}</button>}
    </div>
    {error&&<p role="alert">{error}</p>}
    {!data&&!error&&!noActiveAccount&&<p role="status">正在读取排期与授权范围…</p>}
    {noActiveAccount&&<p>{accounts.length?'选择经营账号，查看已审作品和原排期。':'还没有经营账号。'} <a href="#/accounts">管理账号</a></p>}
    {targetNotice&&<p role="status">{targetNotice}</p>}
    <label>排期账号 <select className="sm-field" value={account} disabled={busy} onChange={(e)=>{
      const id=e.target.value
      invalidateScope()
      setAccount(id)
      void run(()=>request('/api/operating-accounts/'+id+'/select',post()),true)
    }}><option disabled value="">选择经营账号</option>{accountChoices(accounts).map(({account:a,label})=><option key={a.accountId} value={a.accountId}>{label}</option>)}</select></label>
    {data&&<>
      <div className="schedule-policy">
      <p>{data.account.platform} · 绑定代次 {data.account.bindingGeneration} · {data.account.bound?'已绑定':'未绑定'}</p>
      <p>账号偏好 · {data.preferences?.deliveryMode || '未指定交付方式'} · {data.preferences?.feedbackMode || '未指定反馈方式'}
        {' '}<a href="#/profile?package=delivery">查看账号包</a></p>
      {data.authorization&&<p>当前绑定权限 · {data.authorization.state==='simulation'?'仅作演练 · ':''}
        {data.authorization.actions.includes('draft_create')?'可通过接口建草稿':
          data.authorization.actions.includes('browser_draft')?'仅授权网页存草稿':'未授权建草稿'} · {data.authorization.actions.includes('publish')?'有发表授权':'未授权发表'}
        {' '}<a href="#/accounts">核对授权</a></p>}
      {recoveryReadOnly&&<p role="status">{calendarReadOnlyLabels[data.recoveryReadOnlyReason??'']||
        '当前实例的已审作品排期仅供查看。'}</p>}
      {!recoveryReadOnly&&!available&&<p role="status">{availability?.reason||unavailableChannelReason}</p>}
      {!recoveryReadOnly&&availability?.executionBlock&&<p role="status">渠道执行受阻 · {availability.executionBlock}</p>}
      {grantExpiry&&<p>渠道授权到期时间 {localMoment(grantExpiry)}</p>}
      </div>
      <div className="schedule-editor" hidden={!editing}>
      {!recoveryReadOnly&&!!data.approved.length&&<h3>安排已审作品</h3>}
      {!recoveryReadOnly&&(data.approved.length?<fieldset disabled={busy}>
        <label>已审作品 <select className="sm-field" value={version} onChange={e=>setVersion(e.target.value)}>{data.approved.map(v=><option value={v.versionId} key={v.versionId}>{v.title} · v{v.number}</option>)}</select></label>{' '}
        <label>排期动作 <select className="sm-field" value={action} onChange={e=>setAction(e.target.value)}><option value="manual">人工交付</option>
          {data.fixture&&Object.entries(actionLabels).filter(([k])=>k!=='manual'&&(!data.rehearsal||
              (k==='draft'?['toutiao','wechat-oa'].includes(data.account.platform):data.account.platform!=='wechat-oa'))).map(([k,v])=><option key={k} value={k} disabled={!available}>离线模拟 · {v}</option>)}</select></label>
          <ZoneChoice value={zone} change={setZone} disabled={busy} label="交付时区"/>
          <small>切换时区保留同一时刻，按当前所选时区输入。</small>
          <p><InstantInput zone={zone} label="到期时间" value={due} change={setDue}/>{' '}
            <InstantInput zone={zone} label="正常窗口截至" value={normal} change={setNormal}/>{' '}
            <InstantInput zone={zone} label="最晚执行时间" value={end} change={setEnd}/></p>
        {afterGrantExpiry&&<p role="status">{grantWindowWarning}</p>}
        <label>本次费用上限（分） <input className="sm-field" type="number" min="0" value={fee} onChange={e=>setFee(Number(e.target.value))}/></label>{' '}
        {data.fixture&&action!=='manual'&&<label>渠道演练 <select className="sm-field" value={fault} onChange={e=>setFault(e.target.value)}>
          <option value="">正常返回</option><option value="before_send">发出前中断</option><option value="after_accept">受理后断线</option><option value="after_receipt">远端成功后中断本地落账</option></select></label>}{' '}
        <button className="sm-btn" disabled={!version||!due||!normal||!end||fee<0||(action!=='manual'&&!available)} onClick={()=>void run(create)}>保存作品排期</button>
      </fieldset>:<p>当前账号还没有可排期的整体已审版本。 <a href="#/ideas">查看活动与作品审核</a></p>)}
      {!recoveryReadOnly&&data.account.platform==='wechat-oa'&&selectedVersion&&
        <WeChatDraftPreparation
          key={JSON.stringify([data.account.accountId, data.account.bindingGeneration,
            selectedVersion.workId, selectedVersion.versionId, selectedVersion.reviewId])}
          workId={selectedVersion.workId}
          versionId={selectedVersion.versionId}
          reviewId={selectedVersion.reviewId}
          generation={data.account.bindingGeneration}
          onScheduled={()=>{if(renderedScope===scopeVersion.current)void load()}}
        />}
      </div>
      <div hidden={editing} className="schedule-browser" data-inspect={mobileDetail&&!!current}>
        <nav ref={directoryRef} tabIndex={-1} aria-label="排期列表">
          <input className="sm-field" type="search" aria-label="搜索已审排期" placeholder="搜索作品、状态或原操作" value={search} onChange={e=>setSearch(e.target.value)}/>
          <select className="sm-field" aria-label="筛选排期状态" value={stateFilter} onChange={e=>setStateFilter(e.target.value)}>
            <option value="">全部排期 · {data.items.length}</option>
            <option value="attention">需处理 · {pendingRows.length}</option>
            {Array.from(new Set(data.items.map(row=>row.state))).map(key=><option key={key} value={key}>{stateLabels[key]||key} · {data.items.filter(r=>r.state===key).length}</option>)}
          </select>
          {!matches.length&&<p>没有符合条件的排期。<button className="sm-btn" onClick={()=>{setSearch('');setStateFilter('')}}>清除筛选</button></p>}
          {matches.map(r=><button type="button" key={r.scheduleId} className="schedule-index-row" aria-current={current?.scheduleId===r.scheduleId?'page':undefined}
            onClick={()=>openRow(r.scheduleId)}>
            <span>{r.title}</span><small>{localMoment(r.dueAt)} · {calendarState(r)}</small>
          </button>)}
        </nav>
        <div className="schedule-inspector">
          <button className="sm-btn schedule-back" onClick={()=>{setMobileDetail(false);requestAnimationFrame(()=>directoryRef.current?.querySelector<HTMLButtonElement>('[aria-current]')?.focus())}}>返回排期列表</button>
      {data.items.map((row)=>{
        const campaign=row.campaignId||row.currentBrief?.campaignId
        const related=(id:string)=>{
          const original=data.items.find(entry=>entry.scheduleId===id)
          return original&&calendarScheduleHref({accountId:data.account.accountId,scheduleId:id,operationId:original.operationId})
        }
        const edit=canAdjust(row)&&adjustment?.scheduleId===row.scheduleId?adjustment:null
        const validation=edit?.kind==='reschedule'?deadlineError(edit.deadlines):''
        return <article hidden={current?.scheduleId!==row.scheduleId} key={row.scheduleId} id={'schedule-'+row.scheduleId} data-schedule={row.scheduleId} tabIndex={-1}>
          <h3>{row.title} · {calendarState(row)}</h3>
              <ZoneChoice value={zone} change={setZone} disabled={busy} label="查看时区"/>
              <p>{actionLabels[row.action]} · {localMoment(row.dueAt)} · 绑定代次 {row.generation}</p>
          {campaign&&<p>原简报 {row.briefRevision?'v'+row.briefRevision:'版本未登记'} · 当前 {row.currentBrief?'v'+row.currentBrief.briefRevision:'待核'}
            {' '}<a href={'#/ideas/campaign/'+campaign}>核对活动</a>{' '}
            <a href={'#/ideas/campaign/'+campaign+'/'+row.workId+'/'+row.versionId}>
              {row.manualPackage?'查看交付与回填':'查看原作品'}</a></p>}
          {!!row.preflight?.length&&<p role="status">排期待核 · {row.preflight.join('；')}</p>}
          {canAdjust(row)&&Date.parse(data.now)>Date.parse(row.expiresAt)&&<p>执行窗口已过，请核查原操作后改期或撤回。</p>}
          {row.replacementScheduleId&&<p>新排期 <a href={related(row.replacementScheduleId)}>查看新排期</a></p>}
          {row.replacesScheduleId&&<p>原排期 <a href={related(row.replacesScheduleId)}>查看原排期</a></p>}
          {row.reason&&<p role="status">{row.reason}</p>}{row.writeBarrier&&<p>核对原操作前，目标账号的新渠道写入已暂停。</p>}
          {data.rehearsal&&row.mode==="simulation"&&row.receipt&&!recoveryReadOnly&&<ChannelRehearsal schedule={row.scheduleId}/>}
          <details data-original-operation><summary>原操作与决定</summary>
            <p>排期 {row.scheduleId} · 操作 {row.operationId} · 请求 {row.requestId}</p>
            <p>作品 {row.versionId} · 审批 {row.reviewId}</p>
            <p>正常窗口截至 {localMoment(row.onTimeUntil)} · 最晚执行时间 {localMoment(row.expiresAt)}</p>
            <p>回执 · {row.mode==='simulation'&&'离线模拟 · '}{row.receipt
              ? (row.receipt.effect==='draft'&&row.receipt.readbackVerified===true
                ? '原草稿读回已核对'
                : receiptLabels[row.receipt.effect]||'已登记原回执')
              : '暂无可核对回执'}</p>
            {row.receipt?.channelReceiptId&&<p>渠道回执编号 {row.receipt.channelReceiptId}</p>}
            {row.billing&&<p>费用 {billingLabels[row.billing.status]||row.billing.status} · 预留 {row.billing.quote} 分{row.billing.actual!==null?' · 实记 '+row.billing.actual+' 分':''}</p>}
            {typeof row.maxFeeCents==='number'&&<p>授权费用上限 {row.maxFeeCents} 分</p>}
            {row.billing?.bill&&<p>账单 {row.billing.bill}</p>}
            {row.remoteStop&&<RemoteStopStatus stop={row.remoteStop}/>}
            {row.decisions.map((d,i)=><p key={i}>{localMoment(d.at)} · {decisions[d.kind]||d.kind} · {d.detail}</p>)}
            {row.receipt&&<pre style={{ whiteSpace:'pre-wrap',overflowWrap:'anywhere' }}>{JSON.stringify(row.receipt,null,2)}</pre>}</details>
          {!recoveryReadOnly&&<>
            <button className="sm-btn" disabled={busy} onClick={()=>void run(()=>request(base+'/'+row.scheduleId+'/trigger',post()))}>检查到期</button>{' '}
            {row.writeBarrier&&<button className="sm-btn" disabled={busy} onClick={()=>void run(()=>request(base+'/'+row.scheduleId+'/reconcile',post()))}>核查原操作</button>}
            {canAdjust(row)&&!edit&&<>
              <button className="sm-btn" disabled={busy} onClick={()=>{
                setError('')
                setAdjustment({ scheduleId:row.scheduleId,kind:'reschedule',confirmedBriefRevision:row.currentBrief?.briefRevision,deadlines:{
                      dueAt:row.dueAt,onTimeUntil:row.onTimeUntil,
                      expiresAt:row.expiresAt,
                } })
              }}>改期</button>{' '}
              <button className="sm-btn" disabled={busy} onClick={()=>{
                setError('');setAdjustment({ scheduleId:row.scheduleId,kind:'withdraw' })
              }}>撤回排期</button>
            </>}
            {edit&&<fieldset disabled={busy}>
              <legend>{edit.kind==='reschedule'?'修改排期时间':'确认撤回排期'}</legend>
              {edit.kind==='reschedule'?<>
                {edit.confirmedBriefRevision!=null&&<p>保存即确认按简报 v{edit.confirmedBriefRevision} 改期，保留原审批及原操作。</p>}
                    <ZoneChoice value={zone} change={setZone} disabled={busy} label="改期时区"/>
                    {deadlineFields.map(([field,label]) => <InstantInput key={field} zone={zone} label={label}
                      value={edit.deadlines[field]} change={instant => setAdjustment({
                        ...edit, deadlines: { ...edit.deadlines, [field]: instant },
                      })}/>)}
                {validation&&<p role="status">{validation}</p>}
                {row.action!=='manual'&&Date.parse(edit.deadlines.expiresAt)>=grantExpiryTime&&<p role="status">{grantWindowWarning}</p>}
              </>:<p>撤回后，这条排期将停止执行，原操作和决定仍可查看。</p>}
              <button className="sm-btn" disabled={Boolean(validation)} onClick={()=>void run(()=>applyAdjustment(edit))}>
                {edit.kind==='reschedule'?'保存改期':'确认撤回'}
              </button>{' '}
              <button className="sm-btn" onClick={()=>{setAdjustment(null);setError('')}}>取消</button>
            </fieldset>}
            {row.state==='awaiting_handoff'&&<ManualHandoff archiveUrl={archiveUrl(row.scheduleId)} busy={busy} downloaded={row.manualPackage?.downloaded===1}
              onConfirm={(actor,recipient)=>void run(()=>request(base+'/'+row.scheduleId+'/handoff',post({ actor,recipient })))}/>}
          </>}
        </article>
      })}
        </div>
      </div>
    </>}
  </section>
}
