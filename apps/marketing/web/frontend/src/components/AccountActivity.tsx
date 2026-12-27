import { lazy, Suspense, useEffect, useState } from 'react'
import { request } from '../lib/api'
import { accountError } from '../lib/accountOverview'
import type { Delivery } from './ManualCreativeDelivery'

const History = lazy(async () => ({ default: (await import('./ManualCreativeDelivery')).HandoffHistory }))
type Receipt = Delivery & { workId: string; subjectAtExport?: string }

type Scope = { account: string; generation: number; platform: string }
type Work = {
  work: string
  campaign: string
  title: string
  state: string
  opportunity: string
  version?: string
  number?: number
  run?: string
  package?: number
  adopted?: { version: string; number: number; run: string; operation: string }
  delivery?: { id: string; generation: number; subject?: string; version: string; number: number }
}
type Activity = { accountId: string; generation: number; items: Work[] }
type Permission = { accountId: string; generation: number; action: string; mode: string }

export function ActionChecks({ account, generation, platform, previous }: Scope & { previous?: boolean }) {
  const [checking, setChecking] = useState('')
  const [results, setResults] = useState<Record<string, string>>({})
  async function check(action: string) {
    setChecking(action)
    try {
      const result = await request<Permission>('/api/operating-accounts/' + account +
        '/check-action?generation=' + generation + '&action=' + action)
      if (result.accountId !== account || result.generation !== generation || result.action !== action) {
        throw Error('授权对象已变化，请刷新后重试')
      }
      setResults(old => ({ ...old, [action]: result.mode === 'simulation' ? '仅模拟授权' : '已获本机授权' }))
    } catch (error) {
      const message = error instanceof Error ? accountError(error.message) : '暂时无法核对'
      setResults(old => ({ ...old, [action]: message }))
    } finally { setChecking('') }
  }
  const actions = [['collect', '读取统计'], ['draft_create', '创建草稿'], ['publish', '公开发布']]
  if (platform === 'wechat-oa') actions.push(['browser_draft', '后台存稿'])
  return <details className="ac-checks">
    <summary>{previous ? '核对交接时的原授权' : '逐项核对权限'}</summary>
    <p>仅检查本机授权。不会连接平台、保存草稿或发表内容。实际操作时会重新校验。</p>
    {actions.map(([key, label]) => <div key={key}>
      <button type="button" className="sm-btn" disabled={!!checking} onClick={() => void check(key)}>{label}</button>
      <span role="status">{checking === key ? '核对中…' : results[key]}</span>
    </div>)}
  </details>
}

function Receipts({ item, account, platform, generation }: Scope & { item: Work }) {
  const [opened, setOpened] = useState(false)
  const [rows, setRows] = useState<Receipt[]>()
  const [error, setError] = useState('')
  useEffect(() => {
    if (!opened) return
    const controller = new AbortController()
    const { signal } = controller
    request<Receipt[]>('/api/creatives/works/' + item.work + '/manual-deliveries', { signal }).then((data) => {
      if (signal.aborted) return
      if (!data.some(row => row.deliveryId === item.delivery?.id && row.versionId === item.delivery.version &&
        row.bindingGeneration === item.delivery.generation) ||
        data.some(row => row.accountId !== account || row.workId !== item.work)) {
        throw Error('交接记录已变化，请刷新后核对')
      }
      setRows(data)
    }).catch((e) => { if (!signal.aborted) setError(accountError(e.message)) })
    return () => controller.abort()
  }, [opened, item, account])
  return <details onToggle={e => setOpened(e.currentTarget.open)}>
    <summary>交接记录</summary>
    {opened && (error ? <p role="alert">{error}</p> : !rows ? <p role="status">正在读取交接记录…</p> :
      rows.map(row => <div key={row.deliveryId}>
        <div className="ac-work-links">
          <span>作品 v{row.versionNumber} · {row.subjectAtExport || '未绑定'}{row.bindingGeneration !== generation && ' · 原绑定'}</span>
          <Suspense fallback={<span>加载凭据…</span>}><History delivery={row}/></Suspense>
        </div>
        {row.bindingGeneration !== generation &&
          <ActionChecks previous account={account} generation={row.bindingGeneration} platform={platform}/>}
      </div>))}
  </details>
}

const states: Record<string, string> = { waiting: '缺素材', ready: '已分配', adopted: '已采用' }
export default function AccountActivity({ account, generation, platform, remember, work, run }: Scope & {
  remember: () => void
  work?: string
  run?: string
}) {
  const [items, setItems] = useState<Work[]>()
  const [error, setError] = useState('')
  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    request<Activity>('/api/operating-accounts/' + account + '/recent-work?generation=' +
      generation + (work ? '&work=' + work : ''), { signal }).then((data) => {
      if (signal.aborted) return
      if (data.accountId !== account || data.generation !== generation ||
        (work && !data.items.some(item => item.work === work && (item.adopted?.run ?? item.run) === run))) {
        throw Error('工作或账号已变化，请刷新后核对')
      }
      setItems(data.items)
    }).catch((e) => { if (!signal.aborted) setError(accountError(e.message)) })
    return () => controller.abort()
  }, [account, generation, work, run])
  if (error) return <p role="alert">{error}</p>
  if (!items) return <p role="status">正在读取最近工作…</p>
  if (!items.length) return <div className="ac-activity">暂无分配工作 · <a href="#/ideas" onClick={remember}>查看选题</a></div>
  return <div className="ac-activity" aria-label="最近工作" role="group">
    {!work && <h3>最近工作</h3>}
    {items.map((item, index) => {
      const base = '#/ideas/campaign/' + item.campaign + '/' + item.work
      const delivery = item.delivery
      return <details key={item.work} open={!!work || !index}>
        <summary><span>{item.title}</span><small>{states[item.state] ?? '待核对'}</small></summary>
        <div className="ac-work-links">
          <a href={base + (item.version ? '/' + item.version : '')} onClick={remember}>
            {item.version ? '打开作品 v' + item.number : '进入工作'}</a>
          {item.adopted && item.adopted.version !== item.version &&
            <a href={base + '/' + item.adopted.version} onClick={remember}>查看采用版 v{item.adopted.number}</a>}
          {item.package != null && <span>账号包 v{item.package}</span>}
        </div>
        <details className="ac-records">
          <summary>操作记录</summary>
          <p>账号 {account}<br/>机会 {item.opportunity}<br/>工作 {item.work}
            {item.run && <><br/>运行 {item.run}</>}
            {item.version && <><br/>作品 {item.version}</>}
            {item.adopted && <><br/>采用操作 {item.adopted.operation}<br/>采用版本 {item.adopted.version}</>}
            {delivery && <><br/>最近交接包 {delivery.id}<br/>原身份 {delivery.subject || '未绑定'} · 第 {delivery.generation} 代</>}
          </p>
        </details>
        {delivery && <Receipts item={item} account={account} generation={generation} platform={platform}/>}
        {delivery && delivery.generation !== generation && <>
          <p>交接后账号绑定已更换。原审批仅供追溯，新交付须重新审核。</p>
        </>}
      </details>
    })}
  </div>
}
