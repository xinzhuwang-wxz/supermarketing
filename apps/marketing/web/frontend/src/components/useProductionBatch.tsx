import { useEffect, useRef, useState } from 'react'
import { request } from '../lib/api'

type Entry = { batchId: string; version: number; at: string; count: number }
type Identity = { batchId: string; hidden?: number }
const base = '/api/media-tasks/production/batches'

function timeLabel(at: string) {
  return new Date(at).toLocaleString('zh-CN', {
    month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false,
  })
}

function put(url: string, value: unknown) {
  return request(url, {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(value),
  })
}

/** Only a submitted list is durable. Reopening one is read-only, even with unfinished rows. */
export function useProductionBatch<T extends Identity>(
  key: string, scope: string, kind: 'files' | 'templates', initial: () => T, enabled = true,
) {
  const remote = scope !== 'local'
  const [batch, setBatch] = useState(initial)
  const [history, setHistory] = useState<Entry[]>([])
  const [started, setStarted] = useState(false)
  const [loading, setLoading] = useState(remote)
  const [problem, warn] = useState('')
  const [visit, setVisit] = useState<{ id: string }>()
  const active = useRef(false)
  const mounted = useRef(true)
  useEffect(() => {
    mounted.current = true
    return () => { mounted.current = false }
  }, [])
  const query = '?scope=' + encodeURIComponent(scope)
  const pointer = key + ':submitted'
  useEffect(() => {
    if (!remote || !enabled) return
    const controller = new AbortController()
    const signal = controller.signal
    setLoading(true)
    warn('')
    async function load() {
      const id = visit?.id ?? sessionStorage.getItem(pointer)
      const keepDraft = !visit && !id && !!sessionStorage.getItem(key)
      const url = base + query + '&kind=' + kind + (id ? '&batchId=' + encodeURIComponent(id) : '')
      const result = await request<{ batch?: T; history: Entry[] }>(url, { signal })
      if (signal.aborted) return
      setHistory(result.history)
      if (id && !result.batch) throw new Error('未查到原批次，请核对账号与绑定代次。')
      if (!keepDraft && result.batch) {
        sessionStorage.setItem(pointer, result.batch.batchId)
        sessionStorage.removeItem(key)
        active.current = true
        setStarted(true)
        setBatch(result.batch)
      }
    }
    void load().catch((error) => {
      if (!signal.aborted) warn(error instanceof Error ? error.message : '批次读取失败，请重新查回。')
    }).finally(() => { if (!signal.aborted) setLoading(false) })
    return () => controller.abort()
  }, [enabled, key, kind, pointer, query, remote, visit])

  function save(next: T, fresh = false) {
    if (!mounted.current) return
    if (fresh || !active.current) {
      sessionStorage.setItem(key, JSON.stringify(next))
      sessionStorage.removeItem(pointer)
      active.current = false
      setStarted(false)
      setVisit(undefined)
    }
    setBatch(next)
  }
  async function start(payload: object, count: number) {
    if (!remote || active.current) return
    await put(base + query, { ...payload, batchId: batch.batchId, kind, version: 1 })
    if (!mounted.current) return
    sessionStorage.setItem(pointer, batch.batchId)
    sessionStorage.removeItem(key)
    active.current = true
    setStarted(true)
    const row = { batchId: batch.batchId, at: new Date().toISOString(), count, version: 1 }
    setHistory(items => [row, ...items.filter(item => item.batchId !== row.batchId)])
  }
  function replace(previous: string, row: object) {
    if (active.current) return put(base + '/' + batch.batchId + '/' + previous + query, row)
  }
  const picker = (busy: boolean) => !remote ? null : <div className="production-batch-picker"
    style={{ display: 'grid', gap: 8, minWidth: 0 }}>

    {loading && <p role="status">正在查回本号批次与逐件回执…</p>}
    {problem && <p role="alert">{problem}</p>}
    {!!history.length && <label style={{ minWidth: 0 }}>已开始的批次
      <select className="sm-field" style={{ width: '100%', minWidth: 0 }} disabled={busy || loading} value={started ? batch.batchId : ''}
        onChange={(event) => {
          if (!started && !window.confirm('打开原批次会替换当前未提交的清单，继续吗？')) return
          setVisit({ id: event.target.value })
        }}>
        {!started && <option value="" disabled>正在准备新批次</option>}
        {history.map((item,i) => <option key={item.batchId} value={item.batchId}>
          第 {i+1} 批 · {timeLabel(item.at)} · v{item.version} · {item.count} 件
        </option>)}
      </select>
    </label>}
    {(started || problem) && <button type="button" className="sm-btn" disabled={busy || loading}
      onClick={() => setVisit({ id: started ? batch.batchId : '' })}>重新查回批次</button>}
    {!!batch.hidden && <p role="status">{batch.hidden} 件原件、版本或授权已变化，已隐藏，未自动重做。</p>}
  </div>
  return { batch, started, save, start, replace, picker, blocked: loading || !!problem }
}
