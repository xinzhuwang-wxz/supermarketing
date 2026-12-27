import { fileLabel } from './libraryModel'
import { useRef, useState } from 'react'
import { fetchOutputs, mediaUrl, request, type OutputNode } from '../lib/api'
import { useWorkspaceScope } from '../lib/workspaceScope'
import './EpisodeDesk.css'

type Source = { path: string; revision: string }
type Shot = Source & {
  start: number
  end: number
  action: string
  caption: string
  position: string
  sound: string
  voice: Source | null
}
type Draft = { series: string; cast: string; number: number; shots: Shot[]; parent: string | null }
type Job = Draft & { workspaceScope: string; commandId: string }
type RecordItem = {
  job: Job
  version: number
  project: string
  id: string
  state: string
  timeline: { start: number; end: number; bounds: number[]; reused: string | null; pictureReused?: string | null; file: string }[]
  spec: { duration: number; fps: number; frames: number; externalFee: number }
  files: Record<string, string>
}
const endpoint = '/api/media-tasks/production/episodes'
const labels: Record<string,string> = { 'episode.mp4': '成片', 'sound.m4a': '声音轨', 'captions.srt': '字幕', 'cover.jpg': '封面', 'storyboard.json': '分镜工程' }
const stateNames: Record<string,string> = { ready:'已完成', running:'制作中', committing:'核对中', interrupted:'已中断' }
const video = /\.(mp4|mov|m4v|webm|mkv)$/i
const audio = /\.(mp3|wav|m4a|ogg|flac)$/i
function sources(nodes: OutputNode[]): Source[] {
  return nodes.flatMap(node => node.type === 'dir' ? sources(node.children ?? []) :
    node.deleteRevision ? [{ path:node.path, revision:node.deleteRevision }] : [])
}
function shot(source: Source): Shot {
  return { ...source, start:0, end:1, action:'', caption:'', position:'bottom', sound:'original', voice:null }
}
const blank: Draft = { series:'', number:1, cast:'', shots:[], parent:null }

function Cut({ item, files, update }: { item: Shot; files: Source[]; update: (change: Partial<Shot>) => void }) {
  const player = useRef<HTMLVideoElement>(null)
  const [preview, setPreview] = useState(false)
  const voices = files.filter(f => audio.test(f.path))
  const valid = files.some(f => f.path === item.path && f.revision === item.revision)
  return <>
    <label>原片或补拍素材<select required className="sm-field" value={valid ? item.path : ''}
      onChange={(e) => { setPreview(false); update(files.find(f => f.path === e.target.value)!) }}>
      {!valid && <option value="">原件已变化，请重新选片</option>}
      {files.filter(f => video.test(f.path)).map(f => <option key={f.path} value={f.path}>{fileLabel(f.path)}</option>)}
    </select></label>
    {valid && <video controls preload="metadata" ref={player} src={mediaUrl(item.path)}
      onPause={() => setPreview(false)}
      onTimeUpdate={(e) => { if (preview && e.currentTarget.currentTime >= item.end) e.currentTarget.pause() }} />}
    <div className="episode-pair">{(['start','end'] as const).map(field =>
      <label key={field}>{field === 'start' ? '起点' : '终点'}（秒）
        <input className="sm-field" type="number" min={0} step="0.001" required value={Number.isFinite(item[field]) ? item[field] : ''}
          onChange={e => update({ [field]:e.target.valueAsNumber })} />
        <button type="button" className="sm-btn" onClick={() => update({ [field]:Number(player.current?.currentTime.toFixed(3)) })}>标记为{field === 'start' ? '起点' : '终点'}</button>
      </label>)}</div>
    <button type="button" className="sm-btn" disabled={!valid || !(item.end > item.start)}
      onClick={() => {
        const p = player.current
        if (p) { p.currentTime = item.start; setPreview(true); void p.play().catch(() => setPreview(false)) }
      }}>试看高光</button>
    <label>脚本与动作<input required className="sm-field" maxLength={160} value={item.action} onChange={e => update({ action:e.target.value })}/></label>
    <label>画面字幕<input required className="sm-field" maxLength={24} value={item.caption} onChange={e => update({ caption:e.target.value })}/></label>
    <div className="episode-pair">
      <label>字幕位置<select className="sm-field" value={item.position} onChange={e => update({ position:e.target.value })}>
        <option value="bottom">下方</option><option value="top">上方</option>
      </select></label>
      <label>声音<select className="sm-field" value={item.sound} onChange={e => update({ sound:e.target.value, voice:null })}>
        <option value="original">保留原声</option><option value="silent">静音</option><option value="voice">独立配音</option>
      </select></label>
    </div>
    {item.sound === 'voice' && <>
      <label>配音从头对齐，超长截断，不足补静音<select className="sm-field" required value={item.voice?.path ?? ''}
        onChange={e => update({ voice:voices.find(v => v.path === e.target.value) ?? null })}>
        <option value="">选择库内声音</option>{voices.map(f => <option key={f.path} value={f.path}>{fileLabel(f.path)}</option>)}
      </select></label>
      {item.voice && <audio controls src={mediaUrl(item.voice.path)}/>}
    </>}
  </>
}

function Review({ result, onFile }: { result: RecordItem; onFile:(path:string)=>Promise<void> }) {
  const movie = useRef<HTMLVideoElement>(null)
  const path = result.project + '/'
  const spec = result.spec
  return <article>
    <strong>{result.job.series} · 第 {result.job.number} 集 v{result.version}</strong>
    <p>{result.job.cast}</p>
    <video controls preload="metadata" src={mediaUrl(path+'episode.mp4')} ref={movie}/>
    <p>540 × 960 · {spec.duration} 秒 · {spec.frames} 帧 · {spec.fps} fps · 外部费用 ¥{spec.externalFee}</p>
    <div className="production-links">
      {Object.entries(labels).map(([name,label]) => <a className="sm-btn" href={mediaUrl(path+name)} download={name} key={name}>{label}</a>)}
      <button type="button" className="sm-btn" onClick={() => void onFile(path+'episode.mp4')}>在库中打开</button>
    </div>
    <details><summary>成片校验信息</summary><p>SHA-256 · {result.files['episode.mp4']}</p></details>
    {result.timeline.map((track,i) => {
      const source = result.job.shots[i]
      return <article key={track.file}>
        <strong>镜头 {i+1} · {source.action} {track.reused && '· 复用'}</strong>
        {track.pictureReused && <p>沿用原镜头画面，已更新声音。</p>}
        <p>成片 {track.start}–{track.end} 秒 · {source.voice ? fileLabel(source.voice.path) : source.sound === 'silent' ? '静音' : '原声'}</p>
        <p>{fileLabel(source.path)} · {source.start}–{source.end} 秒<br/>{source.caption}</p>
        <details><summary>镜头记录</summary>
          <p>{source.path} · 字幕纵坐标 {track.bounds[1]}–{track.bounds[3]} px</p>
          {track.pictureReused && <p>原作业 {track.pictureReused}</p>}
        </details>
        <div className="production-links">
          {[track.start,(track.start+track.end)/2,track.end-1/spec.fps].map((t,index) =>
            <button type="button" className="sm-btn" key={t} onClick={() => {
              if (movie.current) { movie.current.pause(); movie.current.currentTime=t; movie.current.scrollIntoView({ block:'center' }) }
            }}>{['首帧','中段','尾帧'][index]}</button>)}
          <a className="sm-btn" href={mediaUrl(path+track.file)} download={track.file}>下载镜头</a>
        </div>
      </article>
    })}
  </article>
}

export default function EpisodeDesk({ file,onFile }: { file:OutputNode; onFile:(path:string)=>Promise<void> }) {
  const workspaceScope = useWorkspaceScope()
  const [history,setHistory] = useState<RecordItem[]>([])
  const [files,setFiles] = useState<Source[]>([])
  const [draft,setDraft] = useState<Draft>(blank)
  const [result,setResult] = useState<RecordItem>()
  const [busy,setBusy] = useState(false)
  const [error,setError] = useState('')
  const source = files.find(f => f.path===file.path)
  const attempt = useRef<Job | null>(null)
  function edit(next: Draft) { setDraft(next); setResult(undefined); attempt.current=null }
  async function load(job?: Job) {
    setBusy(true)
    setError('')
    try {
      if (job) {
        const item = await request<RecordItem>(endpoint,{ method:'POST',headers:{ 'Content-Type':'application/json' },body:JSON.stringify(job) })
        setResult(item)
        setDraft({ ...item.job,parent:item.id })
        attempt.current=null
      }
      const list = await request<RecordItem[]>(endpoint+'?workspaceScope='+encodeURIComponent(workspaceScope))
      setHistory(list)
      const options = sources(await fetchOutputs(true))
      setFiles(options)
      if (!job && !draft.shots.length) {
        const current = options.find(f => f.path===file.path)
        if (!current || file.deleteRevision && file.deleteRevision !== current.revision) throw Error('原片已变化，请重新打开')
        const found = list.find(item => item.state === 'ready' && file.path.startsWith(item.project+'/'))
        if (found) { setResult(found); setDraft({ ...found.job,parent:found.id }) }
        else setDraft({ ...blank,shots:[shot(current)] })
      }
    } catch(e) { setError(e instanceof Error ? e.message : '请刷新并查回原作业') }
    finally { setBusy(false) }
  }
  if (workspaceScope==='local') return <p>切换到经营账号后可制作竖屏分集。</p>
  return <details className="episode-desk" data-saving={busy}
    onToggle={(e) => { if (e.currentTarget===e.target && e.currentTarget.open && !files.length && !busy) void load() }}>
    <summary>高光与分集剪辑 · 竖屏 9:16</summary>
    <div className="production-links">
      <button className="sm-btn" disabled={busy} onClick={() => void load()}>刷新作业与素材</button>
      {source && <button className="sm-btn" disabled={busy} onClick={() => edit({ ...blank,shots:[shot(source)] })}>新建系列</button>}
    </div>
    {history.map(item => <article key={item.id}>
      <strong>{item.job.series} · 第 {item.job.number} 集 v{item.version} · {stateNames[item.state]}</strong>
      <details><summary>作业编号</summary><p>{item.id}</p></details>
      <div className="production-links">
        {item.state==='interrupted' && <button className="sm-btn" disabled={busy} onClick={() => void load(item.job)}>恢复原作业</button>}
        {item.state==='ready' && <>
          <button className="sm-btn" disabled={busy} onClick={() => { edit({ ...item.job,parent:item.id }); setResult(item) }}>查看与修订</button>
          <button className="sm-btn" disabled={busy || !source} onClick={() => edit({ ...item.job,parent:item.id,
            number:Math.max(...history.filter(r => r.job.series===item.job.series && r.state==='ready').map(r => r.job.number))+1,
            shots:[shot(source!)] })}>沿用角色拍下一集</button>
        </>}
      </div>
    </article>)}
    {result && <Review key={result.id} result={result} onFile={onFile}/>}
    {source && <form onSubmit={(e) => { e.preventDefault()
      attempt.current ??= { ...draft,workspaceScope,commandId:crypto.randomUUID() }
      void load(attempt.current)
    }}>
      <fieldset disabled={busy}>
        <label>系列名称<input className="sm-field" required readOnly={!!draft.parent} maxLength={60} value={draft.series} onChange={e => edit({ ...draft,series:e.target.value })}/></label>
        <label>第几集<input className="sm-field" required readOnly={!!draft.parent} type="number" min={1} max={9999} value={draft.number || ''} onChange={e => edit({ ...draft,number:e.target.valueAsNumber })}/></label>
        <label>角色与场景设定<textarea className="sm-field" required readOnly={!!draft.parent} maxLength={600} value={draft.cast} onChange={e => edit({ ...draft,cast:e.target.value })}/></label>
        <small>居中裁为竖屏。每镜 0.2–120 秒，整集最多 12 镜、4 分钟。请只选有权使用的素材。</small>
        {draft.shots.map((item,i) => <fieldset key={i}>
          <legend>镜头 {i+1}</legend>
          <Cut item={item} files={files}
            update={change => edit({ ...draft,shots:draft.shots.map((s,n) => n===i ? { ...s,...change } : s) })}/>
          <div className="production-links">
            {i>0 && <button type="button" className="sm-btn" onClick={() => {
              const shots = [...draft.shots]
              shots.splice(i-1,2,item,shots[i-1])
              edit({ ...draft,shots })
            }}>上移</button>}
            {draft.shots.length>1 && <button type="button" className="sm-btn" onClick={() => edit({ ...draft,shots:draft.shots.filter((_,n) => n!==i) })}>移除镜头</button>}
          </div>
        </fieldset>)}
        <button type="button" className="sm-btn" disabled={draft.shots.length>=12} onClick={() => edit({ ...draft,shots:[...draft.shots,shot(source)] })}>添加镜头</button>
        <button className="sm-btn sm-btn--primary" disabled={!draft.shots.length}>合成并保存新版</button>
      </fieldset>
    </form>}
    {busy && <p role="status">处理中，可刷新查回原作业…</p>}
    {error && <p role="alert">{error}</p>}
  </details>
}
