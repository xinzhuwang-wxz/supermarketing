// Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
import { nextWeek, trendFailures, editorialQueue } from './dashboardSummary'
import { openSavedIdea, trendNote } from './discovery'
import AccountMatrix from './AccountMatrix'
import ScopedAnalytics from './ScopedAnalytics'
import WechatAnalytics from './WechatAnalytics'
import { useState, useEffect, useLayoutEffect, useRef, useCallback } from 'react'
import {
  fetchTrends, fetchSchedule, onAccountDirectoryChange, fetchAccounts, fetchIdeas, onAccountSelectionChange, onAccountBindingChange,
  fetchAnalyticsPlatforms, fetchAccountAnalytics,
} from '../lib/api'
import type {
  TrendGroup, ScheduleItem, AccountItem, Idea,
  AnalyticsPlatform, AccountAnalytics,
} from '../lib/api'
import type { Page } from './Sidebar'
import { PLATFORMS } from '../lib/publicationPlatforms'
import { domains, loadInbox, rowSummary, states, taskAction, taskQueues, taskSource, taskTitle, taskNext } from '../lib/operationsInbox'
import { sameAccount } from '../lib/workspaceHome'
import { dashboardLibrary, libraryHref } from './dashboardLibrary'
import { fileSize, updated } from './libraryModel'
import ContentPanel from './ContentPanel'
import {
  IconFire, IconCalendar, IconOutputs, IconChat, IconAccounts, IconEdit,
  IconIdea, IconPublish, IconChevron,
} from './icons'

/** 大数格式化：12000 → 1.2万。 */
function fmtNum(n: number | null): string {
  if (n == null) return '—'
  const a = Math.abs(n)
  if (a >= 10000) return (n / 10000).toFixed(a >= 100000 ? 0 : 1) + '万'
  return String(n)
}
/** 增长量渲染信息：正=绿↑，负=红↓，0/缺失=不显示。 */
function growthInfo(n: number | null): { text: string; color: string } | null {
  if (n == null || n === 0) return null
  return n > 0
    ? { text: `▲+${fmtNum(n)}`, color: 'var(--trend-up)' }
    : { text: `▼${fmtNum(Math.abs(n))}`, color: 'var(--trend-down)' }
}

interface DashboardProps {
  setup?: React.ReactNode
  persona: string
  gatewayStatus: string
  apiDirect: boolean
  agentRuntime: string
  onNavigate: (page: Page) => void
  onUseTopic: (title: string, note?: string, ideaId?: string) => void
}

function platformLabel(platform: string) {
  return PLATFORMS.find(item => item.key === platform)?.label || platform
}

function originLabel(source:string){
  return source.replace(/(?:^|[ ·])(?:[a-f0-9]{32}|[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})$/i,'').trim()
}

const STATUS_LABEL: Record<string, string> = { scheduled: '待发' }
const SUMMARY_LABEL = {
  tasks: '待办', trends: '热点', schedule: '排期', outputs: '内容库文件', accounts: '账号', ideas: '选题', analytics: '创作数据平台',
}
type SummaryKey = keyof typeof SUMMARY_LABEL
type ReadState = 'loading' | 'ready' | 'error'
const INITIAL_SUMMARY_KEYS: SummaryKey[] = ['tasks', 'ideas', 'schedule']
const resources = [
  { key: 'ideas', name: '待做选题', Icon: IconIdea },
  { key: 'outputs', name: '最近内容', Icon: IconOutputs },
  { key: 'trends', name: '今日热点', Icon: IconFire },
] as const

export default function DashboardPage({ setup, persona, gatewayStatus, apiDirect, onNavigate, onUseTopic }: DashboardProps) {
  const [resource, setResource] = useState<typeof resources[number]['key']>(() =>
    history.state?.smDashboardResource === 'outputs' ? 'outputs' : 'ideas')
  const [analyticsOpen, setAnalyticsOpen] = useState(() => !!window.history.state?.smMatrix)
  const [loadedInbox, setInbox] = useState<Awaited<ReturnType<typeof loadInbox>>>()
  const inboxRequest = useRef<AbortController | null>(null)
  const [trends, setTrends] = useState<TrendGroup[]>([])
  const [allSchedule, setSchedule] = useState<ScheduleItem[]>([])
  const [library, setLibrary] = useState<Awaited<ReturnType<typeof dashboardLibrary>>>()
  const [accounts, setAccounts] = useState<AccountItem[]>([])
  const [ideas, setIdeas] = useState<Idea[]>([])
  const [summaryState, setSummaryState] = useState<Partial<Record<SummaryKey, ReadState>>>({})
  const inbox = summaryState.tasks === 'ready' ? loadedInbox : undefined
  const [legacyAnalyticsOpen, setLegacyAnalyticsOpen] = useState(false)
  // 旧平台登录会话的创作数据
  const [anaPlats, setAnaPlats] = useState<AnalyticsPlatform[]>([])
  const [anaSel, setAnaSel] = useState('')
  const [anaData, setAnaData] = useState<Record<string, AccountAnalytics | 'loading' | 'error'>>({})
  const anaPending = useRef(new Set<string>())
  const [anaErrors, setAnaErrors] = useState<Record<string, string>>({})
  const [anaWin, setAnaWin] = useState<'last' | 'day' | 'week' | 'month' | 'year'>('week')
  const aliveRef = useRef(true)
  useEffect(() => {
    aliveRef.current = true
    return () => { aliveRef.current = false }
  }, [])

  const summaryRequests = useRef<Partial<Record<SummaryKey, symbol>>>({})
  const clearLegacy = useCallback(() => {
    setLegacyAnalyticsOpen(false)
    setAnaData({})
    setAnaErrors({})
    setAnaPlats([])
    setAnaSel('')
    anaPending.current = new Set()
    summaryRequests.current.analytics = Symbol('invalidate')
    setSummaryState(state => ({ ...state, analytics: undefined }))
  }, [])
  const loadSummary = useCallback((keys: SummaryKey[], scope?: typeof loadedInbox) => {
    const launch = <T,>(key: SummaryKey, load: () => Promise<T>, apply: (value: T) => void) => {
      if (!keys.includes(key)) return
      const request = Symbol(key)
      summaryRequests.current[key] = request
      const current = () => aliveRef.current && summaryRequests.current[key] === request
      setSummaryState(state => ({ ...state, [key]: 'loading' }))
      load().then((value) => {
        if (!current()) return
        apply(value)
        setSummaryState(state => ({ ...state, [key]: 'ready' }))
      }).catch(() => {
        if (current()) setSummaryState(state => ({ ...state, [key]: 'error' }))
      })
    }
    launch('tasks', () => {
      summaryRequests.current.outputs = Symbol('invalidate')
      setLibrary(undefined)
      setSummaryState(state => ({ ...state, outputs: undefined }))
      inboxRequest.current?.abort()
      inboxRequest.current = new AbortController()
      return loadInbox(inboxRequest.current.signal)
    }, setInbox)
    launch('trends', () => fetchTrends(undefined, 6), data => setTrends(data.trends))
    launch('schedule', () => fetchSchedule(true), setSchedule)
    if (scope) launch('outputs', () => dashboardLibrary(scope), setLibrary)
    launch('accounts', fetchAccounts, setAccounts)
    launch('ideas', fetchIdeas, setIdeas)
    launch('analytics', fetchAnalyticsPlatforms, setAnaPlats)
  }, [])
  useLayoutEffect(() => {
    loadSummary(INITIAL_SUMMARY_KEYS)
    const refresh = () => {
      setInbox(undefined)
      setResource(current => current === 'outputs' ? current : 'ideas')
      setTrends([])
      summaryRequests.current.trends = Symbol('invalidate')
      clearLegacy()
      setAccounts([])
      summaryRequests.current.accounts = Symbol('invalidate')
      setSummaryState(state => ({ ...state, accounts: undefined, trends: undefined }))
      setSchedule([])
      setIdeas([])
      loadSummary(['tasks', 'schedule', 'ideas'])
    }
    const offSelect = onAccountSelectionChange(refresh)
    const offBinding = onAccountBindingChange(refresh)
    const offDirectory = onAccountDirectoryChange(refresh)
    const sessionChanged = (event: StorageEvent) => {
      // A login change in another tab invalidates legacy readings, never supplies them.
      if (event.key !== 'easel_whoami_v4' && event.key !== null) return
      clearLegacy()
      summaryRequests.current.accounts = Symbol('invalidate')
      setAccounts([])
      setSummaryState(state => ({ ...state, accounts: undefined }))
    }
    window.addEventListener('storage', sessionChanged)
    return () => {
      inboxRequest.current?.abort()
      offSelect(); offBinding(); offDirectory()
      window.removeEventListener('storage', sessionChanged)
    }
  }, [loadSummary, clearLegacy])

  useEffect(() => {
    if (resource === 'trends' && !summaryState.trends) loadSummary(['trends'])
    if ((resource === 'outputs' || analyticsOpen) && inbox && !summaryState.outputs) loadSummary(['outputs'], inbox)
    if (analyticsOpen && !summaryState.accounts) loadSummary(['accounts'])
  }, [resource, analyticsOpen, loadSummary, summaryState, inbox])

  useEffect(() => {
    if (legacyAnalyticsOpen) loadSummary(['analytics'])
  }, [legacyAnalyticsOpen, loadSummary])

  const readNotice = (key: SummaryKey) => {
    if (summaryState[key] === 'ready') return null
    if (summaryState[key] === 'error') {
      return <div className="dash-empty" role="alert">{SUMMARY_LABEL[key]}加载失败
        <button type="button" className="sm-btn sm-btn--ghost" onClick={() => loadSummary([key], inbox)}>重试</button>
      </div>
    }
    return <div className="dash-skeleton" role="status" aria-label={'正在加载' + SUMMARY_LABEL[key]} />
  }

  const runAna = (platform: string) => {
    setAnaSel(platform)
    if (anaPending.current.has(platform)) return
    const pending = anaPending.current
    pending.add(platform)
    setAnaErrors(errors => ({ ...errors, [platform]: '' }))
    setAnaData(d => ({ ...d, [platform]: 'loading' }))
    fetchAccountAnalytics(platform)
      .then((r) => {
        if (pending !== anaPending.current) return
        if (r.platform !== platform) throw Error('统计返回的平台不一致，请重新核对登录会话')
        setAnaData(d => ({ ...d, [platform]: r }))
      })
      .catch((error: unknown) => {
        if (pending !== anaPending.current) return
        const reason = error instanceof Error ? error.message : ''
        let message = '暂时无法获取平台数据，请稍后重试'
        if (/正被占用|正在使用|操作尚未结束/.test(reason)) message = '账号正在使用中，请等待当前操作结束后重试'
        else if (/已过期|已失效|登录失效/.test(reason)) message = '登录已过期，请到账号页重新登录'
        else if (/未登录|尚未登录|请先登录/.test(reason)) message = '尚未登录，请先到账号页登录'
        else if (/平台不一致/.test(reason)) message = '平台与所选账号不一致，请到账号页核对'
        else if (error instanceof TypeError || error instanceof Error && error.name === 'TimeoutError' ||
          /网络|连接中断|超时/.test(reason)) message = '连接中断，请检查网络后重试'
        setAnaErrors(errors => ({ ...errors, [platform]: message }))
        setAnaData(d => ({ ...d, [platform]: 'error' as const }))
      })
      .finally(() => pending.delete(platform))
  }

  // 本地日期（与日历页 ymd 一致）：toISOString 是 UTC，会把「今天」错判成昨天/明天
  const today = new Date()
  const todayStr = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, '0')}-${String(today.getDate()).padStart(2, '0')}`
  const currentItems = inbox?.items.filter(item => item.generation == null || item.generation === inbox.bindingGeneration) ?? []
  const ordered=taskQueues(currentItems, '', '', '').all
  const action = editorialQueue(ordered)
  const followups = ordered.filter(item=>item.kind==='feedback'&&item.target==='#/improvements/publication/'+item.id)
  const flows=ordered.filter(item=>item.kind==='flow'&&['unknown','failed','waiting','running'].includes(item.status))
  const work=[...action,...flows]
  const idle=!!inbox&&!inbox.unavailable.length&&!work.length
  const selected=inbox?.selected
  const platform=selected?platformLabel(selected.platform):''
  const showPlatform=platform&&!selected?.displayName.split(/\s*·\s*/).includes(platform)
  function sourceFeedback(idea:Idea) {
    // Older community ideas retained the original internal reference on its own line.
    // Resolve through the authorized inbox; never navigate to a URL copied from a note.
    const ref=idea.feedbackSource?.publicationId||(/社区评论/.test(idea.source||'')?
      idea.note?.trim().match(/(?:^|\n)#\/improvements\/publication\/([a-f0-9-]{32,36})$/i)?.[1]:undefined)
    return ref&&followups.find(row=>row.id===ref)
  }
  const inScope = (row: { accountId?: string; bindingGeneration?: number }) => sameAccount(row, inbox?.accountId) &&
    (row.bindingGeneration == null || row.bindingGeneration === inbox?.bindingGeneration)
  const schedule = allSchedule.filter(s => (s.kind === 'event' && !s.accountId) || inScope(s))
  const pendingPublicationCount = schedule.filter(s =>
    s.kind !== 'event' && s.status === 'scheduled' && !s.sourceBlock).length
  const upcoming = schedule
    .filter(s => s.kind === 'event' ? (s.end_date || s.date) >= todayStr
      : s.status === 'scheduled' && !s.sourceBlock)
    .sort((a, b) => (a.date + a.time).localeCompare(b.date + b.time)).slice(0, 5)
  const failures = trendFailures(trends)
  const visible = inbox && summaryState.outputs === 'ready' && library?.accountId === inbox.accountId &&
    library.bindingGeneration === inbox.bindingGeneration ? library : undefined
  const partial = inbox?.unavailable.some(key => key === 'version' || key === 'manuscript')
  const completed = currentItems.filter(item => item.status === 'done' &&
    (item.kind === 'manuscript' || item.kind === 'version'))
  const pendingIdeas = ideas.filter(i => inScope(i) && i.status === 'pending')
  const loggedIn = accounts.filter(a => a.loggedIn).length

  const stats: { label: string; value: string; page: 'ideas' | 'outputs' | 'accounts'; Icon: typeof IconChat }[] = [
    { label: '待做选题', value: String(pendingIdeas.length), page: 'ideas', Icon: IconIdea },
    { label: '可见文件', value: visible ? String(visible.count) : '—', page: 'outputs', Icon: IconOutputs },
    { label: '本机登录记录', value: `${loggedIn}/${accounts.length}`, page: 'accounts', Icon: IconAccounts },
  ]

  const resourcesPanel=(
    <section className="dash-resources" aria-label="创作素材">
      <header>
        <div role="group" aria-label="内容来源">
          {resources.map(({ key, name, Icon }) => <button className="dash-source-tab" type="button" key={key}
            aria-pressed={key === resource} onClick={() => {
              history.replaceState({ ...history.state, smDashboardResource: key }, '')
              setResource(key)
            }}>
            <Icon size={16} />{name}
          </button>)}
        </div>
        <a className="dash-more" href={'#/' + resource}>
          {resource === 'ideas' ? '选题库' : resource === 'outputs' ? '内容库' : '热点雷达'} <IconChevron size={14} />
        </a>
      </header>
      {resource === 'trends' && <>
        {!failures.length && readNotice('trends')}
        {summaryState.trends === 'ready' && trends.length === 0 && <div className="dash-empty">暂无热点，请到热点雷达查看数据源状态。</div>}
        {failures.length > 0 && <div className="dash-trend-failures">
          {failures.map(({ sources, message }) => <div key={message}>
            <p>{sources}</p><p>{message}</p>
          </div>)}
          <div className="sm-actions">
            <button className="sm-btn" type="button" disabled={summaryState.trends === 'loading'}
              onClick={() => loadSummary(['trends'])}>{summaryState.trends === 'loading' ? '重试中…' : '重试热点'}</button>
            <a className="sm-btn sm-btn--ghost" href="#/trends">查看来源 <IconChevron size={14} /></a>
          </div>
        </div>}
        {trends.filter(group => !group.error || group.items.length > 0).map(g => (
          <div key={g.platform} className="dash-trend-group">
            <div className="dash-trend-plat">{g.label}{g.stale ? ' · 上次获取，待更新' : ''}</div>
            {g.ok && g.items.length === 0 && <div className="dash-empty">采集成功，暂无热点</div>}
            {g.items.slice(0, 3).map((it, i) => (
              <div key={i} className="dash-trend-line">
                <span>{it.title}</span>
                <button type="button" className="sm-btn sm-btn--ghost dash-send" aria-label={'向 Agent 询问 ' + it.title}
                  onClick={() => onUseTopic(it.title, trendNote(g, it, i))}><IconChat size={15} />询问 Agent</button>
              </div>
            ))}
          </div>
        ))}
      </>}
      {resource === 'ideas' && <>
        {readNotice('ideas')}
        {!inbox && summaryState.ideas === 'ready' && readNotice('tasks')}
        {summaryState.ideas === 'ready' && inbox && pendingIdeas.length === 0 && <div className="dash-empty">暂无待做选题，可从今日热点或已有内容开始
          <button type="button" className="sm-btn sm-btn--ghost" onClick={()=>onNavigate('ideas')}>从选题开始写稿 <IconChevron size={14}/></button>
        </div>}
        {pendingIdeas.slice(0, 5).map((it) => {
          const source=originLabel(it.source||'')
          const feedback=sourceFeedback(it)
          return <div key={it.id} className="dash-idea-line">
            <div className="dash-idea-copy">
              <button type="button" className="dash-idea-open" onClick={()=>openSavedIdea(it.id)}
                aria-label={'打开选题 '+it.title}>{it.title}</button>
              <div>{source&&<small>{source}</small>}
                {feedback&&<a href={feedback.target}>查看原反馈</a>}
                {it.campaignId&&<a href={'#/ideas/campaign/'+it.campaignId+(it.workId?'/'+it.workId:'')}>关联活动</a>}
              </div>
            </div>
            <button type="button" className="sm-btn sm-btn--ghost dash-send" aria-label={'向 Agent 询问 ' + it.title}
              onClick={() => onUseTopic(it.title, it.note, it.id)}><IconChat size={15} />询问 Agent</button>
          </div>
        })}
      </>}
      {resource === 'outputs' && (!inbox ? readNotice('tasks') : <>
        {inbox.accountId && <>
          <h3 className="dash-library-title">本账号已完成作品{!partial && ' · ' + completed.length}</h3>
          {partial ? <p role="status">部分作品记录暂时无法读取</p> :
            !completed.length && <p className="dash-empty">本账号暂无已完成作品</p>}
          {completed.slice(0, 6).map(item => <a key={item.kind + item.id} href={taskAction(item)} className="dash-queue-row">
            <span className="dash-queue-copy"><strong>{item.title}</strong>
              <small>{platformLabel(item.platform) || domains[item.kind]} · {item.result}</small>
            </span><IconChevron size={15} />
          </a>)}
        </>}
        <h3 className="dash-library-title">{inbox.accountId ? '当前账号可见文件（含共用文件）' : '工作区最近文件'}</h3>
        {readNotice('outputs')}
        {visible && !visible.count && <div className="dash-empty">内容库暂无可见文件</div>}
        {visible?.recent.map(file => <a key={file.path} className="dash-queue-row" href={libraryHref(file.path)}>
          <span className="dash-queue-copy"><strong>{file.name}</strong>
            <small>{[file.path.split('/').at(-2), fileSize(file.size), updated(file.mtime)].filter(Boolean).join(' · ')}</small>
          </span><IconChevron size={15} />
        </a>)}
        {!inbox.accountId && !!visible?.projects.length && <>
          <h3 className="dash-library-title">工作区项目</h3>
          {visible.projects.map(g => <a key={g.path} className="dash-output" href={libraryHref(g.path)}>
            <span className="dash-output-name">{g.meta?.title || g.name}</span>
            <span className="badge">{g.meta?.platform || (g.type === 'dir' ? (g.fileCount ?? 0) + ' 文件' : '单文件')}</span>
          </a>)}
        </>}
      </>)}
      {((resource === 'ideas' && pendingIdeas.length > 0) || (resource === 'trends' && trends.some(group => group.items.length))) &&
          <footer>询问时会发送选题与备注。当前画像
            <button className="dash-more" onClick={() => onNavigate('profile')}>{persona || '通用模式'} <IconChevron size={14} /></button>
          </footer>}
    </section>
  )
  return (
    <div className="page-scroll dash-page">
      <header className="dash-hero">
        <div>
          <h2 className="page-title">{selected?.displayName||'创作与排期'}</h2>
          <div className="dash-context">
            {showPlatform&&<span>{platform}</span>}
            <time dateTime={todayStr}>{new Intl.DateTimeFormat('zh-CN', {
              month: 'long', day: 'numeric', weekday: 'long',
            }).format(today)}</time>
            {inbox?.accountId&&<a className="dash-more" href="#/accounts">管理账号 <IconChevron size={14}/></a>}
          </div>
        </div>
        <div className="sm-actions">
          <a className="sm-btn" href="#/ideas"><IconIdea size={16} />选题库</a>
          <a href="#/manuscripts" className="sm-btn sm-btn--primary"><IconPublish size={16} />稿件工作室</a>
        </div>
      </header>
      {setup}
      {gatewayStatus === 'disconnected' && !setup && <p className="dash-service" role="status">
        {apiDirect ? '对话服务暂未连接，请检查模型配置' : '对话服务暂未连接，请在设置中检查连接'}
      </p>}
      <section className="dash-priority" aria-label="创作与排期">
        <section className="dash-work-panel" aria-labelledby="dash-review">
          <header className="dash-section-head">
            <h2 id="dash-review"><IconEdit size={18} />{idle?'开始创作':'继续创作'} {inbox && !inbox.unavailable.length && !idle&&<small>{work.length}</small>}</h2>
            <button type="button" className="dash-more" onClick={() => onNavigate('tasks')}>全部任务 <IconChevron size={14} /></button>
          </header>
          {readNotice('tasks')}
          {!!inbox?.unavailable.length && <p className="dash-empty" role="status">
            {inbox.unavailable.map(kind => domains[kind]).join('、')}暂时无法读取
            <button type="button" className="sm-btn sm-btn--ghost" onClick={() => loadSummary(['tasks'])}>重试</button>
          </p>}
          {idle&&resourcesPanel}
          {work.slice(0, 5).map(task => (
            <a className="dash-queue-row" key={task.kind + task.id} href={taskAction(task)}>
              <span className="dash-queue-copy">
                <strong>{taskTitle(task)}</strong>
                <small>{taskSource(task) || platformLabel(task.platform) || domains[task.kind]}
                  {/^[1-9]\d*$/.test(task.revision) && ' · v' + task.revision} · {rowSummary(task).result || states[task.status]}</small>
              </span>
              <span className="dash-queue-end" data-state={task.status}>
                {task.status === 'unknown' ? states[task.status] : taskNext(task)} <IconChevron size={15} />
              </span>
            </a>
          ))}
        </section>
        <section className="dash-work-panel" aria-labelledby="dash-schedule">
          <header className="dash-section-head">
            <h2 id="dash-schedule"><IconCalendar size={18} />发布与活动
              {inbox && summaryState.schedule === 'ready' && <small>{pendingPublicationCount} 待发</small>}
            </h2>
            <button type="button" className="dash-more" onClick={() => onNavigate('calendar')}>查看日历 <IconChevron size={14} /></button>
          </header>
          {readNotice('schedule')}
          {summaryState.schedule === 'ready' && !inbox && <p className="dash-empty">{summaryState.tasks === 'error' ? '未能核对经营账号，请重试待办' : '正在确认经营账号…'}</p>}
          {summaryState.schedule === 'ready' && inbox && !upcoming.length && <div className="dash-plan">
            <nav className="dash-week" aria-label="未来七天">
              {nextWeek(today).map(day => <a key={day.stamp} href={'#/calendar/day/' + day.stamp}
                aria-label={`查看${day.month}月${day.date}日安排`} aria-current={day.stamp === todayStr ? 'date' : undefined}>
                <span>{day.label}</span><time dateTime={day.stamp}>{day.date}</time>
              </a>)}
            </nav>
            <h3>还没有待发布的排期</h3>
            <p>选择日期查看安排，或从已审稿件开始排期。</p>
            <div className="sm-actions">
              <a href={'#/calendar/day/' + todayStr} className="sm-btn">查看今天</a>
              <a href="#/manuscripts" className="sm-btn sm-btn--ghost">选择稿件 <IconChevron size={14} /></a>
            </div>
          </div>}
          {inbox && upcoming.map(s => (
            <a key={s.id} className="dash-queue-row" href={`#/calendar/day/${s.date.replaceAll('/', '-')}`}>
              <time dateTime={s.date} className="dash-queue-date">{s.date.slice(5)}{s.time && <small>{s.time}</small>}</time>
              <span className="dash-queue-copy">
                <strong>{s.title}</strong>
                <small>{s.kind === 'event' ? '活动' : STATUS_LABEL[s.status]}{s.platform && ' · ' + platformLabel(s.platform)}</small>
              </span>
              {s.kind !== 'event' && s.date < todayStr && <span className="dash-late">已逾期</span>}
            </a>
          ))}
        </section>
      </section>

      {!idle&&resourcesPanel}
      {!!followups.length&&<section className="dash-feedback" aria-label="近期作品反馈">
        <header className="dash-section-head">
          <h2>作品反馈 <small>{followups.length}</small></h2>
          <a className="dash-more" href="#/improvements">方法改进 <IconChevron size={14}/></a>
        </header>
        {followups.slice(0,4).map(item=><a key={item.id} className="dash-queue-row" href={item.target}>
          <span className="dash-queue-copy"><strong>{item.title}</strong>
            <small>{[platformLabel(item.platform),rowSummary(item).state,rowSummary(item).result].filter(Boolean).join(' · ')}</small>
          </span>
          <span className="dash-queue-end">查看原反馈 <IconChevron size={15}/></span>
        </a>)}
      </section>}
      <details className="dash-admin" open={analyticsOpen} onToggle={(event) => {
        if (event.target !== event.currentTarget) return
        setAnalyticsOpen(event.currentTarget.open)
        if (!event.currentTarget.open) clearLegacy()
      }}>
        <summary>账号与数据</summary>
        {analyticsOpen && <>
          <div className="dash-stats">
            {stats.map(s => (
              <button key={s.label} type="button" className="dash-stat" onClick={() => onNavigate(s.page)}>
                <span className="dash-stat-ic"><s.Icon size={16} /></span>
                <span className="dash-stat-meta">
                  <span className="dash-stat-label">{s.label}</span>
                  <span className="dash-stat-val">{summaryState[s.page] === 'ready' && (s.page !== 'ideas' || inbox) ? s.value : '—'}</span>
                  {s.page === 'accounts' && <small>查看各平台核验状态</small>}
                </span>
              </button>
            ))}
          </div>
          {summaryState.accounts === 'error' && readNotice('accounts')}
          {summaryState.outputs === 'error' && resource !== 'outputs' && readNotice('outputs')}
          <AccountMatrix />
          <ContentPanel className="dash-card dash-card-wide" label="创作数据" header={<div className="dash-card-head">
            <span><IconAccounts size={16} /> 创作数据</span>
          </div>}>
            {inbox ? <ScopedAnalytics key={inbox.accountId + ':' + inbox.bindingGeneration} /> : readNotice('tasks')}
            <details open={legacyAnalyticsOpen} onToggle={(event) => {
              if (event.target !== event.currentTarget) return
              if (event.currentTarget.open) setLegacyAnalyticsOpen(true)
              else clearLegacy()
            }}>
              <summary>原平台账号统计</summary>
              {legacyAnalyticsOpen && (
                <section aria-label="原平台账号统计">
                  <p>按本机平台登录会话单独读取。点击平台后才联网获取，不计入经营账号统计。</p>
                  {anaSel && anaData[anaSel] && anaData[anaSel] !== 'loading' && (
                    <button className="dash-more" onClick={() => runAna(anaSel)}>刷新 →</button>
                  )}
                  {(() => {
                    const logged = anaPlats.filter(p => p.loggedIn)
                    if (summaryState.analytics !== 'ready') return readNotice('analytics')
                    if (anaPlats.length === 0) return <div className="dash-empty">暂无支持创作数据的平台</div>
                    if (logged.length === 0) {
                      return (
                        <button type="button" className="dash-more" onClick={() => onNavigate('accounts')}>
                          暂无本机登录记录，去账号中心核对平台登录身份
                        </button>
                      )
                    }
                    const d = anaSel ? anaData[anaSel] : undefined
                    const WIN: [typeof anaWin, string][] = [
                      ['last', '较上次'], ['day', '较昨日'], ['week', '较上周'], ['month', '较上月'], ['year', '较去年'],
                    ]
                    return (
                      <>
                        <div className="ana-plats">
                          {logged.map(p => (
                            <button key={p.platform} className={`chip ${anaSel === p.platform ? 'active' : ''}`}
                              onClick={() => runAna(p.platform)}>{p.name}</button>
                          ))}
                        </div>
                        {!d && <div className="dash-empty">请选择要读取的本机平台会话</div>}
                        <button type="button" className="dash-more" onClick={() => onNavigate('accounts')}>去账号中心核对平台登录身份</button>
                        {d === 'loading' && (
                          <div className="loading" style={{ padding: '28px 0' }}><div className="spinner" />正在核对登录账号并读取数据…</div>
                        )}
                        {d === 'error' && (
                          <div className="dash-empty" role="alert" style={{ color: 'var(--red)' }}>
                            {anaErrors[anaSel] || '暂时无法获取平台数据，请稍后重试'}
                            <button type="button" className="sm-btn sm-btn--ghost" onClick={() => runAna(anaSel)}>重新读取</button>
                          </div>
                        )}
                        {d && d !== 'loading' && d !== 'error' && (!d.loggedIn ? (
                          <button type="button" className="dash-more" onClick={() => onNavigate('accounts')}>
                            登录已过期，请到账号页重新登录
                          </button>
                        ) : anaSel === 'wechat-oa' ? <WechatAnalytics data={d} /> : (
                          <div className="ana-body">
                            {d.warning && <div className="dash-empty" role="status" style={{ gridColumn: '1 / -1' }}>{d.warning}</div>}
                            {/* 概览 + 增长对比 */}
                            <div className="ana-col ana-col-main">
                              <div className="ana-id">{d.nickname ? `@${d.nickname}` : d.name}</div>
                              <div className="ana-overview">
                                {([['粉丝', 'followers'], ['获赞', 'likes'], ['关注', 'following']] as const).map(([label, key]) => {
                                  const w = d.growth?.[anaWin] ?? null
                                  const g = w ? growthInfo(w[key as 'followers' | 'likes']) : null
                                  return (
                                    <div key={key} className="ana-stat">
                                      <div className="ana-stat-val">{fmtNum(d[key])}</div>
                                      <div className="ana-stat-label">{label}</div>
                                      {g ? <div className="ana-stat-delta" style={{ color: g.color }}>{g.text}</div>
                                        : <div className="ana-stat-delta ana-muted">—</div>}
                                    </div>
                                  )
                                })}
                              </div>
                              <div className="ana-wins">
                                {WIN.map(([k, lab]) => (
                                  <button key={k} className={`ana-win ${anaWin === k ? 'on' : ''}`}
                                    onClick={() => setAnaWin(k)}>{lab}</button>
                                ))}
                              </div>
                              <div className="ana-wins-note">
                                {d.growth?.[anaWin]?.since_days != null
                                  ? `对比 ${d.growth[anaWin]!.since_days} 天前的数据`
                                  : '还没有该时段的历史数据'}
                              </div>
                            </div>

                            {/* 近7日平台指标 + 环比 */}
                            <div className="ana-col ana-col-metrics">
                              <div className="ana-sub">近 7 日 · 环比</div>
                              {(d.metrics ?? []).length === 0 ? (
                                <div className="dash-empty">该平台未提供近 7 日指标</div>
                              ) : (
                                <div className="ana-metrics">
                                  {(d.metrics ?? []).map((m) => {
                                    const vs = m.vs ?? ''
                                    const up = vs.startsWith('+')
                                    const has = vs && vs !== '-'
                                    return (
                                      <div key={m.label} className="ana-metric">
                                        <div className="ana-metric-val">{m.value}</div>
                                        <div className="ana-metric-label">{m.label}</div>
                                        {has && <div className="ana-metric-vs" style={{ color: up ? 'var(--trend-up)' : 'var(--trend-down)' }}>环比{vs}</div>}
                                      </div>
                                    )
                                  })}
                                </div>
                              )}
                            </div>

                            {/* 最新笔记（可点进原文） */}
                            <div className="ana-col ana-col-notes">
                              <div className="ana-sub">最新笔记</div>
                              {(d.notes ?? []).length === 0 ? (
                                <div className="dash-empty">该账号暂无可读取的已发布笔记</div>
                              ) : (
                                <div className="ana-notes">
                                  {(d.notes ?? []).slice(0, 6).map((n, i) => (
                                    <a key={i} className="ana-note" href={n.url} target="_blank" rel="noreferrer" title={n.title}>
                                      {n.cover
                                        ? <img className="ana-note-cover" src={n.cover} alt="" referrerPolicy="no-referrer" />
                                        : <span className="ana-note-cover ana-note-cover-ph">📝</span>}
                                      <span className="ana-note-main">
                                        <span className="ana-note-title">{n.title || '(无标题)'}</span>
                                        {n.stat && <span className="ana-note-stat">{n.stat}</span>}
                                      </span>
                                      <span className="ana-note-go">↗</span>
                                    </a>
                                  ))}
                                </div>
                              )}
                            </div>
                          </div>
                        ))}
                      </>
                    )
                  })()}
                </section>
              )}
            </details>
          </ContentPanel>
        </>}
      </details>
    </div>
  )
}
