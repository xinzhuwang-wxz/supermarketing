// Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
import { splitTask } from '../lib/skillMaterials'
import mark from '../assets/mark.svg'
import { cycleDialogFocus } from '../lib/navigationFocus'
import { useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from 'react'
import { chatDraft, type ChatSession } from '../lib/store'
import { displayName } from '../lib/skillDisplayNames'
import WorkspaceSwitcher, { WorkspaceLabel, type Workspace } from './WorkspaceSwitcher'
import { HomePreference, MobileHomePicker } from './WorkspaceBar'
import type { HomeMode } from '../lib/workspaceHome'
import type { Destination } from './workspaceNavigation'
import SubNav from './SubNav'
import { onAccountSelectionChange, onAccountBindingChange } from '../lib/api'
import {
  IconSearch,
  IconNewChat, IconEdit, IconArchive, IconUnarchive, IconTrash, IconChevron,
} from './icons'
import { IconGear } from './settingsIcons'
import ThemeToggle from './ThemeToggle'
import { shortcuts } from '../lib/navigationPlugins'
import { definitions, studio, type Page } from '../lib/pageNavigation'
export type { Page } from '../lib/pageNavigation'

interface SidebarProps {
  currentPage: Page
  workspace: Workspace
  mode?: HomeMode
  onPageChange: (page: Page) => void
  sessions: ChatSession[]
  activeSessionId: string | null
  onSessionSelect: (id: string) => void
  onSessionDelete: (id: string) => void
  onSessionRename: (id: string, title: string) => void
  onSessionArchive: (id: string, archived: boolean) => void
  onNewChat: () => void
  onChatBackup: () => void
  onChatRecovery: (file: File) => void
  chatRecoveryBusy: boolean
  gatewayStatus: string
  apiDirect: boolean
  detailLabel?: string
  inStudio: boolean
  onOpenSettings: () => void
}

const COMPACT = '(max-width: 768px)'

const RAIL_KEY = 'sm_sidebar_collapsed'

export default function Sidebar({
  currentPage,
  mode,
  workspace,
  onPageChange,
  sessions,
  activeSessionId,
  onSessionSelect,
  onSessionDelete,
  onSessionRename,
  onSessionArchive,
  onNewChat,
  onChatBackup,
  onChatRecovery,
  chatRecoveryBusy,
  gatewayStatus,
  apiDirect,
  detailLabel,
  inStudio,
  onOpenSettings,
}: SidebarProps) {
  const [compact, setCompact] = useState(() => window.matchMedia(COMPACT).matches)
  const [collapsed, setCollapsed] = useState(() => {
    try { return localStorage.getItem(RAIL_KEY) === '1' } catch { return false }
  })
  const [query, setQuery] = useState('')
  const owner = workspace.accountId === undefined || workspace.accountId && workspace.generation === undefined
    ? undefined : JSON.stringify([workspace.accountId, workspace.generation])
  const [queryOwner, setQueryOwner] = useState(owner)
  // Allow page search during directory loading. Once a term belongs to a
  // confirmed account, never forward it to another account or generation.
  if (owner !== undefined && queryOwner !== owner) {
    setQueryOwner(owner)
    if (queryOwner !== undefined) setQuery('')
  }
  const [searchExpanded, setSearchExpanded] = useState(false)
  const iconOnly = !compact && collapsed
  const command = useRef<HTMLDialogElement>(null)
  const setRail = (value: boolean) => {
    setQuery('')
    setSearchExpanded(false)
    setCollapsed(value)
    try { localStorage.setItem(RAIL_KEY, value ? '1' : '0') } catch { /* This window only. */ }
  }
  const menu = useRef<HTMLDivElement>(null)
  function revealCurrentPage() {
    menu.current?.querySelector<HTMLElement>('[aria-current="page"]')?.scrollIntoView({ block: 'nearest' })
  }
  useLayoutEffect(() => {
    if (!compact) revealCurrentPage()
  }, [compact, iconOnly, currentPage, inStudio])
  const drawer = useRef<HTMLDialogElement>(null)
  const search = useRef<HTMLInputElement>(null)
  const [switching, setSwitching] = useState(false)
  function openWorkspace() {
    drawer.current?.close()
    setSwitching(true)
  }
  const openSearch = () => {
    drawer.current?.close()
    setSearchExpanded(true)
  }
  useLayoutEffect(() => {
    const node = command.current
    if (!node || !searchExpanded) return
    node.showModal()
    search.current?.focus()
    return () => node.close()
  }, [searchExpanded])
  const closeSearch = () => {
    // Let the native dialog restore its opener before React removes it.
    command.current?.close()
    drawer.current?.close()
    setQuery('')
    setSearchExpanded(false)
  }
  useEffect(()=>{
    const offSelection=onAccountSelectionChange(()=>setQuery(''))
    const offBinding=onAccountBindingChange((id)=>{if(id===workspace.accountId)setQuery('')})
    return ()=>{offSelection();offBinding()}
  },[workspace.accountId])
  const go = (page: Destination) => {
    closeSearch()
    if (page === studio.page) window.location.hash = '/' + studio.page
    else onPageChange(page)
  }
  function handleKeys(event: ReactKeyboardEvent<HTMLElement>) {
    if (event.defaultPrevented || event.nativeEvent.isComposing) return
    const origin = event.target as HTMLElement
    if (origin !== search.current && !origin.matches('.nav-item')) return
    if (event.key === 'Escape' && searchExpanded) {
      event.preventDefault()
      if (query) {
        setQuery('')
        search.current?.focus()
      } else closeSearch()
      return
    }
    if (event.key === 'Enter' && origin === search.current && query.trim()) {
      // Ranking helps scanning, but never resolves an ambiguous Enter.
      const matches = event.currentTarget.querySelectorAll<HTMLElement>('.nav-item')
      if (matches.length === 1 && matches[0].matches('[data-page-destination], [data-only-task]')) {
        event.preventDefault()
        matches[0].click()
      }
      return
    }
    if (!searchExpanded && (event.key === 'Home' || event.key === 'End')) {
      const items = event.currentTarget.querySelectorAll<HTMLButtonElement>('.nav-item')
      event.preventDefault()
      items[event.key === 'Home' ? 0 : items.length - 1]?.focus()
      return
    }
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return
    const links = Array.from(event.currentTarget.querySelectorAll<HTMLButtonElement>('.nav-item'))
    const index = links.findIndex(node => node === origin)
    const next = index < 0 ? event.key === 'ArrowDown' ? 0 : links.length - 1 : index + (event.key === 'ArrowDown' ? 1 : -1)
    event.preventDefault()
    const target = links[next] ?? (searchExpanded ? search.current : links.at(next < 0 ? -1 : 0))
    target?.focus()
  }
  useEffect(() => {
    const find = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.isComposing || event.altKey || event.shiftKey ||
          !(event.metaKey || event.ctrlKey) || event.key.toLowerCase() !== 'k') return
      if (document.querySelector('dialog[open]:not(#mobile-navigation), .settings-overlay, .overlay, [aria-modal="true"]')) return
      event.preventDefault()
      openSearch()
    }
    window.addEventListener('keydown', find)
    return () => window.removeEventListener('keydown', find)
  }, [])
  const returnFocus = useRef<'workspace' | 'menu' | null>(null)
  useLayoutEffect(() => {
    const media = window.matchMedia(COMPACT)
    const resize = () => {
      const owner = document.activeElement
      if (owner?.closest('.workspace-switch, .mobile-workspace, .account-switcher')) returnFocus.current = 'workspace'
      else if (owner?.closest('.sidebar, .mobile-nav, #mobile-navigation, .sm-search')) returnFocus.current = 'menu'
      setCompact(media.matches)
    }
    media.addEventListener('change', resize)
    // The viewport can cross the breakpoint between the initial render and this subscription.
    setCompact(media.matches)
    return () => media.removeEventListener('change', resize)
  }, [])
  useLayoutEffect(() => {
    const target = returnFocus.current
    if (!target || searchExpanded || switching) return
    returnFocus.current = null
    if (document.activeElement !== document.body || document.querySelector('dialog[open]')) return
    const selector = target === 'workspace'
      ? compact ? '.mobile-workspace' : '.workspace-switch'
      : compact ? '.mobile-menu-btn' : '.sidebar-find'
    document.querySelector<HTMLButtonElement>(selector)?.focus({ preventScroll:true })
  }, [compact, searchExpanded, switching])
  const [renamingId, setRenamingId] = useState<string | null>(null)
  const [renameValue, setRenameValue] = useState('')
  const [showArchived, setShowArchived] = useState(false)
  const recoveryFile = useRef<HTMLInputElement>(null)

  const startRename = (s: ChatSession) => { setRenamingId(s.id); setRenameValue(s.title) }
  const commitRename = () => {
    if (renamingId) onSessionRename(renamingId, renameValue)
    setRenamingId(null)
  }

  const active = sessions.filter(s => !s.archived && (s.messages.length > 0 || s.id === activeSessionId || chatDraft(s.id)))
  const archived = sessions.filter(s => s.archived)

  const renderItem = (s: ChatSession, isArchived: boolean) => {
    const draft = !s.messages.length ? chatDraft(s.id) : null
    const legacy = !draft?.taskSkill && draft?.count == null
      ? draft?.input.match(/^请执行 \/([a-zA-Z0-9_-]+)。(?:\r?\n(?:\r?\n)?|$)/) : null
    const skill = draft?.taskSkill || legacy?.[1]
    const body = draft?.input.slice(legacy?.[0].length ?? 0) ?? ''
    const task = splitTask(body, draft?.count ?? (skill ? Infinity : 0))
    const preview = task.text.trim().slice(0, 24)
    const fallback = skill ? displayName(skill) : task.records.length ? '任务材料' : '附件'
    const title = draft && s.title === 'New Chat'
      ? '待发送 · ' + (preview || (fallback === skill ? '技能任务' : fallback))
      : s.title === 'New Chat' ? '新对话' : s.title
    if (renamingId === s.id) {
      return (
        <div key={s.id} className="session-item">
          <input
            className="session-rename-input" aria-label="对话名称"
            value={renameValue}
            autoFocus
            onChange={e => setRenameValue(e.target.value)}
            onClick={e => e.stopPropagation()}
            onKeyDown={(e) => {
              if (e.nativeEvent.isComposing) return
              if (e.key === 'Enter') commitRename()
              else if (e.key === 'Escape') { e.preventDefault(); setRenamingId(null) }
            }}
            onBlur={commitRename}
          />
        </div>
      )
    }
    return (
      <div
        key={s.id}
        className={`session-item ${s.id === activeSessionId ? 'active' : ''}`}
        onClick={() => { drawer.current?.close(); onSessionSelect(s.id) }}
      >
        <button type="button" className="session-item-title" title={title}>{title}</button>
        <div className="session-actions">
          <button className="session-act" title="重命名" aria-label={'重命名 · ' + title}
            onClick={(e) => { e.stopPropagation(); startRename(s) }}><IconEdit size={14} /></button>
          <button className="session-act" title={isArchived ? '取消归档' : '归档'} aria-label={(isArchived ? '取消归档 · ' : '归档 · ') + title}
            onClick={(e) => { e.stopPropagation(); onSessionArchive(s.id, !isArchived) }}>
            {isArchived ? <IconUnarchive size={14} /> : <IconArchive size={14} />}
          </button>
          <button className="session-act danger" title="删除" aria-label={'删除 · ' + title}
            onClick={(e) => { e.stopPropagation(); onSessionDelete(s.id) }}><IconTrash size={14} /></button>
        </div>
      </div>
    )
  }

  const label = inStudio ? studio.label : detailLabel || definitions[currentPage].label
  // A session title may arrive after the user has already opened search.
  const routeKey = JSON.stringify([currentPage, mode, inStudio])
  const [searchRoute, setSearchRoute] = useState(routeKey)
  if (searchRoute !== routeKey) {
    setSearchRoute(routeKey)
    setSearchExpanded(false)
    setQuery('')
  }
  useEffect(() => {
    document.title = label + ' · SuperMarketing'
  }, [label])
  useEffect(() => { drawer.current?.close() }, [routeKey])

  const status = gatewayStatus === 'connected' ? (apiDirect ? '对话服务已连接' : '服务已连接')
    : gatewayStatus === 'disconnected' ? '对话未连接' : '正在连接…'
  const links = <SubNav current={inStudio ? studio.page : currentPage} onNavigate={go} query="" iconOnly={iconOnly}
    accountId={workspace.accountId} generation={workspace.generation} closeSearch={closeSearch} />
  const panel = (
    <div className="sidebar" data-collapsed={iconOnly} onKeyDown={handleKeys}>
      <div className="sidebar-header">
        <div className="sidebar-logo">
          {!iconOnly && <>
            <img className="sidebar-logo-icon" src={mark} alt="" />
            <span>SuperMarketing</span>
          </>}
          {!compact && <button className="sidebar-toggle" type="button" aria-expanded={!iconOnly}
            aria-label={iconOnly ? '展开侧栏' : '收起侧栏'} title={iconOnly ? '展开侧栏' : '收起侧栏'} onClick={() => setRail(!iconOnly)}>
            {iconOnly && <img className="sidebar-logo-icon" src={mark} alt="" />}
            <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7">
              <rect x="3" y="4" width="18" height="16" rx="3" /><path d="M9 4v16" />
            </svg>
          </button>}
          {compact && <button className="icon-btn" aria-label="关闭导航" onClick={() => drawer.current?.close()}>×</button>}
        </div>
      </div>

      <button type="button" className="workspace-switch" aria-haspopup="dialog" aria-label={'切换经营账号 · ' + workspace.name}
        onClick={openWorkspace} title={workspace.name + ' · 切换经营账号'}>
        <WorkspaceLabel workspace={workspace} compact={iconOnly} />
        {!iconOnly && <IconChevron size={15} />}
      </button>
      <button className="sidebar-find" type="button" onClick={openSearch} aria-label="搜索页面与任务"
        aria-haspopup="dialog" aria-keyshortcuts="Control+K Meta+K" aria-expanded={searchExpanded}>
        <IconSearch size={16} />
        <span className="nav-label">搜索页面与任务</span>
        {!compact && !iconOnly && <kbd>{navigator.platform.startsWith('Mac') ? '⌘ K' : 'Ctrl K'}</kbd>}
      </button>
      <div className="sidebar-scroll" ref={menu}>
        {!iconOnly && currentPage === 'chat' && (
          <div className="sidebar-section">
            <div className="sidebar-section-header">
              <span className="sidebar-section-title">对话历史</span>
              <button className="new-chat-btn" onClick={() => { drawer.current?.close(); onNewChat() }} title="新建对话">
                <IconNewChat size={16} /> 新对话
              </button>
            </div>
            <div className="session-list">
              {active.map(s => renderItem(s, false))}
              {archived.length > 0 && (
                <>
                  <button type="button" className="archived-header" aria-expanded={showArchived} onClick={() => setShowArchived(v => !v)}>
                    <span className={`archived-chevron ${showArchived ? 'open' : ''}`}><IconChevron size={14} /></span>
                    已归档 · {archived.length}
                  </button>
                  {showArchived && archived.map(s => renderItem(s, true))}
                </>
              )}
            </div>
            <details className="sidebar-backup">
              <summary><IconChevron size={14}/>备份与恢复</summary>
              {sessions.some(session => session.id === activeSessionId && session.messages.length > 0) &&
                <button type="button" className="new-chat-btn" disabled={chatRecoveryBusy} onClick={onChatBackup}>备份对话</button>}
              <button type="button" className="new-chat-btn" disabled={chatRecoveryBusy}
                onClick={() => recoveryFile.current?.click()}>恢复对话</button>
              <input ref={recoveryFile} accept=".json,application/json" type="file" aria-label="对话备份文件" hidden
                onChange={(event) => {
                  const file = event.target.files?.[0]
                  event.target.value = ''
                  if (file) onChatRecovery(file)
                }} />
            </details>
          </div>
        )}
        {links}
      </div>
      {compact && <HomePreference />}
      <div className="sidebar-status">
        <ThemeToggle />
        <span className={`status-dot ${gatewayStatus === 'connected' ? '' : 'offline'}`} />
        <span className="sidebar-status-text" role="status" title={status}>{status}</span>
        <button className="settings-gear" aria-label="设置" onClick={() => { drawer.current?.close(); onOpenSettings() }} title="设置（模型 · 环境 · 更多）">
          <IconGear size={16} /><span className="nav-label">设置</span>
        </button>
      </div>
    </div>
  )

  const picker = switching && <WorkspaceSwitcher key="workspace-picker" workspace={workspace} onClose={() => setSwitching(false)}
    onManage={() => { setSwitching(false); go('accounts') }} />
  const palette = searchExpanded && <dialog key="page-search" className="sm-search" ref={command}
    aria-label="搜索页面与任务" onCancel={(event)=>{event.preventDefault(); closeSearch()}}
    onClick={(event)=>{if (event.currentTarget===event.target) closeSearch()}}
    onKeyDown={(event)=>{cycleDialogFocus(event); handleKeys(event)}}>
    <div>
      <div className="sm-search-bar">
        <IconSearch size={20}/>
        <input ref={search} type="search" aria-label="搜索页面" placeholder="搜索页面、任务或作品" maxLength={256}
          value={query} onChange={(event) => { setQueryOwner(owner); setQuery(event.target.value) }}/>
        <button type="button" className="sm-btn sm-btn--ghost" onClick={closeSearch}>关闭</button>
      </div>
      <div className="sm-search-results">
        {query.trim() ? <SubNav current={inStudio ? studio.page : currentPage} onNavigate={go}
          query={query} accountId={workspace.accountId} generation={workspace.generation}
          iconOnly={false} closeSearch={closeSearch}/> :
          <div className="sm-quick">
            <h2>快速前往</h2>
            {shortcuts.map(item => <button key={item.page} type="button" className="nav-item" onClick={() => go(item.page)}>
              <item.Icon size={16}/>{item.label}
            </button>)}
            <button type="button" className="nav-item" onClick={()=>{closeSearch();onOpenSettings()}}><IconGear size={16}/>设置</button>
          </div>}
      </div>
      <footer>
        <span>{workspace.displayName || workspace.name}</span>
        <span><kbd>↑</kbd> <kbd>↓</kbd> 选择　<kbd>Enter</kbd> 打开　<kbd>Esc</kbd> 退出</span>
      </footer>
    </div>
  </dialog>
  if (!compact) return <>{panel}{picker}{palette}</>
  return <>
    <header className="mobile-nav">
      <button className="mobile-menu-btn" type="button" aria-haspopup="dialog" aria-controls="mobile-navigation"
        aria-label="菜单" onClick={() => {
          drawer.current?.showModal()
          if (menu.current && menu.current.scrollHeight > menu.current.clientHeight) revealCurrentPage()
        }}>
        <svg aria-hidden="true" width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round">
          <path d="M4 6h16M4 12h16M4 18h16" />
        </svg>
      </button>
      {mode ? <MobileHomePicker mode={mode} current={detailLabel} /> : <span className="mobile-location">{label}</span>}
      <button type="button" className="mobile-workspace" onClick={openWorkspace} aria-haspopup="dialog" aria-label={'切换经营账号 · ' + workspace.name}>
        <WorkspaceLabel workspace={workspace} />
      </button>
    </header>
    {/* The drawer's delayed close event must not reset the separate search dialog. */}
    <dialog id="mobile-navigation" ref={drawer} onKeyDown={cycleDialogFocus} aria-label="主导航"
      onClick={(event) => { if (event.target === event.currentTarget) drawer.current?.close() }}>
      {panel}
    </dialog>
    {picker}
    {palette}
  </>
}
