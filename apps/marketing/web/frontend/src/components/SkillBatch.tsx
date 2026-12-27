import { fileIntro } from '../lib/skillMaterials'
import { useProductionBatch } from './useProductionBatch'
import { useEffect, useRef, useState } from 'react'
import { ApiError, fetchOutputs, mediaUrl, request, type OutputNode } from '../lib/api'

const endpoint = '/api/media-tasks/production'
const methods = {
  script: '提取文本底稿 · UTF-8 文本或字幕',
  square: '方形裁切 · 图片居中，最长边 1080 像素',
  page: '论文原页 · PDF 第 1 页',
  excerpt: '提取页内文字 · PDF 第 1 页',
  frame: '视频截帧 · 第 0 秒',
  clip: '视频片段 · 前 8 秒',
  audio: '提取音频片段 · 音视频前 8 秒',
}
type Operation = keyof typeof methods

// Only impose hard media requirements on tools with a single mandatory input kind.
const requiredKinds = new Map([
  ['audio-denoise', 'audio'], ['audio-editing', 'audio'], ['image-editing', 'image'],
  ['image-enhance', 'image'], ['remove-bg', 'image'], ['video-reframe', 'video'],
  ['video-editing', 'video'], ['clipify', 'video'], ['video-highlights', 'video'],
  ['text-polisher', 'text'], ['text-condenser', 'text'],
])
const outputKinds: Record<Operation, string> = {
  script: 'text', square: 'image', page: 'image', excerpt: 'text', frame: 'image', clip: 'video', audio: 'audio',
}
type Source = { path: string; revision: string }
type FileRef = { path: string; sha256: string; current?: boolean }
type Receipt = { id: string; input: FileRef; output: FileRef; method: string; operation: string }
type Plan = { revision: string; actions: { id: string }[]; history: Receipt[] }
type Row = Source & { commandId: string; receipt?: Receipt; error?: string; pending?: boolean; original?: Source }
type Batch = { batchId: string; hidden?: number; operation: Operation; rows: Row[] }

function files(nodes: OutputNode[]): Source[] {
  return nodes.flatMap(node => node.type === 'dir' ? files(node.children || [])
    : node.deleteRevision ? [{ path: node.path, revision: node.deleteRevision }] : [])
}

function restore(key: string): Batch {
  try {
    const batch = JSON.parse(sessionStorage.getItem(key) || 'null') as Batch | null
    if (batch && Object.hasOwn(methods, batch.operation) && Array.isArray(batch.rows)
      && batch.rows.every(row => typeof row?.path === 'string' && typeof row.commandId === 'string'
        && typeof row.revision === 'string')) return { ...batch, batchId: batch.batchId || crypto.randomUUID() }
  } catch { /* An unavailable session store must not admit an untracked command. */ }
  return { batchId: crypto.randomUUID(), operation: 'script', rows: [] }
}

async function inspect(row: Row, operation: Operation) {
  const plan = await request<Plan>(endpoint + '?path=' + encodeURIComponent(row.path))
  const receipt = plan.history.find(entry => entry.id === row.commandId.replaceAll('-', ''))
  if (plan.revision !== row.revision) throw new Error('原件版本已变化，请核对后补件。')
  if (receipt) {
    if (receipt.operation !== operation || receipt.input.path !== row.path ||
      !receipt.input.current || !receipt.output.current) throw new Error('来源或产物已变化，请到内容库核对原操作。')
    return receipt
  }
  if (!plan.actions.some(action => action.id === operation)) throw new Error('类型不符或超过 64 MiB，请按操作要求补件。')
}

export default function SkillBatch({ owner, persona, target, disabled, setWorking, receive }: {
  target: string
  owner: string
  persona: string
  disabled: boolean
  setWorking: (value: boolean) => void
  receive?: (material: string) => void
}) {
  const key = JSON.stringify(['skill-batch-v1', owner, persona])
  const parentBusy = disabled
  const ledger = useProductionBatch(key, owner, 'files', () => restore(key))
  const { rows, operation, batchId, hidden = 0 } = ledger.batch
  disabled = disabled || ledger.blocked
  const [sources, setSources] = useState<Source[]>([])
  const [selected, select] = useState('')
  const [notice, say] = useState('')
  const [preview, setPreview] = useState<Record<string, string>>({})
  const [filter, search] = useState('')
  const mounted = useRef(true)
  useEffect(() => { mounted.current = true; return () => { mounted.current = false } }, [])
  const source = sources.find(file => file.path === selected)
  const locked = ledger.started || rows.some(row => row.pending || row.error || row.receipt || row.original)
  const ready = rows.filter(row => row.receipt && !row.error).length
  const wrongKind = requiredKinds.has(target) && requiredKinds.get(target) !== outputKinds[operation]

  function save(next: Row[], method = operation) {
    const batch = { batchId: next.length ? batchId : crypto.randomUUID(), operation: method, rows: next, hidden: next.length ? hidden : 0 }
    try { ledger.save(batch, !next.length) }
    catch { throw new Error('本标签页无法保存操作编号，已停止。请检查浏览器存储空间。') }
    setPreview({})
  }

  async function work(action: () => Promise<void>) {
    say('')
    setWorking(true)
    try { await action() }
    catch (err) { say(err instanceof Error ? err.message : '请检查连接后查回原操作。') }
    finally { setWorking(false) }
  }

  async function insert(index: number) {
    if (!source) return
    const previous = rows[index]
    const next = rows.slice()
    next[index] = { ...source, commandId: crypto.randomUUID(), original: previous && (previous.original || {
      path: previous.path, revision: previous.revision,
    }) }
    if (previous) await ledger.replace(previous.commandId, { ...source, commandId: next[index].commandId })
    save(next)
    select('')
  }

  async function preflight() {
    const outcome: Record<string, string> = {}
    for (const row of rows) {
      if (!mounted.current) return
      try {
        const receipt = await inspect(row, operation)
        outcome[row.commandId] = receipt ? '已有回执，将按原编号查回' : '可处理'
      } catch (error) {
        outcome[row.commandId] = error instanceof Error ? error.message : '未能核对原件'
      }
    }
    setPreview(outcome)
    say('已预检 ' + rows.length + ' 件，未生成文件。执行时将再次核对。')
  }

  async function run(indices: number[]) {
    await ledger.start({ operation, rows: rows.map(({ commandId, revision, path }) => ({ commandId, revision, path })) }, rows.length)
    const next = rows.slice()
    for (const index of indices) {
      if (!mounted.current) break
      const row = next[index]
      if (row.receipt) continue
      let pending = !!row.pending
      try {
        let receipt = await inspect(row, operation)
        if (!mounted.current) break
        if (!receipt && pending) {
          say('尚未查到回执，保留原操作编号，请稍后查回。')
          continue
        }
        if (!receipt) {
          next[index] = { ...row, pending: true, error: undefined }
          save(next.slice())
          pending = true
          receipt = await request<Receipt>(endpoint, { method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ commandId: row.commandId, path: row.path, revision: row.revision,
              operation, workspaceScope: owner }) })
        }
        next[index] = { ...row, receipt, pending: false, error: undefined }
      } catch (err) {
        const rejected = err instanceof ApiError && [400, 403, 404, 409, 422].includes(err.status)
        next[index] = { ...row, pending: pending && (!rejected || !!row.pending),
          error: err instanceof Error ? err.message : '连接中断，请查回。' }
      }
      save(next.slice())
    }
  }

  async function handoff(row: Row) {
    let receipt: Receipt
    try {
      const checked = await inspect(row, operation)
      if (!checked) throw new Error('未找到有效原操作，请核对原件与产物。')
      receipt = checked
    } catch (error) {
      save(rows.map(item => item === row ? { ...row, error: '待重新核对，已暂停转交。' } : item))
      throw error
    }
    const material = JSON.stringify({ 操作: receipt.id, 方法: receipt.method, 处理: methods[operation],
      原件: { path: row.path, sha256: receipt.input.sha256 }, 接收件: receipt.output, 批次总数: rows.length + hidden })
    if (mounted.current) receive?.(fileIntro + material)
  }

  return <section className="skill-task skill-batch" aria-label="本机批处理" style={{ marginTop: 16, overflowWrap: 'anywhere' }}>
    <p className="skill-purpose">从内容库选择原件，逐项另存到新项目。本机处理，无模型费用。{owner === 'local' ? '清单保留在本标签页。' : '开始后可按本号查回。'}</p>
    {ledger.picker(parentBusy)}
    <label>处理方式<select className="sm-field" aria-label="批量操作" disabled={disabled || locked} value={operation}
      onChange={event => void work(async () => save(rows, event.target.value as Operation))}>
      {Object.entries(methods).map(([id, label]) => <option value={id} key={id}>{label}</option>)}
    </select></label>
    <button className="sm-btn" type="button" disabled={disabled} onClick={() => void work(async () => {
      select('')
      const list = files(await fetchOutputs(true))
      setSources(list)
      if (!list.length) say('未找到可核对版本的原件，请先在内容库准备材料。')
    })}>读取内容库原件</button>
    {!!sources.length && <>
      <input type="search" className="sm-field" placeholder="按文件夹、文件名或扩展名筛选" aria-label="筛选原件"
        value={filter} onChange={(event) => { search(event.target.value); select('') }} />
      <select className="sm-field" aria-label="选择原件" value={selected} disabled={disabled}
        onChange={event => select(event.target.value)}>
        <option value="">选择原件或补件</option>
        {sources.filter(file => file.path.toLowerCase().includes(filter.toLowerCase())).map(file => <option
          key={file.path} value={file.path}
          disabled={rows.some(row => row.path === file.path && row.revision === file.revision)}>{file.path}</option>)}
      </select>
      {!locked && <button type="button" className="sm-btn" disabled={disabled || !source}
        onClick={() => void work(async () => insert(rows.length))}>加入清单</button>}
    </>}
    {wrongKind && <p role="alert">接收方需要其他类型的文件，请改选技能。原清单保留。</p>}
    <strong>已收件 {ready} / {rows.length + hidden}</strong>
    {rows.map((row, index) => <div className="skill-batch-row" key={row.commandId}>
      <div><strong>{index + 1}. {row.path}</strong>
        <span>{row.pending ? '待查回' : row.error ? '待核对' : row.receipt ? '已完成' : '待处理'}</span>
      </div>
      {preview[row.commandId] && <p>预检 · {preview[row.commandId]}</p>}
      {row.original && <small>原输入 {row.original.path}</small>}
      {locked && <details><summary>操作记录</summary>
        <p>本次操作 {row.commandId}</p><p>文件版本 {row.revision}</p>
        {row.original && <p>补件前版本 {row.original.revision}</p>}
        {row.receipt && <p>处理版本 {row.receipt.method} · 成品校验值 {row.receipt.output.sha256}</p>}
      </details>}
      {row.error && <p className="notice-error">{row.error}</p>}
      {row.receipt && !row.error && <p className="skill-purpose"><a href={mediaUrl(row.receipt.output.path)}
        target="_blank" rel="noreferrer">查看处理结果</a></p>}
      <div className="sm-actions">
        {!locked && <button type="button" className="sm-btn" disabled={disabled}
          onClick={() => void work(async () => save(rows.filter(item => item !== row)))}>移出清单</button>}
        {row.receipt ? <button type="button" className="sm-btn" disabled={disabled || !receive || wrongKind}
          onClick={() => void work(() => handoff(row))}>核对并转交此件</button>
          : locked && <button className="sm-btn" type="button" disabled={disabled}
            onClick={() => void work(() => run([index]))}>{row.pending ? '查回原操作' : '仅处理此件'}</button>}
        {row.error && !row.pending && !row.receipt && <button type="button" className="sm-btn" disabled={disabled || !source}
          onClick={() => void work(async () => insert(index))}>用所选原件补此项</button>}
      </div>
    </div>)}
    {ready > 0 && !target && <p className="skill-task-note">如需继续编辑，请在下方选择接收技能，再转交已完成的文件。</p>}
    {!!(rows.length + hidden) && <div className="sm-actions">
      {!locked && <button type="button" className="sm-btn" disabled={disabled}
        onClick={() => void work(preflight)}>预检清单</button>}
      {!locked && <button type="button" className="sm-btn sm-btn--primary" disabled={disabled}
        onClick={() => void work(() => run(rows.map((_, i) => i)))}>按清单处理 {rows.length} 件</button>}
      {locked && <button type="button" className="sm-btn" disabled={disabled || (!ledger.started && rows.some(row => row.pending))}
        onClick={() => { if (window.confirm('另开一批？已开始的账号批次仍可查回，内容库保留原件和已生成的项目。')) void work(async () => save([])) }}>另开一批</button>}
    </div>}
    {disabled && <p role="status">正在核对或等待保存偏好…</p>}
    {notice && <p role={Object.keys(preview).length ? 'status' : 'alert'}>{notice}</p>}
  </section>
}
