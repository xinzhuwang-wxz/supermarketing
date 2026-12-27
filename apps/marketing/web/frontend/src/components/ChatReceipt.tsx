import { useCallback, useEffect, useRef, useState } from 'react'
import { IconChevron } from './icons'
import { request, streamChat } from '../lib/api'

type Receipt = {
  sessionId: string
  turnId: string
  requestId?: string
  route: { protocol?: string; revision?: string; imageInput?: boolean | null }
  state: 'pending' | 'done' | 'error'
  turnEnded?: boolean
  processRangeConfirmed?: boolean
  stopReview?: { actor:string; evidence:string; at:string }
}

type ReceiptProps = {
  session: string
  turn: string
  label?: string
  review?: boolean
  onIndependent?: () => void
  onReviewed?: () => void
}

export default function ChatReceipt(props: ReceiptProps) {
  return <ReceiptDetails key={JSON.stringify([props.session, props.turn])} {...props} />
}

function ReceiptDetails({ session, turn, label = '查看本轮记录', review, onIndependent, onReviewed }: ReceiptProps) {
  const [actor,setActor]=useState('')
  const [evidence,setEvidence]=useState('')
  const [accepted,setAccepted]=useState(false)
  const [receipt, setReceipt] = useState<Receipt>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [answer, setAnswer] = useState('')
  const replay = useRef<AbortController | null>(null)
  useEffect(() => () => replay.current?.abort(), [])
  function recover() {
    setBusy(true)
    setError('')
    let saved = ''
    const failed = () => {
      replay.current?.abort()
      setBusy(false)
      setError('暂时无法读取原回答，请核对原会话与账号。')
    }
    // Resume-only uses the authorized event log. No prompt is submitted.
    replay.current = streamChat('', undefined, session, token => { saved += token }, key => {
      if ((key && key !== session) || !saved) return failed()
      setAnswer(saved)
      setBusy(false)
    }, failed, undefined, undefined, failed, turn, true, failed, [], undefined, undefined,
    undefined, text => { saved = text })
  }
  const opened = useRef(false)
  const lookup = useCallback(async () => {
    setAnswer('')

    setBusy(true)
    setError('')
    setReceipt(undefined)
    try {
      const result = await request<Receipt>(
        '/api/chat/jobs/' + encodeURIComponent(turn) + '/receipt?sessionId=' + encodeURIComponent(session),
        { signal: AbortSignal.timeout(15000), cache: 'no-store' })
      if (result.turnId !== turn || result.sessionId !== session) throw Error('会话或轮次不匹配')
      setReceipt(result)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '暂时无法读取对话记录，请稍后再查。')
    } finally {
      setBusy(false)
    }
  }, [session, turn])
  // Keep automatic lookup once per receipt even under a strict-mode effect replay.
  useEffect(() => {
    if (!review || opened.current) return
    opened.current = true
    void lookup()
  }, [review, lookup])
  async function takeOver(){
    if(!receipt?.requestId||busy||!accepted)return
    setBusy(true)
    setError('')
    try{
      await request('/api/chat/stop-review',{
        method:'POST', headers:{ 'Content-Type':'application/json' },signal:AbortSignal.timeout(15000),
        body:JSON.stringify({ sessionId:session,turnId:turn,requestId:receipt.requestId,actor,evidence,accepted }),
      })
      await lookup()
      onReviewed?.()
    }catch(reason){
      setError(reason instanceof Error?reason.message:'交接结果待核对，请重新查回。')
    }finally{setBusy(false)}
  }
  return <details open={review} className="thinking-block chat-receipt" data-review={review}
    onToggle={(event) => { if (!review && event.currentTarget.open && !busy && !receipt) void lookup() }}>
    <summary><IconChevron size={14} /><span>{review?'接手核查停止结果':label}</span></summary>
    {error && <p role="alert">{error}</p>}
    {receipt && <>
      <details className="chat-receipt-ids">
        <summary>核对操作编号</summary>
        <p>对话 {session}<br />本轮 {turn}<br />操作 {receipt.requestId || '未记录'}</p>
      </details>
      {!review&&<p>{receipt.state === 'done' ? '本轮已结束' : receipt.state === 'error' ? '本轮异常结束' : '暂未查到结束记录'}。
        模型服务是否受理、是否计费，请对照服务商账单。查看记录不会重发。</p>}
      {review && (!receipt.turnEnded || receipt.processRangeConfirmed !== false) &&
        <p role="status">还没有对应的停止记录。请稍后重新查回。</p>}
      {review && receipt.turnEnded && receipt.processRangeConfirmed===false && <>
        <p>对话已结束，后台操作是否停止仍待核查。请核对处理记录、账单和平台回执，避免重复提交。</p>
        {receipt.stopReview ? <>
          <p>核查人 {receipt.stopReview.actor} · {new Date(receipt.stopReview.at).toLocaleString('zh-CN', { hour12: false })}</p>
          <p>核查记录 · {receipt.stopReview.evidence}</p>
          {onIndependent&&<><p>新对话不带入原任务、附件或授权。</p>
            <button type="button" className="sm-btn" onClick={onIndependent}>另开空白对话</button></>}
        </> : receipt.requestId && receipt.state!=='pending' ? <div style={{ display:'grid', gap:8 }}>
          <label>核查人<input className="sm-field" value={actor} maxLength={100} onChange={e=>setActor(e.target.value)}/></label>
          <label>已核对的记录和待办<textarea className="sm-field" rows={3} value={evidence} maxLength={1000}
            placeholder="记录已核实的事实和未决事项，请勿填写密钥" onChange={e=>setEvidence(e.target.value)}/></label>
          <label><input type="checkbox" checked={accepted} onChange={e=>setAccepted(e.target.checked)}/> 我接手核查，不重发结果未明的操作</label>
          <button type="button" className="sm-btn sm-btn--primary" disabled={busy||!actor.trim()||!evidence.trim()||!accepted}
            onClick={()=>void takeOver()}>登记核查交接</button>
        </div> : <p>操作记录尚不完整，请稍后重新查回。</p>}
      </>}
      {receipt.state === 'done' && (answer
        ? <p style={{ whiteSpace: 'pre-wrap' }}>{answer}</p>
        : <button className="sm-btn" type="button" disabled={busy} onClick={recover}>查看已保存的回答</button>)}
    </>}
    <button type="button" className="sm-btn sm-btn--ghost" disabled={busy} onClick={() => void lookup()}>
      {busy ? '正在查回…' : '重新查回'}
    </button>
  </details>
}
