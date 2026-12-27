import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { ApiError, onAccountDirectoryChange, request } from '../lib/api'
import { cycleDialogFocus } from '../lib/navigationFocus'
import { canLeave } from '../lib/pageNavigation'
import { DirectoryPaging, directorySize } from './DirectoryPaging'
import { PlatformMark } from './AccountDirectory'
import { IconAccounts, IconCheck, IconSearch } from './icons'
import type { useWorkspaceAccount } from './useWorkspaceAccount'
import { accountHint, selectionOptions, type Directory } from './workspaceNavigation'
import './OperatingAccounts.css'
import './WorkspaceSwitcher.css'

export type Workspace = ReturnType<typeof useWorkspaceAccount>
type Account = Directory['accounts'][number]
const base = '/api/operating-accounts'

export function WorkspaceLabel({ workspace, compact }: { workspace: Workspace; compact?: boolean }) {
  const { name, accountId, displayName, platform, platformName } = workspace
  const label = displayName?.split(/\s*·\s*/u)
  const compactName = label && label.length > 1 ? label.filter(part=>part!==platformName).join(' · ') : displayName
  return <>
    {platform ? <PlatformMark platform={platform} /> : <IconAccounts size={17} />}
    <span className="nav-label workspace-label">
      <span>{compactName || name}</span>
      {accountId && <small>{platformName}{workspace.duplicate && ' · ' + (workspace.hint || workspace.prefix)}</small>}
    </span>
    {compact && accountId && <small>
      {workspace.duplicate ? workspace.hint?.slice(-2) || workspace.compactPrefix : displayName?.slice(0, 2)}
    </small>}
  </>
}

type Props = { workspace: Workspace; onClose: () => void; onManage: () => void }

export default function WorkspaceSwitcher({ workspace, onClose, onManage }: Props) {
  const dialog = useRef<HTMLDialogElement>(null)
  const search = useRef<HTMLInputElement>(null)
  const [query, setQuery] = useState('')
  const [offset, setOffset] = useState(0)
  const term = query.trim()
  const [directory, setDirectory] = useState<Directory>()
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const [reload, setReload] = useState(0)
  useEffect(() => onAccountDirectoryChange(() => setReload(n => n + 1)), [])
  useLayoutEffect(() => {
    const root = dialog.current!
    root.showModal()
    if (window.matchMedia('(min-width: 769px)').matches) search.current?.focus()
    return () => root.close()
  }, [])
  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    const params = new URLSearchParams({ overview:'true', limit: String(directorySize), offset: String(offset), query: term })
    const timer = window.setTimeout(() => {
      request<Directory>(base + '?' + params, { signal }).then((data) => {
        if (signal.aborted) return
        if (offset && !data.accounts.length) { setOffset(0); return }
        setDirectory(data)
        setError('')
      }).catch(() => {
        if (!signal.aborted) setError('经营账号暂时无法读取，请检查连接后重试')
      })
    }, term ? 160 : 0)
    return () => { controller.abort(); window.clearTimeout(timer) }
  }, [workspace.accountId, workspace.generation, reload, offset, term])

  async function choose(target?: Account) {
    if (!directory || pending) return
    const id = target?.accountId ?? null
    if (id === directory.active) { onClose(); return }
    setPending(true)
    setError('')
    try {
      if (!dialog.current?.open) return
      if (!canLeave(window.location.hash)) {
        setError('已保留当前账号，请先处理未保存的工作')
        return
      }
      const response = await request<{ accountId?: string; active?: null }>(
        id ? base + '/' + encodeURIComponent(id) + '/select' : base + '/clear-selection',
        selectionOptions(directory.current, target))
      if (id ? response.accountId !== id : response.active !== null) {
        setError('切换结果待核对，请刷新账号列表')
        return
      }
      onClose()
    } catch (error) {
      setDirectory(undefined)
      setError(error instanceof ApiError && error.status === 409
        ? '账号或权限已有变化，请刷新列表后重新选择' : '未能确认当前账号，请先刷新账号列表')
    } finally { setPending(false) }
  }

  const names = new Map(directory?.platforms?.map(item => [item.platform, item.name]))
  const groups = new Map<string, Account[]>()
  for (const account of directory?.accounts ?? []) {
    const { platform } = account
    if (!groups.has(platform)) groups.set(platform, [])
    groups.get(platform)!.push(account)
  }
  function hint(account: Account) {
    const label = accountHint(account)
    if (!account.duplicate) return label
    const ambiguous = groups.get(account.platform)?.some(other => other.accountId !== account.accountId &&
      other.displayName === account.displayName && accountHint(other) === label)
    if (!ambiguous && label) return label
    return [label, account.subject || account.prefix].filter(Boolean).join(' · ')
  }
  return <dialog className="account-switcher" aria-labelledby="switcher-title" ref={dialog}
    onKeyDown={cycleDialogFocus} onCancel={(e) => { e.preventDefault(); if (!pending) onClose() }}
    onClick={(e) => { if (e.target === e.currentTarget && !pending) onClose() }}>
    <div>
      <header>
        <h2 id="switcher-title">切换经营账号</h2>
        <button className="icon-btn" type="button" aria-label="关闭账号切换" disabled={pending} onClick={onClose}>×</button>
      </header>
      <label className="switcher-search">
        <IconSearch size={17} />
        <input ref={search} type="search" aria-label="搜索经营账号" placeholder="搜索名称、平台、定位或编号"
          value={query} maxLength={240} disabled={pending} onChange={(e) => {
            if (e.target.value.trim() !== term) { setOffset(0); setDirectory(undefined); setError('') }
            setQuery(e.target.value)
          }} />
      </label>
      {error && <p role="alert">{error}
        <button type="button" className="sm-btn sm-btn--ghost" onClick={() => { setError(''); setReload(n => n + 1) }}>刷新列表</button>
      </p>}
      <div className="switcher-items" aria-busy={pending}>
        {!directory && !error && <p role="status">正在读取经营账号…</p>}
        {directory && <>
          <button className="switcher-row" type="button" disabled={pending} aria-current={directory.active === null}
            onClick={() => void choose()}>
            <IconAccounts size={18} />本地工作区
            {directory.active === null && <IconCheck size={18} />}
          </button>
          {directory.current && !directory.accounts.some(row => row.accountId === directory.active) &&
            <p>当前账号 · {directory.current.displayName} · {names.get(directory.current.platform) || directory.current.platform}
              {hint(directory.current) && ' · ' + hint(directory.current)}</p>}
          {Array.from(groups, ([platform, accounts]) => <section key={platform}>
            <h3><PlatformMark platform={platform} />{names.get(platform) || platform}<span>{accounts.length}</span></h3>
            {accounts.map(account => (
              <button type="button" className="switcher-row" key={account.accountId} disabled={pending}
                title={account.displayName} aria-current={account.accountId === directory.active}
                onClick={() => void choose(account)}>
                <span>{account.displayName}{hint(account) && <small>{hint(account)}</small>}</span>
                {account.accountId === directory.active && <IconCheck size={18} />}
              </button>
            ))}
          </section>)}
          {!groups.size && <p role="status">{term ? '没有匹配的经营账号' : '还没有经营账号'}</p>}
        </>}
      </div>
      {directory && <DirectoryPaging offset={offset} total={directory.total ?? 0} disabled={pending}
        onPage={(next) => { setDirectory(undefined); setOffset(next) }} />}
      <footer>
        <span role="status">{pending ? '正在核对账号…' : '平台登录和发布授权需单独核对'}</span>
        <button type="button" className="sm-btn" disabled={pending} onClick={onManage}>管理账号</button>
      </footer>
    </div>
  </dialog>
}
