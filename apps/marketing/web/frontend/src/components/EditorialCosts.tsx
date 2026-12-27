import { YuanInput } from './YuanInput'
import { formatFen, parseYuan, yuanText } from '../lib/money'
import { useState, type FormEvent } from 'react'
import { request } from '../lib/api'
import { pendingCommandKey, readPendingCommand, storePendingCommand } from '../lib/pendingCommand'
import { localMoment } from '../lib/localMoment'
import { formText } from '../lib/inputText'

export type Money = { currency:'CNY'|'USD'; amountMinor:number }
type Bill = Money & {
  source:'ark_export'|'ark_statement'
  lineId:string
  inputTokens:number
  outputTokens:number
  reason:keyof typeof reasons
  recordedAt:string
  revision:number
  commandId:string
}
type Attempt = {
  responseId?:string
  interrupted:boolean
  inputTokens?:number
  outputTokens?:number
  cacheReadTokens?:number
  cacheWriteTokens?:number
  totalTokens?:number
}
export type Charge = {
  requestId:string
  billingUnavailable?:boolean
  observedAt?:string
  admittedAt?:string
  receivedAt?:string
  actualFee?:Bill
  usage?:{ attempts:Attempt[]; status:string; turn:number }
}
type Row = Charge & { stage?:string;history:Bill[]; revision:number; runId:string; roundId?:string; identity:string; version:number }
type Ledger = { bindingGeneration:number; calls:Row[]; unavailable:number }
const reasons = { initial:'首次登记',amount:'金额修正',usage:'原单用量修正',reference:'明细编号修正',provider:'平台更正账单' }
function displayAmount(currency:string, minor:number) {
  if (currency==='CNY') return formatFen(minor)
  const digits = String(minor).padStart(3,'0')
  return currency+' '+digits.slice(0,-2)+'.'+digits.slice(-2)
}
export function Fee({ fee }:{ fee:Money }) {
  return <>{displayAmount(fee.currency,fee.amountMinor)}</>
}
const stages:Record<string,string> = {pitch:'选题',write:'写稿',review:'独审'}

function Usage({ row }:{ row:Row }) {
  const usage = row.usage
  if (!usage) return <p>响应侧用量未知</p>
  return <>
    <p>查回于 {localMoment(row.observedAt)} · 原会话第 {usage.turn} 轮 · {usage.status==='aborted'?'已取消，保留已用量':usage.status==='completed'?'已结束':'已中断，保留已用量'}</p>
    {!usage.attempts.length && <p>无用量回执，消耗未知</p>}
    {usage.attempts.map((a,i)=><div key={i}>
      <p>尝试 {i+1}{a.interrupted && ' · 未完整返回'} · 平台响应 {a.responseId ?? '编号未知'}</p>
      <p>输入（未缓存）{a.inputTokens ?? '未知'} · 缓存读 {a.cacheReadTokens ?? '未知'} · 缓存写 {a.cacheWriteTokens ?? '未知'} · 输出 {a.outputTokens ?? '未知'} · 总计 {a.totalTokens ?? '未知'} tokens</p>
    </div>)}
  </>
}

function BillForm({ row,save }:{ row:Row;save:(bill:Record<string,unknown>)=>void }) {
  const current = row.actualFee
  const [unit,setUnit] = useState<string>(current?.currency ?? 'CNY')
  function submit(event:FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const text = (key:string) => formText(form,key).trim()
    const currency = text('currency')
    const amountMinor = parseYuan(text('amountMinor'))
    if (amountMinor === null) return
    if (!window.confirm('确认按方舟原单登记 '+displayAmount(currency,amountMinor)+'？本次只记账，不改变本次操作状态。')) return
    save({ currency,amountMinor,source:text('source'),lineId:text('lineId'),reason:text('reason'),
      inputTokens:Number(text('inputTokens')),outputTokens:Number(text('outputTokens')) })
  }
  return <details><summary>{current?'更正实收':'登记实收'}</summary>
    <form onSubmit={submit}>
      <fieldset>
        <p>按整次调用填写方舟原单，含各次尝试。用量或费用未知时请保留未结。只填明细编号，请勿粘贴密钥和正文。</p>
        <div className="sf-row">
          <label>依据<select name="source" defaultValue={current?.source}>
            <option value="ark_statement">方舟账单</option><option value="ark_export">方舟导出明细</option>
          </select></label>
          <label>唯一明细编号<input name="lineId" required maxLength={128} defaultValue={current?.lineId}/></label>
        </div>
        <div className="sf-row">
          <label>币种<select name="currency" value={unit} onChange={e=>setUnit(e.target.value)}>
            <option value="CNY">人民币</option><option value="USD">美元</option>
          </select></label>
          <label>实收（{unit==='USD'?'美元':'元'}）<YuanInput key={unit} name="amountMinor" required
            defaultValue={unit===current?.currency ? yuanText(current.amountMinor) : ''}/></label>
          {(['inputTokens','outputTokens'] as const).map((key,i)=>
            <label key={key}>{['原单输入 tokens','原单输出 tokens'][i]}
              <input name={key} type="number" min="0" step="1" max={Number.MAX_SAFE_INTEGER} required defaultValue={current?.[key]}/>
            </label>)}
        </div>
        {current ? <label>更正原因<select name="reason" required defaultValue="">
          <option value="">请选择</option>
          {Object.entries(reasons).slice(1).map(([key,value])=><option key={key} value={key}>{value}</option>)}
        </select></label> : <input type="hidden" name="reason" value="initial"/>}
        <button type="submit" className="sm-btn">{current?'确认更正':'确认登记'}</button>
      </fieldset>
    </form>
  </details>
}

export function EditorialCosts({ url,onChange,onOpenRun }:{ url:string;onChange:()=>void;onOpenRun:(id:string)=>void }) {
  const [ledger,setLedger] = useState<Ledger>()
  const [busy,setBusy] = useState(false)
  const [filter,setFilter] = useState('')
  const [error,setError] = useState('')
  const [notice,setNotice] = useState('')
  async function sync(row?:Row,bill?:Record<string,unknown>) {
    if (busy) return
    setBusy(true)
    setError('')
    setNotice('')
    try {
      if (row && ledger) {
        const fields = { action:bill?'bill':'observe',requestId:row.requestId,runId:row.runId,identity:row.identity,
          bindingGeneration:ledger.bindingGeneration,revision:row.revision,...(bill?{ bill,confirmed:true }:{}) }
        const key = await pendingCommandKey('editorial-cost',[url,fields])
        const commandId = readPendingCommand(key) || crypto.randomUUID()
        storePendingCommand(key,commandId)
        await request(url,{ method:'POST',headers:{ 'Content-Type':'application/json' },body:JSON.stringify({ ...fields,commandId }) })
        storePendingCommand(key,null)
        setNotice(bill?'账单已登记，不改变本次操作状态。':'已查回原会话记录。')
        onChange()
      }
      setLedger(await request<Ledger>(url))
    } catch (e) {
      setError((e instanceof Error?e.message:'记录暂不可读')+'。请刷新账单核对原操作。')
    } finally { setBusy(false) }
  }
  return <details className="sf-item" onToggle={(event)=>{
    if (event.currentTarget===event.target && event.currentTarget.open && !ledger) void sync()
  }}>
    <summary>采编用量与账单</summary>
    <fieldset disabled={busy}>
      <p>本号手动和定时方舟调用 · {ledger && ledger.calls.length+' 笔，未结 '+ledger.calls.filter(c=>!c.actualFee).length+' 笔'}</p>
      <button type="button" className="sm-btn" onClick={()=>void sync()}>{busy?'正在核对…':'刷新账单'}</button>
      {notice && <p role="status">{notice}</p>}
      {error && <p role="alert">{error}</p>}
      {!!ledger?.unavailable && <p>另有 {ledger.unavailable} 笔原凭证不完整，请核对原运行。</p>}
      {!!ledger?.calls.length && <label>按调用、平台响应或账单编号查找
        <input type="search" value={filter} onChange={e=>setFilter(e.target.value)}/>
      </label>}
      {ledger?.calls.filter(r=>[r.requestId,r.runId,r.roundId,...r.history.map(b=>b.lineId),
        ...(r.usage?.attempts.map(a=>a.responseId) ?? [])].some(v=>v?.includes(filter.trim()))).map(row=><details key={row.identity}>
        <summary>{row.admittedAt && localMoment(new Date(row.admittedAt))} · {row.roundId?'定时':'手动'} v{row.version}
          · {row.stage && (stages[row.stage] || '采编')+' · '}{row.actualFee?<>实收 <Fee fee={row.actualFee}/></>:'未结'}</summary>
        <fieldset>
          <p>{row.receivedAt?'已确认返回':'结果待核对'} · 调用 {row.requestId}</p>
          {row.roundId && <p>定时轮 {row.roundId}</p>}
          <p>原运行 {row.runId}</p>
          <div className="sf-row">
            <button type="button" className="sm-btn" onClick={()=>onOpenRun(row.runId)}>查看原运行</button>
            <button type="button" className="sm-btn" onClick={()=>void sync(row)}>查回原会话用量</button>
          </div>
          <Usage row={row}/>
          {row.history.map(b=><div key={b.revision}>
            <p>第 {b.revision} 版 · {reasons[b.reason]} · 人工登记 {localMoment(new Date(b.recordedAt))}</p>
            <p>{b.source==='ark_export'?'方舟导出明细':'方舟账单'} {b.lineId} · <Fee fee={b}/> · 原单输入 {b.inputTokens} / 输出 {b.outputTokens} tokens</p>
            <p>登记操作 {b.commandId}</p>
          </div>)}
          <BillForm key={row.revision} row={row} save={bill=>void sync(row,bill)}/>
        </fieldset>
      </details>)}
    </fieldset>
  </details>
}
