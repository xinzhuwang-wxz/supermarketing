// Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
import LegacyArchive from './LegacyArchive'
import { useState, useEffect, useMemo, useCallback, useRef } from 'react'
import SkuLibrary, { type LibrarySection } from './SkuLibrary'
import MediaTasks from './MediaTasks'
import MediaProduction from './MediaProduction'
import type { MediaTaskKind } from './MediaTasks'
import type { CSSProperties, MouseEvent as ReactMouseEvent } from 'react'
import { ApiError, fetchOutputs, fetchOutputContent, fetchEditableOutput, saveOutputCopy, mediaUrl, deleteOutput } from '../lib/api'
import type { OutputNode, OutputMeta } from '../lib/api'
import { useWorkspaceScope } from '../lib/workspaceScope'
import { renderMarkdown } from '../lib/sanitize'
import { cycleDialogFocus } from '../lib/navigationFocus'
import { librarySection, pushPage, taskDestination } from '../lib/pageNavigation'
import { channels, isChannel } from '../lib/manuscripts'
import { projectLabels, displayName, fileSize, isPdf, libraryResults, updated } from './libraryModel'
import useLibraryImport from './useLibraryImport'
import LibraryDownloads from './LibraryDownloads'
import './library.css'
import { IconSearch, IconOutputs, IconImage, IconVideo, IconMusic, IconFile, IconFolder, IconRefresh, IconChevron, IconTrash, IconDashboard, IconAlgorithmUpdates, IconChat, IconCalendar, IconLayers } from './icons'

const sections = [
  { key: 'files', label: '项目文件', icon: IconFolder },
  { key: 'rights', label: '素材权利', icon: IconLayers },
  { key: 'capture', label: '拍摄单', icon: IconVideo },
  { key: 'booking', label: '资源预约', icon: IconCalendar },
] as const

const FILTERS: { key: string; label: string }[] = [
  { key: 'all', label: '全部' },
  { key: 'image', label: '图片' },
  { key: 'video', label: '视频' },
  { key: 'audio', label: '音频' },
  { key: 'text', label: '文档' },
]

const KIND_LABEL: Record<string, string> = {
  article: '文章', 'xhs-note': '小红书', video: '视频', cards: '卡片',
  poster: '海报', audio: '音频', other: '其他',
}
const STATUS_LABEL: Record<string, string> = { draft: '草稿', ready: '待发', published: '已发' }
const STATUS_COLOR: Record<string, string> = { draft: 'var(--text-tertiary)', ready: 'var(--amber)', published: 'var(--green)' }

const badge: CSSProperties = {
  fontSize: 11, padding: '1px 7px', borderRadius: 999,
  background: 'var(--surface-hover)', color: 'var(--text-secondary)', whiteSpace: 'nowrap',
}
const statusBadge = (s: string): CSSProperties => ({
  ...badge,
  background: `color-mix(in srgb, ${STATUS_COLOR[s] || 'var(--text-tertiary)'} 13%, transparent)`,
  color: STATUS_COLOR[s] || 'var(--text-secondary)',
})

function kindIcon(kind: string | undefined, size = 30) {
  if (kind === 'video') return <IconVideo size={size} />
  if (kind === 'audio') return <IconMusic size={size} />
  if (kind === 'image') return <IconImage size={size} />
  return <IconFile size={size} />
}
const isHtml = (name: string) => /\.html?$/i.test(name)
const isEditable = (name: string) => /\.(md|markdown|txt)$/i.test(name)
const kindLabel = (f: OutputNode) =>
  isPdf(f.name) ? 'PDF' : f.kind === 'text' ? (isHtml(f.name) ? '卡片' : '文档')
    : f.kind === 'image' ? '图片' : f.kind === 'video' ? '视频' : f.kind === 'audio' ? '音频' : '文件'

/** 递归找目录下第一张图/视频作封面缩略图。 */
function firstMedia(node: OutputNode): OutputNode | null {
  if (node.type === 'file') return (node.kind === 'image' || node.kind === 'video') ? node : null
  for (const c of node.children || []) {
    const m = firstMedia(c)
    if (m) return m
  }
  return null
}

/** 展示头声明的封面 → 伪 file 节点（供 Thumb 渲染）。 */
function coverNode(m?: OutputMeta): OutputNode | null {
  if (!m?.cover) return null
  const kind = /\.(mp4|mov|webm|mkv)$/i.test(m.cover) ? 'video' : 'image'
  return { name: 'cover', type: 'file', path: m.cover, kind } as OutputNode
}

/** 按名称路径解析到当前目录的 children（stackNames 稳定，刷新后仍有效）。 */
function resolvePath(roots: OutputNode[], names: string[]) {
  let nodes = roots
  for (const nm of names) {
    const found = nodes.find(n => n.type === 'dir' && n.name === nm)
    if (!found) return null
    nodes = found.children || []
  }
  return nodes
}

function outputHash(path: string) {
  return '#/outputs' + (path ? '/' + path.split('/').map(encodeURIComponent).join('/') : '')
}

function Thumb({ f, directory }: { f: OutputNode | null; directory?: boolean }) {
  const [failed, setFailed] = useState(false)
  if (!failed && f?.kind === 'image') return <img src={mediaUrl(f.path)} alt="" loading="lazy" onError={() => setFailed(true)} />
  if (!failed && f?.kind === 'video') return <video src={mediaUrl(f.path)} preload="metadata" muted playsInline onError={() => setFailed(true)} />
  return <span className="gcard-ph">{directory ? <IconFolder size={34} /> : kindIcon(f?.kind)}</span>
}

type LibraryDraft = { path: string; original: string; draft: string; sha256: string }
// Keep unsaved content in this tab's memory only. Never reuse it on a different binding.
const pendingEdits = new Map<string, LibraryDraft>()
const editKey = (scope:string,path:string) => JSON.stringify([scope,path])

// Only the section goes in new URLs. Focus is private to the browser entry and account binding.
function libraryVisit(scope:string):{ section:LibrarySection;shot?:string }{
  const direct=taskDestination(location.hash)?.shot
  if(direct)return { section:'capture',shot:direct }
  const section=librarySection(location.hash)??'files'
  const saved=history.state?.library
  if((section==='booking'||section==='capture')&&saved?.scope===scope&&saved.section===section&&typeof saved.shot==='string'){
    return { section,shot:taskDestination('#/outputs?shot='+saved.shot)?.shot }
  }
  return { section }
}

interface OutputsPageProps {
  /** 从对话跳转进来的目录（outputs 相对路径，不含 outputs/ 前缀）；消费后由父层清空 */
  jumpPath?: string
  onJumpHandled?: () => void
}

export default function OutputsPage({ jumpPath, onJumpHandled }: OutputsPageProps) {
  const scope=useWorkspaceScope()
  const [section,setSection]=useState<LibrarySection>(()=>libraryVisit(scope).section)
  const [focusShot,setFocusShot]=useState<string|undefined>(()=>libraryVisit(scope).shot)
  const [unbooked,setUnbooked] = useState(0)
  const [roots, setRoots] = useState<OutputNode[]>([])
  const [treeError, setTreeError] = useState('')
  const [focusTask, setFocusTask] = useState<string>()
  const [taskRevision, setTaskRevision] = useState(0)
  const [treeReady, setTreeReady] = useState(false)
  const [legacyJump, setLegacyJump] = useState('')
  const [jumpMissing, setJumpMissing] = useState(false)
  const [stack, setStack] = useState<string[]>([])   // 当前所在的文件夹名称路径
  const [layout, setLayout] = useState<'grid' | 'list' | null>(null)
  const [sort, setSort] = useState('recent')
  const [checked, setChecked] = useState<Set<string>>(new Set())
  const [refreshing, setRefreshing] = useState(true)
  const [showInfo, setShowInfo] = useState(false)
  const [openedInfo,setOpenedInfo]=useState('')
  const [query, setQuery] = useState('')
  const search = query.trim()
  const [filter, setFilter] = useState('all')
  const [selected, setSelected] = useState<(OutputNode & { taskUrl?: string }) | null>(null)
  const [failedMediaUrl, setFailedMediaUrl] = useState('')
  const [content, setContent] = useState('')
  const [previewError, setPreviewError] = useState<'read' | 'encoding' | null>(null)
  const [loading, setLoading] = useState(false)
  const [deleteError, setDeleteError] = useState<{ path: string; message: string } | null>(null)
  const [deleting, setDeleting] = useState(false)
  const reqSeq = useRef(0)
  const treeSeq = useRef(0)
  const deletingRef = useRef(false)
  const [editor, setEditor] = useState<LibraryDraft | null>(null)
  const [editLoading, setEditLoading] = useState(false)
  const [editSaving, setEditSaving] = useState(false)
  const [editError, setEditError] = useState('')
  const editSeq = useRef(0)
  const drawerRef = useRef<HTMLDialogElement>(null)
  const library = useRef<HTMLDivElement>(null)
  const searchInput = useRef<HTMLInputElement>(null)
  const closePreviewRef = useRef<HTMLButtonElement>(null)
  const previewTrigger = useRef<HTMLButtonElement>(null)
  const dirty = !!editor && editor.draft !== editor.original

  useEffect(() => {
    if (!dirty && !editSaving) return
    const beforeUnload = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = '' }
    window.addEventListener('beforeunload', beforeUnload)
    return () => window.removeEventListener('beforeunload', beforeUnload)
  }, [dirty, editSaving])

  useEffect(() => {
    if (!dirty && !editSaving) return
    const guardNavigation = (event: Event) => {
      if (!editSaving && (event as CustomEvent).detail?.hash === window.location.hash) return
      if (editSaving || !window.confirm('有未保存的修改，确定放弃并离开吗？')) {
        event.preventDefault()
      } else {
        ++editSeq.current
        if (editor) pendingEdits.delete(editKey(scope, editor.path))
        setEditor(null); setEditError('')
      }
    }
    window.addEventListener('sm:before-page-change', guardNavigation)
    return () => window.removeEventListener('sm:before-page-change', guardNavigation)
  }, [dirty, editSaving, editor, scope])

  const closeEditor = () => {
    if (editSaving || (dirty && !window.confirm('有未保存的修改，确定放弃吗？'))) return false
    ++editSeq.current
    if (editor) pendingEdits.delete(editKey(scope, editor.path))
    setEditor(null); setEditLoading(false); setEditError('')
    return true
  }
  const restoreLocation = () => {
    if (!selected?.taskUrl) window.history.replaceState(window.history.state, '', outputHash(stack.join('/')))
  }
  function canLeaveProduction() {
    if(drawerRef.current?.querySelector('[data-saving=true]'))return false
    return !drawerRef.current?.querySelector('[data-unsaved=true]') || window.confirm('放弃尚未保存的制作修改并离开？')
  }
  const closeDrawer = () => {
    if(!canLeaveProduction())return false
    if (!closeEditor()) return
    ++reqSeq.current
    restoreLocation()
    drawerRef.current?.close()
    setSelected(null)
    setShowInfo(false)
    if (previewTrigger.current?.isConnected) previewTrigger.current.focus({ preventScroll: true })
    else searchInput.current?.focus({ preventScroll: true })
    previewTrigger.current = null
    return true
  }
  useEffect(() => () => {
    // Late responses from an unmounted account must not navigate the new workspace.
    ++editSeq.current
    ++reqSeq.current
    ++treeSeq.current
  }, [])

  const startEditing = async () => {
    if (!selected || editLoading) return
    const seq = ++editSeq.current
    setEditError(''); setEditLoading(true)
    try {
      const result = await fetchEditableOutput(selected.path)
      if (seq !== editSeq.current) return
      const prior = pendingEdits.get(editKey(scope, result.path))
      if (prior && prior.sha256 !== result.sha256) setEditError('原稿已变化。保留了原先的编辑内容，请先复制文字，再重新打开原稿核对。')
      setEditor(prior ?? { path: result.path, original: result.content, draft: result.content, sha256: result.sha256 })
    } catch (err) {
      if (seq === editSeq.current) setEditError(err instanceof Error ? err.message : '无法打开编辑')
    } finally { if (seq === editSeq.current) setEditLoading(false) }
  }
  const open = useCallback(async (f: OutputNode & { taskUrl?: string }) => {
    // Keep the open file reloadable without adding a history entry per arrow key.
    if (!f.taskUrl) window.history.replaceState(window.history.state, '', outputHash(f.path))
    setOpenedInfo('')
    if (!drawerRef.current?.open) setShowInfo(window.matchMedia('(min-width: 960px)').matches)
    setFailedMediaUrl('')
    setEditError('')
    const seq = ++reqSeq.current
    setDeleteError(null)
    setFocusTask(undefined)
    setSelected(f); setContent('')
    setPreviewError(null)
    setLoading(false)
    if (f.kind === 'text' && !isHtml(f.name) && !isPdf(f.name)) {
      setLoading(true)
      try {
        const res = await fetchOutputContent(f.path)
        if (seq === reqSeq.current) {
          if (res.isBinary) setPreviewError('encoding')
          else setContent(res.content)
        }
      } catch {
        if (seq === reqSeq.current) setPreviewError('read')
      } finally { if (seq === reqSeq.current) setLoading(false) }
    }
  }, [])

  const importedFolder = useRef('')
  const pendingJump = useRef<{ path: string; hash: string } | null>(null)
  // A deep link is resolved only against a fresh, authorized tree. A late reply
  // cannot reopen a file after navigation or apply to a different account.
  const reveal = useCallback((next: OutputNode[], path:string) => {
    const visit=libraryVisit(scope)
    setSection(visit.section)
    setFocusShot(visit.shot)
    const parts = path.split('/').filter(Boolean)
    const parent: string[] = []
    let nodes = next
    let node: OutputNode | undefined
    for (const part of parts) {
      node = nodes.find(candidate => candidate.name === part)
      if (!node || node.type !== 'dir') break
      parent.push(part)
      nodes = node.children || []
    }
    if (node?.path !== parts.join('/')) node = undefined
    setQuery('')
    setChecked(new Set())
    setEditor(null)
    ++editSeq.current
    setEditLoading(false)
    previewTrigger.current = null
    library.current?.scrollTo(0, 0)
    setStack(parent)
    setFilter('all')
    setJumpMissing(!node && parts.length > 0)
    setLegacyJump(node ? '' : parts.join('/'))
    if (node?.type === 'file') void open(node)
    else {
      ++reqSeq.current
      setSelected(null)
      setShowInfo(false)
    }
    onJumpHandled?.()
  }, [open, onJumpHandled, scope])

  const readTree = useCallback(() => {
    const seq = ++treeSeq.current
    fetchOutputs(true).then((next) => {
      if (seq === treeSeq.current) {
        setRoots(next)
        const jump = pendingJump.current
        pendingJump.current = null
        const folder = importedFolder.current
        importedFolder.current = ''
        if (jump && jump.hash === window.location.hash) reveal(next, jump.path)
        else if (folder && next.some(item => item.path === folder) && pushPage('outputs', outputHash(folder))) {
          setStack([folder])
          setQuery('')
          setFilter('all')
          setChecked(new Set())
          setJumpMissing(false)
          library.current?.scrollTo(0, 0)
        }
        setTreeError('')
        setTreeReady(true)
      }
    }).catch((error: unknown) => {
      if (seq === treeSeq.current) {
        const restricted = error instanceof ApiError && [401, 403, 503].includes(error.status)
        if (restricted) {
          setRoots([])
          setChecked(new Set())
        }
        setTreeError(restricted ? error.message : '加载产物列表失败')
      }
    }).finally(() => {
      if (seq === treeSeq.current) setRefreshing(false)
    })
  }, [reveal])
  const load = useCallback(() => {
    setRefreshing(true)
    readTree()
  }, [readTree])
  function cancelPendingJump() {
    if (!pendingJump.current) return
    pendingJump.current = null
    onJumpHandled?.()
  }
  useEffect(() => {
    if (!jumpPath && treeReady) return
    pendingJump.current = jumpPath ? { path: jumpPath, hash: window.location.hash } : null
    readTree()
  }, [jumpPath, readTree, treeReady])

  const saveCopy = async () => {
    if (!editor || editSaving) return
    const seq = ++editSeq.current
    setEditSaving(true); setEditError('')
    try {
      const result = await saveOutputCopy(editor.path, editor.sha256, editor.draft, scope)
      const key = editKey(scope, editor.path)
      if (pendingEdits.get(key) === editor) pendingEdits.delete(key)
      if (seq !== editSeq.current) return
      setEditor(null)
      const parts = result.path.split('/')
      const name = parts.pop() || result.path
      setStack(parts); setFilter('all'); setQuery(''); setChecked(new Set())
      load()
      void open({ type: 'file', path: result.path, name, kind: 'text' } as OutputNode)
    } catch (err) {
      if (seq === editSeq.current) setEditError(err instanceof Error ? err.message : '保存失败')
    } finally { if (seq === editSeq.current) setEditSaving(false) }
  }

  const currentFolder = useMemo(() => resolvePath(roots, stack), [roots, stack])
  const { dirs, files, recursive } = useMemo(() =>
    libraryResults(currentFolder ?? [], search, filter, sort), [currentFolder, search, filter, sort])
  const accessBlocked = !!treeError && !roots.length
  const view = layout ?? (search || window.matchMedia('(max-width: 480px)').matches ? 'list' : 'grid')
  const projects = useMemo(() => libraryResults(roots, '', 'all', 'name').dirs, [roots])
  const latest = useMemo(() => {
    if (stack.length || recursive || files.length) return []
    const items: OutputNode[] = []
    function visit(node: OutputNode) {
      if (node.type === 'file') items.push(node)
      else node.children?.forEach(visit)
    }
    roots.forEach(visit)
    items.sort((a,b) => sort === 'name' ? a.name.localeCompare(b.name, 'zh-CN', { numeric:true }) : (b.mtime ?? 0) - (a.mtime ?? 0))
    return items.slice(0, 8)
  }, [stack.length, recursive, files.length, roots, sort])
  const visibleFiles = latest.length ? latest : files
  const downloads = visibleFiles.filter(file => checked.has(file.path))
  function navigate(next: LibrarySection, shot?: string) {
    if (section === next && !shot && !focusShot) return
    const hash=next==='files'?outputHash(stack.join('/')):'#/outputs?section='+next
    if(!pushPage('outputs',hash))return
    window.history.replaceState({ ...window.history.state,library:shot?{ scope,section:next,shot }:undefined },'')
    cancelPendingJump()
    setSection(next)
    setFocusShot(shot)
    library.current?.scrollTo(0,0)
  }
  const clearSearch = () => {
    setQuery('')
    setFilter('all')
    setChecked(new Set())
    searchInput.current?.focus()
  }

  const atTop = stack.length === 0
  const atProjectRoot = stack.length === 1
  // 当前项目的展示头（进入项目后才有），用于「成品/素材」分区
  const projectMeta = useMemo(
    () => (stack.length >= 1 ? roots.find(r => r.name === stack[0])?.meta : undefined),
    [roots, stack])
  const deliverableSet = useMemo(
    () => new Set(atProjectRoot ? (projectMeta?.deliverablePaths || []) : []),
    [projectMeta, atProjectRoot])
  const hasSplit = !recursive && atProjectRoot && deliverableSet.size > 0
  const deliverableFiles = useMemo(
    () => (hasSplit ? files.filter(f => deliverableSet.has(f.path)) : []),
    [files, deliverableSet, hasSplit])
  const restFiles = useMemo(
    () => (hasSplit ? files.filter(f => !deliverableSet.has(f.path)) : files),
    [files, deliverableSet, hasSplit])

  const ordered = hasSplit ? [...deliverableFiles, ...restFiles] : visibleFiles
  const position = selected && !selected.taskUrl ? ordered.findIndex(file => file.path === selected.path) : -1
  const browsePreview = !editor && !deleting && !editLoading && position !== -1 && ordered.length > 1
  const changeFolder = (path: string[]) => {
    importedFolder.current = ''
    if (!pushPage('outputs', outputHash(path.join('/')))) return
    cancelPendingJump()
    library.current?.scrollTo(0, 0)
    setChecked(new Set())
    setQuery('')
    setJumpMissing(false)
    setStack(path)
    setFilter('all')
  }
  const goTo = (depth: number) => changeFolder(stack.slice(0, depth))

  async function remove(node: OutputNode, e: React.MouseEvent) {
    e.stopPropagation()
    if (deletingRef.current) return
    const isDir = node.type === 'dir'
    if (!node.deleteRevision) {
      setDeleteError({ path: node.path, message: '无法核对当前版本，请刷新后重新打开。若仍不可用，请检查文件权限或目录中的链接。' })
      return
    }
    const hidden = node.hiddenEntries ? `，另有 ${node.hiddenEntries} 个隐藏项` : ''
    const label = isDir ? `文件夹「${node.path}」及全部内容（${node.fileCount ?? 0} 个文件${hidden}）` : `文件「${node.path}」`
    if (!window.confirm(`确定删除${label}？\n此操作不可恢复。`)) return
    deletingRef.current = true
    setDeleting(true)
    setDeleteError(null)
    try {
      await deleteOutput(node.path, node.deleteRevision)
      if (!isDir && window.location.hash === outputHash(node.path)) {
        window.history.replaceState(window.history.state, '', outputHash(node.path.split('/').slice(0, -1).join('/')))
      }
      setSelected(cur => (cur?.path === node.path ? null : cur))
      setChecked(prev => new Set([...prev].filter(path => path !== node.path && !path.startsWith(node.path + '/'))))
      setShowInfo(false)
      searchInput.current?.focus({ preventScroll: true })
      load()
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) load()
      setDeleteError({ path: node.path, message: err instanceof Error ? err.message : '删除失败' })
    } finally {
      deletingRef.current = false
      setDeleting(false)
    }
  }

  function openTaskFile(path: string, kind: MediaTaskKind, trigger: HTMLButtonElement, taskUrl: string) {
    cancelPendingJump()
    const parts = path.split('/')
    const name = parts.pop() || path
    const existing = resolvePath(roots, parts)?.find(node => node.type === 'file' && node.path === path)
    previewTrigger.current = trigger
    const previewKind = { video: 'video', 'detail-image': 'image', music: 'audio', image: 'image' } as const
    void open({ ...existing, type: 'file', name, path, kind: previewKind[kind], taskUrl })
  }
  useEffect(() => {
    if (!selected || !drawerRef.current || drawerRef.current.open) return
    drawerRef.current.showModal()
    closePreviewRef.current?.focus()
  }, [selected])

  const taskFileFailed = Boolean(selected?.taskUrl && selected.taskUrl === failedMediaUrl)
  const selectedUrl = selected?.taskUrl ?? (selected ? mediaUrl(selected.path) : '')
  const downloadTaskFile = async (event: ReactMouseEvent<HTMLAnchorElement>) => {
    if (!selected?.taskUrl) return
    event.preventDefault()
    const { taskUrl, name } = selected
    const seq = reqSeq.current
    try {
      const response = await fetch(taskUrl, { headers: { Range: 'bytes=0-0' } })
      await response.body?.cancel()
      if (!response.ok) throw new Error('无法读取原任务文件')
      if (seq !== reqSeq.current) return
      const link = document.createElement('a')
      link.href = taskUrl
      link.download = name
      link.click()
    } catch {
      if (seq === reqSeq.current) setFailedMediaUrl(taskUrl)
    }
  }
  const preview = () => {
    if (!selected) return null
    if (taskFileFailed) return <p role="alert" className="notice-error">无法核对原任务文件，请刷新媒体任务后重试。</p>
    const url = selectedUrl
    if (failedMediaUrl === url) return <div role="alert">
      <p>无法加载媒体预览，请检查原文件是否可用</p>
      <button type="button" className="sm-btn" onClick={() => setFailedMediaUrl('')}>重试预览</button>
    </div>
    const handleTaskError = () => setFailedMediaUrl(url)
    if (selected.kind === 'image') return (
      <a href={url} target="_blank" rel="noreferrer" aria-label={`查看原尺寸图片：${selected.name}`}>
        <img src={url} alt={selected.name} onError={handleTaskError} style={{ maxWidth: '100%', borderRadius: 'var(--radius)', cursor: 'zoom-in' }} />
      </a>
    )
    if (selected.kind === 'video') return <video src={url} controls onError={handleTaskError} style={{ maxWidth: '100%', borderRadius: 'var(--radius)' }} />
    if (selected.kind === 'audio') return <audio src={url} controls onError={handleTaskError} style={{ width: '100%' }} />
    if (isPdf(selected.name)) return (
      <a className="sm-btn" href={url} target="_blank" rel="noreferrer">在新标签预览 PDF ↗</a>
    )
    if (selected.kind === 'text' && isHtml(selected.name)) return (
      <>
        {/* allow-scripts：让预览页自带的「复制到公众号」按钮(execCommand('copy'))能运行；
            allow="clipboard-write"：授予剪贴板写权限。不给 allow-same-origin —— iframe 保持
            opaque origin，脚本跑得起来但访问不到本站，安全。(修复：内嵌预览里复制按钮点了没反应) */}
        <iframe src={`${url}?v=${selected.mtime ?? 0}`} title={selected.name} sandbox="allow-scripts" allow="clipboard-write"
          style={{ width: '100%', height: '68vh', border: '1px solid var(--border)', borderRadius: 'var(--radius)', background: '#fff' }} />
        <div style={{ marginTop: 8 }}><a href={url} target="_blank" rel="noreferrer" style={{ color: 'var(--accent-start)', fontSize: 13 }}>在新标签打开 ↗</a></div>
      </>
    )
    if (selected.kind === 'text') {
      if (loading) return <div className="loading"><div className="spinner" />加载中…</div>
      if (previewError === 'encoding') return <p role="status">无法以文本预览，请下载原文件查看</p>
      if (previewError === 'read') return <div className="notice-error" role="alert">无法加载文件预览
        <button type="button" className="sm-btn" onClick={() => void open(selected)}>重试预览</button></div>
      if (!content) return <p role="status">这个文档没有内容</p>
      if (/\.(txt|srt|vtt|csv)$/i.test(selected.name)) {
        return <pre className="outputs-viewer-content" style={{ whiteSpace: 'pre-wrap' }}>{content}</pre>
      }
      return <div className="outputs-viewer-content" dangerouslySetInnerHTML={{ __html: renderMarkdown(content) }} />
    }
    return <div style={{ color: 'var(--text-secondary)', fontSize: 14 }}>可下载原文件查看。</div>
  }

  const projectNames=useMemo(()=>projectLabels(projects),[projects])
  const folderName=(name:string)=>projectNames.get(name)??name
  const locationLabel=(path:string)=>path.split('/').slice(0,-1).map((part,i)=>i?part:folderName(part)).join(' / ')

  const renderItem = (node: OutputNode) => {
    const dir = node.type === 'dir'
    const meta = node.meta
    const cover = dir ? coverNode(meta) || firstMedia(node) : node
    const label = dir ? (meta?.kind && (KIND_LABEL[meta.kind] || '项目')) || '文件夹' : kindLabel(node)
    const name = dir && !node.path.includes('/') ? folderName(node.name) : displayName(node)
    const checkedFile = !dir && checked.has(node.path)
    return (
      <article key={node.path} className="gcard" data-directory={dir} data-checked={checkedFile}>
        <div className="gcard-thumb" data-kind={dir ? 'folder' : node.kind}>
          <Thumb key={cover?.path} f={cover} directory={dir} />

        </div>
        <div className="gcard-meta">
          <button type="button" className="gcard-name" title={name}
            aria-label={dir ? '打开 ' + (meta?.title ? meta.title + ' · ' : '') + node.path : '预览 ' + node.path}
            onClick={(event) => {
              if (dir) { changeFolder(node.path.split('/')); return }
              previewTrigger.current = event.currentTarget
              void open(node)
            }}>
            {dir && <IconFolder size={15} />}<span>{name}</span>
          </button>
          <div className="gcard-sub">
            {!dir && <span>{label}</span>}
            {meta?.platform && <span>{isChannel(meta.platform)?channels[meta.platform].label:meta.platform}</span>}
            {meta?.status && <span style={statusBadge(meta.status)}>{STATUS_LABEL[meta.status] || '待核对'}</span>}
            <span>{dir ? (node.fileCount ?? 0) + ' 个文件' : fileSize(node.size)}</span>
            {node.tags?.length ? <span>#{node.tags.join(' #')}</span> : null}
          </div>
          {(recursive || latest.length > 0) && !dir && node.path.includes('/') &&
            <div className="gallery-path" title={node.path}>{locationLabel(node.path)}</div>}
        </div>
        <span className="library-date">{updated(node.mtime)}</span>
        {dir ? <button className="library-remove" type="button" title="删除文件夹" aria-label={'删除 ' + node.path}
          disabled={deleting || !!treeError} onClick={e => remove(node, e)}><IconTrash size={16} /></button>
          : <label className="library-check" title="选择文件">
            <input type="checkbox" disabled={!!treeError} checked={checkedFile} aria-label={'选择 ' + node.path} onChange={() => {
              setChecked((previous) => {
                const next = new Set(previous)
                if (next.has(node.path)) next.delete(node.path)
                else next.add(node.path)
                return next
              })
            }} />
          </label>}
      </article>
    )
  }

  const empty = dirs.length === 0 && files.length === 0
  const importControl = useLibraryImport((folder) => { importedFolder.current = folder; load() })
  const importInEmptyState = treeReady && !!currentFolder && !treeError && atTop && !recursive && empty
  const move = (direction: number) => {
    if (browsePreview && canLeaveProduction()) void open(ordered[(position + direction + ordered.length) % ordered.length])
  }
  return (
    <div className="gallery-page library" ref={library} data-view={view}>
      <div className="library-main">
        <header className="gallery-head">
          <h1 className="page-title">内容库</h1>
          <div className="library-tools" hidden={section !== 'files'}>
            <MediaTasks focusTask={focusTask} revision={taskRevision} onOutputsChanged={load} onPreview={openTaskFile} />
            <LegacyArchive oldPath={legacyJump} />
          </div>
          <button type="button" className="sm-btn sm-btn--ghost" hidden={section==='capture'||section==='booking'} disabled={refreshing}
            onClick={() => { load(); setTaskRevision(current => current + 1) }}>
            <IconRefresh size={16} />{refreshing ? '刷新中…' : '刷新'}
          </button>
        </header>
        <nav className="library-sections" aria-label="内容库分区">
          {sections.map(({ key,label,icon:Icon }) => <button type="button" key={key}
            className="library-tab" aria-pressed={section===key} onClick={()=>navigate(key)}>
            <Icon size={17}/>{label}
            {key==='booking' && unbooked>0 && <span aria-label={unbooked+' 个镜头待预约'}>{unbooked}</span>}
          </button>)}
        </nav>
        <SkuLibrary revision={taskRevision} section={section} focusShot={focusShot} navigate={navigate} onUnbooked={setUnbooked}/>
        <div hidden={section !== 'files'} className="library-files">
          {!atTop && <nav className="gallery-breadcrumb" aria-label="内容库路径">
            <button type="button" className="sm-btn" aria-label="返回上级" title="返回上级" onClick={() => goTo(stack.length - 1)}>
              <IconChevron size={16} />
            </button>
            <button type="button" className="crumb" onClick={() => goTo(0)}>内容库</button>
            {stack.map((name, i) => {
              const title = i === 0 ? folderName(name) : name
              return <span key={stack.slice(0, i + 1).join('/')}>
                <span className="crumb-sep">/</span>
                {i === stack.length - 1 ? <span aria-current="page">{title}</span>
                  : <button type="button" className="crumb" onClick={() => goTo(i + 1)}>{title}</button>}
              </span>
            })}
          </nav>}
          {atProjectRoot && !!projectMeta?.tags?.length && <p className="library-tags">#{projectMeta.tags.join(' #')}</p>}
          {!importInEmptyState && importControl}
          <div className="library-toolbar">
            <label className="library-search">
              <IconSearch size={18} />
              <input ref={searchInput} type="search" className="sm-field gallery-query" aria-label="搜索项目与文件"
                placeholder={atTop ? '搜索项目、文件或标签' : '搜索当前目录及子目录'}
                value={query} onChange={(event) => {
                  setQuery(event.target.value)
                  setChecked(new Set())
                  if (!event.target.value.trim() && atTop) setFilter('all')
                }} />
            </label>
            <div className="library-kinds" role="group" aria-label="文件类型">
              {FILTERS.map(f => <button type="button" className="sm-btn" key={f.key} aria-pressed={filter === f.key}
                onClick={() => { setFilter(f.key); setChecked(new Set()) }}>{f.label}</button>)}
            </div>
          </div>
          {treeError && <div className="notice-error" role="alert">{treeError}
            <button type="button" className="sm-btn" disabled={refreshing} onClick={load}>重试</button>
          </div>}
          {jumpMissing && !treeError && <div className="notice-error" role="alert">
            当前工作区无法查看此文件。请切回原账号核对归属，或在「旧数据接续」中查找已导入的原件。
            <button type="button" className="sm-btn" onClick={() => setJumpMissing(false)}>关闭提示</button>
          </div>}
          {deleteError && selected?.path !== deleteError.path && <p className="notice-error" role="alert">{deleteError.message}</p>}
          {!treeReady && !treeError && <div className="loading" role="status"><div className="spinner" />正在读取文件…</div>}
          {treeReady && !treeError && !currentFolder && <div role="alert" className="notice-error">
            这个目录已被移动或删除
            <button type="button" className="sm-btn" onClick={() => goTo(0)}>返回内容库</button>
          </div>}
          {treeReady && currentFolder && (!treeError || !empty) && <>
            <div className="library-browser">
              {projects.length > 0 && <aside className="library-rail" aria-label="项目目录">
                <h2>项目目录</h2>
                <button type="button" aria-current={atTop?'location':undefined} onClick={()=>goTo(0)}>
                  <IconOutputs size={17}/><span>全部项目</span><small>{projects.length}</small>
                </button>
                {projects.map(project=><button key={project.path} type="button" title={folderName(project.name)}
                  aria-current={stack[0]===project.name?'location':undefined} onClick={()=>changeFolder([project.name])}>
                  <IconFolder size={16}/><span>{folderName(project.name)}</span>
                </button>)}
              </aside>}
              <section className="library-results" aria-label="项目与文件">
                <div className="library-controls sm-actions" hidden={empty && !recursive}>
                  <span role="status">{recursive
                    ? [dirs.length && dirs.length + ' 个文件夹', files.length + ' 个文件'].filter(Boolean).join(' · ')
                    : atTop ? [dirs.length && dirs.length + ' 个项目',files.length && files.length + ' 个文件'].filter(Boolean).join(' · ') || '全部项目' : dirs.length + ' 个文件夹 · ' + files.length + ' 个文件'}</span>
                  {recursive && <button type="button" className="sm-btn sm-btn--ghost" onClick={clearSearch}>{search ? '清除搜索' : '清除筛选'}</button>}
                  {visibleFiles.length>0 && !treeError && <button className="sm-btn sm-btn--ghost" type="button" onClick={()=>
                    setChecked(downloads.length===visibleFiles.length ? new Set() : new Set(visibleFiles.map(item=>item.path)))}>
                    {downloads.length===visibleFiles.length ? '取消全选' : latest.length ? '选择展示的 '+latest.length+' 个文件' : '全选文件'}
                  </button>}
                  {!empty && <>
                    <select className="sm-field" aria-label="排序方式" value={sort} onChange={e => setSort(e.target.value)}>
                      <option value="recent">最近修改</option><option value="name">按名称</option>
                    </select>
                    <div className="library-view" role="group" aria-label="显示方式">
                      <button type="button" className="sm-btn" aria-pressed={view === 'grid'} onClick={() => setLayout('grid')}><IconDashboard size={15}/>网格</button>
                      <button type="button" className="sm-btn" aria-pressed={view === 'list'} onClick={() => setLayout('list')}><IconAlgorithmUpdates size={15}/>列表</button>
                    </div>
                  </>}
                </div>
                {downloads.length > 0 && !treeError &&
            <LibraryDownloads projects={projectNames} files={downloads} reset={() => setChecked(new Set())} />}
                {empty ? <div className="library-empty">
                  <div className="library-empty-mark">{recursive ? <IconSearch size={32}/> : <IconOutputs size={36}/>}</div>
                  <h2 className="sm-section-title">{recursive ? '没有匹配的项目或文件' : atTop ? '还没有保存到内容库的文件' : '这个文件夹是空的'}</h2>
                  {recursive && <button className="sm-btn" type="button" onClick={clearSearch}>查看全部</button>}
                  <p>{recursive ? '试试其他关键词或文件类型' : atTop ? '导入的文件会按批次存放，也可以从对话保存文件。' : '返回上级目录可查看其他素材'}</p>
                  {importInEmptyState && importControl}
                  {!recursive && (atTop ? <div className="sm-actions">
                    <a className="sm-btn sm-btn--ghost" href="#/chat"><IconChat size={16}/>前往对话</a>
                    <button className="sm-btn" type="button" onClick={()=>navigate('rights')}>登记素材</button>
                  </div> : <button type="button" className="sm-btn" onClick={()=>goTo(stack.length-1)}>返回上级目录</button>)}
                </div> : <>
                  {deliverableFiles.length > 0 && <>
                    <h2 className="sm-section-title">成品 · {deliverableFiles.length}</h2>
                    <div className="gallery-grid">{deliverableFiles.map(renderItem)}</div>
                  </>}
                  {(dirs.length > 0 || restFiles.length > 0) && <>
                    {hasSplit && <h2 className="sm-section-title">素材与过程文件</h2>}
                    {dirs.length>0 && <div className="gallery-grid library-folders">{dirs.map(renderItem)}</div>}
                    {dirs.length>0 && restFiles.length>0 && <h2 className="sm-section-title">文件</h2>}
                    {restFiles.length>0 && <div className="gallery-grid">{restFiles.map(renderItem)}</div>}
                    {latest.length>0 && <>
                      <h2 className="sm-section-title">{sort==='recent'?'最近文件':'文件预览'}</h2>
                      <div className="gallery-grid">{latest.map(renderItem)}</div>
                    </>}
                  </>}
                </>}
              </section>
            </div>
          </>}
        </div>
      </div>
      {selected && <dialog ref={drawerRef} className="library-preview" aria-labelledby="library-filename"
        onClick={(event) => { if (event.target === event.currentTarget) closeDrawer() }}
        onCancel={(event) => { event.preventDefault(); closeDrawer() }}
        onKeyDown={(event) => {
          cycleDialogFocus(event)
          if (!browsePreview || event.altKey || event.ctrlKey || event.metaKey || !(event.target instanceof HTMLButtonElement)) return
          if (event.key === 'ArrowRight') move(1)
          if (event.key === 'ArrowLeft') move(-1)
        }}>
        <div className="drawer">
          <header className="sm-inspector-head">
            <h2 className="sm-section-title" id="library-filename" aria-live="polite">{selected.name}</h2>
            {browsePreview && <div className="library-paging">
              <button type="button" className="sm-btn sm-btn--ghost" aria-label="上一个文件" onClick={() => move(-1)}><IconChevron size={16} /></button>
              <span>{position + 1} / {ordered.length}</span>
              <button type="button" className="sm-btn sm-btn--ghost" aria-label="下一个文件" onClick={() => move(1)}><IconChevron size={16} /></button>
            </div>}
            <button ref={closePreviewRef} type="button" className="icon-btn" aria-label="关闭预览" disabled={editSaving} onClick={closeDrawer}>×</button>
          </header>
          <div className="library-workspace" data-details={showInfo}>
            <div key={selected.path} className="library-stage" data-kind={editor ? 'editor' : selected.kind}>
              {accessBlocked ? <div role="alert">{treeError}
                <button type="button" className="sm-btn" disabled={refreshing} onClick={load}>重试</button>
              </div> : editor ? <label>编辑内容
                <textarea className="sm-field" aria-label="编辑内容" value={editor.draft} disabled={editSaving}
                  onChange={(e) => {
                    const next = { ...editor, draft: e.target.value }
                    const key = editKey(scope, editor.path)
                    if (next.draft === editor.original) pendingEdits.delete(key)
                    else pendingEdits.set(key, next)
                    setEditor(next)
                  }} />
              </label> : preview()}
            </div>
            {!accessBlocked && (showInfo || openedInfo===selected.path) &&
              <aside key={selected.path} className="sm-inspector" id="library-info" hidden={!showInfo}>
                <div className="sm-inspector-body">

                  {!editor && !taskFileFailed && <MediaProduction key={selected.path} file={selected}
                    player={() => drawerRef.current?.querySelector<HTMLMediaElement>('.library-stage :is(audio, video)') ?? null}
                    onProject={() => { if(closeDrawer())changeFolder(selected.path.split('/').slice(0,-1)) }}
                    onTask={(id) => { if(closeDrawer())setFocusTask(id) }}
                    onFile={async (path) => {
                      const seq = reqSeq.current
                      const tree = await fetchOutputs(true)
                      if (seq !== reqSeq.current) return
                      const parent = path.split('/').slice(0,-1)
                      const target = resolvePath(tree, parent)?.find(node => node.path === path && node.type === 'file')
                      if (!target) throw new Error('此版本已不可用，请核对文件与当前账号。')
                      setRoots(tree); setStack(parent); setQuery(''); setFilter('all'); setChecked(new Set())
                      await open(target)
                    }} />}
                  <h3 className="sm-section-title">文件详情</h3>
                  <dl>
                    {selected.path.includes('/') && <><dt>项目</dt><dd>{locationLabel(selected.path)}</dd></>}
                    <dt>类型</dt><dd>{kindLabel(selected)}</dd>
                    {selected.size !== undefined && <><dt>大小</dt><dd>{fileSize(selected.size)}</dd></>}
                    {selected.mtime && <><dt>修改时间</dt><dd>{updated(selected.mtime)}</dd></>}
                    {!!selected.tags?.length && <><dt>标签</dt><dd>#{selected.tags.join(' #')}</dd></>}
                  </dl>
                  <details className="library-original"><summary>查看原始路径</summary><p>{selected.path}</p></details>
                  {!editor && !selected.taskUrl && <button type="button" className="sm-btn library-danger"
                    disabled={deleting || editLoading || !!treeError} onClick={e => remove(selected, e)}><IconTrash
                      size={15} />删除此文件</button>}
                </div>
              </aside>}
          </div>
          {editError && <p className="notice-error" role="alert">{editError}</p>}
          {deleteError?.path === selected.path && <p className="notice-error" role="alert">{deleteError.message}</p>}
          <footer className="sm-action-bar">
            {accessBlocked ? <button type="button" className="sm-btn" onClick={closeDrawer}>返回内容库</button> : editor ? <>
              <button type="button" className="sm-btn" disabled={editSaving} onClick={closeEditor}>取消编辑</button>
              <button type="button" className="sm-btn sm-btn--primary" disabled={editSaving || !dirty}
                onClick={() => void saveCopy()}>{editSaving ? '保存中…' : '另存新稿'}</button>
            </> : <>
              <button type="button" className="sm-btn" aria-expanded={showInfo} aria-controls="library-info"
                onClick={() => {
                  setOpenedInfo(selected.path)
                  setShowInfo(current => !current)
                  if(showInfo) drawerRef.current?.querySelectorAll<HTMLMediaElement>('#library-info audio,#library-info video')
                    .forEach(player=>player.pause())
                }}>{showInfo ? '收起详情' : selected.taskUrl?'详情':'制作与详情'}</button>
              {isEditable(selected.name) && !selected.taskUrl && <button type="button" className="sm-btn"
                disabled={editLoading || loading || deleting} onClick={() => { setShowInfo(false); void startEditing() }}>{editLoading ? '加载中…' : pendingEdits.has(editKey(scope, selected.path)) ? '继续未保存的编辑' : '编辑并另存'}</button>}
              {selected.kind === 'image' && !taskFileFailed && <a className="sm-btn" href={selectedUrl} target="_blank" rel="noreferrer">查看原图 ↗</a>}
              {!taskFileFailed && <a className="sm-btn sm-btn--primary" href={selectedUrl} download={selected.name} onClick={downloadTaskFile}>
                {isPdf(selected.name) ? '下载 PDF' : '下载原文件'}
              </a>}
            </>}
          </footer>
        </div>
      </dialog>}
    </div>
  )
}
