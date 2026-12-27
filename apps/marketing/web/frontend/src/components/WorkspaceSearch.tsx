import { useEffect, useRef, useState } from 'react'
import { ApiError, request } from '../lib/api'
import type { Feed } from '../lib/attention'
import { domains, rowSummary, taskKey, taskTitle, taskSource, taskVersion } from '../lib/operationsInbox'
import './WorkspaceSearch.css'

type Results = Pick<Feed,'accountId'|'bindingGeneration'|'items'|'counts'|'unavailable'|'offset'|'next'|'previous'>
type Props = { accountId:string; generation:number|null; query:string; close:()=>void }

/** The parent keys this subtree by account, binding and term, including when a request is pending. */
export default function WorkspaceSearch({ accountId,generation,query,close }:Props) {
  const [results,setResults]=useState<Results>()
  const [error,setError]=useState('')
  const [page,changePage]=useState({ cursor:'',revision:0 })
  const section=useRef<HTMLElement>(null)

  useEffect(()=>{
    const controller=new AbortController()
    const { signal }=controller
    const timer=window.setTimeout(async()=>{
      const params=new URLSearchParams({ accountId,queue:'all',query,limit:'8' })
      if(generation!=null) params.set('bindingGeneration',String(generation))
      if(page.cursor)params.set('cursor',page.cursor)
      try{
        const result=await request<Results>('/api/operations-inbox/window?'+params,{ signal })
        if(signal.aborted)return
        if(result.accountId!==accountId||result.bindingGeneration!==generation)throw new ApiError('账号已变化',409)
        setResults(result)
        if(page.revision)requestAnimationFrame(()=>{
          if(!signal.aborted) section.current?.querySelector<HTMLButtonElement>('.nav-item')?.focus()
        })
      }catch(e){
        if(!signal.aborted)setError(e instanceof ApiError && [401,403,409].includes(e.status)
          ? '账号或权限已变化，请重新选择账号' : '暂时无法读取任务，请检查连接后重试')
      }
    },page.revision?0:240)
    return ()=>{controller.abort();window.clearTimeout(timer)}
  },[query,accountId,generation,page])

  function load(cursor:string){
    setResults(undefined)
    setError('')
    changePage(previous=>({ cursor,revision:previous.revision+1 }))
  }
  return <section className="sidebar-group workspace-search" ref={section} aria-label={accountId?'本号任务与作品':'本地工作区任务与作品'}>
    <h2>{accountId?'本号任务与作品':'本地工作区的任务与作品'}</h2>
    {error?<><p role="alert">{error}</p><button type="button" className="nav-item" onClick={()=>load('')}>重新搜索</button></>:
      !results?<p role="status">正在查找任务与作品…</p>:<>
        <p role="status">{results.items.length?
          '共 '+results.counts.all+' 条'+(results.counts.all>8?' · 当前 '+(results.offset+1)+'–'+(results.offset+results.items.length):''):
          '没有匹配的记录'}</p>
        {results.items.map((task, index)=>{
          const title = taskTitle(task)
          const same = results.items.some(other=>other!==task && taskTitle(other)===title && other.kind===task.kind)
          const at = task.at && Number.isFinite(Date.parse(task.at)) ? new Date(task.at).toLocaleString('zh-CN', {
            month:'numeric', day:'numeric', hour:'2-digit', minute:'2-digit', hour12:false,
          }) : ''
          const key=taskKey(task)
          const summary=rowSummary(task)
          return <button type="button" key={key} className="nav-item workspace-hit"
            data-only-task={results.counts.all===1&&!results.unavailable.length?'yes':undefined}
            title={title} onClick={()=>{
              close()
              window.location.hash='/tasks/detail?'+new URLSearchParams({ item:key,account:accountId,generation:String(generation??'') })
            }}>
            <span>{title}</span>
            <small>{[taskSource(task) || domains[task.kind], summary.state, taskVersion(task),
              at, task.context?.活动名称].filter(Boolean).join(' · ')}</small>
            {same && <small>第 {results.offset+index+1} 条{summary.result && ' · ' + summary.result}</small>}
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
