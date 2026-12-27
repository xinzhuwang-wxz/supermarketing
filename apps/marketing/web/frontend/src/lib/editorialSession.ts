/** A pending command belongs to one browser tab and one manuscript version. */
import { useEffect, useEffectEvent, useRef, useState } from 'react'
import { onAccountBindingChange, onAccountSelectionChange } from './api'
import { manuscripts, type Manuscript, type Variant } from './manuscripts'
import { editorial, onEditorialRevocation, rejected, resolutionKey, type Command, type History, type Proposal } from './editorial'

type Options = {
  source: Manuscript
  version?: Variant
  clear: () => void
  done: (source: Manuscript, id: string, notice: string, showNext?: boolean) => void
}

export const resultLabel = {
  merged: '已合并独立修改', applied: '改稿已保存', unchanged: '内容未变化', conflict: '有冲突，等待人工确认',
  locked: '已锁定', unlocked: '已解除锁定', resolved: '已处理冲突', undone: '已撤销并保留历史',
}

function pendingCommand(key: string): Command | undefined {
  try {
    const raw = sessionStorage.getItem(key)
    return raw ? JSON.parse(raw) : undefined
  } catch { return undefined }
}

/** Re-read the durable receipt after a write, reconnect, account change or manual refresh. */
export function useEditorialSession({ source, version, clear, done }: Options) {
  const key = ['ms-command', location.pathname, source.id, version?.id].join(':')
  const [history, setHistory] = useState<History>()
  const [pending, setPending] = useState(() => pendingCommand(key))
  const [canRetry, setCanRetry] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [loading, setLoading] = useState(!!version)
  const [saving, setSaving] = useState(false)
  const [rationale, setRationale] = useState('')
  const current = useRef<AbortController | null>(null)
  const submitting = useRef(false)

  function forget() {
    sessionStorage.removeItem(key)
    setPending(undefined)
    setCanRetry(false)
  }
  async function read(command?: Command, refreshCopy = false) {
    if (!version) return
    current.current?.abort()
    const controller = new AbortController()
    current.current = controller
    const { signal } = controller
    return editorial.history(source.id, version.id, signal).then(async data => {
      if (signal.aborted) return
      if (data.originalId !== source.id || data.variantId !== version.id) throw Error('稿件归属已变化，请重新打开')
      setHistory(data)
      if (command) {
        const result = data.operations[command.requestId]?.result
        const grant = data.grantOperations[command.requestId]
        if (command.action === 'grant' ? !grant : !result) {
          setCanRetry(true)
          setError('尚未查到本次操作，可继续查回或用原编号重试')
          return
        }
        if (command.action === 'grant') {
          forget()
          setNotice(data.grantId ? '已授权 Agent 编辑此稿' : '此稿的 Agent 授权已关闭')
          return
        }
        const latest = await manuscripts.get(source.id, signal)
        if (signal.aborted) return
        const saved = latest.variants.find(v => v.id === version.id)
        if (latest.id !== source.id || !saved || saved.revision < result.revision) {
          throw Error('已查到操作回执，稿件版本尚未同步，请再次查回')
        }
        forget()
        if (command.action === 'edit') clear()
        if (command.action === 'resolve') sessionStorage.removeItem(resolutionKey(version.id, command.conflictId))
        setRationale('')
        window.dispatchEvent(new Event('manuscript-calendar-updated'))
        const changed = result.reviewInvalidated || result.status === 'applied' || result.status === 'merged'
        done(latest, version.id, resultLabel[result.status], changed && saved.revision === result.revision && result.status !== 'conflict')
      } else if (refreshCopy && data.revision !== version.revision) {
        const latest = await manuscripts.get(source.id, signal)
        if (!signal.aborted) done(latest, version.id, '已读取最新稿件')
      }
    }).catch(cause => {
      if (!signal.aborted) {
        setHistory(undefined)
        setError(cause instanceof TypeError
          ? command ? '暂时无法确认写入结果，已保留本次操作。连接恢复后请查回' : '暂时无法连接工作室，请刷新协作记录'
          : cause instanceof Error ? cause.message : '协作记录读取失败，请重试')
      }
    }).finally(() => {
      if (!signal.aborted) setLoading(false)
    })
  }
  function reload(command?: Command, refreshCopy = false) {
    setLoading(true)
    setCanRetry(false)
    setError('')
    return read(command, refreshCopy)
  }
  const load = useEffectEvent(() => { void read(pendingCommand(key)) })
  const versionId = version?.id
  useEffect(() => {
    if (!versionId) return
    load()
    function invalidate() {
      current.current?.abort()
      setHistory(undefined)
      setCanRetry(false)
      setLoading(false)
      setError('经营账号或绑定发生变化，请刷新协作记录')
    }
    const offGrant = onEditorialRevocation(id => {
      if (id !== versionId) return
      setHistory(previous => previous && { ...previous, grantId: '' })
      setNotice('此稿的 Agent 授权已关闭')
      if (!submitting.current) load()
    })
    const offAccount = onAccountSelectionChange(invalidate)
    const offBinding = onAccountBindingChange(invalidate)
    return () => { current.current?.abort(); offAccount(); offBinding(); offGrant() }
  }, [key, versionId])

  async function send(command: Command) {
    if (!version || submitting.current || current.current?.signal.aborted) return
    const origin = current.current
    submitting.current = true
    setNotice('')
    setError('')
    setSaving(true)
    setCanRetry(false)
    try {
      sessionStorage.setItem(key, JSON.stringify(command))
      setPending(command)
      try {
        await editorial.submit(source.id, version.id, command)
      } catch (cause) {
        if (origin?.signal.aborted) return
        if (rejected(cause)) {
          forget()
          throw cause
        }
        // A lost response may follow a successful commit. Look it up before offering a retry.
      }
      if (!origin?.signal.aborted) await reload(command)
    } catch (cause) {
      setError(cause instanceof DOMException ? '无法暂存本次操作，请检查浏览器存储后重试'
        : cause instanceof Error ? cause.message : '未能保存操作，请刷新协作记录')
    } finally {
      submitting.current = false
      setSaving(false)
    }
  }
  function submit(change: Proposal, base = version?.revision) {
    if (!base || pending || !history || loading) return
    void send({ ...change, rationale, requestId: crypto.randomUUID(), baseRevision: base })
  }

  const conflicts = Object.values(history?.conflicts ?? {}).filter(item => item.status === 'open')
    .sort((a, b) => a.currentRevision - b.currentRevision)
  const locked = !!history?.lock?.locked
  return {
    history, pending, saving, loading, error, notice, rationale, setRationale, submit, conflicts, locked,
    ahead: !!history && history.revision !== version?.revision,
    refresh: (refreshCopy: boolean) => { setNotice(''); void reload(pending, refreshCopy) },
    retry: pending && canRetry ? () => { void send(pending) } : undefined,
  }
}
