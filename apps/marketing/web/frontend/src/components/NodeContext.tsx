import { localMoment } from '../lib/localMoment'
import './NodeContext.css'
import { useCallback, useEffect, useRef, useState } from 'react'
import { onAccountBindingChange, onAccountSelectionChange, ApiError, request } from '../lib/api'
import NodeExperience, { type Knowledge } from './NodeExperience'
import AssetNeighbors, { type Neighbor } from './AssetNeighbors'
import type { Knowledge as AssetKnowledge } from './AssetKnowledge'
import { StylePreview } from './PackageStyleReferences'
import type { StyleReference } from './PackageStyleReferences'
import { workLabel, type WorkChoice } from './MatrixOperations'

type Asset = { id:string; name:string; sku:string; variant:string; revoked:number; batch?:string }
type AssetDetail = AssetKnowledge & { asset:Asset }
type Support = { assetId:string; fragments:number[]; comparison?:Neighbor['comparison'] }
type SimilarAsset = Omit<Neighbor['comparison'],'digest'> & { assetId:string; sourceAsset:string; fragment:number|null }
type Fragment = { version:number; kind:string; coverage:string }
type Ref = {
  kind:string
  key:string
  version:number
  field:string
  owner:string
  value?:string
  reason?:string
  digest?:string
  appliesTo?:string
  validUntil?:number
  region?:number[]
  seconds?:number[]
}
type Manifest = {
  manifestId:string
  commandId:string
  selection?:{
    bindingGeneration:number
    accessCheckAt:number
    flowId?:string
    memoryBudget:number
    rankingPolicy:string
    omitted:Ref[]
    runId?:string
    stepId?:string
    planRevision?:number
    parentManifest?:string
    causedBy?:string
    similarAssets?:SimilarAsset[]
  }
  accountId:string
  workId:string
  branch:string
  purpose:string
  state:string
  packageVersion:number
  inputs:Ref[]
  gaps:Ref[]
  references:Ref[]
  document:string
  ready:boolean
  styleReferences?:StyleReference[]
  outboundChecks:{ receipt:string; gaps:Ref[] }[]
}
const purposes:Record<string,string>={ routing:'任务分配', research:'研究与选材', production:'制作', review:'审核与独审', evaluation:'复盘', outbound:'对外发布' }
const fields:Record<string,string>={ positioning:'定位', productUse:'商品适用范围', visual:'视觉规则', voice:'声音规则', deliveryScope:'审核条件', handoff:'转人工条件', measurement:'度量窗口', feedbackMode:'采集方式', reconcile:'对账预算', audience:'受众',rules:'图文规则',examples:'本号案例',counterexamples:'反例',preferences:'偏好',delivery:'交付政策',limit:'交付上限' }
function post(data?:unknown) {
  return { method:'POST',headers:{ 'Content-Type':'application/json' },body:data===undefined?undefined:JSON.stringify(data) }
}

// A retry needs the command ID, not another copy of the text in the browser's storage keys.
const experienceCommands = new Map<string, string>()
function commandToken(pending:Map<string,string>,key:string,legacy?:string){
  let previous=pending.get(key)
  try {
    previous=previous ?? sessionStorage.getItem(key) ?? (legacy && sessionStorage.getItem(legacy)) ?? undefined
  } catch { /* Memory remains available to the current tab. */ }
  const commandId=previous || crypto.randomUUID()
  pending.set(key,commandId)
  try {
    sessionStorage.setItem(key,commandId)
    if(legacy && sessionStorage.getItem(legacy)===commandId)sessionStorage.removeItem(legacy)
  } catch { /* A denied or full session store must not generate a second command. */ }
  return { commandId, previous, forget: () => {
    if(pending.get(key)===commandId)pending.delete(key)
    try {
      for(const entry of [key,legacy]){
        if(entry && sessionStorage.getItem(entry)===commandId)sessionStorage.removeItem(entry)
      }
    } catch { /* An acknowledged request can still be recovered by its ID. */ }
  } }
}

async function submitExperience(url:string, body:object) {
  const digest=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(JSON.stringify([url,body])))
  const key='sm_experience_'+Array.from(new Uint8Array(digest)).join('-')
  const { commandId,forget }=commandToken(experienceCommands,key)
  try {
    await request(url,{ method:'POST',headers:{ 'Content-Type':'application/json' },body:JSON.stringify({ ...body,commandId }) })
    forget()
  } catch (e) {
    if(e instanceof ApiError && e.status<500 && e.status!==408){forget();throw e}
    throw new Error('操作结果待查，请刷新历史或按原内容重试',{ cause:e })
  }
}

function FragmentCopy({ detail,item }:{ detail:Manifest; item:Ref }) {
  const [message,setMessage]=useState('')
  const index=detail.references.filter(r=>r.kind==='fragment').findIndex(r=>r.key===item.key&&r.version===item.version)+1
  const token=['【取材',detail.accountId,detail.selection?.bindingGeneration,detail.manifestId,index].join(':')+'】'
  if(!index||detail.selection?.bindingGeneration==null)return null
  return <div>
    <button type="button" className="sm-btn sm-btn--ghost" onClick={async()=>{
      try{
        await navigator.clipboard.writeText(token)
        setMessage('已复制编号。粘贴到对话，发送后可逐条复核取用。')
      }catch{setMessage('请手动复制到对话：'+token)}
    }}>复制片段 v{item.version} 的对话引用</button>
    {message&&<p role="status">{message}</p>}
  </div>
}

export default function NodeContext({ account, fixedWork, onCreated }: {
  account:string
  fixedWork?:string
  onCreated?:(manifest:Manifest)=>void
}) {
  const base='/api/operating-accounts/'+account+'/node-context'
  const [msg,setMsg]=useState('')
  const [assets,setAssets]=useState<Asset[]>([])
  const [asset,setAsset]=useState('')
  const [inventory,setInventory]=useState<AssetDetail>()
  const [inventoryError,setInventoryError]=useState('')
  const [choices,setChoices]=useState<number[]>([])
  const [supportId,setSupportId]=useState('')
  const [supportFragments,setSupportFragments]=useState<Fragment[]>([])
  const [supportChoices,setSupportChoices]=useState<number[]>([])
  const [support,setSupport]=useState<Support[]>([])
  const [comparing,setComparing]=useState(false)
  const [comparisonScope,setComparisonScope]=useState('')
  const [supportNotice,setSupportNotice]=useState('')
  function chooseSupport(id:string){
    setSupportChoices([]);setSupportFragments([]);setSupportId(id)
  }
  function chooseAsset(id:string){
    setChoices([]);setInventory(undefined);setInventoryError('');setAsset(id)
    clearComparisons()
    setSupport(s=>s.filter(x=>x.assetId!==id))
    if(supportId===id)chooseSupport('')
  }
  function clearComparisons(){
    setComparing(false)
    setSupportNotice(support.some(item=>item.comparison)?'主素材或用途已更改，请重新选择相近素材。':'')
    setSupport(s=>s.filter(item=>!item.comparison))
  }
  useEffect(()=>{
    let live=true
    if(supportId)request<{ evidence:Fragment[] }>('/api/sku-library/assets/'+supportId)
      .then((r)=>{if(live)setSupportFragments(r.evidence)}).catch((e)=>{if(live)setMsg(String(e))})
    return ()=>{live=false}
  },[supportId,account])
  const [purpose,setPurpose]=useState(fixedWork ? 'production' : 'research')
  const [work,setWork]=useState(fixedWork ?? '')
  const [works,setWorks]=useState<WorkChoice[]>([])
  const [branch,setBranch]=useState('')
  const [knowledge,setKnowledge]=useState<Knowledge|null>(null)
  const usage=purpose==='production'||purpose==='outbound'?'production':'research'
  const source=knowledge?.accountId===account && inventory?.viewer===account &&
    inventory.generation===knowledge.bindingGeneration && inventory.asset.id===asset ? inventory : undefined
  const fragments=source?.evidence??[]
  const currentScope=source?.readable
    ? JSON.stringify([account,source.generation,asset,source.asset.version,source.accessVersion,purpose]) : ''
  const stale=support.some(item=>item.comparison) && comparisonScope!==currentScope
  function addSupport(item:Support){
    if(!item.assetId||item.assetId===asset||support.some(entry=>entry.assetId===item.assetId)){
      setSupportNotice('这件素材已在材料单中。')
      return
    }
    if(item.comparison){
      if(!currentScope||stale||item.comparison.usage!==usage){
        setSupportNotice('检索范围已变化，请重新选择相近素材。')
        return
      }
      setComparisonScope(currentScope)
    }
    setSupport([...support,item])
    if(supportId===item.assetId)chooseSupport('')
    setSupportNotice('已加入补充素材，生成材料单前可以移除。')
  }
  function addNeighbor(row:Neighbor){
    if(busy)return
    if(!row.comparison?.digest){
      setSupportNotice('缺少检索依据，请重新查找相近素材。')
      return
    }
    addSupport({ assetId:row.id,fragments:row.fragment==null?[]:[row.fragment],comparison:row.comparison })
  }
  const [refreshToken,setRefreshToken]=useState(0)
  const [flowId,setFlowId]=useState('')
  const [columns,setColumns]=useState<{ id:string;name:string }[]>([])
  const [columnError,setColumnError]=useState(false)
  useEffect(()=>{
    const controller=new AbortController()
    const { signal }=controller
    request<{ id:string;name:string }[]>(base+'/columns',{ signal }).then((rows)=>{
      if(!signal.aborted){setColumns(rows);setColumnError(false)}
    }).catch(()=>{if(!signal.aborted)setColumnError(true)})
    return ()=>controller.abort()
  },[base,refreshToken])
  const flowName=(id:string)=>columns.find(row=>row.id===id)?.name||'原栏目'
  const [query,setQuery]=useState('')
  const [memoryBudget,setBudget]=useState(12)
  const [memory,setMemory]=useState('')
  const [until,setUntil]=useState('')
  const quickStart=useRef('')
  const [items,setItems]=useState<Manifest[]>([])
  const [historySearch,setHistorySearch]=useState('')
  const [historyState,setHistoryState]=useState('')
  const workTitles=new Map(works.map(item=>[item.id,item.title]))
  const titleOfWork=(id:string)=>workTitles.get(id) || (/^[a-f\d-]{32,36}$/i.test(id)?'原工作':id)
  const assetNames=new Map<string,string>()
  const counts=new Map<string,number>()
  for(const a of assets)counts.set(a.name,(counts.get(a.name)??0)+1)
  for(const a of assets){
    const suffix=(counts.get(a.name)??0)>1?' · '+[a.batch,'素材 '+(assets.indexOf(a)+1)].filter(Boolean).join(' · '):''
    assetNames.set(a.id,a.name+suffix)
  }
  const history=items.filter(i=>(!fixedWork||i.workId===fixedWork)&&(!flowId||i.selection?.flowId===flowId))
  const matched=history.filter(i=>(!historyState||i.state===historyState)&&
    [i.workId,titleOfWork(i.workId),i.branch,i.manifestId,i.commandId,purposes[i.purpose],
      i.selection?.runId].some(v=>v?.toLowerCase().includes(historySearch.trim().toLowerCase())))
  const [detail,setDetail]=useState<Manifest|null>(null)
  const [busy,setBusy]=useState(false)
  const shownId=useRef('')
  const readVersion=useRef(0)
  const refreshVersion=useRef(0)
  const pendingCommands=useRef(new Map<string,string>())
  const load=useCallback(async()=>{
    const version=++refreshVersion.current
    const [rows,data]=await Promise.all([request<Manifest[]>(base),request<Knowledge>(base+'/memories')])
    if(version===refreshVersion.current){setKnowledge(data);setItems(rows)}
  },[base])

  useEffect(()=>{
    if (fixedWork) return
    let live=true
    request<{ works:WorkChoice[] }>('/api/marketing-signals')
      .then((data)=>{if(live)setWorks(data.works.filter(w=>w.account===account))})
      .catch(()=>{if(live)setMsg('暂时无法读取经营工作，可输入已知的工作编号')})
    return ()=>{live=false}
  },[account,fixedWork])

  useEffect(()=>{
    let live=true
    const version=++refreshVersion.current
    Promise.all([request<{ assets:Asset[] }>('/api/sku-library'),request<Manifest[]>(base),request<Knowledge>(base+'/memories')])
      .then(([catalog,rows,
        data])=>{if(live){if(version===refreshVersion.current){setKnowledge(data);setItems(rows)}setAssets(catalog.assets.filter(a=>
        !a.revoked))}})
      .catch((e)=>{if(live)setMsg(String(e))})
    return ()=>{live=false}
  },[base])
  useEffect(()=>{
    let live=true
    if(asset) request<AssetDetail>('/api/sku-library/assets/'+encodeURIComponent(asset))
      .then((data)=>{if(live)setInventory(data)})
      .catch((e)=>{if(live)setInventoryError(e instanceof Error?e.message:'素材读取失败，请重新选择。')})
    return ()=>{live=false}
  },[account,asset,refreshToken])
  async function act(fn:()=>Promise<void>) {
    setMsg('');setBusy(true)
    try { await fn(); await load() } catch(e) { setDetail(null);setMsg(e instanceof Error?e.message:String(e)) }
    finally {setBusy(false)}
  }
  const read=useCallback(async(id:string)=>{
    const seq=++readVersion.current
    shownId.current=id
    const result=await request<Manifest>(base+'/'+id)
    if(seq===readVersion.current)setDetail(result)
  },[base,setDetail])
  async function saveExperience(url:string,body:object,done?:()=>void) {
    await act(async()=>{
      await submitExperience(url,body)
      done?.()
      setDetail(null)
      localStorage.setItem('sm_material_rights_change',crypto.randomUUID())
      if(shownId.current)await read(shownId.current)
      setMsg('经验决定已保存，可展开记录核对')
    })
  }
  async function execute() {
    if(stale||busy)return
    const input={ workId:work.trim(),branch:branch.trim(),assetId:asset,fragments:choices,purpose,supportingAssets:support,
      query:query.trim(),memoryBudget,bindingGeneration:knowledge?.bindingGeneration,...(flowId?{ flowId }:{}) }
    const seq=++readVersion.current
    setMsg('');setBusy(true)
    try {
      const legacy='sm_pending_node:'+account+':'+JSON.stringify(input)
      const hashed=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(legacy))
      if(seq!==readVersion.current)return
      const key='sm_pending_node_v2:'+Array.from(new Uint8Array(hashed),n=>n.toString(16).padStart(2,'0')).join('')
      const { commandId,previous,forget }=commandToken(pendingCommands.current,key,legacy)
      let result:Manifest|null=null
      if(previous){
        try {
          result=await request<Manifest|null>(base+'/requests/'+encodeURIComponent(previous)+
            '?bindingGeneration='+input.bindingGeneration)
        } catch (error) {
          throw new Error('暂时无法核对原材料单。请恢复连接并确认当前账号后重试。',{ cause:error })
        }
        if(seq!==readVersion.current)return
        if(result===null){
          // The operator explicitly retried. Keep the ID in case the first write arrives late.
          setMsg('未找到已完成的清单，正按原编号继续。')
        }
      }
      if(result===null){
        try {
          result=await request<Manifest>(base,post({ ...input,commandId }))
        } catch (error) {
          if(error instanceof ApiError&&error.status<500&&error.status!==408){
            forget()
            throw error
          }
          throw new Error('材料单暂无法确认。请用原输入查回，或从下方恢复已有清单。',{ cause:error })
        }
      }
      if(seq!==readVersion.current)return
      if(!result?.manifestId || result.commandId!==commandId || result.accountId!==account ||
          result.branch!==input.branch || result.purpose!==purpose || result.workId!==input.workId ||
          (result.selection?.flowId||'')!==flowId||result.selection?.bindingGeneration!==input.bindingGeneration){
        throw new Error('清单与原操作或账号不一致，请核对材料记录。')
      }
      shownId.current=result.manifestId;setDetail(result)
      if(result.accountId===account && result.workId===fixedWork)onCreated?.(result)
      forget()
      if(previous)setMsg('已查回原材料单。')
      await load().catch(()=>{
        setMsg('本次清单已保存。暂时无法刷新历史记录，请稍后刷新。')
      })
    } catch (error) {
      if(seq===readVersion.current)setMsg(error instanceof Error?error.message:String(error))
    } finally {
      setBusy(false)
    }
  }
  useEffect(()=>{
    function invalidate() {
      ++readVersion.current;setDetail(null)
      if(document.visibilityState==='hidden')return
      setChoices([]);setInventory(undefined);setInventoryError('');setRefreshToken(n=>n+1)
      void load().catch((e)=>{setKnowledge(null);setMsg(String(e))})
      if(shownId.current)void read(shownId.current).catch(e=>setMsg(String(e)))
    }
    function storage(event:StorageEvent){if(event.key==='sm_material_rights_change')invalidate()}
    const stopBinding = onAccountBindingChange((changed)=>{if(changed===account){setKnowledge(null);invalidate()}})
    const stopSelection = onAccountSelectionChange(()=>{++refreshVersion.current;setKnowledge(null);setItems([]);invalidate()})
    window.addEventListener('storage',storage);window.addEventListener('focus',invalidate)
    window.addEventListener('pageshow',invalidate);document.addEventListener('visibilitychange',invalidate)
    return ()=>{stopSelection();stopBinding();window.removeEventListener('storage',storage);window.removeEventListener('focus',invalidate)
      window.removeEventListener('pageshow',invalidate);document.removeEventListener('visibilitychange',invalidate)}
  },[account,load,read])
  return <section className="node-workspace" aria-label="制作素材与参考资料">
    <h3>制作素材与参考资料</h3>
    <fieldset disabled={busy}>
      <div className="node-fields">
        {(columns.length>0||flowId)&&<label>所属栏目 <select value={flowId} onChange={(e)=>{
          ++readVersion.current
          setFlowId(e.target.value);setDetail(null);shownId.current='';setHistorySearch('');setHistoryState('')
          setQuery('');setMemory('');setUntil('');quickStart.current=''
          chooseAsset('');chooseSupport('');setSupport([]);setSupportNotice('');setMsg('')
          if(!fixedWork)setWork('')
          setBranch('')
        }}>
          <option value="">仅账号通用经验</option>
          {columns.map((c,i)=><option key={c.id} value={c.id}>{c.name}
            {columns.some(o=>o.id!==c.id&&o.name===c.name)&&' · 栏目 '+(i+1)}
          </option>)}
        </select></label>}
        {columnError&&<p role="alert">暂时无法读取栏目，请刷新后重试。</p>}
        {!fixedWork && works.length>0 && <label>选择本号工作 <select value={works.some(w=>w.id===work)?work:''}
          onChange={e=>setWork(e.target.value)}>
          <option value="">选择已分配的工作或手动填写</option>
          {works.map(w=><option key={w.id} value={w.id}>{workLabel(w)}</option>)}
        </select></label>}
        {!fixedWork && !workTitles.has(work) && <label>经营工作编号 <input value={work} placeholder="或填写已有工作编号" onChange={e=>setWork(e.target.value)}/></label>}
        <label>作品分支 <input value={branch} onChange={e=>setBranch(e.target.value)} placeholder="如 公众号长文"/></label>{' '}
        <label>材料用途 <select value={purpose} onChange={(e)=>{clearComparisons();setPurpose(e.target.value)}}>
          {Object.entries(purposes).map(([v,label])=><option key={v} value={v}>{label}</option>)}
        </select></label>{' '}
      </div>
      {fixedWork && <p>在本机成稿请选择「制作」。需要交付时请选择「对外发布」并核对授权。</p>}
      <label>主素材 <select value={asset} onChange={e=>chooseAsset(e.target.value)}>
        <option value="">选择已登记素材</option>
        {assets.map(a=><option key={a.id} value={a.id}>{assetNames.get(a.id)} · {a.sku} / {a.variant}</option>)}
      </select></label>
      {asset && inventoryError && <p role="alert">{inventoryError}</p>}
      {asset && !inventory && !inventoryError && <p role="status">正在读取素材和标注…</p>}
      {asset && inventory && knowledge && !source && <p role="alert">素材不属于当前账号或授权已变化，请重新选择。</p>}
      {fragments.map(f=><p key={f.version}><label><input type="checkbox" checked={choices.includes(f.version)}
        onChange={e=>setChoices(prev=>e.target.checked?[...prev,f.version]:prev.filter(v=>v!==f.version))}/>
        片段 v{f.version} · {f.kind} · {f.coverage}</label>{' '}
      <button type="button" className="sm-btn" onClick={()=>act(async()=>{
        await request('/api/sku-library/assets/'+asset+'/evidence/'+f.version+'/revoke',post())
        localStorage.setItem('sm_material_rights_change',crypto.randomUUID())
        setChoices([]);setInventory(undefined);setRefreshToken(n=>n+1); if(detail) await read(detail.manifestId)
        setMsg('已撤回此片段授权')
      })}>撤回片段 v{f.version}</button></p>)}
      <details onToggle={(event)=>{
        if(event.target===event.currentTarget&&!event.currentTarget.open)setComparing(false)
      }}><summary>补充素材与访谈片段{support.length>0&&' · 已选 '+support.length+' 件'}</summary>
        <label>补充素材 <select value={supportId} onChange={e=>chooseSupport(e.target.value)}>
          <option value="">选择获准素材</option>{assets.filter(a=>a.id!==asset&&!support.some(x=>x.assetId===a.id)).map(a=>
            <option key={a.id} value={a.id}>{assetNames.get(a.id)} · {a.variant}</option>)}</select></label>
        {supportFragments.map(f=><p key={f.version}><label><input type="checkbox" checked={supportChoices.includes(f.version)}
          onChange={e=>setSupportChoices(old=>e.target.checked?[...old,f.version]:old.filter(n=>n!==f.version))}/>
          补充片段 v{f.version} · {f.kind} · {f.coverage}</label></p>)}
        <button type="button" className="sm-btn" disabled={!supportId} onClick={()=>addSupport({ assetId:supportId,fragments:supportChoices })}>加入材料单</button>
        <button type="button" className="sm-btn" aria-expanded={comparing} disabled={!source}
          onClick={()=>setComparing(!comparing)}>{comparing?'收起相近素材':'查找相近素材'}</button>
        {!asset&&<p>先选择主素材，再查找相近素材。</p>}
        {comparing&&source&&<AssetNeighbors detail={source} key={purpose}
          fragment={choices.length===1?choices[0]:undefined} busy={busy||stale}
          purpose={usage} actionLabel="加入补充素材" onOpen={addNeighbor}/>}
        {supportNotice&&<p role="status">{supportNotice}</p>}
        {support.map(x=><p key={x.assetId} className="node-support-item">{assetNames.get(x.assetId)??'原素材待核对'} · {x.fragments.length?'片段 v'+x.fragments.join('、v'):'仅素材信息'}{' '}
          {x.comparison&&(x.comparison.mode==='picture'?' · 画面相近 ':' · 标注相近 ')}
          <button type="button" className="sm-btn sm-btn--ghost" onClick={()=>{
            setSupport(s=>s.filter(a=>a.assetId!==x.assetId));setSupportNotice('')
          }}>移除</button></p>)}
      </details>
      {stale&&<p role="alert">相近素材的权限或版本尚未核实，请等待刷新，或在补充素材中移除后重选。</p>}
      {purpose!=='outbound'&&<p className="node-fields">
        <label>检索案例、方法与主素材片段 <input value={query} onChange={e=>setQuery(e.target.value)} maxLength={240} placeholder="多个关键词用空格分隔"/></label>{' '}
        <label>经验上限 <input type="number" min={0} max={50} value={memoryBudget} onChange={e=>setBudget(Number(e.target.value))}/></label>
      </p>}
      {knowledge&&<NodeExperience key={account+':'+knowledge.bindingGeneration+':'+flowId} base={base}
        flowId={flowId} data={{ ...knowledge,records:knowledge.records.filter(r=>!r.flowId||r.flowId===flowId) }}
        work={work} branch={branch} asset={asset} fragments={fragments.map(f=>f.version)} save={saveExperience}
        open={id=>void act(()=>read(id))}/>}
      <p><button type="button" className="sm-btn sm-btn--primary" disabled={!knowledge||!work.trim()||!branch.trim()||!asset||stale}
        onClick={()=>void execute()}>生成材料单</button></p>
      <details><summary>{flowId?'本栏目限时反例':'本号限时反例'}</summary>
        <label>反例内容 <textarea value={memory} onChange={e=>setMemory(e.target.value)}/></label>{' '}
        <label>有效至 <input type="datetime-local" value={until} onChange={e=>setUntil(e.target.value)}/></label>{' '}
        <button type="button" className="sm-btn" disabled={!knowledge||!memory.trim()||!until} onClick={()=>act(async()=>{
          quickStart.current ||= new Date().toISOString()
          await submitExperience(base+'/memories',{ text:memory,start:quickStart.current,end:new Date(until).toISOString(),
            bindingGeneration:knowledge?.bindingGeneration,...(flowId?{ flowId }:{}) })
          quickStart.current='';setMemory('');setMsg('反例已保存')
        })}>保存限时反例</button>
      </details>
      <div className="node-log-head"><h3>材料记录 · {history.length}</h3>
        <button type="button" className="sm-btn" onClick={()=>act(async()=>{if(detail)await read(detail.manifestId)})}>刷新材料记录</button>
      </div>
      {(history.length>3||historySearch||historyState)&&<div className="node-find">
        <input type="search" aria-label="搜索材料记录" placeholder="工作、分支、用途或编号" value={historySearch} onChange={e=>setHistorySearch(e.target.value)}/>
        <select aria-label="材料记录状态" value={historyState} onChange={e=>setHistoryState(e.target.value)}>
          <option value="">全部状态</option>{['在制','待复核','历史'].map(value=><option key={value}>{value}</option>)}
        </select>
      </div>}
      {!matched.length&&<p role="status">{history.length?'没有匹配的记录':'还没有材料记录'}</p>}
      <div className="node-history">{matched.map(i=><button className="node-result" type="button" key={i.manifestId}
        aria-pressed={i.manifestId===detail?.manifestId} aria-label={'恢复 '+i.branch} onClick={()=>act(()=>read(i.manifestId))}>
        <span>{i.branch} · {purposes[i.purpose]}<small>{titleOfWork(i.workId)} · 账号包 v{i.packageVersion}</small></span>
        <small>{i.state}</small>
      </button>)}</div>
      {detail&&<article aria-label="实际读取清单" style={{ overflowWrap:'anywhere' }}>
        <h4>{detail.branch} · {purposes[detail.purpose]} · {detail.state}</h4>
        {detail.selection?.flowId&&<p>栏目 · {flowName(detail.selection.flowId)}</p>}
        {detail.selection?.causedBy==='chat_fragment'&&<p>来自对话中的单独选材</p>}
        <details><summary>账号包 v{detail.packageVersion} · {purposes[detail.purpose]} · 归属与编号</summary>
          <p>账号 {detail.accountId}</p><p>工作 {detail.workId}</p><p>清单 {detail.manifestId}</p></details>
        {detail.selection?.accessCheckAt&&<details>
          <summary>取用与略过 · 已读 {detail.inputs.length} 项，略过 {detail.selection.omitted.length} 项</summary>
          <p>已核对授权 · {localMoment(detail.selection.accessCheckAt*1000)} · 经验上限 {
            detail.selection.memoryBudget}</p>
          <details><summary>筛选依据与编号</summary><p>{detail.selection.rankingPolicy} · 操作 {detail.commandId}</p>
            {detail.selection.runId&&
            <p>运行 {detail.selection.runId} · 步骤 {detail.selection.stepId} · 计划 v{detail.selection.planRevision} · {
              detail.selection.causedBy} · 原清单 {detail.selection.parentManifest}</p>}
          </details>
          {detail.selection.omitted.map((r,i)=><p key={i}>{fields[r.field]??'参考资料'} v{r.version} · {r.reason}</p>)}
        </details>}
        {!!detail.selection?.similarAssets?.length&&<section className="node-similar" aria-label="相近素材检索依据">
          <h4>相近素材检索依据</h4>
          {detail.selection.similarAssets.map(row=><div key={row.assetId}>
            <span>{row.mode==='picture'?'画面相近':'标注相近'} · {purposes[row.usage]}</span>
            <dl>
              <dt>主素材</dt><dd>{assetNames.get(row.sourceAsset)??'原件待核对'}{row.sourceFragment!=null&&' · 标注 v'+row.sourceFragment}</dd>
              <dt>补充素材</dt><dd>{assetNames.get(row.assetId)??'原件待核对'}{row.fragment!=null&&' · 标注 v'+row.fragment}</dd>
            </dl>
            <details><summary>比较方法与编号</summary><p>{row.method}</p><p>主素材 {row.sourceAsset}</p><p>补充素材 {row.assetId}</p></details>
          </div>)}
        </section>}
        <dl className="node-read-list">{detail.inputs.map((r,i)=><div key={i}><dt>{fields[r.field]??r.field}
          <small>v{r.version} · {r.appliesTo||(r.owner===account?'本号':r.owner)}</small></dt><dd>{r.value}
          {r.kind==='fragment'&&detail.selection&&<FragmentCopy key={detail.manifestId+r.key+r.version} detail={detail} item={r}/>}</dd></div>)}</dl>
        {detail.styleReferences?.map(ref=><StylePreview key={JSON.stringify(ref)} account={account} reference={ref}/>)}
        {detail.gaps.map((r,i)=><p key={i}>待复核 · {fields[r.field]??r.field}{r.version!=null&&' v'+r.version} · {r.reason}</p>)}
        <details><summary>引用的原始资料</summary>{detail.references.map((r,i)=><div key={i}>
          <p>{assetNames.get(r.key)??fields[r.field]??'参考资料 '+(i+1)} · v{r.version}
            {r.seconds&&' · 秒 '+r.seconds.join('–')}{r.region&&' · 区域 '+r.region.join('、')}
            {r.validUntil&&' · 有效至 '+localMoment(r.validUntil*1000)}</p><details><summary>原件编号与摘要</summary><code>{r.key} · {r.digest}</code></details></div>)}</details>
        {detail.document&&<details><summary>查看本步输入原文</summary><pre style={{ whiteSpace:'pre-wrap' }}>{detail.document}</pre></details>}
        <button className="sm-btn" type="button" onClick={()=>act(async()=>{const r=await request<Manifest>(base+'/'+detail.manifestId+'/outbound-check',post());setDetail(r);setMsg(r.ready?'已通过发布授权检查':'发布授权未通过，请核对材料')})}>检查发布授权</button>{' '}
        <button className="sm-btn" type="button" disabled={!detail.ready||detail.state==='历史'} onClick={()=>act(async()=>{
          await request(base+'/'+detail.manifestId+'/finish',post());await read(detail.manifestId)
        })}>归档材料单</button>
        {detail.outboundChecks.length>0&&<p>发布授权检查 {detail.outboundChecks.length} 次</p>}
      </article>}
    </fieldset>
    {msg&&<p role="status">{msg}</p>}
  </section>
}
