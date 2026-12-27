import { useState } from 'react'
import { request, sendSignal, type TrendGroup, type Idea } from '../lib/api'
import { useWorkspaceScope } from '../lib/workspaceScope'
import { openSavedIdea } from './discovery'
import { localStamp } from './signalView'
import './ResearchSamples.css'

type Research = {
  discovery?:string
  question:string
  event:string
  window:string
  kind:string
  access:string
  fetched:string
  skip:boolean
  reason:string
  opening:string
  shots:string
  action:string
  metrics:string
}
type Evidence = {
  paragraphs?:number[]
  revision:number
  evidence:string
  sourceDescription:string
  observed:string
  received:string
  research:Research
  gap:string
}
type Sample = { id:string; revisions:Evidence[] }
const last = (row:Sample) => row.revisions[row.revisions.length-1]
const groupKey = (r:Research) => JSON.stringify([r.question,r.event,r.window])
const canUse = (r:Pick<Research,'access'|'skip'>) => ['原文','摘录'].includes(r.access) && !r.skip
const state = (r:Research) => r.skip ? '跳过' : canUse(r) ? '采用' : '待补'
const timeInput = (value?:string) => {
  const date=value ? new Date(value) : new Date()
  if (!Number.isFinite(date.valueOf())) return ''
  return new Date(date.valueOf()-date.getTimezoneOffset()*60000).toISOString().slice(0,19)
}
const stages:Record<string,string> = {
  原文:'已取得原文', 摘录:'仅取得摘录', 仅线索:'仅发现标题', 详情受限:'未取得正文', 空结果:'本次未发现内容',
}

export default function ResearchSamples({ groups=[],text='' }:{ groups?:TrendGroup[];text?:string }) {
  const scope=useWorkspaceScope()
  const split=scope.lastIndexOf('_')
  const owner=scope==='local'?{}:{ accountId:scope.slice(0,split),bindingGeneration:Number(scope.slice(split+1)) }
  const [open,setOpen]=useState(false)
  const [busy,setBusy]=useState(false)
  const [error,setError]=useState('')
  const [notice,setNotice]=useState('')
  const [rows,setRows]=useState<Sample[]>([])
  const [selected,setSelected]=useState('')
  const [editing,setEditing]=useState<Evidence>()
  const [round,setRound]=useState<Research>()
  const [source,setSource]=useState('')
  const [kind,setKind]=useState('报道')
  const [access,setAccess]=useState('原文')
  const [skip,setSkip]=useState(false)
  const [version,setVersion]=useState(0)
  const [saved,setSaved]=useState('')
  const [omitted,setOmitted]=useState<string[]>([])
  const collections=new Map(rows.map(row=>[groupKey(last(row).research),last(row).research]))
  const current=collections.get(selected)
  const samples=rows.filter(row=>groupKey(last(row).research)===selected)
  const included=samples.filter(row=>!omitted.includes(row.id))
  const occurrences=new Map<string,number>()
  for(const row of samples){
    const ev=last(row)
    if(canUse(ev.research))occurrences.set(ev.evidence,(occurrences.get(ev.evidence)||0)+1)
  }
  const items=groups.filter(g=>g.ok&&!g.stale).flatMap(g=>g.items.map(item=>({
    id:JSON.stringify([g.platform,item.id]),item,at:g.fetched_at,label:g.label,
  })))
  const entry=items.find(item=>item.id===source)
  const base=editing?.research||current||round
  const usable=canUse({ access,skip })
  const change=(key:string,edit?:Evidence,next?:Research)=>{
    setError('');setNotice('');setSelected(key);setEditing(edit);setRound(next);setSource('');setSaved('')
    setAccess(edit?.research.access||'原文');setKind(edit?.research.kind||'报道')
    setSkip(edit?.research.skip||false);setVersion(n=>n+1);setOmitted([])
  }
  async function run(action:()=>Promise<void>){
    setBusy(true);setError('');setNotice('')
    try { await action() } catch(e){ setError(e instanceof Error?e.message:String(e)) } finally { setBusy(false) }
  }
  async function load(){
    const ledger=await request<{ signals:Sample[] }>('/api/marketing-signals',{ cache:'no-store' })
    const all=ledger.signals.filter(row=>row.revisions.length&&last(row).research)
    setRows(all)
    return all
  }
  async function record(form:FormData){
    const get=(name:string)=>String(form.get(name)||'').trim()
    const research={ discovery:editing?.research.discovery||(entry?entry.label+' · '+entry.item.title.slice(0,250):''), question:get('question'),event:get('event'),window:get('window'),kind,access,
      fetched:new Date(get('fetched')).toISOString(),skip,reason:get('reason'),
      opening:get('opening'),shots:get('shots'),action:get('action'),metrics:get('metrics') }
    if(round&&research.window===round.window)throw Error('请填写不同的观察时段，原窗口可直接补充样本')
    if(entry&&usable&&get('body')===entry.item.title.trim())throw Error('当前仅有标题，请粘贴正文或选择仅线索')
    if(editing&&!canUse(editing.research)&&!['原文','摘录'].includes(editing.research.access)&&usable&&get('body')===editing.evidence)
      throw Error('请先补充原文或摘录，再更改取得范围')
    const revision=Number(get('revision'))
    const result=await sendSignal<{ id:string;duplicate:boolean }>('/ingest',{ ...owner,accountId:owner.accountId||'',
      source:'import',research,revision,observed:new Date(get('observed')).toISOString(),
      sourceDescription:get('origin'),evidence:get('body'),gap:get('gap') })
    const all=await load()
    const found=all.find(row=>row.id===result.id)
    if(!found)throw Error('账号范围发生变化，请回原账号查看样本')
    change(groupKey(research))
    document.querySelector('.research-samples')?.scrollIntoView({ block:'start' })
    setNotice(result.duplicate?'相同修订已归档，沿用原线索':last(found).revision>revision?'迟到修订已归档，保留更新版本':'已归档，可继续添加同一事件的样本')
  }
  async function topic(form:FormData){
    const body=await sendSignal<object>('/research/topic',{ accountId:owner.accountId||'',bindingGeneration:owner.bindingGeneration||0,
      angle:form.get('angle'),versions:Object.fromEntries(included.map(row=>[row.id,last(row).revision])) })
    const idea=await request<Idea>('/api/ideas',{ method:'POST',headers:{ 'Content-Type':'application/json' },body:JSON.stringify({ ...body,...owner }) })
    setSaved(idea.id);setNotice('选题已保存，来源与取舍理由已保存在备注中')
  }
  return <section className="research-samples" aria-label="样本研究">
    <div className="sm-actions">
      <button className="sm-btn" type="button" aria-expanded={open} disabled={busy} onClick={()=>{
        if(!open)void run(async()=>{const all=await load();if(!version&&all.length)change(groupKey(last(all[0]).research))})
        setOpen(!open)
      }}>{open?'收起样本研究':'竞品研究与事件选题'}</button>
      {!open&&<span>对照广告与自然内容，合并报道、访谈和提问</span>}
      {open&&<><button type="button" className="sm-btn" disabled={busy} onClick={()=>change('')}>新建研究</button>
        <button type="button" className="sm-btn" disabled={busy} onClick={()=>void run(async()=>{await load();setSaved('')})}>刷新样本</button></>}
    </div>
    <fieldset hidden={!open} disabled={busy}>
      {busy&&<p role="status">正在核对样本…</p>}
      {error&&<p role="alert" className="notice-error">{error}</p>}
      {notice&&<p role="status">{notice}</p>}
      {!!rows.length&&<div className="sm-actions">
        <label>研究记录<select className="sm-field" value={selected} onChange={e=>change(e.target.value)}>
          <option value="">新建研究</option>
          {Array.from(collections,([key,r])=><option key={key} value={key}>{r.question} · {r.event} · {r.window}</option>)}
        </select></label>
        {current&&<button type="button" className="sm-btn" onClick={()=>change('',undefined,current)}>开始新一轮</button>}
      </div>}
      {!!samples.length&&<>
        <div className="research-grid">{samples.map((row)=>{
          const ev=last(row), r=ev.research
          const same=canUse(r)&&(occurrences.get(ev.evidence)||0)>1
          return <article key={row.id}>
            <label><input type="checkbox" checked={!omitted.includes(row.id)} onChange={(e)=>{
              setSaved('');setOmitted(e.target.checked?omitted.filter(id=>id!==row.id):[...omitted,row.id])
            }}/> {state(r)} · {r.kind} · v{ev.revision}</label>
            {r.discovery&&<small>发现于 {r.discovery}</small>}
            <p>{ev.sourceDescription}</p>
            <p>{stages[r.access]} {ev.paragraphs&&'· 提取 '+ev.paragraphs.length+' 行内容 '}· 已归档{same?' · 跨来源同文':''}</p>
            <p>{ev.evidence}</p>
            {ev.paragraphs&&ev.paragraphs.length>1&&<details><summary>查看原文行号</summary>
              <p>{ev.evidence.split('\n').map((line,i)=>line.trim()?(i+1)+' · '+line:'').filter(Boolean).join('\n')}</p>
            </details>}
            {ev.gap&&<p>缺口 · {ev.gap}</p>}
            {r.opening&&<p>开头 · {r.opening}<br/>镜头 · {r.shots}<br/>行动号召 · {r.action}<br/>可见数据 · {r.metrics}</p>}
            <p>{state(r)}理由 · {r.reason}</p>
            <small>发生 {localStamp(ev.observed)} · 采集 {localStamp(r.fetched)} · 接收 {localStamp(ev.received)}</small>
            <div className="sm-actions">
              <button className="sm-btn" type="button" onClick={()=>{change(selected,ev);document.getElementById('research-editor')?.scrollIntoView({ block:'start' })}}>更正或跳过</button>
              <a href={'#/ideas/signal/'+row.id}>查看来源与修订</a>
            </div>
          </article>
        })}</div>
        <form className="sm-actions" key={selected} onSubmit={(e)=>{e.preventDefault();void run(()=>topic(new FormData(e.currentTarget)))}}>
          <label>选题角度<input className="sm-field" name="angle" required maxLength={200} onChange={()=>setSaved('')}/></label>
          <button className="sm-btn sm-btn--primary" disabled={!included.some(row=>canUse(last(row).research))||included.length>30}>合并为选题</button>
          {saved&&<button type="button" className="sm-btn" onClick={()=>openSavedIdea(saved)}>打开选题</button>}
        </form>
        <p>已选 {included.length} 份，最多 30 份，请至少选一份采用的原文或摘录。跳过与待补项只保留出处和理由。更换角度可另存选题。</p>
      </>}
      <div id="research-editor">
        <h3>{editing?'更正样本':round?'新一轮研究':current?'添加同事件样本':'从一个问题开始'}</h3>
        {editing&&<button type="button" className="sm-btn" onClick={()=>change(selected)}>取消更正</button>}
        {!editing&&items.length>0&&<label>从本轮热点带入线索<select className="sm-field" value={source} onChange={(e)=>{
          setSource(e.target.value);setAccess(e.target.value?'仅线索':'原文');setKind('报道')
        }}><option value="">手动登记</option>{items.map(t=><option key={t.id} value={t.id}>{t.label} · {t.item.title}</option>)}</select></label>}
        <form key={version+source} onSubmit={(e)=>{e.preventDefault();void run(()=>record(new FormData(e.currentTarget)))}}>
          <div className="research-grid">
            <label>研究问题<input className="sm-field" name="question" required maxLength={300} defaultValue={base?.question} readOnly={!!current}/></label>
            <label>同一事件<input className="sm-field" name="event" required maxLength={200} defaultValue={base?.event||entry?.item.title} readOnly={!!current}/></label>
            <label>观察时段<input className="sm-field" name="window" required maxLength={120}
              placeholder={round?'请填写新窗口':'日期范围或活动阶段'} defaultValue={current?.window} readOnly={!!current}/></label>
            <label>样本类型<select className="sm-field" value={kind} onChange={e=>setKind(e.target.value)}>
              {['报道','访谈','读者提问','竞品广告','竞品自然内容'].map(t=><option key={t}>{t}</option>)}</select></label>
            <label>原链或文件及位置<input className="sm-field" required name="origin" maxLength={1000} readOnly={!!editing} defaultValue={editing?.sourceDescription||entry?.item.url}/></label>
            <label>来源修订号<input className="sm-field" required name="revision" type="number" min={1} defaultValue={(editing?.revision||0)+1}/></label>
            <label>发生时间<input className="sm-field" required name="observed" type="datetime-local" step="1" defaultValue={entry&&!entry.item.published_at?'':timeInput(editing?.observed||entry?.item.published_at||undefined)}/></label>
            <label>采集时间<input className="sm-field" required name="fetched" type="datetime-local" step="1"
              defaultValue={timeInput(editing?.research.fetched||entry?.at||undefined)}/></label>
            <label>取得范围<select className="sm-field" value={access} onChange={e=>setAccess(e.target.value)}>
              {Object.keys(stages).map(t=><option key={t}>{t}</option>)}</select></label>
          </div>
          <label>{['原文','摘录'].includes(access)?'手录原文或摘录':'线索或检索范围'}<textarea className="sm-field" required name="body" maxLength={6000} defaultValue={editing?.evidence||entry?.item.title||text}/></label>
          {kind.startsWith('竞品')&&<div className="research-grid">{([['opening','开头'],['shots','镜头与结构'],['action','行动号召'],['metrics','可见数据或缺项']] as const).map(([key,label])=>
            <label key={key}>{label}<input className="sm-field" required={usable} name={key} maxLength={key==='metrics'?300:key==='shots'?1000:500} defaultValue={editing?.research[key]}/></label>)}</div>}
          <div className="research-grid">
            <label>材料缺口<input className="sm-field" name="gap" required={access!=='原文'} maxLength={2000} defaultValue={editing?.gap}/></label>
            <label>如何使用<select className="sm-field" value={skip?'skip':'keep'} onChange={e=>setSkip(e.target.value==='skip')}>
              <option value="keep">{['原文','摘录'].includes(access)?'采用':'待补'}</option><option value="skip">跳过</option></select></label>
            <label>选择理由<input className="sm-field" required name="reason" maxLength={500} defaultValue={editing?.research.reason}/></label>
          </div>
          <button className="sm-btn sm-btn--primary">{editing?'保存修订':'归档样本'}</button>
        </form>
      </div>
    </fieldset>
  </section>
}
