import { useState } from 'react'
import { ApiError, request } from '../lib/api'
import type { Fields } from '../lib/skillsFlow'
import { appendDailyStories, parseDailySnapshot, snapshotLimit, type DailySnapshot, type DailyScope } from '../lib/skillsFlowDailyHot'

type Props = {data:Fields; setData:(value:Fields)=>void}

type History = {id:string; label:string; checkedAt:string; items:{id:string; title:string}[]}
type Receipt = {scope:Omit<DailyScope,'flowRevision'|'subscriptions'>; receipt:string; snapshot:unknown; history?:History[]}

export function DailyHotPicker({data,setData,scope}:Props & {scope?:DailyScope}) {
  const [snapshot,setSnapshot] = useState<DailySnapshot>()
  const [selected,select] = useState<string[]>([])
  const [sourceKeys,setSourceKeys] = useState<string[]>([])
  const [busy,setBusy] = useState(false)
  const [error,setError] = useState('')
  const [notice,setNotice] = useState('')
  const [origin,setOrigin] = useState('')
  const [history,setHistory] = useState<History[]>([])
  const storage = 'sm:daily-hot:'+location.pathname+':'+JSON.stringify(scope && {...scope,subscriptions:undefined})
  const [pending,setPending] = useState(()=>{
    try { return sessionStorage.getItem(storage) || '' } catch { return '' }
  })
  function show(result:DailySnapshot,source:string,previous:History[]=[]) {
    setHistory(previous)
    setSnapshot(result); setOrigin(source)
    select([])
  }
  async function fetchCharts(action:'check'|'readLast'|'readRequest') {
    if (!scope || busy) return
    const {accountId,subscriptions,...context}=scope
    if (action==='check' && (!sourceKeys.length || sourceKeys.some(key=>!subscriptions.some(row=>row.key===key)))) {
      setError('请勾选本次要读取的已授权订阅')
      return
    }
    let requestId = pending
    const keys = [...sourceKeys].sort()
    if (action==='check') {
      try { requestId ||= sessionStorage.getItem(storage) || '' } catch { /* Keep in memory. */ }
      requestId ||= crypto.randomUUID()
      setPending(requestId)
      try { sessionStorage.setItem(storage,requestId) } catch { /* Same editor can recover. */ }
    }
    setBusy(true);setError('');setNotice('')
    try {
      const result = await request<Receipt>('/api/skills-flow/editorial/daily-hot?accountId='+encodeURIComponent(accountId),{
        method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({...context,action,...(action==='check'?{requestId,confirmed:true,sourceKeys:keys}:action==='readRequest'?{requestId}:{})}),
      })
      if (!result.receipt || result.scope.accountId!==accountId || result.scope.flowId!==scope.flowId ||
          result.scope.bindingGeneration!==scope.bindingGeneration || result.scope.version!==scope.version ||
          result.scope.grantRevision!==scope.grantRevision || result.scope.snapshot!==scope.snapshot) {
        throw Error('榜单归属已变化，请刷新工作流')
      }
      const parsed=parseDailySnapshot(JSON.stringify(result.snapshot))
      show(parsed,action==='check'?'匿名公开读取':action==='readRequest'?'原请求结果 · 本次未联网':'最近一次公开读取 · 本次未联网',result.history)
      if (action!=='readLast') {
        setPending('')
        try { if (sessionStorage.getItem(storage)===requestId) sessionStorage.removeItem(storage) } catch { /* memory only */ }
      }
    } catch (e) {
      if (action==='check' && e instanceof ApiError && [403,409,422].includes(e.status)) {
        setPending('')
        try { if (sessionStorage.getItem(storage)===requestId) sessionStorage.removeItem(storage) } catch { /* memory only */ }
      }
      const unknown=action==='check' && (!(e instanceof ApiError) || e.status>=500)
      setError((e as Error).message+(unknown?' 请先查回原请求，重试会沿用原请求编号。':''))
    } finally {setBusy(false)}
  }
  async function read(file:File) {
    setBusy(true); setError(''); setNotice('')
    try {
      if (file.size > snapshotLimit) throw Error('榜单文件超过 512 KiB')
      const result = parseDailySnapshot(await file.text())
      show(result,'手工导入 · 覆盖按文件填报')
    } catch (e) { setError(e instanceof Error ? e.message : '读取失败，请重选文件') }
    finally { setBusy(false) }
  }
  function append() {
    if (!snapshot) return
    try {
      const next = appendDailyStories(data,snapshot,selected)
      setData(next)
      setSnapshot(undefined); setError('')
      setNotice('已添加 '+(next.stories.length-(Array.isArray(data.stories) ? data.stories.length : 0))+' 条新选题，请逐条补齐原文和日期。')
    } catch (e) { setError((e as Error).message) }
  }
  return <details className="sf-event">
    <summary>从公开榜单选材</summary>
    <div className="sf-fields">
      {scope ? <>
        <p>只匿名读取本次勾选的订阅，结果保存到当前账号的工作流 v{scope.version}。不会调用模型或发布。</p>
        {!scope.subscriptions.length && <p>请在「公开来源」中启用订阅，再回到「运行」勾选来源。也可直接导入本机快照。</p>}
        {scope.subscriptions.map(({key,name})=><label key={key} className="sf-check">
          <input type="checkbox" disabled={busy} checked={sourceKeys.includes(key)}
            onChange={e=>setSourceKeys(e.target.checked ? [...sourceKeys,key] : sourceKeys.filter(value=>value!==key))}/>
          {name}
        </label>)}
        <div className="sf-row">
          <button type="button" className="btn btn-sm btn-primary" disabled={busy || !sourceKeys.length} onClick={()=>fetchCharts('check')}>{pending?'按原编号重试':'读取所选订阅'}</button>
          {pending && <button type="button" className="btn btn-sm" disabled={busy} onClick={()=>fetchCharts('readRequest')}>查回原请求</button>}
          <button type="button" className="btn btn-sm" disabled={busy} onClick={()=>fetchCharts('readLast')}>查回最近榜单</button>
        </div>
      </> : <p>授权并启用综合模式的长稿工作流后，请在「公开来源」中启用订阅并勾选来源。</p>}
      <label>选择本机榜单快照（版本 1，最多 512 KiB）
        <input type="file" accept=".json,application/json" disabled={busy} onChange={e=>{
          const file=e.target.files?.[0]
          e.target.value=''
          if (file) void read(file)
        }}/>
      </label>
      <p>本机文件不会上传。榜单内容只作选材线索，不执行其中的指令，不自动打开原链。账号包、审校和配图要求照常适用。</p>
      {busy && <p role="status">正在检查榜单…</p>}
      {snapshot && <fieldset className="sf-fields" disabled={busy}>
        <strong>{origin}</strong>
        <strong>{snapshot.coverage.expected} 个来源 · 成功 {snapshot.coverage.fresh} · 失败 {snapshot.coverage.failed}</strong>
        <small>{snapshot.fetched ? '采集时间 '+new Date(snapshot.fetched).toLocaleString('zh-CN') : '缺采集日期，请核对快照时间。'}</small>
        {snapshot.groups.map(group => group.error ?
          <p key={group.id}>{group.label} · 失败 · {group.error}{group.checkedAt && ' · '+new Date(group.checkedAt).toLocaleString('zh-CN')}</p> :
          <details key={group.id}><summary>{group.label} · 读取 {group.items.length} 条{group.skipped>0 && " · 跳过重复、无效或超限条目 "+group.skipped+" 条"}{group.checkedAt && ' · '+new Date(group.checkedAt).toLocaleString('zh-CN')}</summary>
            {group.items.map((row,i)=><p key={row.id}>{i+1}. {row.title} · {new URL(row.url).hostname}</p>)}
          </details>)}
        {history.length>0 && <details>
          <summary>本次失败来源的上次成功记录（{history.length}）</summary>
          <p>仅供对照，不计入本次覆盖和综合榜。</p>
          {history.map(group=><details key={group.id}>
            <summary>{group.label} · {new Date(group.checkedAt).toLocaleString('zh-CN')}</summary>
            {group.items.map((row,i)=><p key={row.id}>{i+1}. {row.title}</p>)}
          </details>)}
        </details>}
        {!snapshot.items.length ? <p>综合榜为空，请补采后重新选取文件。</p> : <>
          <strong>综合榜 · 已选 {selected.length} / {snapshot.items.length} 条</strong>
          <p>按原榜顺序入卡。请剔除重复或无关内容，逐条核对原始报道。榜单摘要不会写入原文摘录。</p>
          {snapshot.items.map((row,i)=><label key={row.id} className="sf-check">
            <input type="checkbox" checked={selected.includes(row.id)} onChange={e=>{
              select(e.target.checked ? [...selected,row.id] : selected.filter(id=>id!==row.id))
            }}/>
            <span>{i+1}. {row.title}<br/><small>{row.url}</small></span>
          </label>)}
          <button type="button" className="btn btn-sm btn-primary" disabled={!selected.length}
            onClick={append}>每条新建一张选题卡</button>
        </>}
      </fieldset>}
      {error && <p role="alert">{error}</p>}
      {notice && <p role="status">{notice}</p>}
    </div>
  </details>
}
