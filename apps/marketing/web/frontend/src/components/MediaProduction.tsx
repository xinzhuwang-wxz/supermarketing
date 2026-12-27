import { libraryError } from './libraryModel'
import AudioDesk from './AudioDesk'
import EpisodeDesk from './EpisodeDesk'
import { FigureEditor, FigureResult, type Explanation } from './PaperFigure'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { request, type OutputNode } from '../lib/api'
import { useWorkspaceScope } from '../lib/workspaceScope'

const endpoint = '/api/media-tasks/production'
type FileRef = { path: string; sha256: string; current?: boolean; mediaTasks?: { id: string; provider: string }[] }
type RecordItem = {
  id: string
  label: string
  input: FileRef
  output: FileRef
  method: string
  operation: string
  owner: { accountId?: string; bindingGeneration?: number }
  explanation?: Explanation
  parameters: Record<string, string | number>
}
type Plan = {
  history: RecordItem[]
  revision: string
  actions: { id: string; label: string }[]
}
type SourceTask = { id: string; files: string[]; provider: string; project: string; status: string }

export default function MediaProduction({ file, onFile, onProject, onTask, player }: {
  player: () => HTMLMediaElement | null
  file: OutputNode
  onFile: (path: string) => Promise<void>
  onProject: () => void
  onTask: (id: string) => void
}) {
  const workspaceScope = useWorkspaceScope()
  const [plan, setPlan] = useState<Plan>()
  const [tasks, setTasks] = useState<SourceTask[]>([])
  const [selected, setSelected] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [reload, setReload] = useState(0)
  const attempts = useRef(new Map<string,string>())
  const active = useRef(true)
  const start = useRef<HTMLInputElement>(null)
  const end = useRef<HTMLInputElement>(null)
  const [rangeError, setRangeError] = useState('')
  function mark(field: HTMLInputElement | null) {
    const media = player()
    if (!field || !media?.readyState) {
      setRangeError('请先加载原件并定位到要截取的时间点。')
      return
    }
    field.value = media.currentTime.toFixed(3)
    setRangeError('')
    field.focus()
  }
  const action = plan?.actions.find(item => item.id === selected)
  useEffect(() => {
    const controller = new AbortController()
    active.current = true
    const { signal } = controller
    request<Plan>(endpoint + '?path=' + encodeURIComponent(file.path), { signal }).then((result) => {
      if (signal.aborted) return
      if (file.deleteRevision && file.deleteRevision !== result.revision) throw new Error('预览版本已变化，请刷新内容库后重新打开。')
      setPlan(result)
      setSelected(result.actions[0]?.id ?? '')
    }).catch((reason) => { if (!signal.aborted) setError(libraryError(reason)) })
    request<{ items: SourceTask[] }>('/api/media-tasks', { signal }).then((result) => {
      if (!signal.aborted) setTasks(result.items.filter(task => task.files.includes(file.path)))
    }).catch(() => { if (!signal.aborted) setError('暂时无法读取原媒体任务，请刷新后核对。') })
    return () => { active.current = false; controller.abort() }
  }, [file.path, file.deleteRevision, reload])

  const page = plan?.history.find(item => item.operation === 'page' && item.output.path === file.path)
  const figure = selected === 'figure_card' || selected === 'figure_video'
  async function show(path: string) {
    setBusy(true)
    try { await onFile(path) }
    catch (reason) { setError(libraryError(reason)) }
    finally { setBusy(false) }
  }
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!plan || !action || busy) return
    if (start.current) {
      const from = start.current.valueAsNumber
      const to = end.current?.valueAsNumber
      const duration = player()?.duration
      if (to != null && (to <= from || to - from > 120)) {
        setRangeError('终点需晚于起点，单段最长 120 秒。')
        return
      }
      if (duration && (from >= duration || (to ?? 0) > duration + 0.001)) {
        setRangeError('选取范围超出原件时长，请重新定位。')
        return
      }
      setRangeError('')
    }
    const data = new FormData(event.currentTarget)
    const payload = Object.fromEntries(data)
    const args = { workspaceScope, path: file.path, revision: plan.revision, operation: action.id,
      ...(figure ? { explanation: { ...payload, box: data.getAll('box').map(Number) } } : payload) }
    const key = JSON.stringify(args)
    const commandId = attempts.current.get(key) ?? crypto.randomUUID()
    attempts.current.set(key,commandId)
    setBusy(true)
    setError('')
    try {
      const result = await request<RecordItem>(endpoint, { method: 'POST', headers: { 'Content-Type':'application/json' },
        body: JSON.stringify({ ...args, commandId }) })
      if (!active.current) return
      setPlan({ ...plan, history: [...plan.history.filter(row => row.id !== result.id), result] })
      await onFile(result.output.path)
    } catch (reason) { setError(reason instanceof Error ? reason.message : '尚未确认结果，请按原条件重试。') }
    finally { setBusy(false) }
  }
  return <section className="library-production" aria-label="制作与版本">
    <h3 className="sm-section-title">制作与版本</h3>
    <div className="production-links">
      {file.path.includes('/') && <button className="sm-btn" type="button" disabled={busy} onClick={onProject}>打开所在项目</button>}
      {tasks.map((task,i) => <button className="sm-btn" type="button" disabled={busy} key={task.id}
        onClick={() => onTask(task.id)}>查看原媒体任务 {i+1}</button>)}
    </div>
    {plan && /\.(mp4|mov|m4v|webm|mkv)$/i.test(file.path) && <EpisodeDesk file={file} onFile={onFile} />}
    {file.kind === 'audio' && plan && workspaceScope !== 'local' && <AudioDesk
      key={workspaceScope + plan.revision} path={file.path} version={plan.revision} player={player}
      onSaved={() => setReload(old => old+1)} />}
    {!plan && !error && <p role="status">核对输入版本…</p>}
    {action && <form className="production-action" onSubmit={submit}>
      <label>制作方式<select className="sm-field" value={selected} disabled={busy}
        onChange={(event) => { setSelected(event.target.value); setRangeError('') }}>
        {plan?.actions.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}
      </select></label>
      {['frame','audio','clip'].includes(selected) && <label>起点（秒）<input className="sm-field" type="number" required ref={start} name="start" min="0" step="0.001" defaultValue={0} /></label>}
      {['audio','clip'].includes(selected) && <label>终点（秒，单段最长 120 秒）
        <input className="sm-field" type="number" required ref={end} name="end" min="0.001" step="0.001"
          defaultValue={Math.min(8,player()?.duration || 8)} /></label>}
      {figure && page && <FigureEditor page={page}
        history={plan?.history.filter(item => item.explanation && item.input.current && item.output.current) ?? []}
        busy={busy} />}
      {selected === 'page' && <small>导出原页后即可框选图表，制作图文与讲解视频。</small>}
      {['page','excerpt'].includes(selected) && <label>PDF 页码<input className="sm-field" type="number" required name="page" min={1} defaultValue={1} /></label>}
      {['frame','audio','clip'].includes(selected) && <div className="production-links">
        <button type="button" className="sm-btn" disabled={busy} onClick={() => mark(start.current)}>当前位置作起点</button>
        {selected !== 'frame' && <button type="button" className="sm-btn" disabled={busy} onClick={() => mark(end.current)}>当前位置作终点</button>}
      </div>}
      {rangeError && <p role="alert">{rangeError}</p>}
      <small>本机处理，另存结果并保留输入版本。{selected === 'square' && '居中裁切，边长最多 1080 像素。'}</small>
      <button className="sm-btn sm-btn--primary" disabled={busy}>{busy ? '正在处理…' : '生成并预览'}</button>
    </form>}
    {!!plan?.history.length && <h4>相关文件 · {plan.history.length}</h4>}
    {plan?.history.slice().reverse().map((item) => {
      const origin = item.output.path === file.path
      const ref = origin ? item.input : item.output
      const changed = item.input.current === false || item.output.current === false
      return <article key={item.id}>
        <strong>{origin ? '采用版本' : '另存结果'} · {item.label}</strong>
        {item.explanation ? <FigureResult item={item} changed={changed} /> :
          <p>{Object.entries(item.parameters).flatMap(([key,value])=>{
            const labels:Record<string,string>={ start:'起点',end:'终点',page:'原页',width:'宽度',height:'高度' }
            if(!Object.hasOwn(labels,key))return []
            return [labels[key]+' '+value+(['start','end'].includes(key)?' 秒':'')]
          }).join(' · ')}</p>}
        <button type="button" className="sm-btn" disabled={busy || changed} title={ref.path} onClick={() => void show(ref.path)}>{ref.path.split('/').at(-1)}</button>
        {changed && <p role="alert">文件已更改，当前版本与制作时不一致。</p>}
        <details><summary>查看制作记录</summary><p>{item.method} · {item.id}</p>
          <p>{Object.entries(item.parameters).map(([key,value])=>key+' '+value).join(' · ')}</p>
          <p>{item.input.path} → {item.output.path}</p>
          {item.input.mediaTasks?.map(task => <button type="button" className="sm-btn" key={task.id}
            onClick={() => onTask(task.id)}>原任务 · {task.provider} · {task.id.slice(0,8)}</button>)}
          <p>输入 SHA-256 · {item.input.sha256}</p><p>输出 SHA-256 · {item.output.sha256}</p>
        </details>
      </article>
    })}
    {plan && !action && !!file.size && file.size > 64*1024*1024 && <p>文件超过本机续作上限 64 MiB。</p>}
    {error && <p className="notice-error" role="alert">{error}
      <button type="button" className="sm-btn" onClick={() => { setError(''); setReload(old => old+1) }}>重新核对</button>
    </p>}
  </section>
}
