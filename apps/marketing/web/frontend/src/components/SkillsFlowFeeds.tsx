import { scalarText } from '../lib/inputText'
import { localMoment } from '../lib/localMoment'
import { useEffect, useRef, useState } from 'react'
import { request } from '../lib/api'
import type { Block, Fields } from '../lib/skillsFlow'
import { inputIssue, inputFeedback } from '../lib/skillsFlowInputs'
import type { DraftOwner } from '../lib/skillsFlowDrafts'
import './SkillsFlowFeeds.css'

type Last={ state:'stale'|'current';checkedAt:string;receipt:string;count:number;gapCount:number }
type Feed={ last?:Last|{ state:'outdated'|'unavailable' }|null;code:string;name:string;url:string;version:string;kind:string;key:string;enabled:boolean }
type Catalog={
  owner:{ accountId:string;bindingGeneration:number;flowId:string }
  revision:number
  flowRevision:number
  items:Feed[]
  manual:{ code:string;name:string;region:string;url:string }[]
}
type Candidate={
  id:string
  article?:{ stage:string;gap:string;checkedAt:string;fetchedAt?:string;archivedAt?:string }
  attemptCount?:number
  ready:boolean
  status:string
  follow:string|null
  clipped:boolean
  originalTime:string
  updated:string
  source:Fields & { title:string;text:string;url:string;visibility:string;author:string }
}
type Result={ last?:Last;rows:Candidate[];gaps:string[];checkedAt:string;receipt:string;key:string;version:string }
type Props={
  owner:DraftOwner
  flowId:string
  revision:number
  nodes:Block[]
  inputs:Fields
  busy:boolean
  configure:(id:string,key:string)=>void
  bringStories:(data:Fields,count:number)=>void
}

export default function SkillsFlowFeeds({ owner,flowId,revision,nodes,inputs,busy,configure,bringStories }:Props) {
  const session=useRef(0)
  const [catalog,setCatalog]=useState<Catalog>()
  const [code,select]=useState('')
  const [generation,reload]=useState(0)
  const [running,start]=useState(false)
  const [result,display]=useState<Result>()
  const [checked,choose]=useState<string[]>([])
  const [nodeId,target]=useState('')
  const [error,fail]=useState('')
  const [notice,say]=useState('')
  const base='/api/skills-flow/editorial/feeds?accountId='+encodeURIComponent(owner.accountId)
  const node=nodes.find(n=>n.id===nodeId) || nodes[0]
  const current=scalarText(node?.config?.feed)
  const selected=catalog?.items.find(f=>code ? f.code===code : current && f.key===current)
  const last=selected?.last && 'receipt' in selected.last ? selected.last : null
  const existing:Fields[]=Array.isArray(inputs.stories)?inputs.stories:[]
  const used=new Set([...existing.flatMap(s=>Array.isArray(s.sources)?s.sources:[]),
    ...(Array.isArray(inputs.sources)?inputs.sources:[])].map(source=>source?.url))
  const blocked=running || busy || catalog?.flowRevision!==revision
  useEffect(()=>{
    let active=true
    session.current+=1
    if (!flowId || !owner.accountId) return
    request<Catalog>(base+'&flowId='+encodeURIComponent(flowId)).then((data)=>{
      if(!active) return
      if(data.owner.flowId!==flowId || data.owner.accountId!==owner.accountId ||
         data.owner.bindingGeneration!==owner.generation) throw Error('账号已切换，请刷新。')
      setCatalog(data)
    }).catch((e)=>{if(active) fail(e.message)})
    return ()=>{active=false;session.current+=1}
  },[base,flowId,owner.accountId,owner.generation,revision,generation])

  function refresh() {
    setCatalog(undefined)
    display(undefined)
    choose([])
    fail('')
    reload(n=>n+1)
  }

  async function execute(action:'enable'|'revoke'|'check'|'readLast'|'article', entry?:Candidate) {
    if(!catalog || !selected || blocked) return
    const confirmation=action==='enable'
      ? '允许当前账号的这个流程匿名读取「'+selected.name+'」？本次只启用来源。正式运行和已授权调度仅在采集节点选用后才会读取。'
      : '停用「'+selected.name+'」？引用本次授权的任务将停止使用该来源。'
    if((action==='enable'||action==='revoke') && !window.confirm(confirmation)) return
    if(action==='readLast' && !last) return
    if(action==='article' && (!entry || !result || !window.confirm('仅匿名读取这篇公开原文并保存正文摘录？遇到访问限制会停止。\n'+entry.source.url))) return
    const ticket=session.current
    start(true);fail('');say('');if(action!=='article'){display(undefined);choose([])}
    try {
      const body=JSON.stringify({ action,...(entry?{ entry:entry.id,receipt:result?.receipt }:{}),
        flowId,flowRevision:revision,generation:owner.generation,code:selected.code,
        requestId:action==='readLast'?last?.receipt:crypto.randomUUID(),revision:catalog.revision,confirmed:true })
      const params={ method:'POST',headers:{ 'Content-Type':'application/json' },body }
      if(action==='check' || action==='readLast' || action==='article'){
        const response=await request<Result>(base,params)
        if(session.current!==ticket) return
        if (response.key!==selected.key || response.version!==selected.version) throw Error('来源版本已变，请刷新')
        const summary:Last=response.last || { state:'current',checkedAt:response.checkedAt,receipt:response.receipt,
          count:response.rows.length,gapCount:response.gaps.length }
        setCatalog({ ...catalog,items:catalog.items.map(row=>row.key===selected.key?{ ...row,last:summary }:row) })
        select(selected.code)
        display(response)
        if(action==='readLast') say('已读取本机记录，没有访问订阅网站。')
      } else {
        await request(base,params)
        if(session.current!==ticket) return
        select(selected.code)
        say(action==='enable'?'已启用。点“查新一次”读取公开订阅。':'来源已停用。已启用的流程如仍引用它，请更换来源或移除后重新启用。')
        refresh()
      }
    } catch(e){if(session.current===ticket) fail((e as Error).message+' 请先刷新来源状态。')}
    finally {if(session.current===ticket) start(false)}
  }

  async function bringBack() {
    if(!catalog || !result || !selected || blocked || !selected.enabled || selected.key!==result.key) return
    const ticket=session.current
    start(true);fail('')
    try {
      // Confirm that another tab has not revoked the grant or read a newer snapshot.
      const snapshot=await request<Result>(base,{ method:'POST',headers:{ 'Content-Type':'application/json' },
        body:JSON.stringify({ action:'readLast',flowId,flowRevision:revision,generation:owner.generation,
          code:selected.code,requestId:result.receipt,revision:catalog.revision,confirmed:true }) })
      if(session.current!==ticket) return
      if(snapshot.key!==selected.key || snapshot.version!==selected.version || snapshot.receipt!==result.receipt)
        throw Error('来源版本已变，请刷新。')
      const next=snapshot.rows.filter(r=>checked.includes(r.id) && !used.has(r.source.url)).map(r=>({
        topic:r.source.title, sources:[r.source],
        ...(r.follow?{ follow:r.follow }:{}),
      }))
      if(!next.length) {fail('所选原链已在本次输入里，请直接核对现有材料。');return}
      const data={ ...inputs,stories:[...existing,...next] }
      const issue=inputIssue(data)
      if(issue){fail(inputFeedback(issue));return}
      bringStories(data,next.length)
    } catch(e) {if(session.current===ticket){display(undefined);choose([]);fail((e as Error).message+' 请先刷新来源状态。')}}
    finally {if(session.current===ticket) start(false)}
  }

  if(!owner.accountId || !flowId) return <p className="sf-empty">请先选择经营账号并保存含采编节点的工作流。</p>
  return <div className="sf-feeds">
    <section className="sf-side">
      <div className="sf-row"><h3>公开来源</h3><span className="sf-spacer"/>
        <button type="button" className="btn btn-sm" disabled={running} onClick={()=>{
          say('');refresh()
        }}>刷新状态</button></div>
      <p>按账号和流程单独启用。查新只读公开订阅，单篇原文另行确认，不使用登录态，不生成稿件。</p>
      {error && <p role="alert">{error}</p>}
      {notice && <p role="status">{notice}</p>}
      {catalog && catalog.flowRevision!==revision && <p role="alert">服务器流程版本已更新。请先刷新工作流并核对版本。</p>}
      {catalog && !catalog.items.length && <p>暂无可用订阅，请到「运行」添加已获授权的原文。</p>}
      {!!catalog?.items.length && <>
        <label>选择来源<select value={selected?.code || ''} disabled={running} onChange={e=>{
          select(e.target.value);display(undefined);choose([]);say('');fail('')
        }}>
          <option value="" disabled>请选择公开订阅</option>
          {catalog.items.map(f=><option key={f.code} value={f.code}>{f.name} · {f.enabled?'已启用':'未启用'}{f.last && 'count' in f.last?' · 上次 '+f.last.count+' 条':''}</option>)}
        </select></label>
        {!selected && <p>可直接添加原文。若需查新，请选择并启用订阅。</p>}
      </>}
      {catalog && selected && <>
        <p>{selected.kind}</p>
        <p>{selected.url}</p>
        {last && <div className="sf-impact">
          <p>上次查新 · {localMoment(last.checkedAt)}</p>
          <p>{last.count} 条结果{last.gapCount?' · '+last.gapCount+' 项缺口':''}</p>
          {last.state==='stale' && <p role="status">记录已过期或时间异常。超过 24 小时的记录建议重新查新。</p>}
          <button className="btn btn-sm" type="button" disabled={blocked} onClick={()=>void execute('readLast')}>查看上次结果</button>
          <small>只读本机记录</small>
        </div>}
        {selected.last?.state==='outdated' && <p role="status">流程或来源版本已变。请核对授权，再重新查新。</p>}
        {selected.last?.state==='unavailable' && <p role="alert">上次查新回执不完整，请先刷新状态。未自动重试。</p>}
        <div className="sf-row">
          {selected.enabled && <button className="btn btn-sm btn-primary" disabled={blocked} onClick={()=>void execute('check')}>
            {running?'正在处理…':'查新一次'}</button>}
          <button className={'btn btn-sm'+(selected.enabled?'':' btn-primary')} disabled={blocked}
            onClick={()=>void execute(selected.enabled?'revoke':'enable')}>{selected.enabled?'停用来源':'启用此来源'}</button>
        </div>
        {node && <details><summary>正式运行和定时查新</summary>
          {nodes.length>1 && <label>采集节点<select value={node.id} onChange={e=>target(e.target.value)}>
            {nodes.map((n,i)=><option key={n.id} value={n.id}>采集 {i+1} · {n.label || scalarText(n.config?.column) || '采集'}</option>)}
          </select></label>}
          <p>草稿当前使用 · {current ? catalog.items.find(f=>f.key===current)?.name || '原订阅，需核对授权' : '仅输入材料'}</p>
          <p>保存草稿并启用新版本后生效。试运行不联网，定时任务还需单独启用。</p>
          {selected.enabled && <button className="btn btn-sm" disabled={blocked || current===selected.key}
            onClick={()=>configure(node.id,selected.key)}>将此来源填入采集节点</button>}
          {current && <button className="btn btn-sm btn-ghost" disabled={blocked} onClick={()=>configure(node.id,'')}>改为仅输入材料</button>}
        </details>}
        {catalog.manual.length>0 && <details><summary>人工线索 · {catalog.manual.length} 个渠道</summary>
          <p>原目录未给出可直接核验的订阅。请人工查阅获准材料，遇到登录或验证要求时停止。</p>
          {catalog.manual.map(m=><details key={m.code}><summary>{m.name} · {m.region}</summary>
            <p>{m.url || '请核对原记录'}</p></details>)}
        </details>}
      </>}
    </section>
    <section className="sf-side">
      {result && result.key===selected?.key ? <>
        <div className="sf-row"><h3>故事候选 · {result.rows.length}</h3>
          <span className="sf-spacer"/><button className="btn btn-sm btn-primary" disabled={blocked || !checked.length} onClick={()=>void bringBack()}>
            带回拟稿 · {checked.length}</button></div>
        <small>读取于 {localMoment(result.checkedAt)} · 已合并相同原链</small>
        <small>可用原文或节选 {result.rows.filter(r=>r.ready).length}/{result.rows.length} · 以下为查新时的缺口</small>
        {result.gaps.map(message=><p role="status" key={message}>{message}</p>)}
        {result.rows.map(row=><article key={row.id} className="sf-feed-item">
          <label className="sf-check"><input type="checkbox" disabled={blocked || used.has(row.source.url)} checked={checked.includes(row.id)}
            onChange={e=>choose(ids=>e.target.checked?[...ids,row.id]:ids.filter(id=>id!==row.id))}/>
          <strong>{row.source.title}{used.has(row.source.url)?' · 已带回':''}</strong></label>
          <small>{row.source.author}{' · '}
            {row.originalTime?.includes('T')?localMoment(row.originalTime):row.originalTime || '发布日期未核'} · {row.source.visibility}
            {row.status==='reported'?' · 已有稿件':row.status==='compare'?' · 对照旧稿':''}</small>
          <p>{row.source.text.slice(0,220)}{row.source.text.length>220?'…':''}</p>
          {row.article && <p role="status">{row.article.stage} · 第 {row.attemptCount} 次 · {localMoment(row.article.checkedAt)}
            {row.article.fetchedAt && ' · 取得于 '+localMoment(row.article.fetchedAt)}
            {row.article.gap && ' · '+row.article.gap}</p>}
          {!row.article?.archivedAt && <button className="btn btn-sm" disabled={blocked || used.has(row.source.url)}
            onClick={()=>void execute('article',row)}>{row.article?'重试此篇':'读取此篇原文'}</button>}
          <details><summary>查看摘录和原链</summary>
            <p>{row.source.text}</p><p>{row.source.url}</p>
            {!row.ready && <p>仅作线索。请另加可核实的原文材料。</p>}
          </details>
        </article>)}
      </> : catalog && !catalog.items.length ? <><h3>使用已有材料</h3>
        <p>在「运行」新建事件，补充原文摘录、来源和链接。</p>
      </> : <><h3>从公开动态找选题</h3><p>选择并启用一个来源，点击“查新一次”。勾选候选带回运行页后，可补充同一件事的其他来源。不会自动写稿或发布。</p></>}
    </section>
  </div>
}
