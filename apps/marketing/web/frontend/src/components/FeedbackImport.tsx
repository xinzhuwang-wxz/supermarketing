import { YuanInput } from './YuanInput'
import { formatFen, parseYuan, yuanText } from '../lib/money'
import { formText } from '../lib/inputText'
import { useFeedbackPage } from './useFeedbackPage'
import { useRef, useState } from 'react'
import { request } from '../lib/api'
import { amount, localField, localTime, originLabels } from './insightMetrics'
import './FeedbackImport.css'

type Work = {
  observedAt?:string
  publicationId: string
  actualTitle: string
  deliveryId: string | null
  source: string
  bindingGeneration?: number
}
type Write = (path: string, body: Record<string, unknown>) => Promise<boolean | undefined>
type Input = {
  accountId: string
  accountName: string
  bindingGeneration: number
  publications: Work[]
  deliveryId?: string
  write: Write
  metrics: Record<string, { name: string }>
}
type Row = {
  row: string
  eventId: string
  revision: number
  title: string
  publicationId?: string
  externalRef: string
  metric: string
  scope: string
  source: string
  value: number | null
  denominator: number | null
  start: string
  end: string
  observed: string
  received: string | null
  evidence: string
  reason: string
  missingReason: string
  basis: string
  duplicate: boolean
  supersedes: string
  receiptLate: boolean
  canAssign: boolean
  error?: string
}
type Preview = { rows: Row[]; confirmation: string; errors: number; sheetSha256: string }
const header = '来源事件编号,作品链接,指标,数值,曝光分母,窗口开始,窗口结束,观察时间,来源接收时间,来源,来源凭据,缺失原因,修订号,被更正事件,更正原因'
const template = 'data:text/csv;charset=utf-8,' + encodeURIComponent('\ufeff' + header + '\r\n')
const workName = (p: Work) => (p.source === 'simulation' ? '演练 · ' : '') + p.actualTitle + ' · '
  + (p.observedAt?localTime(p.observedAt):'未记时间')
const rowAction = (r: Row) => r.error ? '需修改' : r.duplicate ? '重复' : r.revision > 1 ? '更正' : r.scope === 'unmapped' ? '待关联' : '新增'

export default function FeedbackImport({ accountId, accountName, bindingGeneration, publications, deliveryId, write, metrics }: Input) {
  const [text,setText] = useState('')
  const [actor,setActor] = useState('')
  const [assignments,setAssignments] = useState<Record<string,string>>({})
  const [preview,setPreview] = useState<Preview>()
  const [dirty,setDirty] = useState(false)
  const [busy,setBusy] = useState(false)
  const [error,setError] = useState('')
  const [issues,setIssues] = useState(false)
  const result = useRef<HTMLDivElement>(null)
  const file = useRef<HTMLInputElement>(null)
  const body = { accountId, bindingGeneration, text, actor: actor.trim(), assignments }
  const available = publications.filter(p => p.bindingGeneration == null || p.bindingGeneration === bindingGeneration)
  const { rows,pager,resetPage,page } = useFeedbackPage((preview?.rows||[]).filter(row=>!issues||row.error||row.scope==='unmapped'))
  const valid = !!preview?.confirmation && !dirty && !preview.errors
  function reset(value: string) {
    setText(value); setPreview(undefined); setAssignments({}); setError(''); setIssues(false)
  }
  async function inspect() {
    if (busy) return
    setBusy(true); setError('')
    try {
      const query = deliveryId ? '?deliveryId=' + encodeURIComponent(deliveryId) : ''
      const answer = await request<Preview>('/api/feedback/observations/table' + query, {
        method:'POST', headers:{ 'Content-Type':'application/json' }, body:JSON.stringify(body),
      })
      resetPage();setPreview(answer); setDirty(false); setIssues(false)
      requestAnimationFrame(() => result.current?.focus())
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '无法预览表格')
      setDirty(true)
    } finally { setBusy(false) }
  }
  async function confirm() {
    if (busy || !preview || !valid) return
    setBusy(true)
    try {
      if (await write('/observations/table', { ...body,confirmation:preview.confirmation })) {
        reset('')
        if (file.current) file.current.value = ''
      } else setDirty(true)
    } finally { setBusy(false) }
  }
  return <section className="fi-import" aria-label="导入指标文件或粘贴表格">
    <div className="fw-row"><h3>批量导入指标</h3><a download="作品观察.csv" href={template}>下载 CSV 空表</a></div>
    <p>{deliveryId?'仅导入本次交付的作品指标。':'导入「'+accountName+'」的作品或账号指标。'}先核对预览，确认后整批保存。</p>
    <fieldset disabled={busy}>
      <div className="fi-tools">
        <label>导入人<input className="sm-field" value={actor} maxLength={100} onChange={(e)=>{setActor(e.target.value);setDirty(true)}}/></label>
        <label>CSV、TSV 或 JSON 文件<input className="sm-field" ref={file} type="file" accept=".csv,.tsv,.json,text/csv,application/json" onChange={async (e)=>{
          const selected=e.currentTarget.files?.[0]
          if(!selected)return
          reset('');setBusy(true)
          try{
            if(selected.size>2_000_000)throw Error('请将表格拆分至 2 MB 以内')
            reset(new TextDecoder('utf-8',{ fatal:true }).decode(await selected.arrayBuffer()))
          }catch(cause){setError(cause instanceof TypeError?'请将文件另存为 UTF-8 后重试':String(cause))}
          finally{setBusy(false)}
        }}/></label>
      </div>
      <label>粘贴表格（含表头）<textarea className="sm-field" spellCheck={false} value={text} placeholder={header}
        onChange={(e)=>{reset(e.target.value);if(file.current)file.current.value=''}}/></label>
      <p>每批最多 500 条。无时区时间按北京时间读取，例如 2026-01-01 08:00。来源默认导入，演练请填写「演练」。</p>
      <details><summary>查看填写规则</summary>
        <p>填来源事件编号、来源凭据、窗口起止和观察时间。作品链接可换成快照编号或平台作品编号。账号汇总需在「归属」列填「账号」。</p>
        <p>指标可填播放量、点赞量、收藏量、实际成本、实际收入（导入文件的收支均填人民币分，预览按元显示，在来源凭据中注明账单和范围）、阅读量、曝光量、有效问题数、账号粉丝数或互动率。互动率填互动次数与曝光分母。</p>
        <p>也可把「指标、数值」换成多个指标列，如「阅读量、曝光量」，事件编号会追加指标名。</p>
        <p>缺数留空并写明缺失原因，实际零值填 0。更正使用新事件编号、下一修订号、被更正事件与更正原因。仅填所列窗口内的数值。</p>
      </details>
      <button className="sm-btn sm-btn--primary" type="button" disabled={!text.trim()||!actor.trim()} onClick={inspect}>
        {busy?'处理中…':preview?'重新预览':'预览导入'}</button>
      {error&&<p role="alert">{error}</p>}
      {preview&&<div tabIndex={-1} ref={result}>
        <dl className="fw-kpis" aria-label="导入汇总">{[
          ['共计',preview.rows.length],['需修改',preview.errors],['重复',preview.rows.filter(r=>r.duplicate).length],
          ['待关联',preview.rows.filter(r=>r.scope==='unmapped').length],
        ].map(([label,number])=><div key={label}><dt>{label}</dt><dd>{number}</dd></div>)}</dl>
        <p role="status">实际观察 {preview.rows.filter(r=>r.basis==='observed').length} 条 · 演练 {preview.rows.filter(r=>r.basis==='simulation').length} 条</p>
        <label><input type="checkbox" checked={issues} onChange={(e)=>{setIssues(e.target.checked);resetPage()}}/>只看需修改与待关联</label>
        {pager}
        <div className="fi-grid" key={page} tabIndex={0} aria-label="导入预览" role="region">
          {!rows.length&&<p>没有需要修改或关联的记录。</p>}
          {!!rows.length&&<table className="insight-table"><thead><tr><th>行与处理</th><th>归属</th><th>指标</th><th>窗口与凭据</th></tr></thead>
            <tbody>{rows.map(r=>
              <tr key={r.row}><th scope="row">{r.row} · {rowAction(r)}<p>{r.eventId}</p></th>
                <td>{r.scope==='account'?'账号汇总':r.title||r.externalRef}
                  {r.publicationId&&<details><summary>作品标识</summary><p>{r.publicationId}</p><p>{r.externalRef}</p></details>}
                  {r.canAssign&&<select className="sm-field" aria-label={'第 '+r.row+' 行指定作品'} value={assignments[r.row]||''} onChange={(e)=>{
                    const next={ ...assignments }
                    if(e.target.value)next[r.row]=e.target.value
                    else delete next[r.row]
                    setAssignments(next);setDirty(true)
                  }}><option value="">按原表核对</option>{available.map(p=><option key={p.publicationId} value={p.publicationId}>{workName(p)}</option>)}</select>}
                </td>
                {r.error?<td colSpan={2} role="alert">{r.error}</td>:<>
                  <td>{metrics[r.metric]?.name} · {r.metric.endsWith('_fen')?formatFen(r.value):amount(r.value)}
                    {r.metric==='engagement_rate'&&<p>曝光 {amount(r.denominator)}{r.denominator===0?' · 比率无定义':''}</p>}
                    <p>{r.missingReason}</p><p className={r.basis==='simulation'?'feedback-simulated':''}>{r.basis==='simulation'?'本地演练':'实际观察'} · {originLabels[r.source]}</p></td>
                  <td>{localTime(r.start)} 至 {localTime(r.end)}
                    {r.receiptLate&&<p>窗口后收到</p>}<details><summary>v{r.revision} {r.supersedes?'更正 '+r.supersedes:'凭据'}</summary>
                      <p>{r.evidence} {r.reason}</p><p>观察 {r.observed} · 接收 {r.received||'未知'}</p></details></td></>}
              </tr>)}</tbody>
          </table>}
        </div>
        <p>{dirty?'草稿已变更，请重新预览。':preview.errors?'请修正原表后再预览，当前整批尚未写入。':'未关联的记录将单独保存，不计入窗口报告。重复项不新增报告。'}</p>
        <button type="button" className="sm-btn sm-btn--primary" disabled={!valid} onClick={confirm}>
          {deliveryId?'确认导入本次交付观察':'确认导入本号观察'}</button>
      </div>}
    </fieldset>
  </section>
}

export type Reading = {
  observationId:string
  accountId:string
  scope:string
  metric:string
  revision:number
  source:string
  observationBasis?:string
  eventId:string
  publicationId:string|null
  deliveryId?:string|null
  externalRef:string
  value:number|null
  denominatorValue:number|null
  windowStart:string
  windowEnd:string
  observedAt:string
  evidence:string
  missingReason?:string
  importReceipt?:{
    actor:string
    row:string
    sheetSha256:string
  }
  mappedFrom?:{
    actor:string
    observationId:string
    eventId:string
    reason:string
  }
}
export function ReviseReading({ row, all, publications, write, bindingGeneration }: {
  row:Reading
  all:Reading[]
  publications:Work[]
  write:Write
  bindingGeneration:number
}) {
  const [selected,setSelected] = useState('')
  const [edit,setEdit] = useState(false)
  const [eventId,setEventId] = useState('')
  const selectedWork = publications.find(p=>p.publicationId===selected)
  const prior = selectedWork && all.find(other => other.scope==='work' && other.metric===row.metric &&
    (other.observationBasis||'observed')===(row.observationBasis||'observed') &&
    other.windowStart===row.windowStart && other.windowEnd===row.windowEnd &&
    (other.publicationId===selected || selectedWork.deliveryId && selectedWork.deliveryId===other.deliveryId))
  const rehearsal=row.observationBasis==='simulation'
  return <div className="fi-revision">
    {!edit?<div className="sm-actions">
      {row.scope==='unmapped'&&row.metric!=='followers'&&<button className="sm-btn" type="button" onClick={()=>setEdit(true)}>关联作品</button>}
      <button className="sm-btn" type="button" onClick={()=>{setEventId(crypto.randomUUID());setEdit(true)}}>更正数值</button>
    </div>:<form onSubmit={async (event)=>{
      event.preventDefault()
      const fields=new FormData(event.currentTarget)
      const text=(name:string)=>formText(fields,name).trim()
      const integer=(name:string)=>text(name)===''?null:Number(text(name))
      const saved=eventId?await write('/observations',{
        eventId:text('event')||eventId,revision:row.revision+1,supersedes:row.eventId,reason:text('reason'),metric:row.metric,
        scope:row.scope,publicationId:row.publicationId,externalRef:row.externalRef,windowStart:row.windowStart,windowEnd:row.windowEnd,
        observedAt:new Date(text('observed')).toISOString(),sourceReceivedAt:text('received')?new Date(text('received')).toISOString():null,
        source:rehearsal?'simulation':'manual',evidence:text('evidence'),
          value:row.metric.endsWith('_fen')?parseYuan(text('value'),1e15):integer('value'),
            denominatorValue:integer('denominator'),missingReason:text('missing'),
      }):await write('/observations/assign',{ bindingGeneration, observationId:row.observationId,
        publicationId:selected, actor:text('actor'),reason:text('reason'),supersedes:prior?.eventId||'' })
      if(saved){setEdit(false);setEventId('')}
    }}>
      <p>{rehearsal?'演练 · ':''}{localTime(row.windowStart)} 至 {localTime(row.windowEnd)}</p>
      {eventId?<>
        <label>来源编号（选填）<input className="sm-field" name="event" maxLength={180}/></label>
        <label>新观察时间<input className="sm-field" name="observed" type="datetime-local" step="any" required defaultValue={localField(new Date().toISOString())}/></label>
        <label>来源接收时间<input className="sm-field" name="received" type="datetime-local" step="any"/></label>
        {row.metric.endsWith('_fen')?<label>修订金额（元）
          <YuanInput className="sm-field" maxFen={1e15} name="value" defaultValue={yuanText(row.value)}/></label>:
          <label>修订值<input className="sm-field" type="number" min="0" name="value" defaultValue={row.value??''}/></label>}
        {row.metric==='engagement_rate'&&<label>曝光分母<input className="sm-field" type="number" min="0" name="denominator" defaultValue={row.denominatorValue??''}/></label>}
        <label>缺失原因<input className="sm-field" name="missing"/></label>
        <label>新来源凭据<input className="sm-field" name="evidence" required/></label>
      </>:<>
        <label>目标作品<select className="sm-field" required value={selected} onChange={event=>setSelected(event.target.value)}>
          <option value="">选择已登记作品</option>
          {publications.filter(p=>(rehearsal||p.source!=='simulation')&&(p.bindingGeneration==null||p.bindingGeneration===bindingGeneration))
            .map(p=><option key={p.publicationId} value={p.publicationId}>{workName(p)}</option>)}
        </select></label>
        {prior&&<label key={prior.observationId}><input type="checkbox" required/>确认更正已有记录
          {' · '}{row.metric.endsWith('_fen')?formatFen(prior.value):amount(prior.value)}</label>}
        <label>确认人<input className="sm-field" name="actor" required maxLength={100}/></label>
      </>}
      <label>{eventId?'更正原因':'关联依据'}<input className="sm-field" required name="reason"/></label>
      <div className="sm-actions"><button type="submit" className="sm-btn sm-btn--primary">{eventId?'保存更正':'确认关联'}</button>
        <button type="button" className="sm-btn" onClick={()=>{setEdit(false);setEventId('')}}>取消</button></div>
    </form>}
  </div>
}
