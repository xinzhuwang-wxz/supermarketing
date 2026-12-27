import { useCallback, useEffect, useRef, useState } from 'react'
import { request } from '../lib/api'
import { type Batch, type Readback, type Scope, states, time, validBatch } from './wechatReadback'
import WeChatObservation from './WeChatObservation'
import './WeChatDraftHistory.css'

type Check = { page: Batch; ids: string[] }
type Props = Scope & { displayName: string; onBack: () => void }
const initial = { query: '', status: '', generation: '' }

function matches(item: Readback, filter: typeof initial) {
  if (filter.generation && (filter.generation === 'current') !== (item.bindingGeneration === item.originalGeneration)) return false
  if (filter.status && item.status !== filter.status) return false
  return (item.originalTitle || '').toLowerCase().includes(filter.query.trim().toLowerCase())
}

async function verifySelection(scope: Scope, signal: AbortSignal) {
  const directory = await request<{ active: string | null; accounts: (Scope & { platform: string })[] }>(
    '/api/operating-accounts', { signal, cache: 'no-store' })
  if (signal.aborted || directory.active !== scope.accountId || !directory.accounts.some(account =>
    account.platform === 'wechat-oa' && account.accountId === scope.accountId && account.bindingGeneration === scope.bindingGeneration)) {
    throw new Error('scope')
  }
}

async function readPage(scope: Scope, signal: AbortSignal, cursor?: string, ids?: string[]) {
  const query = new URLSearchParams({ accountId: scope.accountId, bindingGeneration: String(scope.bindingGeneration) })
  if (ids) {
    await verifySelection(scope, signal)
    signal.throwIfAborted()
  } else {
    query.set('limit', '50')
    if (cursor) query.set('cursor', cursor)
  }
  const result = await request<Batch>('/api/publish/wechat-oa/readbacks?' + query, {
    signal, cache: 'no-store',
    ...(ids ? { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ operationIds: ids }) } : { method: 'GET' }),
  })
  signal.throwIfAborted()
  await verifySelection(scope, signal)
  if (!validBatch(result, scope, ids)) throw new Error('scope')
  return result
}

function Item({ item, selected, choose }: { item: Readback; selected: boolean; choose: () => void }) {
  return <div className="wc-history-row">
    <label>
      <input type="checkbox" checked={selected} onChange={choose} aria-label={'选择 ' + item.originalTitle} />
      <span>{item.originalTitle || '未命名原稿'}</span>
    </label>
    <span className="wc-history-status" data-status={item.status}>{states[item.status]}</span>
    <div className="wc-history-meta">
      {item.originalGeneration === item.bindingGeneration ? '本次绑定' : '重新绑定前'} · {item.observedAt ? '核实于 ' + time(item.observedAt) : '存稿于 ' + time(item.originalAt)}
      {typeof item.titleMatched === 'boolean' && (item.titleMatched ? ' · 标题相符' : ' · 标题有变')}
    </div>
    <details>
      <summary>核实依据</summary>
      <WeChatObservation result={item} />
      <details><summary>存稿编号</summary><code>{item.operationId}</code></details>
    </details>
  </div>
}

export default function WeChatDraftHistory({ accountId, bindingGeneration, displayName, onBack }: Props) {
  const [page, setPage] = useState<Batch | null>(null)
  const [filter, setFilter] = useState(initial)
  const [checked, setChecked] = useState<string[]>([])
  const [cursors, setCursors] = useState([''])
  const [busy, setBusy] = useState<'local' | 'live' | null>('local')
  const [error, setError] = useState('')
  const [report, setReport] = useState('')
  const pending = useRef<AbortController | null>(null)
  const header = useRef<HTMLHeadingElement>(null)
  const rows = page?.items.filter(item => matches(item, filter)) ?? []
  const all = rows.length > 0 && rows.every(item => checked.includes(item.operationId))

  function change(next: typeof initial) {
    setFilter(next)
    setChecked([])
  }

  function cancel() {
    pending.current?.abort()
    pending.current = null
    setBusy(null)
    setError('已停止等待。请刷新本机记录，核对已完成的查询')
  }

  const fetchPage = useCallback((positions: string[], batch?: Check) => {
    if (pending.current) return
    const controller = new AbortController()
    pending.current = controller
    const { signal } = controller
    const scope = { accountId, bindingGeneration }
    return readPage(scope, signal, positions.at(-1), batch?.ids).then((result) => {
      if (signal.aborted) return
      if (batch) {
        const updated = new Map(result.items.map(item => [item.operationId, item]))
        const items = batch.page.items.flatMap((item) => {
          if (!batch.ids.includes(item.operationId)) return [item]
          const next = updated.get(item.operationId)
          if (!next) return []
          if (next.originalGeneration !== item.originalGeneration) throw new Error('scope')
          return [next]
        })
        setPage({ ...batch.page, items, failedOperationIds: result.failedOperationIds })
        const counts = Object.entries(states).flatMap(([key, label]) => {
          const n = result.items.filter(item => item.status === key).length
          return n ? [label + ' ' + n] : []
        })
        setReport(['本次所选 ' + batch.ids.length + ' 篇', ...counts].join(' · '))
      } else {
        setCursors(positions)
        setPage(result)
      }
    }).catch((cause: unknown) => {
      if (signal.aborted) return
      const status = (cause as { status?: number })?.status
      setError(status === 403 || status === 409 || (cause instanceof Error && cause.message === 'scope')
        ? '无法确认公众号或存稿记录，请返回渠道条件核对授权'
        : '暂时无法读取草稿去向，请刷新本机记录后再核对')
    }).finally(() => {
      if (pending.current === controller) {
        pending.current = null
        setBusy(null)
      }
    })
  }, [accountId, bindingGeneration])

  function showHeading() {
    header.current?.focus({ preventScroll: true })
    header.current?.closest('.channel-capability-body')?.scrollTo({ top: 0 })
  }

  useEffect(() => {
    showHeading()
    void fetchPage([''])
    return () => { pending.current?.abort(); pending.current = null }
  }, [fetchPage])

  function load(positions: string[], batch?: Check) {
    if (pending.current) return
    setBusy(batch ? 'live' : 'local')
    setError('')
    setReport('')
    setPage(null)
    change(initial)
    showHeading()
    void fetchPage(positions, batch)
  }

  function checkSelected() {
    const ids = rows.filter(item => checked.includes(item.operationId)).map(item => item.operationId)
    if (page && ids.length > 0 && ids.length <= 50 && ids.length === checked.length) load(cursors, { page, ids })
  }

  return <section className="wc-history" aria-label="草稿去向">
    <div className="wc-history-bar">
      <button type="button" className="sm-btn sm-btn--ghost" onClick={onBack}>返回渠道条件</button>
      <button type="button" className="sm-btn" disabled={Boolean(busy)} onClick={() => load([''])}>刷新本机记录</button>
    </div>
    <h3 tabIndex={-1} ref={header}>草稿去向 · {displayName}</h3>
    {report && <p role="status" className="wc-history-report">{report}</p>}
    <p>只显示本公众号的存稿记录。重新绑定前的审批已失效，标题相符的稿件仍需核对正文和图片。</p>
    {busy && <div className="wc-history-bar">
      <span role="status">{busy === 'local' ? '正在读取本机记录…' : '正在只读核实公众号后台…'}</span>
      <button type="button" className="sm-btn" onClick={cancel}>停止等待</button>
    </div>}
    {error && <p role="alert">{error}</p>}
    {page && <>
      {page.failedOperationIds.length > 0 && <p role="alert">{page.failedOperationIds.length} 条未能核对授权或保存结果，已收起。请刷新本机记录</p>}
      <div className="wc-history-filters">
        <input className="sm-field" type="search" aria-label="查找原稿标题" placeholder="查找原稿标题" value={filter.query}
          onChange={event => change({ ...filter, query: event.target.value })} />
        <select aria-label="筛选草稿状态" className="sm-field" value={filter.status}
          onChange={event => change({ ...filter, status: event.target.value })}>
          <option value="">全部状态</option>
          {Object.entries(states).map(([key, label]) => <option key={key}
            value={key}>{label} · {page.items.filter(row => row.status === key).length}</option>)}
        </select>
        <select className="sm-field" aria-label="筛选存稿时间范围" value={filter.generation}
          onChange={event => change({ ...filter, generation: event.target.value })}>
          <option value="">全部存稿</option>
          <option value="current">本次绑定后</option>
          <option value="previous">重新绑定前</option>
        </select>
      </div>
      <div className="wc-history-bar wc-history-selection">
        <label><input type="checkbox" checked={all} disabled={!rows.length}
          onChange={() => setChecked(all ? [] : rows.map(item => item.operationId))}/>全选本页</label>
        <span role="status">已选 {checked.length} / {rows.length} 篇</span>
        <button type="button" className="sm-btn sm-btn--primary" disabled={!checked.length} onClick={checkSelected}>核实所选</button>
      </div>
      <p>核实所选将联网只读公众号后台，不会存稿或发表。筛选或翻页将清空勾选。</p>
      {rows.map(item => <Item key={item.operationId} item={item} selected={checked.includes(item.operationId)}
        choose={() => setChecked(previous => previous.includes(item.operationId)
          ? previous.filter(id => id !== item.operationId) : [...previous, item.operationId])}/>)}
      {!rows.length && <p role="status">{page.items.length ? '本页没有匹配的原稿' : '本页暂无符合条件的存稿记录'}</p>}
      {(cursors.length > 1 || page.nextCursor) && <div className="wc-history-bar">
        <button type="button" className="sm-btn" disabled={cursors.length === 1} onClick={() => load(cursors.slice(0, -1))}>上一页</button>
        <span>第 {cursors.length} 页 · 仅筛选本页</span>
        <button type="button" className="sm-btn" disabled={!page.nextCursor} onClick={() => page.nextCursor && load([...cursors, page.nextCursor])}>下一页</button>
      </div>}
    </>}
  </section>
}
