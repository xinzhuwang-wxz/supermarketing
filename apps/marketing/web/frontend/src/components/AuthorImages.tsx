import { useEffect, useRef, useState } from 'react'
import { mediaUrl, request } from '../lib/api'
import './AuthorImages.css'

type Props = {
  accountId: string
  platform: string
  media: string[]
  mediaTags: Record<string, string>
  product: string
  topic: string
  onChange: (patch: { media?: string[]; mediaTags?: Record<string, string> }) => void
}
type Photo = {
  path: string
  width?: number
  height?: number
  ratio?: number
  qr: boolean | null
  sharpness: number | null
  eligible: boolean
  reasons: string[]
  fingerprint?: string
}
type Score = { path: string; stars: number; reason: string }
const btn = 'btn btn-sm'
const root = '/api/author-images/'

/** Changing the account or file list invalidates every consent and result. */
export default function AuthorImages(props: Props) {
  return props.media.length ? <Inspection key={JSON.stringify([props.accountId,props.media])} {...props} /> : null
}

function Inspection({ accountId, media, mediaTags, product, topic, onChange }: Props) {
  const [rows, setRows] = useState<Photo[]>([])
  const [model, setModel] = useState('')
  const [subject, setSubject] = useState('')
  const [chosen, setChosen] = useState<string[]>([])
  const [scores, setScores] = useState<Score[]>([])
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const active = useRef<AbortController | null>(null)
  useEffect(() => () => active.current?.abort(), [])

  async function run(label: string, job: (signal: AbortSignal) => Promise<void>) {
    if (busy) return
    const ctrl = new AbortController()
    active.current = ctrl
    setBusy(label); setError('')
    try { await job(ctrl.signal) }
    catch (e) { if (!ctrl.signal.aborted) setError(e instanceof Error ? e.message : '检查失败，请重试') }
    finally { if (!ctrl.signal.aborted) setBusy('') }
  }
  function check() {
    void run('正在本机检查…', async (signal) => {
      setRows([]); setModel(''); setScores([]); setChosen([])
      const checked = await request<{ items: Photo[] }>(root + accountId + '/check', {
        method:'POST', headers:{ 'Content-Type':'application/json' }, body:JSON.stringify({ media }), signal,
      })
      setRows(checked.items)
      const status = await request<{ model: string }>(root+'model',{ signal })
      setModel(status.model)
    })
  }
  function match() {
    void run('正在比对主体…', async (signal) => {
      const result = await request<{ items:Score[] }>(root+accountId+'/match',{
        method:'POST', headers:{ 'Content-Type':'application/json' }, signal,
        body:JSON.stringify({ confirmed:true,model,media:chosen,subject:subject.trim(),
          fingerprints:chosen.map(path => rows.find(row=>row.path===path)?.fingerprint) }),
      })
      setScores(result.items)
    })
  }
  function apply(paths: string[]) {
    onChange({ media:paths, mediaTags:Object.fromEntries(Object.entries(mediaTags).filter(([k])=>paths.includes(k))) })
  }
  const eligible = rows.filter(row=>row.eligible)
  const rank = (path: string) => scores.find(row=>row.path===path)?.stars ?? 0
  const sorted = [...media].sort((a,b)=>rank(b)-rank(a))
  return <section className="author-images" aria-label="素材质检">
    <div className="ao-line">
      <button type="button" className={btn} disabled={!!busy} onClick={check}>本机检查图片</button>
      <small aria-live="polite">{busy || (rows.length ? '可自动选用 '+eligible.length+' / '+rows.length+' 张' : '检查尺寸、比例、清晰度和二维码')}</small>
    </div>
    {error && <p role="alert">{error}</p>}
    {rows.length>0 && <>
      <details><summary>查看自动选图标准</summary><small>本机先筛掉短边不足 320 像素、比例超出 0.4–2.6、疑似二维码和细节不足的图片。检测可能误判，手选仍可保留。</small></details>
      <div className="ai-inspect-list">{rows.map((row)=>{
        const score = scores.find(s=>s.path===row.path)
        const selected = chosen.includes(row.path)
        return <div key={row.path} className="ai-inspect-row">
          {row.width ? <img alt="" loading="lazy" src={mediaUrl(row.path)}/> : <span />}
          <div>
            <strong>{row.path.split('/').pop()}</strong>
            {row.width && <small>{row.width} × {row.height} · 宽高比 {row.ratio} · 清晰度 {row.sharpness ?? '未检测'} · {row.qr === null ? '二维码未检测' : row.qr ? '疑似二维码' : '未发现二维码'}</small>}
            {row.reasons.length>0 && <span className="ai-inspect-hold">{row.reasons.join('，')}</span>}
            {row.eligible && model && <label className="ao-check"><input type="checkbox" checked={selected}
              disabled={!!busy || (!selected && chosen.length>=6)}
              onChange={()=>{setChosen(list=>selected ? list.filter(p=>p!==row.path) : [...list,row.path]);setScores([])}} />
              比对这张图</label>}
            {score && <span>{score.stars} 星 · {score.reason}</span>}
          </div>
        </div>
      })}</div>
      {eligible.length<rows.length && <div className="ao-line">
        <button type="button" className={btn} disabled={!!busy} onClick={()=>apply(eligible.map(row=>row.path))}>移除未通过的 {rows.length-eligible.length} 张</button>
        <small>只从当前选择移除，内容库原件保留。</small>
      </div>}
      {model && eligible.length>0 ? <>
        <label>主体匹配目标
          <input className="field" maxLength={800} value={subject} disabled={!!busy}
            placeholder="例如白瓷杯里的燕麦拿铁" onChange={(e)=>{setSubject(e.target.value);setScores([])}} />
        </label>
        <div className="ao-line">
          {(product || topic) && <button type="button" disabled={!!busy} className={btn} onClick={()=>{setSubject((product || topic).slice(0,800));setScores([])}}>填入商品或选题</button>}
          <button type="button" className={btn} disabled={!chosen.length || !subject.trim() || !!busy} onClick={match}>确认发送 {chosen.length} 张缩略图并匹配</button>
        </div>
        <small>仅点击确认后把勾选图片的缩略图和目标文字交给 {model}，最多 6 张，可能产生费用并留存模型会话。请先核对授权。</small>
        {scores.length>0 && <div className="ao-line"><button type="button" className={btn} disabled={!!busy || media.every((p,i)=>p===sorted[i])}
          onClick={()=>apply(sorted)}>按匹配度排序</button><small>已评分图片排在前面，保存配置后生效。</small></div>}
      </> : !model && !busy && <small>暂时无法用模型比图，已保留本机检查结果。</small>}
    </>}
  </section>
}
