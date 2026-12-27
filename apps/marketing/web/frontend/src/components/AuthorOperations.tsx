import { scalarText } from '../lib/inputText'
import { useCallback, useEffect, useRef, useState } from 'react'
import { onAccountBindingChange, onAccountSelectionChange, createIdea, createSchedule, fetchPublishMedia, fetchSchedule, fetchTrends, request } from '../lib/api'
import type { OutputNode, ScheduleItem, TrendGroup } from '../lib/api'
import type { OperatingAccount } from './OperatingAccounts'
import { channels, type Channel } from '../lib/manuscripts'
import { PLATFORMS } from '../lib/publicationPlatforms'
import { accountChoices } from './accountChoices'
import { adaptPreview } from '../lib/manuscriptAdaptation'
import type { GenerationResult } from '../lib/generationContract'
import RequirementsCheck from './RequirementsCheck'
import AuthorImages from './AuthorImages'
import AuthorProducts from './AuthorProducts'
import AuthorVoice from './AuthorVoice'
import PublishMediaPicker from './PublishMediaPicker'
import './AuthorOperations.css'

const labels = Object.fromEntries(PLATFORMS.map(p => [p.key, p.label]))
const panels = ['概览', '日常托管', '热点选题', '单篇创作', '活动策划', '提醒加热', '创作配置'] as const
type Panel = typeof panels[number]
type Seed = GenerationResult & {
  sourceGenerationId?: string
  accountId?: string
  platform?: string
  tags?: string
  metadata?: Record<string, unknown>
  title: string
  body: string
  media?: string[]
}
type Props = { persona: string; onCompose: (seed: Seed) => void }
type Settings = {
  accountType: '' | 'personal' | 'business'
  homepage: string
  poiId: string
  revision: number
  bindingGeneration: number
  wordLimit: number
  facts: string
  voice: string
  reference: string
  examples: string
  product: string
  poi: string
  instruction: string
  reviewer: string
  keywords: string
  media: string[]
  mediaTags: Record<string, string>
  rotate: boolean
  enabled: boolean
  monitor: boolean
  reminders: boolean
  interval: number
  start: string
  publication: string
  span: number
}
type Run = {
  day: string
  subject: string
  state: string
  note: string
  operationId: string
  bindingGeneration: number | null
  manuscriptId: string | null
}
type TrendMatch = {
  platform: string
  id: string
  title: string
  stars: number
  reasons: string[]
  hot: string
  url: string
  detail: string
  published_at: string | null
  stale: boolean
  eligible: boolean
  duplicate: boolean
}
type Stats = { enabled: boolean; note: string; lastSuccess: number }
type Profile = { stats: Stats; profile: Settings; runs: Run[]; busy: boolean; profilePaused: boolean }
type Directory = { accounts: OperatingAccount[]; active: string | null }
type Metrics = {
  accountId: string
  generation: number
  source: string
  current: {
    followers?: number
    likes?: number
    posts?: number
    observedAt: string
  }
}
const api = '/api/author-operations/'
const directoryPath = '/api/operating-accounts'
const jsonBody = (value: unknown, method = 'POST') => ({
  method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(value),
})
const errorText = (e: unknown) => e instanceof Error ? e.message : '操作失败，请稍后重试'
const today = () => new Date().toLocaleDateString('sv-SE', { timeZone: 'Asia/Shanghai' })

/** The panel is lazy so opening the editor alone never fetches trends or generates a draft. */
export default function AuthorOperations(props: Props) {
  const [opened, setOpened] = useState(false)
  return <details className="author-ops" onToggle={(event) => { if (event.currentTarget.open) setOpened(true) }}>
    <summary>账号运营 <span>托管、热点、活动与写作偏好</span></summary>
    {opened && <Operations {...props} />}
  </details>
}

function Operations(props: Props) {
  const [directory, setDirectory] = useState<Directory>()
  const [selected, setSelected] = useState('')
  const [newName, setNewName] = useState('')
  const [platform, setPlatform] = useState('xiaohongshu')
  const [error, setError] = useState('')
  const [adding, setAdding] = useState(false)
  const [dirty, setDirty] = useState(false)
  const [reload, setReload] = useState(0)
  const [items, setItems] = useState<ScheduleItem[]>([])
  const [calendarIssue, setCalendarIssue] = useState('')
  const loadCalendar = useCallback(() => {
    let active = true
    fetchSchedule(true).then((rows) => { if (active) { setItems(rows); setCalendarIssue('') } })
      .catch((e) => { if (active) setCalendarIssue(errorText(e)) })
    return () => { active = false }
  }, [])
  useEffect(loadCalendar, [loadCalendar, reload])
  useEffect(() => {
    let active = true
    request<Directory>(directoryPath).then((data) => {
      if (!active) return
      const accounts = data.accounts.filter(a => Object.hasOwn(labels, a.platform))
      setDirectory({ ...data, accounts })
      setSelected(last => accounts.find(a => a.accountId === last)?.accountId ||
        accounts.find(a => a.accountId === data.active)?.accountId || accounts[0]?.accountId || '')
      setError('')
    }).catch((e) => { if (active) setError(errorText(e)) })
    return () => { active = false }
  }, [reload])
  useEffect(() => {
    const reloadSelection = () => {
      setDirectory(last => last && { ...last, active: null })
      setSelected('')
      setItems([])
      setDirty(false)
      setReload(value => value + 1)
    }
    const stopSelection = onAccountSelectionChange(reloadSelection)
    const stopBinding = onAccountBindingChange((id) => { if (id === selected) reloadSelection() })
    return () => {
      stopSelection()
      stopBinding()
    }
  }, [selected])
  const account = directory?.accounts.find(a => a.accountId === selected)
  const switchTo = (id: string) => {
    if (id === selected || (dirty && !window.confirm('切换账号会放弃尚未保存的配置，继续吗？'))) return
    setDirty(false); setSelected(id)
  }
  async function addAccount() {
    if (dirty) { setError('请先保存当前账号的配置'); return }
    setAdding(true)
    try {
      const created = await request<OperatingAccount>(directoryPath + '/commands', jsonBody({
        action: 'create', commandId: crypto.randomUUID(), platform, displayName: newName.trim(),
      }))
      window.dispatchEvent(new Event('manuscripts-changed')); setSelected(created.accountId); setNewName(''); setReload(value => value + 1)
    } catch (e) { setError(errorText(e)) } finally { setAdding(false) }
  }
  return <div className="ao-content">
    <div className="ao-line">
      <label>经营账号
        <select className="field" value={selected} onChange={e => switchTo(e.target.value)}>
          {!account && <option value="">{directory ? '先添加创作账号' : '正在读取…'}</option>}
          {accountChoices(directory?.accounts ?? []).map(({ account:a, label }) => <option key={a.accountId} value={a.accountId}>
            {label}
          </option>)}
        </select>
      </label>
      {account && directory?.active !== selected && <button className="btn btn-sm btn-primary" disabled={adding}
        onClick={async () => {
          setAdding(true)
          try { await request(directoryPath + '/' + selected + '/select', { method: 'POST' }) }
          catch (e) { setError(errorText(e)) } finally { setAdding(false) }
        }}>选中此经营账号</button>}
      <button className="btn btn-sm" onClick={() => setReload(value => value + 1)}>刷新账号与日历</button>
      <details className="ao-add" open={directory?.accounts.length === 0 || undefined}>
        <summary>添加账号</summary>
        <div className="ao-line">
          <select className="field" aria-label="新账号平台" value={platform} onChange={e => setPlatform(e.target.value)}>
            {Object.entries(labels).map(([key, value]) => <option key={key} value={key}>{value}</option>)}
          </select>
          <input className="field" aria-label="账号昵称" value={newName} placeholder="账号昵称" maxLength={120} onChange={e => setNewName(e.target.value)} />
          <button className="btn btn-sm" disabled={!newName.trim() || adding} onClick={addAccount}>创建本地账号</button>
        </div>
        <p>账号用于区分配置与稿件。如需平台授权，请前往账号管理。</p>
      </details>
    </div>
    {error && <p role="alert">{error}</p>}
    {calendarIssue && <p role="alert">日历读取失败，统计暂不可用。{calendarIssue}</p>}
    {account && directory?.active !== selected && <p>选中经营账号后可查看和修改本号的托管设置与生成记录。</p>}
    {account && directory?.active === selected && <AccountPanel key={selected + ':' + account.bindingGeneration} {...props} account={account} directory={directory}
      items={items} calendarReady={!calendarIssue} onSwitch={switchTo} dirty={dirty} setDirty={setDirty}
      refresh={() => setReload(value => value + 1)} />}
  </div>
}

function AccountPanel({ account, directory, items, calendarReady, onSwitch, dirty, setDirty, refresh, persona, onCompose }: Props & {
  account: OperatingAccount
  directory: Directory
  items: ScheduleItem[]
  calendarReady: boolean
  onSwitch: (id: string) => void
  dirty: boolean
  setDirty: (dirty: boolean) => void
  refresh: () => void
}) {
  const key = account.accountId
  const [tab, setTab] = useState<Panel>('概览')
  const [config, setConfig] = useState<Settings>()
  const [runs, setRuns] = useState<Run[]>([])
  const [running, setRunning] = useState(false)
  const [busy, setBusy] = useState('')
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  const [files, setFiles] = useState<OutputNode[]>()
  const [groups, setGroups] = useState<TrendGroup[]>([])
  const [ranked, setRanked] = useState<TrendMatch[]>([])
  const [scoredFor, setScoredFor] = useState('')
  const [strongOnly, setStrongOnly] = useState(false)
  const [selectedTrend, setSelectedTrend] = useState<TrendMatch>()
  const [topics, setTopics] = useState<Partial<Record<Panel, string>>>({})
  const topic = topics[tab] ?? ''
  const setTopic = (value: string) => setTopics(old => ({ ...old, [tab]: value }))
  const [date, setDate] = useState(today)
  const [end, setEnd] = useState('')
  const [time, setTime] = useState('18:00')
  const [draft, setDraft] = useState<Seed>()
  const [stats, setStats] = useState<Stats>()
  type Readiness = { accountId: string; generation: number; status: string; mode: string; reason: string }
  const [snapshot, setSnapshot] = useState<{ owner: Directory; metrics?: Metrics | null; readiness?: Readiness; statsError?: string }>()
  const { metrics, readiness, statsError } = snapshot?.owner === directory ? snapshot : {}
  const metricRequest = useRef(0)
  const own = items.filter(item => item.accountId === key)
  const published = own.filter(item => item.status === 'published' && item.url)
  const [workId, setWorkId] = useState('')
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 60000)
    return () => window.clearInterval(timer)
  }, [])
  const reminders = own.filter(i => i.kind === 'event' && i.event_type === '发布后提醒' &&
    Date.parse(i.date + 'T' + (i.time || '00:00') + ':00+08:00') <= now && i.date === today())
  const work = published.find(item => item.id === workId)
  const isActive = directory.active === key
  const generation = 'bindingGeneration=' + account.bindingGeneration
  const [profilePaused, setProfilePaused] = useState(false)
  useEffect(() => {
    let live = true
    request<Profile>(api + key + '?' + generation).then((result) => {
      if (live) { setProfilePaused(result.profilePaused); setConfig(result.profile); setTime(result.profile.publication); setStats(result.stats); setRuns(result.runs); setRunning(result.busy); setError('') }
    }).catch((e) => { if (live) setError(errorText(e)) })
    return () => { live = false }
  }, [key, retry, generation])
  useEffect(() => {
    if (busy || (!running && tab !== '日常托管' && !stats?.enabled)) return
    let live = true
    let polling = false
    const timer = window.setInterval(() => {
      if (polling) return
      polling = true
      request<Profile>(api + key + '?' + generation).then((result) => {
        if (!live) return
        setRuns(result.runs); setRunning(result.busy); setStats(result.stats)
        if (running && !result.busy) {
          setMessage('任务结束，请核对下方记录。已生成的稿件可在原稿库中查看。')
          window.dispatchEvent(new Event('manuscripts-changed'))
        }
      }).catch((e) => { if (live) setError(errorText(e)) })
        .finally(() => { polling = false })
    }, running ? 2500 : 30000)
    return () => { live = false; window.clearInterval(timer) }
  }, [key, running, tab, stats?.enabled, generation, busy])
  useEffect(() => {
    if (!isActive || !account.bound) return
    const pending = metricRequest
    const sequence = ++pending.current
    const current = (value: Metrics | Readiness) => value.accountId === key && value.generation === account.bindingGeneration
    const url = directoryPath + '/' + key + '/analytics-'
    const query = '?generation=' + account.bindingGeneration
    Promise.allSettled([request<Readiness>(url + 'readiness' + query), request<Metrics | null>(url + 'history' + query)])
      .then(([check, history]) => {
        if (metricRequest.current !== sequence) return
        const readiness = check.status === 'fulfilled' ? check.value : undefined
        const metrics = history.status === 'fulfilled' ? history.value : undefined
        if ((readiness && !current(readiness)) || (metrics && !current(metrics))) {
          setSnapshot({ owner: directory, statsError: '统计与本号绑定不一致，请刷新账号。' })
          return
        }
        setSnapshot({ owner: directory, readiness, metrics, statsError: check.status === 'rejected'
          ? errorText(check.reason) : history.status === 'rejected' ? errorText(history.reason) : '' })
      }).catch((error) => {
        if (sequence === pending.current) setSnapshot({ owner: directory, statsError: errorText(error) })
      })
    return () => { pending.current++ }
  }, [isActive, account.bound, key, account.bindingGeneration, directory])
  async function action(label: string, work: () => Promise<void>) {
    setBusy(label); setError(''); setMessage('')
    try { await work() } catch (e) { setError(errorText(e)) } finally { setBusy('') }
  }
  if (!config) return error ? <p role="alert">{error} <button className="btn btn-sm" onClick={() => setRetry(v => v + 1)}>重新读取</button></p>
    : <p role="status">正在读取创作配置…</p>
  const update = (patch: Partial<Settings>) => {
    setConfig(previous => previous && { ...previous, ...patch })
    setDirty(true)
    setMessage('')
  }
  const format = channels[account.platform as Channel].formats[0]
  const wordMax = account.platform === 'douyin' ? 600 : PLATFORMS.find(p => p.key === account.platform)!.bodyLimit
  const canGenerate = !!(config.facts.trim() || config.product.trim() || config.instruction.trim())
  const persist = async () => {
    if (config.homepage?.trim()) {
      try {
        const url = new URL(config.homepage.trim())
        if (!['https:', 'http:'].includes(url.protocol) || url.username || url.password) throw Error()
      } catch { throw Error('请填写完整的 http 或 https 账号主页地址') }
    }
    if (!config.start || !config.publication) throw Error('请在日常托管中填写创作时间和建议发布时间')
    if (config.enabled && !canGenerate) throw Error('请先填写创作要求、店铺事实或商品')
    if (config.monitor && !(config.keywords.trim() || config.facts.trim() || config.product.trim())) {
      throw Error('请先填写监测关键词、店铺事实或商品资料')
    }
    if (config.wordLimit && (!Number.isInteger(config.wordLimit) || config.wordLimit < 1 || config.wordLimit > wordMax)) {
      throw Error('请填写 1 至 ' + wordMax + ' 的整数，或清空以跟随平台')
    }
    const saved = await request<Settings>(api + key, jsonBody(config, 'PUT'))
    setConfig(saved); setProfilePaused(false); setDirty(false); setMessage('已保存本账号的创作配置。')
    return saved
  }
  const generate = async (days: number) => {
    const current = dirty ? await persist() : config
    await request(api + key + '/generate?days=' + days + '&' + generation + '&revision=' + current.revision, { method: 'POST' })
    setRunning(true); setMessage('任务已提交。可关闭面板，服务运行期间会继续生成。')
  }
  const field = (name: 'facts' | 'product' | 'poi' | 'instruction' | 'reviewer' | 'keywords',
    label: string, placeholder: string, rows = 1, maxLength = 2000) =>
    <label>{label}<textarea className="field" rows={rows} value={config[name]} maxLength={maxLength}
      placeholder={placeholder} onChange={event => update({ [name]: event.target.value })} /></label>
  const check = (name: 'enabled' | 'monitor' | 'reminders' | 'rotate', label: string) =>
    <label className="ao-check"><input type="checkbox" checked={config[name]} onChange={e => update({ [name]: e.target.checked })} />{label}</label>
  const compose = async () => {
    if (!isActive) throw Error('请先选中当前经营账号，再使用该账号的写作资料')
    if (!date || !time || (tab === '活动策划' && end && end < date)) throw Error('请检查发布日期、时间和活动结束日期')
    if (dirty) await persist()
    const campaign = tab === '活动策划'
    const brief = [topic, campaign ? '活动日期 ' + date + ' 至 ' + (end || date) + '。请写一篇可直接审阅的活动招募稿。' : '',
      config.facts, config.product, config.instruction].filter(Boolean).join('\n')
    const media = config.rotate ? (await request<{ media: string[] }>(api + key + '/select-media?bindingGeneration=' + account.bindingGeneration, jsonBody({ topic: topic.slice(0, 12000) }))).media : config.media
    const result = await adaptPreview({
      accountId: key, bindingGeneration: account.bindingGeneration, platform: account.platform, mode: campaign ? 'skill' : 'rewrite',
      style: config.wordLimit ? '正文控制在' + config.wordLimit + '字以内' : '',
      skill: campaign ? 'skill-campaign-planner' : '', title: topic.slice(0, 80), body: brief, media, persona,
      format,
    })
    const warnings = [config.reviewer && '审核负责人：' + config.reviewer,
      (config.poi || config.poiId) && '请在官方后台核对地点及挂载权限：' + [config.poi, config.poiId].filter(Boolean).join(' · '),
      config.product && '商品资料仅用于创作，尚未挂载商品。'].filter(Boolean)
    setDraft({ title: result.title, body: result.body, media: result.media, tags: result.tags, accountId: key, platform: account.platform,
      sourceGenerationId: result.generationOperationId, generationContract: result.generationContract,
      generationReport: result.generationReport,
      metadata: { date, time, poi: config.poi, poiId: config.poiId,
        ...(tab === '热点选题' && selectedTrend ? {
          trend: { ...selectedTrend, source: selectedTrend.platform },
        } : {}),
        reviewer: config.reviewer, topic, warnings, activityEnd: campaign ? end || date : undefined } })
  }
  const addEvent = async (heat: boolean) => {
    const title = heat ? '发布后加热 · ' + work?.title : topic.trim()
    const note = heat ? [work?.url, config.reviewer, topic || '核对作品反馈，决定是否分享至社群。'].filter(Boolean).join('\n') : config.instruction
    if (own.some(i => i.kind === 'event' && i.title === title && i.date === date && i.time === time && i.note === note && i.end_date === (heat ? date : end || date))) {
      setMessage('日历已有相同安排，无需重复添加。'); return
    }
    await createSchedule({ accountId: key, title, note, date, end_date: heat ? date : end || date, time,
      platform: labels[account.platform], kind: 'event', status: 'idea', event_type: heat ? '发布后提醒' : '平台活动', source: 'manual' })
    refresh(); setMessage('已写入内容日历。仅本机提醒，不会发送群消息。')
  }
  const scoreContext = JSON.stringify([config.keywords, config.revision])
  const visibleTrends = strongOnly ? ranked.filter(item => item.eligible) : ranked
  const scoreTrends = async (sources: TrendGroup[]) => {
    const items = sources.flatMap(group => group.items.map(item => ({
      id: item.id.slice(0,512), platform: group.platform, title: item.title, hot: item.hot || item.heat.text,
      url: item.url, published_at: item.published_at, stale: group.stale || group.status !== 'fresh',
    })))
    if (!items.length) { setRanked([]); return }
    const matches: TrendMatch[] = []
    for (let i = 0; i < items.length; i += 500) {
      const result = await request<{ items: TrendMatch[] }>(api + key + '/match-trends?' + generation,
        jsonBody({ keywords: config.keywords, items: items.slice(i,i+500) }))
      matches.push(...result.items)
    }
    setRanked(matches.sort((a,b) => Number(b.eligible) - Number(a.eligible) || b.stars - a.stars))
    setScoredFor(scoreContext)
    setStrongOnly(false)
    setSelectedTrend(previous => previous && matches.find(item =>
      previous.platform === item.platform && previous.id === item.id && previous.title === item.title))
  }
  const selectTrend = (item: TrendMatch) => {
    setSelectedTrend(item)
    setTopic(item.title)
    setDraft(undefined)
  }
  const productProps = { accountId: key, platform: account.platform, product: config.product,
    media: config.media, mediaTags: config.mediaTags, onChange: update }
  const dates = <div className="ao-line">
    <label>日期<input className="field" type="date" value={date} onChange={e => setDate(e.target.value)} /></label>
    {tab === '活动策划' && <label>结束日期<input className="field" type="date" min={date} value={end} onChange={e => setEnd(e.target.value)} /></label>}
    <label>时间<input className="field" type="time" value={time} onChange={e => setTime(e.target.value)} /></label>
  </div>
  return <div className="ao-layout">
    <label className="ao-compact">运营功能
      <select className="field" value={tab} onChange={(e)=>{
        setTab(e.target.value as typeof tab); setMessage(''); setError('')
      }}>
        {panels.map(label=><option key={label} value={label}>{label}
          {((label==='日常托管'&&config.enabled)||(label==='热点选题'&&config.monitor)||
            (label==='提醒加热'&&config.reminders))&&' · '+(dirty?'待保存':'已启用')}
        </option>)}
      </select>
    </label>
    <nav aria-label="账号运营功能">{panels.map(label => <button key={label} aria-pressed={tab === label}
      onClick={() => { setTab(label); setMessage(''); setError('') }}>{label}
      {((label === '日常托管' && config.enabled) || (label === '热点选题' && config.monitor) || (label === '提醒加热' && config.reminders)) &&
        <small>{dirty ? '待保存' : '已启用'}</small>}
    </button>)}</nav>
    <div className="ao-detail">
      <fieldset disabled={!!busy}>
        {tab === '概览' && <>
          <details className="ao-directory"><summary>各账号的日历进度 · {directory.accounts.length} 个账号</summary>
            <div className="ao-cards">{directory.accounts.map((a) => {
              const rows = items.filter(i => i.accountId === a.accountId && i.kind !== 'event')
              return <button key={a.accountId} aria-pressed={key === a.accountId} onClick={() => onSwitch(a.accountId)}>
                <small>{labels[a.platform]} · {a.bound ? '已绑定' : '未绑定'}</small><strong>{a.displayName}</strong>
                {calendarReady ? <span>草稿 {rows.filter(i => i.status === 'draft').length} · 待发 {rows.filter(i => i.status === 'scheduled').length} · 已发 {rows.filter(i => i.status === 'published').length}</span> : '日历不可用'}
              </button>
            })}</div></details>
          <div className="ao-line">
            <strong>{account.displayName}</strong>
            <span>{config.accountType === 'business' ? '企业号' : config.accountType === 'personal' ? '个人号' : '未设置账号类型'} · 人工确认发布</span>
            {config.homepage && !dirty && /^https?:\/\//i.test(config.homepage) &&
              <a href={config.homepage} target="_blank" rel="noreferrer">查看账号主页 ↗</a>}
          </div>
          <dl className="ao-totals">
            {([['draft','草稿'],['scheduled','待发'],['published','已发']] as const).map(([status,label])=>
              <div key={status}><dt>{label}</dt>
                <dd>{calendarReady?own.filter(i=>i.kind!=='event'&&i.status===status).length:'暂无数据'}</dd>
              </div>)}
          </dl>
          <p>{!account.bound?'尚未连接平台账号，以上为日历记录。':!isActive?'请先选中该账号，再读取统计。':
            snapshot?.owner!==directory?'正在读取本号统计…':statsError||(!metrics&&'暂无平台统计。')}</p>
          {isActive&&account.bound&&metrics&&<>
            <p>{readiness?.mode==='simulation'?'演练数据':'账号统计'} · {new Date(metrics.current.observedAt).toLocaleString('zh-CN')}</p>
            <dl className="ao-totals">
              <div><dt>粉丝</dt><dd>{metrics.current.followers??'暂无数据'}</dd></div>
              <div><dt>获赞</dt><dd>{metrics.current.likes??'暂无数据'}</dd></div>
              <div><dt>作品</dt><dd>{metrics.current.posts??'暂无数据'}</dd></div>
            </dl>
          </>}
          {account.bound && isActive && <button className="btn btn-sm" disabled={snapshot?.owner !== directory} onClick={() => action('采集统计', async () => {
            const sequence = ++metricRequest.current
            const result = await request<Metrics>(directoryPath + '/' + key + '/analytics?generation=' + account.bindingGeneration)
            if (sequence !== metricRequest.current) return
            if (result.accountId !== key || result.generation !== account.bindingGeneration) throw Error('统计与当前账号或绑定不符')
            setSnapshot({ owner: directory, readiness, metrics: result })
          })}>更新本账号统计</button>}
          {stats && <>
            <label className="ao-check"><input type="checkbox" checked={stats.enabled}
              disabled={!isActive || (!stats.enabled && (!account.bound || readiness?.status !== 'ready' || readiness?.mode !== 'live'))}
              onChange={(e) => { const enabled = e.target.checked; void action('更新定时统计', async () => {
                const next = await request<Stats>(api + key + '/statistics', jsonBody({ enabled, generation: account.bindingGeneration }, 'PUT'))
                setStats(next); setMessage(enabled ? '已启用。服务将于下一次检查时采集，之后每隔 24 小时刷新。' : '已停止定时刷新。')
              }) }} />每 24 小时刷新账号统计</label>
            <p>{stats.note || (!isActive ? '先在账号管理中选中该账号。' : !account.bound ? '绑定真实授权后可开启。' :
              readiness?.mode === 'simulation' ? '演练账号仅支持手动读取。' : readiness?.reason)}
            {stats.lastSuccess > 0 && ' 上次自动更新 ' + new Date(stats.lastSuccess * 1000).toLocaleString('zh-CN')}</p>
          </>}
          {config.reminders && reminders.map(i => <div role="status" key={i.id} className="ao-result">
            <strong>{i.time}　{i.title}</strong><p>{i.note}</p>
          </div>)}
          <strong>近期安排</strong>
          {own.filter(i => i.date >= today()).sort((a, b) => a.date.localeCompare(b.date)).slice(0, 8).map(i =>
            <div key={i.id} className="ao-row">{i.date} {i.time}　{i.title}</div>)}
          {!own.some(i => i.date >= today()) && <p>近期没有排期，可从单篇创作或活动策划开始。</p>}
        </>}
        {tab === '创作配置' && <>
          <div className="ao-line">
            <label>账号类型<select className="field" value={config.accountType ?? ''} onChange={e => update({ accountType:e.target.value as Settings['accountType'] })}>
              <option value="">未设置</option><option value="personal">个人号</option><option value="business">企业号</option>
            </select></label>
            <label>账号主页<input className="field" type="url" value={config.homepage ?? ''} placeholder="https://" maxLength={2048}
              onChange={e=>update({ homepage:e.target.value })} /></label>
          </div>
          <h3>品牌与写作风格</h3>
          {field('facts', '品牌与店铺事实', '已确认的业务、服务区域和受众', 3, 4000)}
          <AuthorVoice key={key} accountId={key} bindingGeneration={account.bindingGeneration} revision={config.revision}
            platform={account.platform} voice={config.voice}
            examples={config.examples} reference={config.reference} onChange={update} />
          <h3>商品和门店</h3>
          {field('product', '商品资料', '每行一件商品，注明名称、已核实卖点及适用条件', 3, 4000)}
          <div className="ao-line">
            {field('poi', '门店或地点', '如静安店', 1, 150)}
            <label>地点编号<input className="field" value={config.poiId ?? ''} placeholder="已认领的地点编号" maxLength={150}
              onChange={e=>update({ poiId:e.target.value })} /></label>
          </div>
          <p>地点和编号随稿交接，能否挂载请在官方发布页核对。</p>
          {field('reviewer', '审核负责人', '用于本地交接，不自动联系他人', 1, 120)}
        </>}
        {tab === '日常托管' && <>
          {check('enabled', '启用定时创作')}
          <div className="ao-line">
            <label>频率<select className="field" value={config.interval} onChange={e => update({ interval: Number(e.target.value) })}>
              {[1, 2, 3, 4, 5, 6, 7].map(n => <option key={n} value={n}>{n === 1 ? '每天' : '每 ' + n + ' 天'}</option>)}
            </select></label>
            <label>创作时间<input className="field" type="time" value={config.start} onChange={e => update({ start: e.target.value })} /></label>
            <label>建议发布时间<input className="field" type="time" value={config.publication} onChange={e => update({ publication: e.target.value })} /></label>
            <label>提前生成<select className="field" value={config.span} onChange={e => update({ span: Number(e.target.value) })}>
              <option value={1}>下一篇</option><option value={7}>未来七天</option>
            </select></label>
          </div>
          <p>按北京时间运行，需保持服务启动。按频率生成待审原稿，同一账号同一天只生成一篇日常稿。定时写作会调用已配置的模型，不自动发布。</p>
          <div className="ao-line">
            <button className="btn btn-sm btn-primary" disabled={running || !canGenerate}
              onClick={() => action('提交任务', () => generate(config.span))}>
              {dirty ? '保存并' : ''}{config.span === 1 ? '生成下一篇' : '生成未来七天'}
            </button>
            {!canGenerate && <span>先展开下方写作要求，或到创作配置填写店铺和商品资料。</span>}
          </div>
          <h3>{running ? '正在生成…' : '最近生成记录'}</h3>
          {!runs.length && <p>暂无生成记录。已成功的日期会跳过，结果待核实的任务不会重复生成。</p>}
          {runs.map(run => <div key={run.day + run.subject} className="ao-row">
            {run.day} · {run.subject} · {run.state === 'done' ? '已入库' : run.state === 'running' ? '生成中' :
              run.state === 'unknown' ? '结果待核实，已暂停重试' : '失败'}　{run.state !== 'unknown' && run.note}
            {run.operationId&&<details><summary>操作记录</summary><small>{run.operationId}</small></details>}
            {run.manuscriptId && <a href={'#/manuscripts/' + run.manuscriptId}>打开原稿</a>}
            {run.bindingGeneration !== account.bindingGeneration ? <small> 历史绑定，仅供查阅</small>
              : ['unknown', 'running'].includes(run.state) && <button className="btn btn-sm" onClick={() => action('查回结果', async () => {
                const result = await request<{ manuscriptId: string }>(api + key + '/runs/' + run.operationId + '/recover?' + generation, { method: 'POST' })
                setRuns(old => old.map(entry => entry.operationId === run.operationId ? { ...entry, state: 'done', note: '', manuscriptId: result.manuscriptId } : entry))
                setMessage('已查回原请求，未重新调用模型。')
                window.dispatchEvent(new Event('manuscripts-changed'))
              })}>查回原请求</button>}
          </div>)}
        </>}
        {tab === '热点选题' && <>
          {field('keywords', '匹配关键词', '例如咖啡、燕麦奶，也可按店铺和商品资料匹配', 1, 300)}
          {check('monitor', '开启监测，每天最多自动生成一篇四星及以上的热点稿')}
          <p>按标题与关键词、店铺和商品资料的关联度评分。热度单独展示。到达创作时间后，只为最新榜单上未处理的高匹配选题调用写作模型。所有条目都可手选。</p>
          <div className="ao-line">
            <button className="btn btn-sm" onClick={() => action('读取热点', async () => {
              const result = await fetchTrends(undefined, 10)
              setGroups(result.trends)
              setRanked([])
              await scoreTrends(result.trends)
              setMessage(result.warnings.join(' · ') || (!result.trends.some(g => g.items.length) ? '暂无可用热点，可手动输入选题。' : ''))
            })}>获取热点</button>
            {groups.some(group => group.items.length) && <button className="btn btn-sm"
              onClick={() => action('重新匹配', () => scoreTrends(groups))}>重新匹配</button>}
            {!!ranked.length && <label className="ao-check">
              <input type="checkbox" checked={strongOnly} onChange={e => setStrongOnly(e.target.checked)} />
              仅看可自动创作的热点（{ranked.filter(item=>item.eligible).length}）
            </label>}
          </div>
          {groups.map(group => group.error && <p key={group.platform}>{group.label} · {group.error.message}</p>)}
          {!!ranked.length && <>
            {(dirty || scoredFor !== scoreContext) && <p>评分使用当前查询时的关键词与已保存的店铺、商品资料。修改后请重新匹配。</p>}
            <div className="ao-feed" aria-label="热点匹配结果">
              {visibleTrends.length === 0 && <p>暂无符合条件的热点。可取消筛选自行选择。</p>}
              {visibleTrends.map(item => <article className="ao-trend" key={item.platform + ':' + item.id}>
                <button aria-pressed={selectedTrend?.platform === item.platform && selectedTrend.id === item.id}
                  onClick={() => selectTrend(item)}>
                  <span className="ao-rating" aria-label={'匹配度 ' + item.stars + ' 星'}>
                    {'★'.repeat(item.stars)}<span>{'☆'.repeat(5-item.stars)}</span>
                  </span>
                  <span>{item.title}</span>
                  <small>{groups.find(g => g.platform === item.platform)?.label ?? item.platform}
                    {item.hot && ' · 热度 ' + item.hot}{item.stale && ' · 缓存'}{item.duplicate && ' · 已处理'}
                  </small>
                </button>
                <details>
                  <summary>匹配依据与详情</summary>
                  <p>{item.reasons.join(' · ')}</p>
                  <p>{item.published_at && item.published_at + '　'}{item.detail}</p>
                  {item.url && <a target="_blank" href={item.url} rel="noreferrer">查看原始来源 ↗</a>}
                </details>
              </article>)}
            </div>
          </>}
        </>}
        {tab === '提醒加热' && <>
          {check('reminders', '在账号概览显示到期的加热提醒')}
          <p>审核、到期及发布后群提醒可在工作室的「通知设置」中配置。</p>
          <label>已回填的作品<select className="field" value={workId} onChange={e => setWorkId(e.target.value)}>
            <option value="">选择已发布作品</option>{published.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}
          </select></label>
          {!published.length && <p>请先在发布中心回填作品链接。</p>}
          {dates}
          <label>提醒内容<textarea className="field" value={topic} onChange={e => setTopic(e.target.value)} placeholder="例如核对反馈，准备社群分享文案" /></label>
          <div className="ao-line">
            <button className="btn btn-sm" disabled={!work || !date || !time} onClick={() => action('保存提醒', () => addEvent(true))}>加入日历</button>
            <button className="btn btn-sm" disabled={!work} onClick={() => action('复制', async () => {
              await navigator.clipboard.writeText([work?.title, work?.url, topic].filter(Boolean).join('\n')); setMessage('已复制分享文案，请自行确认发送。')
            })}>复制分享文案</button>
          </div>
        </>}
        {['热点选题', '单篇创作', '活动策划'].includes(tab) && <>
          <label>{tab === '活动策划' ? '活动主题与规则' : '选题与写作素材'}
            <textarea className="field" rows={3} placeholder="输入主题、事实或已有文字" value={topic} onChange={(e) => {
              setTopic(e.target.value); if (tab === '热点选题') setSelectedTrend(undefined)
            }} />
          </label>
          {dates}
          <div className="ao-line">
            {!isActive && <span>请先选中当前经营账号，再使用其写作资料。</span>}
            <button className="btn btn-sm btn-primary" disabled={!topic.trim() || !isActive} onClick={() => action('生成稿件', compose)}>{dirty ? '保存配置并生成待审稿' : '生成待审稿'}</button>
            <button className="btn btn-sm" disabled={!topic.trim()} onClick={() => action('保存选题', async () => {
              await createIdea({ title: topic.trim().slice(0, 120), note: topic, accountId: key, bindingGeneration: account.bindingGeneration, source: 'manual' }); setMessage('已加入选题库。')
            })}>存为选题</button>
            {tab === '活动策划' && <button className="btn btn-sm" disabled={!topic.trim() || !date || (!!end && end < date)}
              onClick={() => action('保存活动', () => addEvent(false))}>将活动加入日历</button>}
          </div>
        </>}
        {['日常托管', '单篇创作', '活动策划', '热点选题', '创作配置'].includes(tab) && <>
          <details className="ao-options" open={tab==='创作配置'}>
            <summary>篇幅、写作要求与配图 · {config.media.length} 份素材</summary>
            <div className="ao-line">
              <label>正文字数上限<input className="field" type="number" min={1} max={wordMax} step={1}
                placeholder={'跟随平台，最多 ' + wordMax + ' 字'} value={config.wordLimit || ''}
                onChange={e => update({ wordLimit:e.target.valueAsNumber || 0 })} /></label>
              <span>{account.platform === 'twitter-x' ? '按纯文字生成，发布时标题、正文与话题合并计长。' :
                format === 'video' ? '生成视频旁白，成片需在审核前另行添加。' : '留空时按平台与原稿长度调整，标题和话题另计。'}</span>
            </div>
            {field('instruction', '创作要求', '填写主题方向、语气和禁用词', 2)}
            <AuthorProducts key={key} {...productProps} />
            <details>
              <summary>内容库素材 · 已选 {config.media.length} 个</summary>
              {check('rotate', '按选题自动选图，最多三份')}
              <p>自动选图先在本机检查画质与二维码，再按文件名、目录和标签匹配选题，同分按日期轮换。模型主体比对需另行确认。</p>
              <AuthorImages key={key} {...productProps} topic={topic || config.instruction} />
              {config.media.map((path,i) => <div key={path} className="ao-row">
                <span>{i+1}. {path.split('/').at(-1)}</span>
                <label>素材标签<input className="field" maxLength={200} placeholder="如咖啡、门店、产品" value={config.mediaTags[path] || ''}
                  onChange={e => update({ mediaTags: { ...config.mediaTags, [path]: e.target.value } })} /></label>
                <button className="btn btn-sm" onClick={() => update({ media: config.media.filter(p => p !== path),
                  mediaTags: Object.fromEntries(Object.entries(config.mediaTags).filter(([name]) => name !== path)) })}>移除</button></div>)}
              <button className="btn btn-sm" onClick={() => action('读取素材', async () => setFiles(await fetchPublishMedia()))}>浏览素材</button>
              {files && <PublishMediaPicker files={files.filter(file => file.kind === 'image')} selected={config.media} onToggle={(path) => {
                if (!config.media.includes(path) && config.media.length >= 32) { setError('一次最多选择 32 份素材'); return }
                const media = config.media.includes(path) ? config.media.filter(p => p !== path) : [...config.media, path]
                update({ media, mediaTags: Object.fromEntries(Object.entries(config.mediaTags).filter(([name]) => media.includes(name))) })
              }} />}
            </details>
          </details>
        </>}
        {dirty && <div className="ao-line">
          <button className="btn btn-sm btn-primary" onClick={() => action('保存', async () => { await persist() })}>保存配置</button>
          <span>仅应用到当前账号</span>
        </div>}
        {draft && <div className="ao-result">
          <strong>{draft.title}</strong><p>{draft.body}</p>{draft.tags && <p>{draft.tags}</p>}
          <p>{scalarText(draft.metadata?.date)} {scalarText(draft.metadata?.time)} · {draft.media?.length ?? 0} 张图 · 待人工审核</p>
          {(draft.generationContract || draft.generationReport) && <RequirementsCheck label="候选交稿检查"
            generationContract={draft.generationContract} generationReport={draft.generationReport} />}
          <button className="btn btn-sm btn-primary" onClick={() => onCompose(draft)}>转入原稿编辑</button>
        </div>}
      </fieldset>
      {profilePaused && <p role="status">绑定已变化。上次绑定的创作配置已停用，请核对当前账号并重新填写。</p>}
      {busy && <p role="status">{busy}中…</p>}
      {message && <p role="status">{message}</p>}
      {error && <p role="alert">{error}</p>}
    </div>
  </div>
}
