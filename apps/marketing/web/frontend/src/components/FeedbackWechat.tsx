import { useEffect, useId, useState } from 'react'
import { onAccountBindingChange, onAccountSelectionChange, request } from '../lib/api'
import { shanghaiTime } from '../lib/receiptTime'
import './FeedbackWechat.css'

type RecordItem = {
  accountId:string
  bindingGeneration:number
  originalGeneration:number
  operationId:string
  originalTitle:string
  publishedAt:string
  observedAt:string
  workId:string
  feedbackEligible:boolean
}
type Page = { accountId:string; bindingGeneration:number; items:RecordItem[]; nextCursor:string|null }
type Props = {
  account:string
  generation:number
  linked:Set<string>
  submit:(operation:string)=>void
}

export default function FeedbackWechat(props: Props) {
  return <WechatRecords key={JSON.stringify([props.account, props.generation])} {...props} />
}

function WechatRecords({ account,generation,linked,submit }:Props) {
  const group = useId()
  const [title,setTitle] = useState('')
  const [date,setDate] = useState('')
  const [stale,setStale] = useState(false)
  const [cursors,setCursors]=useState([''])
  const [operation,setOperation]=useState('')
  const [page,setPage]=useState<Page>()
  const [error,setError]=useState('')
  const [revision,setRevision]=useState(0)
  const cursor=cursors.at(-1)??''
  useEffect(()=>{
    const controller=new AbortController()
    const invalidate = () => {
      controller.abort()
      setStale(true)
      setPage(undefined)
      setOperation('')
    }
    const selection = onAccountSelectionChange(invalidate)
    const binding = onAccountBindingChange((id) => { if (id === account) invalidate() })
    const params=new URLSearchParams({ accountId:account,bindingGeneration:String(generation) })
    if(cursor)params.set('cursor',cursor)
    request<Page>('/api/publish/wechat-oa/readbacks?'+params,{ signal:controller.signal, cache: 'no-store' }).then((result)=>{
      if(controller.signal.aborted)return
      if(result.accountId!==account||result.bindingGeneration!==generation)throw Error('账号已变化，请重新打开作品反馈')
      setPage(result)
    }).catch(()=>{
      if(!controller.signal.aborted)setError('无法读取本号核实记录，请核对账号和绑定后刷新。')
    })
    return ()=>{controller.abort();selection();binding()}
  },[account,generation,cursor,revision])
  if (stale) return <p role="alert">账号或绑定已变化，请重新打开作品反馈。</p>
  const items = (page?.items ?? [])
    .filter(row => row.feedbackEligible === true && row.accountId === account && row.bindingGeneration === generation &&
      /^[a-f0-9]{32}$/.test(row.operationId) && /^[1-9]\d{0,30}_1$/.test(row.workId) && typeof row.originalTitle === 'string')
    .map(row => ({ ...row, published: shanghaiTime(row.publishedAt) }))
    .sort((a,b) => b.published.localeCompare(a.published))
  const dates = [...new Set(items.map(row => row.published.slice(0,10)).filter(Boolean))]
  const matches = items.filter(row => row.published.startsWith(date) &&
    row.originalTitle.toLowerCase().includes(title.trim().toLowerCase()))
  const selected = items.find(row => row.operationId === operation)
  function load(next:string[]){
    setPage(undefined);setError('');setCursors(next);setOperation('');setRevision(n=>n+1)
    setTitle('');setDate('')
  }
  return <section className="fw-editor" aria-label="关联公众号原操作">
    <div className="fw-row"><h3>关联公众号原操作</h3>
      <button className="sm-btn" type="button" onClick={()=>load([''])}>刷新本地记录</button>
    </div>
    <p>已核实本号单篇发表记录及标题。公开访问、正文、图片和发布人未核实。时间均为上海时间。</p>
    {error?<p role="alert">{error}</p>:!page?<p role="status">正在读取本地核实记录…</p>:<>
      {items.length > 0 && <div className="fw-wechat-search">
        <label>发表日期<select className="sm-field" value={date} onChange={(e)=>{setDate(e.target.value);setOperation('')}}>
          <option value="">全部日期</option>
          {dates.map(day=><option key={day}>{day}</option>)}
        </select></label>
        <label>作品标题<input className="sm-field" type="search" placeholder="搜索本页标题" value={title}
          onChange={(e)=>{setTitle(e.target.value);setOperation('')}}/></label>
      </div>}
      <div className="fw-row"><p role="status">第 {cursors.length} 页 · 匹配 {matches.length} / {items.length} 篇</p>
        {(cursor||page.nextCursor)&&<div className="sm-actions">
          <button type="button" className="sm-btn" disabled={!cursor} onClick={()=>load(cursors.slice(0,-1))}>上一页</button>
          <button type="button" className="sm-btn" disabled={!page.nextCursor} onClick={()=>load([...cursors,page.nextCursor!])}>下一页</button>
        </div>}</div>
      {matches.length ? <div className="fw-wechat-list" role="radiogroup" aria-label="本号已核实记录">
        {matches.map(row=><label key={row.operationId}>
          <input type="radio" name={group} checked={operation===row.operationId} onChange={()=>setOperation(row.operationId)}/>
          <span><strong>{row.originalTitle}</strong>
            <span className="fw-wechat-meta"><span>发表 {row.published.slice(0,16)||'时间未知'}</span>
              <span>作品 {row.workId.length>8?'…':''}{row.workId.slice(-8)}</span></span>
          </span>
          <span>{linked.has(row.operationId)?'已关联':'未关联'}</span>
        </label>)}
      </div> : <p>{items.length?'本页没有匹配作品，请调整标题或日期。':'本页暂无可关联记录。可在发布中心核对原存稿，或填写原操作编号。'}</p>}
      {selected && <div role="status" className="fw-wechat-selection">
        <strong>已选 · {selected.originalTitle}</strong>
        <p>发表 {selected.published||'时间未知'} · {linked.has(operation)?'已关联':'未关联'}</p>
        <p>{selected.originalGeneration!==generation&&'已重新核对身份 · '}核实于 {shanghaiTime(selected.observedAt)||'未知时间'}</p>
      </div>}
    </>}
    <form onSubmit={(event)=>{event.preventDefault();submit(operation)}}>
      <details><summary>按发布编号查找</summary>
        <label className="fw-span">原发布操作编号<input className="sm-field" required pattern="[0-9a-f]{32}" maxLength={32}
          value={operation} onChange={e=>setOperation(e.target.value.trim())} placeholder="选择记录或输入 32 位操作编号"/></label>
      </details>
      <button className="sm-btn sm-btn--primary" disabled={!/^[0-9a-f]{32}$/.test(operation)}>
        {linked.has(operation)?'核对并打开已有作品':'确认关联原操作'}</button>
    </form>
  </section>
}
