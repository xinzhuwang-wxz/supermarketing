import { useState } from 'react'
import { pendingCommandKey } from '../lib/pendingCommand'
import { ApiError, request } from '../lib/api'
import { caption, type Catalog, type Plugin, type Run } from '../lib/skillsFlow'
import type { Knowledge } from './AssetKnowledge'

type Registry = Catalog & {
  clip: { installation?: string; revision: number; generation?: number; active: boolean; declaration: Plugin }
}

type Inputs = {
  assetId: string
  assetVersion: number
  accessVersion: string
  start: number
  end: number
  purpose: string
}
type Pending = { requestId: string; inputs: Inputs; fingerprint: string }

function scopedRun(run: Run & { bindingGeneration?: number }, detail: Knowledge) {
  return run.accountId === detail.viewer && run.bindingGeneration === detail.generation &&
    run.inputs.assetId === detail.asset.id && run.inputs.assetVersion === detail.asset.version &&
    run.inputs.accessVersion === detail.accessVersion && run.snapshot.nodes?.check?.kind === 'clip.quality' &&
    run.source === 'ui' && run.trial
}

function sameInputs(run: Run, inputs: Inputs) {
  return Object.keys(run.inputs).length === Object.keys(inputs).length &&
    Object.entries(inputs).every(([key, value]) => run.inputs[key] === value)
}

function Receipt({ run, retry }: { run: Run; retry?: () => void }) {
  const pin = run.snapshot.nodes?.check
  const tools = pin?.frozen.tools as Record<string, { version: string }> | undefined
  const result = run.output
  const installation = (pin as { installation?: string } | undefined)?.installation
  return <article>
    <strong>{caption(run.status)} · {String(run.inputs.purpose)} · {String(run.inputs.start)}–{String(run.inputs.end)} 秒</strong>
    <p>素材 v{String(run.inputs.assetVersion)} · 检查费用 ¥{pin?.cost}</p>
    <details><summary>检查方法与操作记录</summary>
      <p>片段检查 v{pin?.version} · FFmpeg {
        tools?.ffmpeg.version
      } · ffprobe {tools?.ffprobe.version}</p>
      <p>账号 {run.accountId}<br/>登记 {installation}<br/>运行 {run.id}<br/>操作 {run.requestId}</p>
    </details>
    {run.status === 'completed' && <>
      <p>起点边缘对比度 {String(result.edgeContrast)}/255 · 亮度 {String(result.brightness)}/255 · 片段平均音量 {String(result.meanVolume)}</p>
      <p>{String(result.summary)} · {String(result.review)}</p>
    </>}
    {run.error && <p role="alert">{run.error}</p>}
    {run.status === 'failed' && run.error.includes('媒体工具中断') && retry &&
      <button type="button" className="sm-btn" onClick={retry}>重试原运行</button>}
    {run.status === 'running' && <p>请先查回原单。若任务中断，到工作流的运行记录中继续。</p>}

  </article>
}

export default function ClipQuality({ detail }: { detail: Knowledge }) {
  const { asset, viewer, generation, accessVersion } = detail
  const digest = (asset as { digest?: string }).digest
  const url = '/api/skills-flow?accountId=' + encodeURIComponent(viewer ?? '')
  const legacy = 'clip-trial/' + viewer + '/' + asset.id
  const [pending, setPending] = useState<Pending>()
  const [withdrawn, setWithdrawn] = useState(false)
  const [blocked, setBlocked] = useState(false)
  const [catalog, setCatalog] = useState<Registry>()
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [purpose, setPurpose] = useState('演示动作是否清楚')
  const [start, setStart] = useState('0')
  const [end, setEnd] = useState(String(detail.measurement?.segments[0]?.[1] ?? 1))
  const [format, setFormat] = useState('video')
  const current = catalog?.clip
  const active = current?.active && current.generation === generation
  const jobs = catalog?.runs.filter(run => scopedRun(run, detail)) ?? []

  function storage(clip: Registry['clip']) {
    return ['clip-trial-v2', viewer, generation, asset.id, asset.version, digest, accessVersion, clip.revision, clip.installation].join('/')
  }

  async function readTrial(key: string) {
    const raw = localStorage.getItem(key)
    if (raw === null) return
    const saved: Pending = JSON.parse(raw)
    const { requestId, inputs, fingerprint } = saved
    if (!requestId || inputs.assetId !== asset.id || inputs.assetVersion !== asset.version ||
      inputs.accessVersion !== accessVersion || fingerprint !== await pendingCommandKey(key, [requestId, inputs])) {
      throw new Error('无法核对原单')
    }
    return saved
  }

  async function refresh() {
    const [data, fresh] = await Promise.all([
      request<Registry>(url),
      request<Knowledge>('/api/sku-library/assets/' + asset.id),
    ])
    setWithdrawn(!fresh.readable)
    if (data.accountId !== viewer || fresh.viewer !== viewer || fresh.generation !== generation ||
      !fresh.readable || fresh.asset.id !== asset.id || fresh.asset.version !== asset.version ||
      !digest || (fresh.asset as { digest?: string }).digest !== digest ||
      fresh.accessVersion !== accessVersion) {
      setCatalog(undefined)
      setPending(undefined)
      setBlocked(true)
      setMessage(fresh.readable ? '账号、素材或授权已变化，请重新打开原件。' : '')
      return
    }
    setCatalog(data)
    setBlocked(true)
    const key = storage(data.clip)
    const saved = await readTrial(key)
    const id = saved?.requestId ?? localStorage.getItem(legacy)
    const run = id && data.runs.find(item => item.requestId === id)
    // Old browser entries contain only an ID. Resolve them only through a scoped
    // server receipt. Never infer their account generation or reissue them.
    if (run && scopedRun(run, detail) && (!saved || sameInputs(run, saved.inputs))) {
      const entry = saved ? key : legacy
      if (localStorage.getItem(entry) === (saved ? JSON.stringify(saved) : id)) localStorage.removeItem(entry)
      setPending(undefined)
      setMessage('已查回原操作，请查看下方检查结果。')
    } else if (saved) {
      if (run) {
        setMessage('原号与当前运行不一致，已保留记录，请核对技能流。')
        return
      }
      setPending(saved)
      setMessage('尚未查到原单。确认下方原始参数后，可按原号接续。')
    } else setPending(undefined)
    setBlocked(false)
    return saved && !run ? { saved, key } : undefined
  }

  async function act(action = '', runId?: string, resume?: Pending) {
    if (busy) return
    setBusy(true)
    setMessage('')
    let checking = true
    let submitted = false
    try {
      if (action && current) {
        let requestId: string = crypto.randomUUID()
        let payload: object = {}
        if (action === 'trialClip') {
          const key = storage(current)
          let inputs: Inputs = { assetId: asset.id, assetVersion: asset.version, accessVersion,
            start: Number(start), end: Number(end), purpose }
          if (resume) {
            const found = await refresh()
            if (!found || found.key !== key || found.saved.fingerprint !== resume.fingerprint) return
            requestId = found.saved.requestId
            inputs = found.saved.inputs
          } else {
            if (!start || !end || !Number.isFinite(inputs.start) || !Number.isFinite(inputs.end) ||
              inputs.start < 0 || inputs.end <= inputs.start || inputs.end - inputs.start > 30 || !purpose.trim()) {
              setMessage('请填写用途和有效起止秒数，每段最多 30 秒。')
              return
            }
            const fingerprint = await pendingCommandKey(key, [requestId, inputs])
            if (localStorage.getItem(key) !== null) {
              await refresh()
              return
            }
            const saved = { requestId, inputs, fingerprint }
            localStorage.setItem(key, JSON.stringify(saved))
            setPending(saved)
          }
          payload = { inputs }
        } else if (runId) payload = { runId }
        else if (action === 'registerClip') payload = { contract: format === 'video' ? current.declaration :
          { ...current.declaration, inputs: ['image'] } }
        checking = false
        await request(url, { method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ action, requestId, ...(!runId && { generation, expected: current.revision }), ...payload }) })
        submitted = true
      }
      checking = true
      await refresh()
    } catch (error) {
      if (checking && error instanceof ApiError && error.status === 403) {
        setCatalog(undefined)
        setPending(undefined)
      }
      if (checking || action === 'trialClip') setBlocked(true)
      if (error instanceof ApiError && error.status < 500 && error.status !== 408) {
        setMessage(error.message)
      } else if (error instanceof SyntaxError || error instanceof DOMException || (error instanceof Error && error.message === '无法核对原单')) {
        setMessage('无法在此浏览器核对原单。请检查本机存储和技能流运行记录。')
      } else setMessage((submitted ? '提交后' : '') + '响应中断，请查回原单，暂勿重复操作。')
    } finally { setBusy(false) }
  }

  return <details style={{ overflowWrap: 'anywhere' }} onToggle={(e) => {
    if (e.currentTarget.open && viewer) void act()
  }}>
    <summary>片段质量检查</summary>
    {!viewer ? <p>请先选择经营账号。</p> : <>
      <button type="button" className="sm-btn" disabled={busy} onClick={() => void act()}>查回原单与登记状态</button>
      {withdrawn && <article role="alert">素材或来源已撤权，无法继续检查。请重新核对原件。</article>}
      {pending && <><p>本段检查结果待核对，请先查回原单。</p>
        <details><summary>待核查操作编号</summary><p>{pending.requestId}</p></details>
      </>}
      {pending && !blocked && active && <div>
        <p>原单 · {pending.inputs.purpose} · {pending.inputs.start}–{pending.inputs.end} 秒 · 素材 v{pending.inputs.assetVersion}</p>
        <button type="button" className="sm-btn" disabled={busy} onClick={() => void act('trialClip', undefined, pending)}>
          按原号和原参数接续
        </button>
      </div>}
      {message && <p role="status">{message}</p>}
      {current && <>
        <p>本机只读检查 · ¥{current.declaration.cost} · 不外发</p>
        <p>选择不超过 30 秒的片段，检查起点画面清晰度、亮度和片段音量。</p>
        <label>输入类型<select value={format} onChange={e => setFormat(e.target.value)}>
          <option value="video">视频片段</option><option value="image">静态图片</option>
        </select></label>
        <div className="capture-links">
          <button type="button" className="sm-btn" disabled={busy || blocked || !!pending} onClick={() => void act('registerClip')}>登记片段检查</button>
          {current.active && <button type="button" className="sm-btn" disabled={busy || blocked || !!pending} onClick={() => {
            if (window.confirm('卸载后，本账号相关流程须重新登记并启用。保留历史记录。')) void act('uninstallClip')
          }}>卸载片段检查</button>}
        </div>
        {!active && <p>{current.active ? '账号绑定已变更，请卸载并重新登记。' : '尚未登记或已卸载，请先登记本机工具。'}</p>}
        <label>用途检查项<input value={purpose} maxLength={100} onChange={e => setPurpose(e.target.value)} /></label>
        <div className="capture-links">
          <label>开始秒<input type="number" min="0" step="0.1" value={start} onChange={e => setStart(e.target.value)} /></label>
          <label>结束秒<input type="number" min="0" step="0.1" value={end} onChange={e => setEnd(e.target.value)} /></label>
        </div>
        <p>试跑记录保存在工作流中。</p>
        {format !== 'video' && <p>本工具只支持视频，请切回视频片段。</p>}
        <button type="button" className="sm-btn" disabled={busy || blocked || !!pending || !active || format !== 'video'}
          onClick={() => void act('trialClip')}>试跑片段检查</button>
        {jobs.map(run => <Receipt key={run.id} run={run}
          retry={busy || blocked || !!pending || !active ? undefined : () => void act('retry', run.id)} />)}
      </>}
    </>}
  </details>
}
