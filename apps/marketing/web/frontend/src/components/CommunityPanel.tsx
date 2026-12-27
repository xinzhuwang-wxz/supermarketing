import { formText } from '../lib/inputText'
import CommunityTopics from './CommunityTopics'
import CaptureFollowup from './CaptureFollowup'
import SettingsSelect from './SettingsSelect'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { request } from '../lib/api'
import { openSavedIdea } from './discovery'
import { localStamp } from './signalView'

type Change={ actor:string;at:string;action:string;reason:string;body:string;before:string }
type Sample={
  tutorial?:{
    content:string
    source:string
    versionId?:string
    manuscriptId?:string
    manuscriptVariantId?:string
    manuscriptRevision?:number
    commentId:string
    commentRevision:number
    comment:string
    revision:number
    stale?:boolean
  }
  id:string
  idea?:string
  revision:number
  text:string
  topic:string
  author:string
  time:string
  quote:string
  external:string
  parent:string
  counterexample:boolean
  reply:string
  status:string
  signal?:string
  history:Change[]
  receipt?:string
  batch:string
}
type Batch={
  id:string
  name:string
  question:string
  coverage:string
  received:string
  added:number
  duplicates:number
  missingText:number
  actor:string
  sampleIds:string[]
  replayed?:boolean
}
type Ledger={
  original:string
  simulation:boolean
  historical:boolean
  account:string
  generation:number
  title:string
  link:string
  samples:Sample[]
  batches:Batch[]
}
const actions:Record<string,string>={ tutorial:'教程草稿',draft:'保存拟答',review:'人工核对通过',research:'转为研究信号',receipt:'登记人工回执',
  correct:'更正原文',withdraw:'撤回评论',classify:'更新归类' }
const states:Record<string,string>={ new:'待处理',draft:'拟答待核对',reviewed:'已核对，待人工交付',reported:'已人工回填，平台未核验',withdrawn:'已撤回' }

export default function CommunityPanel({ account,publication,focusId,operator }:{
  account:string
  publication:string
  focusId?:string
  operator?:string
}){
  const [grouped,setGrouped]=useState(false)
  const back=useRef<HTMLButtonElement>(null)
  const originalBack=useRef<HTMLButtonElement>(null)
  const [target,setTarget]=useState<{ pid:string;id:string }>()
  const path='/api/community/'+publication
  const [ledger,setLedger]=useState<Ledger>()
  const [busy,setBusy]=useState(true)
  const [error,setError]=useState('')
  const [notice,setNotice]=useState('')
  const [progress,setProgress]=useState('')
  const [topic,setTopic]=useState('')
  const [batch,setBatch]=useState('')
  const [counter,setCounter]=useState(false)
  const [selected,setSelected]=useState('')
  const [actor,setActor]=useState(operator??'')
  const [adding,setAdding]=useState(false)
  const [query,setQuery]=useState('')
  const [mode,setMode]=useState('归类')
  const [page,setPage]=useState(0)
  useEffect(()=>{
    const controller=new AbortController()
    request<Ledger>(path+'?accountId='+account,{ signal:controller.signal }).then((result)=>{
      if(result.account!==account)throw Error('请回到作品所属账号')
      if(!controller.signal.aborted)setLedger(result)
    }).catch((e)=>{if(!controller.signal.aborted)setError(e.message)})
      .finally(()=>{if(!controller.signal.aborted)setBusy(false)})
    return ()=>controller.abort()
  },[account,path])

  async function load(){
    const data=await request<Ledger>(path+'?accountId='+account)
    if(data.account!==account) throw new Error('账号已切换，请回到原作品')
    setLedger(data)
  }
  async function run(fn:()=>Promise<void>){
    if(busy)return
    setBusy(true);setError('');setNotice('')
    try {await fn()} catch(e){setError(e instanceof Error?e.message:String(e))} finally{setBusy(false)}
  }
  function post<T>(url:string,data:object){
    return request<T>(url,{ method:'POST',headers:{ 'Content-Type':'application/json' },body:JSON.stringify({
      ...data,accountId:account,bindingGeneration:ledger?.generation }) })
  }
  function ingest(e:FormEvent<HTMLFormElement>){
    e.preventDefault()
    const data=new FormData(e.currentTarget)
    const file=data.get('file')
    void run(async()=>{
      if(!(file instanceof File)||!file.size)throw new Error('请选择含有评论的文件')
      if(file.size>1000000) throw new Error('请将文件分批，每份不超过 1 MB')
      const content=new TextDecoder('utf-8',{ fatal:true }).decode(await file.arrayBuffer())
      const result=await post<Batch>(path+'/import',{ name:file.name,content,actor,question:formText(data,'question'),coverage:formText(data,'coverage') })
      setNotice(result.replayed?'查回原批次 · 本次未新增':'导入完成 · 新增 '+result.added+' · 重复 '+result.duplicates+' · 缺正文 '+result.missingText)
      setProgress('')
      setTopic('');setCounter(false);setBatch(result.id);setSelected('');setPage(0);setQuery('');setAdding(false)
      await load()
    })
  }
  const current=ledger?.batches.find(b=>b.id===batch)
  const ids=new Set(current?.sampleIds)
  const samples=ledger?.samples.filter(s=>!current||ids.has(s.id)) || []
  const active=samples.filter(s=>s.status!=='withdrawn')
  const counts=new Map<string,number>()
  for(const s of active) counts.set(s.topic,(counts.get(s.topic)||0)+1)
  const matches=samples.filter(s=>(!focusId||s.id===focusId)&&(!progress||s.status===progress)&&(!topic||s.topic===topic)&&(!counter||
    s.counterexample)&&
    [s.text,s.topic,s.author,s.external].some(value=>value?.toLowerCase().includes(query.trim().toLowerCase())))
  const lastPage=Math.max(0,Math.ceil(matches.length/20)-1)
  const index=Math.min(page,lastPage)
  const visible=matches.slice(index*20,index*20+20)
  const item=visible.find(s=>s.id===selected) || visible[0]
  const opened=!!focusId||!!selected&&selected===item?.id
  useEffect(()=>{
    if(target)originalBack.current?.focus()
    else if(opened&&!focusId&&!grouped)back.current?.focus()
  },[opened,target,focusId,grouped])
  const origin=current||ledger?.batches.find(b=>b.id===item?.batch)
  const showImport=adding||!ledger?.batches.length
  function state(sample:Sample){
    return ledger?.simulation && sample.status==='reported'?'已登记演练回执':states[sample.status]
  }
  function decide(e:FormEvent<HTMLFormElement>){
    e.preventDefault()
    const action=(e.nativeEvent as SubmitEvent).submitter?.getAttribute('value')
    const data=new FormData(e.currentTarget)
    if(!item||!action||busy)return
    if(action==='review'&&formText(data,'reply').trim()!==item.reply){setError('拟答有改动，请先保存最新文本');return}
    if(action==='receipt' && formText(data,'reply').trim()!==item.reply){setError('拟答已修改，请先保存并重新核对');return}
    const body=formText(data,action==='tutorial'?'tutorial':action==='receipt'?'receipt':action==='correct'?'correction':'reply')
    if(action==='withdraw'&&!window.confirm('撤回此评论并停止引用？历史记录将保留。'))return
    void run(async()=>{
      const response=await post<Sample>(path+'/'+item.id+'/decide',{ action,revision:item.revision,body,topic:formText(data,'topic'),
        counterexample:data.has('counter'),reason:formText(data,'reason'),actor })
      setSelected(response.id);setNotice('')
      setNotice((ledger?.simulation&&action==='receipt'?'登记演练回执':actions[action])+'已记录，未向平台发送消息。')
      await load()
    })
  }
  return <>
    {target&&<div className="fw-stack">
      <button ref={originalBack} type="button" className="sm-btn" onClick={()=>{setTarget(undefined);void run(load)}}>返回跨作品话题</button>
      <CommunityPanel key={target.id} account={account} publication={target.pid} focusId={target.id} operator={actor}/>
    </div>}
    <section hidden={!!target} aria-label="社区评论与回应" className="fw-stack fw-community">
      {ledger&&<div className="cp-toolbar">
        {focusId||ledger.historical?<h3>{focusId?'原评论 · '+ledger.title:'社区评论'}</h3>:
          <div className="fw-options" role="group" aria-label="评论范围">
            <button type="button" disabled={busy} aria-pressed={!grouped} onClick={()=>{setGrouped(false);setNotice('')}}>本作品</button>
            <button type="button" disabled={busy} aria-pressed={grouped} onClick={()=>{setGrouped(true);setNotice('')}}>跨作品话题</button>
          </div>}
        {ledger.simulation&&<small className="fw-tag" title="演练评论仅用于本地回访，不向平台发送消息。">演练</small>}
        {!focusId&&!grouped&&!ledger.historical&&ledger.batches.length>0&&<button type="button" className="sm-btn" disabled={busy}
          onClick={()=>setAdding(!adding)}>{adding?'收起导入':'导入评论文件'}</button>}
        {!ledger.historical&&<label className="cp-actor">操作人<input className="sm-field" value={actor}
          onChange={e=>setActor(e.target.value)} placeholder="提交前填写" maxLength={100}/></label>}
        {!grouped&&<button type="button" className="fw-link" disabled={busy} onClick={()=>void run(load)}>刷新评论</button>}
      </div>}
      {busy&&<p role="status">正在核对评论…</p>}
      {error&&<p role="alert">{error}</p>}{notice&&<p role="status">{notice}</p>}
      {ledger&&<fieldset disabled={busy}><div className="fw-stack">
        {ledger.historical&&<p>原作品绑定已变化，仅可查看历史评论。</p>}
        {grouped&&!ledger.historical&&<CommunityTopics inactive={!!target} path={path} account={account} generation={ledger.generation}
          actor={actor} inspect={(pid,id)=>setTarget({ pid,id })}/>}
        <div hidden={grouped&&!ledger.historical} className="fw-stack">
          {!ledger.historical&&!focusId&&<section className="fw-stack" hidden={!showImport}>
            <h4>导入评论文件</h4>
            <form onSubmit={ingest}>
              <label className="fw-span">评论文件<input className="sm-field" type="file" name="file" accept=".txt,.csv,.json" required/></label>
              <label>分析问题<input className="sm-field" name="question" placeholder="读者最关心什么？" required/></label>
              <label>样本范围和遗漏<input className="sm-field" name="coverage" placeholder="首日热评，未含折叠回复" required/></label>
              <details><summary>文件要求 · UTF-8，最多 1 MB、3,000 条</summary>
                <p>TXT 每行一条，CSV 含表头，JSON 使用数组。正文列 text 或 content，可附 id、author、time、quote、parentId、topic。匿名评论按原文和语境去重。</p></details>
              <button className="sm-btn sm-btn--primary" disabled={!actor.trim()}>导入到此作品</button>
              {!actor.trim()&&<p>填写操作人后即可导入。</p>}
            </form>
          </section>}
          {ledger.batches.length>0&&<>
            <div className="cp-workspace" data-open={opened} data-focus={!!focusId}>
              <div hidden={!!focusId} className="cp-filters">
                <input className="sm-field" type="search" placeholder="搜索评论、作者或话题" aria-label="搜索评论" value={query}
                  onChange={(e)=>{setQuery(e.target.value);setSelected('');setPage(0)}}/>
                <SettingsSelect label="处理状态" value={progress} options={[{ label:'全部状态',value:'' },
                  ...Object.entries(states).map(([value,label])=>({ value,label:ledger.simulation&&value==='reported'?'已登记演练回执':label }))]}
                onChange={(value)=>{setProgress(value);setPage(0);setSelected('')}}/>
                <SettingsSelect label="样本批次" value={batch} options={[{ label:'全部批次',value:'' },
                  ...ledger.batches.map(b=>({ value:b.id,label:b.question+' · '+b.name }))]}
                onChange={(id)=>{setBatch(id);setTopic('');setSelected('');setPage(0)}}/>
                <SettingsSelect label="话题与样本量" value={topic} onChange={(name)=>{setTopic(name);setSelected('');setPage(0)}}
                  options={[{ label:'全部话题',value:'' },...Array.from(counts,([name,count])=>({ value:name,label:name+' · '+count }))]}/>
                <label><input type="checkbox" checked={counter} onChange={(e)=>{setCounter(e.target.checked);setSelected('');setPage(0)}}/>只看反例</label>
              </div>
              <div className="cp-pair">
                <div className="cp-list" hidden={!!focusId}>
                  <div className="fw-row"><h4>评论 · {matches.length}</h4><p>{current?'本批':'本作品'}待处理 {active.filter(s=>s.status==='new').length}</p></div>
                  {!matches.length&&<p>没有符合条件的样本。</p>}
                  <div role="group" aria-label="评论列表" className="fw-comments-list">
                    {visible.map(row=><button type="button" key={row.id} aria-pressed={row.id===item?.id}
                      onClick={()=>{setSelected(row.id);setMode(['draft','reviewed'].includes(row.status)?'拟答与回填':'归类');setError('');setNotice('')}}>
                      <small>{row.author||'匿名'} · {state(row)}{row.counterexample&&' · 反例'}</small>
                      <span>{row.text}</span><small>{row.topic}{row.signal&&' · 已转研究'}{row.idea&&' · 已存选题'}</small></button>)}
                  </div>
                  {lastPage>0&&<div className="fw-row">
                    <button className="sm-btn" type="button" disabled={!index} onClick={()=>setPage(index-1)}>上一页</button>
                    <span>{index+1} / {lastPage+1}</span>
                    <button className="sm-btn" type="button" disabled={index>=lastPage} onClick={()=>setPage(index+1)}>下一页</button>
                  </div>}
                </div>
                {item?<section className="fw-stack cp-detail">
                  {!focusId&&<button ref={back} className="fw-link cp-back" type="button" onClick={()=>setSelected('')}>返回评论列表</button>}
                  <div className="fw-row"><h3>{origin?.question||item.topic}</h3><span className="fw-tag">{state(item)}</span></div>
                  <p>{item.author||'匿名'} · {item.time?localStamp(item.time):'时间缺失'}{item.counterexample&&' · 反例'}</p>
                  <blockquote>{item.text}</blockquote>
                  {item.parent&&<p>回复对象 · {item.parent}</p>}{item.quote&&<p>引用 · {item.quote}</p>}
                  {item.signal&&<a href={'#/ideas/signal/'+item.signal}>查看研究信号及归属</a>}
                  {!ledger.historical&&item.status!=='withdrawn'&&<>
                    <div className="fw-options" role="group" aria-label="评论操作">
                      {['归类','拟答与回填','补拍','更正',...(ledger.original?['改编教程']:[])].map(label=><button type="button" aria-pressed={mode===label} key={label}
                        onClick={()=>setMode(label)}>{label}</button>)}
                    </div>
                    {mode==='补拍'&&<CaptureFollowup key={'capture:'+item.id+':'+item.revision} comment={item.id} account={account} generation={ledger.generation}/>}
                    <form hidden={mode==='补拍'} key={'decision:'+item.id+':'+item.revision} onSubmit={decide}>
                      <button hidden disabled type="submit"/>
                      <div className="cp-classify fw-span" hidden={mode!=='归类'}>
                        <label>话题<input className="sm-field" name="topic" defaultValue={item.topic}/></label>
                        <label><input type="checkbox" name="counter" defaultChecked={item.counterexample}/>反例</label>
                      </div>
                      {mode==='改编教程'&&<div className="fw-stack fw-span">
                        <details><summary>核对原稿 · {ledger.title}</summary><p style={{ whiteSpace:'pre-wrap' }}>{ledger.original}</p></details>
                        <label>教程步骤，每行一步<textarea className="sm-field" name="tutorial" required maxLength={4000} rows={7}
                          defaultValue={item.tutorial?.content} /></label>
                      </div>}
                      <label className="fw-span">处置理由与事实依据<input className="sm-field" name="reason" required/></label>
                      {mode==='改编教程'&&<button className="sm-btn" value="tutorial" disabled={!actor.trim()}>保存关联教程草稿</button>}
                      <div className="sm-actions" hidden={mode!=='归类'}>
                        <button className="sm-btn sm-btn--primary" value="classify" disabled={!actor.trim()}>更新归类</button>
                        {!item.signal&&<button className="sm-btn" value="research" disabled={!actor.trim()}>转为研究信号</button>}
                        {item.idea ? <button className="sm-btn" type="button" onClick={()=>openSavedIdea(item.idea!)}>打开已存选题</button> :
                          <button className="sm-btn" type="button" onClick={()=>void run(async()=>{
                            await post<{ id:string }>('/api/ideas',{ requestId:item.id,title:(ledger.simulation?'演练 · ':'')+item.topic+' · '+item.text.slice(0,64),
                              source:(ledger.simulation?'演练 · ':'')+'社区评论 '+item.id,note:(ledger.simulation?'演练评论 · ':'')+item.text+'\n原作品 '+ledger.link+'\n#/improvements/publication/'+publication,status:'pending' })
                            await load();setNotice('已存入选题库')
                          })}>存入选题库</button>}

                      </div>
                      <div className="fw-stack fw-span" hidden={mode!=='拟答与回填'}>
                        <label>人工拟答<textarea className="sm-field" name="reply" defaultValue={item.reply} placeholder="对照读者原话，写入已确认的事实和下一步。"/></label>
                        <button className="sm-btn sm-btn--primary" hidden={item.status==='reported'} value="draft" disabled={!actor.trim()}>保存拟答</button>
                        {item.status==='draft'&&<button className="sm-btn" value="review" disabled={!actor.trim()}>已核对账号、原作品、回复对象与文本</button>}
                        {item.status==='reviewed'&&<>
                          <p>已核对文本 · {item.reply}。{ledger.simulation?'仅登记演练结果，不向外部发送。':'请在有回复权限的账号下人工交付，结果未知时先查原记录。'}</p>
                          <label>人工回复链接或凭据<input className="sm-field" name="receipt"/></label>
                          <button className="sm-btn" value="receipt" disabled={!actor.trim()}>{ledger.simulation?'登记演练回执':'登记人工回执'}</button>
                        </>}
                      </div>
                      <div className="fw-stack fw-span" hidden={mode!=='更正'}>
                        <label>更正后的评论<textarea className="sm-field" name="correction"/></label>
                        <div className="sm-actions"><button className="sm-btn" value="correct" disabled={!actor.trim()}>更正原文</button>
                          <button className="sm-btn" value="withdraw" disabled={!actor.trim()}>撤回评论</button></div>
                      </div>
                    </form>
                  </>}
                  {item.tutorial&&<details><summary>教程草稿 v{item.tutorial.revision} · {item.tutorial.stale?'原意见已变，暂停引用':'待审'}</summary>
                    <p style={{ whiteSpace:'pre-wrap' }}>{item.tutorial.content}</p>
                    <p>原意见 v{item.tutorial.commentRevision} · {item.tutorial.comment}</p>
                    <a href={'#/improvements/publication/'+item.tutorial.source}>原作品 · {ledger.title}</a>
                    {item.tutorial.manuscriptId&&<p><a href={'#/manuscripts/'+item.tutorial.manuscriptId+'/'+item.tutorial.manuscriptVariantId}>查看原稿 · 取材自 v{item.tutorial.manuscriptRevision}</a></p>}
                    {item.tutorial.versionId&&<a href={'/api/creatives/versions/'+item.tutorial.versionId+'/files/body'}
                      target="_blank" rel="noreferrer">查看交付原文</a>}
                  </details>}
                  {item.receipt&&<p>{ledger.simulation?'演练回执':'人工回执'} · {item.receipt}</p>}
                  <details><summary>{focusId?'原评论出处':'样本范围 · 有效 '+active.length+' 条 · 已撤回 '+(samples.length-active.length)+' 条'}</summary>
                    {ledger.simulation&&<p>演练评论仅用于本地回访，不向平台发送消息。</p>}
                    {origin&&
                      <p>{origin.name} · {origin.coverage} · {origin.actor} · 原批次收录 {origin.added} · 重复 {origin.duplicates} · 缺正文 {
                        origin.missingText} · {localStamp(origin.received)}</p>}
                    {!focusId&&<p>缺时间 {active.filter(s=>!s.time).length} 条 · 缺作者 {active.filter(s=>!s.author).length} 条</p>}
                    {!ledger.simulation&&<a href={ledger.link} target="_blank" rel="noreferrer">打开原作品</a>}
                  </details>
                  <details><summary>处置记录 · {item.history.length}</summary>
                    <p>平台编号 {item.external||'未提供'}</p>
                    {item.history.map((h,i)=><p key={i}>{localStamp(h.at)} · {h.actor} · {ledger.simulation&&h.action==='receipt'?'登记演练回执':actions[h.action]} · {h.reason} · {h.body}
                      {h.action==='correct'&&' · 原文 '+h.before}</p>)}
                  </details>
                </section>:focusId&&<p>未找到原评论，请返回话题刷新。</p>}
              </div></div>
          </>}
        </div>
      </div></fieldset>}
    </section></>
}
