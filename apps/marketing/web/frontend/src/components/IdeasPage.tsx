// Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
import IdeaDraft, { IdeaDialog, IdeaLinks } from './IdeaDraft'
import { editorial, type Receipt } from '../lib/editorial'
import PlanningLinkFields from './PlanningLinkFields'
import { accountCaption, type PlanningAccount } from './planningAccount'
import { useWorkspaceAccount } from './useWorkspaceAccount'
import { useState, useEffect, useCallback, useMemo, useRef } from 'react'
import { ApiError, onAccountBindingChange, fetchIdeas, createIdea, updateIdea, deleteIdea } from '../lib/api'
import type { Idea, IdeaInput } from '../lib/api'
import { IconEdit, IconChat, IconChevron, IconCalendar } from './icons'

import { CampaignReturn } from './campaignReturn'
import { taskDestination } from '../lib/pageNavigation'
import MarketingSignals, { type SignalDraft } from './MarketingSignals'
import IdeaDetails from './IdeaDetails'
import IdeaConflict from './IdeaConflict'
import { compatible, ideaEditKey, ideaInput, readIdeaEdit, rememberIdeaEdit, type PendingEdit } from './ideaEdits'
import { useWorkspaceScope } from '../lib/workspaceScope'
import { discoveryFilter, takeSavedIdea } from './discovery'
import './Discovery.css'
import './IdeasPage.css'
import { ideaPreview, ideaSource } from './ideaPreview'

interface IdeasPageProps {
  onUseTopic: (title: string, note?: string, ideaId?: string) => void
}

type IdeaStatus = 'pending' | 'doing' | 'done'
const COLUMNS: { key: IdeaStatus; label: string; color: string }[] = [
  { key: 'pending', label: '待做', color: 'var(--text-tertiary)' },
  { key: 'doing', label: '进行中', color: 'var(--layer-attribute)' },
  { key: 'done', label: '已完成', color: 'var(--layer-publish)' },
]
const NEXT: Record<IdeaStatus, IdeaStatus> = { pending: 'doing', doing: 'done', done: 'pending' }
const EMPTY: IdeaInput = { title: '', note: '', source: '', status: 'pending' }
const statusOf = (status: string): IdeaStatus => status === 'doing' || status === 'done' ? status : 'pending'

const saving = new Map<string, Promise<Idea>>()

export default function IdeasPage(props: IdeasPageProps) {
  const workspace = useWorkspaceAccount()
  const workspaceId = useWorkspaceScope()
  const [navigation] = useState(() => new CampaignReturn())
  useEffect(() => {
    const visit = () => navigation.visit(taskDestination(window.location.hash))
    const off = onAccountBindingChange(() => navigation.clear())
    window.addEventListener('hashchange', visit)
    return () => { off(); window.removeEventListener('hashchange', visit) }
  }, [navigation])
  const [briefs] = useState(() => new Map<string, SignalDraft>())
  if (workspace.accountId === undefined) return <div className="page-scroll" role="status">{workspace.name}</div>
  const owner = { workspace: workspaceId, accountId: workspace.accountId, generation: workspace.generation }
  const scope = ideaEditKey(owner)
  const account = workspace.accountId ? {
    accountId: workspace.accountId, platform: workspace.platform!, displayName: workspace.displayName!,
    bindingGeneration: workspace.generation,
    duplicate: workspace.duplicate, prefix: workspace.prefix,
    hint: 'hint' in workspace && typeof workspace.hint === 'string' ? workspace.hint : undefined,
  } : undefined
  return <IdeaWorkspace navigation={navigation} pendingBrief={briefs.get(scope)}
    rememberBrief={entry => entry ? briefs.set(scope, entry) : briefs.delete(scope)} key={scope} {...props} account={account}
    saved={readIdeaEdit(owner)}
    inProgress={saving.get(scope)} track={(operation) => {
      saving.set(scope, operation)
      operation.then(() => rememberIdeaEdit(scope), () => {}).finally(() => saving.delete(scope))
    }}
    remember={edit => rememberIdeaEdit(scope, edit)} />
}

function IdeaWorkspace({
  navigation, onUseTopic, account, saved, remember, pendingBrief, rememberBrief, inProgress, track,
}: IdeasPageProps & {
  navigation: CampaignReturn
  inProgress?: Promise<Idea>
  track: (operation: Promise<Idea>) => void
  pendingBrief?: SignalDraft
  rememberBrief: (entry?: SignalDraft) => void
  account?: PlanningAccount
  saved?: PendingEdit
  remember: (draft?: PendingEdit) => boolean
}) {
  const [resuming] = useState(inProgress)
  const [recent, setRecent] = useState<Idea>()
  const confirmation = useRef<HTMLDivElement>(null)
  const [ideas, setIdeas] = useState<Idea[]>([])
  const [form, setForm] = useState<IdeaInput | null>(saved?.form || null)
  const [editId, setEditId] = useState<string | null>(saved?.id || null)
  const [draftIdea, setDraftIdea] = useState<Idea>()
  const [latest, setLatest] = useState<IdeaInput>()
  const [parked, setParked] = useState(false)
  const [needsCheck, setNeedsCheck] = useState(false)
  const [memoryOnly, setMemoryOnly] = useState(false)
  const [receipts, setReceipts] = useState<Receipt[]>([])
  const [receiptError, setReceiptError] = useState('')
  const receiptSequence = useRef(0)
  const writing = useRef(!!resuming)
  const [selecting, setSelecting] = useState(false)
  const [selection, select] = useState<Record<string,number>>({})
  const [batchStatus, setBatchStatus] = useState<IdeaStatus>('doing')
  const [progress, report] = useState('')
  const [detailId, setDetailId] = useState('')
  const [query, setQuery] = useState('')
  const [order,setOrder]=useState('recent')
  const [scheduleFirst,setScheduleFirst]=useState(false)
  const [origin,setOrigin]=useState('')
  const [filtersOpen,setFiltersOpen]=useState(false)
  const origins=Array.from(new Set(ideas.map(it=>ideaSource(it.source))))
  const openDetail=(id:string,schedule=false)=>{
    setScheduleFirst(schedule)
    setMutationError(null)
    setDetailId(id)
  }
  const [status, setStatus] = useState<IdeaStatus | ''>('')
  const [scopeChanged, setScopeChanged] = useState(false)
  const scope = useRef(0)
  const [initialForm, setInitialForm] = useState<IdeaInput>(saved?.initial || EMPTY)
  const [restored, setRestored] = useState(!!saved)
  const [visibility, setVisibility] = useState<'all' | 'mine' | 'shared'>('all')
  function editForm(next: IdeaInput, initial = initialForm) {
    setForm(next)
    // Write only in response to an edit. A late rerender cannot revive a confirmed draft.
    setMemoryOnly(!remember({ initial, form:next, id:editId }))
  }
  const [loadState, setLoadState] = useState<'loading' | 'ready' | 'error'>('loading')
  const [loadError, setLoadError] = useState('')
  const [mutationError, setMutationError] = useState<{ key: string; message: string } | null>(null)
  const [busy, setBusy] = useState<string | null>(resuming ? 'form' : null)
  const loadSequence = useRef(0)
  const invalidateLoad = useCallback(() => { loadSequence.current++ }, [])

  const loadReceipts = useCallback(() => {
    const sequence = ++receiptSequence.current
    editorial.receipts().then((rows) => {
      if (sequence !== receiptSequence.current) return
      setReceiptError('')
      setReceipts(rows)
    }).catch(() => {
      if (sequence === receiptSequence.current) setReceiptError('稿件关联读取失败，请重试')
    })
  }, [])
  const load = useCallback(() => {
    const sequence = ++loadSequence.current
    return fetchIdeas().then((rows) => {
      if (sequence !== loadSequence.current) return
      setLoadError('')
      setIdeas(rows)
      setScopeChanged(false)
      setLoadState('ready')
      const id = takeSavedIdea()
      if (id && rows.some(it => it.id === id)) setDetailId(id)
      else if (id) setMutationError({ key: 'page', message: '当前账号下未找到刚保存的选题，请核对账号' })
    }).catch((error:unknown) => {
      if (sequence !== loadSequence.current) return
      if (error instanceof ApiError && [401, 403].includes(error.status)) {
        setIdeas([])
        setRecent(undefined)
        setDetailId('')
        setScopeChanged(true)
      }
      setLoadError(error instanceof Error ? error.message : '无法读取选题')
      setLoadState('error')
    })
  }, [])
  useEffect(() => {
    const invalidate = () => {
      scope.current++
      receiptSequence.current++
      invalidateLoad()
    }
    const epoch = scope.current
    if (resuming) {
      // Re-entering this account during a save must not submit the restored form again.
      resuming.then((row) => {
        if (scope.current !== epoch) return
        setForm(null); setEditId(null); setRestored(false); setRecent(row)
      }, (error) => {
        if (scope.current === epoch) setMutationError({ key: 'form', message: error instanceof Error ? error.message : '请核对原选题后重试' })
      }).finally(() => {
        if (scope.current !== epoch) return
        writing.current = false; setBusy(null); void load()
      })
    } else void load()
    loadReceipts()
    return () => {
      invalidate()
    }
  }, [load, loadReceipts, invalidateLoad, resuming])

  function refreshIdeas() {
    setLoadState('loading')
    setLoadError('')
    void load()
  }

  useEffect(() => {
    if (!form && busy !== 'batch') return
    const leave = (event: Event) => {
      if (writing.current) event.preventDefault()
    }
    window.addEventListener('sm:before-page-change', leave)
    return () => window.removeEventListener('sm:before-page-change', leave)
  }, [form, busy])
  const detail = ideas.find(it => it.id === detailId)
  const byStatus = useMemo(() => {
    const g: Record<IdeaStatus, Idea[]> = { pending: [], doing: [], done: [] }
    const matches = discoveryFilter(query)
    for (const it of ideas) {
      if (it.accountId && it.accountId !== account?.accountId) continue
      if (visibility === 'mine' && !it.accountId || visibility === 'shared' && it.accountId) continue
      if (origin && ideaSource(it.source)!==origin) continue
      if (matches(it.title, it.note, it.source, ideaSource(it.source), it.accountId, it.campaignId, it.workId,
        it.id)) g[statusOf(it.status)].push(it)
    }
    for(const rows of Object.values(g)) rows.sort((a,b)=>order==='title'?a.title.localeCompare(b.title,'zh-CN'):
      order==='oldest'?a.created-b.created:b.created-a.created)
    return g
  }, [ideas, query, account, visibility,origin,order])
  const visible = COLUMNS.filter(col => (!status || status === col.key) && byStatus[col.key].length)
  const displayed = visible.flatMap(col => byStatus[col.key])
  const picked = displayed.filter(item => selection[item.id] === item.revision)
  const changing = picked.filter(item => statusOf(item.status) !== batchStatus)
  const blocked = !!busy || loadState !== 'ready' || scopeChanged
  const confirmed = recent && ideas.find(it => it.id === recent.id && it.revision === recent.revision &&
    (it.accountId || '') === (recent.accountId || '') && (!it.accountId || it.accountId === account?.accountId))
  const hidden = confirmed && !visible.some(col => byStatus[col.key].includes(confirmed))
  useEffect(() => {
    if (recent) confirmation.current?.focus()
  }, [recent])
  const refinements = Number(!!origin)+Number(visibility!=='all')+Number(order!=='recent')
  const resetRefinements=()=>{setVisibility('all');setOrigin('');setOrder('recent')}
  const clearFilters=()=>{setQuery('');setStatus('');resetRefinements()}
  const openNew = () => {
    setScopeChanged(false)
    setMutationError(null)
    setEditId(null)
    const initial = { ...EMPTY, accountId: visibility !== 'shared' ? account?.accountId : '' }
    setInitialForm(initial)
    setForm(initial)
  }
  const openEdit = (it: Idea) => {
    setScopeChanged(false)
    setMutationError(null)
    setEditId(it.id)
    const initial = ideaInput(it)
    setInitialForm(initial)
    setForm(initial)
  }
  const close = () => {
    remember()
    setParked(false)
    setNeedsCheck(false)
    setMemoryOnly(false)
    setRestored(false)
    setMutationError(null)
    setLatest(undefined)
    setForm(null)
    setEditId(null)
  }
  const discard = () => {
    if (JSON.stringify(initialForm) === JSON.stringify(form) || window.confirm('放弃未保存的选题修改？')) close()
  }
  const checkVersion = async () => {
    const epoch = scope.current
    setNeedsCheck(true)
    try {
      const rows = await fetchIdeas()
      if (scope.current !== epoch) return
      const row = rows.find(item => item.id === editId)
      const base = initialForm
      if (!row || !form || (row.accountId || '') !== (base.accountId || '') ||
          row.bindingGeneration !== base.bindingGeneration ||
          (row.accountId && (row.accountId !== account?.accountId || row.bindingGeneration !== account.bindingGeneration))) {
        setScopeChanged(true)
        setNeedsCheck(false)
        return
      }
      if (row.revision > (base.revision ?? 0)) {
        const fresh = ideaInput(row)
        if (!compatible(base, form, fresh)) {
          setMutationError({ key: 'form', message: '账号归属不同，无法合并。请先核对经营账号，再重新读取。' })
          return
        }
        setMutationError(null)
        setLatest(fresh)
      }
      setNeedsCheck(false)
    } catch {
      if (scope.current === epoch) setMutationError({ key: 'form', message: '最新选题读取失败，你的修改已保留。' })
    }
  }
  const runMutation = async (key: string, fallback: string, action: () => Promise<void>) => {
    if (writing.current) return
    const epoch = scope.current
    writing.current = true
    setBusy(key)
    setMutationError(null)
    try {
      await action()
    } catch (error) {
      if (scope.current !== epoch) return
      setMutationError({ key, message: error instanceof Error ? error.message : fallback })
      if (key === 'form' && error instanceof ApiError && [401, 403, 404].includes(error.status)) setScopeChanged(true)
      if (error instanceof ApiError && error.status === 409) {
        if (key === 'form' && editId) await checkVersion()
        else await load()
      }
    } finally {
      writing.current = false
      setBusy(null)
    }
  }
  const save = () => {
    if (scopeChanged || needsCheck || latest || !form || !form.title.trim() || loadState !== 'ready') return
    void runMutation('form', '无法保存选题', async () => {
      const payload = { ...form, bindingGeneration: form.accountId ? account?.bindingGeneration : undefined }
      const epoch = scope.current
      const operation = (editId ? updateIdea(editId, payload) : createIdea(payload)).then((row) => {
        if (!row?.id || (editId && row.id !== editId) || (row.accountId || '') !== (payload.accountId || '') ||
            (row.accountId && row.accountId !== account?.accountId) || !Number.isInteger(row.revision) ||
            (row.bindingGeneration != null && row.bindingGeneration !== payload.bindingGeneration) ||
            (editId && row.revision !== (payload.revision ?? 0) + 1)) {
          throw Error('保存回执与当前选题或账号不一致，请保留输入并核对选题库')
        }
        return { ...row, bindingGeneration: payload.bindingGeneration }
      })
      track(operation)
      const row = await operation
      if (scope.current !== epoch) return
      invalidateLoad()
      setIdeas(rows => [row, ...rows.filter(it => it.id !== row.id)])
      setRecent(row)
      close()
    })
  }
  const advance = (it: Idea) => {
    void runMutation(it.id, '无法推进选题状态', async () => {
      await updateIdea(it.id, { ...it, status: NEXT[statusOf(it.status)] })
      setDetailId('')
      if (recent?.id === it.id) setRecent(undefined)
      setStatus('')
      await load()
    })
  }
  const batch = () => {
    if (!changing.length || blocked || writing.current) return
    const name = COLUMNS.find(item => item.key === batchStatus)!.label
    const shared = changing.filter(item => !item.accountId).length
    const includes = shared ? '，含 ' + shared + ' 条公共选题' : ''
    if (!window.confirm('将当前列表中选中的 ' + changing.length + ' 条选题移至「' + name + '」' + includes + '？')) return
    const epoch = scope.current
    void runMutation('batch', '请重新核对选题状态', async () => {
      let count = 0
      for (const item of changing) {
        if (scope.current !== epoch) return
        report('正在更新 ' + (count + 1) + ' / ' + changing.length)
        try {
          const row = await updateIdea(item.id, { ...ideaInput(item), status: batchStatus })
          if (row.status !== batchStatus || row.bindingGeneration != null && row.bindingGeneration !== item.bindingGeneration) {
            throw Error('账号或状态已变化，请重新核对')
          }
          count++
        } catch (failure) {
          if (scope.current !== epoch) return
          report('已更新 ' + count + ' 条，1 条待核对，另有 ' + (changing.length - count - 1) + ' 条未提交')
          select({})
          setSelecting(false)
          await load()
          const reason = failure instanceof ApiError && failure.status === 409 ? '已有新版本，请核对修改' : '结果待核对，请先检查当前状态'
          throw Error('「' + item.title + '」' + reason)
        }
      }
      if (scope.current !== epoch) return
      report('已将 ' + count + ' 条选题移至「' + name + '」')
      select({})
      setSelecting(false)
      setRecent(undefined)
      await load()
    })
  }
  const remove = (it: Idea) => {
    if (!window.confirm(`确定删除选题「${it.title}」吗？`)) return
    void runMutation(it.id, '无法删除选题', async () => {
      await deleteIdea(it.id, it.revision, it.bindingGeneration, it.accountId)
      if (recent?.id === it.id) setRecent(undefined)
      setDetailId('')
      await load()
    })
  }

  return (
    <div className="page-scroll ideas-page discovery-page">
      <div className="page-head">
        <h1 className="page-title sm-mobile-title">选题库</h1>
        <div className="sm-actions">
          <a className="sm-btn sm-btn--ghost" href="#/breakdown">拆解原文</a>
          <button className="sm-btn sm-btn--primary" onClick={openNew} disabled={blocked || parked || selecting}>+ 新建选题</button>
        </div>
      </div>
      {loadError && <div className="notice-error" role="alert">
        {loadError} <button className="sm-btn" onClick={refreshIdeas}>重试读取</button>
      </div>}
      {receiptError && <p role="alert" className="notice-error">{receiptError} <button className="sm-btn" onClick={loadReceipts}>重试读取稿件</button></p>}
      {!detail && mutationError && mutationError.key !== 'form' && <p className="notice-error" role="alert">{mutationError.message}</p>}
      {parked && form && <div className="idea-saved">
        <div role="status">
          <strong>未保存 · {form.title || '新建选题'}</strong>
          <span>{memoryOnly ? '仅保留在当前页面，刷新前请保存。' : '已暂存在本标签页。'}处理后可编辑其他选题。</span>
        </div>
        <div className="sm-actions">
          <button type="button" className="sm-btn" onClick={discard}>放弃修改</button>
          <button type="button" className="sm-btn sm-btn--primary" onClick={() => setParked(false)}>继续编辑</button>
        </div>
      </div>}
      {recent && <div className="idea-saved" tabIndex={-1} ref={confirmation}>
        <div role="status">
          <strong>已保存「{recent.title}」</strong>
          <span>{recent.accountId ? accountCaption(account) : '公共选题'} · 第 {recent.revision} 版</span>
          {hidden && <span>当前筛选隐藏了这条选题。</span>}
          {!confirmed && loadState === 'ready' && <span>这条选题已变化或移除，请核对列表中的最新版本。</span>}
        </div>
        <div className="sm-actions">
          {hidden && <button className="sm-btn" onClick={clearFilters}>清除筛选并显示</button>}
          {confirmed && <button className="sm-btn sm-btn--primary" disabled={blocked}
            onClick={() => setDraftIdea(confirmed)}>为这条选题建稿</button>}
          <button className="sm-btn sm-btn--ghost" onClick={() => setRecent(undefined)}>收起提示</button>
        </div>
      </div>}
      <MarketingSignals navigation={navigation} locked={selecting} newIdea={blocked || parked ? undefined : openNew}
        refresh={load} schedule={id => openDetail(id, true)}
        ideas={ideas} account={account} saved={pendingBrief} remember={rememberBrief} />
      <div className="discovery-controls idea-toolbar">
        <div className="idea-find">
          <input type="search" className="sm-field" aria-label="搜索选题" placeholder="搜索选题、备注或来源"
            value={query} onChange={event=>setQuery(event.target.value)} />
          {(ideas.length > 1 || selecting) && <button type="button" className="sm-btn sm-btn--ghost"
            disabled={!!busy || !selecting && (blocked || parked)}
            aria-pressed={selecting} onClick={() => {
              setSelecting(!selecting)
              select({})
              report('')
              setRecent(undefined)
              setMutationError(null)
            }}>
            {selecting ? '退出多选' : '多选'}
          </button>}
          <button type="button" className="sm-btn" aria-expanded={filtersOpen} aria-controls="idea-refinements"
            onClick={()=>setFiltersOpen(!filtersOpen)}>
            筛选{refinements>0?' · '+refinements:''}<IconChevron size={14}/>
          </button>
        </div>
        <div className="discovery-segments" role="group" aria-label="筛选选题状态">
          <button aria-pressed={!status} onClick={() => setStatus('')}>全部 <span>{Object.values(byStatus).reduce((sum,rows)=>sum+rows.length,0)}</span></button>
          {COLUMNS.map(col => <button key={col.key} aria-pressed={status === col.key}
            onClick={() => setStatus(col.key)}>{col.label} <span>{byStatus[col.key].length}</span></button>)}
        </div>
        <div className="idea-filter-tools" id="idea-refinements" hidden={!filtersOpen}>
          {(origins.length>1||!!origin)&&<select className="sm-field" value={origin} aria-label="选题来源筛选" onChange={e=>setOrigin(e.target.value)}>
            <option value="">全部来源</option>{origins.map(v=><option key={v} value={v}>{v}</option>)}
          </select>}
          <select className="sm-field" value={order} aria-label="选题排序" onChange={e=>setOrder(e.target.value)}>
            <option value="recent">最新创建</option><option value="oldest">最早创建</option><option value="title">按标题</option>
          </select>
          {account && <select aria-label="选题归属" className="sm-field idea-scope" value={visibility}
            onChange={event => setVisibility(event.target.value as typeof visibility)}>
            <option value="all">本号与公共选题</option><option value="mine">仅本账号</option>
            <option value="shared">仅公共选题</option>
          </select>}
          <button type="button" className="sm-btn sm-btn--ghost" disabled={!refinements} onClick={resetRefinements}>重置筛选</button>
        </div>
      </div>
      {selecting && <div className="idea-batch sm-actions">
        <label><input type="checkbox" disabled={blocked || !displayed.length}
          checked={!!displayed.length && picked.length === displayed.length}
          onChange={e => select(e.target.checked ? Object.fromEntries(displayed.map(row => [row.id, row.revision])) : {})}/>
          全选当前列表 · 已选 {picked.length}</label>
        <select className="sm-field" aria-label="批量调整状态" disabled={blocked} value={batchStatus}
          onChange={e => setBatchStatus(e.target.value as IdeaStatus)}>
          {COLUMNS.map(col => <option key={col.key} value={col.key}>移至{col.label}</option>)}
        </select>
        <button className="sm-btn sm-btn--primary" disabled={blocked || !changing.length} onClick={batch}>更新 {changing.length} 条</button>
      </div>}
      {progress && <div className="idea-progress" role="status">{progress}
        {!busy && <button className="sm-btn sm-btn--ghost" onClick={() => report('')}>关闭提示</button>}</div>}
      <div className="idea-queue" aria-busy={loadState === 'loading'}>
        {loadState === 'loading' && <p role="status">正在读取选题…</p>}
        {loadState === 'ready' && !visible.length && <div role="status" className="discovery-empty">
          {ideas.length ? <>没有匹配的选题<button className="sm-btn" onClick={clearFilters}>清除筛选</button></>
            : <><h2>从一个内容角度开始</h2><p>写下读者关心的问题，或把已有素材整理成选题。</p>
              <div className="sm-actions"><button className="sm-btn sm-btn--primary"
                onClick={openNew} disabled={blocked || parked || selecting}>写下第一个选题</button>
              <a href="#/trends" className="sm-btn">浏览热点</a><a href="#/breakdown" className="sm-btn sm-btn--ghost">拆解示例</a></div></>}
        </div>}
        {visible.map(col => (
          <section key={col.key} aria-label={col.label}>
            <h2><span className="kanban-dot" style={{ background: col.color }} />{col.label} <span>{byStatus[col.key].length}</span></h2>
            {byStatus[col.key].map((it) => {
              const preview=ideaPreview(it)
              const date=it.created?new Date(it.created*1000).toLocaleDateString('zh-CN',{ month:'numeric',day:'numeric' }):''
              return (
                <article key={it.id} className="idea-card" data-phase={col.key} data-saved={confirmed?.id === it.id || undefined}>
                  {selecting && <label className="idea-select">
                    <input type="checkbox" disabled={blocked} checked={selection[it.id] === it.revision}
                      aria-label={'选择「' + it.title + '」'}
                      onChange={e => select({ ...selection, [it.id]:e.target.checked ? it.revision : -1 })} />
                  </label>}
                  <button className="idea-read" disabled={blocked}
                    aria-haspopup={selecting ? undefined : 'dialog'}
                    onClick={() => selecting ? select({ ...selection, [it.id]: selection[it.id] === it.revision ? -1 : it.revision })
                      : openDetail(it.id)}>
                    <span className="idea-title">{preview.title}</span>
                    {preview.excerpt&&<span className="idea-excerpt">{preview.excerpt}</span>}
                    <span className="idea-meta">
                      <span>{preview.source}</span>
                      <span>{it.accountId?'本账号':'公共'}</span>
                      {it.campaignId && <span>已关联活动</span>}
                      {date&&<span>{date}</span>}
                    </span>
                  </button>
                  {!selecting && <div className="sm-actions idea-buttons">
                    <button className="sm-btn idea-build" disabled={blocked} onClick={() => setDraftIdea(it)}>建待审稿</button>
                    <button className="sm-btn idea-shortcut" title="与 Agent 讨论选题"
                      disabled={blocked} onClick={() => onUseTopic(it.title, it.note, it.id)}>
                      <IconChat size={15} />讨论</button>
                    <button className="sm-btn idea-shortcut" title="选题详情与排期" disabled={blocked} aria-haspopup="dialog"
                      onClick={() => openDetail(it.id,true)}><IconCalendar size={15}/>排期</button>
                    <button className="sm-btn idea-shortcut idea-edit" title="编辑" aria-label="编辑" disabled={blocked || parked}
                      onClick={() => openEdit(it)}><IconEdit size={15}/></button>
                  </div>}
                  {!selecting && <div className="idea-receipts">
                    <IdeaLinks account={account} rows={receipts.filter(row => row.ideaId === it.id)} />
                  </div>}
                </article>
              )
            })}
          </section>
        ))}
      </div>
      {detail && <IdeaDetails key={detail.id} scheduleFirst={scheduleFirst} idea={detail} account={account} busy={!!busy} close={() => { setDetailId('');setScheduleFirst(false); setMutationError(null) }}
        next={COLUMNS.find(col => col.key === NEXT[statusOf(detail.status)])!.label}
        advance={() => advance(detail)} remove={() => remove(detail)} error={mutationError?.message} />}
      {draftIdea && <IdeaDraft workspace={account} idea={draftIdea} receipts={receipts.filter(row => row.ideaId === draftIdea.id)}
        refresh={loadReceipts} close={() => { setDraftIdea(undefined); refreshIdeas(); loadReceipts() }} />}
      {form && !parked && <IdeaDialog title={editId ? '编辑选题' : '新建选题'} busy={!!busy} close={discard}>
        <form onSubmit={(event) => { event.preventDefault(); if (!latest) save() }}>
          {restored && <p role="status">已恢复本账号未保存的修改，请核对后保存。</p>}
          {memoryOnly && <p role="alert">本标签页暂时无法写入存储。修改仍在内存中，刷新前请保存或复制。</p>}
          {loadError && <p role="alert">{loadError} <button type="button" className="sm-btn" onClick={refreshIdeas}>重试读取</button></p>}
          {scopeChanged && <p role="alert">账号、权限或选题已有变化。请复制修改内容后重新打开选题。</p>}
          {mutationError?.key === 'form' && <p role="alert">{mutationError.message}</p>}
          {needsCheck && <button type="button" className="sm-btn" disabled={!!busy}
            onClick={() => runMutation('form', '无法读取最新版本', checkVersion)}>重新读取最新版本</button>}
          {latest && <IdeaConflict initial={initialForm} form={form} latest={latest} apply={(merged) => {
            setInitialForm(latest)
            editForm(merged, latest)
            setLatest(undefined)
            setRestored(false)
            setMutationError(null)
            requestAnimationFrame(() => document.getElementById('idea-title')?.focus())
          }} />}
          <fieldset disabled={!!busy || !!latest} hidden={!!latest}>
            <label className="field-label" htmlFor="idea-title">选题 *</label>
            <input className="field" id="idea-title" readOnly={scopeChanged} value={form.title} required placeholder="想做的内容 / 角度"
              onChange={e => editForm({ ...form, title: e.target.value })} />
            <label className="field-label" htmlFor="idea-note">备注 / 角度</label>
            <textarea className="field" id="idea-note" readOnly={scopeChanged} style={{ minHeight: 70 }} value={form.note}
              onChange={e => editForm({ ...form, note: e.target.value })} />
            <label className="field-label" htmlFor="idea-source">来源</label>
            <input className="field" id="idea-source" readOnly={scopeChanged} value={form.source} placeholder="如：微博热搜 / 灵感"
              onChange={e => editForm({ ...form, source: e.target.value })} />
            <PlanningLinkFields account={account} value={form} readOnly={scopeChanged}
              accountReadOnly={!!editId && !!initialForm.accountId} onChange={patch => editForm({ ...form, ...patch })} />
            <span className="field-label" id="idea-status">状态</span>
            <div role="group" aria-labelledby="idea-status" style={{ display: 'flex', gap: 7 }}>
              {COLUMNS.map(c => (
                <button type="button" key={c.key} disabled={scopeChanged} className={`chip ${form.status === c.key ? 'active' : ''}`}
                  aria-pressed={form.status === c.key} onClick={() => editForm({ ...form, status: c.key })}>{c.label}</button>
              ))}
            </div>
            {form !== initialForm && !memoryOnly && <p className="idea-edit-scope">已暂存到本标签页 · {accountCaption(account)}
              {form.revision && ' · 基于第 ' + form.revision + ' 版'}</p>}
            <footer>
              <button type="button" className="btn btn-sm" onClick={discard}>取消</button>
              {form !== initialForm && <button type="button" className="sm-btn" onClick={() => setParked(true)}>稍后继续</button>}
              <button type="submit" className="btn btn-sm btn-primary" disabled={loadState !== 'ready' || scopeChanged || needsCheck || !!latest || !form.title.trim()}>
                {busy === 'form' ? '保存中…' : '保存'}
              </button>
            </footer>
          </fieldset>
        </form>
      </IdeaDialog>}
    </div>
  )
}
