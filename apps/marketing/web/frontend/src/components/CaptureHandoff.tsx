import { useState } from 'react'
import { request } from '../lib/api'
import { workStates,type WorkChoice } from './MatrixOperations'
import './CaptureHandoff.css'

import { handoffState,type Trace } from './captureHandoffState'

export default function CaptureHandoff({ works,openShot }:{ works:WorkChoice[];openShot:(shot:string)=>void }){
  const [work,setWork]=useState('')
  const [rows,setRows]=useState<Trace[]>()
  const [busy,setBusy]=useState(false)
  const [error,setError]=useState('')
  const [pending,setPending]=useState(false)
  const selected=works.find(w=>w.id===work)
  async function trace(){
    if(!selected)return
    setBusy(true);setError('');setRows(undefined)
    try{
      const history=await request<Trace[]>('/api/capture/works/'+encodeURIComponent(selected.id)+'/capture')
      setRows(history.filter(r=>r.shot.campaignId===selected.campaign))
    }catch(e){setError(e instanceof Error?e.message:String(e))}
    finally{setBusy(false)}
  }
  const history=(rows||[]).map((row)=>{
    const accepted=row.receipts.find(r=>r.semanticPass)
    return { ...row,accepted,delivery:accepted?.deliveries.find(d=>d.work===work) }
  })
  const waiting=history.filter(r=>r.accepted&&(!r.delivery||['waiting','rights_denied','expired'].includes(r.delivery.status)))
  return <details className="handoff-check"><summary>查回验收与交接</summary>
    <div className="handoff-controls">
      <label>关联任务
        <select className="sm-field" aria-label="查回关联任务" disabled={busy} value={work} onChange={(e)=>{
          setWork(e.target.value);setRows(undefined);setError('');setPending(false)
        }}>
          <option value="">选择本号任务</option>
          {works.map((w,i)=><option key={w.id} value={w.id}>{w.title} · {workStates[w.state||'']||'状态待核'}
            {works.filter(x=>x.title===w.title).length>1?' · 第 '+(i+1)+' 项':''}</option>)}
        </select>
      </label>
      <button className="sm-btn" type="button" disabled={busy||!selected} onClick={()=>void trace()}>{busy?'正在查回…':'查回原记录'}</button>
      {selected?.signal&&<a href={'#/ideas/signal/'+selected.signal+'/'+selected.id}>打开原工作</a>}
    </div>
    {error&&<p role="alert">{error}</p>}
    {rows&&selected&&<>
      <div className="handoff-controls">
        <span role="status">{history.length} 个镜头 · {history.filter(r=>r.accepted).length} 个已验收</span>
        <button type="button" className="sm-btn sm-btn--ghost" aria-pressed={pending} onClick={()=>setPending(!pending)}>验收后待核对 · {waiting.length}</button>
      </div>
      {!history.length&&<p>该工作尚未关联拍摄单。</p>}
      {!!history.length&&pending&&!waiting.length&&<p>已验收镜头没有待核对的交接。</p>}
      {(pending?waiting:history).map(({ shot,accepted,delivery,receipts })=><div key={shot.shotId} className="handoff-row">
        <div><strong>{shot.action}</strong>
          <p>{accepted? (accepted.simulation?'演练 · ':'')+handoffState(accepted,work):receipts.length?'需补拍':'待回传'}
            {delivery&&' · '+delivery.reason}</p></div>
        <button className="sm-btn" type="button" onClick={()=>openShot(shot.shotId)}>核对镜头</button>
      </div>)}
    </>}
  </details>
}
