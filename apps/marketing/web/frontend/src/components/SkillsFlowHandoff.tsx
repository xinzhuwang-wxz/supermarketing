import { useEffect, useRef, useState } from 'react'
import { ApiError, request } from '../lib/api'
import { onEditorialRevocation } from '../lib/editorial'
import type { DraftOwner } from '../lib/skillsFlowDrafts'

type Copy = { title:string; body:string }
type Choice = { title:string; manuscriptId:string; variantId:string; revision:number; selection:string; platform:string }
type Receipt = { requestId:string; revision:number; status:string }
type Current = Copy & { revision:number; originalTitle:string; originalBody:string; receipts:Receipt[] }
type Sample = Copy & { preview:string; change:Record<string,unknown>; conflict:boolean }
const post = <T,>(url:string, body:unknown) => request<T>(url,{
  method:'POST',headers:{ 'Content-Type':'application/json' },body:JSON.stringify(body),
})
function outcome(r:Receipt){
  return 'v'+r.revision+' · '+(r.status==='conflict'?'有冲突，请在工作室裁决':r.status==='unchanged'?'内容未变':'已写回，待人工复审')
}

export default function SkillsFlowHandoff({ owner }:{ owner:DraftOwner }) {
  const base='/api/skills-flow/handoff'
  const query='?accountId='+encodeURIComponent(owner.accountId)+(owner.generation===null?'':'&generation='+owner.generation)
  const [choices,setChoices]=useState<Choice[]>()
  const [selected,select]=useState<Choice>()
  const [current,setCurrent]=useState<Current>()
  const [sample,preview]=useState<Sample>()
  const [source,setSource]=useState('')
  const [editing,setEditing]=useState(false)
  const [title,setTitle]=useState('')
  const [body,setBody]=useState('')
  const [message,tell]=useState('')
  const [error,warn]=useState('')
  const [busy,setBusy]=useState(false)
  const [pending,setPending]=useState('')
  const [revision,reload]=useState(0)
  const active = useRef('')
  const epoch = useRef(0)
  useEffect(() => onEditorialRevocation((id) => {
    if (active.current !== id) {
      setChoices(rows => rows?.filter(row => row.variantId !== id))
      if (!active.current) reload(n => n + 1)
      return
    }
    reset()
    tell('')
    warn('此稿授权已撤销，已清除本次接手内容。')
  }), [])
  useEffect(()=>{
    const controller=new AbortController()
    request<Choice[]>(base+query,{ signal:controller.signal }).then((rows)=>{
      if(!controller.signal.aborted)setChoices(rows)
    }).catch((e)=>{if(!controller.signal.aborted)warn(e.message)})
    return ()=>controller.abort()
  },[query,revision])
  const target=selected && { manuscriptId:selected.manuscriptId,variantId:selected.variantId,selection:selected.selection }
  function reset(){
    epoch.current++
    active.current = ''
    setBusy(false)
    select(undefined);setCurrent(undefined);preview(undefined);setPending('');setSource('');setBody('');setTitle('')
    setChoices(undefined);reload(n=>n+1)
  }
  async function act(task:()=>Promise<void>){
    if(busy)return
    const sequence = epoch.current
    setBusy(true);warn('');tell('')
    try { await task() }
    catch(e){
      if(sequence !== epoch.current)return
      if(e instanceof ApiError && [403,404,409].includes(e.status))reset()
      warn((e as Error).message)
    } finally {if(sequence === epoch.current)setBusy(false)}
  }
  async function read(row:Choice){
    const sequence = epoch.current
    active.current = row.variantId
    const { manuscriptId,variantId,selection }=row
    const data=await post<Current>(base+'/read'+query,{ manuscriptId,variantId,selection })
    if(sequence !== epoch.current)return
    if(pending){
      const found=data.receipts.find(r=>r.requestId===pending)
      if(!found){tell('暂未查到回执。可继续查回或按原编号重试。');return}
      tell('已查回原操作 · '+outcome(found));setPending('')
    }
    select(row);setCurrent(data);setTitle(data.title);setBody(data.body);setSource('')
    preview(undefined)
  }
  async function rehearse(){
    if(!current)return
    const sequence = epoch.current
    const change={ requestId:'canvas-'+crypto.randomUUID(),baseRevision:current.revision,
      ...(editing?{ title,body }:{ source:source.trim() }) }
    const data=await post<Omit<Sample,'change'>>(base+'/change'+query,{ ...target,change })
    if(sequence === epoch.current)preview({ ...data,change })
  }
  async function save(){
    if(!sample || !selected)return
    const sequence = epoch.current
    const id=String(sample.change.requestId)
    setPending(id)
    const data=await post<{ receipt:Receipt }>(base+'/change'+query,{ ...target,change:sample.change,preview:sample.preview })
    if(sequence !== epoch.current)return
    setPending('');preview(undefined)
    tell(outcome(data.receipt))
    await read(selected)
  }
  const blocked=busy||!!pending
  return <div className="sf-columns">
    <section className="sf-side">
      <div className="sf-row"><h3>接手已有稿件</h3>
        <button type="button" className="btn btn-sm" disabled={blocked} onClick={()=>{reset();warn('');tell('')}}>刷新授权列表</button>
      </div>
      <p>只显示当前账号在此浏览器授权的单稿。改动直接交回工作室，不会加入流程模板或自动发布。</p>
      {error && <p role="alert">{error}</p>}
      {message && <p role="status">{message}</p>}
      {!choices && !error && <p>正在核对授权…</p>}
      {choices?.length===0 && <p>请先到<a href="#/manuscripts">稿件工作室</a>打开平台稿，在“协作改稿”中授权 Agent 改稿。</p>}
      {!!choices?.length && <label>已授权稿件<select disabled={blocked} value={selected?.selection||''}
        onChange={(e)=>{
          const row=choices.find(c=>c.selection===e.target.value)
          if(row){setCurrent(undefined);select(undefined);preview(undefined);void act(()=>read(row))}
        }}>
        <option value="" disabled>选择要接手的平台稿</option>
        {choices.map((c,i)=><option key={c.selection} value={c.selection}>
          {i+1}. {c.title||'未命名'} · v{selected===c&&current?current.revision:c.revision}</option>)}
      </select></label>}
      {selected && current && <>
        <a href={'#/manuscripts/'+selected.manuscriptId+'/'+selected.variantId}>回工作室审核或处理冲突</a>
        <h3>平台稿 v{current.revision} · {current.title}</h3>
        <p style={{ whiteSpace:'pre-wrap' }}>{current.body}</p>
        <details><summary>查看原稿 · {current.originalTitle}</summary><p style={{ whiteSpace:'pre-wrap' }}>{current.originalBody}</p></details>
        {current.receipts.length>0 && <details><summary>本次授权的画布操作 · {current.receipts.length}</summary>
          {current.receipts.map(r=><p key={r.requestId}>{outcome(r)} · {r.requestId}</p>)}
        </details>}
      </>}
    </section>
    {current && selected && <section className="sf-side">
      <div className="sf-row sf-segment">{['补来源','修改标题和正文'].map((label,i)=>
        <button key={label} className="sf-tab" disabled={blocked} aria-pressed={editing===!!i}
          onClick={()=>{setEditing(!!i);preview(undefined);tell('')}}>{label}</button>)}</div>
      {editing ? <>
        <label>新标题<textarea rows={2} maxLength={1000} value={title} disabled={blocked}
          onChange={(e)=>{setTitle(e.target.value);preview(undefined)}}/></label>
        <label>新正文<textarea rows={8} maxLength={100000} value={body} disabled={blocked}
          onChange={(e)=>{setBody(e.target.value);preview(undefined)}}/></label>
      </> : <label>首段后补出处<input type="url" placeholder="https://" value={source} maxLength={4096} disabled={blocked}
        onChange={(e)=>{setSource(e.target.value);preview(undefined)}}/></label>}
      <button className="btn btn-sm btn-primary" disabled={blocked || (editing?title===current.title&&body===current.body:!source.trim())}
        onClick={()=>void act(rehearse)}>试运行改稿</button>
      {sample && <>
        <h3>试运行 · 尚未写入</h3>
        {sample.conflict && <p>当前存在锁定或冲突。提交后请回工作室裁决。</p>}
        <strong>{sample.title}</strong><p style={{ whiteSpace:'pre-wrap' }}>{sample.body}</p>
        {pending && <><p role="status">提交结果待确认，请先查回原操作</p>
          <button className="btn btn-sm" disabled={busy} onClick={()=>void act(()=>read(selected))}>查回改稿结果</button></>}
        <button className="btn btn-sm btn-primary" disabled={busy} onClick={()=>void act(save)}>
          {pending?'按原操作重试':'提交改稿，交由人工复审'}</button>
      </>}
    </section>}
  </div>
}
