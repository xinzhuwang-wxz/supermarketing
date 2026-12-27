import { scalarText } from '../lib/inputText'
import { localMoment } from '../lib/localMoment'
import { useRef, useState } from 'react'
import { versionLabel } from '../lib/editorialDeskVersions'
import { DeskCompare } from './SkillsFlowDeskCompare'
import { request } from '../lib/api'
import type { Fields } from '../lib/skillsFlow'
import './SkillsFlowDesk.css'

import { endpoints,type Version,type Article,type Topic,type Desk,type ColumnPlan,type Location,type DeskState } from '../lib/useEditorialDesk'

const fields:Record<string,string>={ title:'标题',opening:'开头',ending:'收尾',body:'正文',wording:'措辞',order:'顺序',cut:'删减',image_position:'图位' }
const operations:Record<string,string>={ article:'本版批注',directive:'栏目偏好',shelve:'搁置',reopen:'重开',finalize:'指定定稿',withdraw:'撤回样本' }
const textOf=(row:Article)=>row.versions.find(v=>v.key===row.current) ?? row.versions.at(-1)!

type Save = (action:string,row:Article,version:Version,confirm:string,extra?:Fields)=>void

function Choices({ row,version,data,save,busy }:{ row:Article;version:Version;data:Desk;save:Save;busy:boolean }) {
  const [scope,choose]=useState('article')
  const [field,position]=useState('opening')
  const [value,set]=useState('')
  const personal=scope==='article'
  const target=personal ? '仅这一版' : '本栏目 · '+row.genre+' · 后续新稿'
  const active=personal? version.notes[field] : data.directives.find(d=>d.genre===row.genre && d.field===field)?.value
  return <details className="sf-article-choices">
    <summary>写作批注与偏好</summary>
    <div className="sf-fields">
      <label>应用范围<select value={scope} onChange={(e)=>{choose(e.target.value);set('')}}>
        <option value="article">仅这一版</option>
        <option value="directive">本栏目 · {row.genre} · 后续新稿</option>
      </select></label>
      <label>位置<select value={field} onChange={(e)=>{position(e.target.value);set('')}}>
        {Object.entries(fields).map(([key,name])=><option key={key} value={key}>{name}</option>)}
      </select></label>
      {active && <p>当前要求 · {active}</p>}
      <label>{personal?'给本版留一句批注':'新稿的写作要求'}
        <textarea rows={3} maxLength={300} value={value} onChange={e=>set(e.target.value)}/>
      </label>
      <small>{personal?'批注留在本版，不会用作其他稿件的写作要求。':'后续同题材写稿时，模型会收到这条要求。请勿填写私人信息。'}</small>
      <div className="sf-row">
        <button className="btn btn-sm" disabled={busy || !value.trim() || value.trim()===active} onClick={()=>
          save(scope,row,version,'保存'+fields[field]+'要求？范围为「'+target+'」。',{ field,value:value.trim() })}>
          {personal?'保存本版批注':'启用栏目偏好'}</button>
        {active && <button className="btn btn-sm btn-ghost" disabled={busy} onClick={()=>
          save(scope,row,version,'撤回「'+target+'」的'+fields[field]+'要求？',{ field,value:null })}>撤回{personal?'本版批注':'栏目偏好'}</button>}
      </div>
    </div>
  </details>
}

function ColumnTargets({ plan }: { plan:ColumnPlan }) {
  return <details className="sf-column-targets">
    <summary>已导入的栏目{plan.enabled.length > 0 && ' · ' + plan.plugins.filter(p=>p.enabled).slice(0,2).map(p=>p.title).join('、') + (plan.enabled.length>2?'等':'')}</summary>
    {!!plan.base.length && <h4>基础栏目</h4>}
    {plan.base.map(item=><p key={item.id}>{item.title} · {item.target} 篇</p>)}
    <h4>附加栏目</h4>
    {!plan.plugins.length && <p>本版没有可用的附加栏目。</p>}
    {plan.plugins.map(item=><div key={item.id}>
      <span>{item.title} · {item.enabled ? '声明启用' : '已停用'}</span>
    </div>)}
    <p>在「运行」中添加事件、核对原文和补充证据。试跑后可查看待补项。</p>
  </details>
}

type DeskProps = {
  state:DeskState
  location:Location
  follow:(topic:Topic)=>void
  configure:()=>void
  prepare:()=>void
}

export default function SkillsFlowDesk(props: DeskProps) {
  const { accountId, flowId, generation } = props.location
  const scope = JSON.stringify([accountId, flowId, generation])
  return <Column key={scope} {...props} storageKey={'sf-desk:' + scope}/>
}

type Cursor = { id:string; version:string; snapshot:string; grantRevision:number }

function readCursor(key: string): Cursor | undefined {
  try { return JSON.parse(sessionStorage.getItem(key) || 'null') }
  catch { return undefined }
}

function Column({ state,location,follow,prepare,configure,storageKey }:DeskProps & { storageKey:string }) {
  const [cursor, pick] = useState(() => readCursor(storageKey))
  const [only,setOnly]=useState('all')
  const [limit,setLimit]=useState(30)
  function jump(selector:string){
    const destination=reader.current?.querySelector<HTMLElement>(selector)
    if(!destination)return
    if(destination instanceof HTMLDetailsElement)destination.open=true
    const control=destination.querySelector<HTMLElement>('summary')||destination
    control.focus({ preventScroll:true })
    destination.scrollIntoView({ block:'start' })
  }
  const [query,search] = useState('')
  const reader = useRef<HTMLElement>(null)
  const activeRow = useRef<HTMLButtonElement>(null)
  const [pending,busy]=useState(false)
  const [note,message]=useState('')
  const { data,error,refresh }=state
  if(!location.flowId) return <p className="sf-empty">先保存工作流，再为本栏目选择记录和模型。</p>
  if(!location.accountId) return <p className="sf-empty">请先选择经营账号。</p>
  if(error) return <div className="sf-empty">
    <h3>栏目暂不可用</h3>
    <p role="alert">{error}</p>
    <button className="sm-btn sm-btn--primary" onClick={configure}>检查采编设置</button>
    <button className="sm-btn sm-btn--ghost" onClick={refresh}>刷新栏目</button>
  </div>
  if(!data) return <p role="status" className="sf-empty">正在读取本栏目…</p>
  const { snapshot, grantRevision } = data
  const saved = cursor?.snapshot === data.snapshot && cursor.grantRevision === data.grantRevision
    ? data.articles.find(row => row.id === cursor.id && row.versions.some(v => v.key === cursor.version)) : undefined
  const article = saved ?? data.articles[0]
  const current = article && (article.versions.find(v => saved && v.key === cursor?.version) ?? textOf(article))
  const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean)
  const rows = data.articles.flatMap((row) => {
    if (!words.length) {
      if(only==='final')return row.versions.filter(v=>row.final===v.key).map(v=>({ row,v }))
      if(only!=='all')return row.versions.map(v=>({ row,v }))
      return [{ row,v:row===article&&current?current:textOf(row) }]
    }
    return row.versions.filter((v) => {
      const text = [v.title, row.genre, ...v.paragraphs].join('\n').toLowerCase()
      return words.every(word => text.includes(word))
    }).map(v => ({ row, v }))
  }).filter(({ row,v })=>only==='all'||(only==='final'?row.final===v.key:only==='shelved'?v.shelved:!v.shelved&&!v.eligible))
  function open(row: Article, v: Version) {
    const next = { id:row.id, version:v.key, snapshot, grantRevision }
    pick(next)
    message('')
    try { sessionStorage.setItem(storageKey, JSON.stringify(next)) }
    catch { /* The selection is still available in memory. */ }
    requestAnimationFrame(() => {
      reader.current?.scrollTo(0, 0)
      reader.current?.scrollIntoView({ block:'start' })
    })
  }
  function locate() {
    search('');setOnly('all');setLimit(Math.max(30,data?.articles.length||0))
    requestAnimationFrame(() => {
      activeRow.current?.focus({ preventScroll:true })
      activeRow.current?.scrollIntoView({ block:'nearest' })
    })
  }
  const save:Save=async (op,row,v,confirm,extra={})=>{
    if(pending || !window.confirm(confirm)) return
    busy(true)
    message('')
    try {
      await request(endpoints(location.accountId),{ method:'POST',headers:{ 'Content-Type':'application/json' },
        body:JSON.stringify({ op,requestId:crypto.randomUUID(),confirmed:true,...extra,
          id:row.id,version:v.key,stamp:row.stamp,flowId:location.flowId,flowRevision:data.flowRevision,
          revision:data.revision,grantRevision:data.grantRevision,snapshot:data.snapshot }) })
      message(extra.value===null?'已撤回。':operations[op]+'已记录。')
      refresh()
    }catch(e){
      message((e as Error).message+' 请刷新核对原记录。')
    }finally{busy(false)}
  }
  return <div className="sf-desk">
    <section className="sf-side sf-desk-index">
      <div className="sf-row"><h3>本栏故事</h3><span className="sf-spacer"/>
        <button className="btn btn-sm" disabled={pending} onClick={refresh}>刷新栏目</button>
      </div>
      <button className="btn btn-sm btn-primary" onClick={prepare}>查新或准备选题</button>
      {data.columns?.snapshot===data.snapshot && <ColumnTargets plan={data.columns}/>}
      <div className="sf-desk-find">
        <input className="sm-field" type="search" maxLength={160} aria-label="查找工作流稿件" placeholder="搜全部稿件的标题或正文"
          value={query} onChange={(e)=>{search(e.target.value);setLimit(30)}}/>
        <div className="sf-row">
          <select className="sm-field sf-spacer" aria-label="按稿件状态筛选" value={only} onChange={(e)=>{setOnly(e.target.value);setLimit(30)}}>
            <option value="all">全部稿件</option><option value="pending">待核对</option>
            <option value="final">栏目定稿</option><option value="shelved">已搁置</option>
          </select>
          <small>{rows.length} 项</small>
        </div>
        {words.length ? <div className="sf-row">
          <small role="status">{rows.length ? '找到 '+rows.length+' 个版本' : '没有匹配的版本'}</small>
          <button className="btn btn-sm btn-ghost" onClick={locate}>返回所选稿件</button>
        </div> : null}
      </div>
      {!rows.length&&only!=='all'&&<button type="button" className="sm-btn" onClick={()=>setOnly('all')}>清除状态筛选</button>}
      {!words.length&&!rows.length&&only==='all'&&<p>这里还没有当前账号可读取的稿件。</p>}
      <div className="sf-desk-results">
        {rows.slice(0,limit).map(({ row,v })=>{
          const selected=row===article && v===current
          const hit=words.length ? v.paragraphs.find(p=>words.some(word=>p.toLowerCase().includes(word))) : undefined
          const start=hit ? Math.max(0,Math.min(...words.map(word=>hit.toLowerCase().indexOf(word)).filter(i=>i>=0))-12) : 0
          return <button key={JSON.stringify([row.id,v.key])} ref={selected?activeRow:null}
            className="sf-desk-story" aria-pressed={selected} onClick={()=>open(row,v)}>
            <span>{v.title}</span>
            {hit && <small>{start>0 && '…'}{hit.slice(start,start+48)}{hit.length>start+48 && '…'}</small>}
            <small>
              {row.genre} · {versionLabel(row,v)} · {v.shelved?'已搁置':row.final===v.key?'定稿':v.eligible?'可定稿':'待核对'}</small>
            {row.final && row.final!==v.key && <small>定稿 · {row.versions.find(item=>item.key===row.final)?.label}</small>}
          </button>
        })}
      </div>
      {rows.length>limit&&<button type="button" className="sm-btn" onClick={()=>setLimit(n=>n+30)}>查看更多 · 还有 {rows.length-limit} 项</button>}
      {!!data.topics.length && <details><summary>追踪选题 · {data.topics.length}</summary>
        {data.topics.map(t=><button key={t.id} className="sf-desk-story" onClick={()=>follow(t)}>{t.title}<small>{t.watch || '追后续'}</small></button>)}
      </details>}
    </section>
    {current && article ? <article ref={reader} className="sf-side sf-desk-article">
      <div className="sf-row">
        <span>工作流稿件 · {article.genre}</span>
        <button className="btn btn-sm btn-ghost" onClick={locate}>在列表定位</button>
        <span className="sf-spacer"/>
        <label>查看版本<select value={current.key} onChange={e=>open(article,article.versions[e.target.selectedIndex])}>
          {article.versions.map(v=><option key={v.key} value={v.key}>{versionLabel(article,v)}</option>)}
        </select></label>
      </div>
      <h2>{current.title}</h2>
      <nav aria-label="稿件阅读位置" className="sf-reader-tools sm-actions">
        <button type="button" className="sm-btn sm-btn--ghost" onClick={()=>jump('.sf-desk-body')}>正文 · {current.paragraphs.length} 段</button>
        {article.versions.length>1&&<button type="button" className="sm-btn sm-btn--ghost" onClick={()=>jump('.sf-desk-compare')}>版本对照</button>}
        <button type="button" className="sm-btn sm-btn--ghost" onClick={()=>jump('.sf-article-choices')}>批注与偏好</button>
        <button type="button" className="sm-btn sm-btn--ghost" onClick={()=>jump('.sf-article-history')}>编辑记录</button>
      </nav>
      <div className="sf-row">
        {article.studio && <a href={article.studio}>在稿库编辑</a>}
        <button className="btn btn-sm" disabled={pending} onClick={()=>follow({ id:article.event,title:current.title })}>追后续</button>
        <button className="btn btn-sm" disabled={pending} onClick={()=>save(current.shelved?'reopen':'shelve',article,current,
          (current.shelved?'重新打开':'搁置')+'「'+current.title+'」的这一版？')}>{current.shelved?'重开':'搁置'}</button>
        <button className="sm-btn sm-btn--primary" disabled={pending || current.shelved || !current.eligible || article.final===current.key}
          onClick={()=>save('finalize',article,current,'选定「'+current.title+'」的这一版为栏目定稿？稿库审核和发布状态保持不变。')}>
          {article.final===current.key?'本版为定稿':'指定本版定稿'}</button>
      </div>
      {note && <p role="status">{note}</p>}
      {!current.eligible && <p>此版本仍需核对，暂不能作为栏目定稿。</p>}
      <div className="sf-desk-notes">
        {Object.entries(current.notes).map(([field,value])=>value &&
          <p key={field}>本版批注 · {fields[field] || field}　{value}</p>)}
        {data.directives.filter(d=>d.genre===article.genre).map(d=>
          <p key={d.field}>栏目偏好 · {article.genre}后续新稿 · {fields[d.field] || d.field}　{d.value}</p>)}
      </div>
      <DeskCompare key={JSON.stringify([article.id,current.key])} article={article} selected={current}/>
      <div className="sf-desk-body" tabIndex={-1}>{current.paragraphs.map((body,i)=><p key={i}>{body}</p>)}</div>
      <Choices key={JSON.stringify([article.id,current.key])} row={article} version={current} data={data} save={save} busy={pending}/>
      {article.sample===current.key && <button className="btn btn-sm" disabled={pending}
        onClick={()=>save('withdraw',article,current,'撤回这一版作为写作样本的资格？原稿和定稿保留。')}>撤回此版偏好样本</button>}
      <details className="sf-article-history"><summary>编辑记录 · {article.history.length}</summary>
        {article.history.map((r,i)=>{
          const version=article.versions.find(v=>v.key===r.version)
          return <p key={i}>{operations[r.op]} · {version
            ? <button className="btn btn-sm btn-ghost" disabled={version===current} onClick={()=>open(article,version)}>{version.label}</button>
            : r.version} · {r.value===null?'已撤回':r.value || ''} {localMoment(r.at)}</p>})}
        <p>本地选择不改变原档案、稿库审核或发布状态。</p>
      </details>
    </article> : <section className="sf-side"><h3>从一件故事开始</h3><p>到运行页添加事件与公开材料，试跑后再决定是否写稿。</p></section>}
  </div>
}

export function DeskCheck({ location,inputs,issue }:{ location:Location;inputs:Fields;issue:string }) {
  const [busy,setBusy]=useState(false)
  const [record,set]=useState<{ inputs:Fields;stories:{ topic:string;decision:string;sources:Fields[] }[];gaps:unknown[] }>()
  const [failure,fail]=useState<{ inputs:Fields; message:string }>()
  const error=failure?.inputs===inputs ? failure.message : ''
  const result=record?.inputs===inputs ? record : undefined
  const names:Record<string,string>={ observation:'已核对',duplicate:'旧闻',known_evidence:'已有材料',unchanged:'暂无新进展',conflict:'说法不一',recheck:'需要复核' }
  async function compare(mode:string) {
    setBusy(true); fail(undefined); set(undefined)
    try {
      const url='/api/skills-flow/editorial/desk/observe?accountId='+encodeURIComponent(location.accountId)
      const response=await request<Omit<NonNullable<typeof record>,'inputs'>>(url,{ method:'POST',headers:{ 'Content-Type':'application/json' },
        body:JSON.stringify({flowId:location.flowId,mode,inputs:{stories:inputs.stories,sources:inputs.sources}})})
      set({ ...response,inputs })
    } catch(e){fail({ inputs,message:e instanceof Error ? e.message : '核对材料失败' })} finally {setBusy(false)}
  }
  return <section className="sf-impact">
    <h4>只查不写</h4>
    <p>核对下方材料和栏目记录。不会调用模型或送稿。</p>
    <div className="sf-row">
      {Object.entries({observe:'核对本次材料',follow:'追后续'}).map(([key,label])=>
        <button key={key} type="button" className="btn btn-sm" disabled={busy || !!issue} onClick={()=>void compare(key)}>{label}</button>)}
    </div>
    {busy && <p role="status">正在核对材料…</p>}
    {error && <p role="alert">{error}</p>}
    {result && <div role="status"><p>{result.stories.length} 条动态 · {result.gaps.length} 条缺口</p>
      {!result.stories.length && <p>请添加事件或选定已有选题，并补充可读的公开材料。</p>}
      {result.stories.map((s,i)=><details key={i}><summary>{s.topic} · {names[s.decision] || '待核对'}</summary>
        {s.sources.map((source,j)=><div key={j}><p>{scalarText(source.text)}</p><small>{scalarText(source.published) || scalarText(source.checked) || '时间待核'} · {scalarText(source.url)}</small></div>)}
      </details>)}
    </div>}
  </section>
}
