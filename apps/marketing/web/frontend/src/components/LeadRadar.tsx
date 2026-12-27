import { finishLeadNavigation, leadTarget } from '../lib/leadReturn'
import SourceReference from './SourceReference'
import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { ApiError, request as apiRequest } from '../lib/api'
import { useWorkspaceScope } from '../lib/workspaceScope'
import { discoveryFilter } from './discovery'
import { cycleDialogFocus } from '../lib/navigationFocus'
import { IconPlus } from './icons'
import './Discovery.css'
import './LeadRadar.css'

type Platform = 'xiaohongshu' | 'douyin'
type TargetKind = 'author' | 'work'
type SourceMode = 'auto' | 'public' | 'login' | 'snapshot' | 'justoneapi'
type LoginStatus = 'managed' | 'missing' | 'opening' | 'open' | 'saved' | 'failed'
type Status = 'pending' | 'ready' | 'partial' | 'blocked' | 'failure'
const platformLabel = { xiaohongshu: '小红书', douyin: '抖音' }
const statusLabel: Record<Status, string> = {
  pending: '待检查',
  ready: '已检查',
  partial: '只读到部分内容',
  blocked: '暂时无法读取',
  failure: '检查失败',
}
interface Account {
  id: number
  platform: Platform
  account: string
  kind: TargetKind
  post_id: string | null
  work_title: string | null
  work_author: string | null
  label: string | null
  url: string
  enabled: number
  status: Status
  new_leads: number | null
  checked: number | null
}
interface Collector {
  accountId?: string
  displayName?: string
  generation?: number
  role: 'collect' | 'shared' | 'legacy' | 'blocked'
  reason?: string
}

interface Route { choice: Collector; pinned: Collector | null; confirmed: boolean }

function collectorName(collector: Collector) {
  if (collector.role === 'legacy') return '本地工作区登录'
  if (collector.role === 'blocked') return collector.reason || '未配置可用采集账号'
  return `${collector.displayName} · ${collector.role === 'collect' ? '仅采集' : '采集与经营'}`
}

function CollectorInfo({ route, platform }: { route: Route; platform: Platform }) {
  return <p className="lr-collector">{platformLabel[platform]} · {collectorName(route.choice)}
    {!route.confirmed && route.choice.accountId && ' · 待在雷达设置中确认'}
    {!route.confirmed && route.pinned && <small>原来源：{collectorName(route.pinned)}，登录采集已暂停。</small>}
  </p>
}

interface Lead {
  collector?: Collector
  channel?: string
  uid: string
  account: string
  platform: Platform
  source: 'synthetic' | 'authorized_public'
  title: string
  work_author?: string | null
  target_kind?: TargetKind
  url: string | null
  author: string
  author_id: string | null
  profile: string | null
  published: number
  detected?: number
  text: string
  reason: string
}
interface Overview {
  workspace: string
  collectors?: Partial<Record<Platform, Route>>
  scope_revision: string
  interval: number
  enabled_authors: number
  request_limit: number
  accounts: Account[]
  leads: Lead[]
  busy: boolean
  rules_configured: boolean
  automatic: boolean
  post_days: number
  comment_days: number
  source_mode: SourceMode
}
interface SourceAvailability {
  snapshot: boolean
  justoneapi: boolean
}
interface Rules {
  source_mode: SourceMode
  automatic: boolean
  mode: 'keyword' | 'semantic' | 'both' | 'either'
  keywords: string
  exclusions: string
  goal: string
  model: string
  port: number
  interval: number
  post_days: number
  comment_days: number
  retention: number
}
const sourceLabel = {
  auto: '抖音按号登录，小红书公开优先、按号补采',
  public: '使用平台登录（旧设置）',
  login: '使用已登录的平台账号',
  snapshot: '使用团队提供的评论',
  justoneapi: '付费评论来源',
}
const loginLabel: Record<LoginStatus, string> = {
  managed: '由采集账号池管理',
  missing: '未保存',
  opening: '正在打开',
  open: '等待扫码后保存',
  saved: '已保存，检查时确认是否有效',
  failed: '窗口未能完成登录保存',
}
const time = (value: number | null) => (value == null ? '—' : new Date(value * 1000).toLocaleString('zh-CN', {
  year: 'numeric', month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false,
}))
function problem(error: unknown, fallback = '无法连接雷达服务。请检查工作台连接，恢复后刷新列表。') {
  if (error instanceof ApiError && [401, 403].includes(error.status)) {
    return '当前没有操作权限。请核对工作区授权，并在运行服务的电脑上操作。'
  }
  const message = error instanceof Error ? error.message : ''
  return !/[一-龥]/.test(message) || /Traceback|Error:|failed to fetch|networkerror|load failed|请求失败（5/i.test(message)
    ? fallback : message
}
function confirmPaid(scope: Overview, description: string, recurring: boolean, rules: Rules | Overview = scope) {
  const frequency = recurring ? '每隔 ' + rules.interval + ' 分钟检查，可能持续计费。' : '仅本次检查，可能计费。'
  return window.confirm('JustOneAPI · ' + description + '。' + frequency +
    '\n作品近 ' + rules.post_days + ' 天，评论近 ' + rules.comment_days +
    ' 天。每个作者每轮最多 ' + scope.request_limit + ' 次请求。确认继续？')
}

function useRadarRequest() {
  const scope = useWorkspaceScope()
  return useCallback(async function request<T>(path: string, method = 'GET', body?: unknown, consent?: Record<string, string>): Promise<T> {
    if (!scope) throw new Error('请先核对当前工作区。')
    return apiRequest<T>('/api/lead-radar' + path, {
      method,
      headers: { ...(body ? { 'Content-Type': 'application/json' } : {}), ...consent, 'X-Radar-Workspace': scope },
      body: body ? JSON.stringify(body) : undefined,
    })
  }, [scope])
}

function usePlatformLogin(active: boolean) {
  const request = useRadarRequest()
  const [logins, setLogins] = useState<Record<Platform, LoginStatus> | null>(null)
  const [loginError, setLoginError] = useState('')
  const [loginBusy, setLoginBusy] = useState(false)
  const loginSequence = useRef(0)
  const [statusError, setStatusError] = useState('')
  const loadLogins = useCallback(() => {
    const id = ++loginSequence.current
    void request<Record<Platform, LoginStatus>>('/login').then((rows) => {
      if (id !== loginSequence.current) return
      setStatusError('')
      setLogins(rows)
    }).catch((e) => {
      if (id !== loginSequence.current) return
      setStatusError(problem(e, '未能读取登录状态。请检查工作台连接，恢复后会自动更新。'))
      setLogins(null)
    })
  }, [request])
  useEffect(() => {
    if (!active || loginBusy) return
    const invalidate = () => { loginSequence.current++ }
    loadLogins()
    const timer = setInterval(loadLogins, 2500)
    return () => { clearInterval(timer); invalidate() }
  }, [active, loginBusy, loadLogins])

  async function login(platform: Platform, action: 'open' | 'save' | 'clear') {
    if (action === 'clear' && !window.confirm('清除' + platformLabel[platform] + '的登录态？')) return
    loginSequence.current++
    setLoginBusy(true)
    setLoginError('')
    try {
      const result = await request<{ status: LoginStatus }>(`/login/${platform}/${action}`, 'POST')
      setLogins(prev => ({ xiaohongshu: 'missing', douyin: 'missing', ...prev, [platform]: result.status }))
    } catch (e) {
      setLoginError(problem(e, '未确认登录操作的结果。请先核对平台窗口和登录状态。'))
    } finally {
      setLoginBusy(false)
    }
  }
  return { logins, login, loginBusy, loginError: loginError || statusError }
}

function PlatformConnection({ active, scanBusy, platform }: { active: boolean; scanBusy: boolean; platform: Platform }) {
  const { logins, login, loginBusy, loginError } = usePlatformLogin(active)
  if (!active) return null
  if (!logins) return loginError ? <p role="alert">{loginError}</p> : <p role="status">正在读取连接…</p>
  const status = logins[platform]
  const name = platformLabel[platform]
  if (status === 'managed') return <p>请到「账号 → 采集账号池」核对{name}采集身份。</p>
  const connected = status === 'saved'
  const help = {
    missing: '监控作者前，请先扫码连接。',
    opening: '正在打开登录窗口…',
    open: '在平台窗口完成扫码后，回到这里确认。',
    saved: '检查作品时会再次核对登录状态。',
    failed: '这次连接未完成，请重新打开登录窗口。',
  }
  return (
    <div className="card lr-connection">
      <div>
        <strong>{name}连接</strong>
        <p>{help[status]}</p>
        {loginError && <p role="alert">{loginError}</p>}
      </div>
      <div className="lr-connection-actions">
        {connected && <span className="lr-chip lr-chip-connected">登录已保存</span>}
        <button className="sm-btn" type="button" disabled={scanBusy || loginBusy || status === 'opening'}
          onClick={() => void login(platform, status === 'open' ? 'save' : 'open')}>
          {status === 'open' ? '我已完成扫码' : connected ? '重新连接' : '扫码连接'}
        </button>
      </div>
    </div>
  )
}

function PublicWorkDiagnostic() {
  const request = useRadarRequest()
  const [url, setUrl] = useState('')
  const [checking, setChecking] = useState(false)
  const [result, setResult] = useState<{ status: Status; detail: string } | null>(null)
  const [error, setError] = useState('')

  async function check(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setChecking(true)
    setResult(null)
    setError('')
    try {
      setResult(await request<{ status: Status; detail: string }>('/public-diagnostic', 'POST', {
        url: url.trim(),
        kind: 'work',
      }))
    } catch (e) {
      setError(problem(e, '未能完成公开评论检查。请核对链接和工作台连接。'))
    } finally {
      setChecking(false)
    }
  }

  return (
    <details className="lr-source-settings">
      <summary>公开作品免登检查</summary>
      <form onSubmit={event => void check(event)}>
        <fieldset className="lr-fields" disabled={checking}>
          <p>检查单篇小红书笔记或抖音作品的公开评论读取情况，无需绑定作品。</p>
          <label>
            公开作品完整 HTTPS 链接
            <input type="url" required maxLength={2000} value={url} onChange={(event) => {
              setUrl(event.target.value)
              setResult(null)
              setError('')
            }} />
          </label>
          <button className="btn" disabled={!url.trim()}>{checking ? '正在检查…' : '检查公开评论'}</button>
          {result && <p role="status"><strong>{statusLabel[result.status] ?? '检查结果'}</strong> · {result.detail}</p>}
          {error && <p className="notice-error" role="alert">{error}</p>}
        </fieldset>
      </form>
    </details>
  )
}

interface SettingsProps {
  onDirty: (dirty: boolean) => void
  onBusy: (busy: boolean) => void
}

export function RadarSettings(props: SettingsProps) {
  const scope = useWorkspaceScope()
  if (!scope) return <p role="status">正在核对工作区…</p>
  return <ScopedSettings key={scope} {...props} />
}

function ScopedSettings({ onDirty, onBusy }: SettingsProps) {
  const request = useRadarRequest()
  const [overview, setOverview] = useState<Overview | null>(null)
  const [rules, set] = useState<Rules | null>(null)
  const [sources, setSources] = useState<SourceAvailability | null>(null)
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [revision, setRevision] = useState(0)
  useEffect(() => {
    let active = true
    void Promise.all([request<Rules>('/settings'), request<SourceAvailability>('/sources'), request<Overview>('')])
      .then(([rules, available, scope]) => {
        if (!active) return
        set(rules)
        setSources(available)
        setOverview(scope)
      })
      .catch((e) => { if (active) setNote(problem(e, '雷达设置读取失败。请检查工作台连接后重新读取。')) })
    return () => { active = false }
  }, [request, revision])
  const showLogins = rules?.source_mode === 'auto' || rules?.source_mode === 'login' || rules?.source_mode === 'public'
  const platforms = ['xiaohongshu', 'douyin'] as const
  const legacy = platforms.filter(platform => !overview?.collectors?.[platform] || overview.collectors[platform].choice.role === 'legacy')
  const { logins, login, loginBusy, loginError } = usePlatformLogin(showLogins && !!overview && legacy.length > 0)
  const field = <K extends keyof Rules>(k: K, v: Rules[K]) => {
    onDirty(true)
    set(prev => prev && { ...prev, [k]: v })
    setNote('')
  }
  async function save(test = false) {
    setBusy(true)
    onBusy(true)
    setNote('')
    try {
      if (!overview) return
      const consent: Record<string, string> = { 'X-Radar-Scope': overview.scope_revision }
      if (!test && rules?.source_mode === 'justoneapi' && rules.automatic) {
        if (!confirmPaid(overview, '保存并自动检查 ' + overview.enabled_authors + ' 个作者', true, rules)) return
        consent['X-Radar-Paid'] = 'settings'
      }
      await request(test ? '/model-test' : '/settings', test ? 'POST' : 'PUT', rules, consent)
      if (!test) {
        onDirty(false)
        window.dispatchEvent(new Event('sm:radar-settings-saved'))
        setOverview(await request<Overview>(''))
      }
      setNote(test ? '本机已安装此模型（未发送评论）' : '雷达设置已保存')
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) {
        setOverview(await request<Overview>('').catch(() => null))
      }
      setNote(problem(e, test ? '检查失败，请核对本机模型和端口。' : '未确认保存结果。请检查连接后重新打开雷达设置核对。'))
    } finally {
      setBusy(false)
      onBusy(false)
    }
  }
  const numbers = [
    ['interval', '检查间隔（分钟）', 1440],
    ['post_days', '查看近多少天的作品', 90],
    ['comment_days', '查看近多少天的评论', 90],
    ['retention', '线索保留（天）', 90],
  ] as const
  return (
    <section className="radar st-sec active lr-settings">
      {!rules && note && <p className="notice-error" role="alert">{note}</p>}
      {loginError && <p className="notice-error" role="alert">{loginError}</p>}
      {rules ? (
        <form
          onSubmit={(e) => {
            e.preventDefault()
            void save()
          }}
        >
          <fieldset disabled={busy || loginBusy} className="lr-fields">
            <div className="lr-rule-heading">
              <h3>关注条件 · {overview?.workspace === 'local' ? '本地共享' : '当前账号专用'}</h3>
              <p>只将符合条件的评论收进线索列表。雷达不会自动回复评论者。</p>
            </div>
            <label>
              匹配方式
              <select
                value={rules.mode}
                onChange={e => field('mode', e.target.value as Rules['mode'])}
              >
                <option value="keyword">只用关键词</option>
                <option value="semantic">只用本机 Ollama</option>
                <option value="both">先关键词，再用本机 Ollama</option>
                <option value="either">关键词或本机 Ollama 命中</option>
              </select>
            </label>
            {rules.mode !== 'semantic' && (
              <>
                <label>
                  命中词（逗号或顿号分隔）
                  <input value={rules.keywords} placeholder="例如 求链接、哪里买、多少钱" onChange={e => field('keywords', e.target.value)} />
                </label>
                <label>
                  {rules.mode === 'either' ? '排除词（仅用于关键词匹配）' : '排除词（优先排除）'}
                  <input
                    value={rules.exclusions}
                    onChange={e => field('exclusions', e.target.value)}
                  />
                </label>
              </>
            )}
            {rules.mode !== 'keyword' && (
              <>
                <label>
                  想找什么样的评论
                  <textarea value={rules.goal} placeholder="例如 明确询问汉服价格、购买渠道或定制" onChange={e => field('goal', e.target.value)} />
                </label>
                <details className="lr-source-settings">
                  <summary>语义筛选设置</summary>
                  <label>
                    本机服务端口
                    <input
                      type="number"
                      min={1}
                      max={65535}
                      value={rules.port}
                      onChange={e => field('port', Number(e.target.value))}
                    />
                  </label>
                  <label>
                    已安装的 Ollama 本地模型
                    <input value={rules.model} onChange={e => field('model', e.target.value)} />
                  </label>
                  <button className="btn" type="button" onClick={() => void save(true)}>
                    检查本机模型
                  </button>
                </details>
              </>
            )}
            <div className="lr-rule-heading">
              <h3>检查范围与频率</h3>
              <p>作品日期范围只适用于作者。单独绑定的抖音作品按评论日期筛选。</p>
            </div>
            <div className="lr-windows">
              {numbers.map(([key, label, max]) => (
                <label key={key}>
                  {label}
                  <input
                    type="number"
                    required
                    min={1}
                    max={max}
                    value={rules[key]}
                    onChange={e => field(key, Number(e.target.value))}
                  />
                </label>
              ))}
            </div>
            <label>
              <span>
                <input
                  type="checkbox"
                  checked={rules.automatic}
                  onChange={e => field('automatic', e.target.checked)}
                />{' '}
                自动检查监控账号和笔记
              </span>
            </label>
            <details className="lr-source-settings" open={rules.source_mode !== 'auto'}>
              <summary>评论从哪里读取</summary>
              <label>
                评论来源
                <select value={rules.source_mode} onChange={e => field('source_mode', e.target.value as SourceMode)}>
                  {(Object.keys(sourceLabel) as SourceMode[]).filter(mode => mode !== 'public' || rules.source_mode === 'public').map(mode => (
                    <option value={mode} key={mode}>{sourceLabel[mode]}</option>
                  ))}
                </select>
              </label>
              {showLogins && !legacy.length && <p>请在「账号 → 采集账号池」管理平台登录与用途。</p>}
              {showLogins && legacy.length > 0 && (
                <details open={rules.source_mode === 'login'}>
                  <summary>扫码登录平台</summary>
                  <p>在弹出的独立浏览器完成登录，回到这里点「保存登录态」。</p>
                  {legacy.map((platform) => {
                    const status = logins?.[platform] ?? 'missing'
                    return (
                      <div key={platform} className="lr-actions">
                        <span>{platformLabel[platform]} · {loginLabel[status]}</span>
                        <button className="sm-btn" type="button" disabled={!logins || status === 'opening' || status === 'open'}
                          onClick={() => void login(platform, 'open')}>打开{platformLabel[platform]}登录窗口</button>
                        {status === 'open' && <button className="sm-btn" type="button"
                          onClick={() => void login(platform, 'save')}>保存登录态</button>}
                        {(status === 'saved' || status === 'failed') && <button className="sm-btn" type="button"
                          onClick={() => void login(platform, 'clear')}>清除登录态</button>}
                      </div>
                    )
                  })}
                </details>
              )}
              {rules.source_mode === 'justoneapi' && (
                <p>
                  {sources?.justoneapi ? '已启用。手动检查和定时检查均可能产生费用。' : '付费来源尚未启用，请联系工作区管理员。'}
                </p>
              )}
              {rules.source_mode === 'snapshot' && !sources?.snapshot && (
                <p>评论来源尚未启用，请联系工作区管理员。</p>
              )}
            </details>
            {showLogins && overview?.collectors && <div className="lr-route-list">
              <h3>登录采集来源</h3>
              {platforms.map((platform) => {
                const route = overview.collectors?.[platform]
                return route && <CollectorInfo key={platform} platform={platform} route={route} />
              })}
              <p>保存会确认以上可用来源，手动与定时检查共用。换绑或授权失效后停止登录读取，不会自动换号。</p>
            </div>}
            <div className="lr-settings-save">
              {note && <span role="status">{note}</span>}
              <button className="sm-btn sm-btn--primary">{busy ? '处理中…' : '保存雷达设置'}</button>
            </div>
          </fieldset>
        </form>
      ) : note ? <button className="sm-btn" onClick={() => { setNote(''); setRevision(value => value + 1) }}>重新读取设置</button>
        : <p role="status">正在读取雷达设置…</p>}
      <PublicWorkDiagnostic />
    </section>
  )
}

const receivedAt = (lead: Lead) => lead.detected ?? lead.published
const NEW_LEAD_SECONDS = 24 * 60 * 60

interface TargetPanelProps {
  kind: TargetKind
  targets: Account[]
  search: string
  disabled: boolean
  rulesConfigured: boolean
  sourceMode: SourceMode
  onCheck: (id: number) => void
  onToggle: (id: number, enabled: boolean) => void
  onRemove: (id: number) => void
}

interface BindDialogProps {
  initial: TargetKind
  overview: Overview
  disabled: boolean
  busy: boolean
  onClose: () => void
  onBind: (kind: TargetKind, url: string, label: string, onError: (note: string) => void) => Promise<boolean>
}

function BindDialog({ initial, overview, disabled, busy, onClose, onBind }: BindDialogProps) {
  const dialog = useRef<HTMLDialogElement>(null)
  const input = useRef<HTMLInputElement>(null)
  const [kind, setKind] = useState(initial)
  const [drafts, setDrafts] = useState({ author: { url: '', label: '' }, work: { url: '', label: '' } })
  const [note, setNote] = useState('')
  const { url, label } = drafts[kind]
  const isWork = kind === 'work'
  const showLogin = !isWork && ['auto', 'login', 'public'].includes(overview.source_mode)
  const paid = !isWork && overview.source_mode === 'justoneapi'
  let platform: Platform | undefined
  try {
    const host = new URL(url).hostname
    if (['xiaohongshu.com', 'www.xiaohongshu.com'].includes(host)) platform = 'xiaohongshu'
    if (['douyin.com', 'www.douyin.com'].includes(host)) platform = 'douyin'
  } catch { /* The link may still be incomplete. */ }

  useEffect(() => {
    const node = dialog.current!
    node.showModal()
    input.current?.focus()
    return () => node.close()
  }, [])

  const route = platform && overview.collectors?.[platform]
  const close = () => {
    if (!busy) onClose()
  }
  const edit = (patch: Partial<typeof drafts.author>) => {
    setDrafts(prev => ({ ...prev, [kind]: { ...prev[kind], ...patch } }))
    setNote('')
  }
  async function bind(event: FormEvent) {
    event.preventDefault()
    if (disabled || !url.trim()) return
    setNote('')
    if (await onBind(kind, url.trim(), label.trim(), setNote)) onClose()
    else input.current?.focus()
  }
  return (
    <dialog ref={dialog} aria-labelledby="lr-add-heading" className="lr-add-dialog"
      onClick={(event) => {
        const rect = event.currentTarget.getBoundingClientRect()
        if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) {
          if (event.target === event.currentTarget) close()
        }
      }}
      onKeyDown={cycleDialogFocus} onCancel={(event) => { event.preventDefault(); close() }}>
      <header>
        <h2 id="lr-add-heading">添加监控</h2>
        <button type="button" className="sm-btn sm-btn--ghost" disabled={busy} onClick={close}>取消</button>
      </header>
      <div className="discovery-segments" role="group" aria-label="监控类型">
        {(['author', 'work'] as const).map(value => <button type="button" key={value} disabled={busy}
          aria-pressed={kind === value} onClick={() => { setKind(value); setNote(''); input.current?.focus() }}>
          {value === 'author' ? '作者账号' : '单篇作品'}
        </button>)}
      </div>
      <p>{isWork ? '仅支持抖音视频或图文。只读取公开评论，不限作品发布日期。'
        : '支持小红书和抖音作者主页。' + (showLogin ? '检查时需要对应平台的登录授权。' : sourceLabel[overview.source_mode] + '。')}</p>
      <form className="lr-bind" onSubmit={event => void bind(event)}>
        <label>
          {isWork ? '作品链接' : '账号主页链接'}
          <input ref={input} maxLength={2000} type="url" required value={url} disabled={busy}
            onChange={event => edit({ url: event.target.value })}
            placeholder={isWork ? '粘贴抖音作品完整链接' : '粘贴作者主页完整链接'} />
        </label>
        {showLogin && platform && (route && route.choice.role !== 'legacy'
          ? <CollectorInfo platform={platform} route={route} />
          : <PlatformConnection active scanBusy={disabled} platform={platform} />)}
        <label>
          {isWork ? '作品备注（可选）' : '账号备注（可选）'}
          <input value={label} maxLength={80} disabled={busy} onChange={event => edit({ label: event.target.value })}
            placeholder={isWork ? '例如 夏季新品试穿' : '例如 通勤穿搭博主'} />
        </label>
        <p className="lr-add-scope">
          {!overview.rules_configured ? '绑定后，请先设置关注条件。' : overview.automatic
            ? `绑定后每 ${overview.interval} 分钟自动检查。` : '绑定后需手动检查。'}
          {paid ? '作者检查使用付费来源，可能产生费用。' : ''}
          只检查获准读取的近 {overview.comment_days} 天评论。
        </p>
        {note && <p className="notice-error" role="alert">{note}</p>}
        <footer>
          <button type="submit" className="sm-btn sm-btn--primary" disabled={disabled || !url.trim()}>
            {busy ? '正在绑定…' : isWork ? '绑定笔记' : '绑定账号'}
          </button>
        </footer>
      </form>
    </dialog>
  )
}

function TargetPanel({ kind, targets, search, disabled, rulesConfigured, sourceMode, onCheck, onToggle, onRemove }: TargetPanelProps) {
  const isWork = kind === 'work'
  const category = isWork ? '作品' : '账号'
  const matches = discoveryFilter(search)
  const visibleTargets = targets.filter(target => matches(target.label, target.work_title, target.work_author,
    target.url, target.account, target.post_id, platformLabel[target.platform], target.enabled ? statusLabel[target.status] : '已暂停'))
  if (!targets.length) return null
  return (
    <section id={'lr-target-' + kind} tabIndex={-1} className="lr-target-panel" aria-label={isWork ? '监控笔记' : '监控账号'}>
      <header className="lr-panel-heading">
        <h2>{isWork ? '单篇作品' : '作者账号'}</h2>
        <span className="lr-chip">{visibleTargets.length + (isWork ? ' 篇' : ' 个')}</span>
      </header>
      <div className="lr-target-list" aria-label={'已绑定' + category}>
        {!!targets.length && !visibleTargets.length && <p className="lr-empty">没有匹配的{category}</p>}
        {visibleTargets.map(target => (
          <article className="lr-row lr-target-row" data-testid="radar-target-row" key={target.id}>
            <div className="lr-account-head">
              <strong>
                <a href={target.url} target="_blank" rel="noopener noreferrer">
                  {target.label || target.work_title || (isWork ? '笔记 ' + target.post_id : target.account)}
                </a>
              </strong>
              <span className="lr-chip">{target.enabled ? statusLabel[target.status] : '已暂停'}</span>
            </div>
            <div className="lr-target-meta">
              {!isWork && <small>{platformLabel[target.platform]}</small>}
              {isWork && target.work_author && <small>{'作品作者 · ' + target.work_author}</small>}
              {target.checked != null && <small>{'最近检查 · ' + time(target.checked)}</small>}
              {target.new_leads != null && <small>{'本次新增 ' + target.new_leads + ' 条线索'}</small>}
            </div>
            {target.status === 'partial' && target.new_leads == null && (
              <p>{isWork ? '这次未读到可用评论。' : '这次未读到该账号的作品。'}</p>
            )}
            {target.status === 'blocked' && (
              <p>{isWork ? '平台暂未开放此作品的免登读取。' : (
                sourceMode === 'snapshot' ? '请核对团队提供的评论文件和授权范围。'
                  : sourceMode === 'justoneapi' ? '请核对付费来源的授权与额度，再手动检查。'
                    : '请在雷达设置中核对' + platformLabel[target.platform] + '登录状态和作者主页链接。'
              )}</p>
            )}
            {target.status === 'failure' && (
              <p>{isWork ? '请确认作品链接，或稍后重试。' : '请核对作者主页和评论来源，再手动检查。'}</p>
            )}
            <div className="lr-actions">
              <button className="sm-btn" disabled={disabled || !target.enabled || !rulesConfigured} onClick={() => onCheck(target.id)}>
                立即检查
              </button>
              <button className="sm-btn" disabled={disabled} onClick={() => onToggle(target.id, !target.enabled)}>
                {target.enabled ? '暂停' : '恢复'}
              </button>
              <button
                className="sm-btn"
                disabled={disabled}
                onClick={() => {
                  if (confirm('移除监控「' + (target.label || target.work_title || target.account) + '」，并清理仅由它获得的线索？')) onRemove(target.id)
                }}
              >
                {isWork ? '移除作品' : '移除账号'}
              </button>
            </div>
          </article>
        ))}
      </div>
    </section>
  )
}

function LeadCleanup({ disabled, onChanged }: { disabled: boolean; onChanged: () => Promise<void> }) {
  const request = useRadarRequest()
  const [days, setDays] = useState('30')
  const [count, setCount] = useState<number | null>(null)
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)

  async function cleanup(remove: boolean) {
    setBusy(true)
    setNotice('')
    const url = '/leads/cleanup?days=' + days
    try {
      if (remove) {
        const preview = await request<{ count: number }>(url)
        if (preview.count !== count) {
          setCount(preview.count)
          setNotice('清理范围已变化，请核对最新数量')
          return
        }
        const { removed } = await request<{ removed: number }>(url, 'DELETE')
        setCount(null)
        setNotice('已清理 ' + removed + ' 条线索')
        await onChanged()
      } else {
        setCount((await request<{ count: number }>(url)).count)
      }
    } catch (e) {
      setNotice(problem(e, '未能确认清理结果，请刷新列表并重新预览。'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="card lr-cleanup">
      <div className="lr-cleanup-controls">
        <label>
          清理范围
          <select value={days} disabled={busy} onChange={(e) => { setDays(e.target.value); setCount(null); setNotice('') }}>
            {[7, 30, 90, 180, 365].map(day => <option key={day} value={day}>{day + ' 天前发布的评论'}</option>)}
          </select>
        </label>
        <button type="button" className="sm-btn" disabled={busy} onClick={() => void cleanup(false)}>
          预览清理
        </button>
      </div>
      {count != null && (
        <div className="lr-cleanup-confirm">
          <p role="status">{count > 0 ? '预计清理 ' + count + ' 条线索，确认后从雷达列表移除。' : '这个范围内没有可清理的线索。'}</p>
          {count > 0 && (
            <button type="button" className="sm-btn" disabled={disabled || busy} onClick={() => void cleanup(true)}>
              确认清理
            </button>
          )}
          <button type="button" className="sm-btn" disabled={busy} onClick={() => setCount(null)}>取消</button>
        </div>
      )}
      {notice && <p role="status">{notice}</p>}
    </div>
  )
}

export default function LeadRadar({ onSettings }: { onSettings: () => void }) {
  const request = useRadarRequest()
  const scope = useWorkspaceScope()
  const [data, setData] = useState<Overview | null>(null)
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [returnTarget, setReturnTarget] = useState(() => leadTarget(scope))
  useEffect(() => { finishLeadNavigation() }, [])
  const [tab, setTab] = useState<'accounts' | 'leads'>(returnTarget ? 'leads' : 'accounts')
  const [adding, setAdding] = useState<TargetKind | null>(null)
  const addTrigger = useRef<HTMLButtonElement | null>(null)
  const beginAdd = (kind: TargetKind, button: HTMLButtonElement) => {
    addTrigger.current = button
    setAdding(kind)
  }
  const closeAdd = () => {
    setAdding(null)
    requestAnimationFrame(() => {
      if (addTrigger.current?.isConnected) addTrigger.current.focus()
      else document.getElementById('lr-add')?.focus()
    })
  }
  const [search, setSearch] = useState('')
  const [targetSearch, setTargetSearch] = useState('')
  const [targetState,setTargetState]=useState('all')
  const [person,setPerson]=useState('')
  const leadReader=useRef<HTMLElement>(null)
  const leadIndex=useRef<HTMLElement>(null)
  const selectPerson=(key:string)=>{
    setPerson(key)
    requestAnimationFrame(()=>{
      leadReader.current?.focus({ preventScroll:true })
      leadReader.current?.scrollIntoView({ block:'nearest' })
    })
  }
  const [loadError, setLoadError] = useState('')
  const [recentOnly, setRecentOnly] = useState(false)
  const [platform, setPlatform] = useState('')
  const [newCutoff, setNewCutoff] = useState(() => Date.now() / 1000 - NEW_LEAD_SECONDS)
  const seq = useRef({ currentRequest: 0 })
  const load = useCallback(async () => {
    const id = ++seq.current.currentRequest
    try {
      const next = await request<Overview>('')
      if (id === seq.current.currentRequest) {
        setData(next)
        setLoadError('')
        setNewCutoff(Date.now() / 1000 - NEW_LEAD_SECONDS)
      }
    } catch (e) {
      if (id !== seq.current.currentRequest) return
      if (e instanceof ApiError && [401, 403].includes(e.status)) setData(null)
      setLoadError(problem(e))
    }
  }, [request])
  useEffect(() => {
    const requests = seq.current
    const refresh = () => void load()
    window.addEventListener('sm:radar-settings-saved', refresh)
    const initial = setTimeout(refresh, 0)
    const timer = setInterval(() => void load(), 15000)
    return () => {
      window.removeEventListener('sm:radar-settings-saved', refresh)
      clearTimeout(initial)
      clearInterval(timer)
      requests.currentRequest++
    }
  }, [load])

  async function act(path: string, method: string, body?: unknown, onError: (message: string) => void = setNote) {
    const input = body as { enabled?: boolean; kind?: TargetKind; url?: string } | undefined
    const target = data?.accounts.find(row => row.id === Number(path.split('/')[2]))
    const scan = path.endsWith('/scan')
    const automatic = path === '/automatic' && input?.enabled
    const add = path === '/accounts' && method === 'POST' && input?.kind === 'author'
    const resume = !!target && method === 'PATCH' && input?.enabled
    const consent: Record<string, string> = {}
    if (data && (scan || automatic || add || resume)) {
      consent['X-Radar-Scope'] = data.scope_revision
      if (data.source_mode === 'justoneapi' && target?.kind !== 'work' &&
          (scan || automatic || data.automatic && (add || resume))) {
        const description = automatic ? '自动检查 ' + data.enabled_authors + ' 个作者'
          : add ? '新增监控 ' + input.url : (scan ? '检查 ' : '恢复监控 ') + (target?.label || target?.account)
        if (!confirmPaid(data, description, !scan)) return false
        consent['X-Radar-Paid'] = automatic ? 'automatic' : add ? 'add' : (scan ? 'scan:' : 'enable:') + target?.id
        if (add) body = { ...input, confirmedUrl: input.url }
      }
    }
    setBusy(true)
    setNote('')
    try {
      await request(path, method, body, consent)
      await load()
      return true
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) await load()
      onError(problem(e, '未能确认本次操作。请先刷新列表核对结果，避免重复操作。'))
      return false
    } finally {
      setBusy(false)
    }
  }

  const disabled = busy || !!data?.busy || !!loadError
  const accountNames = new Map(data?.accounts.map(a => [a.platform + '/' + a.account, a.label]))
  const leads = [...(data?.leads ?? [])].sort((a, b) => receivedAt(b) - receivedAt(a))
  const groups = new Map<string, Lead[]>()
  const term = search.trim()
  const matches = discoveryFilter(term)
  const isNew = (lead: Lead) => lead.detected != null && lead.detected >= newCutoff
  for (const lead of leads) {
    if (platform && lead.platform !== platform) continue
    const label = accountNames.get(lead.platform + '/' + lead.account)
    if (recentOnly && !isNew(lead)) continue
    if (!matches(lead.author, lead.title, lead.text, lead.reason, lead.account, lead.work_author, label)) continue
    const key = JSON.stringify([lead.platform, lead.source, lead.author_id || lead.uid])
    const group = groups.get(key)
    if (group) group.push(lead)
    else groups.set(key, [lead])
  }
  const matched = Array.from(groups.values()).reduce((total, items) => total + items.length, 0)
  const returnToPeople = () => {
    setPerson('')
    requestAnimationFrame(() => leadIndex.current?.querySelector<HTMLButtonElement>('[aria-current]')?.focus())
  }
  const origin = returnTarget && !loadError && returnTarget.scope === scope
    ? leads.find(row => row.uid === returnTarget.uid) : undefined
  const selectedPerson=groups.has(person)?person:Array.from(groups.keys())[0]
  const selectedGroup=selectedPerson&&groups.get(selectedPerson)
  const inspected=selectedGroup?[ [selectedPerson,selectedGroup] as const ]:[]
  const needsCheck=(a:Account)=>a.enabled&&['blocked','partial','failure'].includes(a.status)
  const filteredTargets=(data?.accounts||[]).filter(t=>targetState==='all'||(targetState==='issues'?needsCheck(t):
    targetState==='paused'?!t.enabled:t.enabled))
  return (
    <div className="page-scroll radar discovery-page">
      <div className="page-head">
        <h1 className="page-title sm-mobile-title">潜在客户雷达</h1>
        <div className="sm-actions">
          {(!data || data.rules_configured || tab === 'leads') &&
            <button className="sm-btn" onClick={onSettings}>前往设置</button>}
          {data && (data.accounts.length > 0 || tab === 'leads') &&
            <button type="button" id="lr-add" className="sm-btn sm-btn--primary" disabled={disabled}
              onClick={event => beginAdd('author', event.currentTarget)}><IconPlus size={16} />添加监控</button>}
        </div>
      </div>
      <p className="lr-owner">{scope === 'local'
        ? '本地工作区 · 监控和线索共享'
        : '仅当前经营账号可见'}</p>
      <div className="discovery-controls">
        <div className="discovery-segments" role="group" aria-label="雷达视图">
          <button aria-pressed={tab === 'accounts'} onClick={() => setTab('accounts')}>监控对象
            {data && data.accounts.length > 0 && <span aria-hidden="true">{data.accounts.length}</span>}</button>
          <button aria-pressed={tab === 'leads'} onClick={() => setTab('leads')}>
            命中线索{data ? ' (' + data.leads.length + ')' : ''}
          </button>
        </div>
        {tab==='accounts'&&!!data?.accounts.length&&<select className="sm-field" aria-label="监控状态" value={targetState} onChange={e=>setTargetState(e.target.value)}>
          <option value="all">全部状态</option><option value="enabled">监控中 · {data.accounts.filter(a=>a.enabled).length}</option>
          <option value="issues">需核对 · {data.accounts.filter(needsCheck).length}</option>
          <option value="paused">已暂停 · {data.accounts.filter(a=>!a.enabled).length}</option>
        </select>}
        {tab === 'accounts' && (!!data?.accounts.length || !!targetSearch) &&
          <input className="sm-field" type="search" aria-label="搜索监控对象" placeholder="搜索账号、作品或状态"
            value={targetSearch} onChange={event => setTargetSearch(event.target.value)} />}
      </div>
      {(loadError || note) && (
        <p className="notice-error lr-read-error" role="alert">
          <span>{loadError || note}{loadError && data ? ' 以下为上次读取的记录。' : ''}</span>
          <button className="sm-btn" onClick={() => { setNote(''); void load() }}>刷新列表</button>
        </p>
      )}
      {(busy || data?.busy) && <p role="status">正在更新雷达…</p>}
      {!data ? (
        !loadError && <p role="status">正在读取本机记录…</p>
      ) : (
        <div hidden={tab !== 'accounts'}>
          <div className="lr-monitor">
            <div>
              <strong>{data.rules_configured ? data.automatic ? `每 ${data.interval} 分钟检查` : '手动检查' : '先设置想找的评论'}</strong>
              <p>{data.rules_configured
                ? `近 ${data.comment_days} 天的评论 · 作者近 ${data.post_days} 天的作品 · 单篇作品不限发布日期`
                : '例如「哪里买」「求报价」。设置后即可检查已绑定对象。'}</p>
              {data.accounts.some(row => row.kind !== 'work') && <p>{sourceLabel[data.source_mode]}
                {data.source_mode === 'justoneapi' && '，每次检查可能计费'}</p>}
            </div>
            {data.rules_configured ? (
              <button
                className="sm-btn"
                type="button"
                disabled={disabled}
                aria-pressed={data.automatic}
                onClick={() => void act('/automatic', 'PATCH', { enabled: !data.automatic })}
              >
                {data.automatic ? '暂停自动检查' : '开启自动检查'}
              </button>
            ) : (
              <button className="sm-btn" type="button" onClick={onSettings}>设置关注条件</button>
            )}
          </div>
          {data.collectors && ['auto', 'public', 'login'].includes(data.source_mode) &&
            (['xiaohongshu', 'douyin'] as const).map((platform) => {
              const route = data.collectors?.[platform]
              if (!route || !data.accounts.some(row => row.kind !== 'work' && row.platform === platform)) return null
              return <CollectorInfo key={platform} platform={platform} route={route} />
            })}
          {!data.accounts.length && <section className="lr-start">
            <h2>选择监控范围</h2>
            <p>仅检查获准读取的评论。命中的评论会出现在「命中线索」，不会自动联系评论者。</p>
            <div className="lr-add-options">
              <button type="button" aria-label="添加作者账号" disabled={disabled} onClick={event => beginAdd('author', event.currentTarget)}>
                <strong>添加作者账号</strong><IconPlus size={18} />
                <span>小红书或抖音作者的近期作品</span>
              </button>
              <button type="button" aria-label="添加单篇作品" disabled={disabled} onClick={event => beginAdd('work', event.currentTarget)}>
                <strong>添加单篇作品</strong><IconPlus size={18} />
                <span>抖音视频或图文的公开评论</span>
              </button>
            </div>
          </section>}
          {filteredTargets.some(row => row.kind === 'work') && filteredTargets.some(row => row.kind !== 'work') &&
          <nav className="lr-target-shortcuts" aria-label="跳转到绑定区">
            {(['author', 'work'] as const).map(kind => (
              <button key={kind} type="button" className="sm-btn"
                onClick={() => {
                  const panel = document.getElementById('lr-target-' + kind)
                  panel?.focus()
                  panel?.scrollIntoView({ block: 'start' })
                }}>
                {kind === 'author' ? '查看账号' : '查看作品'}
              </button>
            ))}
          </nav>}
          {!!data.accounts.length&&!filteredTargets.length&&<div className="discovery-empty" role="status">此状态下没有监控对象
            <button className="sm-btn" onClick={()=>setTargetState('all')}>查看全部状态</button></div>}
          <div className="lr-targets">
            {(['author', 'work'] as const).map(kind => (
              <TargetPanel
                key={kind}
                kind={kind}
                search={targetSearch}
                targets={filteredTargets
                  .filter(target => (target.kind ?? 'author') === kind)
                  .sort((a, b) => b.id - a.id)}
                disabled={disabled}
                rulesConfigured={data.rules_configured}
                sourceMode={data.source_mode}
                onCheck={id => void act('/accounts/' + id + '/scan', 'POST')}
                onToggle={(id, enabled) => void act('/accounts/' + id, 'PATCH', { enabled })}
                onRemove={id => void act('/accounts/' + id, 'DELETE')}
              />
            ))}
          </div>
        </div>
      )}
      {data && adding && <BindDialog initial={adding} overview={data} disabled={disabled} busy={busy}
        onClose={closeAdd} onBind={async (kind, url, label, onError) => {
          const added = await act('/accounts', 'POST', { url, label, kind }, onError)
          if (added) { setTargetState('all');setTargetSearch(''); setTab('accounts') }
          return added
        }} />}
      {returnTarget && tab === 'leads' && <section className="lr-origin" aria-label="登记时的评论">
        <div className="sm-actions">
          <button type="button" className="sm-btn" onClick={() => setReturnTarget(undefined)}>查看全部线索</button>
          {returnTarget.scope === scope && <a href={'#/ideas/signal/' + returnTarget.signal}>返回选题线索</a>}
        </div>
        {origin ? <article className="lr-lead">
          <header className="lr-lead-head">
            <strong>{origin.author || '未显示用户名'}</strong>
            <small>{platformLabel[origin.platform]}{origin.source === 'synthetic' ? ' · 演练' : ''}</small>
          </header>
          <LeadComment lead={origin} account={accountNames.get(origin.platform + '/' + origin.account) || ''}
            isNew={isNew(origin)} disabled={disabled} onDismiss={() => void act('/leads/' + origin.uid, 'DELETE')} />
        </article> : (data || loadError) && <p role="status">
          当前无法核对原评论。可能已移除、权限发生变化，或本标签页未保留来源位置。请返回线索核对。
        </p>}
      </section>}
      {data && !returnTarget && tab === 'leads' && (
        <section>
          {leads.length > 0 && <>
            <div className="lr-filters">
              <input type="search" className="sm-field field" aria-label="搜索线索" placeholder="搜索评论、作者或作品"
                value={search} onChange={(event) => {setPerson('');setSearch(event.target.value)}} />
              <select className="sm-field field" aria-label="线索平台" value={platform} onChange={(event) => {setPerson('');setPlatform(event.target.value)}}>
                <option value="">全部平台</option>
                {Object.entries(platformLabel).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
              </select>
              <button type="button" className="sm-btn" aria-pressed={recentOnly} onClick={() => {setPerson('');setRecentOnly(value => !value)}}>近 24 小时</button>
            </div>
            {groups.size > 0 && <div className="lr-result-line" role="status">
              <span>共 {matched} 条评论 · {groups.size} 位评论者</span>
              {(term || platform || recentOnly) && <button type="button" className="sm-btn sm-btn--ghost"
                onClick={() => { setPerson(''); setSearch(''); setPlatform(''); setRecentOnly(false) }}>清除筛选</button>}
            </div>}
            {!groups.size && <p role="status">没有符合条件的线索。
              <button type="button" className="sm-btn"
                onClick={() => { setPerson(''); setSearch(''); setPlatform(''); setRecentOnly(false) }}>清除筛选</button>
            </p>}
          </>}
          {!leads.length && (
            <p>
              尚无命中线索。符合筛选条件的评论会出现在这里。{' '}
              <button className="sm-btn" onClick={() => setTab('accounts')}>查看监控对象</button>
            </p>
          )}
          {selectedGroup&&<div className="lead-inbox" data-person={person===selectedPerson}>
            <nav ref={leadIndex} aria-label="评论者列表">
              <h2>评论者列表</h2>
              {Array.from(groups.entries(),([key,entries])=>{
                const first=entries[0]
                return <button key={key} type="button" aria-current={key===selectedPerson?'true':undefined}
                  className="lead-index-row" onClick={()=>selectPerson(key)}>
                  <span>{first.author || '未显示用户名'}{first.source === 'synthetic' && ' · 演练'}</span>
                  <small>{entries.length} 条</small>
                  <span className="lead-excerpt">{first.text}</span>
                  <small>{platformLabel[first.platform]} · {time(first.published)}</small>
                </button>
              })}
            </nav>
            <section tabIndex={-1} className="lead-reader" ref={leadReader} aria-label="评论详情"
              onKeyDown={(event) => {
                if (event.key === 'Escape' && person && !event.defaultPrevented) returnToPeople()
              }}>
              <button className="sm-btn lead-back" onClick={returnToPeople}>返回评论者列表</button>
              {inspected.map(([key, items]) => {
                const [latest, ...earlier] = items
                const name = (lead: Lead) => accountNames.get(lead.platform + '/' + lead.account) ?? ''
                const profile = items.find(lead => lead.profile)?.profile
                return (
                  <article className={'lr-row lr-lead' + (isNew(latest) ? ' lr-lead-new' : '')} key={key}>
                    <header className="lr-lead-head">
                      <div>
                        <strong>{latest.author || '未显示用户名'}</strong>{' '}
                        <small>{platformLabel[latest.platform]}{latest.source === 'synthetic' ? ' · 演练' : ''}</small>
                      </div>
                      {profile && latest.source!=='synthetic' ? (
                        <a href={profile} rel="noopener noreferrer" target="_blank">评论者主页 ↗</a>
                      ) : (
                        <small>主页暂不可用</small>
                      )}
                    </header>
                    <LeadComment lead={latest} account={name(latest)} isNew={isNew(latest)} disabled={disabled}
                      onDismiss={() => void act('/leads/' + latest.uid, 'DELETE')} />
                    {earlier.length > 0 && (
                      <details>
                        <summary>{'查看此人的另外 ' + earlier.length + ' 条评论'}</summary>
                        {earlier.map(lead => (
                          <LeadComment key={lead.uid} lead={lead} account={name(lead)} isNew={isNew(lead)} disabled={disabled}
                            onDismiss={() => void act('/leads/' + lead.uid, 'DELETE')} />
                        ))}
                      </details>
                    )}
                  </article>
                )
              })}
            </section>
          </div>}
          {!term && !platform && !recentOnly && <LeadCleanup disabled={disabled} onChanged={load} />}
        </section>
      )}
    </div>
  )
}

function LeadComment({ lead, account, isNew, disabled, onDismiss }: {
  lead: Lead
  account: string
  isNew: boolean
  disabled: boolean
  onDismiss: () => void
}) {
  return (
    <div className="lr-comment">
      {isNew && <span className="lr-chip lr-new-label" title="最近 24 小时收到">新线索</span>}
      <blockquote>{lead.text}</blockquote>
      <div className="lr-comment-source">
        <small>{lead.work_author ? `作品作者 · ${lead.work_author}` : '作品作者未显示'} · {time(lead.published)}</small>
        {lead.collector && <small>采集来源 · {collectorName(lead.collector)}</small>}
        {account && account !== lead.work_author && <small>{lead.target_kind === 'work' ? '作品备注' : '监控备注'} · {account}</small>}
        {lead.url && lead.source!=='synthetic' ? (
          <a href={lead.url} rel="noopener noreferrer" target="_blank">原作品 · {lead.title} ↗</a>
        ) : (
          <span>{lead.title}</span>
        )}
      </div>
      <div className="lr-comment-footer">
        <small>{lead.reason && '命中原因 · ' + lead.reason}</small>
        <SourceReference source="radar" objectId={lead.uid} disabled={disabled}/>
        <button className="sm-btn sm-btn--ghost" disabled={disabled} onClick={() => {
          if (window.confirm('移除「' + lead.author + '」的线索「' + lead.text.slice(0, 48) + '」？')) onDismiss()
        }}>移除线索</button>
      </div>
    </div>
  )
}
