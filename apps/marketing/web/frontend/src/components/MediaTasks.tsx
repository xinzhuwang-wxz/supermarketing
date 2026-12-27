import { projectTitle } from './libraryModel'
import { useEffect, useRef, useState } from 'react'
import { ApiError, mediaTaskFileUrl, onAccountBindingChange, onAccountSelectionChange, request } from '../lib/api'

const endpoint = '/api/media-tasks'
const statusLabel = {
  available: '待接续',
  checking: '正在检查',
  completed: '已完成',
  retryable: '可重试',
  outcome_unknown: '待核实计费',
}
const kindLabel = { video: '视频', 'detail-image': '商品详情图', music: '音乐', image: '图片' }

export type MediaTaskKind = keyof typeof kindLabel

type MediaTask = {
  id: string
  kind: MediaTaskKind
  provider: string
  project: string
  targetName?: string
  status: keyof typeof statusLabel
  files: string[]
  message: string
}

type MediaTasksProps = {
  focusTask?: string
  revision: number
  onOutputsChanged: () => void
  onPreview: (path: string, kind: MediaTask['kind'], trigger: HTMLButtonElement, originalUrl: string) => void
}

/** Resume saved media work and open materialized files in the content library preview.
 * @param props Content library refresh revision and preview actions.
 * @returns The media tasks section.
 */
export default function MediaTasks({ revision, onOutputsChanged, onPreview, focusTask }: MediaTasksProps) {
  const [scope, setScope] = useState(0)
  useEffect(() => {
    const invalidate = () => setScope(value => value + 1)
    const selection = onAccountSelectionChange(invalidate)
    const binding = onAccountBindingChange(invalidate)
    return () => { selection(); binding() }
  }, [])
  return <ScopedMediaTasks key={scope} focusTask={focusTask} revision={revision} onOutputsChanged={onOutputsChanged}
    onPreview={onPreview} />
}

function ScopedMediaTasks({ revision, onOutputsChanged, onPreview, focusTask }: MediaTasksProps) {
  const panel = useRef<HTMLDetailsElement>(null)
  const focused = useRef<string>(undefined)
  const [unassigned, setUnassigned] = useState(0)
  const [items, setItems] = useState<MediaTask[] | null>(null)
  const [unavailableCount, setUnavailableCount] = useState(0)
  const [listError, setListError] = useState('')
  const [reload, setReload] = useState(0)
  const pending = useRef(new Set<string>())
  const [submitting, setSubmitting] = useState<string[]>([])
  const [actionErrors, setActionErrors] = useState<Record<string, string>>({})
  const checking = items?.some(task => task.status === 'checking') ?? false
  const outputPaths = JSON.stringify(items?.flatMap(task => task.files).sort() ?? [])

  useEffect(() => {
    if (outputPaths !== '[]') onOutputsChanged()
  }, [outputPaths, onOutputsChanged])

  useEffect(() => {
    const controller = new AbortController()
    let timer: ReturnType<typeof setTimeout> | undefined
    const load = async () => {
      try {
        const result = await request<{ items: MediaTask[]; unavailableCount?: number; unassignedCount?: number }>(
          endpoint, { signal: controller.signal },
        )
        if (controller.signal.aborted) return
        setItems(result.items)
        setUnavailableCount(result.unavailableCount ?? 0)
        setUnassigned(result.unassignedCount ?? 0)
        setListError('')
        if (result.items.some(task => task.status === 'checking')) timer = setTimeout(load, 1500)
      } catch (error: unknown) {
        if (controller.signal.aborted) return
        setItems(null)
        setListError(error instanceof ApiError && error.status === 503 ? error.message : '无法加载媒体任务，请刷新后重试')
        if (checking) timer = setTimeout(load, 3000)
      }
    }
    void load()
    return () => {
      controller.abort()
      clearTimeout(timer)
    }
  }, [revision, reload, checking])

  useEffect(() => {
    if (!focusTask) { focused.current = undefined; return }
    if (!panel.current || !items || focused.current === focusTask) return
    focused.current = focusTask
    panel.current.open = true
    const row = document.getElementById('media-record-' + focusTask)
    if (row) {
      row.focus()
      row.scrollIntoView({ block: 'center' })
    }
  }, [focusTask, items])

  async function resume(task: MediaTask) {
    if (pending.current.has(task.id)) return
    pending.current.add(task.id)
    setSubmitting([...pending.current])
    setActionErrors(errors => ({ ...errors, [task.id]: '' }))
    try {
      const path = endpoint + '/' + encodeURIComponent(task.id) + '/resume'
      const updated = await request<MediaTask>(path, { method: 'POST' })
      setItems(current => current?.map(item => item.id === task.id ? updated : item) ?? null)
    } catch (error: unknown) {
      const message = error instanceof ApiError && (error.status === 409 || error.status === 503)
        ? error.message : '接续请求未获确认，请查看状态后重试'
      setActionErrors(errors => ({ ...errors, [task.id]: message }))
    } finally {
      pending.current.delete(task.id)
      setSubmitting([...pending.current])
      setReload(current => current + 1)
    }
  }

  return (
    <details ref={panel} className="library-tasks">
      <summary id="media-tasks-title">媒体任务
        {listError || unavailableCount > 0 ? ' · 读取异常'
          : items?.some(task => task.status === 'outcome_unknown') ? ' · 待核实计费'
            : checking ? ' · 正在检查'
              : items?.length ? ' · ' + items.length : ''}
      </summary>
      <button type="button" className="sm-btn" onClick={() => setReload(current => current + 1)}>刷新媒体任务</button>
      {listError && <p className="notice-error" role="alert">{listError}</p>}
      {focusTask && items && !items.some(task => task.id === focusTask) &&
        <p role="status">该任务已不可用，请核对原账号或刷新媒体任务。</p>}
      {!listError && unassigned > 0 && (
        <p role="status">有 {unassigned} 条旧任务待核对归属，原件与计费回执已保留。</p>
      )}
      {!listError && unavailableCount > 0 && (
        <p className="notice-error" role="status">有 {unavailableCount} 条媒体任务记录无法读取。请联系管理员核对原任务记录。</p>
      )}
      {!listError && !items && <p role="status">正在加载媒体任务…</p>}
      {!listError && items?.length === 0 && <p style={{ color: 'var(--text-secondary)' }}>暂无可接续的媒体任务</p>}
      {!listError && !!items?.length && <ul style={{ listStyle: 'none', padding: 0 }}>
        {items.map((task,i) => {
          const busy = submitting.includes(task.id)
          const canResume = task.status === 'available' || task.status === 'retryable'
          const actionError = canResume ? actionErrors[task.id] : undefined
          return (
            <li key={task.id} id={'media-record-' + task.id} data-focussed={focusTask === task.id} tabIndex={-1} style={{ borderTop: '1px solid var(--border)', padding: '10px 0' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                <span>{i+1}. {projectTitle(task.project)} · {kindLabel[task.kind]}{task.targetName && ' · ' + task.targetName}</span>
                <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
                  <span role="status" style={{ color: 'var(--text-secondary)' }}>{busy ? '正在接续' : statusLabel[task.status]}</span>
                  {canResume && (
                    <button type="button" className="sm-btn" disabled={busy} onClick={(event) => {
                      event.currentTarget.closest('li')?.focus()
                      void resume(task)
                    }}>
                      {task.status === 'retryable' || actionErrors[task.id] ? '重试检查' : '接续任务'}
                    </button>
                  )}
                </div>
              </div>
              <details><summary>任务记录</summary>
                <p>服务商 {task.provider}</p><p>原请求编号 {task.id}</p>
              </details>
              {task.message && task.message !== actionError && <p style={{ color: 'var(--text-secondary)', margin: '4px 0' }}>{task.message}</p>}
              {actionError && <p className="notice-error" role="alert">{actionError}</p>}
              {task.files.length > 0 && <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 6 }}>
                {task.files.map((path, index) => <button key={path} type="button" className="sm-btn"
                  onClick={event => onPreview(path, task.kind, event.currentTarget, mediaTaskFileUrl(task.id, index))}>预览 {path.split('/').at(-1)}</button>)}
              </div>}
            </li>
          )
        })}
      </ul>}
    </details>
  )
}
