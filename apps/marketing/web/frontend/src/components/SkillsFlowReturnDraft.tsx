import { scalarText } from '../lib/inputText'
import { candidate, publicSource, previewFailure } from '../lib/skillsFlowReturns'
import { useEffect, useState } from 'react'
import { citations } from '../lib/skillsFlowCitations'
import { readArticle, removeDraft, storeDraft, type DraftKey } from '../lib/skillsFlowDrafts'
import type { Fields, Run } from '../lib/skillsFlow'
import { SummaryFields } from './SkillsFlowArtwork'
import { CitationPicker } from './SkillsFlowCitations'

export type ReturnRef = { run: Run; receipt: string; event: string; sources: Fields[] }
type Picture = { sha256: string; caption: string; purpose: string; position: number; source: string | { label?: string }; license: string }

export function ReturnSource({ value, number, full = false }: { value: unknown; number: number; full?: boolean }) {
  const source = publicSource(value)
  const [notice, setNotice] = useState('')
  if (!source) return <small>来源 · {typeof value === 'string' && !/[\\/]/.test(value) && value || '请核对原始材料'}</small>
  async function copy(href: string) {
    try { await navigator.clipboard.writeText(href); setNotice('已复制') }
    catch { setNotice('请在原始材料中选中完整链接复制') }
  }
  return <div className="sf-return-source">
    <a href={source.href} target="_blank" rel="noreferrer" title={source.href}>
      来源{number > 0 && ' ' + number} · {source.label}
    </a>
    <button type="button" className="sm-btn sm-btn--ghost" onClick={() => copy(source.href)}>复制链接</button>
    {notice && <small role="status">{notice}</small>}
    {full && <small>{source.href}</small>}
  </div>
}

function ReturnImage({ image, url, sourceNumber }: { image: Picture; url: string; sourceNumber: number }) {
  const [picture, show] = useState('')
  const [error, fail] = useState('')
  const [attempt, retry] = useState(0)
  useEffect(() => {
    const controller = new AbortController()
    let objectUrl = ''
    async function load() {
      const response = await fetch(url, { signal: controller.signal, cache: 'no-store' })
      if (!response.ok) {
        const body = await response.json().catch(() => null)
        if (!controller.signal.aborted) fail(previewFailure(response.status, scalarText(body?.detail)))
        return
      }
      const bytes = await response.blob()
      if (controller.signal.aborted) return
      objectUrl = URL.createObjectURL(bytes)
      show(objectUrl)
    }
    load().catch(() => { if (!controller.signal.aborted) fail(previewFailure(0, '')) })
    return () => {
      controller.abort()
      if (objectUrl) URL.revokeObjectURL(objectUrl)
    }
  }, [url, attempt])
  const kind = image.purpose === 'chart' ? '原始数据图表' : image.purpose === 'evidence' ? '证据图' : '示意图'
  return <figure className="sf-return-picture">
    <figcaption>{kind} · 第 {image.position} 段后</figcaption>
    {error ? <div role="alert">{error}
      <button type="button" className="sm-btn sm-btn--ghost" onClick={() => { fail(''); show(''); retry(n => n + 1) }}>重新核图</button>
    </div> : picture ? <img src={picture} alt={image.caption} onError={() => fail('图片无法解码，请核对原件。')} />
      : <small role="status">正在核对本版图像和使用权限…</small>}
    <p>{image.caption}</p>
    <ReturnSource value={typeof image.source === 'string' ? image.source : image.source?.label} number={sourceNumber} />
    <small>许可 · {image.license}</small>
    {picture && !error && <a className="sm-btn" href={url} download={'第' + image.position + '段后-' + kind}>下载原图</a>}
  </figure>
}

export function ReturnImages({ record, review, revision }: {
  record: ReturnRef
  review: Fields
  revision: number
}) {
  const { run, receipt, event } = record
  const digest = (review.generationReport as Fields | undefined)?.digest
  const images = review.verifiedImages as Picture[] | undefined
  if (typeof digest !== 'string' || !Array.isArray(images)) return null
  const base = location.pathname.replace(/\/index\.html$/, '').replace(/\/$/, '')
  return images.map((image) => {
    const query = new URLSearchParams({ accountId: run.accountId, runId: run.id, flowId: run.flowId, version: String(run.version),
      waitId: run.waitId, editorialRef: receipt, event, revision: String(revision), digest, sha256: image.sha256 })
    const sourceNumber = record.sources.findIndex(source => source.url === image.source) + 1
    return <ReturnImage key={query.toString()} image={image} sourceNumber={sourceNumber}
      url={base + '/api/skills-flow/editorial/returns?' + query} />
  })
}

const split = (body: string) => body.split(/\r?\n(?:[ \t]*\r?\n)+/)
export function ReturnDraft({ storage, draft, story, busy, repair }: {
  storage: DraftKey
  draft: Fields
  story: Fields
  busy: boolean
  repair: (data: Fields) => void
}) {
  const [prior] = useState(() => readArticle(storage))
  const [editing, setEditing] = useState(!!prior)
  const [saved, setSaved] = useState<'none'|'tab'|'memory'>(prior ? 'tab' : 'none')
  const original = draft.paragraphs as string[]
  const sources = story.sources as Fields[]
  const [title, setTitle] = useState(prior?.title ?? scalarText(draft.title))
  const [body, setBody] = useState(prior?.body ?? original.join('\n\n'))
  const chart = story.chart as Fields | undefined
  const initial = { summary: draft.summary, visual_review: draft.visual_review, after: chart?.after, ...citations(draft, original) }
  const [fields, setFields] = useState<Fields>(prior?.supplements ?? initial)
  const paragraphs = split(body)
  const chosen = citations(fields, paragraphs)
  const missing = [chosen.titleRefs, ...chosen.refs].some(group => !group.length || group.some(i => i >= sources.length))
  const position = Number(fields.after)
  function change(next: Fields, heading = title, content = body) {
    setTitle(heading)
    setBody(content)
    setFields(next)
    const ok = storeDraft(storage, { title: heading, body: content, note: '', supplements: next })
    setSaved(ok ? 'tab' : 'memory')
  }
  function reset() {
    if (!window.confirm('放弃这份本地手改并恢复退回原稿？')) return
    removeDraft(storage)
    setSaved('none')
    setTitle(scalarText(draft.title))
    setBody(original.join('\n\n'))
    setFields(initial)
  }
  function transfer() {
    const revised = { ...draft, title, paragraphs, ...chosen, summary: fields.summary, visual_review: fields.visual_review }
    const next = chart ? { ...story, chart: { ...chart, after: position } } : story
    repair(candidate(next, revised))
  }
  const invalid = !title.trim() || paragraphs.some(p => !p.trim()) || missing ||
    !!chart && (!Number.isInteger(position) || position < 1 || position > paragraphs.length)
  return <section className="sf-return-draft">
    <button type="button" className="sm-btn" aria-expanded={editing} onClick={() => setEditing(!editing)}>
      {editing ? '收起手改' : saved === 'none' ? '手改此篇' : '继续手改'}
    </button>
    {saved !== 'none' && <small role="status">{saved === 'tab' ? '手改已暂存于本标签页' : '手改仅保留在内存中，刷新会丢失'}</small>}
    {editing && <div className="sf-fields">
      <p>只修改本地副本。原审校和配图记录保留在上方。</p>
      <label>修订标题<input value={title} maxLength={1000} onChange={e => change({ ...fields, titleRefs: [] }, e.target.value)} /></label>
      <label>修订正文<textarea rows={10} value={body} onChange={(e) => {
        const text = e.target.value
        const refs = split(text).map((part, i) => part === paragraphs[i] ? chosen.refs[i] : [])
        change({ ...fields, refs }, title, text)
      }} /></label>
      <CitationPicker draft={fields} update={change} paragraphs={paragraphs} sources={sources} />
      <SummaryFields draft={fields} update={change} />
      {chart && <label>图表放在第几段后<input type="number" min={1} max={paragraphs.length} value={scalarText(fields.after)}
        onChange={e => change({ ...fields, after: e.target.value })} /></label>}
      <div className="sf-row">
        <button type="button" className="sm-btn" disabled={busy || invalid} onClick={transfer}>带到运行页补证</button>
        {saved !== 'none' && <button type="button" className="sm-btn sm-btn--ghost" onClick={reset}>放弃手改</button>}
      </div>
      {invalid && <small>可继续手改。带到运行页前请填好标题和各段正文，核对所选来源与图位。</small>}
      <small>带入只填充下一轮输入。重新独审需另行授权，正式运行可能计费。</small>
    </div>}
  </section>
}
