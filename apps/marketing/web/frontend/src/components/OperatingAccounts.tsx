import { useCallback, useEffect, useRef, useState } from 'react'
import {
  ApiError, notifyAccountBindingChange, notifyAccountDirectoryChange, onAccountBindingChange,
  onAccountDirectoryChange, onAccountSelectionChange, request, type AccountItem,
} from '../lib/api'
import AccountDirectory, { PlatformMark, VerificationTime } from './AccountDirectory'
import { DirectoryPaging, directorySize } from './DirectoryPaging'
import AccountMatrix from './AccountMatrix'
import AccountActivity, { ActionChecks } from './AccountActivity'
import { IconChevron, IconPlus, IconRefresh } from './icons'
import { cycleDialogFocus } from '../lib/navigationFocus'
import { localMoment } from '../lib/localMoment'
import WeChatBinding from './WeChatBinding'
import { accountLabel, accountPrefix, selectionOptions } from './workspaceNavigation'
import { AccountFilters, AccountOverview } from './AccountOverview'
import { accountError, emptyFacets, type Overview } from '../lib/accountOverview'
import './OperatingAccounts.css'

export type OperatingAccount = {
  accountId: string
  platform: string
  displayName: string
  revision: number
  bindingGeneration: number
  bound: boolean
  subject: string | null
  duplicate?: boolean
  prefix?: string
  compactPrefix?: string
  overview?: Overview
}
type Grant = { id: string; subject: string; mode: 'simulation' | 'authentication'; actions: string[] }
export type BindingStatus = {
  accountId: string
  bindingGeneration: number
  state: 'unbound' | 'missing' | 'expired' | 'changed' | 'unavailable' | Grant['mode']
  actions: string[]
  catalogueAvailable: boolean
  grants: Grant[]
  excludedReasons?: string[]
  expires?: number
  identityPending?: boolean
  actionExpires?: Record<string, number>
}
export type OperatingSelection = { account: OperatingAccount; binding: BindingStatus | null }
type DraftField = { original: string; value: string }
type ProfileDraft = { name?: DraftField; note?: DraftField }

const bindingLabels: Record<BindingStatus['state'], string> = {
  unbound: '未绑定',
  missing: '原授权已移除，可选择可用授权重新绑定。',
  expired: '绑定授权已过期。请本机管理员核对原身份并恢复只读访问，或选择有效授权重新绑定。',
  changed: '绑定或授权身份已变更，请刷新经营账号后核对绑定。',
  unavailable: '暂时无法确认绑定授权，请刷新经营账号重试。',
  simulation: '仅可在本地演练，无法对外发布。',
  authentication: '有效真实认证授权。',
}

const actionLabels: Record<string, string> = {
  identity: '读取并核验平台本人身份',
  browser_draft: '通过公众号后台保存草稿并读回本号原草稿',
  browser_draft_read: '只读核对公众号后台原草稿',
  comment_read: '读取指定文章评论',
  login: '登录',
  logout: '退出登录',
  credentials: '管理开发者凭证',
  collect: '读取统计',
  cancel: '取消',
  publish: '发布',
  draft_read: '读取原公众号草稿',
  draft_create: '创建公众号草稿',
}

function actionSummary(actions: string[]) {
  return actions.map(action => actionLabels[action] ?? action).join('、') || '无'
}

const identityHints: Record<string, string> = {
  douyin: '抖音本人资料的数字 UID',
  bilibili: 'B 站登录账号的数字 mid',
  juejin: '掘金登录用户的数字 user_id',
  kuaishou: '快手创作者中心本人的数字 userId',
  xiaohongshu: '小红书登录用户的 userId，区分大小写',
  zhihu: '知乎本人资料接口的 id，区分大小写',
  'wechat-oa': '公众号原始标识（gh_ 开头），请勿提供开发者密钥',
  'weixin-channels': '微信视频号本人的 finderUsername',
  'twitter-x': 'X 本人当前的 @用户名，改名后需重新核对',
}

function AccessGuide({ account, binding }: { account: OperatingAccount; binding: BindingStatus }) {
  const hint = identityHints[account.platform]
  if (account.platform === 'douyin' && binding.state !== 'simulation') return <p>
    抖音账号用于管理稿件和归属。审核后导出交接包，到官方创作平台提交，再回填作品链接。当前安装未接入抖音在线登录与提交。
  </p>
  if (!hint && binding.state !== 'simulation') return <p>
    当前平台尚无法核实本人编号。可先制作、审核并导出人工包，在平台提交后回填作品链接。
  </p>
  return <details className="ac-identifier">
    <summary>本机授权与续期</summary>
    <p>请管理员核对以下账号信息与授权期限</p>
    <dl><div><dt>账号编号</dt><dd>{account.accountId}</dd></div>
      <div><dt>绑定版本</dt><dd>{account.bindingGeneration}</dd></div></dl>
    {binding.state === 'simulation' ? <p>本地演练只使用模拟身份和本次绑定的样本数据。</p> : <>
      <p>核对平台账号时请使用{hint}。请在本机核对，勿发送密码、验证码或登录文件。</p>
      {!account.bound && <p>管理员准备身份后，刷新经营账号，核对可选身份及允许操作，再点击「绑定身份」。</p>}
      <p>在「连接与授权」登录或校验账号。错号时先退出，再使用绑定的账号登录。缺少退出权限请联系管理员。</p>
      <p>读取统计需单独授权，生效后请刷新并到「统计与评论」核对结果。到期后可单独申请恢复读取。</p>
      {account.platform === 'wechat-oa' && <p>扫码绑定允许保存草稿。仅需读回已有草稿时，请管理员配置后台只读权限。</p>}
    </>}
    <p>更换绑定后，请重新核对各项权限。过期授权恢复为只读后须重新校验本人。</p>
  </details>
}

function unavailableStatus(account: OperatingAccount): BindingStatus {
  return {
    accountId: account.accountId, bindingGeneration: account.bindingGeneration,
    state: 'unavailable', actions: [], catalogueAvailable: false, grants: [],
  }
}

const base = '/api/operating-accounts'

type DirectoryPage = {
  accounts: OperatingAccount[]
  active: string | null
  total: number
  options: Record<keyof typeof emptyFacets, string[]>
}
type AccountPosition = { offset: number; facets: typeof emptyFacets; query: string; filter: string; top: number; account?: string }
type Area = 'accounts' | 'sessions' | 'sources'
type Pane = 'connection' | 'profile' | 'analytics' | 'migration'
const panes: [Pane, string][] = [['connection', '连接与授权'], ['profile', '账号资料'], ['analytics', '统计与评论'], ['migration', '迁移与权限']]

type Props = {
  matrix?: boolean
  onSelection: (selection: OperatingSelection | null) => void
  sessions: (platform: string) => React.ReactNode
  connection: React.ReactNode
  analytics: React.ReactNode
  migration: React.ReactNode
  sources: (onManage: () => void) => React.ReactNode
  analyticsTarget?: { accountId: string; bindingGeneration: number }
  onAnalyticsTargetHandled: () => void
}

export default function OperatingAccounts({ onSelection, sessions, connection, analytics, migration, sources, matrix,
  analyticsTarget, onAnalyticsTargetHandled }: Props) {
  const [area, setArea] = useState<Area>()
  const [sessionTarget, setSessionTarget] = useState('')
  const [pane, setPane] = useState<Pane>('connection')
  const [position] = useState<AccountPosition | undefined>(() => window.history.state?.smAccountPosition)
  const returning = useRef(position)
  const [facets, setFacets] = useState(position?.facets ?? emptyFacets)
  const [filter, setFilter] = useState(position?.filter ?? 'all')
  const [detailOpen, setDetailOpen] = useState(false)
  const [verified, setVerified] = useState<Record<string, number>>({})
  const dialog = useRef<HTMLDialogElement>(null)
  const analyticsPanel = useRef<HTMLElement>(null)
  const [mpRequested] = useState(() => {
    try { return sessionStorage.getItem('easel_mp_login_requested') === 'wechat-oa' } catch { return false }
  })
  const [loaded, setLoaded] = useState(false)
  const [noteRefresh, setNoteRefresh] = useState(0)
  const [platforms, setPlatforms] = useState<Pick<AccountItem, 'platform' | 'name'>[]>([])
  const [count, setCount] = useState(0)
  const [selected, setSelected] = useState<OperatingAccount>()
  const [offset, setOffset] = useState(position?.offset ?? 0)
  const [revision, setRevision] = useState(0)
  const [page, setPage] = useState<{ key: string; value: DirectoryPage }>()
  const [failed, setFailed] = useState('')
  const [duplicateName, setDuplicateName] = useState('')
  const [active, setActive] = useState('')
  const [accountSearch, setAccountSearch] = useState(position?.query ?? '')
  const [platform, setPlatform] = useState('xiaohongshu')
  const creating = useRef(false)
  const creationName = useRef<HTMLInputElement>(null)
  const [newName, setNewName] = useState('')
  const [wechatBinding, setWechatBinding] = useState<OperatingAccount | null>(null)
  // Keep private drafts in this mounted view only. Each field retains the
  // value read before editing, even across account switches and refreshes.
  const [drafts, setDrafts] = useState<Record<string, ProfileDraft>>({})
  const [loadedNote, setLoadedNote] = useState<{ key: string; value: string }>()
  const [binding, setBinding] = useState<BindingStatus | null>(null)
  const statusRequest = useRef(0)
  const selectionRefresh = useRef<Promise<void> | null>(null)
  const lastAccount = useRef<OperatingAccount | null>(null)
  const [grant, setGrant] = useState('')
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const selectedId = selected?.accountId
  const query = accountSearch.trim()
  const params = new URLSearchParams({
    overview: 'true', limit: String(directorySize), offset: String(offset), query,
    binding: filter === 'all' ? '' : filter, ...facets,
  }).toString()
  const key = JSON.stringify([params, active, revision])
  const result = page?.key === key ? page.value : undefined
  const shown = result?.accounts ?? []
  const accounts = selected && !shown.some(row => row.accountId === active) ? [selected, ...shown] : shown
  const ambiguous = (a: OperatingAccount) => a.duplicate
  useEffect(() => {
    if (!loaded || !count) return
    const controller = new AbortController()
    const { signal } = controller
    const timer = window.setTimeout(() => {
      request<DirectoryPage>(base + '?' + params, { signal }).then((value) => {
        if (signal.aborted) return
        if ((value.active ?? '') !== active) { setFailed(key); return }
        if (offset && !value.accounts.length) { setOffset(0); return }
        setFailed('')
        setPage({ key, value })
      }).catch(() => { if (!signal.aborted) setFailed(key) })
    }, query ? 160 : 0)
    return () => { controller.abort(); window.clearTimeout(timer) }
  }, [loaded, count, params, query, key, active, offset])
  const candidate = newName.trim()
  useEffect(() => {
    if (!candidate) return
    const controller = new AbortController()
    const { signal } = controller
    const timer = window.setTimeout(() => {
      const search = new URLSearchParams({ platform, exactName: candidate, limit: '1' })
      request<DirectoryPage>(base + '?' + search, { signal }).then((value) => {
        if (!signal.aborted) setDuplicateName(value.total ? JSON.stringify([platform, candidate]) : '')
      }).catch(() => { if (!signal.aborted) setDuplicateName('') })
    }, 160)
    return () => { controller.abort(); window.clearTimeout(timer) }
  }, [candidate, platform])
  useEffect(() => {
    if (!result) return
    const list = document.querySelector('.ac-center .ac-items')
    if (list) {
      list.scrollTop = returning.current?.top ?? 0
      const row = list.querySelector<HTMLElement>('.ac-row[aria-current=true]')
      if (row && !returning.current && list.scrollHeight > list.clientHeight) {
        const distance = row.getBoundingClientRect().bottom - list.getBoundingClientRect().bottom
        if (distance > 0) list.scrollTop += distance + 8
      }
    }
    if (!returning.current) return
    if (returning.current.account && returning.current.account === active) setDetailOpen(true)
    returning.current = undefined
    const { smAccountPosition: _position, ...state } = window.history.state ?? {}
    window.history.replaceState(state, '')
  }, [result, active])
  const noteKey = selected && selected.accountId + ':' + selected.revision
  const noteReady = Boolean(noteKey && loadedNote?.key === noteKey)
  const storedNote = noteReady ? loadedNote?.value ?? '' : ''
  const currentDraft = selectedId ? drafts[selectedId] : undefined
  const name = currentDraft?.name?.value ?? selected?.displayName ?? ''
  const note = currentDraft?.note?.value ?? storedNote
  const nameConflict = currentDraft?.name && currentDraft.name.original !== selected?.displayName
  const noteConflict = noteReady && currentDraft?.note && currentDraft.note.original !== storedNote
  const grants = binding?.grants ?? []
  const canVerify = (binding?.state === 'simulation' || binding?.state === 'authentication') && binding.actions.includes('identity')
  const report = useCallback((e: unknown) => setMessage(e instanceof TypeError
    ? '账号服务暂时无法连接，请检查本机服务后刷新。' : e instanceof Error ? accountError(e.message) : '账号操作失败'), [])

  const initialMp = useRef(mpRequested)
  const destination = useRef({ analyticsTarget, onAnalyticsTargetHandled })
  useEffect(() => {
    destination.current = { analyticsTarget, onAnalyticsTargetHandled }
  }, [analyticsTarget, onAnalyticsTargetHandled])
  const openDestination = useCallback((account?: OperatingAccount) => {
    const target = destination.current.analyticsTarget
    if (target) {
      destination.current.analyticsTarget = undefined
      initialMp.current = false
      setArea('accounts')
      if (account?.accountId === target.accountId && account.bindingGeneration === target.bindingGeneration) {
        setPane('analytics')
        setDetailOpen(true)
      } else {
        setPane('connection')
        setMessage('经营账号或授权已变更，请核对当前账号的读取条件。')
      }
      destination.current.onAnalyticsTargetHandled()
    } else if (initialMp.current) {
      initialMp.current = false
      if (account) {
        setDetailOpen(true)
        if (account.platform !== 'wechat-oa') setMessage('请先切换到对应公众号，再核对登录状态。')
      }
    }
  }, [])
  useEffect(() => {
    if (pane === 'analytics' && detailOpen) analyticsPanel.current?.focus()
  }, [pane, detailOpen])
  const readDirectory = useCallback(async (retain?: BindingStatus | null) => {
    const sequence = ++statusRequest.current
    const previous = lastAccount.current
    const data = await request<{ count: number; current?: OperatingAccount; active: string | null; platforms: Pick<AccountItem, 'platform' | 'name'>[] }>(base + '?overview=true&limit=0')
      .catch((error) => {
        if (statusRequest.current !== sequence) return
        if (previous && !retain) {
          const unavailable = unavailableStatus(previous)
          setBinding(unavailable)
          onSelection({ account: previous, binding: unavailable })
        }
        throw error
      })
    if (!data || statusRequest.current !== sequence) return
    setLoaded(true)
    setCount(data.count)
    setRevision(n => n + 1)
    setSelected(data.current ?? undefined)
    setActive(data.active ?? '')
    setPlatforms(data.platforms)
    setPlatform(value => data.platforms.some(p => p.platform === value) ? value : data.platforms[0]?.platform ?? '')
    const account = data.current ?? undefined
    lastAccount.current = account ?? null
    openDestination(account)
    if (account && retain?.accountId === account.accountId && retain.bindingGeneration === account.bindingGeneration) {
      onSelection({ account, binding: retain })
      return
    }
    setBinding(null)
    onSelection(account ? { account, binding: null } : null)
    if (!account) return

    const unavailable = unavailableStatus(account)
    const status = await request<BindingStatus>(
      `${base}/${account.accountId}/binding-status?generation=${account.bindingGeneration}&explain=true`,
    ).catch(error => error instanceof ApiError && error.status === 409
      ? { ...unavailable, state: 'changed' as const }
      : unavailable)
    if (statusRequest.current !== sequence) return
    const current = status.accountId === account.accountId && status.bindingGeneration === account.bindingGeneration
      ? status
      : { ...unavailable, state: 'changed' as const }
    setBinding(current)
    setGrant(current.grants.length === 1 ? current.grants[0].id : '')
    onSelection({ account, binding: current })
  }, [onSelection, openDestination])
  const refresh = useCallback((retain?: BindingStatus | null) => {
    if (!retain) {
      setBinding(null)
      if (lastAccount.current) onSelection({ account: lastAccount.current, binding: null })
    }
    return readDirectory(retain)
  }, [readDirectory, onSelection])
  useEffect(() => {
    void readDirectory().catch(report)
    const stopSelection = onAccountSelectionChange(() => {
      lastAccount.current = null
      setWechatBinding(null)
      setSelected(undefined)
      setPage(undefined)
      setActive('')
      setDetailOpen(false)
      setMessage('')
      setLoadedNote(undefined)
      setBinding(null)
      onSelection(null)
      setSessionTarget('')
      setArea(current => current === 'sources' ? current : undefined)
      setPane('connection')
      setLoaded(false)
      const loading = refresh()
      selectionRefresh.current = loading
      void loading.catch(report)
    })
    return () => { statusRequest.current += 1; stopSelection() }
  }, [readDirectory, refresh, report, onSelection])
  useEffect(() => onAccountDirectoryChange(() => {
    void refresh(binding).catch(report)
  }, false), [binding, refresh, report])
  useEffect(() => onAccountBindingChange((accountId) => {
    if (lastAccount.current?.accountId !== accountId) return
    setMessage('')
    void refresh().catch(report)
  }, false), [refresh, report])
  useEffect(() => {
    let current = true
    if (selectedId && noteKey) {
      request<{ note: string }>(base + '/' + selectedId + '/private-note').then((material) => {
        if (current) {
          setLoadedNote({ key: noteKey, value: material.note })
        }
      }).catch(() => { if (current) setMessage('无法读取账号私有资料，请刷新经营账号重试。') })
    }
    return () => { current = false }
  }, [selectedId, noteKey, noteRefresh])

  function editDraft(field: 'name' | 'note', value?: string) {
    if (!selectedId) return
    setDrafts((previous) => {
      const scoped = previous[selectedId] ?? {}
      const original = scoped[field]?.original ?? (field === 'name' ? selected?.displayName ?? '' : storedNote)
      const next = { ...scoped, [field]: value === undefined || value === original ? undefined : { original, value } }
      const updated = { ...previous, [selectedId]: next }
      if (!next.name && !next.note) delete updated[selectedId]
      return updated
    })
  }

  async function select(id: string, target?: OperatingAccount) {
    selectionRefresh.current = null
    await request(id ? base + '/' + id + '/select' : base + '/clear-selection', selectionOptions(selected, target))
    await (selectionRefresh.current ?? refresh())
    if ((lastAccount.current?.accountId ?? '') !== id) throw Error('当前账号已变化，请核对后再操作')
    setArea(id || section === 'accounts' ? 'accounts' : 'sessions')
    setPane('connection')
    setDetailOpen(Boolean(id))
  }
  async function run(action: () => Promise<void>) {
    setBusy(true)
    setMessage('')
    try { await action() } catch (e) { report(e) } finally { setBusy(false) }
  }
  // Reuse the command identifier after an ambiguous transport failure.
  const [pending, setPending] = useState<{ payload: string; key: string } | null>(null)
  async function command(action: string, fields: Record<string, unknown> = {}, scanAfterCreate = false) {
    const prior = statusRequest.current
    const payload = JSON.stringify({
      action, ...(action === 'create' ? {} : {
        accountId: selected?.accountId, revision: selected?.revision, generation: selected?.bindingGeneration,
      }), ...fields,
    })
    const key = pending?.payload === payload ? pending.key : crypto.randomUUID()
    setPending({ payload, key })
    const data = await request<OperatingAccount & { verificationMode?: string }>(base + '/commands', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...JSON.parse(payload), commandId: key }),
    })
    const bindingChange = action === 'bind' || action === 'unbind'
    if (action !== 'create' && (!selected || selected.accountId !== data.accountId ||
        data.bindingGeneration !== selected.bindingGeneration + Number(bindingChange))) {
      throw Error('账号或绑定身份已变化，请刷新后核对本次结果。')
    }
    if (bindingChange && selected?.accountId === data.accountId &&
        data.bindingGeneration === selected.bindingGeneration + 1) {
      notifyAccountBindingChange(data.accountId, key)
    }
    if (action === 'edit' && data.accountId === selectedId) notifyAccountDirectoryChange(key)
    if (action === 'create' && (data.platform !== fields.platform || data.displayName !== fields.displayName ||
        !data.accountId || data.bindingGeneration !== 0 || data.bound)) {
      throw Error('新账号与提交的资料不一致，请刷新后核对账号列表。')
    }
    if (prior !== statusRequest.current) {
      if (action === 'create') throw Error('当前账号已变化，请用相同资料查回本次建档结果。')
      return
    }
    setPending(null)
    if (action === 'create') {
      setNewName('')
      setOffset(0)
      setFacets(emptyFacets)
      setAccountSearch('')
      setFilter('all')
      dialog.current?.close()
      try {
        await select(data.accountId, data)
        if (scanAfterCreate && data.platform === 'wechat-oa') {
          const current = lastAccount.current
          if (!current || current.accountId !== data.accountId || current.platform !== data.platform ||
              current.bindingGeneration !== data.bindingGeneration || current.revision !== data.revision || current.bound) {
            throw Error('账号资料或绑定已变化，请核对后再扫码。')
          }
          setWechatBinding(current)
        }
      } catch (error) {
        // Creation succeeded even if selecting it failed. Refresh duplicate-name badges too.
        notifyAccountDirectoryChange(key)
        await refresh().catch(() => undefined)
        const reason = error instanceof Error ? error.message : '请刷新账号列表核对。'
        throw Error('账号已建档，无需重复创建。' + reason)
      }
    } else {
      if (action === 'identity') setVerified(prev => ({ ...prev, [data.accountId + ':' + data.bindingGeneration]: Date.now() }))
      if (action === 'edit' || action === 'save-note') editDraft(action === 'edit' ? 'name' : 'note')
      await refresh(action === 'edit' ? binding : null)
    }
    if (lastAccount.current?.accountId !== data.accountId || lastAccount.current.bindingGeneration !== data.bindingGeneration) return
    setMessage(action === 'identity' ? (data.verificationMode === 'simulation' ? '模拟身份已核验：' : '本机授权已核对：') + data.subject : '账号记录已保存')
  }

  const section = matrix ? 'matrix' : area ?? (!selected && mpRequested ? 'sessions' : 'accounts')
  const platformName = (id: string) => platforms.find(item => item.platform === id)?.name || id
  const locked = busy || !!(selected && !binding)
  function choose(id: string) {
    if (id === selectedId) { setDetailOpen(true); return }
    const preserve = !!id && section === 'accounts' && shown.some(a=>a.accountId===id)
    const top = document.querySelector('.ac-center .ac-items')?.scrollTop ?? 0
    void run(async()=>{
      if (preserve) returning.current = { offset, facets, query: accountSearch, filter, top }
      await select(id, accounts.find(row => row.accountId === id))
      if (!preserve || lastAccount.current?.accountId!==id) return
      if (pane==='profile') setPane(pane)
    })
  }
  function openSession(platform: string) {
    setSessionTarget(platform)
    setArea('sessions')
    setMessage('')
  }
  function changeArea(value: Area | 'matrix') {
    if (value === 'matrix') {
      setMessage('')
      if (!matrix) window.location.assign('#/accounts/matrix')
      return
    }
    if (matrix) window.location.assign('#/accounts')
    setSessionTarget('')
    setArea(value)
    setDetailOpen(false)
    setMessage('')
  }
  function create() {
    setMessage('')
    dialog.current?.showModal()
    creationName.current?.focus()
  }
  async function submitCreation(scan = false) {
    if (busy || creating.current || !platform || !candidate || (scan && platform !== 'wechat-oa')) return
    creating.current = true
    try {
      // Both choices create the same account. Only this attempt may open login.
      await run(() => command('create', { platform, displayName: candidate }, scan))
    } finally {
      creating.current = false
      requestAnimationFrame(() => {
        if (dialog.current?.open) creationName.current?.focus()
      })
    }
  }
  const areas: [Area | 'matrix', string][] = [['accounts', '经营账号'], ['matrix', '经营矩阵'], ['sessions', '平台会话'], ['sources', '采集来源']]
  const shortId = (id: string) => accounts.find(a => a.accountId === id)?.prefix ?? accountPrefix(accounts, id)
  const descriptor = (a: OperatingAccount) => a.overview?.positioning || [a.overview?.brand, a.overview?.group].filter(Boolean).join(' · ')
  function needsCode(a: OperatingAccount) {
    return ambiguous(a) && (!descriptor(a) || accounts.some(other => other.accountId !== a.accountId &&
      other.platform === a.platform && other.displayName === a.displayName && descriptor(other) === descriptor(a)))
  }
  const caption = (a: OperatingAccount) => accountLabel(a.displayName, platformName(a.platform),
    ambiguous(a) ? needsCode(a) ? shortId(a.accountId) : descriptor(a) : '')
  function remember() {
    const top = document.querySelector('.ac-center .ac-items')?.scrollTop ?? 0
    const saved = { offset, facets, query: accountSearch, filter, top, account: selectedId }
    window.history.replaceState({ ...window.history.state, smAccountPosition: saved }, '')
  }
  const connectionState = !binding ? '读取中' : binding.identityPending ? '待校验' : binding.state === 'authentication' ? '已授权'
    : binding.state === 'simulation' ? '本地演练' : binding.state === 'unbound' ? '待绑定' : '待核实'
  const verifiedTime = selected && verified[selected.accountId + ':' + selected.bindingGeneration]
  const bindingActions = <>
    {selected && selected.platform === 'wechat-oa' && <button className="sm-btn sm-btn--primary"
      onClick={() => setWechatBinding(selected)}>{selected.bound ? '重新扫码绑定' : '扫码绑定公众号'}</button>}
    {grants.length ? <div className="ac-grants">
      <label>选择已授权身份
        <select className="sm-field" value={grant} onChange={e => setGrant(e.target.value)}>
          {grants.length > 1 && <option value="">请选择本次经营的账号</option>}
          {grants.map(g => <option key={g.id} value={g.id}>{g.subject} · {g.mode === 'simulation' ? '模拟授权' : '真实认证'}</option>)}
        </select>
      </label>
      {!!binding?.excludedReasons?.length && <p>部分授权未列出。{binding.excludedReasons.join('，')}。</p>}
      {grants.filter(g => g.id === grant).map(g => <p key={g.id}>允许操作 · {actionSummary(g.actions)}</p>)}
      <button className="sm-btn sm-btn--primary" disabled={!grant} onClick={() => run(() => command('bind', { grantId: grant }))}>绑定身份</button>
    </div> : binding && <div>
      <p>{binding.catalogueAvailable ? '还没有可绑定的身份。' : '暂时无法读取授权，请刷新重试。'}
        {binding.excludedReasons?.length ? binding.excludedReasons.join('，') + '。' : ''}</p>
      {selected?.platform !== 'toutiao' && selected?.platform !== 'douyin' && <p>{selected?.platform==='wechat-oa'
        ? '可直接扫码绑定公众号，或请管理员配置登录与身份核验授权。'
        : '如需登录，请管理员开通本人身份核验与登录权限，然后刷新。'}</p>}
    </div>}
  </>
  return <section className="ac-center" aria-label="账号中心">
    <header className="ac-header">
      <h1 className="sm-mobile-title" aria-label="账号登录">账号中心</h1>
      <div className="sm-actions">
        <button className="sm-btn" aria-label={matrix ? '刷新矩阵' : '刷新经营账号'} title={matrix ? '刷新矩阵' : '刷新经营账号'} disabled={busy} onClick={() => run(async () => {
          setNoteRefresh(n => n + 1)
          await refresh()
        })}><IconRefresh size={16} /><span>刷新</span></button>
        <button className="sm-btn sm-btn--primary" aria-label="新建经营账号" disabled={!loaded || busy || !platforms.length} onClick={create}>
          <IconPlus size={16} /><span>新建账号</span>
        </button>
      </div>
    </header>
    {loaded && <div className="ac-toolbar">
      <nav className="ac-tabs" aria-label="账号管理">
        {areas.map(([key, title]) => <button key={key} aria-label={title} aria-pressed={section === key} onClick={() => changeArea(key)}>
          <span className="ac-tab-name">{title}</span><span className="ac-tab-short">{title.slice(2)}</span>
          {key === 'accounts' && <span className="ac-tab-count">{count}</span>}
        </button>)}
      </nav>
      {!!count && <div className="ac-switch">
        <span>当前经营账号</span>
        <div><select aria-label="当前经营账号" value={active} disabled={locked} onChange={e => choose(e.target.value)}>
          <option value="">未选择经营账号</option>
          {accounts.map(a => <option key={a.accountId} value={a.accountId}>
            {caption(a)}{drafts[a.accountId] && ' · 未保存'}
          </option>)}
        </select><IconChevron size={14} /></div>
      </div>}
    </div>}
    {message && <p className="ac-notice" role="status">{message}</p>}
    {!loaded && !message && <p role="status">正在读取经营账号…</p>}
    {matrix && <AccountMatrix onDirectory={() => changeArea('accounts')} refreshSignal={noteRefresh} />}
    {loaded && section === 'sources' && sources(() => changeArea('accounts'))}
    {loaded && section === 'sessions' && (selected ? <div className="ac-blank">
      <PlatformMark platform={selected.platform} />
      <h2>查看本机已有的平台会话</h2>
      <p>切换后会取消当前经营账号「{selected.displayName}」的选中状态，保留账号资料、绑定和登录记录。</p>
      <div className="sm-actions">
        <button className="sm-btn" onClick={() => { changeArea('accounts'); setPane('connection'); setDetailOpen(true) }}>管理当前账号</button>
        <button className="sm-btn sm-btn--primary" disabled={locked} onClick={() => choose('')}>切换至平台会话</button>
      </div>
    </div> : sessions(sessionTarget))}
    {loaded && section === 'accounts' && !selected && !!count && platforms.some(p => p.platform === 'wechat-oa') &&
      <button className="ac-mp-shortcut sm-btn" onClick={() => openSession('wechat-oa')}>
        <PlatformMark platform="wechat-oa" />查看本机公众号会话<IconChevron size={15} />
      </button>}
    {loaded && section === 'accounts' && (!count ? <div className="ac-blank">
      <h2>创建第一个经营账号</h2>
      <p>选好平台和账号名称，就可以整理选题、写稿和设置交稿要求。登录和授权可稍后完成。</p>
      <div className="ac-shortcuts" aria-label="选择建档平台">
        {platforms.map(p => <button key={p.platform} className="ac-shortcut" disabled={busy}
          aria-label={'新增' + p.name + '账号'} onClick={() => { setPlatform(p.platform); create() }}>
          <PlatformMark platform={p.platform} />{p.name}<IconPlus size={15}/>
        </button>)}
      </div>
      <button className="sm-btn sm-btn--ghost" onClick={() => changeArea('sessions')}>查看本机已有的平台会话</button>
    </div> : <AccountDirectory label="经营账号" searchLabel="搜索经营账号" placeholder="名称、平台或定位"
      total={count} matched={result?.total}
      pageStatus={!result && (failed === key
        ? <button className="sm-btn" onClick={() => void refresh().catch(report)}>读取失败，刷新账号列表</button>
        : <p role="status">正在读取账号列表…</p>)}
      paging={<DirectoryPaging offset={offset} total={result?.total ?? 0} onPage={setOffset} disabled={locked || !result} />}
      facetLabels={[facets.platform && platformName(facets.platform), facets.brand, facets.group]}
      extraFilters={<AccountFilters values={facets} onChange={(value) => { setFacets(value); setOffset(0) }}
        platformName={platformName} options={page?.value.options ?? { platform: [], brand: [], group: [] }} />}
      onReset={() => { setFacets(emptyFacets); setOffset(0) }}
      query={accountSearch} onQuery={(value) => { setAccountSearch(value); setOffset(0) }}
      filterLabel="筛选绑定状态" filter={filter} onFilter={(value) => { setFilter(value); setOffset(0) }}
      options={{ all: '全部状态', bound: '已绑定', unbound: '待绑定' }} disabled={locked}
      groupHeader={platformName} onCreate={(id) => { setPlatform(id); create() }}
      current={active} onChoose={choose} detailOpen={detailOpen} onBack={() => setDetailOpen(false)}
      rows={shown.map(a => ({
        id: a.accountId, title: a.displayName, platform: a.platform,
        subtitle: (a.bound ? '已绑定' : '待绑定') + (needsCode(a) ? ' · ' + shortId(a.accountId) : '') + (drafts[a.accountId] ? ' · 未保存' : ''),
        preview: [a.overview?.positioning || a.overview?.brand, a.overview?.group].filter(Boolean).join(' · '),
        status: a.accountId === selectedId ? <span className="ac-chip">当前</span> : <span className="ac-select">{selected ? '切换' : '选择'}</span>,
      }))}>
      {!selected ? <div className="ac-start">
        <h2>尚未选择经营账号</h2>
        <p>从左侧选择账号，查看最近工作、账号包和绑定权限。工作台、创作和数据查询会同步切换。</p>
        <div className="ac-title">
          <button className="sm-btn" onClick={() => changeArea('matrix')}>查看经营矩阵</button>
          <button className="sm-btn" onClick={create} disabled={locked}><IconPlus size={14}/>新建账号</button>
        </div>
        <h3>平台登录</h3>
        <p>查看本机保存的登录状态。每个经营账号仍需单独授权。</p>
        <div className="ac-shortcuts">
          {platforms.map(p => <button key={p.platform} className="ac-shortcut" onClick={() => openSession(p.platform)}>
            <PlatformMark platform={p.platform} />{p.name}<IconChevron size={15} />
          </button>)}
        </div>
      </div> : <>
        <div className="ac-title">
          <PlatformMark platform={selected.platform} />
          <div><h2>{selected.displayName}</h2>
            <p>{platformName(selected.platform)}{needsCode(selected) && ' · 编号 ' + shortId(selected.accountId)}
              {binding?.state === 'authentication' && selected.subject && ' · ' + selected.subject}</p>
            {descriptor(selected) && <p>{descriptor(selected)}</p>}</div>
          <span className={'ac-chip ' + (binding?.state === 'authentication' && !binding.identityPending ? 'ac-ok' : 'ac-warn')}>{connectionState}</span>
        </div>
        {result && !shown.some(a => a.accountId === active)&&<p className="ac-outside">当前账号不在本页。选择列表中的账号后切换。</p>}
        <AccountOverview key={selected.accountId} info={selected.overview} remember={remember}/>
        {pane === 'connection' && <AccountActivity key={selected.accountId + ':' + revision} account={selected.accountId}
          generation={selected.bindingGeneration} platform={selected.platform} remember={remember}/> }
        <nav className="ac-tabs ac-panes" aria-label="账号操作">
          {panes.map(([id, title]) => <button key={id} aria-pressed={pane === id} onClick={() => { setPane(id); setMessage('') }}>
            {title}{id === 'profile' && currentDraft && <span aria-label="未保存">•</span>}
          </button>)}
        </nav>
        {pane === 'analytics' && <section className="account-readiness" tabIndex={-1} ref={analyticsPanel}>{analytics}</section>}
        {pane === 'migration' && migration}
        {pane === 'connection' && <>
          {connection}
          <fieldset className="ac-binding" disabled={locked} aria-label="绑定授权状态">
            <div className="ac-line"><h3>身份授权</h3>
              {canVerify && <button className="sm-btn" onClick={() => run(() => command('identity'))}>检查授权</button>}
            </div>
            {binding?.state === 'authentication' && <p>{binding.identityPending
              ? '平台操作已暂停。请登录绑定的账号或点击「校验账号」，核实本人后再继续。'
              : '本机授权只说明允许的操作。请登录或校验账号，核对当前平台本人身份。'}</p>}
            {selected.bound && <dl>
              <div><dt>绑定身份</dt><dd>{selected.subject || '未记录'}</dd></div>
              <div><dt>最近检查</dt><dd><VerificationTime ts={verifiedTime} /></dd></div>
              <div><dt>授权范围</dt><dd>{actionSummary(binding?.actions ?? [])}</dd></div>
              {binding?.expires && <div><dt>授权截止</dt><dd>{localMoment(binding.expires * 1000)}</dd></div>}
              {binding && Object.entries(binding.actionExpires ?? {}).map(([action, until]) =>
                <div key={action}><dt>单项截止</dt><dd>{actionLabels[action]} · {localMoment(until * 1000)}
                  {!binding.actions.includes(action) && '（已失效）'}</dd></div>)}
            </dl>}
            {binding && binding.state !== 'authentication' && binding.state !== 'unbound' && <p>{bindingLabels[binding.state]}</p>}
            {binding && !connection && binding.state === 'authentication' && <p>当前授权缺少核验身份权限，无法读取平台会话。</p>}
            {selected.bound && <ActionChecks key={selected.accountId + ':' + revision} account={selected.accountId}
              generation={selected.bindingGeneration} platform={selected.platform}/>}
            {selected.bound ? <>
              {!!grants.length && <details key={'replace:' + selected.accountId}><summary>更换授权身份</summary>{bindingActions}</details>}
              <details className="ac-danger" key={'danger:' + selected.accountId}><summary>解除绑定</summary>
                <p>解除后，当前授权将停止使用，账号资料仍保留。</p>
                <button className="sm-btn" onClick={() => run(() => command('unbind'))}>确认解绑「{selected.displayName}」</button>
              </details>
            </> : bindingActions}
            {binding && <AccessGuide key={selected.accountId} account={selected} binding={binding} />}
          </fieldset>
        </>}
        {pane === 'profile' && <fieldset className="ac-profile" disabled={locked}>
          <p>分别保存显示名和私有资料。未保存的输入只在本页切换账号时保留。</p>
          <div className="account-edit">
            <label>显示名 <input className="sm-field" value={name} onChange={e => editDraft('name', e.target.value)} /></label>
            <button className="sm-btn" disabled={!currentDraft?.name || !name.trim() || Boolean(nameConflict)}
              onClick={() => run(() => command('edit', { displayName: name }))}>保存显示名</button>
          </div>
          {nameConflict && <p role="status">其他窗口已将显示名更新为「{selected.displayName}」，未保存的编辑仍在。
            <button className="sm-btn" onClick={() => editDraft('name')}>读回当前显示名</button></p>}
          <div className="account-edit">
            <label>账号私有资料 <textarea className="sm-field" disabled={!noteReady && !currentDraft?.note} value={note} maxLength={4000}
              onChange={e => editDraft('note', e.target.value)} /></label>
            <button className="sm-btn" disabled={!currentDraft?.note || !noteReady || Boolean(noteConflict)}
              onClick={() => run(() => command('save-note', { note }))}>保存私有资料</button>
          </div>
          {noteConflict && <p role="status">私有资料已在其他窗口更新，未保存的编辑仍在。<br />当前保存内容为「{storedNote}」。
            <button className="sm-btn" onClick={() => editDraft('note')}>读回当前私有资料</button></p>}
          <details key={selected.accountId} className="ac-identifier">
            <summary>查看账号编号</summary>
            <code>{selected.accountId}</code>
          </details>
        </fieldset>}
      </>}
    </AccountDirectory>)}
    <dialog className="account-dialog ac-new" ref={dialog} aria-label="新建经营账号" onKeyDown={cycleDialogFocus}
      onCancel={(e) => { if (busy) e.preventDefault() }}>
      <form onSubmit={(e) => {
        e.preventDefault()
        void submitCreation()
      }}>
        <h2>新建经营账号</h2>
        <p>{platform === 'wechat-oa' ? '建档后切换到新账号。仅在本机建档不会登录公众号，稍后可在「连接与授权」中扫码绑定。' : '建档后将切换到新账号。平台登录和身份授权可稍后完成。'}</p>
        <label>建档平台<select className="sm-field" disabled={busy} value={platform} onChange={e => setPlatform(e.target.value)}>
          {platforms.map(p => <option key={p.platform} value={p.platform}>{p.name}</option>)}
        </select></label>
        <label>新账号显示名<input ref={creationName} className="sm-field" disabled={busy} value={newName} maxLength={120} autoComplete="off"
          placeholder="输入账号名称" onChange={e => setNewName(e.target.value)} /></label>
        {duplicateName === JSON.stringify([platform, candidate])&&<p role="status">同平台已有同名账号。新账号将有独立的资料、授权和编号。</p>}
        {message && <p role="status">{message}</p>}
        <div className={'sm-actions' + (platform === 'wechat-oa' ? ' ac-create-wechat' : '')}>
          <button className="sm-btn" type="button" disabled={busy} onClick={() => dialog.current?.close()}>取消</button>
          <button className="sm-btn sm-btn--primary" type="submit" disabled={busy || !platform || !candidate}>
            {busy ? '正在建档…' : platform === 'wechat-oa' ? '仅在本机建档' : '建档并切换'}
          </button>
          {platform === 'wechat-oa' && <button className="sm-btn" type="button" disabled={busy || !candidate}
            onClick={() => void submitCreation(true)}>建档并扫码绑定</button>}
        </div>
      </form>
    </dialog>
    {wechatBinding && <WeChatBinding account={wechatBinding}
      onBound={(account) => {
        if (lastAccount.current?.accountId !== account.accountId) return
        setMessage(account.draftTargetsPending ? '公众号身份与原稿归属待核实，请检查授权。' : `公众号「${account.displayName}」已扫码绑定，可保存草稿。`)
        void refresh().catch(report)
      }}
      onClose={() => setWechatBinding(null)} />}
  </section>
}
