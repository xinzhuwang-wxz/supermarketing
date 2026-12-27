import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { request } from '../lib/api'
import type { Fields } from '../lib/skillsFlow'

type Pair = {
  snapshot:string
  model:string
}
type Access = {
  accountId:string
  flowId:string
  generation:number
  revision:number
  arkModel:string
  arkLimit:number
  models:string[]
  active:Pair | null
  snapshots:{id:string; profileId:string; preferenceRevision:number}[]
}

type Props = {
  accountId:string
  bindingGeneration:number|null
  flowId:string
  config:Fields
  update:(config:Fields)=>void
}

export default function EditorialAccess(props: Props) {
  const { accountId, bindingGeneration, flowId, config } = props
  return <AccessForm key={JSON.stringify([accountId, bindingGeneration, flowId, config.profileId])} {...props}/>
}

function AccessForm({accountId,bindingGeneration,flowId,config,update}: Props) {
  const profileId = typeof config.profileId === 'string' && config.profileId || 'article'
  const url = '/api/skills-flow/editorial?accountId='+encodeURIComponent(accountId)
  const [state,setState] = useState<Access>()
  const [snapshot,setSnapshot] = useState('')
  const [model,setModel] = useState('')
  const [notice,setNotice] = useState('')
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
      if (result.flowId !== flowId || result.accountId !== accountId || result.generation !== bindingGeneration) {
        throw Error('采编授权归属已变化，请重新加载。')
      }
      setState(result)
      const snapshots = result.snapshots.filter(row => row.profileId === profileId)
      setSnapshot(snapshots.find(row => row.id === result.active?.snapshot)?.id ?? snapshots[0]?.id ?? '')
      setModel(result.active && result.models.includes(result.active.model) ? result.active.model : result.models[0] || '')
    }).catch(() => { if (current) setError('暂时无法确认授权，请核对账号后刷新。') }).finally(() => {if (current) setBusy(false)})
    return () => {current = false; pending.current?.abort()}
  },[url,flowId,accountId,bindingGeneration,generation,profileId])
  const ark = !!state?.arkModel && state.arkModel === model
  const snapshots = state?.snapshots.filter(row => row.profileId === profileId) ?? []
  const selected = snapshots.find(s => s.id === snapshot)
  const authorized = state?.active?.snapshot === snapshot && state.active.model === model
  function apply() {
    if (!selected) return
    latest.current.update({...latest.current.config,snapshot,preferenceRevision:selected.preferenceRevision,model})
    setNotice('已填入当前步骤。请保存工作流以保留修改。')
  }
  async function send(action:'enable'|'revoke'|'import') {
    if (!state || busy || error || pending.current || state.accountId !== accountId ||
      state.flowId !== flowId || state.generation !== bindingGeneration) return
    if (action === 'enable' && (!selected || !state.models.includes(model))) return
    const confirm = ark
      ? '确认本账号下的当前工作流可将已获准的公开材料、所需采编规则和本轮稿件发送给方舟模型「'+model+'」，用于选题、写稿、独审和返修？正式运行按实际用量计费。'
      : '允许本账号下的当前工作流使用所选采编规则版本和模型「'+model+'」？'
    const replace = '为当前账号和工作流保存这版采编规则？此操作将撤销当前授权，需要重新选择模型并授权。'
    if (!window.confirm(action === 'import' ? replace :
      action === 'enable' ? confirm : '撤销本流程的采编授权？使用该授权的任务将无法继续。')) return
    setBusy(true)
    setNotice('')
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
        setNotice('已保存采编规则。请选择模型并授权。')
        setState(undefined)
        reload(n => n+1)
        return
      }
      setState({...state,...data})
      if (data.active?.snapshot === snapshot && data.active.model === model) apply()
      if (action === 'revoke' && !data.active) setNotice('已撤销采编授权，请保存工作流。')
      if (!data.active) latest.current.update({...latest.current.config,snapshot:'',preferenceRevision:0,model:''})
    } catch {
      if (!controller.signal.aborted) setError('变更结果待核对。请先刷新授权状态，避免重复提交。')
    } finally {
      pending.current = null
      if (!controller.signal.aborted) setBusy(false)
    }
  }
  const approved = snapshots.findIndex(row => row.id === state?.active?.snapshot)
  const label = (i: number) => '规则 ' + (i+1) + ' · 偏好 v' + snapshots[i].preferenceRevision
  return <section className="sf-impact" aria-label="长稿采编授权">
    <h3>长稿采编授权</h3>
    <p>授权只适用于当前账号和工作流。交稿要求由采编规则和账号包共同决定。</p>
    {error ? <p role="alert">{error}</p> : busy ? <p role="status">正在核对授权…</p> :
      notice && <p role="status">{notice}</p>}
    {state && <>
      <p>{state.active ? '已授权 · '+state.active.model+' · '+(approved < 0 ? '其他规则版本' : label(approved)) : '尚未授权'}</p>
      {!snapshots.length && <p>先保存本次采编规则，再选择模型。</p>}
      {!!snapshots.length && !state.models.length && <p>请先配置本机 Ollama 或获准的方舟 Responses 模型。基础简报无需模型。</p>}
      {!!snapshots.length && <label>采编规则版本<select className="sm-field" disabled={busy || !!error}
        value={snapshot} onChange={e => {setSnapshot(e.target.value); setNotice('')}}>
        {snapshots.map((s,i) => <option key={s.id} value={s.id}>{label(i)}{approved === i && ' · 已授权'}</option>)}
      </select></label>}
      {!!snapshots.length && !!state.models.length && <label>获准模型<select className="sm-field" value={model}
        disabled={busy || !!error} onChange={e => {setModel(e.target.value); setNotice('')}}>
        {state.models.map(m => <option key={m}>{m}</option>)}
      </select></label>}
      {!!snapshots.length && ark && <p>正式运行将向火山方舟发送获准的公开材料、必要规则和本轮稿件，用于选题、写稿、独审和返修。
        每轮最多 {state.arkLimit} 次模型请求，费用以账单为准。定时运行需单独确认预算和期限。试跑不会调用模型。</p>}
      <div className="sm-actions">
        {!!snapshots.length && !!state.models.length && <button type="button" className="sm-btn sm-btn--primary"
          disabled={!selected || !state.models.includes(model) || busy || !!error}
          onClick={() => authorized ? apply() : void send('enable')}>{authorized ? '使用已授权配置' : '授权并应用'}</button>}
        <button type="button" className={snapshots.length ? 'sm-btn' : 'sm-btn sm-btn--primary'}
          disabled={busy || !!error} onClick={() => void send('import')}>
          {snapshots.length ? '更新采编规则' : '保存采编规则'}
        </button>
        {state.active && <button type="button" className="sm-btn" disabled={busy || !!error}
          onClick={() => void send('revoke')}>撤销采编授权</button>}
      </div>
      {state.active && <p>更新采编规则会撤销当前授权。撤销后，依赖该授权的任务将无法继续。</p>}
    </>}
    <button type="button" className="sm-btn sm-btn--ghost" disabled={busy}
      onClick={() => {setBusy(true); setError(''); setNotice(''); setState(undefined); reload(n => n+1)}}>刷新授权状态</button>
  </section>
}
