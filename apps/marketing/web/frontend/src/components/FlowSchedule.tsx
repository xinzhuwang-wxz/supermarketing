import { NoticeHistory, type NoticeEvent } from './ReviewNotification'
import { localMoment } from '../lib/localMoment'
import { inputIssue } from '../lib/skillsFlowInputs'
import { useEffect, useEffectEvent, useRef, useState } from 'react'
import { ApiError, request } from '../lib/api'
import { pendingCommandKey, readPendingCommand, storePendingCommand } from '../lib/pendingCommand'
import { caption, type Fields } from '../lib/skillsFlow'
import { states } from '../lib/manuscripts'
import { InputFields } from './SkillsFlowData'
import { EditorialCosts, Fee, type Charge, type Money } from './EditorialCosts'
import { accountHint, accountLabel, type Directory } from './workspaceNavigation'
import { PLATFORMS } from '../lib/publicationPlatforms'
import './FlowSchedule.css'

type Props = { accountId:string; workflowId:string; version:number; onOpenRun:(id:string)=>void }
type Config = { times:string[]; timeZone:string; sources:string[]; inputs:Fields; enabled:boolean; receiver?:string }
type Outcome = {
  qualified:number | null
  zeroReason?:string
  gaps:string[]
  receipts:{
    manuscriptId:string
    variantId?:string
    revision?:number
    status?:string
    notification?:string
    currentNotification?:string
    notificationHistory?:NoticeEvent[]
  }[]
}
type Forecast = {
  nextSlot?:string
  since:string
  slots:{ time:string;scheduledAt:string;roundId:string|null }[]
  windows:{ source:string;start:string;confirmed:boolean }[]
}
type Round = {
  id:string
  triggerRequestId?:string
  recovery?:{ action:'settle'|'continue'|'dismiss';at:string;requestId:string }
  startedAt?:string
  updatedAt:string
  scheduleRevision?:number
  previousRounds?:string[]
  runId:string
  version:number
  status:string
  error:string
  source:string
  createdAt:string
  timeZone:string
  from:string
  through:string
  gaps:string[]
  newIds:string[]
  reusedIds:string[]
  outcomes?:Outcome[]
  sourceWindows:Record<string,{ from:string;through:string }>
  deliveries:{ scheduleId:string; scheduledAt:string; deliveredAt:string; messageId:string }[]
}
type PaidScope = {
  nested:boolean
  accountId:string
  bindingGeneration:number
  flowId:string
  version:number
  model:string
  grantRevision:number
  flowDigest:string
}
type ScheduleCommand = Fields & { requestId:string; action:string }
type Budget = {
  billingUnavailable?:boolean
  unbilled?:number
  billedAmounts?:Money[]
  scope:PaidScope
  perRound:number
  total:number
  used:number
  pending:number
  pendingRequestId:string | null
  expiresAt:string
  active:boolean
}
type State = {
  forecast?:Forecast|null
  charges?:Record<string,Charge[]>
  queuedRoundId?:string|null
  accountId:string
  flowId:string
  activeVersion?:number
  bindingChanged?:boolean
  revision:number
  config:Config
  receiverReady:boolean
  pending:string
  error:string
  rounds:Round[]
  paidScope:PaidScope | null
  budget:Budget | null
  maxPerRound:number
  accountLabel:string
  flowName:string
  rules:{ id?:string; time:string; nextAt?:string; status?:string }[]
}
const scheduleIssues = new Map([
  ['定时授权的原账号、绑定代次或工作流不符','账号、绑定或流程已变化，请重新核对后授权。'],
  ['原定时请求结果未知，请先核实上次调用','上次模型调用尚未确认，请先查结果，勿重复提交。'],
  ['原定时请求回执未知，请在调度中核实上次调用','请先在调度设置中核对上次模型调用，勿重复提交。'],
  ['此授权请求已变更或撤销，请核对原操作','上次授权已变化或撤销，请核对授权记录。'],
  ['原账号绑定已变化，请核对后重新开轮','账号已重新绑定，请核对授权后再运行。'],
  ['开轮结果待核对，请查回原轮','请先核对上次运行是否已启动，勿重复提交。'],
  ['原调度、账号或工作流已变化，请核查并结束未启动的原轮','定时设置、账号或流程已变化，请核对并结束尚未启动的任务。'],
  ['本轮未确认，请核对调度、账号权限和 DSH 连接','本次运行待确认，请检查定时设置、账号权限和服务连接。'],
  ['调度记录不可读，请检查原目录后重试','暂时无法读取调度记录，请恢复工作区连接后刷新。'],
  ['请先保存并确认手动运行','请先保存设置，再确认立即运行。'],
])
const scheduleIssue = (message:string) => scheduleIssues.get(message) ?? message

const stamp = (time:string, zone:string) => new Date(time).toLocaleString('zh-CN',{ timeZone:zone,hour12:false })

export function FlowSchedule(props:Props) {
  return <ScheduleEditor key={JSON.stringify([props.accountId,props.workflowId,props.version])} {...props} />
}

function ScheduleEditor({ accountId,workflowId,version,onOpenRun }:Props) {
  const url = '/api/skills-flow/'+encodeURIComponent(workflowId)+'/schedule?accountId='+encodeURIComponent(accountId)
  const [state,setState] = useState<State>()
  const [historyLimit,setHistoryLimit]=useState(8)
  const [historyOpen,setHistoryOpen]=useState(false)
  const [mobileSetup,showSetup]=useState(false)
  const [draft,setDraft] = useState<Config>()
  const [loading,setLoading] = useState(true)
  const [error,setError] = useState('')
  const reading = useRef<AbortController | null>(null)
  const writing = useRef(false)
  const [restricted,setRestricted] = useState(false)
  const [readError,setReadError] = useState('')
  const [checkedAt,setCheckedAt] = useState('')
  const [refresh,reload] = useState(0)
  const [editingRevision,edit] = useState<number>()
  const dirty = editingRevision !== undefined
  const [notice,say] = useState('')
  const [perRound,setPerRound] = useState('')
  const [total,setTotal] = useState('')
  const [expiry,setExpiry] = useState('')
  const [approved,setApproved] = useState(false)
  const scope = state?.paidScope
  const budget = state?.budget
  const expiryDate = new Date(expiry)
  const [now,setNow] = useState(()=>Date.now())
  useEffect(()=>{
    if (!approved) return
    const sync = ()=>setNow(Date.now())
    const timer = window.setInterval(sync,1000)
    document.addEventListener('visibilitychange',sync)
    return ()=>{
      window.clearInterval(timer)
      document.removeEventListener('visibilitychange',sync)
    }
  },[approved])
  const canAuthorize = !scope || (!scope.nested && approved && !!accountId && Number.isSafeInteger(+perRound) && +perRound > 0 &&
    +perRound <= state!.maxPerRound && Number.isSafeInteger(+total) && +total >= +perRound && expiryDate.getTime() > now)
  const [identity,setIdentity] = useState<Directory['current']>()
  useEffect(() => {
    if (!accountId) return
    const controller = new AbortController()
    void request<Directory>('/api/operating-accounts?limit=0',{ signal:controller.signal,cache:'no-store' })
      .then(({ active,current }) => {
        if (!controller.signal.aborted && active===accountId && current?.accountId===accountId) setIdentity(current)
      }).catch(() => { /* The schedule remains the authority for this account and version. */ })
    return () => controller.abort()
  },[accountId])
  const owner = identity && identity.displayName===state?.accountLabel &&
    (!scope || identity.bindingGeneration===scope.bindingGeneration) ? identity : undefined
  const platform = PLATFORMS.find(item=>item.key===owner?.platform)?.label
  const hint = owner && (accountHint(owner) || (owner.duplicate ? owner.subject : ''))
  const account = accountLabel(state?.accountLabel || '本地工作区',platform || '',hint || '')
  const target = (v:number) => account+' · 「'+state?.flowName+'」v'+v
  const budgetSummary = scope && canAuthorize
    ? '仅授权当前账号和此版本使用 '+scope.model+'。每轮最多 '+perRound+' 次，累计最多 '+total+' 次。\n'+
      '截止 '+localMoment(expiryDate)+'（'+Intl.DateTimeFormat().resolvedOptions().timeZone+'）。'+
      '会向方舟发送所需来源、规则和稿件。限制调用次数，费用以方舟账单为准。改绑后需重新授权，暂停定时会撤销授权。'
    : ''
  const [retry,setRetry] = useState<ScheduleCommand>()
  const receive = useEffectEvent((value:State) => {
    if (value.paidScope?.flowDigest !== scope?.flowDigest || value.paidScope?.grantRevision !== scope?.grantRevision ||
        value.paidScope?.bindingGeneration !== scope?.bindingGeneration || value.paidScope?.model !== scope?.model ||
        value.bindingChanged || value.revision !== state?.revision) setApproved(false)
    setState(value)
    if (!dirty) setDraft(value.config)
    setRestricted(false)
    setCheckedAt(new Date().toISOString())
    setReadError('')
  })
  useEffect(() => {
    async function read() {
      if (document.hidden || writing.current || reading.current) return
      const controller = new AbortController()
      reading.current = controller
      try {
        const value = await request<State>(url,{ signal:controller.signal })
        if (controller.signal.aborted) return
        if (value.flowId !== workflowId || value.accountId !== accountId || value.activeVersion !== version) {
          setRestricted(true)
          setApproved(false)
          setReadError('账号或启用版本已变化，请重新打开当前流程核对。')
          return
        }
        receive(value)
      } catch (e) {
        if (!controller.signal.aborted) {
          if (e instanceof ApiError && [401,403,404].includes(e.status)) {
            setRestricted(true)
            setApproved(false)
          }
          setReadError(e instanceof Error ? scheduleIssue(e.message) : '调度记录读取失败')
        }
      } finally {
        if (reading.current === controller) {
          reading.current = null
          setLoading(false)
        }
      }
    }
    void read()
    const timer = window.setInterval(read,30000)
    document.addEventListener('visibilitychange',read)
    return () => {
      window.clearInterval(timer)
      document.removeEventListener('visibilitychange',read)
      reading.current?.abort()
      reading.current = null
    }
  }, [url,refresh,version,workflowId,accountId])

  function update(values:Partial<Config>) {
    setDraft(old => old && { ...old,...values })
    edit(revision=>revision ?? state?.revision)
    say('')
  }

  async function send(action:string, prior?: ScheduleCommand) {
    if (loading || writing.current || !state || !draft) return
    const { times,timeZone,sources,inputs } = draft
    if (!prior && action === 'enable' && (!canAuthorize || !window.confirm(
      target(version)+'\n每天 '+times.join('、')+'（'+timeZone+'）运行。接收定时通知本身不调用模型。\n'+
      (budgetSummary || '按届时启用的版本执行，新增付费采编须另行授权。')+
      '\n运行可能生成待审稿。确认启用定时？'))) return
    if (!prior && action==='enable' && scope && expiryDate.getTime() <= Date.now()) {
      setNow(Date.now())
      return
    }
    if (prior && action==='manual' && !window.confirm(target(version)+
      '\n先查上次运行是否已受理。只有尚未受理时才执行已确认的任务，可能生成待审稿。确认继续？')) return
    if (!prior && action === 'manual' && !window.confirm(target(version)+'\n'+stamp(new Date().toISOString(),timeZone)+
      '（'+timeZone+'）\n按已保存的输入立即运行一次？可能生成待审稿，不改变定时时间，也不授权付费采编。')) return
    const recover = ['settle','continue','dismiss'].includes(action)
    const pendingRound = state.rounds.find(row=>row.id===(prior?.roundId ?? state.queuedRoundId))
    const pendingLabel = pendingRound ? target(pendingRound.version)+'\n'+stamp(pendingRound.createdAt,pendingRound.timeZone)+
      '（'+pendingRound.timeZone+'）\n' : target(version)+'\n'
    if (!prior && action==='continue' && !window.confirm(pendingLabel+
      '按已保存的输入继续？已启动的任务只补记结果，不会重跑。尚未启动时将按原授权执行，可能生成待审稿或产生已授权的模型费用。')) return
    if (!prior && action==='dismiss' && !window.confirm(pendingLabel+
      '结束这次尚未启动的任务？已启动的任务只补记结果，不会取消或重跑。')) return
    const fields = { action,revision:state.revision,confirmed:true,version,
      ...(recover ? { roundId:prior?.roundId ?? state.queuedRoundId } : {}),
      ...(action === 'enable' && scope && canAuthorize ? { arkBudget:{ scope,perRound:+perRound,total:+total,
        expiresAt:expiryDate.toISOString(),confirmed:true } } : {}),
      ...(action === 'reconcile' ? { modelRequestId:prior?.modelRequestId ?? budget?.pendingRequestId } : {}),
      ...(action === 'save' ? { config:{ times,timeZone,sources:sources.map(s=>s.trim()).filter(Boolean),inputs } } : {}) }
    writing.current = true
    reading.current?.abort()
    reading.current = null
    setLoading(true)
    setError('')
    say('')
    let key = ''
    let body = prior
    try {
      key = await pendingCommandKey('sm-flow-schedule',[url,fields])
      body = prior || { ...fields,requestId:readPendingCommand(key) || crypto.randomUUID() }
      storePendingCommand(key,body.requestId)
      const result = await request<State>(url, { method:'POST',headers:{ 'Content-Type':'application/json' },body:JSON.stringify(body) })
      if (result.accountId!==accountId || result.flowId!==workflowId || result.activeVersion!==version) {
        setRestricted(true)
        setApproved(false)
        setReadError('账号或启用版本已变化，请重新打开当前流程核对。')
        return
      }
      storePendingCommand(key,null)
      const original = recover && state.rounds.find(r=>r.id===body?.roundId)
      if (original && original.source==='manual' && original.triggerRequestId && original.scheduleRevision!=null) {
        const originalKey = await pendingCommandKey('sm-flow-schedule',[url,{
          action:'manual',revision:original.scheduleRevision,confirmed:true,version:original.version,
        }])
        if (readPendingCommand(originalKey)===original.triggerRequestId) storePendingCommand(originalKey,null)
      }
      setState(result)
      setDraft(result.config)
      setRetry(undefined)
      setApproved(false)
      say(recover ? '已核对任务，请查看运行和交付记录。' : action === 'reconcile' ? '已收到上次操作的结果，未继续运行。实际费用请核对方舟账单。' :
        action === 'save' ? '设置已保存，尚未启用' : action === 'manual' ? '已记录本次手动运行' : '已核对调度状态')
      edit(undefined)
    } catch (e) {
      setError(e instanceof Error ? scheduleIssue(e.message) : '暂时无法核对调度结果')
      if (body && (!(e instanceof ApiError) || e.status >= 500 || e.status === 408)) setRetry(body)
      else {
        if (key) storePendingCommand(key,null)
        setRetry(undefined)
      }
    } finally { writing.current = false; setLoading(false); reload(n=>n+1) }
  }

  if (!state || !draft || restricted) return <p role="status">{readError || '正在读取调度…'} {readError &&
    <button className="sm-btn" onClick={()=>reload(n=>n+1)}>重试</button>}</p>
  const stale = dirty && (editingRevision !== state.revision || !!state.queuedRoundId)
  const active = state.config.enabled
  const queued = state.rounds.find(r=>r.id===state.queuedRoundId)
  const needsReview = state.pending || queued || active && state.error
  const recoveringRetry = !!queued && !!retry && (queued.triggerRequestId===retry.requestId || retry.roundId===queued.id)
  const busy = loading || !!retry && !recoveringRetry
  const valid = version > 0 && !dirty && !readError && !state.bindingChanged && state.revision > 0
  const zone = state.config.timeZone
  const next = state.rules.flatMap(rule=>rule.status==='active' && rule.nextAt && Date.parse(rule.nextAt)>Date.parse(checkedAt)
    ? [rule.nextAt] : []).sort((a,b)=>Date.parse(a)-Date.parse(b))
  const latest = state.rounds.find(r=>r.source==='dsh')
  const recent = state.rounds[0]
  const history = state.rounds.filter(r=>r!==recent && r!==latest)
  return <div className="sf-columns sf-schedule" data-setup={mobileSetup}>
    <nav className="sf-segment sf-clock-switch" aria-label="调度视图">
      <button type="button" className="sf-tab" aria-pressed={!mobileSetup} onClick={()=>showSetup(false)}>运行与交付</button>
      <button type="button" className="sf-tab" aria-pressed={mobileSetup} onClick={()=>showSetup(true)}>调度设置{dirty?' · 未保存':''}</button>
    </nav>
    <section className="sf-side">
      <div className="sf-row">
        <h3 className="sf-spacer">{target(version)}</h3>
        <span className="sf-status" data-state={needsReview ? 'waiting' : active ? 'completed' : 'draft'}>
          {state.pending ? '状态待核对' : active ? '已启用' : state.revision ? '已暂停' : '未设置'}{!state.pending && needsReview && ' · 待核对'}
        </span>
      </div>
      <div className="sf-impact sf-clock">
        <strong>{state.pending ? '下次投递时间待核对' : active ? next.length ? '下次投递 '+stamp(next[0],zone) : '下次投递时间待核对' : '暂无定时投递计划'}</strong>
        <p>{zone} · {state.revision ? '每日 '+state.config.times.join('、') : '请先保存每日时刻'}</p>
        {active && next.length < state.config.times.length && <p>部分时刻的下次投递时间尚未确认，请核对定时设置。</p>}
        {state.bindingChanged && <p role="alert">账号绑定已变化，请{active && '暂停后'}重新保存调度设置。</p>}
        {state.pending && <p role="status">{state.pending==='pause' ? '暂停' : '启用'}结果待核对，请先刷新记录。</p>}
        {state.error && <p role="alert">{scheduleIssue(state.error)}</p>}
        {budget?.pendingRequestId && <p>方舟调用待核对，请到调度设置中的「方舟调用记录」查回。</p>}
        <div className="sf-row">
          <p className="sf-spacer">{checkedAt && '上次读取 '+stamp(checkedAt,zone)} · 可见时每 30 秒更新</p>
          <button className="sm-btn" disabled={loading} onClick={()=>reload(n=>n+1)}>刷新记录</button>
        </div>
        {readError && <p role="alert">暂未更新，以下为上次记录。{readError}</p>}
      </div>
      {queued&&<section className="sf-impact sf-clock" aria-label="核对未结轮次">
        <strong>{queued.runId?'已启动，待补记调度结果':'尚未确认任务是否启动'} · v{queued.version}</strong>
        <p>{stamp(queued.createdAt,queued.timeZone)} · {queued.source==='manual'?'手动运行':'定时投递'}</p><details><summary>核对轮次编号</summary>{queued.id}</details>
        <p>先核对本轮。补记不会重新投递、调用模型或创建稿件。</p>
        <div className="sf-row">
          {queued.runId?<button type="button" className="sm-btn" disabled={busy||dirty||!!readError} onClick={()=>void send('settle')}>补记原运行结果</button>:<>
            <button type="button" className="sm-btn" disabled={!valid||busy||queued.version!==version||!!state.pending||
              (queued.source==='dsh'&&(!active||!!budget?.pending))} onClick={()=>void send('continue')}>继续上次任务</button>
            <button type="button" className="sm-btn" disabled={busy||dirty||!!readError} onClick={()=>void send('dismiss')}>结束未启动轮次</button>
          </>}
        </div>
      </section>}
      {accountId && <EditorialCosts key={String(state.bindingChanged)} url={url.replace('/schedule?', '/schedule/costs?')} onChange={()=>reload(n=>n+1)} onOpenRun={onOpenRun}/>}
      {state.forecast&&<ScheduleCoverage forecast={state.forecast} rounds={state.rounds} zone={zone} onOpenRun={onOpenRun}/>}
      <div className="sf-row"><h3 className="sf-spacer">轮次记录</h3><small>共 {state.rounds.length} 轮</small></div>
      {!latest && <p>暂无定时投递记录。手动运行单独记录。</p>}
      {recent && <RoundCard round={recent} charges={state.charges?.[recent.id]} label="最近一轮" onOpenRun={onOpenRun}/>}
      {latest && latest!==recent && <RoundCard round={latest} charges={state.charges?.[latest.id]} label="最近定时轮" onOpenRun={onOpenRun}/>}
      {!!history.length && <details onToggle={(e)=>{if(e.currentTarget===e.target)setHistoryOpen(e.currentTarget.open)}}>
        <summary>更早的轮次 · {history.length}</summary>
        {historyOpen&&history.slice(0,historyLimit).map(r=><RoundCard key={r.id} round={r} charges={state.charges?.[r.id]}
          onOpenRun={onOpenRun}/>)}
        {history.length>historyLimit&&<button type="button" className="sm-btn" onClick={()=>setHistoryLimit(n=>n+8)}>再看较早轮次 · 还有 {history.length-historyLimit} 轮</button>}
      </details>}
    </section>
    <section className="sf-side sf-schedule-editor">
      <div className="sf-row"><h3 className="sf-spacer">调度设置</h3><small>{dirty?'未保存':active?'已启用 · 暂停后可编辑':'每日计划'}</small></div>
      <strong>{target(version)}</strong>
      {!version && <p>请先启用一个工作流版本</p>}
      {state.receiverReady ? <p>本机已可接收定时信号。投递后请在轮次记录核对执行和入库结果。</p> :
        <p>本机暂不能接收定时信号。可先保存设置，启动定时服务后再启用。</p>}
      {state.revision > 0 && draft.receiver!=='marketing-flow-clock' &&
        <p role="alert">旧规则使用模型会话。请先暂停，再重新保存设置。</p>}
      {error && <p role="alert">{error}</p>}
      {notice && <p role="status">{notice}</p>}
      {retry && !recoveringRetry && <button className="sm-btn" disabled={loading} onClick={()=>void send(retry.action,retry)}>
        {retry.action==='manual'?'核对并继续上次运行':'查看本次操作结果'}</button>}
      <fieldset disabled={busy || active || !!state.pending || !!queued}>
        <label>时区<input value={draft.timeZone} onChange={e=>update({ timeZone:e.target.value })}/></label>
        {draft.times.map((t,i)=><div className="sf-row" key={i}>
          <label className="sf-spacer">时刻 {i+1}
            <input type="time" value={t} onChange={e=>update({ times:draft.times.map((x,j)=>j===i ? e.target.value : x) })}/>
          </label>
          {draft.times.length>1 && <button className="sm-btn" onClick={()=>update({ times:draft.times.filter((_,j)=>i!==j) })}>移除</button>}
        </div>)}
        {draft.times.length<8 && <button className="sm-btn" onClick={()=>update({ times:[...draft.times,'12:00'] })}>添加时刻</button>}
        <label>跟踪来源（每行一个名称）<textarea rows={2} value={draft.sources.join('\n')} placeholder="填写已授权的订阅名"
          onChange={e=>update({ sources:e.target.value.split('\n') })}/></label>
        <details><summary>每轮输入</summary>
          <p>每次定时和手动运行都会使用以下内容。要跟踪多条来源，请在来源中填写编号。</p>
          <InputFields editorial data={draft.inputs} setData={inputs=>update({ inputs })}/>
        </details>
        {!!inputIssue(draft.inputs) && <p role="alert">请展开每轮输入，核对提示后再保存。</p>}
        <button className="sm-btn sm-btn--primary" disabled={!version || !!readError || stale || !!inputIssue(draft.inputs)}
          onClick={()=>void send('save')}>保存调度设置</button>
      </fieldset>
      {budget && <div className="sf-impact">
        <h3>方舟调用记录 · v{budget.scope.version}</h3>
        <p>{budget.active ? '本次授权' : '已撤销'} · 每轮最多 {budget.perRound} 次 · 累计预留 {budget.used} / {budget.total} 次</p>
        <p>截止 {stamp(budget.expiresAt,state.config.timeZone)} · {state.config.timeZone}</p>
        <p>已收到响应 {budget.used-budget.pending} 次 · 结果待查 {budget.pending} 次</p>
        {budget.billingUnavailable?<p>账单暂不可读</p>:<p>账单未结 {budget.unbilled ?? budget.used} 笔 · {budget.billedAmounts?.length?<>已登记实收 {budget.billedAmounts.map(fee=><span key={fee.currency}> <Fee fee={fee}/></span>)}</>:'暂无实收记录'}</p>}
        {budget.pendingRequestId && <>
          <p>只核对上次操作是否收到回应，不会重发或写稿。</p>
          <button className="sm-btn" disabled={busy || dirty} onClick={()=>void send('reconcile')}>核对上次操作</button>
        </>}
      </div>}
      {scope?.nested && <p role="alert">子流程的方舟调用需单独授权，请从采编流程直接设置调度。</p>}
      {scope && !scope.nested && !active && <fieldset className="sf-impact sf-schedule-permission" disabled={busy || dirty}>
        <legend>单独授权方舟定时采编</legend>
        <p>{target(scope.version)}</p>
        <details><summary>核对授权范围与模型</summary>
          <p>{scope.model} · 仅适用于当前账号和流程版本，改绑后需重新授权。</p>
        </details>
        <p>仅本次授权有效。版本、模型授权或账号变化，授权到期、额度耗尽、调用结果待查时停止新调用。暂停定时会撤销本次授权。</p>
        <div className="sf-row">
          <label>每轮调用上限<input type="number" min="1" max={state.maxPerRound} value={perRound}
            placeholder={'最多 '+state.maxPerRound+' 次'} onChange={(e)=>{setPerRound(e.target.value);setApproved(false)}}/></label>
          <label>累计调用上限<input type="number" min="1" value={total} placeholder="次数"
            onChange={(e)=>{setTotal(e.target.value);setApproved(false)}}/></label>
        </div>
        <label>截止时间（{Intl.DateTimeFormat().resolvedOptions().timeZone}）
          <input type="datetime-local" value={expiry} onChange={(e)=>{setExpiry(e.target.value);setApproved(false)}}/></label>
        <label className="sf-check"><input type="checkbox" checked={approved} onChange={(e)=>{setNow(Date.now());setApproved(e.target.checked)}}/>
          我同意按以上次数向方舟发送本流程所需来源、规则和稿件。此次按调用次数控制，费用以实际账单为准。</label>
        {approved && !canAuthorize && <p role="alert">请填写有效截止时间和正整数次数，累计上限须至少覆盖一轮。</p>}
      </fieldset>}
      <div className="sf-row sf-schedule-actions">
        {(active || state.pending) && <button className="sm-btn" disabled={loading} onClick={()=>void send('pause')}>暂停定时</button>}
        {!active && state.pending!=='pause' && <button className="sm-btn sm-btn--primary" disabled={!valid || busy || !!queued || !canAuthorize || !state.receiverReady || draft.receiver!=='marketing-flow-clock'}
          onClick={()=>void send('enable')}>启用定时</button>}
        {scope ? <p>手动使用方舟请到「运行」单独确认。</p> :
          <button className="sm-btn" disabled={!valid || busy || !!state.pending || !!queued} onClick={()=>void send('manual')}>手动运行</button>}
      </div>
      {stale ? <p role="alert">{queued?'上次运行待核实。':'另一窗口已修改调度。'}当前输入已保留。
        <button className="sm-btn" onClick={()=>{ if(window.confirm('放弃本页未保存的调度设置，读取最新设置？')) {
          setDraft(state.config); edit(undefined); setError('')
        } }}>读取最新设置</button>
      </p> : dirty && <p>保存后可按新设置运行</p>}
    </section>
  </div>
}


function ScheduleCoverage({ forecast,rounds,zone,onOpenRun }:{ forecast:Forecast;rounds:Round[];zone:string;onOpenRun:Props['onOpenRun'] }) {
  const byId=new Map(rounds.map(r=>[r.id,r]))
  const missing=forecast.slots.filter(s=>!s.roundId).length
  return <section className="sf-clock sf-schedule-coverage" aria-label="来源覆盖与时段">
    <h3>下轮查新范围</h3>
    {forecast.nextSlot&&<p>按设置预计至 {stamp(forecast.nextSlot,zone)} · {zone}，实际截止以运行记录为准。</p>}
    {forecast.windows.length?<details>
      <summary>{forecast.windows.length} 个来源 · {forecast.windows.filter(w=>!w.confirmed).length} 个尚无确认位置</summary>
      {forecast.windows.map(w=><p key={w.source}>{w.source} · 从{w.confirmed?'上次确认':'设置起点'} {stamp(w.start,zone)} 起</p>)}
      <p>未确认的来源保留原起点。合并漏跑时段只查新一轮，手动运行不改变定时查新的起点。</p>
    </details>:<p>当前未登记可逐项核对的来源。</p>}
    <details>
      <summary>本次启用后近 7 天 · 已到 {forecast.slots.length} 个时段 · {missing} 个尚无运行记录</summary>
      <p>从 {stamp(forecast.since,zone)} 核对。缺少记录的时段可能仍在等待投递，请稍后刷新确认。</p>
      {forecast.slots.map((slot)=>{
        const row=slot.roundId?byId.get(slot.roundId):undefined
        return <div key={slot.scheduledAt} className="sf-row">
          <span>{stamp(slot.scheduledAt,zone)} · {row?row.deliveries.length>1?'合并 '+row.deliveries.length+' 次':'已收件':'待核对'}</span>
          {row?.runId?<button type="button" className="sm-btn" onClick={()=>onOpenRun(row.runId)}>查看运行 · v{row.version}</button>:row&&<span>{caption(row.status)}</span>}
        </div>
      })}
    </details>
  </section>
}

function RoundCard({ round:r,label,onOpenRun,charges }:{ round:Round; label?:string; onOpenRun:Props['onOpenRun']; charges?:Charge[] }) {
  const delivered = r.deliveries.map(d=>d.deliveredAt).sort((a,b)=>Date.parse(b)-Date.parse(a))[0]
  const ids = [...r.newIds,...r.reusedIds]
  const receipts = r.outcomes?.flatMap(o=>o.receipts) ?? []
  return <article className="sf-item">
    <div className="sf-row">
      <h3 className="sf-spacer">{label && label+' · '}{r.source==='manual'?'手动运行':'定时触发'} · v{r.version}</h3>
      <span className="sf-status" data-state={r.status}>{r.status==='queued'?'等待启动':'运行'+caption(r.status)}</span>
    </div>
    <p>{r.source==='manual' ? '手动运行 '+stamp(r.createdAt,r.timeZone) :
      delivered ? '已收件 '+stamp(delivered,r.timeZone)+(r.deliveries.length>1?' · 合并 '+r.deliveries.length+' 次投递':'') : '投递结果待核实'} · {r.timeZone}</p>
    {r.error && <p role="alert">{scheduleIssue(r.error)}</p>}
    {r.status==='waiting' && <p>请打开原运行，核对等待人工确认的步骤。</p>}
    {!!r.gaps.length && <p>尚未确认覆盖的来源 · {r.gaps.join('、')}</p>}
    {r.outcomes?.map((o,i)=><div className="sf-round-result" key={i}>
      <strong>采编交付{(r.outcomes?.length ?? 0)>1?' '+(i+1):''} · {o.qualified==null?'合格数待核对':'合格 '+o.qualified+' 篇'}</strong>
      {!o.receipts.length && <p>本次交付零稿 · {o.zeroReason || '原因待核对，请查看原运行'}</p>}
      {!!o.gaps.length && <p>采编缺口 · {o.gaps.join('、')}</p>}
    </div>)}
    {ids.length ? <strong>稿件入库 · 新增 {r.newIds.length} 篇 · 复用 {r.reusedIds.length} 篇</strong> :
      !r.outcomes?.length && <p>尚未确认稿件是否入库。</p>}
    {r.runId && <button className="sm-btn" onClick={()=>onOpenRun(r.runId)}>查看运行</button>}
    {ids.map((id,i)=>{
      const item = receipts.find(v=>v.manuscriptId===id)
      const status = item?.status && Object.hasOwn(states,item.status) ? states[item.status as keyof typeof states] : ''
      return <div className="sf-round-link" key={id}>
        <a href={'#/manuscripts/'+encodeURIComponent(id)+(item?.variantId ? '/'+encodeURIComponent(item.variantId) : '')}>
          {r.newIds.includes(id)?'新增':'复用'}稿件 {i+1}{item?.revision!=null && ' · v'+item.revision}
        </a>
        {item && <p>入库时 · {status || '审核状态待核对'} · 入库时提醒{item.notification || '待核对'}</p>}
        {!!item?.notificationHistory?.length && <details>
          <summary>提醒批次与投递顺序</summary>
          <NoticeHistory events={item.notificationHistory}/>
        </details>}
        {item?.currentNotification && <p>当前提醒 · {item.currentNotification}{item.currentNotification === '待核对' && '，请核对原批次，勿重发'}</p>}
      </div>
    })}
    {!!charges?.length&&<details><summary>本轮模型请求 {charges.length} 次 · 待核 {charges.filter(c=>!c.receivedAt).length} 次</summary>
      {charges.map((c,index)=><div key={c.requestId}><p>第 {index+1} 次 · {c.admittedAt&&'预留 '+stamp(c.admittedAt,r.timeZone)} · {c.receivedAt?'收到响应 '+stamp(c.receivedAt,r.timeZone):'结果待查，请在方舟调用记录查回'} · {c.billingUnavailable?'账单暂不可读':c.actualFee?<>实收 <Fee fee={c.actualFee}/></>:'账单未结'}</p><details><summary>调用编号</summary><code>{c.requestId}</code></details></div>)}
      <p>在「采编用量与账单」按调用编号查回用量、登记或更正实收。</p>
    </details>}
    <details><summary>覆盖时间与投递记录</summary>
      <p>查新区间 {stamp(r.from,r.timeZone)} 至 {stamp(r.through,r.timeZone)}</p>
      <p>{r.scheduleRevision!=null&&'调度修订 '+r.scheduleRevision+' · '}认领 {stamp(r.createdAt,r.timeZone)}</p>
      {r.startedAt&&<p>运行创建 {stamp(r.startedAt,r.timeZone)}</p>}
      {r.updatedAt&&<p>调度状态核对 {stamp(r.updatedAt,r.timeZone)}</p>}
      {!!r.previousRounds?.length&&<p>开始时另有 {r.previousRounds.length} 次运行待核对</p>}
      {Object.entries(r.sourceWindows).map(([k,w])=><p key={k}>{k} · {stamp(w.from,r.timeZone)} 至 {stamp(w.through,r.timeZone)} · {r.gaps.includes(k)?'未确认':'已确认覆盖'}</p>)}
      {r.deliveries.map(d=><p
        key={d.scheduleId+d.scheduledAt}>原定 {stamp(d.scheduledAt,r.timeZone)} · 收件 {stamp(d.deliveredAt,
          r.timeZone)}</p>)}
      {r.recovery&&<p>{({ settle:'补记原结果',continue:'继续上次任务',dismiss:'结束未启动轮次' })[r.recovery.action]} · {stamp(r.recovery.at,r.timeZone)}</p>}
      <details><summary>运行与通知编号</summary>
        <p>运行 {r.id}</p>
        {r.previousRounds?.map(id=><p key={id}>待核对 {id}</p>)}
        {r.deliveries.map(d=><p key={d.scheduleId+d.scheduledAt}>任务 {d.scheduleId} · 消息 {d.messageId}</p>)}
        {r.recovery&&<p>恢复记录 {r.recovery.requestId}</p>}
      </details>
    </details>
  </article>
}
