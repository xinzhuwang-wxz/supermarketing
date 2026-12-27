import { useState, type FormEvent } from 'react'
import { localStamp } from './signalView'

const kinds = { sample:'样品', person:'人员', place:'场地', equipment:'设备', prop:'道具' }
const states = { pending:'待确认', available:'已确认', disabled:'停用', expired:'已过期' }
type Kind = keyof typeof kinds
type Version = {
  id:string
  revision:number
  name:string
  kind:Kind
  capacity:number
  owner:string
  location:string
  source:string
  state:Exclude<keyof typeof states,'expired'>
  conditions:string
  recordedAt:string
  sku:string
  variant:string
  start:string|null
  end:string|null
}
export type Held = Version & { quantity:number; current:number }
export type Resource = Version & {
  availability:keyof typeof states
  history:Version[]
  reservations:{ start:string; end:string; quantity:number; shot:string; revision:number }[]
}

function inputTime(value?:string|null) {
  if (!value) return ''
  const date = new Date(value)
  return new Date(date.getTime()-date.getTimezoneOffset()*60000).toISOString().slice(0,16)
}

export function ResourceDirectory({ rows, variants, busy, save, focus }:{
  rows:Resource[]
  variants:Map<string,string>
  busy:boolean
  save:(path:string, body:object)=>Promise<boolean>
  focus:(shot:string)=>void
}) {
  const [query,setQuery]=useState('')
  const filtered=rows.filter(r=>[r.name,r.location,r.owner,kinds[r.kind],r.sku,r.variant]
    .some(value=>value?.toLowerCase().includes(query.trim().toLowerCase())))
  const [edit,setEdit] = useState<Version|null>()
  const [kind,setKind] = useState<Kind>('sample')
  const [state,setState] = useState<Version['state']>('pending')
  function start(row:Version|null) {
    setEdit(row)
    setKind(row?.kind || 'sample')
    setState(row?.state || 'pending')
  }
  async function submit(e:FormEvent<HTMLFormElement>) {
    e.preventDefault()
    const data = Object.fromEntries(new FormData(e.currentTarget)) as Record<string,string>
    const [sku,variant] = JSON.parse(data.product || '["",""]')
    const stamp = (s:string)=>s ? new Date(s).toISOString() : null
    const saved = await save('/api/capture/resources',{ id:edit?.id,revision:edit?.revision ?? 0,kind,state,sku,variant,
      name:data.name,owner:data.owner,location:data.location,source:data.source,conditions:data.conditions,
      start:stamp(data.start),end:stamp(data.end),capacity:Number(data.capacity) })
    if (saved) {setEdit(undefined);setQuery('')}
  }
  return <details className="library-form-panel">
    <summary>拍摄资源目录 · 已登记 {rows.length} 项</summary>
    <p>资源在工作区共享。可用条件变更后，原预约继续占用，需重新核对。</p>
    {rows.length>0&&edit===undefined&&<label>查找资源
      <input type="search" placeholder="名称、负责人、地点或商品" value={query} onChange={e=>setQuery(e.target.value)}/>
    </label>}
    {edit===undefined ? <button className="sm-btn" onClick={()=>start(null)}>登记资源</button> :
      <form className="sku-form" key={edit?.id || 'new'} onSubmit={e=>void submit(e)}>
        <label>资源类型<select disabled={!!edit} value={kind} onChange={e=>setKind(e.target.value as Kind)}>
          {Object.entries(kinds).map(([k,v])=><option value={k} key={k}>{v}</option>)}</select></label>
        <label>资源名称或样品编号<input required readOnly={!!edit} name="name" defaultValue={edit?.name}/></label>
        <label>商品规格<select name="product" required={kind==='sample'} defaultValue={edit?.sku?JSON.stringify([edit.sku,edit.variant]):''}>
          <option value="">{kind==='sample'?'请选择实物对应的变体':'不限商品'}</option>
          {Array.from(variants,([k,v])=><option key={k} value={k}>{v}</option>)}</select></label>
        <label>保管人或负责人<input required name="owner" defaultValue={edit?.owner}/></label>
        <label>所在位置<input required name="location" defaultValue={edit?.location}/></label>
        <label>确认人及信息来源<input required name="source" defaultValue={edit?.source}/></label>
        <label>使用条件<input name="conditions" defaultValue={edit?.conditions}/></label>
        <h3>可用时间与数量</h3>
        <label>可用状态<select value={state} onChange={e=>setState(e.target.value as Version['state'])}>
          {(['pending','available','disabled'] as const).map(k=><option value={k} key={k}>{states[k]}</option>)}</select></label>
        <label>同时可用数量<input required type="number" min={1} max={10000} name="capacity" defaultValue={edit?.capacity || 1}/></label>
        <label>可用开始<input required={state==='available'} type="datetime-local" name="start" defaultValue={inputTime(edit?.start)}/></label>
        <label>有效至<input required={state==='available'} type="datetime-local" name="end" defaultValue={inputTime(edit?.end)}/></label>
        <div className="sm-actions">
          <button disabled={busy} className="sm-btn sm-btn--primary">{edit?'保存资源修订':'保存资源'}</button>
          <button disabled={busy} type="button" className="sm-btn" onClick={()=>setEdit(undefined)}>返回目录</button></div>
      </form>}
    {edit===undefined&&query&&!filtered.length&&<p role="status">没有匹配资源。请更换关键词。</p>}
    {edit===undefined&&filtered.map(row=><details key={row.id} className="capture-return">
      <summary>{kinds[row.kind]} · {row.name} · {states[row.availability]} · 容量 {row.capacity} · {row.reservations.length} 项预约</summary>
      <p>v{row.revision} · {row.owner} · {row.location} · {row.sku} {row.variant} · {row.conditions || '未补充使用条件'}</p>
      <p>{localStamp(row.start)} 至 {localStamp(row.end)} · {row.source} · 登记于 {localStamp(row.recordedAt)}</p>
      {row.reservations.map(r=><p key={r.shot}>
        {localStamp(r.start)} 至 {localStamp(r.end)} · 占用 {r.quantity} · {r.revision!==row.revision && '条件变化，待复核'}
        <button type="button" className="sm-btn" onClick={()=>focus(r.shot)}>查看预约镜头</button>
      </p>)}
      <button className="sm-btn" disabled={busy || edit!==undefined} onClick={()=>start(row)}>更新可用条件</button>
      {!!row.history.length&&<details><summary>历史条件 · {row.history.length} 次</summary>
        {row.history.map(h=><p key={h.revision}>v{h.revision} · {states[h.state]} · {h.owner} · {h.location} · {h.source} ·
          {localStamp(h.start)} 至 {localStamp(h.end)} · 容量 {h.capacity} · {h.conditions}</p>)}</details>}
    </details>)}
  </details>
}

export function ResourceChoices({ rows,held,sku,variant,defaults }:{
  rows:Resource[]
  held:Held[]
  sku:string
  variant:string
  defaults:Record<string,string>
}) {
  const [selected,setSelected] = useState<string[]>(()=>held.map(h=>h.id))
  const usable = rows.filter(r=>r.availability==='available' && (!r.sku || (r.sku===sku && r.variant===variant)))
  return <>{(Object.keys(kinds) as Kind[]).map((kind)=>{
    const choices = usable.filter(r=>r.kind===kind)
    const chosen = choices.find(r=>selected.includes(r.id))
    const optional = kind==='equipment' || kind==='prop'
    if (!choices.length && optional) return null
    return <fieldset key={kind}><legend>{kinds[kind]}</legend>
      {choices.length>0 && <label>已确认的{kinds[kind]}
        <select name="instance" value={chosen?.id || ''} onChange={(e)=>{
          setSelected([...selected.filter(id=>!rows.some(r=>r.id===id && r.kind===kind)),e.target.value])
        }}>
          <option value="">{optional?'本次不用':'临时登记'}</option>
          {choices.map(c=><option key={c.id} value={c.id}>
            {c.name}{c.location!==c.name&&' · '+c.location} · 容量 {c.capacity}</option>)}
        </select></label>}
      {chosen ? <>
        <p>{localStamp(chosen.start)} 至 {localStamp(chosen.end)} · {chosen.conditions || chosen.source}</p>
        <label>占用数量<input type="number" required min={1} max={chosen.capacity} name={'units-'+chosen.id}
          key={chosen.id} defaultValue={held.find(h=>h.id===chosen.id)?.quantity || 1}/></label>
      </> : !optional && <label>{({ sample:'样品实物编号',person:'拍摄人员',place:'场地' })[kind]}
        <input name={kind} defaultValue={defaults[kind]}/></label>}
    </fieldset>
  })}</>
}
