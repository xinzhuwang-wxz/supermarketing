import { formatFen } from '../lib/money'
import { useEffect, useState } from 'react'
import { request, onAccountBindingChange, onAccountSelectionChange } from '../lib/api'
import { IdeaDialog } from './IdeaDraft'
import { displayName } from '../lib/skillDisplayNames'
import { localMoment } from '../lib/localMoment'
import './RunComposition.css'

type Row = { id: string; method: number; created: string; branch: string }
type Snapshot = {
  run: string
  work: string
  method: number
  package: number
  generation: number
  manifest: string
  primary: string
  original?: { guard: string; preset: string; version: string }
  issue: string
  resume?: string
  skills: { name: string; digest: string }[]
  nodes: { label: string; key: string; artifact?: { name: string; size: number } }[]
  requests: {
    requestId: string
    mode: string
    state: string
    node: string
    generation: number
    stageManifestId?: string
    admission?: { authorizedAt?: string; ceiling?: number; substitutedFor?: string }
    sessionId?: string
    turnId?: number
    model?: string
    route?: { protocol: string; endpointId: string }
    usage?: { inputTokens: number; outputTokens: number }
    feeCents?: number
    feeStatus: string
  }[]
}

function Receipt({ record, account }: { record: Snapshot; account: string }) {
  const { original, issue, nodes } = record
  const base = '/api/operating-accounts/' + account + '/works/' + record.work + '/runs/' + record.run
  return <section className="wr-cost-detail">
    <div>
      <strong>方法 v{record.method} · 账号包 v{record.package}</strong>
      {!original&&<p>早期记录未保留制作环境版本。</p>}
      {issue && <p role="alert">当前正文制作环境与原版本不兼容。请联系管理员核对版本后继续。</p>}
      {record.skills.map(s => <p key={s.name}>{s.name===record.primary?'主技能':'参考技能'} · {displayName(s.name)}</p>)}
      <div className="sm-actions">{nodes.map(n => n.artifact && <a key={n.key}
        className="sm-btn" href={base+'/artifacts/'+encodeURIComponent(n.key)}
        target="_blank" rel="noreferrer">查看{n.label}原件</a>)}</div>
    </div>
    {record.requests.length === 0 && <p>尚无制作记录</p>}
    {record.requests.map((r,index) => <article key={r.requestId}>
      <header>
        <strong>{nodes.find(n => n.key === r.node)?.label || '制作'} · 步骤版本 {r.generation}</strong>
        <span>{r.mode === 'simulation' ? '演练' : r.mode === 'local' ? '本机处理' : '模型制作'}</span>
      </header>
      <p>{r.admission?.authorizedAt ? localMoment(r.admission.authorizedAt)+' 已授权' : '未查到本次授权记录'}</p>
      {r.model && <p>模型 · {r.model}{r.admission?.substitutedFor && ' · 替代 '+r.admission.substitutedFor}</p>}
      {r.usage ? <p>用量 · 输入 {r.usage.inputTokens} / 输出 {r.usage.outputTokens} token</p> :
        r.mode==='dsh' && <p>用量待核对</p>}
      <strong>{r.feeStatus==='not_submitted'?'未提交':r.feeCents!=null?
        (r.mode==='simulation'?'演练费用 ':'已登记费用 ')+formatFen(r.feeCents):'费用待核对'}</strong>
      {r.admission?.ceiling!=null && <span> · 上限 {formatFen(r.admission.ceiling)}</span>}
      <details><summary>第 {index+1} 笔操作编号</summary>
        <p>请求 {r.requestId}</p>
        {r.stageManifestId&&<p>本步材料单 {r.stageManifestId}</p>}
        {r.sessionId&&<p>会话 {r.sessionId}{r.turnId!=null&&' · 第 '+r.turnId+' 轮'}</p>}
        {r.route?.endpointId&&<p>服务编号 {r.route.endpointId}</p>}
      </details>
    </article>)}
    <details><summary>版本与来源记录</summary>
      <p>账号 {account}<br/>运行 {record.run}<br/>材料单 {record.manifest}</p>
      {original&&<p>制作环境 {original.version} · {original.preset} · 校验版本 {original.guard}</p>}
      {record.skills.map(s => <p key={s.name}>{displayName(s.name)} · {s.digest}</p>)}
      {issue&&<p>{issue}</p>}
    </details>
  </section>
}

export default function RunComposition({ account, run, skill }: { account: string; run?: string; skill?: string }) {
  const [open, setOpen] = useState(false)
  const [selected, select] = useState(run)
  const [rows, list] = useState<Row[]>()
  const [record, show] = useState<Snapshot>()
  const [error, report] = useState('')
  useEffect(() => {
    if (!open) return
    const close = () => setOpen(false)
    const unsubscribe = onAccountSelectionChange(close)
    const unbind = onAccountBindingChange(close)
    const controller = new AbortController()
    const { signal } = controller
    const url = '/api/operating-accounts/' + encodeURIComponent(account) + '/compositions?'
    async function read() {
      if (selected) {
        const result = await request<Snapshot>(url + 'run=' + encodeURIComponent(selected), { signal })
        if (result.run !== selected) throw Error('记录与所选任务不一致，请重新核对。')
        if (!signal.aborted) show(result)
      } else {
        const result = await request<{ runs: Row[] }>(url + 'skill=' + encodeURIComponent(skill || ''), { signal })
        if (!signal.aborted) list(result.runs)
      }
    }
    void read().catch((e) => { if (!signal.aborted) report(e instanceof Error?e.message:'无法读取费用明细，请重新打开。') })
    return () => { controller.abort(); unsubscribe(); unbind() }
  }, [account, open, selected, skill])
  return <div className="run-composition">
    <button type="button" className="sm-btn sm-btn--ghost" onClick={() => {
      show(undefined); list(undefined); select(run); report(''); setOpen(true)
    }}>运行组合与费用</button>
    {open && <IdeaDialog title="运行组合与费用" busy={false} close={() => setOpen(false)}>
      {rows && <label className="field-label">本方法最近 30 次运行
        <select className="sm-field field" value={selected || ''} onChange={(e) => {
          report(''); show(undefined); select(e.target.value)
        }}>
          <option value="">{rows.length ? '选择运行' : '本号暂无该方法的运行'}</option>
          {rows.map((row,index) => <option key={row.id} value={row.id}>
            {row.branch} · v{row.method} · {localMoment(row.created)} · 记录 {index+1}
          </option>)}
        </select>
      </label>}
      {error ? <p role="alert">{error}</p> : record ? <Receipt record={record} account={account}/> :
        (selected || !rows) && <p role="status">正在核对原运行…</p>}
      {record?.resume && <footer><a href={record.resume} onClick={() => setOpen(false)}>回到执行步骤</a></footer>}
    </IdeaDialog>}
  </div>
}
