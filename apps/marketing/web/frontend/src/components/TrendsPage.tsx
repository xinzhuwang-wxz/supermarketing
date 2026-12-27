// Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
import ResearchSamples from './ResearchSamples'
import SourceReference from './SourceReference'
import { Component, useState, useEffect, useCallback, useRef } from 'react'
import type { ReactNode } from 'react'
import { ApiError, fetchTrendSources, fetchTrends, createIdea } from '../lib/api'
import type { TrendGroup, TrendItem, TrendSource } from '../lib/api'
import { IconRefresh, IconBookmark, IconCheck, IconChat } from './icons'
import TrendSourcesDialog from './TrendSourcesDialog'
import ContentPanel from './ContentPanel'
import { useWorkspaceScope } from '../lib/workspaceScope'
import { discoveryFilter, openSavedIdea, trendHeat, trendNote } from './discovery'
import './Discovery.css'
import './TrendsPage.css'

interface TrendsPageProps {
  onUseTopic: (title: string, note?: string) => void   // 一键做成内容 → 跳 chat
  onOpenEnvironment: (trigger: HTMLButtonElement) => void
}

class TrendBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false }
  static getDerivedStateFromError() { return { failed: true } }
  render() {
    if (!this.state.failed) return this.props.children
    return <div className="page-scroll trends-page">
      <div className="notice-error" role="alert">热点页面暂时无法显示
        <button className="btn btn-sm" onClick={() => this.setState({ failed: false })}>重新加载热点</button>
      </div>
    </div>
  }
}

export default function TrendsPage(props: TrendsPageProps) {
  const scope = useWorkspaceScope()
  return <TrendBoundary><TrendsPanel key={scope} {...props} scope={scope} /></TrendBoundary>
}

function RetryTrend({ retryAt, labels, loading, retry }: {
  retryAt: number
  labels: string
  loading: boolean
  retry: () => void
}) {
  const [remaining, setRemaining] = useState(() => Math.max(0, Math.min(31, Math.ceil((retryAt - Date.now()) / 1000))))
  useEffect(() => {
    if (remaining <= 0) return
    const timer = window.setTimeout(() => setRemaining(seconds =>
      Math.max(0, Math.min(seconds - 1, Math.ceil((retryAt - Date.now()) / 1000)))), 1000)
    return () => window.clearTimeout(timer)
  }, [remaining, retryAt])
  return <button type="button" className="sm-btn" onClick={retry}
    disabled={loading || remaining > 0} aria-label={`重试${labels}`}>
    {remaining > 0 ? `${remaining} 秒后可重试` : '重试'}
  </button>
}

function trendTime(stamp: string) {
  const value = new Date(stamp)
  if (!Number.isFinite(value.getTime())) return '时间待核对'
  return value.toLocaleString('zh-CN', {
    year: value.getFullYear() !== new Date().getFullYear() ? 'numeric' : undefined,
    month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false,
  })
}

function readableIssue(message: string | undefined, fallback: string) {
  return message && /[一-龥]/.test(message) && !/Traceback|Error:|\.py:|\n\s*at /.test(message) ? message : fallback
}

const collectionHints: Record<string, string> = {
  invalid_response: '无法识别返回的榜单，请核对来源设置。',
  process_failed: '采集未完成，请检查来源设置和本机环境。',
  start_failed: '无法启动采集，请检查本机环境。',
  http_failed: '无法读取该来源，请核对地址、访问权限和网络。',
  resource_limit: '本次采集超过可用资源，请减少同时更新的来源后重试。',
  missing_environment: '缺少来源配置，请联系工作区管理员。',
  douyin_cli_auth: '登录已过期，请重新授权后刷新。',
  douyin_cli_config: '请先配置抖音采集工具。',
  douyin_cli_missing: '无法启动抖音采集工具，请检查本机安装。',
  douyin_cli_failed: '无法读取抖音榜单，请检查连接和账号权限。',
}

function collectionIssues(groups: TrendGroup[], sources: TrendSource[]) {
  const issues = new Map<string, { code: string; message: string; affected: TrendGroup[]; retryAt: number }>()
  for (const group of groups) {
    if (group.ok && !group.error) continue
    const code = group.error?.code ?? 'collector_failed'
    const message = (Object.hasOwn(collectionHints, code) && collectionHints[code]) ||
      readableIssue(group.error?.message, '来源暂不可用，请检查来源设置后重试。')
    const issue = issues.get(code) ?? { code, message, affected: [], retryAt: 0 }
    issue.affected.push(group)
    const refresh = sources.find(source => source.id === group.platform)?.refresh_seconds ?? 30
    // The service truncates the timestamp to seconds. Retry the batch when its last failure expires.
    issue.retryAt = Math.max(issue.retryAt, ((group.last_attempt_at || 0) + Math.min(refresh, 30) + 1) * 1000)
    issues.set(code, issue)
  }
  return [...issues.values()]
}

function TrendsPanel({ onUseTopic, onOpenEnvironment, scope = 'local' }: TrendsPageProps & { scope?: string }) {
  const separator = scope.lastIndexOf('_')
  const owner = scope === 'local' ? {} : {
    accountId: scope.slice(0, separator), bindingGeneration: Number(scope.slice(separator + 1)),
  }
  const [sources, setSources] = useState<TrendSource[]>([])
  const [selected, setSelected] = useState<string[]>([])
  const [ready, setReady] = useState(false)
  const [groups, setGroups] = useState<TrendGroup[]>([])
  const [fetching, setLoading] = useState(false)
  const loading = fetching && selected.length > 0
  const [error, setError] = useState('')
  const [updated, setUpdated] = useState(0)
  const [saved, setSaved] = useState<Set<string>>(new Set())
  const [managerOpen, setManagerOpen] = useState(false)
  const [warnings, setWarnings] = useState<string[]>([])
  const [query, setQuery] = useState('')
  const [actions, setActions] = useState<Record<string, { pending?: boolean; error?: string; idea?: string }>>({})
  const [restricted, setRestricted] = useState(false)
  const [focusPlatform,setFocusPlatform]=useState('')
  const [savedOnly,setSavedOnly]=useState(false)
  const [compare,setCompare]=useState(false)
  const saving = useRef(new Set<string>())
  const requestId = useRef(0)
  const discoveryId = useRef(0)
  const initialized = useRef(false)

  const run = async (group: TrendGroup, item: TrendItem, index: number) => {
    const key = group.platform + ':' + item.id
    if (saving.current.has(key) || saved.has(key)) return
    saving.current.add(key)
    const update = (patch: typeof actions[string]) => setActions(prev => ({ ...prev, [key]: { ...prev[key], ...patch } }))
    update({ pending: true, error: '' })
    try {
      const idea = await createIdea({ ...owner, title: item.title, source: group.label,
        note: trendNote(group, item, index, !!error), status: 'pending' })
      setSaved(prev => new Set(prev).add(key))
      update({ idea: idea.id })
    } catch (e) {
      update({ error: readableIssue(e instanceof Error ? e.message : '', '未能确认结果，请先在选题库核对。') })
    } finally {
      update({ pending: false })
      saving.current.delete(key)
    }
  }

  const load = useCallback((pfs: string[], retryPlatforms?: string[]) => {
    const id = ++requestId.current
    if (!pfs.length) return
    fetchTrends((retryPlatforms ?? pfs).join(','), 15)
      .then((d) => {
        if (requestId.current !== id) return
        if (retryPlatforms) {
          const updates = new Map(d.trends.map(row => [row.platform, row]))
          if (retryPlatforms.some(key => !updates.has(key))) throw new Error('数据源已变更，请刷新热点列表')
          setGroups(prev => prev.map(row => updates.get(row.platform) ?? row))
        } else {
          setGroups(d.trends)
        }
        setUpdated(d.updated)
        setWarnings(d.warnings)
      })
      .catch((e: unknown) => {
        if (requestId.current !== id) return
        if (e instanceof ApiError && [401, 403].includes(e.status)) {
          setRestricted(true)
          setGroups([])
          setWarnings([])
          setUpdated(0)
          setError('当前没有查看热点的权限。请在运行服务的电脑上核对访问权限，再刷新。')
          return
        }
        setError(readableIssue(e instanceof Error ? e.message : '', '未能更新热点，请检查连接后刷新。'))
      })
      .finally(() => { if (requestId.current === id) setLoading(false) })
  }, [])

  const retry = (platforms: string[]) => {
    if (!selected.length) return
    setLoading(true)
    setError('')
    load(selected, platforms)
  }
  const discover = useCallback((addedId?: string) => {
    const id = ++discoveryId.current
    requestId.current++
    return fetchTrendSources().then((d) => {
      if (discoveryId.current !== id) return
      setRestricted(false)
      setSources(d.sources)
      setWarnings(d.warnings)
      const first = !initialized.current
      initialized.current = true
      setSelected(prev => first ? d.sources.filter(s => s.default || s.id === addedId).map(s => s.id)
        : d.sources.filter(s => s.id === addedId || prev.includes(s.id)).map(s => s.id))
      setGroups(prev => prev.filter(g => d.sources.some(s => s.id === g.platform)))
      setLoading(d.sources.length > 0)
      setReady(true)
    }).catch((e: unknown) => {
      if (discoveryId.current === id) {
        if (e instanceof ApiError && [401, 403].includes(e.status)) {
          setSources([])
          setGroups([])
          setRestricted(true)
          setUpdated(0)
        }
        setWarnings([])
        setError(e instanceof ApiError && [401, 403].includes(e.status)
          ? '当前没有查看数据源的权限。请在运行服务的电脑上核对访问权限，再刷新。'
          : readableIssue(e instanceof Error ? e.message : '', '无法加载热点来源，请检查连接后刷新。'))
      }
    })
  }, [])

  const refresh = (addedId?: string) => {
    setReady(false)
    setLoading(false)
    setError('')
    void discover(addedId)
  }
  const invalidate = useCallback(() => { requestId.current++; discoveryId.current++ }, [])
  useEffect(() => { void discover(); return invalidate }, [discover, invalidate])
  useEffect(() => { if (ready) load(selected) }, [load, selected, ready])
  useEffect(() => {
    if (!ready || error || loading || !groups.some(group => group.error?.code === 'busy')) return
    const busy = groups.filter(g => g.error?.code === 'busy').map(g => g.platform)
    const id = requestId.current
    const timer = window.setTimeout(() => {
      if (id !== requestId.current) return
      setLoading(true)
      load(selected, busy)
    }, 1500)
    return () => window.clearTimeout(timer)
  }, [groups, selected, load, loading, ready, error])

  const toggle = (k: string) => {
    requestId.current++
    setSelected(prev => prev.includes(k) ? prev.filter(x => x !== k) : [...prev, k])
    setGroups(prev => prev.filter(group => group.platform !== k))
    setLoading(true)
    setError('')
  }

  function sourceName(id: string, label: string) {
    const siblings = sources.filter(row => row.label === label)
    const index = siblings.findIndex(row => row.id === id)
    return siblings.length > 1 && index >= 0 ? label + ' · 来源 ' + (index + 1) : label
  }

  const matches = discoveryFilter(query)
  const issues = collectionIssues(groups, sources)
  const available = groups.filter(g => g.ok)
  const filtered = available.map(group => ({ ...group, rows: group.items.map((item, index) => ({ item, index }))
    .filter(({ item }) => (!savedOnly||saved.has(group.platform+':'+item.id))&&matches(group.label, item.title, trendHeat(item), item.url)) }))
  const ranked=filtered.filter(g=>g.rows.length||(!query?.trim()&&!savedOnly))
  const current=ranked.find(g=>g.platform===focusPlatform)||ranked[0]
  const shown=compare?ranked:ranked.filter(g=>g===current)
  const counts = ranked.reduce((n, group) => n + group.rows.length, 0)
  const total = available.reduce((n, group) => n + group.items.length, 0)
  const noMatches = !loading && (!!query?.trim()||savedOnly) && groups.some(g => g.items.length) && !filtered.some(g => g.rows.length)
  return (
    <div className="page-scroll trends-page discovery-page" aria-busy={loading}>
      <div className="page-head">
        <h1 className="page-title sm-mobile-title">热点雷达</h1>
        <div className="sm-actions">
          {updated > 0 && <span className="trend-count">
            {new Date(updated * 1000).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })} 查询
          </span>}
          <button className="sm-btn" disabled={restricted} onClick={() => setManagerOpen(true)}>数据源</button>
          <button className="sm-btn" onClick={() => { refresh() }} disabled={loading || (!ready && !error)}>
            <IconRefresh size={15} /> {loading ? '刷新中…' : '刷新'}
          </button>
        </div>
      </div>
      <p className="trend-sharing">热点来源共享 · {scope === 'local' ? '收藏到本地选题库' : '收藏与登记归当前经营账号'}</p>
      <ResearchSamples key={scope} groups={error||restricted?[]:groups}/>
      <div className="discovery-controls">
        <div className="trend-platforms trend-source-controls" role="group" aria-label="选择热点数据源">
          {sources.map(p => (
            <button key={p.id} className={`chip ${selected.includes(p.id) ? 'active' : ''}`}
              disabled={!ready || restricted} aria-pressed={selected.includes(p.id)} onClick={() => toggle(p.id)}>
              {sourceName(p.id, p.label)}</button>
          ))}
        </div>
        {available.some(g => g.items.length) && <input type="search" className="sm-field" aria-label="搜索热点" placeholder="搜索热点或来源"
          value={query} onChange={e => setQuery(e.target.value)} />}
      </div>
      {error && <div className="notice-error" role="alert">{error}</div>}
      {[...new Set(warnings)].map(warning => <div className="notice-error" role="status" key={warning}>
        {readableIssue(warning, '部分来源暂不可用，请打开数据源检查设置。')}</div>)}
      {!ready && !error && <div className="trend-platforms" role="status">正在加载数据源…</div>}
      {ready && !sources.length && <div className="discovery-empty">尚未启用数据源
        <button className="sm-btn" onClick={() => setManagerOpen(true)}>添加或启用数据源</button>
      </div>}
      {ready && !!sources.length && !selected.length && <div className="discovery-empty">选择上方来源查看热点
        <button className="sm-btn" onClick={()=>toggle(sources[0].id)}>查看{sources[0].label}</button></div>}
      {loading && !groups.length && <div className="trend-platforms" role="status">正在获取热点…</div>}
      {issues.map(({ code, message, affected, retryAt }) => {
        const labels = affected.map(group => group.label).join('、')
        const busy = code === 'busy'
        const isolation = code === 'isolation_failed'
        return <ContentPanel className="trend-issue" key={code} label={`${labels}热点列表`}
          header={<div className="trend-error-head"><span title={labels}>{labels}</span><small>采集状态</small></div>}>
          <div role="status">
            <h2>{isolation ? '本机采集受限' : busy ? '正在采集' : '热点更新失败'}</h2>

            <p>{isolation
              ? '请先核对已启用的来源，再检查本机环境。若问题持续，请联系工作区管理员。'
              : busy ? '正在等待采集结果，页面会自动更新。' : message}</p>
          </div>
          {!busy && <div className="sm-actions">
            {isolation && <button type="button" className="sm-btn"
              onClick={event => onOpenEnvironment(event.currentTarget)}>检查本机环境</button>}
            <RetryTrend key={retryAt} retryAt={retryAt} labels={labels} loading={loading || !ready}
              retry={() => retry(affected.map(group => group.platform))} />
          </div>}
        </ContentPanel>
      })}
      {available.length>0&&<div className="trend-view-tools">
        <nav className="discovery-segments" aria-label="榜单视图">
          <button aria-pressed={!compare} onClick={()=>setCompare(false)}>按来源浏览</button>
          <button aria-pressed={!!compare} onClick={()=>setCompare(true)}>并排对比</button>
        </nav>
        <span role="status">{ranked.length} 个来源 · {counts === total ? counts + ' 条热点' : '匹配 ' + counts + ' / ' + total + ' 条'}</span>
        <button className="sm-btn" aria-pressed={!!savedOnly} onClick={()=>setSavedOnly(!savedOnly)}>本次已收藏</button>
      </div>}
      {noMatches && <div className="discovery-empty" role="status">{savedOnly?'没有匹配的本次收藏':'没有匹配的热点'}
        <button className="sm-btn" onClick={() => {setQuery('');setSavedOnly(false)}}>清除搜索</button></div>}
      <div className="trend-workspace" data-compare={compare} data-index={!compare&&ranked.length>1}>
        {!compare&&ranked.length>1&&<nav className="trend-index" aria-label="查看已选来源">
          {ranked.map(g=><button key={g.platform} className="trend-switch" aria-current={g===current?'page':undefined} onClick={()=>setFocusPlatform(g.platform)}>
            <span>{sourceName(g.platform, g.label)}</span><small>{g.rows.length}</small>
            <small>{g.stale?'上次结果':g.fetched_at?
              new Date(g.fetched_at).toLocaleTimeString('zh-CN',{ hour:'2-digit',minute:'2-digit' }):'时间待核'}</small>
          </button>)}
        </nav>}
        <div className="trend-grid">
          {shown.map(g => (
            <ContentPanel key={g.platform} className="trend-col" label={`${g.label}热点列表`} header={
              <div className="trend-col-head">
                <span className="trend-source-label" title={g.label}>{sourceName(g.platform, g.label)}</span>
                <span className="trend-count">{g.rows.length} 条</span>
              </div>}>
              <div className="trend-source-status">
                <span>{g.stale || g.error || error ? '上次可用记录' : '更新于'}
                  {g.fetched_at && ` · ${trendTime(g.fetched_at)}`}</span>
              </div>
              {g.items.length === 0 && !loading && <div className="trend-empty">
                {g.stale || g.error || error ? '上次采集时没有热点' : '暂无热点'}</div>}
              {g.rows.map(({ item: it, index: i }) => {
                const key = g.platform + ':' + it.id
                const state = actions?.[key]
                const heat = trendHeat(it)
                return <div key={it.id} className="trend-item" aria-busy={state?.pending}>
                  <span className={`trend-rank ${i < 3 ? 'top' : ''}`}>{i + 1}</span>
                  <div className="trend-main">
                    <a className="trend-title" href={it.url || undefined} target="_blank" rel="noreferrer"
                      title={it.title}>{it.title}</a>
                    <div className="trend-facts">
                      {heat && <span className="trend-hot">{heat}</span>}
                      {it.published_at && <span>发布于 {trendTime(it.published_at)}</span>}
                      {!it.url && <span>暂无原链</span>}
                    </div>
                    {state?.error && <span className="trend-action-error" role="alert">{state.error}</span>}
                    {state?.idea && <button className="sm-btn sm-btn--ghost" onClick={() => openSavedIdea(state.idea!)}>打开已收藏选题</button>}
                  </div>
                  <div className="trend-item-actions">
                    <button className="trend-save" title={saved.has(key) ? '已收藏到选题库' : '收藏到选题库'}
                      aria-label={`${saved.has(key) ? '已收藏' : '收藏选题'}：${it.title}`}
                      disabled={state?.pending || saved.has(key)} onClick={() => run(g, it, i)}>
                      {saved.has(key) ? <IconCheck size={15} /> : <IconBookmark size={15} />}
                      {state?.pending ? '保存中' : saved.has(key) ? '已收藏' : '收藏'}
                    </button>
                    <SourceReference source={sources.find(source=>source.id===g.platform)?.type==='rss'?'rss':'trend'}
                      producer={g.platform} objectId={it.id} snapshot={g.fetched_at || undefined}
                      disabled={!!g.stale || !!g.error || !g.fetched_at || loading || !!error} label="登记信号" title={it.title}/>
                    <button className="trend-use" title="做成内容" aria-label={`做成内容：${it.title}`}
                      onClick={() => onUseTopic(it.title, trendNote(g, it, i, !!error))}>
                      <IconChat size={15} />创作
                    </button>
                  </div>
                </div>
              })}
            </ContentPanel>
          ))}
        </div>
      </div>
      {managerOpen && <TrendSourcesDialog onClose={() => setManagerOpen(false)} onChanged={(addedId) => {
        refresh(addedId)
      }} />}
    </div>
  )
}
