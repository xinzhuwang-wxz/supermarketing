import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { onAccountSelectionChange, onAccountBindingChange, onAccountDirectoryChange, request } from '../lib/api'
import type { CalendarTarget } from '../lib/calendarNavigation'
import type { AnalyticsScope } from './AnalyticsReadiness'
import { accountLabel, accountPrefix } from './workspaceNavigation'
import { PlatformMark } from './AccountDirectory'
import ChannelOperations from './ChannelOperations'
import WeChatDraftHistory from './WeChatDraftHistory'
import { type OperationHistory, matchingHistory } from './channelHistory'
import './ChannelCapabilities.css'

const STATUS = {
  local: '仅本地',
  authentication: '已获授权',
  simulation: '仅离线模拟',
  unavailable: '当前不可用',
  expired: '授权已过期',
  unbound: '未绑定',
  unsupported: '不支持',
  operation_required: '暂无发布记录',
}

const GRANT = {
  valid: '授权有效',
  expired: '授权已过期',
  unbound: '未绑定',
  unavailable: '授权不可用',
}

const GRANTED_ACTION = {
  identity: '身份读取',
  publish: '仅可模拟提交',
  collect: '账号统计读取',
  draft_create: '创建公众号草稿',
  draft_read: '读回公众号草稿',
  browser_draft: '公众号网页存稿',
  browser_draft_read: '公众号原草稿只读核实',
}

// Translate only known service-generated capability notes. Keep new restrictions verbatim.
const guidance = new Map([
  ['绑定代次已变更，请刷新经营账号','账号已重新绑定，请刷新账号信息。'],
  ['绑定代次已变更，原操作已拒绝','账号已重新绑定，本次操作未获准。请核对账号和授权。'],
  ['当前绑定代次缺少有效的公众号登录资料','请重新登录当前绑定的公众号。'],
  ['绑定写权与单次外部回复批准','账号回复权限和本次回复的单独审批'],
  ['本机快照的账号、代次、外部身份及观察时间','本地记录中的账号、绑定状态、平台身份和统计时间'],
  ['账号页可读取该代本地模拟统计快照；作品及平台反馈读回待核验','账号页显示本次绑定的演练统计，真实作品和反馈仍需核实。'],

  ['当前代次的身份读取授权','当前账号的身份读取授权'],
  ['可按作品使用人工路径','选中作品后即可人工处理'],
  ['本地 ZIP、清单与 SHA-256','本机交接包、文件清单与校验值'],
  ['以包内冻结版本为准','以打包时的版本为准'],
  ['绑定草稿写权与逐版本批准','存稿授权及当前版本的审批'],
  ['草稿 ID 与平台后台读回；模拟使用离线回执','核对平台草稿编号和草稿箱。演练仅查看模拟结果'],
  ['绑定写权、逐动作与逐版本批准及预算','发布授权、当前版本与操作的单独审批、预算'],
  ['原意图、原操作 ID 与渠道回执；模拟使用离线回执','核对提交内容、发布编号与平台结果。演练仅查看模拟结果'],
  ['当前经营账号持有已存原操作','当前账号已有发布记录'],
  ['发布中心或日历的原操作与回执；网络效果由平台证据另行核验','发布中心与日历只显示已有记录。是否公开需到平台核实'],
  ['限原操作，授权失效或改绑后仍可核查','授权失效或改绑后仍可核对已有记录'],
  ['原评论 ID、回复版本、平台回执与读回','原评论编号、回复版本和平台显示的回复'],
  ['可按原操作只读核实同一公众号的草稿去向','可以核实本公众号已保存的草稿去向'],
  ['可在内容日历核查原操作','在内容日历查看排期结果'],
  ['可在发布中心核查原操作','在发布中心查看提交结果'],
  ['可在发布中心和内容日历核查原操作','在发布中心和内容日历查看提交结果'],
  ['选择持有原操作的经营账号','请切换到提交稿件的经营账号'],
  ['审核本版后导出人工包，提交后凭原回执核对结果。','审核通过后导出交接包，手动发布后核对平台结果。'],
  ['核对登录主体、素材和本次审批，提交结果以回执为准。','核对登录账号、素材和本次审批，提交后查看平台结果。'],
  ['逐版审批并核对草稿回执，公开发表另行确认。','每版都需审批。请先核对草稿是否保存，再确认是否公开。'],
  ['当前写入目标有待核查操作','本账号有待确认的提交，请先核对发布记录'],
  ['本机已核对公众号草稿创建和读取授权。执行仍须通过作品与审批检查，平台结果以回执和读回为准',
    '已核对公众号的存稿和读取授权。作品仍需审核，提交后请核对草稿箱。'],
  ['发布中心原操作、平台作品编号和公开状态回读','发布记录、作品编号和平台公开状态'],
  ['浏览器存稿查发布中心原操作与草稿编号；日历存稿查排期回执及读回','网页存稿请查发布记录与草稿编号，定时存稿请查排期结果与草稿箱'],
  ['当前实例的发布写权限受限，请核对恢复状态','当前工作区已暂停发布，请核对恢复状态'],
  ['暂时无法核对发布写权限，请稍后重试。','暂时无法确认发布权限，请稍后重试。'],
  ['此实例的发布写权限已封存或转移。请在当前经营实例操作。','发布权限已封存或转移，请在接管的工作区继续。'],
  ['仅发布中心本次具名提交，内容日历不执行此真实动作','仅限本次指定账号提交，日历不会自动发布'],
  ['具名提交待确认','发布账号待确认'],
  ['本地模拟快照','演练数据'],
  ['仅核对本代模拟统计，实绩另行取证。','仅显示当前绑定的演练数据，实际效果请另行核实。'],
])
function channelNote(value: string | undefined) {
  const suffix='。到采集来源核对本代授权。'
  if (value?.endsWith(suffix)) return value.slice(0,-suffix.length)+'。请到采集来源核对当前账号授权。'
  return value && (guidance.get(value) ?? value)
}
function actionName(action: Action) {
  return action.id==='reconcile'?'查询发布记录':action.id==='manual_export'?'导出交接包':action.label
}

type Action = {
  id: string
  label: string
  status: keyof typeof STATUS
  reason: string
  calendarStatus?: keyof typeof STATUS
  calendarReason?: string
  browserStatus?: keyof typeof STATUS
  browserReason?: string
  requires: string
  evidence: string
  window: string
}

const paths = [
  ['research', '研究', '采集来源', '#/accounts'],
  ['create', '制作', '稿件工作室', '#/manuscripts'],
  ['publish', '发布', '审核交付', '#/manuscripts'],
  ['feedback', '反馈', '作品复盘', '#/improvements'],
] as const
type WorkPaths = Record<typeof paths[number][0], { status: string; next: string }>

type Row = OperationHistory & {
  workPaths?: WorkPaths
  binding: { accountId: string; displayName: string; subject: string | null; bindingGeneration: number } | null
  active: boolean
  browserReadStatus?: 'authentication' | 'unavailable'
  browserReadReason?: string
  grantStatus: keyof typeof GRANT
  mode: 'authentication' | 'simulation' | null
  grantedActions: (keyof typeof GRANTED_ACTION)[]
  grantExpiresAt: string | null
  identityCheckedAt: string | null
  actions: Action[]
}

type Matrix = {
  platforms: { platform: string; name: string; bindings: Row[] }[]
  recoveryReadOnlyReason?: string
}

function time(value: string) {
  return new Date(value).toLocaleString('zh-CN', { timeZoneName: 'short' })
}

type ChannelNavigation = {
  mode: 'manual' | 'automated'
  onCalendar: (target?: CalendarTarget) => void
  onAccounts: (target: AnalyticsScope) => void
}

const filters = {
  '': '全部状态',
  pending: '发布待确认',
  blocked: '缺少条件',
  ...STATUS,
}

type Filter = { platform: string; action: string; status: string; lookup: string }
const initial: Filter = { platform: '', action: '', status: '', lookup: '' }

function keepFilters({ platform, action, status }: Filter): Filter {
  return { platform, action, status, lookup: '' }
}

type ChannelPosition = {
  filter: Filter
  top: number
  owner: string
  jump: string
  history: boolean
}

function scopeKey(row: Row) {
  return row.active && row.binding ? row.binding.accountId + ':' + row.binding.bindingGeneration : ''
}

function restorePosition(body: HTMLDivElement, saved: ChannelPosition) {
  const account = body.querySelector<HTMLDetailsElement>('.channel-binding[data-channel-owner]:not([data-channel-owner=""])')
  if (!account || !saved.owner || account.dataset.channelOwner !== saved.owner) return
  account.open = true
  const records = account.querySelector<HTMLDetailsElement>('.channel-originals')
  if (records && saved.history) records.open = true
  return Array.from(account.querySelectorAll<HTMLElement>('[data-channel-jump]'))
    .find(element => element.dataset.channelJump === saved.jump)
}

function available(action: Action) {
  return ['local', 'authentication', 'simulation'].includes(action.status)
}

function directory(matrix: Matrix, filter: Filter, returning?: string) {
  const terms = filter.lookup.toLowerCase().trim().split(/\s+/).filter(Boolean)
  return matrix.platforms.flatMap(({ platform, name, bindings }) => {
    if (filter.platform && platform !== filter.platform) return []
    const accounts = bindings.flatMap(row => row.binding ? [row.binding] : [])
    return bindings.flatMap((row) => {
      const { binding, active } = row
      const duplicate = binding && accounts.some(other =>
        other.accountId !== binding.accountId && other.displayName === binding.displayName)
      const label = accountLabel(binding?.displayName ?? '尚无经营账号', name,
        duplicate ? accountPrefix(accounts, binding.accountId) : '')
      const fields = [label, platform, binding?.accountId, binding?.subject, GRANT[row.grantStatus]]
      if (row.workPaths) {
        for (const [key, name] of paths) fields.push(name, row.workPaths[key].status, row.workPaths[key].next)
      }
      const operationTerms = terms.filter(term => !fields.some(field => field?.toLowerCase().includes(term)))
      const result = matchingHistory(row, operationTerms, filter.status === 'pending', returning)
      if (!result) return []
      const matches = row.actions.filter((action) => {
        if (filter.action && action.id !== filter.action) return false
        if (filter.status === 'blocked') return ['expired', 'unavailable', 'unbound'].includes(action.status)
        return !filter.status || filter.status === 'pending' || action.status === filter.status
      })
      if (!matches.length) return []
      const priority = active ? 0 : !binding ? 3 : row.grantStatus !== 'valid' ? 1 : 2
      return [{ platform, row, label, matches, ...result, priority, showRecords: operationTerms.length > 0 || Boolean(returning) }]
    })
  }).sort((a, b) => a.priority - b.priority)
}

type Entry = ReturnType<typeof directory>[number]

function canReadDrafts(row: Row) {
  return row.active && row.mode === 'authentication' && row.grantStatus === 'valid' &&
    row.grantedActions.some(action => action === 'browser_draft_read' || action === 'browser_draft')
}

function summary({ row, matches }: Entry) {
  if (!row.binding) return '先到账号页添加经营账号'
  if (matches.length === 1) {
    const action = matches[0]
    return actionName(action) + ' · ' + (available(action) ? STATUS[action.status] : channelNote(action.reason) || STATUS[action.status])
  }
  const allowed = matches.filter(available).filter(action => action.id !== 'reconcile')
  const remote = allowed.filter(action => action.status !== 'local')
  if (canReadDrafts(row) && row.browserReadStatus === 'authentication' && !remote.some(action => action.id === 'draft')) {
    return '可核实原草稿 · 未开放存稿'
  }
  if (remote.length === 1 && remote[0].id === 'identity') return '可核对身份，发布权限需另查'
  if (remote.length) return remote.map(action => action.id === 'collect' ? '账号统计' : actionName(action)).join('、')
  if (allowed.length) return '本地可用 · ' + allowed.map(action => actionName(action)).join('、')
  return '待核对 · ' + matches.map(action => actionName(action)).join('、')
}

function Binding({ entry, filtered, onCalendar, onAccounts, onSelect, onAutomated, mode: publishMode, returning, resume }: {
  entry: Entry
  returning?: string
  resume?: string
  filtered: boolean
  onSelect: (account: string) => void
  onAutomated?: () => void
} & ChannelNavigation) {
  const { row, label, matches, platform, history } = entry
  const { binding, active } = row
  const pending = entry.pending
  const workPaths = row.workPaths
  const morePending = (row.publicationCount ?? 0) > (row.publications?.length ?? 0)
  const count = history.publications.length + history.originalOperations.length
  const draft = matches.find(action => action.id === 'draft')
  const calendarDraft = !pending && draft && (draft.calendarStatus ? draft.calendarStatus === 'authentication' : available(draft))
  const browserDraft = !pending && draft?.browserStatus === 'authentication'
  const submit = matches.some(action => action.id === 'submit' && action.status === 'authentication')
  const mode = row.mode === 'authentication' ? '本机记录' : row.mode === 'simulation' ? '仅离线模拟' : ''
  const status = [mode, GRANT[row.grantStatus]].filter(Boolean).join(' · ')
  const compact = binding && !filtered && !active && row.grantStatus === 'unbound'
  const grants = row.grantedActions.map(action =>
    row.mode === 'authentication' && action === 'publish' ? '以此抖音账号提交'
      : row.mode === 'simulation' && action === 'collect' ? '演练统计' : GRANTED_ACTION[action])
  return <details className="channel-binding channel-platform" data-platform={platform} data-channel-owner={scopeKey(row)} name="channel-account" open={Boolean(returning)}>
    <summary>
      <PlatformMark platform={platform} />
      <span className="channel-name"><strong>{label}</strong>
        {active && <span className="channel-active">当前经营账号</span>}
        {pending > 0 && <span className="channel-warning">{morePending && '至少 '}{pending} 笔待核查</span>}
        {!pending && count > 0 && <span className="channel-brief">发布记录 {count} 条</span>}
      </span>
      {!compact && <span className="channel-brief">{summary(entry)}</span>}
      {binding && <span className={row.grantStatus !== 'valid' ? 'channel-warning' : 'channel-state'}>{status}</span>}
    </summary>
    {compact && <p className="channel-brief">{summary(entry)}</p>}
    <div className="channel-capability-controls">
      {!binding ? <a className="sm-btn" href="#/accounts">到账号页添加账号</a>
        : !active ? <button className="sm-btn" type="button" onClick={() => onSelect(binding.accountId)}>切换为当前经营账号</button>
          : <>
            {row.grantStatus !== 'valid' && <a className="sm-btn" data-channel-jump="accounts" href="#/accounts">到账号页核对授权</a>}
            <button type="button" data-channel-jump="calendar" className="sm-btn" onClick={() => onCalendar()}>
              {history.originalOperations.length ? '到内容日历核查' : calendarDraft ? '到内容日历检查排期' : '打开内容日历'}
            </button>
            <button type="button" data-channel-jump="analytics" className="sm-btn" onClick={() => onAccounts({
              accountId: binding.accountId, bindingGeneration: binding.bindingGeneration,
            })}>到账号页核查读取条件</button>
            {browserDraft && <a className="sm-btn" data-channel-jump="manuscripts" href="#/manuscripts">到稿件核对公众号草稿</a>}
            {submit && !pending && onAutomated && <button type="button" className="sm-btn" onClick={onAutomated}>核对自动发布条件</button>}
          </>}
    </div>
    {workPaths && <section className="channel-paths" aria-label={label + '的工作条件'}>
      {paths.map(([key, name, link, href]) => {
        const path = workPaths[key]
        const hold = key === 'publish' && pending > 0
        const account = key === 'publish' && !row.actions.some(action => action.id === 'manual_export' && available(action))
        return <div key={key} data-path={key}>
          <details>
            <summary><strong>{name}</strong>{hold ? '先确认发布结果' : channelNote(path.status)}</summary>
            <p>{hold ? '请先查看下方发布记录，确认平台是否已受理，勿重复提交。' : channelNote(path.next)}</p>
            {binding && <p>{key === 'research' ? '采集用途' : '经营账号'} · {binding.displayName}
              {key === 'feedback' && ' · ' + GRANT[row.grantStatus]}</p>}
          </details>
          {active && !hold && <a data-channel-jump={'work-' + key} href={account ? '#/accounts' : href}>
            {account ? '核对用途' : link}
          </a>}
        </div>
      })}
    </section>}
    {binding && active && <ChannelOperations resume={resume} history={history} mode={publishMode} showRecords={entry.showRecords}
      platform={platform} binding={binding} onCalendar={onCalendar} />}
    {binding && <details className="channel-access">
      <summary>账号身份与授权范围</summary>
      <dl className="channel-binding-meta">
        <div><dt>绑定身份</dt><dd>{binding.subject ?? '未绑定'}</dd></div>
        <div><dt>授权范围</dt><dd>{grants.join('、') || '暂无有效授权'}</dd></div>
        {row.browserReadReason && <div><dt>草稿去向</dt><dd>{channelNote(row.browserReadReason)}</dd></div>}
        <div><dt>授权到期</dt><dd>{row.grantExpiresAt ? time(row.grantExpiresAt) : '—'}</dd></div>
        <div><dt>上次核对身份</dt><dd>{row.identityCheckedAt ? time(row.identityCheckedAt) : '暂无记录'}</dd></div>
      </dl>
    </details>}
    <div className="channel-actions" role="region" aria-label={label + '的渠道动作'}>
      {matches.map(action => <details key={action.id} data-action={action.id} open={filtered && matches.length === 1}>
        <summary>{actionName(action)}<span data-state={action.status}>{STATUS[action.status]}</span></summary>
        {action.browserStatus && action.calendarStatus ? <>
          <p>公众号网页 · {STATUS[action.browserStatus]}　{channelNote(action.browserReason)}</p>
          <p>内容日历 · {STATUS[action.calendarStatus]}　{channelNote(action.calendarReason)}</p>
        </> : <p>{channelNote(action.reason)}</p>}
        <dl>{[['前置授权与条件', action.requires], ['核查来源', action.evidence], ['适用窗口', action.window]].map(([name, value]) =>
          <div key={name}><dt>{name}</dt><dd>{channelNote(value)}</dd></div>)}</dl>
      </details>)}
    </div>
  </details>
}

export default function ChannelCapabilities({ onManual, onRefresh, onCalendar, onAccounts, onAutomated, mode }: {
  onManual: () => void
  onAutomated?: () => void
  onRefresh: () => void
} & ChannelNavigation) {
  const panel = useRef<HTMLDetailsElement>(null)
  const dialog = useRef<HTMLDialogElement>(null)
  const scroll = useRef<HTMLDivElement>(null)
  const [position] = useState<ChannelPosition | undefined>(() => window.history.state?.channelPosition)
  const resume = useRef(position)
  const restoreTop = useRef<number | null>(position?.top ?? null)
  const [returning, setReturning] = useState<string | undefined>(() =>
    /[?]operation=([a-f0-9]{32})$/.exec(window.location.hash)?.[1] ?? window.history.state?.channelOperation)
  const [shown, setShown] = useState(Boolean(returning || position))
  const [filter, setFilter] = useState(() => position ? keepFilters(position.filter) : initial)
  const [retry, setRetry] = useState(0)
  const [matrix, setMatrix] = useState<Matrix | null>(null)
  const [error, setError] = useState('')
  const [historyScope, setHistoryScope] = useState<string>()
  const historyButton = useRef<HTMLButtonElement>(null)
  const [selecting, setSelecting] = useState(false)
  const pending = useRef<AbortController | null>(null)
  const clearMatrix = useCallback(() => {
    if (panel.current?.open && scroll.current?.querySelector('.channel-binding')) {
      restoreTop.current = scroll.current.scrollTop
    }
    pending.current?.abort()
    setMatrix(null)
    setError('')
    setRetry(value => value + 1)
  }, [])
  useLayoutEffect(() => {
    if (!matrix || !scroll.current || restoreTop.current === null) return
    const body = scroll.current
    const saved = resume.current
    resume.current = undefined
    let focus: HTMLElement | undefined
    if (saved) {
      focus = restorePosition(body, saved)
      const { channelPosition: _saved, channelOperation: _operation, ...rest } = window.history.state ?? {}
      window.history.replaceState(rest, '')
    }
    body.scrollTop = restoreTop.current
    restoreTop.current = null
    focus?.focus({ preventScroll: true })
    focus?.scrollIntoView({ block: 'nearest' })
  }, [matrix])
  useEffect(() => {
    if (!shown || selecting) return
    const controller = new AbortController()
    pending.current = controller
    request<Matrix>('/api/channel-capabilities', { signal: controller.signal, cache: 'no-store' })
      .then((value) => { if (!controller.signal.aborted) setMatrix(value) })
      .catch(() => { if (!controller.signal.aborted) setError('暂时无法读取渠道条件，请刷新授权状态') })
    return () => controller.abort()
  }, [shown, retry, selecting])
  useEffect(() => {
    if (!shown) return
    const resetAccount = () => {
      resume.current = undefined
      setHistoryScope(undefined)
      setFilter(keepFilters)
      clearMatrix()
    }
    const stopBindingListener = onAccountBindingChange(resetAccount)
    const stopDirectory = onAccountDirectoryChange(clearMatrix)
    const stopSelection = onAccountSelectionChange(resetAccount)
    const modal = dialog.current
    modal?.showModal()
    if (scroll.current) scroll.current.scrollTop = 0
    window.addEventListener('focus', clearMatrix)
    return () => {
      stopBindingListener()
      stopDirectory()
      stopSelection()
      modal?.close()
      window.removeEventListener('focus', clearMatrix)
    }
  }, [shown, clearMatrix])

  async function select(account: string) {
    setSelecting(true)
    setFilter(keepFilters)
    clearMatrix()
    try {
      await request('/api/operating-accounts/' + account + '/select', { method: 'POST' })
    } catch {
      setError('未能确认切换结果，请核对刷新后的当前经营账号')
    } finally {
      setSelecting(false)
    }
  }
  function close() {
    dialog.current?.close()
    if (panel.current) {
      panel.current.open = false
      panel.current.querySelector('summary')?.focus()
    }
  }
  const wechatRow = matrix?.platforms.find(row => row.platform === 'wechat-oa')?.bindings.find(canReadDrafts)
  const wechat = wechatRow?.binding
  const currentScope = wechat ? wechat.accountId + ':' + wechat.bindingGeneration : undefined
  const inHistory = Boolean(wechat && wechatRow?.browserReadStatus !== 'unavailable' && historyScope === currentScope)
  function back() {
    setHistoryScope(undefined)
    requestAnimationFrame(() => historyButton.current?.focus())
  }
  const entries = matrix ? directory(matrix, filter, returning) : []
  const actions = new Map(matrix?.platforms.flatMap(platform =>
    platform.bindings.flatMap(row => row.actions.map(action => [action.id, actionName(action)] as const))))
  const filtered = Boolean(returning) || Object.values(filter).some(Boolean)
  function clearReturn() {
    setReturning(undefined)
    const { channelOperation: _previous, ...rest } = window.history.state ?? {}
    window.history.replaceState(rest, '', window.location.hash.split('?')[0])
  }
  return <details ref={panel} open={shown} name="publication-tools" className="channel-capabilities" onToggle={(event) => {
    if (!event.currentTarget.open) {
      setHistoryScope(undefined)
      setFilter(keepFilters)
      restoreTop.current = null
      if (returning) clearReturn()
      clearMatrix()
    }
    setShown(event.currentTarget.open)
  }}>
    <summary aria-haspopup="dialog">渠道条件</summary>
    <dialog ref={dialog} className="channel-dialog" aria-labelledby="channel-title"
      onKeyDown={(event) => {
        if (event.key === 'Escape') event.stopPropagation()
      }}
      onCancel={(event) => {
        event.preventDefault()
        if (inHistory) back()
        else close()
      }}
      onClick={(event) => {
        if (event.target !== event.currentTarget) return
        const bounds = event.currentTarget.getBoundingClientRect()
        if (event.clientX < bounds.left || event.clientX > bounds.right ||
            event.clientY < bounds.top || event.clientY > bounds.bottom) close()
      }}>
      <div className="channel-heading">
        <h3 id="channel-title">{inHistory ? '草稿去向' : '平台与账号授权'}</h3>
        {!inHistory && <button type="button" className="sm-btn sm-btn--ghost" disabled={selecting}
          onClick={() => { clearMatrix(); onRefresh() }}>刷新授权状态</button>}
        <button type="button" className="sm-btn" onClick={close}>关闭</button>
      </div>
      <div ref={scroll} className="channel-capability-body pc-expand" onClickCapture={(event) => {
        if (event.metaKey || event.ctrlKey || event.shiftKey || !(event.target instanceof Element)) return
        const jump = event.target.closest<HTMLElement>('[data-channel-jump]')?.dataset.channelJump
        const account = event.target.closest<HTMLElement>('.channel-binding')
        const owner = account?.dataset.channelOwner
        if (!jump || !owner || !account) return
        const channelPosition: ChannelPosition = {
          filter: keepFilters(filter), top: event.currentTarget.scrollTop, owner, jump,
          history: Boolean(account.querySelector('.channel-originals[open]')),
        }
        window.history.replaceState({ ...window.history.state, channelPosition }, '')
      }}>
        {wechat && inHistory ? <WeChatDraftHistory key={currentScope}
          accountId={wechat.accountId} displayName={wechat.displayName} bindingGeneration={wechat.bindingGeneration}
          onBack={back}/> : <>
          {mode !== 'manual' && <button type="button" className="sm-btn" disabled={selecting}
            onClick={() => { close(); onManual() }}>打开人工审核发布</button>}
          {wechat && <div className="channel-report">
            <span>当前公众号 · {wechat.displayName}<br />可核对本号重新绑定前后的草稿</span>
            {wechatRow?.browserReadStatus === 'unavailable' ? <>
              <span className="channel-warning">草稿去向 · {channelNote(wechatRow.browserReadReason)}</span>
              <a className="sm-btn" href="#/accounts">核对公众号登录</a>
            </> : <button type="button" ref={historyButton} className="sm-btn" onClick={() => setHistoryScope(currentScope)}>草稿去向</button>}
          </div>}
          {error && <p role="alert">{error}</p>}
          {!error && !matrix && <p role="status">{selecting ? '正在切换经营账号…' : '正在核对平台授权…'}</p>}
          {matrix && <>
            {returning ? <div className="channel-report">
              <span role="status">{entries.length ? '已找到这条发布记录' : '当前账号下找不到这条发布记录，请核对发布账号'}</span>
              <button className="sm-btn sm-btn--ghost" type="button" onClick={clearReturn}>查看全部渠道</button>
            </div> : <>
              <div className="channel-filters">
                <select className="sm-field" aria-label="核对平台" value={filter.platform} onChange={e => setFilter({ ...filter, platform: e.target.value })}>
                  <option value="">全部平台</option>
                  {matrix.platforms.map(row => <option key={row.platform} value={row.platform}>{row.name}</option>)}
                </select>
                <select className="sm-field" aria-label="筛选渠道动作" value={filter.action} onChange={e => setFilter({ ...filter, action: e.target.value })}>
                  <option value="">全部动作</option>
                  {Array.from(actions, ([key, label]) => <option key={key} value={key}>{label}</option>)}
                </select>
                <select className="sm-field" aria-label="筛选动作状态" value={filter.status} onChange={e => setFilter({ ...filter, status: e.target.value })}>
                  {Object.entries(filters).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
                </select>
                <input className="sm-field" type="search" aria-label="查找平台账号" value={filter.lookup}
                  onChange={e => setFilter({ ...filter, lookup: e.target.value })} placeholder="账号、用途、稿件或编号"/>
              </div>
              <div className="channel-report">
                <span role="status">{entries.length ? entries.length + ' 项 · 发布记录仅限当前账号' : '没有匹配的账号'}</span>
                {filtered && <button type="button" className="sm-btn sm-btn--ghost" onClick={() => setFilter(initial)}>清空筛选</button>}
              </div>
            </>}
            {matrix.recoveryReadOnlyReason && <p className="channel-warning">已暂停平台提交，可查回发布记录</p>}
            {entries.map(entry => <Binding key={entry.platform + ':' + entry.row.binding?.accountId + ':' + entry.row.binding?.bindingGeneration}
              entry={entry} mode={mode}
              resume={position?.owner === scopeKey(entry.row) ? position.jump : undefined} returning={returning} filtered={filtered}
              onCalendar={onCalendar} onAccounts={onAccounts} onSelect={select}
              onAutomated={onAutomated && !matrix.recoveryReadOnlyReason ? () => { close(); onAutomated() } : undefined} />)}
          </>}
        </>}
      </div>
    </dialog>
  </details>
}
