/** Idea dialogs use native modal focus management, including Escape and focus return. */
import { cycleDialogFocus } from '../lib/navigationFocus'
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { onAccountBindingChange, onAccountSelectionChange, request, type Idea } from '../lib/api'
import { createFromIdea, rejected, type Receipt } from '../lib/editorial'
import { channels, isChannel, type Channel } from '../lib/manuscripts'
import type { OperatingAccount } from './OperatingAccounts'
import { accountCaption, type PlanningAccount } from './planningAccount'
import { ideaNote } from './ideaPreview'
import './IdeaDraft.css'

export function IdeaDialog({ title, close, busy, children }: {
  title: string
  close: () => void
  busy: boolean
  children: ReactNode
}) {
  const ref = useRef<HTMLDialogElement>(null)
  useLayoutEffect(() => {
    const dialog = ref.current!
    dialog.showModal()
    dialog.querySelector<HTMLInputElement>('#idea-title')?.focus()
    return () => dialog.close()
  }, [])
  return <dialog className="modal idea-dialog" ref={ref} aria-labelledby="idea-dialog-title"
    onKeyDown={cycleDialogFocus}
    onCancel={(event) => { event.preventDefault(); if (!busy) close() }}
    onClick={(event) => {
      if (busy || event.target !== event.currentTarget) return
      const rect = event.currentTarget.getBoundingClientRect()
      if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) close()
    }}>
    <header>
      <h3 id="idea-dialog-title">{title}</h3>
      <button type="button" className="icon-btn" aria-label="关闭" title="关闭" onClick={close} disabled={busy}>×</button>
    </header>
    {children}
  </dialog>
}

type Directory = { active: string | null; accounts: OperatingAccount[] }
const href = (row: Receipt) => '#/manuscripts/' + row.manuscriptId + '/' + row.variantId

export function IdeaLinks({ rows, account }: { rows: Receipt[]; account?: PlanningAccount }) {
  return <>{rows.map(row => <a key={row.variantId} className="idea-act idea-open" href={href(row)}>
    打开稿件 · {channels[row.platform]?.label || row.platform} · 选题 v{row.ideaRevision} · {
      row.accountId ? account?.accountId === row.accountId ? account.displayName : '原账号' : '本地稿'}
  </a>)}</>
}

export default function IdeaDraft({ idea, receipts, close, refresh, workspace }: {
  workspace?: PlanningAccount
  idea: Idea
  receipts: Receipt[]
  close: () => void
  refresh: () => void
}) {
  const [directory, setDirectory] = useState<Directory>()
  const [accountId, setAccountId] = useState(idea.accountId || '')
  const [platform, setPlatform] = useState<Channel>('wechat-oa')
  const [busy, setBusy] = useState(false)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const [invalid, setInvalid] = useState(false)
  const inFlight = useRef(false)
  const active = useRef(true)
  useEffect(() => {
    let current = true
    active.current = true
    const invalidate = () => {
      active.current = false
      setInvalid(true)
      setError('经营账号或授权已变更，请返回选题库重新核对')
    }
    const unbind = onAccountBindingChange(invalidate)
    const unselect = onAccountSelectionChange(invalidate)
    request<Directory>('/api/operating-accounts').then((result) => {
      if (!current || !active.current) return
      const selected = result.accounts.find(row => row.accountId === result.active)
      if ((result.active || '') !== (workspace?.accountId || '') ||
          selected?.bindingGeneration !== workspace?.bindingGeneration ||
          (idea.accountId && (idea.accountId !== selected?.accountId ||
            (idea.bindingGeneration != null && idea.bindingGeneration !== selected.bindingGeneration)))) {
        invalidate()
        return
      }
      if (selected && isChannel(selected.platform)) {
        setPlatform(selected.platform)
        if (!idea.accountId) setAccountId(selected.accountId)
      }
      setDirectory(result)
    }).catch(() => {
      if (current && active.current) setError('经营账号读取失败，请返回后重试')
    })
    return () => { current = false; active.current = false; unbind(); unselect() }
  }, [idea.accountId, idea.bindingGeneration, workspace?.accountId, workspace?.bindingGeneration])
  const account = directory?.accounts.find(a => a.accountId === directory.active)
  const target = accountId && account?.accountId === accountId ? account : undefined
  const destination = target && isChannel(target.platform) ? target.platform : platform
  const reason = !directory || !accountId ? '' : !target ? '请先在「账号」切换到选题所属的经营账号'
    : !isChannel(target.platform) ? '此账号的平台暂不支持建稿，可用「讨论」继续' : ''
  const matches = receipts.filter(row => row.ideaRevision === idea.revision && row.platform === destination &&
    row.accountId === accountId && row.bindingGeneration === (target?.bindingGeneration ?? null))
  const disabled = !directory || invalid || !!reason || !!matches.length
  async function submit() {
    if (disabled || inFlight.current) return
    inFlight.current = true
    setBusy(true)
    setError('')
    try {
      const receipt = await createFromIdea(idea.id, idea.revision, {
        platform: destination, accountId, bindingGeneration: target?.bindingGeneration ?? null,
      })
      if (active.current) window.location.assign(href(receipt))
    } catch (cause) {
      if (active.current) {
        setError(cause instanceof Error ? cause.message : '未能建稿，请查回结果')
        setPending(!rejected(cause))
        refresh()
      }
    } finally {
      inFlight.current = false
      setBusy(false)
    }
  }
  return <IdeaDialog title="建待审稿" close={close} busy={busy}>
    <p><strong>{idea.title}</strong> · 选题 v{idea.revision}</p>
    <p>{idea.accountId ? accountCaption(workspace) : '公共选题'}</p>
    {idea.note && <p className="idea-draft-note">{ideaNote(idea)}</p>}
    <form onSubmit={(e) => { e.preventDefault(); void submit() }}>
      <fieldset disabled={busy || pending || invalid}>
        <label className="field-label">稿件账号
          <select className="field" disabled={!directory || !!idea.accountId} value={accountId} onChange={e => setAccountId(e.target.value)}>
            <option value="">无账号 · 本地编辑</option>
            {accountId && !target && <option value={accountId}>正在核对原账号</option>}
            {account && <option value={account.accountId}>{accountCaption(workspace || account)}</option>}
          </select>
        </label>
        <label className="field-label">目标平台
          <select className="field" disabled={!!accountId} value={destination} onChange={e => setPlatform(e.target.value as Channel)}>
            {(Object.keys(channels) as Channel[]).map(key => <option key={key} value={key}>{channels[key].label}</option>)}
          </select>
        </label>
      </fieldset>
      <p>选题和备注将作为初稿，保存至稿件工作室，等待人工审核。</p>
      {(error || reason) && <p role="alert">{error || reason}</p>}
      {matches.length > 0 && <div className="idea-foot">本版选题已建稿<IdeaLinks rows={matches} account={account} /></div>}
      <footer>
        <button type="button" className="btn btn-sm" disabled={busy} onClick={close}>取消</button>
        <button type="submit" className="btn btn-sm btn-primary" disabled={disabled || busy}>
          {busy ? '正在核对…' : pending ? '查回并继续' : '创建并打开'}
        </button>
      </footer>
    </form>
  </IdeaDialog>
}
