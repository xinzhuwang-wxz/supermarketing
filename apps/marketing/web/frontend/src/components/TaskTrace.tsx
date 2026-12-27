import { localMoment } from '../lib/localMoment'
import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { ApiError, onAccountBindingChange, onAccountSelectionChange, request } from '../lib/api'
import { IconChevron, IconLayers } from './icons'
import { cycleDialogFocus } from '../lib/navigationFocus'
import { domains, rowSummary, states, taskNext, taskTitle, taskVersion, type Task } from '../lib/operationsInbox'
import './TaskTrace.css'

type Props = {
  accountId: string
  bindingGeneration: number | null
  accountName?: string
  task: Task
}
type RecordLink = Pick<Task,'id'|'kind'|'revision'|'status'|'target'> & { title?:string;relation?:string }
const relationships:Record<string,string> = {
  artwork:'配图', planned:'排期', created:'流程产出', launched:'触发执行', adopted:'采用结果',
  version:'关联版本', observed:'交付与观测', allocated:'来源与分配', work:'同一工作',
}
type Branch = 'events' | 'links' | 'plan'
type Page = { offset: number; total: number; next: string; previous: string }
type Query = { branch?: Branch; cursor?: string }
type Trace = RecordLink & {
  pages: Record<Branch,Page>
  branch: string
  cursor: string
  changeId: string
  accountId: string
  bindingGeneration: number | null
  at: string
  facts: [string,string][]
  plan: string[]
  events: [string,string][]
  links: RecordLink[]
  hasEarlier: boolean
}
function stamp(value: string) {
  return value && Number.isFinite(Date.parse(value)) ? localMoment(value) : ''
}

function TracePanel({ accountId,bindingGeneration,accountName,task,close }: Props & { close:()=>void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const heading = useId()
  const [data,setData] = useState<Trace>()
  const [history,setHistory] = useState<Partial<Record<Branch,Trace>>>({})
  const [query,load] = useState<Query>({})
  const [busy,setBusy] = useState(true)
  const [checkedAt,checked] = useState('')
  const focusPage = useRef<Branch | undefined>(undefined)
  useLayoutEffect(()=>{
    if(busy || !focusPage.current)return
    const pager=dialog.current?.querySelector<HTMLElement>('[data-trace-page="'+focusPage.current+'"]')
    focusPage.current=undefined
    if(pager){
      pager.focus({ preventScroll:true })
      pager.scrollIntoView({ block:'start' })
    }
  },[busy,history])
  const [error,setError] = useState('')
  const { kind,id,revision,changeId } = task
  useLayoutEffect(()=>{
    const element = dialog.current!
    element.showModal()
    return ()=>element.close()
  },[])
  useEffect(()=>{
    const controller = new AbortController()
    const invalidate = ()=>{ controller.abort(); close() }
    const stopSelection = onAccountSelectionChange(invalidate)
    const stopBinding = onAccountBindingChange((account)=>{ if(account===accountId)invalidate() })
    const { branch,cursor } = query
    const params = new URLSearchParams({ accountId,kind,taskId:id,revision })
    if(bindingGeneration!==null)params.set('bindingGeneration',String(bindingGeneration))
    if(changeId)params.set('changeId',changeId)
    if(branch && cursor){params.set('branch',branch);params.set('cursor',cursor)}
    void request<Trace>('/api/operations-inbox/trace?'+params,{ signal:controller.signal }).then((result)=>{
      if(controller.signal.aborted)return
      if(result.accountId!==accountId||result.bindingGeneration!==bindingGeneration||result.kind!==kind||
          result.id!==id||result.revision!==revision||(changeId && changeId!==result.changeId)||
          result.branch!==(branch||'')||result.cursor!==(cursor||''))throw new ApiError('任务范围已变化',409)
      if(branch)setHistory(old=>({ ...old,[branch]:result }))
      else setData(result)
      checked(stamp(new Date().toISOString()))
      setBusy(false)
    }).catch((reason)=>{
      if(controller.signal.aborted)return
      setBusy(false)
      if(reason instanceof ApiError && reason.status>=400 && reason.status<500){
        setData(undefined)
        setHistory({})
        checked('')
        setError(reason.status===412?'追踪记录已有更新，请重新读取。':
          [401,403].includes(reason.status)?'账号或授权已变化，请返回工作台核对。':
            '任务版本或可见范围已变化，请返回原记录核对。')
      } else setError(reason instanceof TypeError?'连接中断，请恢复连接后重试。':'暂时无法读取记录，请重试。')
    })
    return ()=>{controller.abort();stopSelection();stopBinding()}
  },[accountId,bindingGeneration,kind,id,revision,changeId,query,close])

  function read(next:Query){
    focusPage.current=next.branch
    setBusy(true)
    setError('')
    load(next)
  }
  const retry = <div className="sm-actions"><p role="alert">{error}</p>
    <button className="sm-btn" type="button" onClick={()=>read(data?{ ...query }:{})}>重新读取</button>
    {!data&&<button className="sm-btn sm-btn--ghost" type="button" onClick={close}>返回任务</button>}
  </div>
  function pages(key:Branch, label:string, render:(value:Trace)=>React.ReactNode){
    if(!data)return null
    const older=history[key]
    const page=(older||data).pages[key]
    return <>
      {data.pages[key].next&&<div className="sm-trace-pager" data-trace-page={key} tabIndex={-1}>
        <div className="sm-actions">
          {older&&<button type="button" className="sm-btn sm-btn--ghost" disabled={busy}
            onClick={()=>{focusPage.current=key;setHistory(old=>({ ...old,[key]:undefined }));setError('')}}>回到首屏</button>}
          {page.previous&&<button type="button" className="sm-btn" disabled={busy}
            onClick={()=>read({ branch:key,cursor:page.previous })}>上一页</button>}
          {page.next&&<button type="button" className="sm-btn" disabled={busy}
            onClick={()=>read({ branch:key,cursor:page.next })}>{label}</button>}
          <span className="sm-trace-meta" role="status">
            {busy&&query.branch===key?'正在读取…':
              '第 '+(page.offset+1)+'–'+(page.offset+(older||data)[key].length)+' 条，共 '+page.total+' 条'}
          </span>
        </div>
        {error&&query.branch===key&&retry}
      </div>}
      {render(older||data)}
    </>
  }
  const links=(value:Trace)=>value.links.map((link,i)=><a className="sm-trace-link" key={i} href={link.target} onClick={close}>
    <span>{taskTitle({ ...link, title:link.title || domains[link.kind] })}
      <small>{relationships[link.relation || ''] || '相关'} · {domains[link.kind]}
        {taskVersion(link) && ' · '+taskVersion(link)}</small>
    </span>
    <small>{states[link.status]}</small><IconChevron size={15}/>
  </a>)
  const summary = rowSummary(task)
  const labels = ['账号包','方法','预算']
  const visible = data?.facts.filter(([name])=>labels.includes(name)) ?? []
  const records = data?.facts.filter(([name])=>!labels.includes(name)) ?? []
  const version = taskVersion(task)
  return createPortal(<dialog ref={dialog} className="sm-task-trace" aria-labelledby={heading}
    onClick={(event)=>{
      if(event.target!==event.currentTarget)return
      const box=event.currentTarget.getBoundingClientRect()
      if(event.clientX<box.left||event.clientX>box.right||event.clientY<box.top||event.clientY>box.bottom)close()
    }}
    onKeyDown={cycleDialogFocus} onCancel={(event)=>{event.preventDefault();close()}}>
    <header className="sm-actions">
      <h2 className="sm-section-title" id={heading}>关联与进度</h2>
      <button type="button" className="sm-btn sm-btn--ghost" onClick={close}>关闭</button>
    </header>
    <div className="sm-trace-scroll">
      {!data?(error?retry:<p role="status">正在核对原记录…</p>):<>
        <section>
          <div className="sm-trace-meta">{domains[kind]} · {summary.state}{data.at?' · '+stamp(data.at):''}</div>
          <h3 className="sm-section-title">{taskTitle(task)}</h3>
          {summary.result && <p>{summary.result}</p>}
          <p className="sm-trace-meta">{error?'上次核对':'已核对'} · {checkedAt}</p>
          {data.target&&<a href={data.target} onClick={close}>{taskNext(task)||'查看原记录'}</a>}
        </section>
        <section>
          <h3 className="sm-section-title">任务信息</h3>
          <dl>
            <div><dt>经营账号</dt><dd>{accountId ? accountName || '当前经营账号' : '本地工作区'}</dd></div>
            {version&&<div><dt>任务版本</dt><dd>{version}</dd></div>}
            {task.context?.活动名称 && <div><dt>所属活动</dt><dd>{task.context.活动名称}</dd></div>}
            {visible.map(([name,value])=>value&&<div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}
          </dl>
        </section>
        {!!data.links.length&&<section>
          <h3 className="sm-section-title">关联记录</h3>
          {pages('links','更多关联记录',links)}
        </section>}
        {!!data.plan.length&&<section>
          <h3 className="sm-section-title">{kind==='manuscript'?'交稿检查':'计划与依据'}</h3>
          {pages('plan','更早的计划',value=>value.plan.map((line,i)=><p key={i}>{line}</p>))}
        </section>}
        {(accountId || (!version && revision) || records.length>0) && <details>
          <summary>核对关联编号</summary>
          <dl>
            {accountId && <div><dt>账号编号</dt><dd>{accountId}</dd></div>}
            {bindingGeneration!==null && <div><dt>账号授权版本</dt><dd>{bindingGeneration}</dd></div>}
            {!version && revision && <div><dt>原版标识</dt><dd>{revision}</dd></div>}
            {records.map(([name,value])=>value&&<div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}
          </dl>
        </details>}
        {!!data.events.length&&<details>
          <summary>操作记录 · {data.pages.events.total} 条</summary>
          {pages('events','更早的事件',value=><ol>{value.events.map(([at,event],i)=><li key={i}>
            {at&&<time className="sm-trace-meta">{stamp(at)}</time>}<span>{event}</span>
          </li>)}</ol>)}
        </details>}
      </>}
    </div>
  </dialog>,document.body)
}

function TraceLauncher(props:Props){
  const [opened,setOpened]=useState(false)
  const close=useCallback(()=>setOpened(false),[])
  return <>
    <button type="button" className="sm-btn sm-btn--ghost sm-trace-open" aria-haspopup="dialog"
      aria-label="展开关联与进度" onClick={()=>setOpened(true)}><IconLayers size={16}/>关联与进度</button>
    {opened&&<TracePanel {...props} close={close}/>}
  </>
}

export default function TaskTrace(props:Props){
  const { accountId,bindingGeneration,task }=props
  const identity=JSON.stringify([accountId,bindingGeneration,task.kind,task.id,task.revision,task.changeId])
  return <TraceLauncher key={identity} {...props}/>
}
