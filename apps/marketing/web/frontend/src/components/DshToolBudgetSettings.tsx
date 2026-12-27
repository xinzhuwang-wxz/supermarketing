import { useEffect, useState } from 'react'
import './DshToolBudgetSettings.css'
import { serviceMessage, fetchDshToolBudget, saveDshToolBudget, type DshToolBudgetStatus } from '../lib/api'

export default function DshToolBudgetSettings({ onRestart, restarting, onDirty, onBusy }: {
  onDirty: (dirty: boolean) => void
  onBusy: (busy: boolean) => void
  onRestart: () => void
  restarting: boolean
}) {
  const [status, setStatus] = useState<DshToolBudgetStatus>()
  const [enabled, setEnabled] = useState(false)
  const [calls, setCalls] = useState('')
  const [timeout, setTimeoutValue] = useState('')
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')

  const [retry, setRetry] = useState(0)
  const dirty = !!status && (enabled !== !!status.configured || (enabled &&
    (calls !== String(status.configured?.maxCalls) || timeout !== String(status.configured?.timeoutMs))))
  useEffect(() => { onDirty(dirty) }, [dirty, onDirty])
  useEffect(() => { onBusy(busy) }, [busy, onBusy])

  function apply(value: DshToolBudgetStatus) {
    setStatus(value)
    setEnabled(value.configured !== null)
    setCalls(value.configured ? String(value.configured.maxCalls) : '')
    setTimeoutValue(value.configured ? String(value.configured.timeoutMs) : '')
  }

  useEffect(() => {
    let current = true
    fetchDshToolBudget().then((value) => { if (current) apply(value) })
      .catch((error) => { if (current) setMessage(error.message.includes('独立进程') ? '工具预算由管理员管理，请联系管理员调整。' : error.message) })
    return () => { current = false }
  }, [retry])

  return <section className="dsh-tool-budget" aria-label="每轮工具预算">
    <div className="dsh-budget-heading">
      <h3>每轮工具预算</h3>
      <span>{status?.issue ? '预算未确认 · 新任务暂停' : status ? (status.active ? `当前每轮 ${status.active.maxCalls} 次 / ${status.active.timeoutMs} 毫秒` : '当前未启用') : message ? '状态未确认' : '正在读取'}</span>
    </div>
    <p className="foot-note">限制每轮对话的工具调用次数和等待时间。此设置不限制模型费用。</p>
    {status?.issue && <p role="alert">{serviceMessage(status.issue, '请管理员核对当前限制，再恢复任务')}</p>}
    {status && <form onChange={() => setMessage('')} onSubmit={async (event) => {
      event.preventDefault()
      setBusy(true)
      setMessage('')
      try {
        apply(await saveDshToolBudget(enabled ? { maxCalls: Number(calls), timeoutMs: Number(timeout) } : null))
        setMessage('工具预算已保存。')
      } catch (error) {
        setMessage(error instanceof Error ? error.message : '工具预算保存失败')
      } finally { setBusy(false) }
    }}>
      <fieldset aria-label="工具调用限制" disabled={status.locked || busy || restarting}>
        <label className="dsh-budget-toggle"><input type="checkbox" checked={enabled} onChange={event => setEnabled(event.target.checked)} /> 启用工具预算</label>
        {enabled && <div className="dsh-budget-values">
          <label className="field-label">最多调用次数
            <input className="field" type="number" min="0" max="10000" required value={calls} onChange={event => setCalls(event.target.value)} />
          </label>
          <label className="field-label">超时时间（毫秒）
            <input className="field" type="number" min="1" max="3600000" required value={timeout} onChange={event => setTimeoutValue(event.target.value)} />
          </label>
        </div>}
        <button className="sm-btn sm-btn--primary" type="submit">{busy ? '正在保存' : '保存工具预算'}</button>
      </fieldset>
      {status.locked && <p className="foot-note">预算由管理员统一设置。</p>}
      {status.restartRequired && <p className="foot-note">
        {status.issue ? '修复后请重启并重新读取状态。' : '重启本机服务后生效。'}
        <button className="btn btn-sm" type="button" disabled={restarting || busy} onClick={onRestart}>重启本机服务</button></p>}
    </form>}
    {(status || message) && <button className="sm-btn" type="button"
      disabled={busy || restarting || dirty} onClick={() => { setStatus(undefined); setMessage(''); setRetry(value => value + 1) }}>重新读取</button>}
    {message && <p role="status">{message}</p>}
  </section>
}
