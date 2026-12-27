import { useEffect, useRef, useState } from 'react'
import { request } from '../lib/api'
import type { Feed } from '../lib/attention'
import { domains, rowSummary, taskKey } from '../lib/operationsInbox'
import './WorkspaceSearch.css'

type Results = Pick<Feed,'accountId'|'bindingGeneration'|'items'|'counts'|'unavailable'|'offset'|'next'|'previous'>
type Props = { accountId:string; generation:number|null; query:string; close:()=>void }

/** The parent keys this subtree by account, binding and term, including when a request is pending. */
export default function WorkspaceSearch({accountId,generation,query,close}:Props) {
  const [results,setResults]=useState<Results>()
  const [error,setError]=useState('')
  const [page,changePage]=useState({cursor:'',revision:0})
  const section=useRef<HTMLElement>(null)

  useEffect(()=>{
    const controller=new AbortController()
    const {signal}=controller
    const timer=window.setTimeout(async()=>{
      const params=new URLSearchParams({accountId,queue:'all',query,limit:'8'})
      if(generation!=null) params.set('bindingGeneration',String(generation))
      if(page.cursor)params.set('cursor',page.cursor)
      try{
        const result=await request<Results>('/api/operations-inbox/window?'+params,{signal})
        if(signal.aborted)return
        if(result.accountId!==accountId||result.bindingGeneration!==generation)throw Error('账号或绑定已变化，请重新搜索')
        setResults(result)
        if(page.revision)requestAnimationFrame(()=>{
          if(!signal.aborted) section.current?.querySelector<HTMLButtonElement>('.nav-item')?.focus()
        })
      }catch(e){
        if(!signal.aborted)setError(e instanceof Error?e.message:'任务暂时无法读取，请重试')
      }
    },page.revision?0:240)
    return ()=>{controller.abort();window.clearTimeout(timer)}
  },[query,accountId,generation,page])

  function load(cursor:string){
    setResults(undefined)
    setError('')
    changePage(previous=>({cursor,revision:previous.revision+1}))
  }
  return <section className="sidebar-group workspace-search" ref={section} aria-label={accountId?'本号任务与作品':'本地工作区任务与作品'}>
    <h2>{accountId?'本号任务与作品':'本地工作区的任务与作品'}</h2>
    {error?<><p role="alert">{error}</p><button type="button" className="nav-item" onClick={()=>load('')}>重新搜索本号</button></>:
      !results?<p role="status">正在查找本号记录…</p>:<>
        <p role="status">{results.items.length?
          '共 '+results.counts.all+' 条'+(results.counts.all>8?' · 当前 '+(results.offset+1)+'–'+(results.offset+results.items.length):''):
          '没有匹配的记录'}</p>
        {results.items.map(task=>{
          const key=taskKey(task)
          const summary=rowSummary(task)
          return <button type="button" key={key} className="nav-item workspace-hit"
            data-only-task={results.counts.all===1&&!results.unavailable.length?'yes':undefined}
            title={task.title+' · '+key} onClick={()=>{
            close()
            window.location.hash='/tasks/detail?'+new URLSearchParams({item:key,account:accountId,generation:String(generation??'')})
          }}>
            <span>{task.title}</span>
            <small>{domains[task.kind]??task.kind} · {summary.state}{/^\d+$/.test(task.revision)&&' · v'+task.revision}
              {task.context?.活动名称 && ' · '+task.context.活动名称}{results.items.some(other=>other!==task && other.title===task.title && other.kind===task.kind) && ' · '+task.id.slice(-6)}</small>
          </button>
        })}
        {results.unavailable.length>0&&<p>部分记录暂时无法读取，请稍后重试</p>}
        {(results.previous||results.next)&&<div className="workspace-hit-pages">
          {results.previous&&<button type="button" className="nav-item" onClick={()=>load(results.previous)}>上一页</button>}
          {results.next&&<button type="button" className="nav-item" onClick={()=>load(results.next)}>下一页</button>}
        </div>}
      </>}
  </section>
}
