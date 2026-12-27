import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { request } from '../lib/api'
import type { Fields } from '../lib/skillsFlow'

type Pair = {snapshot:string; model:string}
type Access = {
  accountId:string; flowId:string; generation:number; revision:number; arkModel:string; arkLimit:number; models:string[]; active:Pair | null
  snapshots:{id:string; profileId:string; preferenceRevision:number}[]
}

export default function EditorialAccess({accountId,bindingGeneration,flowId,config,update}: {
  accountId:string; bindingGeneration:number|null; flowId:string; config:Fields; update:(config:Fields)=>void
}) {
  const profileId = typeof config.profileId === 'string' && config.profileId || 'article'
  const url = '/api/skills-flow/editorial?accountId='+encodeURIComponent(accountId)
  const [state,setState] = useState<Access>()
  const [snapshot,setSnapshot] = useState('')
  const [model,setModel] = useState('')
  const [error,setError] = useState('')
  const [busy,setBusy] = useState(true)
  const latest = useRef({config,update})
  useLayoutEffect(() => {
    latest.current = {config,update}
  },[config,update])
  const pending = useRef<AbortController | null>(null)
  const [generation,reload] = useState(0)
  useEffect(() => {
    let current = true
    request<Access>(url+'&flowId='+encodeURIComponent(flowId)).then(result => {
      if (!current) return
      if (result.flowId !== flowId || result.accountId !== accountId || result.generation !== bindingGeneration) throw Error('采编授权归属已变化，请重新加载。')
      setState(result)
      const snapshots = result.snapshots.filter(row => row.profileId === profileId)
      setSnapshot(snapshots.find(row => row.id === result.active?.snapshot)?.id ?? snapshots[0]?.id ?? '')
      setModel(result.active && result.models.includes(result.active.model) ? result.active.model : result.models[0] || '')
    }).catch(e => { if (current) setError(e.message) }).finally(() => {if (current) setBusy(false)})
    return () => {current = false; pending.current?.abort()}
  },[url,flowId,accountId,bindingGeneration,generation,profileId])
  const ark = !!state?.arkModel && state.arkModel === model
  const snapshots = state?.snapshots.filter(row => row.profileId === profileId) ?? []
  const selected = snapshots.find(s => s.id === snapshot)
  const authorized = state?.active?.snapshot === snapshot && state.active.model === model
  function apply() {
    if (selected) latest.current.update({...latest.current.config,snapshot,preferenceRevision:selected.preferenceRevision,model})
  }
  async function send(action:'enable'|'revoke'|'import') {
    if (!state || busy) return
    const confirm = ark
      ? '确认本账号下的当前工作流可将已获准的公开材料、所需采编规则和本轮稿件发送给方舟模型「'+model+'」，用于选题、写稿、独审和返修？正式运行按实际用量计费。'
      : '允许本账号下的当前工作流使用所选插件快照和模型「'+model+'」？'
    if (!window.confirm(action === 'import' ? '为本账号的当前流程保存采编插件「'+profileId+'」的快照？此操作将撤销当前授权，需要重新选择模型并授权。' :
      action === 'enable' ? confirm : '撤销本流程的采编授权？使用该授权的任务将无法继续。')) return
    setBusy(true)
    setError('')
    const controller = new AbortController()
    pending.current = controller
    try {
      const data = await request<Pick<Access,'active'|'revision'>>(url,{
        signal:controller.signal,method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({
          flowId,revision:state.revision,requestId:crypto.randomUUID(),action,
          ...(action === 'import' ? {profileId,expectedSnapshot:state.snapshots[0]?.id ?? null} : {}),
          ...(action === 'enable' ? {snapshot,model,...(ark ? {arkConfirmed:true} : {})} : {}),
        }),
      })
      if (controller.signal.aborted) return
      if (action === 'import') {
        latest.current.update({...latest.current.config,snapshot:'',preferenceRevision:0,model:''})
        setState(undefined)
        reload(n => n+1)
        return
      }
      setState({...state,...data})
      if (data.active?.snapshot === snapshot && data.active.model === model) apply()
      if (!data.active) latest.current.update({...latest.current.config,snapshot:'',preferenceRevision:0,model:''})
    } catch (e) {
      if (!controller.signal.aborted) setError('请刷新授权状态后再核对。'+(e as Error).message)
    } finally {
      pending.current = null
      if (!controller.signal.aborted) setBusy(false)
    }
  }
  return <div className="sf-impact">
    <h3>长稿采编授权</h3>
    <p>先保存插件快照，再选择模型并授权。交稿要求由采编插件和账号包共同决定。</p>
    {error && <p role="alert">{error}</p>}
    {state && <>
      <p>{state.active ? '已授权 · '+state.active.model+' · '+state.active.snapshot.slice(0,12) : '未授权'}</p>
      <button type="button" className="btn btn-sm" disabled={busy || !!error} onClick={() => void send('import')}>
        {snapshots.length ? '更新插件快照' : '保存插件快照'} · {profileId}
      </button>
      {!!snapshots.length && !state.models.length && <p>请先配置本机 Ollama 或获准的方舟 Responses 模型。基础简报无需模型。</p>}
      {!!snapshots.length && <label>插件快照<select disabled={busy} value={snapshot} onChange={e => setSnapshot(e.target.value)}>
        {snapshots.map(s => <option key={s.id} value={s.id}>{s.id.slice(0,12)} · 偏好 v{s.preferenceRevision}</option>)}
      </select></label>}
      {!!snapshots.length && !!state.models.length && <label>获准模型<select value={model} disabled={busy} onChange={e => setModel(e.target.value)}>
        {state.models.map(m => <option key={m}>{m}</option>)}
      </select></label>}
      {!!snapshots.length && ark && <p>正式运行将向火山方舟发送获准的公开材料、必要规则和本轮稿件，用于选题、写稿、独审和返修。每轮最多 {state.arkLimit} 次模型请求，费用以账单为准。定时运行需单独确认预算和期限。试跑不会调用模型。</p>}
      <button className="btn btn-sm" disabled={!selected || !state.models.includes(model) || busy || !!error}
        onClick={() => authorized ? apply() : void send('enable')}>{authorized ? '填入授权配置' : '授权并填入节点'}</button>
      {state.active && <button className="btn btn-sm btn-danger" disabled={busy || !!error} onClick={() => void send('revoke')}>撤销采编授权</button>}
    </>}
    <button className="btn btn-sm" disabled={busy} onClick={() => {setBusy(true); setError(''); setState(undefined); reload(n => n+1)}}>刷新授权状态</button>
  </div>
}
