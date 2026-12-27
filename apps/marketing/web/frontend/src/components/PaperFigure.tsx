import { useRef, useState, type PointerEvent } from 'react'
import { createIdea, fetchIdeas, mediaUrl, type Idea } from '../lib/api'
import { openSavedIdea } from './discovery'
import { useWorkspaceScope } from '../lib/workspaceScope'
import './PaperFigure.css'

const fields = {
  title: '论文题目', version: '原文版本', figure: '图号与标题', axes: '横纵轴与单位',
  sample: '样本与条件', comparison: '比较对象', finding: '原文结果', limit: '局限', inference: '讲解推断（可选）',
}
type Key = keyof typeof fields
const keys = Object.keys(fields) as Key[]
const edges = ['左', '上', '右', '下']
export type Explanation = Record<Key, string> & { box: number[] }
type Receipt = {
  id: string
  operation: string
  owner: { accountId?: string; bindingGeneration?: number }
  input: { path: string; sha256: string }
  output: { path: string; sha256: string }
  parameters: Record<string, string | number>
  explanation?: Explanation
}

export function FigureEditor({ page, history, busy }: { page: Receipt; history: Receipt[]; busy: boolean }) {
  const [chosen, setChosen] = useState(history[0])
  const [box, setBox] = useState(chosen?.explanation?.box ?? [0, 0, 100, 100])
  const anchor = useRef<number[]>([])
  function point(event: PointerEvent) {
    const rect = event.currentTarget.getBoundingClientRect()
    const clamp = (n: number) => Math.min(100, Math.max(0, Math.round(100*n)))
    return [clamp((event.clientX-rect.left)/rect.width), clamp((event.clientY-rect.top)/rect.height)]
  }
  return <fieldset className="figure-editor" disabled={busy}>
    <legend>原文第 {page.parameters.原页} 页 · {page.input.path.split('/').at(-1)}</legend>
    {history.length > 0 && <label>载入讲解版本<select className="sm-field" value={chosen?.id ?? ''}
      onChange={(event) => {
        const row = history.find(item => item.id === event.target.value)
        if (row?.explanation) {
          setChosen(row)
          setBox(row.explanation.box)
        }
      }}>
      {history.map(row => <option key={row.id} value={row.id}>{row.explanation?.figure} · {row.explanation?.version} · {row.id.slice(0,8)}</option>)}
    </select></label>}
    <small>在原页拖动框选，或调整四边距原点的百分比。保留图例、坐标和注释。</small>
    <div className="figure-region" onPointerDown={(event) => {
      if (busy || !event.isPrimary) return
      anchor.current = point(event)
      event.currentTarget.setPointerCapture(event.pointerId)
    }} onPointerMove={(event) => {
      if (!event.currentTarget.hasPointerCapture(event.pointerId)) return
      const [x,y] = point(event)
      const [a,b] = anchor.current
      setBox([Math.min(a,x), Math.min(b,y), Math.max(a,x), Math.max(b,y)])
    }}>
      <img draggable={false} src={mediaUrl(page.output.path)} alt="框选论文原图" />
      <span style={{ left: box[0]+'%', top: box[1]+'%', width: (box[2]-box[0])+'%', height: (box[3]-box[1])+'%' }} />
    </div>
    <div className="figure-edges">{edges.map((edge,i) => <label key={edge}>{edge} %
      <input className="sm-field" required name="box" type="number" min={0} max={100} value={box[i]}
        onChange={(event) => setBox(box.with(i, Number(event.target.value)))} />
    </label>)}</div>
    {box[2]-box[0] < 3 || box[3]-box[1] < 3 ? <p role="alert">选区宽高需达到原页的 3%。</p> : null}
    <small>图文、普通话旁白和字幕共用以下讲解。请核对原文，推断另填。</small>
    {keys.map(key => <label key={key + (chosen?.id ?? '')}>{fields[key]}
      <input className="sm-field" name={key} required={key !== 'inference'} maxLength={['version','figure'].includes(key) ? 24 : 60}
        defaultValue={chosen?.explanation?.[key] ?? ''} />
    </label>)}
  </fieldset>
}

function link(path: string) {
  return '#/outputs/' + path.split('/').map(item => encodeURIComponent(item).replaceAll('(', '%28').replaceAll(')', '%29')).join('/')
}

export function FigureResult({ item, changed }: { item: Receipt; changed: boolean }) {
  const scope = useWorkspaceScope()
  const [idea, setIdea] = useState<Idea>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const draft = item.explanation
  if (!draft) return null
  const { accountId, bindingGeneration } = item.owner
  const ref = draft.title + ' · ' + draft.version + ' · 第 ' + item.parameters.原页 + ' 页 · ' + draft.figure
  const srt = String(item.parameters.字幕 ?? '')
  async function save(title: string) {
    if (!title || busy || !draft) return
    setBusy(true)
    setError('')
    try {
      if (scope !== (accountId ? accountId + '_' + bindingGeneration : 'local')) throw Error('请在原账号中继续')
      const note = [ref, '原文结果 · ' + draft.finding, '局限 · ' + draft.limit,
        '[原页](' + link(item.input.path) + ') · [讲解](' + link(item.output.path) + ')',
        '原件 SHA-256 · ' + item.parameters.原件摘要, '制作记录 · ' + item.id].join('\n\n')
      const prior = (await fetchIdeas()).find(row => row.title === title && row.note === note &&
        (row.accountId || '') === (accountId || '') && row.bindingGeneration === bindingGeneration)
      setIdea(prior ?? await createIdea({ title, note, accountId, bindingGeneration, status: 'pending', source: '论文追问' }))
    } catch (reason) { setError(String(reason)) }
    finally { setBusy(false) }
  }
  return <div>
    <p>{ref} · {item.id.slice(0,8)}</p>
    <details><summary>核对原图与讲解</summary>
      <p>{String(item.parameters.原件)} · SHA-256 {item.parameters.原件摘要}</p>
      <p>左上至右下（%） · {draft.box.join(' / ')}</p>
      {keys.slice(3).map(key => draft[key] && <p key={key}>{fields[key]} · {draft[key]}</p>)}
      {srt && <><a download="captions.srt" href={'data:text/plain;charset=utf-8,' + encodeURIComponent(srt)}>下载字幕</a>
        <pre style={{ whiteSpace: 'pre-wrap' }}>{srt}</pre></>}
    </details>
    {!changed && <form onSubmit={(event) => {
      event.preventDefault()
      void save(String(new FormData(event.currentTarget).get('question')).trim())
    }}>
      <label>读者追问<input className="sm-field" name="question" required maxLength={120} disabled={busy}
        onChange={() => setIdea(undefined)} /></label>
      {accountId ? <small>保存至本号选题库，关联原页与本次制作。</small> : <small>保存为公共选题，所有账号可见。</small>}
      {idea ? <button type="button" className="sm-btn" onClick={() => openSavedIdea(idea.id)}>打开关联选题</button>
        : <button className="sm-btn" disabled={busy}>{busy ? '核对中…' : '新建关联选题'}</button>}
      {error && <p role="alert">{error}</p>}
    </form>}
  </div>
}
