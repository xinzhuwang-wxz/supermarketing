import { useEffect, useRef, useState } from 'react'
import { onAccountBindingChange, onAccountSelectionChange, request } from '../lib/api'
import type { PublicationReader } from '../lib/publishRecovery'

import { type Readback as Result, observations, valid } from './wechatReadback'
import WeChatObservation from './WeChatObservation'

type Reader = PublicationReader & { displayName: string }
type State =
  | { kind: 'idle' | 'local' | 'checking' }
  | { kind: 'error'; text: string }
  | { kind: 'found'; reader: Reader; result: Result }

type Props = {
  operationId: string
  currentReader: (signal: AbortSignal) => Promise<Reader | null>
  onScopeLost: () => void
}

function sameReader(current: Reader | null, expected: Pick<PublicationReader, 'accountId' | 'bindingGeneration'>) {
  return current?.platform === 'wechat-oa' && current.accountId === expected.accountId &&
    current.bindingGeneration === expected.bindingGeneration
}

export default function WeChatReceiptLookup({ operationId, currentReader, onScopeLost }: Props) {
  const [state, setState] = useState<State>({ kind: 'idle' })
  const pending = useRef<AbortController | null>(null)
  const loading = state.kind === 'local' || state.kind === 'checking'

  function clear(text: string) {
    pending.current?.abort()
    pending.current = null
    setState({ kind: 'error', text })
  }

  useEffect(() => {
    const reset = () => clear('账号或绑定已变化，请切回原公众号再查看')
    const selection = onAccountSelectionChange(reset)
    const binding = onAccountBindingChange(reset)
    function hide() {
      if (!document.hidden) return
      pending.current?.abort()
      pending.current = null
      setState({ kind: 'idle' })
    }
    document.addEventListener('visibilitychange', hide)
    return () => {
      selection()
      binding()
      document.removeEventListener('visibilitychange', hide)
      pending.current?.abort()
    }
  }, [])

  async function check(confirmed?: Reader) {
    if (pending.current || !/^[a-f0-9]{32}$/.test(operationId)) return
    const controller = new AbortController()
    pending.current = controller
    const { signal } = controller
    setState({ kind: confirmed ? 'checking' : 'local' })
    try {
      const reader = await currentReader(signal)
      if (signal.aborted) return
      if (!reader || reader.platform !== 'wechat-oa' || !reader.accountId || reader.bindingGeneration < 1 ||
          (confirmed && !sameReader(reader, confirmed))) {
        onScopeLost()
        clear('请选中原公众号，重新核对本次绑定')
        return
      }
      const scope = new URLSearchParams({ accountId: reader.accountId, bindingGeneration: String(reader.bindingGeneration) })
      const path = '/api/publish/wechat-oa/operations/' + operationId + '/readback?' + scope
      const result = await request<Result>(path, { method: confirmed ? 'POST' : 'GET', signal, cache: 'no-store' })
      if (signal.aborted) return
      const latest = await currentReader(signal)
      if (signal.aborted) return
      if (!sameReader(latest, reader) || !valid(result, reader, operationId, Boolean(confirmed))) {
        onScopeLost()
        clear('原操作或账号授权未能核对，请检查绑定后再查看')
        return
      }
      setState({ kind: 'found', reader, result })
    } catch (cause) {
      if (signal.aborted) return
      const status = (cause as { status?: number })?.status
      if (status === 403 || status === 409) onScopeLost()
      clear(status === 403 ? '请切回原公众号并核对读取授权'
        : status === 404 ? '本机未找到可核实的原存稿记录'
        : status === 409 ? '请核对原回执、绑定及登录状态。若已有查询在进行，稍后查看上次核实'
        : '暂时无法读取核实结果，请稍后查看上次核实')
    } finally {
      if (pending.current === controller) pending.current = null
    }
  }

  return <section className="wechat-receipt-lookup" aria-label="公众号草稿去向">
    <h2>公众号草稿去向</h2>
    <p>存稿回执只记录当时的结果。查看上次核实只读本机，换绑后须核对原账号和公众号主体。</p>
    {state.kind === 'found' && <div role="status">
      <h3>{observations[state.result.status][0]}</h3>
      {typeof state.result.originalTitle === 'string' && <p>{state.result.originalTitle}</p>}
      <dl>
        <div><dt>当前公众号</dt><dd>{state.reader.displayName} · 第 {state.result.bindingGeneration} 代绑定</dd></div>
        <div><dt>原操作</dt><dd>第 {state.result.originalGeneration} 代绑定 · 当时已存草稿</dd></div>
      </dl>
      {state.result.originalGeneration !== state.reader.bindingGeneration &&
        <p>同一公众号主体指纹匹配，仅核实旧记录，原审批不会续用。</p>}
      <WeChatObservation result={state.result} />
      <p>后台核实将联网只读草稿箱和发表记录，不会存稿或发表。</p>
    </div>}
    {state.kind === 'error' && <p role="alert">{state.text}</p>}
    <div className="wechat-receipt-actions">
      {loading ? <>
        <span role="status">{state.kind === 'checking' ? '正在核实公众号后台…' : '正在读取本机记录…'}</span>
        <button type="button" className="sm-btn" onClick={() => clear('已停止等待，可稍后查看本机记录')}>停止等待</button>
      </> : <>
        {state.kind === 'found' && <button type="button" className="sm-btn sm-btn--primary"
          onClick={() => void check(state.reader)}>到公众号后台核实</button>}
        <button type="button" className="sm-btn" onClick={() => void check()}>查看上次核实</button>
        {state.kind === 'error' && <a className="sm-btn sm-btn--ghost" href="#/accounts">核对账号授权</a>}
      </>}
    </div>
  </section>
}
