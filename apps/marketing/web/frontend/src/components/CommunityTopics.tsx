import { localStamp } from './signalView'
import { useEffect, useRef, useState } from 'react'
import { request } from '../lib/api'
import { formText } from '../lib/inputText'
import './CommunityTopics.css'

type Source = {
  publicationId:string
  title:string
  link:string
  id:string
  text:string
  author:string
  time:string
  parent:string
  quote:string
  batch:string
  counterexample:boolean
  coverage:string
  duplicates:number
  missingText:number
}
type Receipt = { signal:string; version:number; actor:string; reason:string }
type Group = Partial<Receipt> & {
  counts:{ publications:number;works:number;unknownWorks:number }
  filters:{ topic:string; question:string }
  samples:Source[]
  id:string
  digest:string
  current?:boolean
}
type View = {
  account:string
  generation:number
  source:string
  groups:Group[]
  missingDates:number
  savedRanges:(Receipt & { id:string;topic:string;question:string;start:string;end:string })[]
  history:(Receipt & { topic:string; question:string })[]
}
type Props = {
  path:string
  account:string
  generation:number
  actor:string
  inactive:boolean
  inspect:(pid:string,id:string)=>void
}

export default function CommunityTopics({ path,account,generation,actor,inspect,inactive }:Props){
  const back=useRef<HTMLButtonElement>(null)
  const [range,setRange]=useState({ start:'',end:'' })
  const [refresh,setRefresh]=useState(0)
  const [view,setView]=useState<View>()
  const [error,setError]=useState('')
  const [selected,setSelected]=useState('')
  const [counter,setCounter]=useState(false)
  const [busy,setBusy]=useState(false)
  const [notice,setNotice]=useState('')
  const [page,setPage]=useState(0)
  const url=path+'/topics'
  useEffect(()=>{
    if(inactive)return
    const controller=new AbortController()
    const params=new URLSearchParams({ accountId:account })
    if(range.start)params.set('start',range.start)
    if(range.end)params.set('end',range.end)
    request<View>(url+'?'+params,{ signal:controller.signal }).then((data)=>{
      if(data.account!==account||data.generation!==generation)throw Error('账号或绑定已变化，请刷新评论')
      if(!controller.signal.aborted)setView(data)
    }).catch((e)=>{if(!controller.signal.aborted)setError(e.message)})
    return ()=>controller.abort()
  },[account,generation,url,range,refresh,inactive])

  function reload(){
    setError('');setView(undefined);setPage(0);setRefresh(n=>n+1)
  }
  const group=selected?view?.groups.find(g=>g.id===selected):view?.groups[0]
  useEffect(()=>{
    if(selected&&group&&!inactive)back.current?.focus()
  },[selected,group,inactive])
  const samples=group?.samples??[]
  const exceptions=samples.filter(s=>s.counterexample)
  const representative=samples.find(s=>!s.counterexample)
  const featured=[representative,exceptions[0]].filter((s):s is Source=>!!s)
  const visible=counter?exceptions:[...featured,...samples.filter(s=>!featured.includes(s))]
  const batches=new Map(samples.map(s=>[s.batch,s]))
  async function save(reason:string){
    if(!group||busy)return
    setBusy(true);setError('');setNotice('')
    try{
      const result=await request<Receipt & { replayed:boolean }>(url+'/research',{
        method:'POST',headers:{ 'Content-Type':'application/json' },
        body:JSON.stringify({ accountId:account,bindingGeneration:generation,actor,reason,
          start:range.start||null,end:range.end||null,groupId:group.id,digest:group.digest }),
      })
      setNotice((result.replayed?'已查回原研究信号':'已保存研究信号')+' · 第 '+result.version+' 版')
      reload()
    }catch(e){setError(e instanceof Error?e.message:String(e))}
    finally{setBusy(false)}
  }
  function choose(id:string){
    setSelected(id);setCounter(false);setPage(0);setNotice('');setError('')
  }
  return <fieldset className="community-topics" disabled={busy}>
    <div className="cp-workspace" data-open={!!selected&&group?.id===selected}>
      {error&&<p role="alert">{error}</p>}
      {notice&&<p role="status">{notice}</p>}
      {!view&&!error&&<p role="status">正在核对本号评论…</p>}
      <div className="cp-pair">
        <div className="cp-list">
          <div className="fw-row">
            <h4>跨作品话题{view&&' · '+view.groups.length+' 组'}</h4>
            <button type="button" className="fw-link" onClick={()=>{setNotice('');reload()}}>刷新话题</button>
          </div>
          <details>
            <summary>{range.start||range.end?(range.start||'不限')+' 至 '+(range.end||'不限'):'按评论日期筛选'}</summary>
            <div className="cp-dates">
              {(['start','end'] as const).map(key=><label key={key}>{key==='start'?'评论起日':'评论止日'}
                <input type="date" className="sm-field" value={range[key]} onChange={(e)=>{
                  setRange({ ...range,[key]:e.target.value });choose('');reload()
                }}/></label>)}
              {(range.start||range.end)&&<button className="fw-link" type="button" onClick={()=>{
                setRange({ start:'',end:'' });choose('');reload()
              }}>清空日期</button>}
            </div>
            {view&&<p>按来源所记日期筛选，缺少可识别日期的 {view.missingDates} 条不计入限定时段。</p>}
          </details>
          {view&&<>
            {selected&&!group&&<p role="status">原组已无有效样本，请选择其他话题。</p>}
            {view.groups.length>0?<div className="fw-comments-list" role="group" aria-label="话题与分析问题">
              {view.groups.map(g=><button key={g.id} type="button" aria-pressed={g===group} onClick={()=>choose(g.id)}>
                <small>{g.filters.topic} · {g.signal?(g.current?'已转研究':'待更新信号'):'待研判'}</small>
                <span>{g.filters.question}</span>
                <small>{g.samples.length} 条评论 · {g.samples.filter(s=>s.counterexample).length} 条反例</small>
              </button>)}
            </div>:<p>所选范围内没有有效话题。</p>}
            {view.savedRanges.length>0&&<details>
              <summary>查回其他日期的研究信号 · {view.savedRanges.length}</summary>
              {view.savedRanges.map(r=><div className="fw-row" key={r.id}>
                <a href={'#/ideas/signal/'+r.signal}>{r.topic} · {r.question} · 第 {r.version} 版</a>
                <button className="fw-link" type="button" onClick={()=>{
                  setRange({ start:r.start,end:r.end });setSelected(r.id);setCounter(false);setNotice('');reload()
                }}>查看 {r.start||'不限'} 至 {r.end||'不限'}</button>
              </div>)}
            </details>}
            {view.history.map(row=><p key={row.signal}>{row.topic} · {row.question} · 样本已全部退出 · <a href={'#/ideas/signal/'+row.signal}>查回原信号</a></p>)}
          </>}
        </div>
        {view&&group&&<section className="fw-stack cp-detail" key={group.id}>
          <button ref={back} type="button" className="fw-link cp-back" onClick={()=>choose('')}>返回话题列表</button>
          <div className="fw-row">
            <h3>{group.filters.question}</h3>
            <label><input type="checkbox" checked={counter} onChange={(e)=>{setCounter(e.target.checked);setPage(0)}}/>只看反例</label>
          </div>
          <div className="cp-metrics">
            <strong>{samples.length} 条评论 · {exceptions.length} 条反例</strong>
            <p>{group.counts.publications} 条发表记录 · 已确认 {group.counts.works} 部独立原作
              {group.counts.unknownWorks>0&&' · '+group.counts.unknownWorks+' 条原作待核'}</p>
          </div>
          {group.signal&&<p><a href={'#/ideas/signal/'+group.signal}>查看研究信号 · 第 {group.version} 版</a> · {group.actor} · {group.reason}</p>}
          {!group.current&&<form className="cp-research" onSubmit={(e)=>{e.preventDefault();void save(formText(new FormData(e.currentTarget),'reason'))}}>
            <label>研究理由 · 纳入本组全部 {samples.length} 条，含反例
              <input required className="sm-field" name="reason" maxLength={500} placeholder="哪些读者需求值得进一步核实？"/></label>
            <button disabled={!actor.trim()} className="sm-btn sm-btn--primary">{group.signal?'更新原研究信号':'整组转为研究信号'}</button>
          </form>}
          <div className="community-topic-rows">
            {visible.slice(page*10,page*10+10).map(s=><div key={s.id}>
              <div className="fw-row"><strong>{s.counterexample?'反例 · ':s===representative?'样本示例 · ':''}{s.title}</strong>
                <button className="fw-link" type="button" onClick={()=>{setView(undefined);setPage(0);setNotice('');setError('');setSelected(group.id);inspect(s.publicationId,s.id)}}>处置原评论</button></div>
              <p>{s.author||'匿名'} · {s.time?localStamp(s.time):'时间缺失'}</p>
              <div>{s.text}</div>
              {s.parent&&<p>回复对象 · {s.parent}</p>}{s.quote&&<p>引用 · {s.quote}</p>}
            </div>)}
            {!visible.length&&<p>本组暂无反例。</p>}
          </div>
          {visible.length>10&&<div className="fw-row">
            <button className="sm-btn" type="button" disabled={!page} onClick={()=>setPage(page-1)}>上一页</button>
            {page+1} / {Math.ceil(visible.length/10)}
            <button className="sm-btn" type="button" disabled={(page+1)*10>=visible.length} onClick={()=>setPage(page+1)}>下一页</button>
          </div>}
          <details><summary>覆盖与遗漏 · {batches.size} 个原批次</summary>
            <p>{view.source==='simulation'?'演练':view.source==='manual'?'人工登记':'导入作品'} · 按话题和分析问题合并 · 同来源缺少可识别日期 {view.missingDates} 条</p>
            {Array.from(batches.values(),s=><p key={s.batch}>{s.title} · {s.coverage} · 批内重复 {s.duplicates} · 缺正文 {s.missingText}</p>)}
          </details>
        </section>}
      </div>
    </div>
  </fieldset>
}
