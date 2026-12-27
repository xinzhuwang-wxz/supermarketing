import { useEffect, useRef, useState } from 'react'
import { discussionTarget, openDiscussion } from '../lib/chatObject'
import ChatLocation from './ChatLocation'
import { loadInbox } from '../lib/operationsInbox'
import type { Account, Variant } from '../lib/manuscripts'

export default function DiscussManuscript({ source, version, account, blocked }: {
  source: string
  version: Variant
  account?: Account
  blocked: boolean
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const current = useRef<AbortController | null>(null)
  useEffect(() => () => current.current?.abort(), [source, version.id, version.revision, account?.accountId,
    account?.bindingGeneration, blocked])

  async function target(signal: AbortSignal) {
    const data = await loadInbox(signal)
    const task = data.items.find(row => row.kind === 'manuscript' && row.reference === source && row.id === version.id)
    if (!task || task.revision !== String(version.revision) || data.accountId !== (account?.accountId || '') ||
      data.bindingGeneration !== (account?.bindingGeneration ?? null)) throw Error('账号或稿件版本已变化，请刷新工作室后再讨论。')
    const object = discussionTarget(data, task)
    if (!object) throw Error('当前稿件暂不可讨论')
    return object
  }

  async function open() {
    if (blocked || current.current && !current.current.signal.aborted) return
    const controller = new AbortController()
    current.current = controller
    setBusy(true)
    setError('')
    try {
      const object = await target(controller.signal)
      if (!controller.signal.aborted) openDiscussion(object)
    } catch (cause) {
      if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : '无法核对原稿，请刷新工作室。')
    } finally {
      if (controller === current.current) {
        current.current = null
        setBusy(false)
      }
    }
  }

  return <div className="ms-row">
    <button type="button" className="sm-btn" onClick={open} disabled={blocked || busy}>
      {busy ? '核对稿件中…' : '与 Agent 讨论此稿'}
    </button>
    <ChatLocation key={version.id + ':' + version.revision + ':' + account?.bindingGeneration}
      target={target} disabled={blocked || busy} account={account?.displayName || '本地工作区'} />
    <small>{blocked ? '请先保存或核对版本' : '只读讨论 · v' + version.revision}</small>
    {error && <span role="alert">{error}</span>}
  </div>
}
