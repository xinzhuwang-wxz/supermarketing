import { useCallback, useLayoutEffect, useRef, useState } from 'react'
import { ApiError, onAccountSelectionChange, onAccountBindingChange, request } from '../lib/api'
import { PLATFORMS } from '../lib/publicationPlatforms'
import AnalyticsReadiness, { type Readiness } from './AnalyticsReadiness'
import FeedbackPanel from './FeedbackPanel'
import { amount, change, interval, localTime, metrics, windows, type Sample, type WindowKey } from './insightMetrics'
import type { OperatingAccount } from './OperatingAccounts'
import './Insights.css'

type AccountList = { active: string | null; accounts: OperatingAccount[] }

function Trends({ sample }: { sample: Sample }) {
  const [window, setWindow] = useState<WindowKey>('last')
  const base = sample.growth[window]
  return <>
    <div className="insight-windows" role="group" aria-label="对比窗口">
      {windows.map(([id, label]) => <button type="button" key={id} aria-pressed={id === window}
        onClick={() => setWindow(id)}>{label}</button>)}
    </div>
    <div aria-live="polite">
      <dl className="insight-metrics" data-long={metrics.some(([key]) => amount(sample.current[key]).length > 8)}>{metrics.map(([key, label]) => {
        const delta = change(sample.growth, window, key)
        return <div key={key}>
          <dt>{label}</dt>
          <dd>{sample.current[key]==null?'暂无数据':amount(sample.current[key])}</dd>
          <dd className="insight-change" data-direction={delta.direction}>{delta.text}
            {delta.direction&&<div className="insight-scale" aria-hidden="true"><div style={{ width:delta.width+'%' }}/></div>}
          </dd>
        </div>
      })}</dl>
      <p>{base ? '距对比记录 ' + interval(base.since_days) + '，显示净变化。' : '暂无更早的记录，可切换区间查看。'}</p>
    </div>
    <details>
      <summary>各时段变化</summary>
      <table className="insight-table insight-growth" aria-label="本号指标各时段变化">
        <thead><tr><th scope="col">窗口</th>{metrics.map(([id, label]) => <th scope="col" key={id} aria-label={label + '变化'}>{label}</th>)}
          <th scope="col">间隔</th></tr></thead>
        <tbody>{windows.map(([id, label]) => {
          const row = sample.growth[id]
          return <tr key={id} aria-current={id === window}>
            <th scope="row">{label}</th>
            {row ? <>
              {metrics.map(([key]) => {
                const delta = change(sample.growth, id, key)
                return <td key={key} data-direction={delta.direction}>
                  {delta.text}
                  {delta.direction && <div className="insight-scale" aria-hidden="true">
                    <div style={{ width: delta.width + '%' }} />
                  </div>}
                </td>
              })}
              <td>{interval(row.since_days)}</td>
            </> : <td colSpan={4}>无基线</td>}
          </tr>
        })}</tbody>
      </table>
      <p>横条按列比较变化幅度，中心为零。每个窗口取起点或之前最近的记录，实际间隔可能更长。</p>
      <p>最后更新于 {localTime(sample.current.observedAt)}</p>
    </details>
  </>
}

function AccountAnalytics({ account }: { account: OperatingAccount }) {
  const { accountId, bindingGeneration, bound } = account
  const [sample, setSample] = useState<Sample | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState<'collect' | 'saved' | null>(bound ? 'saved' : null)
  const [readiness, setReadiness] = useState<Readiness | null>(null)
  const pending = useRef<AbortController | null>(null)

  const read = useCallback((mode: 'collect' | 'saved') => {
    pending.current?.abort()
    const controller = new AbortController()
    pending.current = controller
    const endpoint = mode === 'saved' ? 'analytics-history' : 'analytics'
    request<Sample | null>(
      '/api/operating-accounts/' + accountId + '/' + endpoint + '?generation=' + bindingGeneration,
      { signal: controller.signal },
    ).then((value) => {
      if (controller.signal.aborted) return
      if (value && (value.accountId !== accountId || value.generation !== bindingGeneration)) {
        setSample(null)
        throw new Error('账号或授权已变更，请刷新后核对账号')
      }
      setSample(value)
    }).catch((cause) => {
      if (controller.signal.aborted) return
      if (cause instanceof ApiError && cause.status < 500) setSample(null)
      setError(cause instanceof Error ? cause.message : String(cause))
    }).finally(() => {
      if (!controller.signal.aborted) setBusy(null)
    })
  }, [accountId, bindingGeneration])

  function refresh(mode: 'collect' | 'saved') {
    setBusy(mode)
    setError('')
    read(mode)
  }

  // Only the local history may load on entry. Collection can contact the platform and record a snapshot.
  useLayoutEffect(() => {
    if (bound) read('saved')
    return () => pending.current?.abort()
  }, [read, bound])

  const bindingLabel = readiness?.mode === 'simulation' ? '本地演练' : readiness?.mode === 'live' ? '平台账号' : '授权待核对'
  return <>
    <header className="sm-actions insight-head">
      <div>
        <h3 className="sm-section-title">{account.displayName}</h3>
        <p>{PLATFORMS.find(p => p.key === account.platform)?.label ?? account.platform} · {bound?bindingLabel:'尚未连接'}</p>
      </div>
      <a href="#/accounts">{bound ? '管理账号' : '绑定身份'}</a>
    </header>
    {sample && <>
      <p>{sample.source==='已保存的本号统计'?'已保存':sample.source==='本地模拟绑定快照'?'演练数据':'平台采集'} · 共 {sample.count} 次 ·{' '}
        <time dateTime={sample.current.observedAt}>{localTime(sample.current.observedAt)}</time></p>
      <Trends sample={sample}/>
    </>}
    {!bound && <p>尚未绑定平台身份。可在下方登记人工发表的作品和指标。</p>}
    {bound && !sample && !busy && !error && <p>还没有统计记录。读取后可查看粉丝、获赞和作品数。</p>}
    {busy && <p role="status">{busy === 'saved' ? '正在读取已保存的统计…' : '正在读取并保存账号统计…'}</p>}
    {error && <p role="alert">{error}{sample && ' · 保留上次读取结果'}</p>}
    <div className="sm-actions insight-controls">
      {bound && <>
        <button type="button" className="sm-btn sm-btn--primary" disabled={!!busy || readiness?.status !== 'ready'}
          onClick={() => refresh('collect')}>{readiness?.mode==='simulation'?'读取演练数据':'读取账号统计'}</button>
        <button type="button" className="sm-btn" disabled={!!busy} onClick={() => refresh('saved')}>查看已存数据</button>
      </>}
      <AnalyticsReadiness accountId={accountId} bindingGeneration={bindingGeneration} onChecked={setReadiness} autoCheck={bound}/>
    </div>
    <FeedbackPanel account={accountId} bindingGeneration={bindingGeneration}/>
  </>
}

export default function ScopedAnalytics() {
  const [active, setActive] = useState<OperatingAccount | null>()
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  useLayoutEffect(() => {
    let pending: AbortController
    let current: string | undefined
    const clear = () => {
      pending?.abort()
      pending = new AbortController()
      const { signal } = pending
      current = undefined
      setActive(undefined)
      setError('')
      request<AccountList>('/api/operating-accounts', { signal }).then((list) => {
        if (signal.aborted) return
        const selected = list.accounts.find(a => a.accountId === list.active)
        if (list.active && !selected) throw new Error('请核对当前经营账号')
        current = selected?.accountId
        setActive(selected ?? null)
      }).catch((cause) => { if (!signal.aborted) setError(cause instanceof Error ? cause.message : String(cause)) })
    }
    clear()
    const stopSelection = onAccountSelectionChange(clear)
    const stopBinding = onAccountBindingChange((id) => { if (!current || current === id) clear() })
    return () => { pending.abort(); stopBinding(); stopSelection() }
  }, [retry])

  return <section className="insight" aria-label="当前经营账号统计">
    {error ? <p role="alert">{error} <button className="sm-btn" onClick={() => setRetry(n => n + 1)}>重新读取账号</button></p>
      : active === undefined ? <p role="status">正在读取经营账号…</p>
        : active ? <AccountAnalytics key={active.accountId + ':' + active.bindingGeneration} account={active}/>
          : <p>先<a href="#/accounts">选择经营账号</a>，查看本号统计、作品反馈和窗口报告。</p>}
  </section>
}
