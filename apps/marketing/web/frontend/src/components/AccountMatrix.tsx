import { useEffect, useRef, useState } from 'react'
import { onAccountDirectoryChange, onAccountBindingChange, onAccountSelectionChange, request } from '../lib/api'
import { PLATFORMS } from '../lib/publicationPlatforms'
import { IconChevron, IconSearch } from './icons'
import { amount } from './insightMetrics'
import { AccountFilters } from './AccountOverview'
import { emptyFacets, type Facets, type Overview } from '../lib/accountOverview'
import './Insights.css'
import './AccountMatrix.css'

type Delivery = { run: string; work: string }
type Decision = { state: string; reason: string; next_review: string }
type Matrix = {
  active?: { id: string; name: string; platform: string; generation: number }
  total: number
  offset: number
  signals: number
  adopted: number
  accounts: {
    id: string
    name: string
    platform: string
    bound?: boolean
    overview?: Overview
    duplicate?: boolean
    prefix?: string
    revision: number
    generation: number
    decision?: Decision
    delivery?: Delivery
  }[]
  options?: Record<keyof Facets, string[]>
  backlog: Record<string, number>
}
const states: Record<string, string> = {
  ready: '可执行', waiting: '缺素材', deferred: '延期', adopted: '已采用', expired: '已逾期',
  needs_reevaluation: '待重评', none: '尚无分配',
}
const queues = [
  ['unmatched', '待匹配机会'], ['unallocated', '待分配机会'], ['materialWait', '缺素材工作'],
  ['pendingAdoption', '待采用工作'], ['localNodes', '待处理本地节点'], ['localFailures', '失败或停止节点'],
  ['modelWait', '等待模型节点'], ['humanWait', '待人工节点'], ['externalWait', '待外部核查节点'],
]
const size = 25
const platformName = (key: string) => PLATFORMS.find(p => p.key === key)?.label ?? key

export default function AccountMatrix({ onDirectory, refreshSignal }: { onDirectory?: () => void; refreshSignal?: number }) {
  const [position] = useState<{
    offset: number
    query: string
    decision: string
    facets: Facets
    binding: string
    id: string
  } | undefined>(() => window.history.state?.smMatrix)
  const returning = useRef(position)
  const [queuesOpen, setQueuesOpen] = useState(false)
  const [filtersOpen, setFiltersOpen] = useState(false)
  const [detail, setDetail] = useState('')
  const pageChanged = useRef(false)
  const results = useRef<HTMLDivElement>(null)
  const [offset, setOffset] = useState(position?.offset ?? 0)
  const section = useRef<HTMLElement>(null)
  const [revision, setRevision] = useState(0)
  const [data, setData] = useState<Matrix | null>(null)
  const [unavailable, setUnavailable] = useState(false)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const [opening, setOpening] = useState('')
  const [delivery, setDelivery] = useState<{ account: string } & Delivery | null>(null)
  const [facets, setFacets] = useState(position?.facets ?? emptyFacets)
  const [bindingFilter, setBindingFilter] = useState(position?.binding ?? '')
  const [query, setQuery] = useState(position?.query ?? '')
  const [decision, setDecision] = useState(position?.decision ?? '')
  const openRequest = useRef<AbortController | null>(null)

  function remember(id: string) {
    window.history.replaceState({ ...window.history.state, smMatrix: { offset, query, decision, facets, binding: bindingFilter, id } }, '')
  }

  async function openAccount(row: Matrix['accounts'][number], item?: Delivery) {
    const account = row.id
    if (openRequest.current) return
    const controller = new AbortController()
    openRequest.current = controller
    const { signal } = controller
    setOpening(account)
    setDelivery(null)
    setError('')
    try {
      if (data?.active?.id !== account) {
        const selected = await request<{ accountId: string }>('/api/operating-accounts/' + account + '/select', {
          method: 'POST', signal, headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            active: data?.active?.id ?? null, generation: data?.active?.generation ?? null,
            targetGeneration: row.generation, targetRevision: row.revision,
          }),
        })
        if (selected.accountId !== account) throw new Error('切换失败，请核对经营账号')
      }
      const live = await request<{ active: string | null }>('/api/operating-accounts?limit=0', { signal })
      if (signal.aborted) return
      if (live.active !== account) throw new Error('选中账号不一致，请核对经营账号')
      if (item) setDelivery({ account, ...item })
      else {
        remember(account)
        window.location.assign('#/profile?package=account')
      }
    } catch (e) { if (!signal.aborted) setError(e instanceof Error ? e.message : '无法打开账号') }
    finally { if (openRequest.current === controller) { openRequest.current = null; setOpening('') } }
  }
  function loadPage(nextOffset: number) {
    setDelivery(null)
    setError('')
    setLoading(true)
    setDetail('')
    setOffset(nextOffset)
    setRevision(n => n + 1)
  }
  useEffect(() => {
    function reset() {
      setDelivery(null)
      setData(null)
      setLoading(true)
      setError('')
      setRevision(n => n + 1)
    }
    const selection = onAccountSelectionChange(reset)
    const binding = onAccountBindingChange(reset)
    const directory = onAccountDirectoryChange(reset)
    const pending = openRequest
    return () => { selection(); binding(); directory(); pending.current?.abort() }
  }, [])
  useEffect(() => {
    if (!data || loading) return
    if (pageChanged.current) {
      pageChanged.current = false
      results.current?.focus({ preventScroll: true })
      results.current?.scrollIntoView({ block: 'start' })
    }
    const id = returning.current?.id ?? delivery?.account
    if (returning.current) {
      returning.current = undefined
      const { smMatrix: _position, ...other } = window.history.state ?? {}
      window.history.replaceState(other, '')
    }
    if (!id) return
    const row = Array.from(section.current?.querySelectorAll<HTMLElement>('[data-matrix-account]') ?? [])
      .find(element => element.dataset.matrixAccount === id)
    const target = row ?? section.current
    row?.focus({ preventScroll: true })
    target?.scrollIntoView({ block: 'center' })
  }, [data, loading, delivery])
  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    const params = new URLSearchParams({ offset: String(offset), limit: String(size) })
    Object.entries({ ...facets, binding: bindingFilter, query: query.trim(), decision }).forEach(([key, value]) => {
      if (value) params.set(key, value)
    })
    const timer = window.setTimeout(async () => {
      try {
        const value = await request<Matrix>('/api/account-matrix?' + params, { signal })
        if (signal.aborted) return
        if (offset && offset >= value.total) {
          setOffset(Math.max(0, Math.ceil(value.total / size) - 1) * size)
          return
        }
        setData(value)
        setUnavailable(false)
      } catch (e) {
        if (signal.aborted) return
        setUnavailable(true)
        setError(e instanceof Error ? e.message : '无法读取矩阵')
      }
      setLoading(false)
    }, query.trim() ? 200 : 0)
    return () => { window.clearTimeout(timer); controller.abort() }
  }, [offset, revision, facets, bindingFilter, query, decision, refreshSignal])

  function clearFilters() {
    setQuery('')
    setDecision('')
    setFacets(emptyFacets)
    setBindingFilter('')
    loadPage(0)
  }

  function changePage(next: number) {
    pageChanged.current = true
    loadPage(next)
  }

  const busy = !!opening || loading
  const activeFilters = [decision, bindingFilter, ...Object.values(facets)].filter(Boolean).length
  const filtered = !!(query || activeFilters)
  const current = data?.active
  return <section ref={section} className="card insight account-matrix" aria-label="账号经营矩阵">
    {!onDirectory && <header className="mx-head">
      <div>
        <h2>账号经营矩阵</h2>
        {data && <p>{current ? '当前账号 · ' + platformName(current.platform) + ' · ' + current.name : '未选择经营账号'}</p>}
      </div>
      <button type="button" className="sm-btn" disabled={busy} onClick={() => loadPage(offset)}>刷新矩阵</button>
    </header>}
    {error && <p role="alert">{error}{unavailable && data && ' · 上次读取的列表已停用，请刷新矩阵'}</p>}
    {!data && loading && <p role="status">正在读取账号矩阵…</p>}
    {data && <>
      <div className="mx-summary">
        <dl aria-label="全部账号工作汇总">
          <div><dt>全部信号</dt><dd>{amount(data.signals)}</dd></div>
          <div><dt>待执行</dt><dd>{amount(data.backlog.readyWork)}</dd></div>
          <div><dt>缺素材</dt><dd>{amount(data.backlog.materialWait)}</dd></div>
          <div><dt>待人工</dt><dd>{amount(data.backlog.humanWait)}</dd></div>
          <div><dt>已采用</dt><dd>{amount(data.adopted)}</dd></div>
        </dl>
        <button type="button" className="sm-btn" aria-expanded={queuesOpen} onClick={() => setQueuesOpen(!queuesOpen)}>
          {queuesOpen ? '收起待办' : '待办明细'}
        </button>
      </div>
      {queuesOpen && <dl className="matrix-queues">{queues.map(([key, label]) =>
        <div key={key}><dt>{label}</dt><dd>{amount(data.backlog[key])}</dd></div>)}</dl>}
      {!data.total && !filtered && !loading && !unavailable ? <p>还没有经营账号。{onDirectory
        ? <button type="button" className="sm-btn" onClick={onDirectory}>前往建档</button>
        : <a href="#/accounts">前往建档</a>}</p> : <>
        <div className="mx-search">
          <label>
            <IconSearch size={16}/>
            <input type="search" className="sm-field" aria-label="搜索全部账号" placeholder="名称、定位或本号受众"
              maxLength={240} disabled={!!opening} value={query} onChange={(e) => { setQuery(e.target.value); loadPage(0) }}/>
          </label>
          <button type="button" className="sm-btn" aria-expanded={filtersOpen} onClick={() => setFiltersOpen(open => !open)}>
            筛选{activeFilters ? ' · ' + activeFilters : ''}<IconChevron size={14}/>
          </button>
        </div>
        <div className="mx-filters" hidden={!filtersOpen}>
          {data.options && <AccountFilters values={facets} options={data.options} platformName={platformName}
            disabled={!!opening} onChange={(next) => { setFacets(next); loadPage(0) }}/>}
          <select className="sm-field" aria-label="矩阵绑定状态" value={bindingFilter} disabled={!!opening}
            onChange={(e) => { setBindingFilter(e.target.value); loadPage(0) }}>
            <option value="">全部绑定状态</option><option value="bound">已绑定</option><option value="unbound">待绑定</option>
          </select>
          <select className="sm-field" aria-label="筛选最近决定" disabled={!!opening} value={decision}
            onChange={(e) => { setDecision(e.target.value); loadPage(0) }}>
            <option value="">全部决定</option>
            {Object.entries(states).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
          </select>
        </div>
        <div className="mx-results" ref={results} tabIndex={-1}>
          <p role="status">{loading ? '正在读取账号矩阵…' : unavailable ? '读取失败' : data.total
            ? (filtered ? '筛选结果' : '全部账号') + ' · ' + (data.offset + 1) + '–' + (data.offset + data.accounts.length) + ' / ' + data.total
            : '没有匹配账号，请调整筛选条件'}</p>
          {filtered ? <button className="sm-btn sm-btn--ghost" type="button" disabled={!!opening} onClick={clearFilters}>清除筛选</button>
            : <a href="#/ideas" onClick={() => remember(data.accounts[0]?.id ?? '')}>查看分配</a>}
        </div>
        {data.accounts.length > 0 && <div className="mx-columns" aria-hidden="true">
          <span>账号与定位</span><span>最近分配与复评</span><span>操作</span>
        </div>}
        <div aria-busy={loading}>
          {data.accounts.map((a) => {
            const selected = a.id === current?.id
            const expanded = detail === a.id
            const info = a.overview
            const state = a.decision?.state ?? 'none'
            return <article key={a.id} data-matrix-account={a.id} aria-current={selected} tabIndex={-1} className="mx-row">
              <div>
                <h3>{a.name}{selected && <span className="mx-current">当前</span>}</h3>
                <p>{platformName(a.platform)}{a.bound !== undefined && (a.bound ? ' · 已绑定' : ' · 待绑定')}
                  {a.duplicate && ' · ' + (a.prefix ?? a.id.slice(0,8))}</p>
                {info && <p className="mx-preview">{[info.brand, info.group, info.positioning].filter(Boolean).join(' · ')}</p>}
              </div>
              <div>
                <span className="mx-state" data-state={state}>{states[state] || state}</span>
                {a.decision && <p className="mx-preview">{a.decision.reason}</p>}
                {a.decision?.next_review && <p>复评 · {a.decision.next_review}</p>}
              </div>
              <div className="mx-actions">
                <button type="button" className="sm-btn" disabled={busy || unavailable} onClick={() => openAccount(a)}>
                  {opening === a.id ? '切换中…' : selected ? '查看账号包' : '切换并查看账号包'}
                </button>
                <button type="button" className="sm-btn" aria-expanded={expanded} onClick={() => setDetail(expanded ? '' : a.id)}>
                  {expanded ? '收起' : '详情'}
                </button>
                {a.delivery && <button type="button" className="sm-btn" disabled={busy || unavailable}
                  onClick={() => openAccount(a, a.delivery)}>{selected ? '查看最近交付' : '切换账号并查看最近交付'}</button>}
              </div>
              {expanded && <div className="mx-detail">
                <p>账号 ID · {a.id}</p>
                {!a.delivery && <p>暂无已采用的交付记录</p>}
                <p>{info ? ['账号包 v' + info.version, info.brand, info.group, info.deliveryMode && '偏好' + info.deliveryMode].filter(Boolean).join(' · ') : '尚未启用账号包'}</p>
                {info?.positioning && <p>定位 · {info.positioning}</p>}
                {info?.goal && <p>目标 · {info.goal}</p>}
                {info?.audience && <p>受众 · {info.audience}</p>}
                {info?.rules?.map((rule, i) => <p key={i}>规则 · {rule}</p>)}
                {a.decision && <p>决定依据 · {a.decision.reason}</p>}
              </div>}
              {selected && delivery?.account === a.id && delivery.work === a.delivery?.work && delivery.run === a.delivery?.run &&
                <div className="mx-detail" role="status">
                  <p>采用工作 · {delivery.work}</p>
                  {(['body', 'cover'] as const).map(node => <a key={node} download
                    href={location.pathname.replace(/\/index\.html$|\/$/g, '') + '/api/operating-accounts/' + a.id +
                      '/works/' + delivery.work + '/runs/' + delivery.run + '/artifacts/' + node}>
                    {node === 'body' ? '下载正文' : '下载封面'}
                  </a>)}
                </div>}
            </article>
          })}
        </div>
        {data.total > size && <div className="mx-pages">
          <button type="button" className="sm-btn" disabled={busy || unavailable || !data.offset} onClick={() => changePage(data.offset - size)}>上一页账号</button>
          <span>{data.offset / size + 1} / {Math.ceil(data.total / size)}</span>
          <button type="button" className="sm-btn" disabled={busy || unavailable || data.offset + size >= data.total} onClick={() => changePage(data.offset + size)}>下一页账号</button>
        </div>}
      </>}
    </>}
  </section>
}
