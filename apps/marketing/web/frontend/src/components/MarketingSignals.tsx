import { YuanInput } from './YuanInput'
import { formatFen, parseYuan, yuanText, savedYuan } from '../lib/money'
import { requestLead } from '../lib/leadReturn'
import { chatScope } from '../lib/store'
import { ApiError } from '../lib/api'
import { workStates } from './MatrixOperations'
import { BriefDeadline } from './IdeaTimeZone'
import { resolveWall } from './zonedDeadline'
import ContentStrategy from './ContentStrategy'
import type { CampaignReturn } from './campaignReturn'
import CampaignReview from './CampaignReview'
import { useCallback, useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { taskDestination } from '../lib/pageNavigation'
import { onAccountBindingChange, onAccountSelectionChange, request, sendSignal } from '../lib/api'
import type { Idea } from '../lib/api'
import { accountCaption, type PlanningAccount } from './planningAccount'
import { IconChevron, IconPlus, IconSearch } from './icons'
import { localStamp } from './signalView'
import { discoveryFilter, openSavedIdea } from './discovery'
import './SignalWorkspace.css'
import './SignalEvents.css'
import CampaignCreatives from './CampaignCreatives'
import CandidateMatches from './CandidateMatches'

const api = '/api/marketing-signals'
const fieldNames: Record<string,string> = { goal:'经营目标', audience:'目标受众', facts:'已确认事实与出处', deliverables:'必交成果',
  budget_cents:'预算', deadline:'截止时间', success:'成功判据' }
type Campaign = {
  strategy?: { version: number; package: number; candidate: number; goal: string }
  idea:string
  editable:boolean
  audience:string
  facts:string
  deliverables:string
  changes:{
    writer?:string
    version:number
    changed:string|null
    reason:string
    account:string|null
    generation:number
    delta:Record<string,[string|number,string|number]>
  }[]
  affected:{
    work:string
    signal:string
    title:string
    version:number
  }[]
  id: string
  title: string
  goal: string
  budget_cents: number
  deadline: string
  success: string
  brief_version: number
}
type Work = {
  state?: string | null
  followups?:{
    signal:string
    revision:number
    href:string
  }[]
  id: string
  campaign: string
  title: string
  signal: string | null
  account: string | null
}
type Revision = {
  simulation?:boolean
  sourceWork?:string
  publicationId?:string
  commentTime?:string
  withdrawn?:boolean
  referenceType?:string
  fetched?:string
  revision: number
  previous: number | null
  evidence: string
  sourceDescription: string
  purpose: string
  gap: string
  counterexample: string
  observed: string | null
  received: string
}
type Signal = {
  id: string
  source: string
  key: string
  campaign: string | null
  work: string | null
  clarification: string | null
  revisions: Revision[]
}
type Opportunity = {
  id: string
  signal: string
  state: string
  members:string[]
  requiresRematch?:boolean
  allocation?:{
    window:string
    minutes:number
    platform_cap:number
    frequency:number
    counts:Record<string,number>
    shortages:Record<string,number>
  }
  history: {
    id: number
    state: string
    reason: string
    changed:string
    account?:string
    angle?:string
    expected_value?:string
    generation?:number
    brief_version?:number
    signal_version?:number
    target?:string
  }[]
}
type Ledger = { campaigns: Campaign[]; works: Work[]; signals: Signal[]; opportunities: Opportunity[] }
type Sources = {
  batches: { id: string; batch: string }[]
  radar: {
    id: string
    title: string
    observer: string
  }[]
  radar_status: { name: string; status: string }[]
}
const states = { accepted:'接受', skipped:'跳过', merged:'合并', research: '保存研究', 'awaiting-material': '待补材料', deferred: '延后', closed: '结束' }
const sourceNames: Record<string, string> = {
  trend: '热点', rss: '订阅更新', radar: '潜客雷达', import: '手动登记', batch: '素材批次', reply: '用户回复', feedback: '作品反馈',
}

function entryName(row: Signal) {
  return row.revisions.at(-1)?.evidence || sourceNames[row.source] || '待核对线索'
}

function evidenceSource(row: Revision) {
  if (!row.publicationId) return row.sourceDescription
  const labels: Record<string,string> = { simulation:'演练', import:'导入', manual:'手动记录' }
  const [source, ...items] = row.sourceDescription.split(' · ')
  if (!labels[source]) return row.sourceDescription
  return [source !== 'simulation' && labels[source], ...items].filter(Boolean).join(' · ')
}


function zonedStamp(instant: string) {
  const date = new Date(instant)
  if (!Number.isFinite(date.valueOf())) return '时间待核对'
  return date.toLocaleString('zh-CN', {
    year:'numeric', month:'long', day:'numeric', hour:'2-digit', minute:'2-digit',
    second:date.getSeconds() ? '2-digit' : undefined, hour12:false, timeZoneName:'short',
  })
}

function submittedDeadline(values: Record<string, string>) {
  if (!values.deadlineInstant) throw new Error('请核对截止时间和时区')
  return values.deadlineInstant
}

function BriefExtras({ fields }: { fields: { audience?:string; facts?:string; deliverables?:string } }) {
  return <>
    <label>目标受众<input className="sm-field" name="audience" defaultValue={fields.audience} /></label>
    <label>已确认事实与出处<textarea className="sm-field" name="facts" defaultValue={fields.facts} /></label>
    <label>必交成果<textarea className="sm-field" name="deliverables" defaultValue={fields.deliverables} /></label>
  </>
}

function values(e: FormEvent<HTMLFormElement>) {
  e.preventDefault()
  return Object.fromEntries(new FormData(e.currentTarget)) as Record<string, string>
}

const briefKeys = ['goal','audience','facts','deliverables','budget_cents','deadline','success'] as const
type BriefKey = typeof briefKeys[number]
type Draft = Pick<Campaign, BriefKey> & { reason: string; writer:string }

function briefValue(key:string, value:string|number) {
  if (key === 'budget_cents') return formatFen(typeof value === 'number' ? value : null)
  if (key === 'deadline') return zonedStamp(String(value))
  return value === '' ? '未填写' : value
}

function ReviseBrief({ campaign, context, works, busy, act }: {
  campaign: Campaign
  context: { accountId:string; bindingGeneration:number }
  works: Work[]
  busy: boolean
  act: (save: () => Promise<{ message:string }>) => Promise<void>
}) {
  const [conflict, setConflict] = useState<{ base:Campaign; draft:Draft; latest:Campaign }>()
  const [impact, setImpact] = useState<BriefKey[]>([])
  const pending = works.filter(w => w.campaign === campaign.id && w.signal && w.state !== 'adopted')
  function readDraft(v:Record<string,string>): Draft {
    return { goal:v.goal, audience:v.audience, facts:v.facts, deliverables:v.deliverables,
      success:v.success, writer:v.writer.trim(), reason:v.reason,
        budget_cents:parseYuan(v.budget_cents, 1e12)!, deadline:submittedDeadline(v) }
  }
  function save(base:Campaign, draft:Draft) {
    return act(async () => {
      try {
        await sendSignal('/campaigns/'+base.id+'/revisions',{ ...draft,...context,idea:base.idea,
          expected_revision:base.brief_version })
      } catch (error) {
        if (!(error instanceof ApiError) || error.status !== 409) throw error
        const latest = (await request<Ledger>(api)).campaigns.find(c=>c.id===base.id && c.editable)
        if (!latest || latest.brief_version === base.brief_version) throw error
        setConflict({ base, draft, latest })
        throw new Error('简报版本冲突，请逐项核对后再保存。')
      }
      return { message:'简报已修订。原任务和已完成成果已保留。' }
    })
  }
  const changes = conflict ? briefKeys.filter(k => conflict.latest[k] !== conflict.draft[k]) : []
  return <details className="signal-history"><summary>修订简报</summary>
    <form hidden={!!conflict} onChange={(e)=>{
      const v = Object.fromEntries(new FormData(e.currentTarget)) as Record<string,string>
      if (e.target.getAttribute('name') === 'deadline') v.deadlineInstant = resolveWall(v.deadline,v.deadlineZone)
      if (!v.deadlineInstant) return
      const draft = readDraft(v)
      setImpact(briefKeys.filter(k=>draft[k]!==campaign[k]))
    }} onSubmit={(e)=>{
      const v = values(e)
      if (!v.deadlineInstant) { void act(async()=>{throw Error('请核对截止时间和时区')}); return }
      void save(campaign, readDraft(v))
    }}><fieldset className="signal-fields" disabled={busy || !!conflict}><legend>修订第 {campaign.brief_version} 版</legend>
        <label>经营目标<input className="sm-field" required name="goal" defaultValue={campaign.goal}/></label>
        <BriefExtras fields={campaign}/>
        <label>预算（元）<YuanInput className="sm-field" maxFen={1e12} required
          name="budget_cents" defaultValue={yuanText(campaign.budget_cents)}/></label>
        <BriefDeadline original={campaign.deadline}/>
        <label>成功判据<input className="sm-field" required name="success" defaultValue={campaign.success}/></label>
        <label>简报填写人（选填）<input className="sm-field" name="writer" maxLength={120}/></label>
        <label>修订原因<input className="sm-field" required name="reason"/></label>
        <button className="sm-btn sm-btn--primary">保存新版本</button>
      </fieldset></form>
    {conflict && <form key={conflict.latest.brief_version} onSubmit={(e)=>{
      const v = values(e)
      const selected = Object.fromEntries(briefKeys.map(k=>[k,v[k]==='mine' ? conflict.draft[k] : conflict.latest[k]]))
      if (!changes.some(k=>v[k]==='mine')) { void act(async()=>({ message:'已保留当前版本，未写入新简报。' })); return }
      void save(conflict.latest, { ...conflict.draft,...selected,reason:v.reason })
    }}><fieldset className="signal-fields" disabled={busy}>
        <legend>版本冲突 · 原稿 v{conflict.base.brief_version} → 当前 v{conflict.latest.brief_version}</legend>
        <p className="signal-wide">相同内容已保留。逐项选择后按当前版本保存，全部保留当前值可直接返回。</p>
        {changes.map(k=><section key={k} className="signal-wide" style={{ overflowWrap:'anywhere' }}>
          <strong>{fieldNames[k]}</strong>
          <p>原稿 · {briefValue(k,conflict.base[k])}</p>
          <p>当前 · {briefValue(k,conflict.latest[k])}</p>
          <p>本次 · {briefValue(k,conflict.draft[k])}</p>
          <label>{fieldNames[k]}的取舍<select name={k} required defaultValue={conflict.base[k]===conflict.draft[k]?'current':
            conflict.base[k]===conflict.latest[k]?'mine':''}>
            <option value="" disabled>两边均有修改，请选择</option>
            <option value="current">保留当前值</option><option value="mine">采用本次输入</option>
          </select></label>
        </section>)}
        <label>修订原因<input required name="reason" defaultValue={conflict.draft.reason}/></label>
        <button className="sm-btn sm-btn--primary">确认逐项选择</button>
        <button className="sm-btn" type="button" onClick={()=>setConflict(undefined)}>返回编辑</button>
      </fieldset></form>}
    {(impact.length>0 || conflict) && <section aria-label="修订影响预览">
      <strong>修订影响预览 · {pending.length} 项待确认任务</strong>
      <p>{(conflict ? changes : impact).map(k=>fieldNames[k]).join('、')} · 新版保存后可按账号复评。原有分配、反馈与已采用成果保留。</p>
      {pending.map(w=><p key={w.id}>{w.title} · {workStates[w.state || ''] || '待核对'}</p>)}
    </section>}
  </details>
}

type View = 'campaign' | 'signal' | 'brief' | 'ingest'
export type SignalDraft = { view: 'brief' | 'ingest'; source: string; fields: Record<string, string> }
const empty: Ledger = { campaigns: [], works: [], signals: [], opportunities: [] }
const emptySources: Sources = { batches: [], radar: [], radar_status: [] }
const radarStates: Record<string, string> = {
  pending: '待检查', ready: '已检查', blocked: '暂不可读', partial: '部分可读', failure: '检查失败',
}

function Assignment({ ledger, required, initial, work, account, cause }: {
  ledger: Ledger
  required?: boolean
  initial?: string
  work?: string
  account?:string
  cause?:string
}) {
  const [campaign, setCampaign] = useState(initial || '')
  const [chosenWork,setChosenWork]=useState(work||'')
  const works = ledger.works.filter(row => (!campaign || row.campaign === campaign)&&(!row.account||row.account===account))
  const causes=ledger.signals.filter(s=>campaign&&s.campaign===campaign&&(!s.work||s.work===chosenWork)&&
    s.source!=='batch'&&!s.key.startsWith('feedback-question:')&&!s.revisions.at(-1)?.withdrawn&&s.revisions.length)
  const selected=works.find(w=>w.id===chosenWork)
  return <>
    <label>{required ? '所属活动' : '目标活动'}<select className="sm-field" name="campaign" required={required} value={campaign}
      onChange={(event) => {setCampaign(event.target.value);setChosenWork('')}}>
      <option value="">{required ? '请选择' : '稍后确认或按作品关联'}</option>
      {ledger.campaigns.map(c => <option key={c.id} value={c.id}>{c.title} · {c.goal} · v{c.brief_version}</option>)}
    </select></label>
    <label>{required ? '所属作品' : '原作品'}<select className="sm-field" name="work"
      key={campaign} value={chosenWork} onChange={e=>setChosenWork(e.target.value)}>
      <option value="">{required ? '仅活动' : '未指定'}</option>
      {chosenWork&&!selected&&<option value={chosenWork} disabled>原作品不可用，请重新选择</option>}
      {works.map(w => <option key={w.id} value={w.id}>{w.title}{w.signal?' · 账号作品':' · 活动起点'}</option>)}
    </select></label>
    {selected?.signal&&<p>补充内容会关联到原作品，不额外占用制作名额。</p>}
    {!required&&!!causes.length&&<label>关联哪条线索（选填）
      <select className="sm-field" key={campaign+chosenWork} name="causation" defaultValue={cause||''}>
        <option value="">独立观察</option>
        {causes.map(s=><option key={s.id} value={s.id+':'+s.revisions.at(-1)!.revision}>
          {sourceNames[s.source]} · {s.revisions.at(-1)?.evidence.slice(0,64)} · v{s.revisions.at(-1)?.revision}</option>)}
      </select>
    </label>}
  </>
}

const checkStates = { current:'与当前来源一致', changed:'来源已更正，请更新线索后复评', stale:'原记录已过期，请回到来源更新',
  missing:'当前未找到可用原件，请核对来源和范围' }
type Check = { state:keyof typeof checkStates; checked:string; fetched?:string; url?:string; idea?:string; href?:string }
function ReferenceCheck({ signal,account,refresh }:{ signal:Signal; account?:PlanningAccount; refresh:()=>Promise<void> }) {
  const [result,setResult]=useState<Check>()
  const [error,setError]=useState('')
  const [busy,setBusy]=useState(true)
  const [attempt,requestCheck]=useState(0)
  const path='/'+signal.id
  useEffect(()=>{
    const controller=new AbortController()
    const { signal }=controller
    request<Check>(api+path+'/source',{ signal }).then((next)=>{
      if(!signal.aborted)setResult(next)
    }).catch((e)=>{
      if(!signal.aborted){setResult(undefined);setError(e instanceof Error?e.message:String(e))}
    }).finally(()=>{if(!signal.aborted)setBusy(false)})
    return ()=>controller.abort()
  },[path,attempt])
  async function update(){
    setBusy(true);setError('')
    try {
      await sendSignal(path+'/refresh',{ accountId:account?.accountId||'',bindingGeneration:account?.bindingGeneration??0 })
      await refresh()
    } catch(e) {setError(e instanceof Error?e.message:String(e))}
    finally {setBusy(false)}
  }
  const scope = chatScope(account?.accountId ?? '', account?.bindingGeneration)
  const kind=signal.revisions.at(-1)?.referenceType
  const original=result?.href || ({ rss:'#/trends',trend:'#/trends',batch:'#/outputs',radar:'#/leadRadar',idea:'#/ideas' } as Record<string,string>)[kind || '']
  return <section>
    {result && <p>{checkStates[result.state]} · 核对 {localStamp(result.checked)}
      {result.fetched && ' · 采集 '+localStamp(result.fetched)}</p>}
    {error && <p role="alert">{error}</p>}
    <div className="sm-actions">
      <button className="sm-btn" disabled={busy} onClick={()=>{
        setBusy(true);setError('');requestCheck(n=>n+1)
      }}>核对来源</button>
      {result?.state==='changed' && <button className="sm-btn" disabled={busy} onClick={()=>void update()}>保存更正版本</button>}
      {result?.idea ? <button className="sm-btn" onClick={()=>openSavedIdea(result.idea!)}>打开原选题</button> :
        <a href={original} aria-disabled={kind === 'radar' && busy} onClick={(event) => {
          if (kind === 'radar' && busy) { event.preventDefault(); return }
          if (kind === 'radar' && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey) {
            requestLead(scope ?? '', signal.id, result?.state === 'current' && !busy && !error)
          }
        }}>回到来源</a>}
      {result?.url && /^https?:\/\//i.test(result.url) && <a href={result.url} target="_blank" rel="noreferrer">打开原文</a>}
    </div>
  </section>
}

type SourceEvent={
  id:string
  revision:number
  eventTime:string|null
  received:string
  scope:string
  producer:string
  identityMethod:string
  work?:string
  campaign?:string
  causationId?:string
  simulation:boolean
  digest:string
  batch?:string
  attribution?:{ ordinal:number;recorded:string }
  owner?:{ generation:number }
  arrivals:{ seq?:number;kind:string;received:string }[]
  coalesced:{ delivery:string;revision:number }[]
}
const arrivals:Record<string,string>={ received:'首次接收',historical:'历史记录',late:'迟到，未替换当前版',duplicate:'重复接收，沿用原记录',conflict:'内容冲突，未采用' }
const access:Record<string,string>={ account:'账号专用',campaign:'活动范围',asset:'按素材授权',workspace:'工作区共享' }

function signalState(s:Signal,opportunity?:Opportunity){
  if(s.revisions.at(-1)?.withdrawn)return '原记录已撤回'
  const status:Record<string,string> = {
    accepted:'已采纳', skipped:'已跳过', merged:'已合并', research:'研究中', 'awaiting-material':'待补材料',
    deferred:'已延后', closed:'已结束',
  }
  return status[opportunity?.state || ''] || (s.work?'已关联原作品':s.campaign?'已关联活动':'待确认归属')
}

function Evidence({ signal, opportunity,ledger,refresh }: {
  signal: Signal
  opportunity?: Opportunity
  ledger:Ledger
  refresh:()=>Promise<void>
}) {
  const [result,setResult]=useState<{ key:string; events:SourceEvent[]; error?:string }>()
  const [version,setVersion]=useState<number>()
  const [attempt,setAttempt]=useState(0)
  const latest=signal.revisions.at(-1)
  const key=JSON.stringify([signal.id,latest?.revision,attempt])
  const reading=result?.key!==key
  const events=reading?[]:result.events
  const error=reading?'':result.error
  useEffect(()=>{
    const controller=new AbortController()
    request<{ events:SourceEvent[] }>(api+'/'+signal.id+'/events',{ signal:controller.signal }).then((reply)=>{
      if(controller.signal.aborted)return
      setResult({ key,events:reply.events })
      if(reply.events[0]?.revision!==latest?.revision)void refresh()
    }).catch((e)=>{
      if(!controller.signal.aborted)setResult({ key,events:[],error:e instanceof Error?e.message:'暂时无法读取来源记录' })
    })
    return ()=>controller.abort()
  },[key,signal.id,latest?.revision,refresh])
  const row=signal.revisions.find(r=>r.revision===version)||latest
  const event=events.find(e=>e.revision===row?.revision)
  const previous=ledger.signals.find(s=>event?.causationId?.startsWith(s.id+':'))
  const work=ledger.works.find(w=>w.id===(event?.work||signal.work||row?.sourceWork))
  const campaign=ledger.campaigns.find(c=>c.id===signal.campaign)
  const history=opportunity?.history||[]
  return <section className="signal-history signal-events">
    <div className="signal-tools">
      <h4>来源与修改记录 · {signal.revisions.length}</h4>
      <button type="button" className="sm-btn" disabled={reading} onClick={()=>{setAttempt(x=>x+1);void refresh()}}>{reading?'正在核对…':'刷新接收记录'}</button>
    </div>
    {error&&<p role="alert">{error}</p>}
    <nav className="event-destinations" aria-label="原目标">
      {campaign&&<a href={'#/ideas/campaign/'+campaign.id}>原活动 · {campaign.title}</a>}
      {work?.signal&&<a href={'#/ideas/signal/'+work.signal+'/'+work.id}>查看原作品 · {work.title}</a>}
      {previous&&previous.id!==signal.id&&
        <a href={'#/ideas/signal/'+previous.id}>相关线索 · {previous.revisions.at(-1)?.evidence.slice(0,50)}</a>}
    </nav>
    {event?.attribution&&<p>修订 {event.attribution.ordinal} 时确认归属 · {localStamp(event.attribution.recorded)}</p>}
    {row&&<>
      {signal.revisions.length>1&&<label>查看来源版本<select className="sm-field" value={row.revision} onChange={e=>setVersion(Number(e.target.value))}>
        {signal.revisions.slice().reverse().map(r=><option key={r.revision} value={r.revision}>修订 {r.revision}{r===latest?' · 当前':''}
          {events.find(x=>x.revision===r.revision)?.arrivals[0]?.kind==='late'?' · 迟到':''} · {localStamp(r.received)}</option>)}
      </select></label>}
      <p>{(row.simulation||event?.simulation)&&'演练 · '}{sourceNames[signal.source]} · 修订 {row.revision}
        {event&&' · '+access[event.scope]}</p>
      {(row !== latest || row.evidence.length > 112) && <strong>{row.evidence}</strong>}
      <p>{evidenceSource(row)} · {row.purpose==='local-production'?'本地制作':'研究阅读'}</p>
      <p>{row.fetched&&'采集 '+localStamp(row.fetched)+' · '}发生 {localStamp(event?.eventTime||row.observed)} · 接收 {localStamp(row.received)}</p>
      {row.gap&&<p>缺口 · {row.gap}</p>}{row.counterexample&&<p>反例 · {row.counterexample}</p>}
      {previous?.id===signal.id&&event?.causationId&&<p>接续原线索修订 {event.causationId.split(':').at(-1)}</p>}
      {!!event?.coalesced.length&&<p>相同目标与证据已归并 {event.coalesced.length} 个来源事件，沿用本次处理。</p>}
      {event&&<ol className="arrival-list">{event.arrivals.slice().reverse().map((a,i)=><li key={a.seq??'legacy'+i}>
        <span>{arrivals[a.kind]||a.kind}</span><time dateTime={a.received}>{localStamp(a.received)}</time>
      </li>)}</ol>}
    </>}
    <details><summary>查看来源记录</summary>
      {event?.identityMethod==='evidence-time-scope/v1'&&<p>未提供编号，按来源、内容、时间和目标范围去重。</p>}
      {event?.owner && <p>授权版本 · {event.owner.generation}</p>}
      {history.map(h => h.account && <p key={h.id}>处理记录 {h.id} · {h.account} · 授权版本 {h.generation}</p>)}
      <p>{sourceNames[signal.source]} · {signal.key}</p>
      <p>线索 {signal.id}{signal.work && ' · 原工作 ' + signal.work}{opportunity && ' · 机会 ' + opportunity.id}</p>
      {event&&<p>事件 {event.id} · 摘要 {event.digest}{event.causationId&&' · 触发 '+event.causationId}</p>}
      {event?.coalesced.map(c=><p key={c.delivery+':'+c.revision}>归并来源 {c.delivery} · 修订 {c.revision}</p>)}
    </details>
    {!!history.length&&<h4>处理决定</h4>}
    {history.map(h => <p key={h.id}>{localStamp(h.changed)} · {states[h.state as keyof typeof states]} · {h.reason}
      {h.angle && ' · 角度 '+h.angle}{h.expected_value && ' · 预期价值 '+h.expected_value}
      {h.brief_version && <> · 简报 v{h.brief_version} · 线索 v{h.signal_version} · {h.account ? '经营账号' : '公共工作区'}</>}</p>)}
  </section>
}

export default function MarketingSignals({ navigation, ideas, account, saved, remember, refresh, schedule, locked, newIdea }: {
  newIdea?: () => void
  locked: boolean
  refresh: () => Promise<void>
  schedule: (id: string) => void
  navigation: CampaignReturn
  ideas: Idea[]
  account?: PlanningAccount
  saved?: SignalDraft
  remember: (entry?: SignalDraft) => void
}) {
  const [target, setTarget] = useState(() => taskDestination(window.location.hash))
  const [view, setView] = useState<View>(target?.signal ? 'signal' : saved?.view || 'campaign')
  const [queries, setQueries] = useState({ campaign: '', signal: '' })
  const [open, setOpen] = useState(!!saved || !!target?.campaign || !!target?.signal)
  const [planning, plan] = useState(false)
  const [campaignPane, setCampaignPane] = useState<'works' | 'brief' | 'sources' | 'review'>('works')
  const [signalPane, setSignalPane] = useState<'plan' | 'evidence' | 'decision'>('plan')
  const [retained, setRetained] = useState(target?.campaign)
  const [listState, setListState] = useState('')
  const [visited, setVisited] = useState(!!saved || !!target)
  const [loaded, setLoaded] = useState(false)
  const [ledger, setLedger] = useState<Ledger>(empty)
  const [sources, setSources] = useState<Sources>(emptySources)
  const [source, setSource] = useState(saved?.source || 'import')
  const [notice, setNotice] = useState(saved ? '已恢复本账号的未保存内容，请核对后提交。' : '')
  const [strategyDraft, setStrategyDraft] = useState<Record<string, string>>()
  const resumed = strategyDraft || saved?.fields || {}
  const fromStrategy = !!resumed.strategyVersion
  const briefDraft = useRef(saved?.view === 'brief')
  function capture(view: SignalDraft['view'], form: HTMLFormElement) {
    const fields = Object.fromEntries(new FormData(form)) as Record<string, string>
    if (view === 'brief') {
      briefDraft.current = true
      fields.budget_cents = String(parseYuan(fields.budget_cents, 1e12) ?? '')
    }
    remember({ view, source: fields.source || source, fields })
  }
  const [error, setError] = useState('')
  const [loadError, setLoadError] = useState('')
  const [busy, setBusy] = useState(false)
  const [briefSeed, setBriefSeed] = useState(resumed.campaign || '')
  const panel = useRef<HTMLElement>(null)
  const epoch = useRef(0)
  const scope = useRef(0)
  const load = useCallback(() => {
    const seq = ++epoch.current
    return request<Ledger>(api).then((data) => {
      if (seq !== epoch.current) return
      const pending = navigation.gallery
      if (pending && !data.campaigns.some(row => row.id === pending.campaign)) navigation.gallery = undefined
      setLedger(data)
      setLoaded(true)
      return request<Sources>(api + '/sources').then((available) => {
        if (seq === epoch.current) { setSources(available); setLoadError('') }
      })
    }).catch((e:unknown) => {
      if (seq !== epoch.current) return
      navigation.clear()
      setLoadError(e instanceof Error ? e.message : '暂时无法读取活动与线索')
    })
  }, [navigation])
  useEffect(() => {
    const visit = () => {
      const next = taskDestination(window.location.hash)
      setTarget(next)
      if (next?.signal || next?.campaign) {
        plan(false)
        setOpen(true)
        setVisited(true)
        setView(next.signal ? 'signal' : 'campaign')
        void load()
        if (next.campaign) {
          setRetained(next.campaign)
          setCampaignPane('works')
        }
        setSignalPane('plan')
        setError('')
      }
    }
    const reset = () => {
      scope.current++
      setLedger(empty)
      setSources(emptySources)
      setLoaded(false)
      setNotice('')
      setError('')
      setBusy(false)
      setBriefSeed('')
      setRetained(undefined)
      setQueries({ campaign: '', signal: '' })
      setListState('')
      void load()
    }
    const invalidate = () => { scope.current++; epoch.current++ }
    const off = onAccountSelectionChange(reset)
    const unbind = onAccountBindingChange(reset)
    window.addEventListener('hashchange', visit)
    void load()
    return () => { invalidate(); off(); unbind(); window.removeEventListener('hashchange', visit) }
  }, [load])
  const key = target?.signal || target?.campaign
  const previousItem = useRef<string | undefined>(undefined)
  useEffect(() => {
    const previous = previousItem.current
    previousItem.current = key
    if (!panel.current) return
    if (!key) {
      if (previous) {
        const item = panel.current.querySelector<HTMLElement>('[data-signal-item="' + previous + '"]')
        item?.focus({ preventScroll: true })
        item?.scrollIntoView({ block: 'nearest' })
      }
      return
    }
    if (previous === key && !target?.work) return
    panel.current.scrollIntoView({ block: 'start' })
  }, [key, target?.work, target?.run, target?.version])

  function switchView(next: View, initial = '') {
    if (view !== next && (next === 'campaign' || next === 'signal')) {
      setListState('')
    }
    setView(next)
    setBriefSeed(initial)
    setNotice('')
    setError('')
    if (key) {
      setTarget(undefined)
      window.location.assign('#/ideas')
    }
  }

  async function act(fn: () => Promise<{ message: string; href?: string }>) {
    if (busy) return
    const start = scope.current
    setBusy(true); setNotice(''); setError('')
    try {
      const result = await fn()
      if (start !== scope.current) return
      if (view === 'brief') {
        setStrategyDraft(undefined)
        briefDraft.current = false
      }
      remember()
      setNotice(result.message)
      await load()
      if (start === scope.current && result.href) window.location.assign(result.href)
    } catch (e) {
      if (start === scope.current) setError(e instanceof Error ? e.message : '保存失败，请核对输入')
    } finally {
      if (start === scope.current) setBusy(false)
    }
  }
  const current = target?.campaign ? 'campaign' : target?.signal ? 'signal' : view
  const list = current === 'signal' ? 'signal' : 'campaign'
  const query = queries[list]
  function setQuery(value:string) { setQueries(old => ({ ...old, [list]: value })) }
  const match = discoveryFilter(query)
  const opportunities = new Map(ledger.opportunities.map(o => [o.signal, o]))
  const campaigns = new Map(ledger.campaigns.map(c => [c.id, c]))
  const campaignList = ledger.campaigns.filter(c => match(c.title, c.goal, c.id, c.success)).reverse()
  const priorSources: Record<string,string> = { rss:'RSS', radar:'雷达快照', import:'用户导入', batch:'封口批次' }
  const signalList = ledger.signals.filter(s => match(s.key, s.id, sourceNames[s.source], priorSources[s.source],
    signalState(s, opportunities.get(s.id)), s.revisions.at(-1)?.evidence,
    s.revisions.at(-1)?.sourceDescription, s.campaign && campaigns.get(s.campaign)?.title))
  const campaign = campaigns.get(target?.campaign ?? retained ?? '')
  const signal = current === 'signal' && target?.signal ? ledger.signals.find(s => s.id === target.signal) : undefined
  const signalScope = JSON.stringify([account?.accountId, account?.bindingGeneration, target?.signal, target?.work, target?.run])
  const restoredSignal = useRef('')
  useEffect(() => {
    if (!loaded || !target?.signal || !signal) return
    if (restoredSignal.current !== signalScope) {
      restoredSignal.current = signalScope
      const savedView = navigation.signals.get(signalScope)
      if (savedView) {
        setQueries(old => ({ ...old, signal: savedView.query }))
        setListState(savedView.status)
        setSignalPane(savedView.pane)
        return
      }
    }
    navigation.signals.set(signalScope, { query: queries.signal, status: listState, pane: signalPane })
  }, [loaded, target?.signal, signal, signalScope, navigation, queries.signal, listState, signalPane])
  const opportunity = signal && opportunities.get(signal.id)
  const origin = signal?.campaign ? campaigns.get(signal.campaign) : undefined
  const destination = ledger.opportunities.find(o => o.id === opportunity?.history.at(-1)?.target)
  const candidates = ledger.signals.filter(other => signal && other.id !== signal.id && other.campaign === signal.campaign &&
    other.work === signal.work && other.source !== 'batch' && !other.key.startsWith('feedback-question:') &&
    !['closed','merged','skipped'].includes(opportunities.get(other.id)?.state || 'closed'))
  const [merge, setMerge] = useState('')
  const context = { accountId: account?.accountId || '', bindingGeneration:account?.bindingGeneration ?? 0 }
  const allocation = opportunity?.allocation
  const lastDecision = opportunity?.history.at(-1)
  const evidence = signal?.revisions.at(-1)
  const missing = loaded && key && !(target?.signal ? signal : campaign)
  const formOpen = current === 'brief' || current === 'ingest'
  const research = ['rss', 'trend', 'radar'].includes(source)
  const fromCatalog = source === 'radar' || source === 'batch'
  const entries = current === 'campaign' ? campaignList.map(c => ({
    id: c.id, title: c.title, subtitle: c.goal, status: '第 ' + c.brief_version + ' 版',
  })) : signalList.map(s => ({
    id: s.id, title: entryName(s),
    subtitle: [sourceNames[s.source], s.campaign && campaigns.get(s.campaign)?.title].filter(Boolean).join(' · '),
    status: signalState(s,opportunities.get(s.id)),
  }))
  const [workActions, setWorkActions] = useState<HTMLDivElement | null>(null)
  const focusedWork = !!target?.campaign && !!target.work
  const selectedPane = !opportunity || !origin || (destination && signalPane==='plan') ? 'evidence' : signalPane
  const heading = current === 'campaign' ? '活动' : '线索'
  const shown = entries.filter(entry => !listState || entry.status === listState)
  const sourceSignals = campaign ? ledger.signals.filter(s => s.campaign === campaign.id) : []
  return <section className="marketing-signals" ref={panel} data-focused={!!key} data-open={open || planning} data-work={focusedWork}>
    {!key && <nav className="idea-sections" aria-label="选题视图">
      <button type="button" aria-pressed={!open && !planning} disabled={busy}
        onClick={() => { plan(false); setOpen(false) }}>选题 <small>{ideas.length}</small></button>
      {(['campaign','signal'] as const).map((section) => {
        const active = open && !planning && (section === 'campaign' ? current === 'campaign' || current === 'brief'
          : current === 'signal' || current === 'ingest')
        return <button type="button" key={section} aria-pressed={active} disabled={busy || locked} onClick={() => {
          if (active) return
          plan(false)
          setOpen(true)
          setVisited(true)
          if (section === 'campaign' ? current !== 'brief' : current !== 'ingest') switchView(section)
        }}>
          {section === 'campaign' ? '活动' : '线索'}
          {loaded && <small>{section === 'campaign' ? ledger.campaigns.length : ledger.signals.length}</small>}
        </button>
      })}
      {account && <button type="button" disabled={busy || locked} aria-pressed={planning}
        onClick={() => { plan(true); setOpen(false) }}>周计划</button>}
    </nav>}
    {account && <div hidden={!planning || !!key}>
      <ContentStrategy open={planning && !key} account={account} ideas={ideas} refresh={refresh} schedule={schedule} brief={(fields) => {
        if (!briefDraft.current || window.confirm('替换当前未保存的活动简报？')) {
          plan(false)
          setStrategyDraft(fields)
          briefDraft.current = true
          remember({ view: 'brief', source, fields })
          setVisited(true)
          setOpen(true)
          switchView('brief')
          panel.current?.scrollIntoView({ block: 'start' })
        }
      }}/>
    </div>}
    {(open || visited || key) && <div className="signal-console" hidden={!open && !key}>
      {!key && !formOpen && <div className="signal-tools">
        <strong>{current === 'campaign' ? '活动简报与作品' : '选题线索'}</strong>
        <button className="sm-btn sm-btn--primary" disabled={busy} onClick={() => switchView(current === 'campaign' ? 'brief' : 'ingest')}>
          <IconPlus size={15}/>{current === 'campaign' ? '从选题建立活动' : '添加线索'}
        </button>
      </div>}
      {formOpen && <button className="signal-back sm-btn sm-btn--ghost" disabled={busy}
        onClick={() => { if (briefSeed) window.location.assign('#/ideas/campaign/' + briefSeed)
        else switchView(current === 'brief' ? 'campaign' : 'signal') }}>
        <IconChevron size={15}/>{briefSeed ? '返回活动' : current === 'brief' ? '返回活动列表' : '返回线索列表'}
      </button>}
      {key && <nav className="signal-crumb" aria-label="所在位置">
        <a className="signal-back" href={focusedWork ? '#/ideas/campaign/' + target.campaign : '#/ideas'}>
          <IconChevron size={15}/>{focusedWork ? '返回作品列表' : '返回' + heading + '列表'}
        </a>
        {focusedWork && <>
          <span className="signal-work-title" title={campaign?.title}>{campaign?.title}</span>
          <div className="signal-work-actions" ref={setWorkActions}/>
        </>}
        {!!target.signal && origin && <a href={'#/ideas/campaign/' + origin.id}>{origin.title}</a>}
      </nav>}
      {loadError && <p role="alert">{loadError} <button className="sm-btn" onClick={() => void load()}>重试读取</button></p>}
      {error && <p role="alert">{error}</p>}
      {notice && <p role="status">{notice}</p>}
      {!loaded && !loadError && <p role="status">正在读取活动与线索…</p>}
      {loaded && <div className="signal-layout" hidden={formOpen}>
        {!key && <nav className="signal-index" aria-label={heading + '目录'}>
          <div className="signal-filter">
            <label><IconSearch size={16}/>
              <input className="sm-field" type="search" value={query} aria-label="搜索活动或线索"
                placeholder={current === 'campaign' ? '搜索活动、目标或成功判据' : '搜索来源、活动或观察内容'}
                onChange={e => setQuery(e.target.value)}/>
            </label>
            {current === 'signal' && <select className="sm-field" value={listState}
              aria-label="筛选线索状态" onChange={e => setListState(e.target.value)}>
              <option value="">全部状态</option>
              {[...new Set(entries.map(entry => entry.status))].map(name => <option key={name}>{name}</option>)}
            </select>}
          </div>
          {shown.map((entry) => {
            const brief = current === 'campaign' && campaigns.get(entry.id)
            return <a key={entry.id} data-signal-item={entry.id} href={'#/ideas/' + current + '/' + entry.id}>
              <span><strong>{entry.title}</strong><small>{entry.subtitle || '暂无说明'}</small></span>
              <small>{brief ? '截止 ' + zonedStamp(brief.deadline) : entry.status}</small>
              <IconChevron size={15}/>
            </a>
          })}
          {!shown.length && <div className="signal-empty">
            <p>{query || listState ? '没有匹配的' + heading : '还没有' + heading}</p>
            {(query || listState) && <button className="sm-btn" onClick={() => { setQuery(''); setListState('') }}>清除筛选</button>}
          </div>}
        </nav>}
        <div className="signal-detail" hidden={!key}>
          {missing && <p role="alert">当前范围未找到指定活动或线索，请核对账号和原任务。</p>}
          {campaign && <section hidden={!target?.campaign} key={campaign.id} id={'signal-target-' + campaign.id} data-creative-campaign={campaign.id}>
            {!focusedWork && <>
              <h3>{campaign.title}</h3>
              <p className="signal-description">{campaign.goal}</p>
              <nav className="signal-tabs" aria-label="活动内容">
                {([['works','作品'],['brief','简报'],['sources','关联线索'],['review','活动复盘']] as const).map(([id,label]) =>
                  <button key={id} className="sm-btn" aria-pressed={campaignPane === id} onClick={() => setCampaignPane(id)}>
                    {label}{id === 'sources' && ' ' + sourceSignals.length}
                  </button>)}
              </nav>
            </>}
            <section hidden={campaignPane !== 'brief' || focusedWork} className="signal-brief">
              <h4>活动简报 · v{campaign.brief_version}</h4>
              <p>预算 {formatFen(campaign.budget_cents)} · 截止 {zonedStamp(campaign.deadline)}</p>
              {campaign.strategy && <p>来自策略 v{campaign.strategy.version} · 候选 {campaign.strategy.candidate + 1}
                {' · 账号包 v' + campaign.strategy.package + ' · ' + campaign.strategy.goal}</p>}
              <p>成功判据 · {campaign.success}</p>
              {campaign.audience && <p>受众 · {campaign.audience}</p>}
              {campaign.facts && <p>已核事实 · {campaign.facts}</p>}
              {campaign.deliverables && <p>必交成果 · {campaign.deliverables}</p>}
              {campaign.affected?.length > 0 && <section>
                <strong>有 {campaign.affected.length} 项任务沿用旧简报，请重新匹配并调整分配</strong>
                {campaign.affected.map(w => <p key={w.work}><a href={'#/ideas/signal/'+w.signal+'/'+w.work}>
                  {w.title} · 从第 {w.version} 版复评</a></p>)}
              </section>}
              <details className="signal-history"><summary>简报修订记录与差异</summary>
                <p>活动编号 · {campaign.id}</p>
                {campaign.changes?.slice().reverse().map(change => <section key={change.version}>
                  <strong>第 {change.version} 版 · {change.reason}</strong>
                  <p>填写人 · {change.writer || '未记录'} · {localStamp(change.changed)} · {
                    change.account ? change.account === account?.accountId ? accountCaption(account) : '其他账号'
                      : change.changed ? '公共工作区' : '账号未记录'}</p>
                  {change.account && <details><summary>核对填写账号</summary>{change.account} · 授权版本 {change.generation}</details>}
                  {Object.entries(change.delta).map(([key, pair]) => <p key={key}>{fieldNames[key]} · {pair.map(v =>
                    briefValue(key,v)).join(' → ')}</p>)}
                </section>)}
              </details>
              {campaign.editable && <ReviseBrief key={[campaign.id,campaign.brief_version,context.accountId,context.bindingGeneration].join(':')}
                campaign={campaign} context={context} works={ledger.works} busy={busy} act={act}/>}
            </section>
            <CampaignReview active={campaignPane === 'review' && !focusedWork && !!target?.campaign} key={campaign.id+':'+campaign.brief_version+':'+context.accountId+':'+context.bindingGeneration} cid={campaign.id} fields={fieldNames} account={context.accountId} generation={context.bindingGeneration}/>
            <div hidden={campaignPane !== 'works' && !focusedWork}>
              <CampaignCreatives campaign={campaign.id} navigation={navigation} owner={account}
                campaignQuery={queries.campaign} restoreCampaignQuery={value => setQueries(old => ({ ...old, campaign: value }))}
                workActions={workActions}
                targetWork={target?.campaign === campaign.id ? target.work : undefined}
                targetRun={target?.campaign === campaign.id ? target.run : undefined}
                targetVersion={target?.campaign === campaign.id ? target.version : undefined}/>
            </div>
            <div className="signal-related" hidden={campaignPane !== 'sources' || focusedWork}>
              <button className="sm-btn" onClick={() => switchView('ingest', campaign.id)}>为此活动保存线索</button>
              {!sourceSignals.length && <p>还没有关联线索，可以登记读者需求、热点或素材批次。</p>}
              {sourceSignals.map(s =>
                <a className="signal-related-row" key={s.id} href={'#/ideas/signal/' + s.id}>
                  <span>{entryName(s)}</span>
                  <small>{sourceNames[s.source]} · {signalState(s,opportunities.get(s.id))}</small>
                  <IconChevron size={15}/></a>)}
            </div>
          </section>}
          {signal && <article key={signal.id} id={'signal-target-' + signal.id} data-signal-key={signal.key}>
            <h3>{entryName(signal).length > 112 ? entryName(signal).slice(0,112)+'…' : entryName(signal)}</h3>
            <div className="signal-facts">
              <span>{sourceNames[signal.source]} · 修订 {evidence?.revision} · {evidence?.purpose === 'local-production' ? '本地制作' : '研究阅读'}</span>
              <span>{signalState(signal,opportunity)}</span>
            </div>
            {ledger.works.filter(w=>w.signal===signal.id&&(!target?.work||w.id===target.work)&&w.followups?.length).map(w=>
              <nav key={w.id} className="event-destinations" aria-label={w.title+'后续记录'}>
                <span>{w.title} · 后续记录</span>{w.followups?.map(f=><a href={f.href} key={f.signal}>
                  {ledger.signals.find(s=>s.id===f.signal)?.revisions.at(-1)?.evidence.slice(0,44)} · v{f.revision}</a>)}
              </nav>)}
            {opportunity && <nav className="signal-tabs" aria-label="线索处理">
              {origin && !destination && <button className="sm-btn" aria-pressed={selectedPane === 'plan'} onClick={() => setSignalPane('plan')}>匹配与分配</button>}
              <button className="sm-btn" aria-pressed={selectedPane === 'evidence'} onClick={() => setSignalPane('evidence')}>来源与证据</button>
              <button className="sm-btn" aria-pressed={selectedPane === 'decision'}
                onClick={() => setSignalPane('decision')}>决定如何使用</button>
            </nav>}
            <section hidden={selectedPane !== 'evidence'}>
              {evidence?.publicationId && <p><a href={'#/improvements/publication/'+evidence.publicationId}>回到原作品与反馈</a>
                {evidence.commentTime && ' · 评论原始时间 '+evidence.commentTime}</p>}
              {evidence?.referenceType && <ReferenceCheck key={signal.id+':'+evidence.revision} signal={signal} account={account} refresh={load}/>}
              {opportunity?.requiresRematch && <>
                <p>来源组合或证据已修订，旧匹配保留为历史。请按最新线索重新匹配。</p>
                {ledger.works.filter(w=>w.signal===signal.id).map(w=><p key={w.id}>
                  <a href={'#/ideas/signal/'+signal.id+'/'+w.id}>重新评估原作品 · {w.title}</a></p>)}
              </>}
              {selectedPane==='evidence'&&<Evidence signal={signal} opportunity={opportunity} ledger={ledger} refresh={load}/>}
              {!evidence?.withdrawn && !signal.campaign && (ledger.campaigns.length ? <form onSubmit={(e) => {
                const v = values(e)
                void act(async () => {
                  await sendSignal('/' + signal.id + '/resolve', { campaign: v.campaign, work: v.work || null })
                  return { message: '已确认所属活动' }
                })
              }}><fieldset className="signal-fields" disabled={busy}><legend>请确认归属</legend>
                  <Assignment ledger={ledger} required account={account?.accountId}/>
                  <button className="sm-btn sm-btn--primary">确认归属</button>
                  {signal.clarification && <details><summary>核对来源编号</summary>{signal.clarification}</details>}
                </fieldset></form> : <button className="sm-btn" onClick={() => switchView('brief')}>先建立活动</button>)}
            </section>
            {opportunity && <>
              <section hidden={selectedPane !== 'decision'}>
                {origin && <>
                  <p>目标 · {origin.goal} {origin.audience && ' · 受众 '+origin.audience}</p>
                  <p>简报 v{origin.brief_version} · 预算 {formatFen(origin.budget_cents)} · 截止 {zonedStamp(origin.deadline)}</p>
                  <p>核实缺口 · {evidence?.gap || '未登记'} · 反例 · {evidence?.counterexample || '未登记'}</p>
                  {origin.affected?.some(w => w.signal === signal.id) && <p role="status">简报已变化，请重新匹配并调整原分配。</p>}
                </>}
                {lastDecision && <p>选择理由 · {lastDecision.reason}{lastDecision.angle && ' · 角度 '+lastDecision.angle}
                  {lastDecision.expected_value && ' · 预期价值 '+lastDecision.expected_value}</p>}
                {allocation && <>
                  <p>{allocation.window} · 审核 {allocation.minutes} 分钟 · 每平台 {allocation.platform_cap} 件 · 每号 {allocation.frequency} 次</p>
                  <p>可制作 {allocation.counts.ready || 0} · 待补 {allocation.counts.waiting || 0} · 延后 {allocation.counts.deferred || 0}
                    {Object.entries(allocation.shortages).map(([why,n]) => ' · '+why+' '+n+' 个账号')}</p>
                </>}
                {destination && <a href={'#/ideas/signal/'+destination.signal}>已合入其他机会，查看原分配</a>}
                {ledger.signals.filter(s => opportunity.members?.includes(s.id)).map(s =>
                  <p key={s.id}><a href={'#/ideas/signal/'+s.id}>合并来源 · {entryName(s)}</a></p>)}
                {!evidence?.withdrawn && origin?.editable && <div className="signal-history">
                  <form key={opportunity.history.length} onSubmit={(e) => { const v = values(e); void act(async () => {
                    await sendSignal('/opportunities/' + opportunity.id, { ...v,...context,expected_revision:lastDecision?.id ?? 0,
                      brief_version:origin.brief_version,signal_version:evidence?.revision })
                    setMerge(''); return { message: '处理决定已保存' }
                  }) }}><fieldset className="signal-fields" disabled={busy}><label>处理决定<select className="sm-field"
                      name="state" defaultValue={destination ? 'research' : opportunity.state}
                      onChange={e => setMerge(e.target.value==='merged' ? opportunity.id : '')}>
                      {Object.entries(states).map(([k,v]) => <option key={k} value={k} disabled={k==='merged' && (!candidates.length || signal.source==='batch' ||
                      signal.key.startsWith('feedback-question:') || !!opportunity.members.length || ledger.works.some(w=>w.signal===signal.id))}>{v}</option>)}</select></label>
                    {merge===opportunity.id && <label>合入同一活动的机会<select className="sm-field" required name="target" defaultValue="">
                      <option value="">请选择保留的机会</option>{candidates.map(s => <option key={s.id} value={opportunities.get(s.id)?.id}>
                        {entryName(s)}</option>)}
                    </select></label>}
                    <label>表达角度<input className="sm-field" name="angle" defaultValue={lastDecision?.angle}/></label>
                    <label>预期价值<input className="sm-field" name="expected_value" defaultValue={lastDecision?.expected_value}/></label>
                    <label>选择理由<input className="sm-field" name="reason" required /></label><button className="sm-btn">保存决定</button>
                    </fieldset></form>
                </div>}
              </section>
              {!destination && <div hidden={selectedPane !== 'plan'}>
                {opportunity.requiresRematch && <p role="status">来源有变化，请重新匹配账号。</p>}
                <CandidateMatches key={JSON.stringify([opportunity.id,target?.work,target?.run])}
                  navigation={navigation} owner={account} opportunity={opportunity.id} targetWork={target?.work} targetRun={target?.run}/>
              </div>}
            </>}
          </article>}
        </div>
      </div>}
      {loaded && <div hidden={current !== 'brief'}>
        {!ideas.length ? <div className="signal-empty"><p>活动需要关联一条选题。</p>
          <button className="sm-btn sm-btn--primary" type="button" disabled={!newIdea}
            onClick={() => { setOpen(false); newIdea?.() }}>新建选题</button></div>
          : <form key={JSON.stringify(strategyDraft)} onChange={e => capture('brief', e.currentTarget)} onSubmit={(e) => {
            const v = values(e); void act(async () => {
              const result = await sendSignal<{ id: string }>('/campaigns', { ...v,
                accountId: account?.accountId || '', bindingGeneration: account?.bindingGeneration,
                ideaRevision: fromStrategy ? Number(resumed.strategyIdeaRevision) : ideas.find(i => i.id === v.idea)?.revision,
                strategy: fromStrategy ? {
                  version: Number(resumed.strategyVersion), candidate: Number(resumed.strategyCandidate),
                } : undefined,
                deadline: submittedDeadline(v), budget_cents: parseYuan(v.budget_cents, 1e12)! })
              return { message: '活动简报已保存', href: '#/ideas/campaign/' + result.id }
            })
          }}><fieldset className="signal-fields" disabled={busy}><legend>活动简报</legend>
              {fromStrategy && <div className="signal-wide">
                {['strategyVersion', 'strategyCandidate', 'strategyIdeaRevision'].map(name =>
                  <input type="hidden" key={name} name={name} value={resumed[name]} />)}
                策略 v{resumed.strategyVersion} · 候选 {Number(resumed.strategyCandidate) + 1} · 原选题「{ideas.find(i => i.id === resumed.idea)?.title || '已移除'}」
                <input type="hidden" name="idea" value={resumed.idea} />
                <button type="button" className="sm-btn" onClick={() => {
                  setStrategyDraft({})
                  briefDraft.current = false
                  remember()
                }}>清空预填</button>
              </div>}
              {!fromStrategy && <label>关联选题<select className="sm-field" name="idea" defaultValue={resumed.idea} required>
                {resumed.idea && !ideas.some(i => i.id === resumed.idea) && <option value={resumed.idea} disabled>原选题已变化，请重新选择</option>}{ideas.map(i => <option key={i.id} value={i.id}>{i.title} · {i.accountId ? accountCaption(account) : '公共选题'}</option>)}</select></label>}
              <label>经营目标<input className="sm-field" name="goal" defaultValue={resumed.goal} required /></label>
              <BriefExtras fields={resumed}/>
              <label>预算（元）<YuanInput className="sm-field" name="budget_cents" maxFen={1e12}
                defaultValue={savedYuan(resumed.budget_cents)} required /></label>
              <BriefDeadline draft={resumed.deadline} draftZone={resumed.deadlineZone}/>
              <label>成功判据<input className="sm-field" name="success" defaultValue={resumed.success} required /></label>
              <label>简报填写人（选填）<input className="sm-field" name="writer" defaultValue={resumed.writer} maxLength={120}/></label>
              <button className="sm-btn sm-btn--primary">建立活动与简报</button>
            </fieldset></form>}
      </div>}
      {loaded && <div hidden={current !== 'ingest'}>
        <form onChange={e => capture('ingest', e.currentTarget)} onSubmit={(e) => { const v = values(e); void act(async () => {
          const r = await sendSignal<{ duplicate: boolean; id: string }>('/ingest', { ...v, causation:v.causation||undefined, source, accountId: account?.accountId || '', bindingGeneration: account?.bindingGeneration, revision: Number(v.revision),
            observed: new Date(v.observed).toISOString(), campaign: v.campaign || null, work: v.work || null })
          return { message: r.duplicate ? '已查回重复或归并的线索，保留原归属' : '线索已保存', href: '#/ideas/signal/' + r.id }
        }) }}><fieldset className="signal-fields" disabled={busy}><legend>线索来源</legend>
            <label>来源类型<select className="sm-field" name="source" value={source} onChange={e => setSource(e.target.value)}>{Object.entries(sourceNames).map(([k,v]) => <option key={k} value={k}>{v}</option>)}</select></label>
            {fromCatalog ? <label>来源对象<select className="sm-field" key={source} name="key" defaultValue={resumed.key} required>
              <option value="">请选择</option>{source === 'radar' ? sources.radar.map(x => <option key={x.id} value={x.id}>{x.observer} · {x.title}</option>) :
                sources.batches.map((x,i) => <option key={x.id} value={x.id}>{x.batch}
                  {sources.batches.some(other => x !== other && x.batch === other.batch)
                    && ' · 第 ' + (i+1) + ' 项'}</option>)}</select></label> :
              <label>来源编号（选填）<input className="sm-field" placeholder="原始链接或编号，留空按内容和时间去重" name="key" defaultValue={resumed.key} /></label>}
            <label>来源版本<input className="sm-field" name="revision" type="number" min="1" defaultValue={resumed.revision || '1'} required /></label>
            <label>观察时间<input className="sm-field" name="observed" defaultValue={resumed.observed} type="datetime-local" required /></label>
            <label>来源说明<input className="sm-field" name="sourceDescription" defaultValue={resumed.sourceDescription} maxLength={1000} required={!fromCatalog} readOnly={fromCatalog} placeholder={fromCatalog ? '按所选来源读取' : ''} /></label>
            <label className="signal-wide">观察内容<textarea className="sm-field" name="evidence" defaultValue={resumed.evidence}
              required={!fromCatalog} rows={3} readOnly={fromCatalog} placeholder={fromCatalog ? '按所选来源读取' : '记录需求、事实或用户原话'} /></label>
            <label>线索用途<select className="sm-field" name="purpose" defaultValue={resumed.purpose}
              key={String(research)}><option value="research">研究阅读</option>
              {!research && <option value="local-production">本地制作</option>}</select></label>
            <Assignment key={briefSeed} ledger={ledger} initial={briefSeed} work={resumed.work} account={account?.accountId}
              cause={resumed.causation}/>
            <label>待核实内容<input className="sm-field" name="gap" defaultValue={resumed.gap} /></label><label>反例<input className="sm-field" name="counterexample" defaultValue={resumed.counterexample} /></label>
            <button className="sm-btn sm-btn--primary">保存线索</button>
          </fieldset></form>
        {source === 'radar' && <>
          {!sources.radar.length && <p>暂时没有可用的潜客记录 <a href="#/leadRadar">查看监控对象</a></p>}
          {sources.radar_status.map((a,i) => <p key={i}>第三方监控 {a.name} · {radarStates[a.status] || a.status}</p>)}
        </>}
        {source === 'batch' && !sources.batches.length && <p>暂无已整理的素材批次 <a href="#/outputs">前往内容库</a></p>}
      </div>}
    </div>}
  </section>
}
