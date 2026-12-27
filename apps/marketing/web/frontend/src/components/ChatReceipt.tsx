import { useEffect, useRef, useState } from 'react'
import { IconChevron } from './icons'
import { request, streamChat } from '../lib/api'

type Receipt = {
  sessionId: string
  turnId: string
  requestId?: string
  route: { protocol?: string; revision?: string; imageInput?: boolean | null }
  state: 'pending' | 'done' | 'error'
}

export default function ChatReceipt({ session, turn, label = '查回原请求' }: { session: string; turn: string; label?: string }) {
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
  const lookup = async () => {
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
      setError(reason instanceof Error ? reason.message : '暂时查不到原请求，请稍后再查。')
    } finally {
      setBusy(false)
    }
  }
  return <details className="thinking-block" style={{ overflowWrap: 'anywhere' }}
    onToggle={(event) => { if (event.currentTarget.open && !busy && !receipt) void lookup() }}>
    <summary><IconChevron size={14} /><span>{label}</span></summary>
    <p>会话 {session}<br />轮次 {turn}</p>
    {error && <p role="alert">{error}</p>}
    {receipt && <>
      <p>DSH 请求 {receipt.requestId || '未记录'}</p>
      {receipt.route.revision ? <p>放行配置 {receipt.route.revision?.slice(0, 12)} · {receipt.route.protocol}
        <br />图片输入{receipt.route.imageInput == null ? '未声明' : receipt.route.imageInput ? '已声明' : '已关闭'}</p>
        : <p>原轮未记录配置版本。</p>}
      <p>{receipt.state === 'done' ? '本轮已结束' : receipt.state === 'error' ? '本轮异常结束' : '暂未查到结束记录'}。
        供应商受理和费用待核对。查回不会重新发送。</p>
      {receipt.state === 'done' && (answer
        ? <p style={{ whiteSpace: 'pre-wrap' }}>{answer}</p>
        : <button className="sm-btn" type="button" disabled={busy} onClick={recover}>查看已保存的回答</button>)}
    </>}
    <button type="button" className="sm-btn" disabled={busy} onClick={() => void lookup()}>
      {busy ? '正在查回…' : '重新查回'}
    </button>
  </details>
}
