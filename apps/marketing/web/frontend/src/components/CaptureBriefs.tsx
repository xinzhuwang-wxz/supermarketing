import { accountChoices } from './accountChoices'
import CaptureHandoff from './CaptureHandoff'
import CaptureFollowup from './CaptureFollowup'
import { ResourceChoices, ResourceDirectory, type Held, type Resource } from './CaptureResources'
import CaptureReturn from './CaptureReturn'
import { uploadKey, type UploadScope } from '../lib/materialUpload'
import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { onAccountSelectionChange, request } from '../lib/api'
import type { SectionProps } from './SkuLibrary'
import { workLabel, type WorkChoice } from './MatrixOperations'

type Fact = { sku:string; variant:string; fact:string; source:string; version:number }
type Account = { accountId:string; displayName:string; platform:string }
type Need = {
  needId?: string
  minWidth?: number
  minHeight?: number
  minSeconds?: number
  accountId: string
  workId: string
  use: string
  action: string
  spec: string
  alternative: string
}
type Booking = { revision:number; status:string; sample:string; person:string; place:string; start:string; end:string }
type Shot = {
  requiresReview:boolean
  accepted:boolean
  resources:Held[]
  shotId: string
  action: string
  spec: string
  beneficiaries:(Need & { packageVersion: number })[]
  booking: Booking|null
  history:{ instances?:Held[]; start?:string; end?:string; revision: number; reason: string; status: string }[]
}
type Brief = {
  followup?:string;simulation?:boolean
  briefId: string
  campaignId: string
  sku: string
  variant: string
  fact: Fact
  references:{ id: string; name: string; version: number; use: string; revoked: number }[]
  start: string
  deadline: string
  owner: string
  reviewer: string
  costCents: number
  shots: Shot[]
}
type Save = (path:string, body:object) => Promise<boolean>
function status(shot:Shot) {
  if (shot.accepted) return '已验收'
  if (shot.requiresReview) return '待复核'
  if (shot.booking?.status==='reserved') return '已预约'
  return shot.booking?.status==='cancelled'?'已取消':'待预约'
}
function pendingBooking(shot:Shot) {
  return !shot.accepted && (shot.booking?.status!=='reserved' || shot.requiresReview)
}

function localTime(iso:string) {
  const date=new Date(iso)
  return new Date(date.getTime()-date.getTimezoneOffset()*60000).toISOString().slice(0,16)
}
function field(form: FormData, name: string) {
  const value = form.get(name)
  return typeof value === 'string' ? value.trim() : ''
}

function Reservation({ shot,brief,save,busy,targeted,resources }:{ resources:Resource[];shot:Shot;brief:Brief;save:Save;busy:boolean;targeted:boolean }) {
  const panel=useRef<HTMLDetailsElement>(null)
  useEffect(()=>{
    if (!targeted || !panel.current) return
    panel.current.open=true
    panel.current.closest('section')?.scrollIntoView({block:'start'})
  },[targeted])
  const booked=shot.booking
  const path='/api/capture/shots/'+shot.shotId+'/booking'
  function submit(event:FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form=new FormData(event.currentTarget)
    const action=(event.nativeEvent as SubmitEvent).submitter?.getAttribute('value') || 'reserve'
    const payload={ revision:booked?.revision ?? 0,action,reason:field(form,'reason') }
    if(action==='cancel') {void save(path,payload);return}
    const uses=form.getAll('instance').filter((id): id is string=>typeof id==='string' && id.length>0).map(id=>({ id,revision:resources.find(r=>r.id===id)?.revision,
      quantity:Number(form.get('units-'+id)) }))
    void save(path,{ ...payload,resources:uses,sample:field(form,'sample'),person:field(form,'person'),place:field(form,'place'),
      sampleReady:form.has('ready'),start:new Date(field(form,'from')).toISOString(),end:new Date(field(form,'to')).toISOString() })
  }
  return <details ref={panel} className="capture-return"><summary>资源预约 · {status(shot)}</summary>
    {shot.requiresReview && <p role="status">原预约已过期或资源条件已更改。请核对新窗口与实例，再调整或取消预约。</p>}
    {shot.resources?.map(r=><p key={r.id}>{r.name} · 预约 v{r.revision} · 数量 {r.quantity} · {r.conditions}</p>)}
    {!shot.accepted && <form onSubmit={submit} className="sku-form">
      <ResourceChoices rows={resources} held={shot.resources || []} sku={brief.sku} variant={brief.variant}
        defaults={{sample:booked?.sample || '',person:booked?.person || '',place:booked?.place || ''}}/>
      <label><input type="checkbox" name="ready" /> 已核实样品实物到位</label>
      <label>预约开始<input required type="datetime-local" name="from" defaultValue={localTime(booked?.start||brief.start)} /></label>
      <label>预约结束<input required type="datetime-local" name="to" defaultValue={localTime(booked?.end||brief.deadline)} /></label>
      <label>变更原因<input required name="reason" /></label>
      <button className="sm-btn" disabled={busy} value="reserve">{booked?.status==='reserved'?'调整预约':'预约镜头'}</button>
      {booked?.status==='reserved' && <button className="sm-btn" disabled={busy} value="cancel" formNoValidate>取消预约</button>}
    </form>}
    {shot.history.map(entry=><p key={entry.revision}>修订 {entry.revision} · {entry.reason}
      {entry.start && entry.end && ' · '+localTime(entry.start).replace('T',' ')+' 至 '+localTime(entry.end).replace('T',' ')}
      {entry.instances?.map(r=>' · '+r.name+' v'+r.revision+' × '+r.quantity)}</p>)}
  </details>
}

function LinkBeneficiary({ briefId, need, save, busy }:{ briefId:string; need:Need; save:Save; busy:boolean }) {
  const [works,setWorks]=useState<{ id:string;account:string;title:string;state:string }[]>([])
  const [error,setError]=useState('')
  const [loaded,setLoaded]=useState(false)
  const path='/api/capture/briefs/'+briefId
  async function load() {
    try {
      const rows=await request<typeof works>(path+'/work-options')
      setWorks(rows.filter(row=>row.account===need.accountId))
      setLoaded(true);setError('')
    } catch(e) { setError(e instanceof Error?e.message:String(e)) }
  }
  return <div>
    <button type="button" className="sm-btn" onClick={()=>void load()}>查找已分配工作</button>
    {error && <p role="alert">{error}</p>}
    {loaded && (works.length ? <form onSubmit={(e)=>{
      e.preventDefault();const workId=field(new FormData(e.currentTarget),'work')
      void save(path+'/needs/'+need.needId+'/link',{ workId })
    }}>
      <label>同账号受益工作<select name="work" required defaultValue="">
        <option value="">选择工作</option>{works.map(w=><option key={w.id} value={w.id}>{w.title} · {w.id}</option>)}
      </select></label>
      <button className="sm-btn" disabled={busy}>关联原工作</button>
    </form> : <p>当前活动尚未给此账号分配工作。</p>)}
  </div>
}

const emptyNeed=():Need=>({ accountId:'',workId:'',use:'',action:'',spec:'',alternative:'' })
export default function CaptureBriefs({ facts, accounts, refreshLibrary, revision, scope, section, navigate, focusShot, onUnbooked }: SectionProps & {
  scope: UploadScope
  facts: Fact[]
  accounts: Account[]
  refreshLibrary: () => Promise<void>
  revision: number
}) {
  const variants = new Map<string, string>()
  for (const fact of facts) {
    variants.set(JSON.stringify([fact.sku, fact.variant]), fact.sku + ' · ' + fact.variant)
  }
  const [resources,setResources]=useState<Resource[]>([])
  const [briefs,setBriefs]=useState<Brief[]>([])
  const [campaigns,setCampaigns]=useState<{ id:string;title:string }[]>([])
  const [works,setWorks]=useState<WorkChoice[]>([])
  const [campaign,setCampaign]=useState('')
  const booking=section==='booking'
  const [loaded,setLoaded]=useState(false)
  const [needs,setNeeds]=useState<Need[]>(() => [emptyNeed()])
  const clear = { section, focusShot, shotState:'', pendingOnly:false, search:'' }
  const [filters, setFilters] = useState(clear)
  const selectedFilters = filters.section === section && filters.focusShot === focusShot ? filters : clear
  const { shotState, pendingOnly, search } = selectedFilters
  const createPanel=useRef<HTMLDetailsElement>(null)
  useEffect(()=>{onUnbooked(briefs.flatMap(b=>b.shots).filter(pendingBooking).length)},[briefs,onUnbooked])
  const [viewer,setViewer]=useState(0)
  useEffect(()=>{
    const stop=onAccountSelectionChange(()=>{
      setViewer(v=>v+1)
      setWorks([])
      setNeeds(rows=>rows.map(row=>({...row,workId:''})))
    })
    return stop
  },[])
  const knownCampaign=campaigns.some(c=>c.id===campaign)
  const [message,setMessage]=useState('')
  const [busy,setBusy]=useState(false)
  const pending=useRef<{ body:string;key:string }|null>(null)
  const readSequence = useRef(0)
  const reload = useCallback(async () => {
    const sequence = ++readSequence.current
    const [rows,items] = await Promise.all([request<Brief[]>('/api/capture/briefs'),request<Resource[]>('/api/capture/resources')])
    if (sequence === readSequence.current) {setBriefs(rows);setResources(items);setLoaded(true)}
  }, [])
  useEffect(()=>{reload().catch(e=>setMessage(String(e)))},[reload, revision])
  useEffect(()=>{
    let live=true
    request<{campaigns:typeof campaigns; works:WorkChoice[]}>('/api/marketing-signals')
      .then(data=>{if(live){setCampaigns(data.campaigns);setWorks(data.works)}})
      .catch(()=>{if(live)setMessage('活动和工作暂时无法读取，请刷新拍摄资料')})
    return ()=>{live=false}
  },[briefs,viewer])
  async function save(path:string,body:object) {
    const serialized=path+JSON.stringify(body)
    const key=pending.current?.body===serialized?pending.current.key:crypto.randomUUID()
    pending.current={ body:serialized,key };setBusy(true);setMessage('')
    try {
      await request(path,{ method:'POST',headers:{ 'Content-Type':'application/json' },body:JSON.stringify({ ...body,commandId:key }) })
      await reload();pending.current=null;setMessage('已保存')
      if(path==='/api/capture/briefs' && createPanel.current) {
        createPanel.current.open=false
        setFilters({ ...clear, pendingOnly })
      }
      return true
    } catch(e) {setMessage(e instanceof Error?e.message:String(e));return false}
    finally {setBusy(false)}
  }
  function submit(event:FormEvent<HTMLFormElement>) {
    event.preventDefault();const form=new FormData(event.currentTarget)
    if(knownCampaign && needs.some(n=>n.workId && !works.some(w=>
      w.account===n.accountId && w.id===n.workId && w.campaign===campaign))){
      setMessage('受益工作与当前活动或账号不符，请刷新拍摄资料并重新选择')
      return
    }
    const [sku,variant]=JSON.parse(field(form,'variant')) as string[]
    void save('/api/capture/briefs',{ sku,variant,needs,campaignId:field(form,'campaign'),owner:field(form,'owner'),
      reviewer:field(form,'reviewer'),costCents:Number(field(form,'cost')),start:new Date(field(form,'start')).toISOString(),
      deadline:new Date(field(form,'deadline')).toISOString() })
  }
  function patch(index:number,values:Partial<Need>) {
    setNeeds(rows=>rows.map((item,i)=>i===index?{ ...item,...values }:item))
  }
  const campaignName=(b:Brief) => campaigns.find(c=>c.id===b.campaignId)?.title
  // Keep form elements mounted when filtering so a half-written booking or review survives.
  const visible = new Set(briefs.flatMap(b=>b.shots.filter(s=>
    (!shotState || status(s) === shotState) && (!pendingOnly || pendingBooking(s)) && [b.sku,b.variant,b.owner,b.reviewer,campaignName(b),s.action,s.spec,s.booking?.person,s.booking?.place,s.booking?.sample,...(s.resources || []).map(r=>r.name)]
      .join(' ').toLowerCase().includes(search.trim().toLowerCase())).map(s=>s.shotId)))
  const title = booking?'资源预约':'拍摄单'
  return <section hidden={section!=='capture'&&!booking} className="sku-library capture-library" aria-label={title}>
    <div className="library-subhead">
      <h2 className="sm-section-title">{title}</h2>
      <button className="sm-btn sm-btn--ghost" onClick={()=>Promise.all([reload(), refreshLibrary()]).catch(e=>setMessage(String(e)))}>刷新拍摄资料</button>
    </div>
    {booking && <ResourceDirectory rows={resources} variants={variants} busy={busy} save={save}
      focus={shot=>{setFilters(clear);navigate('booking',shot)}}/>}
    {!booking&&scope.owner&&works.some(w=>w.account===scope.owner?.accountId&&w.signal)&&
      <CaptureHandoff key={scope.owner.accountId+':'+scope.owner.bindingGeneration} works={works.filter(w=>w.account===scope.owner?.accountId&&w.signal)}
        openShot={id=>{setFilters(clear);navigate('capture',id)
          requestAnimationFrame(()=>{
            const panel=document.getElementById('return-'+id) as HTMLDetailsElement|null
            if(panel){panel.open=true;panel.querySelector('summary')?.focus();panel.scrollIntoView({block:'start'})}
          })
        }}/>}
    {!booking&&scope.owner&&<CaptureFollowup key={scope.owner.accountId+':'+scope.owner.bindingGeneration} account={scope.owner.accountId} generation={scope.owner.bindingGeneration} label="从用途评价、评论或退改意见提出补拍" refresh={reload}/>}
    <details hidden={booking} ref={createPanel} className="library-form-panel"><summary>从经营目标生成拍摄单</summary>
      {!variants.size && <button className="sm-btn" onClick={()=>navigate('rights')}>先登记商品变体</button>}
      <form className="sku-form" onSubmit={submit}>
        <label>商品变体<select name="variant" required>
          <option value="">{variants.size ? '选择已登记变体' : '请先在 SKU 与素材权利中登记变体'}</option>
          {Array.from(variants, ([id, label]) => <option key={id} value={id}>{label}</option>)}
        </select></label>
        <label>经营活动<input name="campaign" value={campaign} onChange={e=>{
          setCampaign(e.target.value.trim());setNeeds(rows=>rows.map(n=>({...n,workId:''})))
        }} list="capture-campaigns" placeholder="选择已有活动或填写活动编号" required /></label>
        {knownCampaign && <p>{campaigns.find(c=>c.id===campaign)?.title}</p>}
        <datalist id="capture-campaigns">{campaigns.map(c=><option key={c.id} value={c.id}>{c.title}</option>)}</datalist><label>负责人<input name="owner" required /></label>
        <label>验收人<input name="reviewer" required /></label><label>补拍成本估算（分）<input required name="cost" min="0" type="number" /></label>
        <label>拍摄窗口开始<input type="datetime-local" name="start" required /></label>
        <label>拍摄截止<input type="datetime-local" name="deadline" required /></label>
        {needs.map((n,i)=><fieldset key={i}><legend>账号镜头需求 {i+1}</legend>
          <label>受益账号<select value={n.accountId} required onChange={e=>patch(i,{ accountId:e.target.value,workId:'' })}>
            <option value="">选择账号</option>{accountChoices(accounts).map(({account:a,label})=><option key={a.accountId} value={a.accountId}>{label}</option>)}</select></label>
          {knownCampaign && <label>受益工作<select value={n.workId} onChange={e=>patch(i,{workId:e.target.value})}>
            <option value="">待分配后关联</option>
            {works.filter(w=>w.account===n.accountId && w.campaign===campaign).map(w=>
              <option key={w.id} value={w.id}>{workLabel(w)}</option>)}
          </select></label>}
          {([['use','账号用途'],['action','必拍动作'],['spec','镜头规格与验收标准'],['alternative','替代方案']] as const).map(([key,label])=>
            <label key={key}>{label}<input required={key==='use'} placeholder={key!=='use'?'按账号用途自动生成':undefined} value={n[key]} onChange={e=>patch(i,{ [key]:e.target.value })}/></label>)}
          {([['minWidth','最低宽度（像素）',1],['minHeight','最低高度（像素）',1],['minSeconds','视频片段最短秒数',0]] as const).map(([key,label,min])=>
            <label key={key}>{label}<input type="number" min={min} step={key==='minSeconds'?'0.01':'1'} value={n[key]??min}
              onChange={e=>patch(i,{ [key]:Number(e.target.value) })}/></label>)}
          {needs.length>1&&<button type="button" className="sm-btn" onClick={()=>setNeeds(needs.filter((_,j)=>j!==i))}>移除需求</button>}
        </fieldset>)}
        <button type="button" className="sm-btn" onClick={()=>setNeeds([...needs,emptyNeed()])}>增加账号镜头需求</button>
        <button className="sm-btn sm-btn--primary" disabled={busy}>生成逐镜拍摄单</button>
      </form>
    </details>
    {message&&<p role="status">{message}</p>}
    {focusShot && loaded && !briefs.some(b=>b.shots.some(s=>s.shotId===focusShot)) &&
      <p role="alert">没有找到该镜头，请刷新拍摄资料或核对当前账号。</p>}
    {loaded && briefs.length>0 && <div className="library-toolbar">
      <input className="sm-field" type="search" aria-label="搜索镜头" placeholder={booking?'搜索镜头、人员或场地':'搜索活动、商品、负责人或镜头'}
        value={search} onChange={e=>setFilters({...selectedFilters,search:e.target.value})}/>
      {!booking && <select className="sm-field" aria-label="镜头状态" value={shotState} onChange={event => setFilters({...selectedFilters,shotState:event.target.value})}>
        <option value="">全部状态</option>
        {['待预约','已预约','待复核','已验收','已取消'].map(state => <option key={state}>{state}</option>)}
      </select>}
      {booking&&<button className="sm-btn" aria-pressed={pendingOnly} onClick={()=>setFilters({...selectedFilters,pendingOnly:!pendingOnly})}>只看待预约</button>}
      <span>{visible.size} 个镜头</span>
    </div>}
    {!loaded&&!message&&<p role="status">正在读取拍摄资料…</p>}
    {loaded&&!visible.size&&<div className="library-empty">
      <h3 className="sm-section-title">{briefs.length?'没有匹配的镜头':booking?'还没有可预约的镜头':'还没有拍摄单'}</h3>
      {briefs.length?<button className="sm-btn" onClick={()=>setFilters(clear)}>清除筛选</button>:
        booking?<button className="sm-btn" onClick={()=>navigate('capture')}>去创建拍摄单</button>:
        <button className="sm-btn" onClick={()=>{if(createPanel.current){createPanel.current.open=true;createPanel.current.querySelector('select')?.focus()}}}>新建拍摄单</button>}
    </div>}
    {briefs.map(b=><article hidden={!b.shots.some(s=>visible.has(s.shotId))} key={b.briefId} className="capture-brief">
      <header>
        <div><h3>{campaignName(b) && campaignName(b)+' · '}{b.sku} / {b.variant}</h3>
          {b.followup&&<p>{b.simulation?'演练来源 · ':''}{b.followup}补拍</p>}
          <p>负责人 {b.owner} · 验收人 {b.reviewer} · 截止 {localTime(b.deadline).replace('T',' ')}</p></div>
        <span className="shot-progress">已验收 {b.shots.filter(shot => shot.accepted).length} / {b.shots.length}
          <progress max={b.shots.length} value={b.shots.filter(shot => shot.accepted).length} aria-label="镜头验收进度" />
        </span>
        <details><summary>拍摄单详情</summary>
          <p>事实 v{b.fact.version} · {b.fact.fact}（{b.fact.source}）</p>
          <p>同变体素材 · {b.references.map(ref=>ref.name+' v'+ref.version+' ('+(ref.revoked?'已撤权':ref.use==='research'?'仅研究':'候选，采用前复核')+')').join('、')||'暂无'}</p>
          <p>补拍成本估算 {b.costCents} 分</p>
          <p>活动编号 {b.campaignId} · 拍摄单编号 {b.briefId}</p>
        </details>
      </header>
      {b.shots.map(s=><section hidden={!visible.has(s.shotId)} key={s.shotId} aria-label={s.action} className="capture-shot" data-targeted={focusShot===s.shotId}>
        <div className="capture-line">
          <h4>{s.action}</h4>
          <span className="library-pill" data-ready={s.accepted || !pendingBooking(s)}>{status(s)}</span>
        </div>
        <p>{s.spec}</p>
        {s.booking?.status==='reserved' && <p>{localTime(s.booking.start).replace('T',' ')} 至 {localTime(s.booking.end).replace('T',' ')} · {s.booking.person} · {s.booking.place}</p>}
        <details><summary>已关联 {new Set(s.beneficiaries.map(u=>u.workId).filter(Boolean)).size} 项工作 · 查看用途与替代方案</summary>
          <ul>{s.beneficiaries.map(u=><li key={JSON.stringify(u)}>{accounts.find(a=>a.accountId===u.accountId)?.displayName||'未显示账号'} · {u.use} · {u.alternative}
            {u.workId ? <p>{works.find(w=>w.id===u.workId)?.title || '已分配工作'} · 账号包 v{u.packageVersion} · {u.workId}</p>:
              u.needId && <LinkBeneficiary briefId={b.briefId} need={u} save={save} busy={busy}/>}</li>)}</ul>
          <p>镜头编号 {s.shotId}</p>
        </details>
        <div className="capture-links">
          {works.filter(w=>w.signal && w.campaign===b.campaignId && s.beneficiaries.some(u=>u.accountId===w.account && u.workId===w.id))
            .map(w=><a key={w.id} href={'#/ideas/signal/'+w.signal+'/'+w.id}>回到原工作 · {w.title}</a>)}
          <button className="sm-btn" type="button" onClick={()=>navigate(booking?'capture':'booking',s.shotId)}>
            {booking?'回传与验收':s.accepted?'预约记录':s.booking?.status==='reserved'?'调整预约':'预约资源'}
          </button>
        </div>
        <div hidden={booking}>
          <CaptureReturn onReviewed={reload} scope={scope} key={uploadKey(scope.owner, s.shotId)} targeted={section==='capture'&&focusShot===s.shotId} shotId={s.shotId} sku={b.sku} variant={b.variant} reviewer={b.reviewer}
            users={s.beneficiaries.filter(u=>Boolean(u.workId)).map(u=>{
              const work=works.find(w=>w.id===u.workId&&w.account===u.accountId)
              return {...u,title:work?.title||'已关联工作',signal:work?.signal}
            })} />
        </div>
        <div hidden={!booking}>
          <Reservation resources={resources} key={s.shotId+':'+(s.booking?.revision||0)} shot={s} brief={b} save={save} busy={busy} targeted={booking&&focusShot===s.shotId}/>
        </div>
      </section>)}
    </article>)}
  </section>
}
