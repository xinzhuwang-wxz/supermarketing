import ManuscriptFeedback from './ManuscriptFeedback'
import { useEffect, useMemo, useState } from 'react'
import { request } from '../lib/api'
import { localTime, publicationWindows, workWindow } from './insightMetrics'
import { feedbackPeriods, rehearsalWindow } from './feedbackWindows'
import type { PlanningAccount } from './planningAccount'

type Snapshot = Parameters<typeof workWindow>[1] & {
  manuscriptId?: string
  simulatedAt?: string
  actualTitle: string
  versionId: string | null
  operationId?: string
  bindingGeneration?: number
}
type Reading = Parameters<typeof workWindow>[3][number] & { value: number | null; denominatorValue: number | null }
type Pending = {
  simulation?: boolean
  deliveryId: string
  versionId: string
  workId: string
  campaignId: string
  bindingGeneration: number
  title: string
  action: string | null
  linked: number
}
type Data = {
  simulations?: Snapshot[]
  pending: Pending[]
  accountId: string
  generation: number
  publications: Snapshot[]
  observations: Reading[]
}

export type FeedbackEntry = {
  accountId: string
  scheduleId: string
  dueAt: string
  publicationId: string
  title: string
  windowLabel: string
  status: string
}

export default function CalendarFeedback({ account, onItems }: {
  account: PlanningAccount
  onItems: (items: FeedbackEntry[]) => void
}) {
  const [data, setData] = useState<Data>()
  const [error, setError] = useState('')
  const [view,setView]=useState<'all'|'todo'|'simulation'>('all')
  const [query,setQuery]=useState('')
  const [revision, setRevision] = useState(0)
  const [now, setNow] = useState(Date.now)
  const { accountId, bindingGeneration } = account
  useEffect(() => {
    const refresh = (event: StorageEvent) => {
      if (event.key === 'sm:feedback-change' && event.newValue?.startsWith(accountId + ':')) setRevision(n=>n+1)
    }
    window.addEventListener('storage', refresh)
    return () => window.removeEventListener('storage', refresh)
  }, [accountId])
  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    const url = '/api/feedback/calendar?accountId=' + encodeURIComponent(accountId) + '&generation=' + bindingGeneration
    request<Data>(url, { signal }).then((view) => {
      if (signal.aborted) return
      if (view.accountId !== accountId || view.generation !== bindingGeneration) throw Error('请重新核对账号和绑定')
      setData(view)
      setError('')
      setNow(Date.now())
    }).catch((reason) => {
      if (signal.aborted) return
      setData(undefined)
      setError(reason instanceof Error ? reason.message : '无法读取反馈')
    })
    return () => controller.abort()
  }, [accountId, bindingGeneration, revision])
  const rows = useMemo(() => {
    const items: FeedbackEntry[] = []
    for (const pub of data?.publications ?? []) {
      if (!data || pub.accountId !== accountId) continue
      for (const period of publicationWindows(pub, now)) {
        const { latest } = workWindow(accountId, pub, data.publications, data.observations, period.start, period.end)
        const known = [...latest.values()].filter(r => r.value != null && (r.metric !== 'engagement_rate' || !!r.denominatorValue)).length
        const status = !period.ready ? '观察中' : !latest.size ? '到期待回填' :
          known === latest.size ? '已录 ' + known + ' 项' : '缺 ' + (latest.size - known) + ' 项待核'
        items.push({ accountId, publicationId: pub.publicationId, scheduleId: pub.publicationId + ':' + period.end,
          dueAt: period.end, title: pub.actualTitle, windowLabel: period.label, status })
      }
    }
    items.sort((a,b) => Date.parse(a.dueAt) - Date.parse(b.dueAt))
    return items
  }, [accountId, data, now])
  useEffect(() => {
    onItems(rows)
    const next = rows.find(row => Date.parse(row.dueAt) > now)
    const deadline = Math.min(next ? Date.parse(next.dueAt) : Infinity,
      ...(data?.simulations ?? []).flatMap(pub => feedbackPeriods(pub,
        now).filter(period => !period.ready).map(period => Date.parse(period.end))))
    if (!Number.isFinite(deadline)) return
    const timer = window.setTimeout(() => setNow(Date.now()), Math.max(1, deadline - Date.now() + 1))
    return () => window.clearTimeout(timer)
  }, [rows, data, now, onItems])

  const actual = data?.publications.filter(pub => pub.accountId === accountId && ['manual','import'].includes(pub.source)) ?? []
  const missing = actual.filter(pub => !publicationWindows(pub, now).length)
  const pending = rows.filter(row => row.status.includes('待'))
  const simulations = data?.simulations?.filter(pub => pub.accountId === accountId && pub.source === 'simulation') ?? []
  const prepared = data?.pending.filter(row => row.simulation) ?? []
  const active = data?.pending.filter(row => !row.simulation) ?? []
  const matches=(text:string)=>text.toLowerCase().includes(query.trim().toLowerCase())
  const articles=actual.filter(p=>matches(p.actualTitle)&&(view!=='todo'||missing.includes(p)||pending.some(r=>r.publicationId===p.publicationId)))
  const deliveries=active.filter(p=>matches(p.title))
  const rehearsalPosts=simulations.filter(p=>matches(p.actualTitle))
  const rehearsalDeliveries=prepared.filter(p=>matches(p.title))
  return <>
    <div className="schedule-heading">
      <h2>{account.displayName} · 发表后观察</h2>
      <button className="sm-btn" onClick={()=>setRevision(n=>n+1)}>刷新反馈</button>
    </div>
    {bindingGeneration!=null&&<ManuscriptFeedback key={revision} account={accountId} generation={bindingGeneration}/>}
    {error&&<p role="alert">{error}</p>}
    {!data&&!error&&<p role="status">正在核对作品和观察窗口…</p>}
    <div className="cal-review-tools">
      <nav className="cal-views" aria-label="回访范围">
        <button className="sm-btn" aria-pressed={view==='all'} onClick={()=>setView('all')}>实际发表</button>
        <button className="sm-btn" aria-pressed={view==='todo'} onClick={()=>setView('todo')}>待跟进</button>
        <button className="sm-btn" aria-pressed={view==='simulation'} onClick={()=>setView('simulation')}>演练回访</button>
      </nav>
      <input type="search" className="sm-field" aria-label="搜索回访作品" placeholder="搜索作品标题" value={query} onChange={e=>setQuery(e.target.value)}/>
    </div>
    {view!=='simulation'&&<section className="cal-planner cal-observe">
      <h3>{pending.length} 个窗口待核 · {missing.length} 篇待补时间 · {active.length} 份交付待跟进</h3>
      {!articles.length&&!deliveries.length&&!!data&&!!(active.length+actual.length)&&<p>{query?'没有符合搜索的作品':'当前没有待跟进的作品'}</p>}
      <p>按实际发表时刻起算，日历标在窗口结束日。请按原始凭据回填，无法核实的数值留空。</p>
      {deliveries.map(item => <article key={item.deliveryId}>
        <a href={'#/ideas/campaign/' + item.campaignId + '/' + item.workId + '/' + item.versionId}>{item.title} · 查看原交付</a>
        <p>{item.action === 'confirm' ?
          item.linked ? '已填链接，待登记实发快照' : '已人工登记，待补作品链接' :
          item.action === 'handoff' ? '已交接，发表待确认' : '已备包，交接待确认'}
        {item.bindingGeneration !== bindingGeneration && ' · 原绑定已变化，请先核对'}</p>
      </article>)}
      {data && !actual.length && <p>尚无实发快照。<a href="#/improvements">登记已发表作品</a></p>}
      {articles.map(pub => <article key={pub.publicationId}>
        <a href={'#/improvements/publication/' + pub.publicationId}>{pub.actualTitle}</a>
        <p>{pub.manuscriptId?'日历人工声明 · 平台未核验':pub.versionId ? '交付版本' : '渠道操作'}
          {pub.bindingGeneration !== bindingGeneration && ' · 原绑定已变化，请先核对'}</p>
        {missing.includes(pub) ? <p>实际发表时间待补，暂不计算窗口。</p> :
          <><p>发表于 {localTime(pub.publishedAt!)}</p>
            {rows.filter(row => row.publicationId === pub.publicationId).map(row =>
              <p key={row.scheduleId}>{row.windowLabel} · {localTime(row.dueAt)} · {row.status}</p>)}</>}
      </article>)}
    </section>}
    {view==='simulation'&&<section className="cal-planner cal-observe">
      <h3>演练回访 · {simulations.length} 份快照 · {prepared.length} 份待登记</h3>
      {!rehearsalPosts.length&&!rehearsalDeliveries.length&&!!data&&<p>{query?'没有符合搜索的演练作品':'暂无演练记录'}</p>}
      <p>演练时间与指标单独核对，不计入实际发表日历。</p>
      {rehearsalDeliveries.map(item => <article key={item.deliveryId}><a href={'#/ideas/campaign/' + item.campaignId + '/' + item.workId + '/' + item.versionId}>
        {item.title} · 查看演练交付</a></article>)}
      {rehearsalPosts.map(pub => <article key={pub.publicationId}>
        <a href={'#/improvements/publication/' + pub.publicationId}>演练 · {pub.actualTitle}</a>
        <p>{pub.simulatedAt ? '演练时刻 ' + localTime(pub.simulatedAt) : '待补演练时间'}</p>
        {feedbackPeriods(pub, now).map((period) => {
          const { latest } = rehearsalWindow(pub, data?.observations ?? [], period.start, period.end)
          const missing = [...latest.values()].filter(row => row.value == null || row.metric === 'engagement_rate' && !row.denominatorValue).length
          return <p key={period.label}>{period.label} · {localTime(period.end)} · {!period.ready ? '演练中' :
            !latest.size ? '待演练回填' : missing ? '缺 ' + missing + ' 项待核' : '演练已录 ' + latest.size + ' 项'}</p>
        })}
      </article>)}
    </section>}</>
}
