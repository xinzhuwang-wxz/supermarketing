import { importMediaBatch } from '../lib/importMedia'
import { accountLabel, accountPrefix } from './workspaceNavigation'
import { accountChoices } from './accountChoices'
import { useWorkspaceScope, WorkspaceScope } from '../lib/workspaceScope'
import { chatScope } from '../lib/store'
import DiscussManuscript from './DiscussManuscript'
import EditorialPanel, { EditorialAlerts } from './EditorialPanel'
import { canCollaborate, editorialChange } from '../lib/editorial'
import { useEditorialSession } from '../lib/editorialSession'
import { calendarManuscriptHref } from '../lib/calendarNavigation'
import { Fragment, useEffect, useRef, useState, type ReactNode } from 'react'
import { fetchPublishMedia, fetchSkills, mediaUrl, onAccountBindingChange, onAccountSelectionChange, request, type OutputNode } from '../lib/api'
import { channels, channelHint, isChannel, reviewMediaIssue, draftFrom, editionDay, filterLibrary, formats, imageEvidenceFor, isHistory, isVideo, manuscripts, missingSourceCover,
  modes, moveToCover, preferredVersion, readingOrder, type OriginalImage,
  sourceChannel, sourceField, sourceMediaFor, states, publicationCopy,
  type Account, type Action, type PublishTarget, type Channel, type Draft, type VisualReview, type ImageEvidence, type Manuscript, type TextMedia, type Variant } from '../lib/manuscripts'
import { articleHtml, captionsFor, downloadImages, lacksCover, moveAnchors, paragraphs, positions, type Placements } from '../lib/articleLayout'
import { articleSources } from '../lib/articleSources'
import CoverCrops from './CoverCrops'
import RequirementsCheck from './RequirementsCheck'
import { generationStatus, permitsDelivery, type GenerationResult, type GenerationReview } from '../lib/generationContract'
import type { RewriteCandidate } from '../lib/manuscriptAdaptation'
import { ManuscriptLivePreview } from './ManuscriptLivePreview'
import { matchesTaskOwner, revealSection } from '../lib/manuscriptFocus'
import type { ManuscriptLink } from '../lib/navigation'
import { renderMarkdown } from '../lib/sanitize'
import { IconCheck, IconChevron, IconCopy, IconPlus, IconRefresh, IconSkills } from './icons'
import PhoneHandoff from './PhoneHandoff'
import PublishMediaPicker from './PublishMediaPicker'
import './ManuscriptStudio.css'

export type ManuscriptTools = TextMedia & {
  placements?: Placements
  captions?: Record<string,string>
  sourceId: string
  sourceMedia: string[]
  missingCover?: boolean
  platform: string
  accountId: string
  bindingGeneration?: number
  variantId?: string
  revision?: number
  status?: string
  format: string
  dirty: boolean
  tags: string
  apply: (patch: Partial<TextMedia>) => void
  toolStage?: 'production' | 'release'
  publishTargetChosen?: boolean
  draftPreparation?: boolean
  browserDraft?: boolean
  receiptOnly?: boolean
}
type Seed = GenerationResult & {
  sourceGenerationId?: string
  accountId?: string
  platform?: string
  tags?: string
  metadata?: Record<string, unknown>
  title: string
  body: string
  media?: string[]
  nonce: number
}
type StudioProps = {
  initialSourceId?: string
  initialVariantId?: string
  initialFocus?: ManuscriptLink['focus']
  discussedRevision?: number
  persona: string
  seed?: Seed
  renderTools?: (ctx: ManuscriptTools) => ReactNode
  children?: ReactNode
}
const message = (e: unknown) => e instanceof Error ? e.message : '操作失败，请重试'
const localDay = () => {
  const now = new Date()
  return new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().slice(0, 10)
}
const btn = 'sm-btn'
const primary = btn + ' sm-btn--primary'

function MediaEditor({ media, change, imagesOnly = false, canCover = imagesOnly, missingCover = false, layout }: {
  layout?: {
    positions: Placements
    count: number
    captions: Record<string,string>
    caption:(path:string,text:string)=>void
    evidence: (path: string) => ImageEvidence
    setEvidence: (path: string, value: ImageEvidence) => void
    place: (path: string, after: number) => void
  }
  media: string[]
  change: (next: string[], cover?: boolean) => void
  imagesOnly?: boolean
  canCover?: boolean
  missingCover?: boolean
}) {
  const [files, setFiles] = useState<OutputNode[]>()
  const [notice, setNotice] = useState('')
  const [loading, setLoading] = useState(false)
  const importScope = useWorkspaceScope()
  async function upload(inputs: File[]) {
    if (!inputs.length) return
    if (imagesOnly && inputs.some(f => isVideo(f.name) || f.type.startsWith('video/'))) {
      setNotice('图文仅支持图片，请重新选择。')
      return
    }
    setLoading(true)
    setNotice('')
    try {
      const body = new FormData()
      inputs.forEach(f => body.append('files', f))
      const imported = await importMediaBatch(importScope, body)
      change([...new Set([...media, ...imported.files.map(f => f.path)])])
      setFiles(undefined)
    } catch (e) { setNotice(message(e)) }
    finally { setLoading(false) }
  }
  return <details className="ms-media ms-fold" open={missingCover}>
    <summary>{imagesOnly ? '封面与配图' : '配图与视频'} · {media.length} 项</summary>
    <fieldset disabled={loading}>
      <div className="ms-row">
        <button className={btn} onClick={() => files ? setFiles(undefined) : fetchPublishMedia().then(setFiles).catch(e => setNotice(message(e)))}>{files ? '收起内容库' : '从内容库选择'}</button>
        <label className="ms-upload">{loading ? '导入中…' : '导入本地素材'}<input aria-label="导入本地素材" type="file" multiple accept={imagesOnly ? 'image/*' : 'image/*,video/*'} onChange={(e) => {
          void upload(Array.from(e.target.files ?? []))
          e.target.value = ''
        }} /></label>
      </div>
      {notice && <p role="alert">{notice}</p>}
      {files && <PublishMediaPicker files={imagesOnly ? files.filter(f => f.kind === 'image') : files} selected={media} onToggle={path =>
        change(media.includes(path) ? media.filter(p => p !== path) : [...media, path])} />}
      {media.map((path, i) => <div className="ms-asset" key={path}>
        {isVideo(path) ? <video src={mediaUrl(path)} muted preload="metadata" /> : <img src={mediaUrl(path)} alt="" loading="lazy" />}
        <span title={path}>{layout ? (i || missingCover ? '正文图 ' + (i + Number(missingCover)) : '文章封面') : (i + 1) + '. ' + path.split('/').pop()}</span>
        {layout && layout.positions[path] != null && <select className="field ms-position" aria-label={'正文图 ' + (i + Number(missingCover)) + ' 位置'}
          value={layout.positions[path]} onChange={e => layout.place(path, Number(e.target.value))}>
          {layout.positions[path] > layout.count && <option value={layout.positions[path]}>请重新选择正文段落</option>}
          <option value={0}>正文开头</option>
          {Array.from({ length:layout.count }, (_, index) => <option key={index} value={index+1}>第 {index+1} 段后</option>)}
        </select>}
        {!isVideo(path) && <a href={mediaUrl(path)} download>下载</a>}
        {canCover && (i === 0 && !missingCover ? <small>{missingCover ? '正文图' : '封面'}</small> :
          <button className={btn} aria-label={'将配图 ' + (i + 1) + ' 设为封面'} onClick={() => change(moveToCover(media, i), true)}>设为封面</button>)}
        <button className={btn} disabled={!i || (!!layout && i===1 && !missingCover)} aria-label={'上移素材 ' + (i + 1)} onClick={() => {
          const next = [...media];
          [next[i], next[i - 1]] = [next[i - 1], next[i]]
          change(next)
        }}>上移</button>
        <button className={btn} aria-label={'移除素材 ' + (i + 1)} onClick={() => change(media.filter(p => p !== path))}>移除</button>
        {layout && layout.positions[path] != null && <input className="field ms-caption" placeholder="添加图注" aria-label={'图注 ' + (i + Number(missingCover))}
          value={layout.captions[path]??''} onChange={e=>layout.caption(path,e.target.value)}/>}
        {layout && layout.positions[path] != null && <details className="ms-image-evidence">
          <summary>正文图 {i + Number(missingCover)} · 来源与许可</summary>
          <label>图片来源<input className="sm-field" placeholder="原始链接、生成工具或原创作者" maxLength={2048}
            value={layout.evidence(path).source} onChange={e => layout.setEvidence(path, { ...layout.evidence(path), source: e.target.value })} /></label>
          <small>请填原始链接，或注明「本机生成」及工具、「手工原创」及作者。</small>
          <label>许可说明<textarea className="sm-field" rows={2} maxLength={2048} placeholder="填写实际授权范围或许可依据"
            value={layout.evidence(path).license} onChange={e => layout.setEvidence(path, { ...layout.evidence(path), license: e.target.value })} /></label>
        </details>}
      </div>)}
    </fieldset>
  </details>
}

function ReadingImage({ image }: { image: OriginalImage }) {
  const url = mediaUrl(image.path)
  const label = image.cover ? '原始封面' : '原图 ' + (image.index + 1)
  return <figure>
    <a href={url} target="_blank" rel="noreferrer"><img loading="lazy" src={url} alt={image.caption || label} /></a>
    <figcaption>{image.caption || label}
      <a href={url} download aria-label={'下载' + label}>下载原图</a>
    </figcaption>
  </figure>
}

function Summary({ text }: { text: string }) {
  const [notice, setNotice] = useState('')
  if (!text) return null
  return <section className="ms-summary">
    <div className="ms-row ms-between"><strong>分享摘要</strong>
      <button className={btn} onClick={async () => {
        try { await navigator.clipboard.writeText(text); setNotice('已复制摘要') }
        catch { setNotice('请选中下方摘要手动复制') }
      }}>复制摘要</button>
    </div>
    <p>{text}</p>
    {notice && <small role="status">{notice}</small>}
  </section>
}

function Reader({ source, close }: { source: Manuscript; close: () => void }) {
  const { paragraphs, images } = readingOrder(source)
  const base = window.location.pathname.replace(/\/index\.html$/, '').replace(/\/$/, '')
  return <article className="ms-reader" aria-label="原稿全文">
    <div className="ms-row ms-between">
      <small>{source.source === 'manual' ? '手动录入' : source.source}　{editionDay(source)} · 原稿 {source.body.trim().length} 字</small>
      {images.length > 0 && <a className={btn} download href={base + '/api/manuscripts/' + encodeURIComponent(source.id) + '/images.zip'}>
        下载全部原图 · {images.length} 张</a>}
    </div>
    <Summary text={sourceField(source, 'summary')} />
    {missingSourceCover(source) && <p className="ms-warning">原稿待补封面，正文图片仍按段落展示。</p>}
    {source.media.filter(isVideo).map(path => <video key={path} controls preload="metadata" style={{ maxWidth: '100%' }} src={mediaUrl(path)} />)}
    {images.filter(image => image.cover).map(image => <ReadingImage key={image.index} image={image} />)}
    {paragraphs.map((paragraph, index) => <Fragment key={index}>
      <div className="skill-body-md" dangerouslySetInnerHTML={{ __html: renderMarkdown(paragraph, true) }} />
      {images.filter(image => !image.cover && image.after === index + 1).map(image =>
        <ReadingImage key={image.index} image={image} />)}
    </Fragment>)}
    {paragraphs.length === 0 && images.filter(image => !image.cover).map(image => <ReadingImage key={image.index} image={image} />)}
    <SourceDetails source={source} />
    <button className={btn} onClick={close}>返回平台编辑</button>
  </article>
}

function LibraryTitle({ item }: { item: Manuscript }) {
  const missing = missingSourceCover(item)
  const thumb = !missing && item.media[0] && !isVideo(item.media[0]) ? item.media[0] : ''
  const day = editionDay(item)
  return <>
    {thumb ? <img className="ms-thumb" alt="" loading="lazy" src={mediaUrl(thumb)} /> :
      <span className="ms-thumb">{missing ? '缺封面' : '原稿'}</span>}
    <span className="ms-list-copy">
      <strong>{item.title || item.body.slice(0, 40)}</strong>
      <small>{day || (item.source === 'manual' ? '手动录入' : item.source)} · {item.variants.filter(v => !isHistory(v)).length} 个版本</small>
      {item.latestId && item.latestId !== item.id && <span>已有新原稿</span>}
      {item.variants.some(v => v.generationNeedsRevision) && <span>待按新规则复核</span>}
      {item.sourceBlock && <span>源稿待核对</span>}
    </span>
  </>
}

function EditorialLabels({ source }: { source: Manuscript }) {
  const raw = source.metadata?.editorialLabels
  const labels = Array.isArray(raw) ? [...new Set(raw.filter(
    (label): label is string => typeof label === 'string' && /^[\u3400-\u9fff]{2,10}$/.test(label),
  ))].slice(0, 3) : []
  return labels.length
    ? <ul aria-label="内部标签">{labels.map(label => <li key={label}>{label}</li>)}</ul>
    : <small>待归类</small>
}

function PublicSources({ body }: { body: string }) {
  const { links } = articleSources(body)
  if (!links.size) return null
  return <section className="ms-source-details" aria-label="来源">
    <strong>来源</strong>
    <ul>{Array.from(links, ([url, name]) => (
      <li key={url}><a href={url} target="_blank" rel="noopener noreferrer">{name}</a></li>
    ))}</ul>
  </section>
}

function SourceDetails({ source }: { source: Manuscript }) {
  const metadata = source.metadata
  const warnings = Array.isArray(metadata?.warnings)
    ? metadata.warnings.filter((w): w is string => typeof w === 'string') : []
  const images = Array.isArray(metadata?.images) ? metadata.images : []
  if (!warnings.length && !images.length) return null
  return <details className="ms-source-details">
    <summary>原稿来源与配图授权 · {source.source}{warnings.length > 0 && <span className="ms-warning">　{warnings.length} 条提醒</span>}</summary>
    {warnings.map((warning, i) => <p key={i} className="ms-warning">{warning}</p>)}
    {images.map((value: unknown, i) => {
      const image = (value && typeof value === 'object' ? value : {}) as Record<string, unknown>
      return <p key={i}>{i + 1}. {image.role === 'cover' ? '封面' : '配图'} · {typeof image.license === 'string' && image.license ? image.license : '授权待核对'}
        {typeof image.source === 'string' && image.source && <small>{image.source}</small>}</p>
    })}
  </details>
}

// Preserve edits across in-app navigation. A changed server revision must be reconciled explicitly.
function useLocalCopy<T extends TextMedia>(key: string, initial: T, revision?: number) {
  const storageKey = 'ms:' + location.pathname + ':' + key
  const [cache] = useState(() => {
    try { return JSON.parse(sessionStorage.getItem(storageKey) || 'null') as { data: T; revision?: number } | null }
    catch { return null }
  })
  const [stale, setStale] = useState(!!cache && cache.revision !== revision)
  const [draft, setDraft] = useState<T>(() => !stale && cache ? cache.data : initial)
  const [storageError, setStorageError] = useState(false)
  const latest = useRef(draft)
  const dirty = JSON.stringify(draft) !== JSON.stringify(initial)
  function clear() {
    try { sessionStorage.removeItem(storageKey) } catch { setStorageError(true) }
    setStale(false)
  }
  function patch(data: Partial<T>) {
    const next = { ...latest.current, ...data }
    latest.current = next
    setDraft(next)
    try {
      sessionStorage.setItem(storageKey, JSON.stringify({ data: next, revision }))
      setStorageError(false)
    } catch { setStorageError(true) }
  }
  function discard() {
    latest.current = initial
    setDraft(initial)
    clear()
  }
  return { draft, patch, dirty, clear, discard, stale, cache, recover: () => { if (cache) patch(cache.data); setStale(false) }, storageError }
}

function NewSource({ seed, done, scope, creator, accounts }: { scope: string; creator?: Account; accounts:Account[]; seed?: Seed; done: (item: Manuscript) => void }) {
  const { draft, patch, clear, storageError, dirty } = useLocalCopy<TextMedia>(scope + ':new:' + (seed?.nonce ?? 'blank'),
    { title: seed?.title ?? '', body: seed?.body ?? '', media: seed?.media ?? [] })
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const active = useRef(true)
  useEffect(() => {
    active.current = true
    return () => { active.current = false }
  }, [])
  async function save() {
    setSaving(true)
    setError('')
    try {
      const original = creator && !seed ? { ...draft, metadata: {
        accountId: creator.accountId, platform: creator.platform, bindingGeneration: creator.bindingGeneration,
      } } : draft
      const item = await manuscripts.create(original, seed)
      if (!active.current) return
      clear()
      done(item)
    } catch (e) { setError(message(e)) }
    finally { setSaving(false) }
  }
  return <fieldset className="ms-source ms-new" disabled={saving}>
    <div className="ms-row ms-between ms-new-heading">
      <h2>新建原稿</h2>
      <small>{saving ? '正在保存' : dirty && !storageError ? '已暂存到本标签页' : '未保存'}</small>
    </div>
    <p>{creator && (!seed || seed.accountId)
      ? <>原稿和附件归属 <strong title={creator.accountId}>{accountLabel(
          creator.displayName, isChannel(creator.platform) ? channels[creator.platform].label : creator.platform,
          accounts.some(other=>other.accountId!==creator.accountId && other.displayName===creator.displayName &&
            other.platform===creator.platform) ? accountPrefix(accounts,creator.accountId) : '',
        )}</strong></>
      : '此原稿保存到共享稿库。'}</p>
    <label><span className="ms-visual-label">原稿标题</span><input className="ms-title" placeholder="给这篇原稿起个名字" value={draft.title} onChange={e => patch({ title: e.target.value })} /></label>
    <label><span className="ms-visual-label">原稿正文</span><textarea className="ms-body" placeholder="粘贴已有稿件，或在这里开始写作…" value={draft.body} onChange={e => patch({ body: e.target.value })} /></label>
    <MediaEditor media={draft.media} change={media => patch({ media })} />
    {seed?.generationContract && <RequirementsCheck label="原稿初检" generationContract={seed.generationContract}
      generationReport={seed.generationReport} stale={seed.title !== draft.title || seed.body !== draft.body ||
        JSON.stringify(seed.media ?? []) !== JSON.stringify(draft.media)} />}
    {storageError && <p role="alert">浏览器暂存失败，请先保存原稿再切换</p>}
    {error && <p role="alert">{error}</p>}
    <div className="ms-row ms-between ms-new-actions">
      <small>正文 {Array.from(draft.body.trim()).length} 字 · {!draft.title.trim() || !draft.body.trim() ? '请填写标题和正文' : '保存后可制作平台版本'}</small>
      <button className={primary} disabled={saving || !draft.title.trim() || !draft.body.trim()} onClick={save}>{saving ? '保存中…' : '保存原稿'}</button>
    </div>
  </fieldset>
}

type EditorProps = Pick<StudioProps, 'persona' | 'renderTools' | 'initialFocus' | 'discussedRevision'> & {
  focusConsumed: { current: boolean }
  scope: string
  source: Manuscript
  collabOpen: boolean
  onCollab: (open: boolean) => void
  basisVersion?: string
  version?: Variant
  platform: Channel
  accounts: Account[]
  publishTargets?: PublishTarget[]
  skills: string[]
  done: (item: Manuscript, versionId: string, notice: string) => void
}

function variantLabel(variant: Variant) {
  if (variant.generationNeedsRevision) return variant.status === 'draft' ? '待补件' : '历史记录 · 待复审'
  return ['manual-note', 'calendar-manual'].includes(variant.receiptSource ?? '') ? '已标记发布' : states[variant.status]
}

function ToolStage({ renderTools, context }: { renderTools: StudioProps['renderTools']; context: ManuscriptTools }) {
  return renderTools?.(context)
}

function Editor({ initialFocus, discussedRevision, focusConsumed, scope, source, collabOpen, onCollab, basisVersion, version, platform, accounts, publishTargets, skills, persona, done, renderTools }: EditorProps) {
  const articles = source.variants.filter(v => v.platform === 'wechat-oa' && v.format === 'article' && !v.requestOnly)
  const [basisId, setBasisId] = useState(platform === 'wechat-oa' ? '' : (articles.find(v => v.id === basisVersion) ?? articles.at(-1))?.id ?? '')
  const basis = articles.find(v => v.id === basisId)
  const base = basis ? { ...source, title:basis.title, body:basis.body, media:basis.media } : source
  const selectedAccount = accounts.find(account => scope === account.accountId + ':' + account.bindingGeneration)
  const creator = source.source === 'manual' && !sourceField(source, 'accountId') && selectedAccount?.platform === platform
    ? selectedAccount : undefined
  const initial = draftFrom(base, platform, version, creator)
  const { draft, patch: updateDraft, dirty, clear, discard, stale, cache, recover, storageError } = useLocalCopy<Draft>(
    [scope, source.id, platform, version?.id ?? 'new'].join(':'), initial, version?.revision)
  const [preview, setPreview] = useState(false)
  const toolsBar = useRef<HTMLDivElement>(null)
  const inspector = useRef<HTMLElement>(null)
  const writing = useRef<HTMLDivElement>(null)
  const reviewTask = initialFocus === 'review'
  const [bodyVisible, setBodyVisible] = useState(false)
  const editScroll = useRef(0)
  const previewButton = useRef<HTMLButtonElement>(null)
  const [focusMode, setFocusMode] = useState(false)
  const [style, setStyle] = useState('')
  const sameChannel = sourceChannel(source) === platform
  const [date, setDate] = useState(() => version?.date || (sameChannel && sourceField(source, 'date')) || localDay())
  const [time, setTime] = useState(() => version?.time || (sameChannel && sourceField(source, 'time')) || '10:00')
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const active = useRef(true)
  const [undo, setUndo] = useState<Draft>()
  const [suggestion, setSuggestion] = useState<{ before: Draft; copy: RewriteCandidate }>()
  const [adopted, setAdopted] = useState<RewriteCandidate>()
  const [checked, setChecked] = useState<{ version: Variant; result: GenerationResult }>()
  const checkResult = checked && checked.version === version ? checked.result : version
  const [failedCheck, setFailedCheck] = useState<Variant>()
  const needsRecheck = !!version && failedCheck === version
  const needsCreator = !!creator && !draft.accountId
  const mediaIssue = reviewMediaIssue(draft)
  const article = platform === 'wechat-oa' && draft.format === 'article'
  const needsRevision = !!version?.generationNeedsRevision
  const strictPending = article && !!checkResult?.generationContract?.requirements?.length && (generationStatus(checkResult) !== 'passed')
  const checksPassed = !needsRevision && !strictPending && !mediaIssue && !needsCreator && !needsRecheck && (!checkResult || permitsDelivery(checkResult))
  const abort = useRef<AbortController | null>(null)
  useEffect(() => {
    active.current = true
    return () => { active.current = false; abort.current?.abort() }
  }, [])
  const layout = article ? positions(source, draft) : {}
  const footer = articleSources(draft.body)
  const blockCount = paragraphs(article ? footer.before : draft.body).length
  function editBody(body: string) {
    const anchors = article && paragraphs(draft.body).length !== paragraphs(body).length
    patch(anchors ? { body, placements:moveAnchors(draft.body, body, layout) } : { body })
  }
  const place = (path: string, after: number) => {
    checkpoint()
    patch({ placements:{ ...layout,[path]:after } })
  }
  const missingCover = article ? lacksCover(source, draft) : missingSourceCover(source, draft.media)
  const captions = article ? captionsFor(source, draft, layout) : {}
  const [snapshot, setSnapshot] = useState<Draft>()
  const lastEdit = useRef('')
  function checkpoint() { lastEdit.current = ''; setSnapshot(draft) }
  function patch(data: Partial<Draft>) {
    if (draft.visualReview && !Object.hasOwn(data, 'visualReview') &&
      (data.media || data.placements || data.format || data.body !== undefined)) {
      const next = { ...draft, ...data }
      if (next.format !== draft.format || JSON.stringify(positions(source, next)) !== JSON.stringify(layout)) {
        data = { ...data, visualReview: null }
        setNotice('正文图或所在段落已变更，请重新核对正文图用途')
      }
    }
    const kind = Object.keys(data).join(',')
    if (kind !== lastEdit.current || data.media || data.placements) setSnapshot(draft)
    lastEdit.current = kind
    if (draft.sourceGenerationId && !Object.hasOwn(data, 'sourceGenerationId') &&
      (['mode', 'skill', 'format', 'accountId'] as const).some(key => data[key] !== undefined && data[key] !== draft[key])) {
      setNotice('改写方式或体裁已变更，保存时将按当前选择核对')
      updateDraft({ ...data, sourceGenerationId: undefined })
    } else updateDraft(data)
  }
  function changeMedia(media: string[], promote=false) {
    checkpoint()
    if (!article) return patch({ media })
    const lostCover = draft.media.length > 0 && !media.includes(draft.media[0])
    const coverMissing = !promote && (missingCover || lostCover) && !!media.length
    if (article && footer.before !== draft.body) {
      const next = positions(source, { ...draft, media, coverMissing })
      for (const path of Object.keys(next)) if (!(path in layout)) next[path] = blockCount
      patch({ media, coverMissing, placements:next })
    } else patch({ media, coverMissing })
  }
  const needsCover = platform === 'wechat-oa' && draft.format === 'article' && missingCover
  const history = !!version && isHistory(version)
  const readOnly = version?.status === 'published' || history || !!source.latestId && source.latestId !== source.id
  const session = useEditorialSession({ source, version: history ? undefined : version, done, clear })
  const collabBusy = !!version && !history && (session.saving || !!session.pending || !session.history)
  const hold = collabBusy || session.ahead || !!session.conflicts.length
  const prior = cache?.revision ? session.history?.snapshots[cache.revision] : undefined
  const recoverable = prior && cache && prior.accountId === version?.accountId &&
    canCollaborate(draftFrom(source, platform, prior), cache.data)
  const collaborative = !!version && !needsRevision && canCollaborate(initial, draft)
  const canEdit = !busy && !readOnly && !stale && !collabBusy
  const lockedTextChanged = session.locked && (draft.title !== initial.title || draft.body !== initial.body)
  const canSave = canEdit && !needsCreator && !session.loading && !lockedTextChanged && !draft.requestOnly &&
    (!version || dirty || needsRevision) && (!hold || collaborative)
  const previousMedia = useRef<Partial<Record<Draft['format'], string[]>>>({})
  function switchFormat(format: Draft['format']) {
    previousMedia.current[draft.format] = draft.media
    const media = previousMedia.current[format] ?? (draft.format === 'text' ? source.media
      : format === 'video' && source.media.some(isVideo) ? source.media.filter(isVideo) : draft.media)
    patch({ format, media: sourceMediaFor(media, format) })
    setUndo(undefined)
  }
  const ready = !!version && !dirty && !stale && !draft.requestOnly && version.status !== 'draft'
  const channel = channels[platform]
  const hint = channelHint(platform, draft.format)
  const valid = !!draft.title.trim() && !!draft.body.trim() && (draft.mode !== 'skill' || !!draft.skill)
  const eligible = accounts.filter(account => account.platform === platform)
  const platformTargets = publishTargets?.filter(account => account.platform === platform) ?? []
  const manualOnly = version?.publishTargetChosen === true && (!version.accountId || version.manualOnly === true)
  const currentTarget = !manualOnly && version?.publishTargetChosen
    ? platformTargets.find(account => account.accountId === version.accountId) : undefined
  const savedTarget = manualOnly ? '' : version?.publishTargetChosen ? version.accountId : 'unselected'
  const [target, setTarget] = useState(savedTarget)
  const bindingChanged = !!currentTarget && version?.publishTargetChosen === true &&
    currentTarget.bindingGeneration !== version.publishTargetGeneration
  const targetChanged = target !== savedTarget || bindingChanged
  const namedUnavailable = !manualOnly && !!version?.publishTargetChosen && !!version.accountId && !currentTarget
  const targetValid = target === '' || platformTargets.some(account => account.accountId === target)
  const canRelease = ready && checksPassed && !needsCover && !targetChanged && !namedUnavailable &&
    (savedTarget !== 'unselected' || (platform === 'wechat-oa' && !version.accountId))
  const finalizeAndStore = article && !!currentTarget?.browserDraft && !targetChanged && version?.publishTargetChosen === true
  const deliveryLabel = bindingChanged ? '账号已重新绑定，请重新确认发布目标'
    : targetChanged ? '发布目标已修改，等待确认'
      : manualOnly ? '发布目标 · 无（仅人工交接）'
        : namedUnavailable ? '发布目标 · 当前账号不可用'
          : currentTarget ? '发布目标 · ' + currentTarget.displayName
            : '发布目标 · 未选择'
  const accountName = currentTarget?.displayName ??
    (eligible.find(account => account.accountId === draft.accountId)?.displayName || draft.accountId)
  async function run(label: string, job: () => Promise<void>) {
    if (busy) return
    setBusy(label)
    setError('')
    setNotice('')
    try { await job() }
    catch (e) { if (!(e instanceof Error && e.name === 'AbortError')) setError(message(e)) }
    finally { setBusy('') }
  }
  function adoptCopy(result: RewriteCandidate) {
    setSuggestion(undefined)
    setAdopted(result)
    setUndo(draft)
    patch({
      title: result.title, body: result.body, tags: result.tags, media: result.media,
      sourceGenerationId: result.generationOperationId,
      placements: undefined, captions: undefined, coverMissing: undefined, requestOnly: false,
    })
    setNotice(result.tags ? '已填入编辑区，请核对后保存' : '正文已填入。可点「生成话题」补齐话题。')
  }
  function adapt() {
    void run('生成或查回改写…', async () => {
      abort.current = new AbortController()
      const result = draft.mode === 'original'
        ? { title: base.title, body: base.body, tags: basis?.tags || draft.tags, media: sourceMediaFor(base.media, draft.format), recovered: false }
        : await manuscripts.adapt(base, draft, persona, style, abort.current.signal, {
          basis, version, bindingGeneration: eligible.find(a => a.accountId === draft.accountId)?.bindingGeneration,
        })
      if (abort.current.signal.aborted || !active.current) return
      if (result.recovered || version && !version.requestOnly ||
        draft.title !== initial.title || draft.body !== initial.body || draft.tags !== initial.tags) {
        setSuggestion({ before: draft, copy: result })
        setNotice((result.recovered ? '已查回原改写。' : '') + '当前内容已保留，请对照后决定是否采用。')
        return
      }
      adoptCopy(result)
    })
  }
  async function generateTopics(copy: Pick<TextMedia, 'title' | 'body'> = draft) {
    return (await request<{ tags:string }>('/api/manuscript-adapt/topics', { method:'POST',
      headers:{ 'Content-Type':'application/json' }, body:JSON.stringify({
        title: copy.title, body: copy.body, platform, format: draft.format, manuscriptId: source.id,
        sourceVersion: source.sourceVersion, targetId: version?.id, targetRevision: version?.revision,
        targetAccountId: draft.accountId, bindingGeneration: eligible.find(a => a.accountId === draft.accountId)?.bindingGeneration,
      }) })).tags
  }
  function prepareEdit(before: Draft, after: Draft) {
    if (!article || before.media === after.media && before.placements === after.placements &&
      before.captions === after.captions && before.coverMissing === after.coverMissing) return editorialChange(before, after)
    const anchors = positions(source, after)
    return editorialChange(before, { ...after, placements: anchors, captions: captionsFor(source, after, anchors),
      coverMissing: lacksCover(source, after) })
  }
  function save() {
    if (!canSave || !valid) return
    if (collaborative) {
      session.submit(prepareEdit(initial, draft))
      return
    }
    void run('保存中…', async () => {
      const result = await manuscripts.save(source.id, { ...draft, accountId: draft.accountId, placements: article ? layout : undefined,
        captions: article ? captions : undefined, coverMissing: article ? missingCover : undefined }, version)
      if (!active.current) return
      clear()
      window.dispatchEvent(new Event('manuscript-calendar-updated'))
      const savedId = result.changedVariantId ?? version?.id ?? ''
      const saved = result.variants.find(row => row.id === savedId)
      const previous = version ?? source
      const replaced = article && saved?.media.some((path, i) => {
        const prior = previous.mediaHashes?.[previous.media.indexOf(path)]
        return prior && saved.mediaHashes?.[i] && prior !== saved.mediaHashes[i]
      })
      done(result, savedId, replaced ? '同名图片内容已变更，请重新核对图源、许可、图注和选图依据。'
        : needsRevision ? '已保存新修订，请查看本版交稿检查并重新审校。'
        : version && version.status !== 'draft' ? '修改已保存，请重新确认定稿。' : '已保存' + channel.label + '版本')
    })
  }
  async function checkGeneration(review?: GenerationReview) {
    if (!version || needsRevision || busy || dirty || stale || readOnly || hold || source.sourceBlock) return
    setBusy('正在核对本版…')
    setError('')
    setNotice('')
    try {
      const result = await manuscripts.checkGeneration(source.id, version, review)
      if (!active.current) return
      if (!result.generationReport) throw Error('没有取得本版报告，请重试')
      setChecked({ version, result })
      setFailedCheck(undefined)
      if (result.generationReport.reviewState === 'rework') {
        setNotice('已记录返工意见，请修订稿件并保存后再核对。')
      } else if (review && result.generationReport.status === 'review') {
        throw Error('本次依据未能覆盖全部待确认项，请核对内容和例外理由')
      }
    } catch (cause) {
      if (active.current && checksPassed) setFailedCheck(version)
      throw cause
    } finally {
      if (active.current) setBusy('')
    }
  }
  async function downloadBody(saved: Variant) {
    const prefix = window.location.pathname.replace(/\/index\.html$/, '').replace(/\/$/, '')
    const response = await fetch(prefix + manuscripts.bodyPath(source.id, saved), { cache: 'no-store' })
    if (!response.ok || !response.headers.get('Content-Type')?.startsWith('text/markdown')) {
      throw Error('未取得本版正文，请核对稿件版本和创作账号后重试。')
    }
    const documentBody = await response.blob()
    if (!active.current) return
    const link = document.createElement('a')
    link.href = URL.createObjectURL(documentBody)
    link.download = (saved.title || '稿件').slice(0, 48) + '-v' + saved.revision + '.md'
    link.click()
    setTimeout(() => URL.revokeObjectURL(link.href), 30000)
  }
  function downloadPackage(path: string) {
    const link = document.createElement('a')
    link.href = mediaUrl(path)
    link.download = path.split('/').pop() ?? '稿件.zip'
    link.click()
  }
  function downloadReviewedPackage() {
    if (!version?.packagePath || !canRelease || busy || dirty || stale || hold) return
    const path = version.packagePath
    void run('核对交接包…', async () => {
      if (version.generationContract) {
        const result = await manuscripts.checkGeneration(source.id, version).catch(cause => {
          if (active.current) setFailedCheck(version)
          throw cause
        })
        if (!active.current) return
        if (!result.generationReport) {
          setFailedCheck(version)
          throw Error('无法读取交稿报告，请重新核对账号和稿件')
        }
        setChecked({ version, result })
        if (!permitsDelivery(result)) throw Error('当前交稿要求尚未满足，请先处理检查结果')
      }
      downloadPackage(path)
    })
  }
  function confirmTarget() {
    if (!version || dirty || stale || readOnly || draft.requestOnly || source.sourceBlock || !targetChanged || !targetValid) return
    const generation = platformTargets.find(account => account.accountId === target)?.bindingGeneration
    void run('确认发布目标中…', async () => {
      const result = await manuscripts.setPublishTarget(source.id, version, target, generation)
      if (!active.current) return
      clear()
      window.dispatchEvent(new Event('manuscript-calendar-updated'))
      done(result, version.id, target ? '已更新发布账号' : '发布目标为「无」，可继续人工交接')
    })
  }
  function action(name: Exclude<Action, 'record'>) {
    if (!version || dirty || stale || needsCover || source.sourceBlock || hold || !valid || !checksPassed) return
    if (name !== 'review' && !canRelease) return
    void run(name === 'review' && finalizeAndStore ? '正在定稿并存入公众号草稿箱…' : '正在更新…', async () => {
      const fields = name === 'schedule' ? { date, time } : {}
      if (name === 'review' && finalizeAndStore && currentTarget) {
        const result = await manuscripts.finalizeWeChat(source.id, version, currentTarget.accountId, currentTarget.bindingGeneration)
        if (!active.current) return
        const draftReceipt = result.draft?.receipt
        clear()
        window.dispatchEvent(new Event('manuscript-calendar-updated'))
        done(result.item, version.id, draftReceipt?.draft && draftReceipt.media_id
          ? '已定稿并存入公众号草稿箱 · ' + draftReceipt.media_id
          : '已定稿。草稿写入待处理。' + (result.message ? ' ' + result.message : ' 请核对草稿箱后重试。'))
        return
      }
      const result = await manuscripts.action(source.id, version, name, fields)
      if (!active.current) return
      clear()
      const next = result.variants.find(v => v.id === version.id)
      if (name === 'handoff' && next?.packagePath) downloadPackage(next.packagePath)
      window.dispatchEvent(new Event('manuscript-calendar-updated'))
      done(result, version.id, {
        review: '已确认审核，可排期或交接',
        schedule: '已加入日历，届时仍需人工发布',
        handoff: '已生成交接包，请到官方平台完成发布',
      }[name])
    })
  }
  function confirmReview() {
    if (!version || dirty || stale || busy || needsCover || source.sourceBlock || hold || !valid || !checksPassed) return
    action('review')
  }
  function copy(part: 'body' | 'rich' | 'title' = 'body') {
    void run('复制中…', async () => {
      const body = publicationCopy(draft)
      if (part === 'rich') {
        await navigator.clipboard.write([new ClipboardItem({
          'text/html': articleHtml(source, draft, layout),
          'text/plain': new Blob([body], { type: 'text/plain' }),
        })])
      } else await navigator.clipboard.writeText(part === 'title' ? draft.title : body)
      setNotice(part === 'rich' ? '已复制正文图文，封面和标题另取。请核对粘贴后的图片' : part === 'title' ? '已复制标题' : platform === 'twitter-x' ? '已复制标题、正文与话题' : '已复制正文与话题')
    })
  }
  function renderToolStage(toolStage: 'production' | 'release', receiptOnly = false) {
    return <ToolStage renderTools={renderTools} context={{
      ...draft, accountId: toolStage === 'production' ? draft.accountId : version?.accountId ?? '',
      bindingGeneration: eligible.find(a => a.accountId === draft.accountId)?.bindingGeneration,
      toolStage, receiptOnly, missingCover, sourceId: source.id,
      sourceMedia: source.media, variantId: version?.id, revision: version?.revision,
      status: version?.status, dirty, publishTargetChosen: version?.publishTargetChosen,
      draftPreparation: currentTarget?.draftPreparation,
      browserDraft: currentTarget?.browserDraft,
      placements: article ? layout : undefined, captions: article ? captions : undefined,
      apply: (fields) => { checkpoint(); patch(article && fields.media ? { ...fields, coverMissing: false } : fields) },
    }} />
  }

  const stateLabel = session.pending ? '写入结果待查回' : dirty ? (version ? 'V' + version.revision + ' · 未保存' : '未保存')
    : readOnly ? '只读' : session.locked ? '正文已锁定' : draft.requestOnly ? '待改写'
      : version ? '版本 ' + version.revision + ' · ' + (strictPending && version.status !== 'draft' ? '待复核' : variantLabel(version)) : '新版本'
  // On a narrow screen the two panes share the studio scrollport. Keep the
  // jump action in sync even when the reader scrolls back without using it.
  useEffect(() => {
    const pane = writing.current
    if (!reviewTask || !pane || preview) return
    const observer = new IntersectionObserver(([entry]) => setBodyVisible(entry.isIntersecting), {
      root: pane.closest('.ms-studio'), rootMargin: '-100px 0px 0px',
    })
    observer.observe(pane)
    return () => observer.disconnect()
  }, [reviewTask, preview])
  function jumpReviewPane() {
    if (bodyVisible) {
      if (inspector.current) revealSection(inspector.current, 'review', !checksPassed || dirty)
    } else {
      writing.current?.focus({ preventScroll: true })
      writing.current?.scrollIntoView({ block: 'start' })
    }
  }
  function togglePreview() {
    const bar = toolsBar.current
    const viewport = bar?.closest('.ms-studio')
    if (viewport && !preview) editScroll.current = viewport.scrollTop
    setFocusMode(false)
    setPreview(!preview)
    requestAnimationFrame(() => {
      if (!viewport || !bar?.isConnected) return
      if (preview) {
        previewButton.current?.focus({ preventScroll: true })
        // On a wide review the inspector remained visible and may have scrolled
        // further while the reviewer compared the image and original.
        if (!reviewTask || !bodyVisible) viewport.scrollTop = editScroll.current
      } else if (!bar.getClientRects().length) {
        viewport.scrollTop = 0
        viewport.querySelector<HTMLElement>('.mlp-return')?.focus({ preventScroll: true })
        return
      }
      // Focusing a sticky button can shift the outer viewport before click.
      // Do not lose the form or reset a reviewer already partway down it.
      if (reviewTask && inspector.current && (!preview || !bodyVisible)) {
        const anchor = inspector.current.querySelector<HTMLElement>(':scope > .requirements-check[open] > summary')
        if (anchor && anchor.getBoundingClientRect().top > bar.getBoundingClientRect().bottom + 32) {
          anchor.scrollIntoView({ block: 'start', inline: 'nearest' })
        }
      }
    })
  }
  useEffect(() => {
    if (!initialFocus || focusConsumed.current || !version || !inspector.current ||
      session.loading || !session.history || session.error || session.pending || hold || stale ||
      source.sourceBlock || readOnly || preview || focusMode || busy) return
    const element = inspector.current
    const frame = requestAnimationFrame(() => {
      if (!element.isConnected || focusConsumed.current) return
      focusConsumed.current = revealSection(element, initialFocus, !checksPassed || dirty)
    })
    return () => cancelAnimationFrame(frame)
  }, [initialFocus, focusConsumed, version, session.loading, session.history, session.error,
    session.pending, hold, stale, source.sourceBlock, readOnly, preview, focusMode, busy, checksPassed, dirty])
  const discussed = discussedRevision && session.history?.snapshots[discussedRevision]
  const collaboration = { session, busy: !!busy, dirty: dirty || stale, readOnly: readOnly || !!source.sourceBlock || !!version?.requestOnly }
  return <>
    {version && !history && <EditorialAlerts {...collaboration} version={version} />}
    {history && <p className="ms-notice">这是只读历史版本。选择「另建平台版本」可从原稿制作图文或文字稿。</p>}
    {stale && !history && cache && <section className="ms-cache" role="alert">
        服务器已有新版。本机暂存基于版本 {cache.revision}，请先核对差异。
        <details><summary>查看本机暂存</summary>
          <p>{cache.data.title}</p><p>{cache.data.body}</p><p>{cache.data.tags}</p>
          <p>{cache.data.summary}</p><p>{cache.data.media.join('、')}</p>
        </details>
        <div className="ms-row">
          {recoverable ? <button className={btn} disabled={readOnly || collabBusy || session.loading} onClick={() =>
            session.submit(prepareEdit(draftFrom(source, platform, prior), cache.data), cache.revision)}>
            合并本机暂存</button> : cache.data.accountId === version?.accountId && <button className={btn}
            disabled={readOnly || collabBusy || session.locked || !!session.conflicts.length}
            onClick={() => { if (window.confirm('将暂存内容载入编辑区？请逐项核对正文、素材和图片位置后再保存。')) recover() }}>恢复暂存</button>}
          <button className={btn} disabled={!!session.pending} onClick={() => {
            if (window.confirm('确认放弃本机暂存并保留服务器版本？')) clear()
          }}>放弃暂存</button>
        </div>
      </section>}
      {source.sourceBlock && <p className="ms-warning" role="alert">{source.sourceBlock}</p>}
    <div className="ms-edit-layout" data-preview={preview} data-focus={focusMode} data-review={reviewTask} data-dirty={dirty}>
      <div className="ms-tools ms-row" ref={toolsBar}>
        <span className="ms-save-state">{stateLabel}</span>
        {dirty && !readOnly && <button className="sm-btn sm-btn--ghost" disabled={!canEdit || session.loading}
          onClick={() => {
            if (!window.confirm('放弃本机未保存的修改，恢复到编辑前的内容？')) return
            discard()
            setSnapshot(undefined)
            setUndo(undefined)
            lastEdit.current = ''
            setNotice('')
            setError('')
          }}>放弃修改</button>}
        <button type="button" className="sm-btn sm-btn--ghost ms-focus" aria-pressed={focusMode}
          onClick={() => { setPreview(false); setFocusMode(!focusMode) }}>{focusMode ? '显示属性' : '专注写作'}</button>
        {reviewTask && !preview && <button type="button" className="sm-btn sm-btn--ghost ms-narrow"
          onClick={jumpReviewPane}>{bodyVisible ? '审校' : '正文'}</button>}
        {!reviewTask && !preview && !dirty && <button className="sm-btn sm-btn--ghost ms-narrow" onClick={() => {
          inspector.current?.focus({ preventScroll: true })
          inspector.current?.scrollIntoView({ block: 'start' })
        }}>属性</button>}
        <button type="button" className="sm-btn ms-preview-switch" ref={previewButton}
          aria-pressed={preview} onClick={togglePreview}>{preview ? (reviewTask ? '编辑正文' : '稿件属性') : '预览'}</button>
        {!readOnly && <button className={primary} onClick={save} disabled={!valid || !canSave}>{needsRevision ? '保存新修订' : '保存平台稿'}</button>}
      </div>
    <div className="ms-main" ref={writing} tabIndex={-1}>
      {lockedTextChanged && <p role="alert">标题和正文已锁定，手改保留在本机。请刷新工作室后核对暂存内容</p>}
      {dirty && hold && !collaborative && <p role="alert">素材或设置改动需要核对当前版本，请刷新工作室并对照本机暂存</p>}
      {storageError && <p role="alert">本机暂存失败，请保存后再切换</p>}
      <div className="ms-feedback" aria-live="polite">
        {busy || notice}
        {busy === '生成中…' && <button className={btn} onClick={() => abort.current?.abort()}>取消生成</button>}
        {error && <div role="alert">{error}</div>}
      </div>
      <fieldset className="ms-editor ms-writing" disabled={!canEdit}>
        <textarea rows={1} aria-label="标题" placeholder="填写标题" className="ms-title" readOnly={session.locked}
          value={draft.title} onChange={e => patch({ title: e.target.value.replace(/[\r\n]+/g, ' ') })} />
        <textarea aria-label="正文" placeholder="在这里开始写作…" className="ms-body" readOnly={session.locked} value={draft.body} onChange={e => editBody(e.target.value)} />
      </fieldset>
    </div>
    <aside className="ms-inspector" ref={inspector} tabIndex={-1} aria-label="稿件属性">
      <h3>稿件属性</h3>
      {(creator || draft.accountId) && <section className="ms-creator" aria-label="创作账号">
        <p>创作账号 · {accountName || '未指定账号'}</p>
        {creator && needsCreator && !readOnly ? <>
          <p>当前经营账号是「{creator.displayName}」。关联后保存，按该账号包重新检查。</p>
          <button type="button" className={btn} disabled={!canEdit || hold} onClick={() => {
            setSuggestion(undefined)
            setUndo(undefined)
            patch({ accountId: creator.accountId, sourceGenerationId: undefined })
          }}>关联当前创作账号</button>
        </> : <small>{!version?.accountId && draft.accountId ? '保存后按本账号包核对。' : ''}{deliveryLabel}</small>}
      </section>}
      {adopted?.generationOperationId && adopted.generationOperationId === draft.sourceGenerationId &&
        <RequirementsCheck label="改写初检" generationContract={adopted.generationContract} generationReport={adopted.generationReport}
          stale={adopted.body !== draft.body || adopted.title !== draft.title || adopted.tags !== draft.tags ||
            JSON.stringify(adopted.media) !== JSON.stringify(draft.media)} />}
      {version && !history && matchesTaskOwner(version, selectedAccount) &&
        <DiscussManuscript source={source.id} version={version} account={selectedAccount}
          blocked={dirty || stale || !!busy || collabBusy || session.ahead || !!source.sourceBlock} />}
      {version && discussedRevision && discussedRevision !== version.revision && <section className="ms-notice" role="status">
        讨论时为 v{discussedRevision}，当前为 v{version.revision}。
        {discussed ? <details><summary>查看讨论时的原文（只读）</summary>
          <strong>{discussed.title}</strong><p style={{ whiteSpace: 'pre-wrap' }}>{discussed.body}</p>
        </details> : !session.loading && '原版待查回。'}
      </section>}
      {version && !history && <EditorialPanel {...collaboration} open={collabOpen} onOpen={onCollab} />}
      <details className="ms-fold">
        <summary>复制与下载<small>{draft.body.length} 字 · {draft.media.length} 项素材</small></summary>
      <div className="ms-row ms-copy-tools">
        {article && <button className={btn} disabled={!!busy || !!source.sourceBlock || !draft.body} onClick={() => copy('rich')}><IconCopy size={14} />复制正文图文</button>}
        <button className={btn} disabled={!!busy || !!source.sourceBlock} onClick={() => copy('title')}>复制标题</button>
        <button className={btn} disabled={!!busy || !!source.sourceBlock} onClick={() => copy()}>复制正文</button>
        {version && !version.requestOnly && !version.generationUnavailable &&
          (!version.accountId || version.accountId === selectedAccount?.accountId) &&
          <button className={btn} disabled={!!busy || dirty || stale || session.ahead || !!source.sourceBlock}
            onClick={() => run('正在下载正文…', () => downloadBody(version))}>下载正文 v{version.revision} · Markdown</button>}
        {draft.media.some(p => !isVideo(p)) && <button className={btn} disabled={!!busy}
          onClick={() => run('打包中…', () => downloadImages(source, draft, layout))}>下载全部图片 · {draft.media.filter(p => !isVideo(p)).length}</button>}
      </div>
      </details>
      <fieldset className="ms-editor ms-options" disabled={!canEdit}>
        <details className="ms-fold" open={draft.requestOnly || (!version && !article)}>
          <summary>格式与改写<small>{formats[draft.format]} · {modes[draft.mode]}</small></summary>
          <div className="ms-editor">
            <div className="ms-pair">
              <label>内容形式<select className="field" value={draft.format} onChange={e => switchFormat(e.target.value as Draft['format'])}>
                {history && <option value={draft.format}>{formats[draft.format]}（历史）</option>}
                {channel.formats.map(f => <option key={f} value={f}>{formats[f]}</option>)}
              </select></label>
            </div>
            {!readOnly && !session.locked && <details className="ms-rewrite" open={draft.requestOnly}>
              <summary>{article ? '改写公众号稿件' : '选择改写方式'}</summary>
              <div className="ms-adapt">
                {platform !== 'wechat-oa' && articles.length > 0 && <label>改写来源 · 已保存版本<select className="field" value={basisId} onChange={e => { setSuggestion(undefined); setBasisId(e.target.value) }}>
                  {articles.map((v,i) => <option value={v.id} key={v.id}>公众号稿 {i+1} · {variantLabel(v)} · {v.title}</option>)}
                  <option value="">最初原稿 · {source.title}</option>
                </select></label>}
                <div className="ms-modes">{(Object.keys(modes) as Draft['mode'][]).map(mode =>
                  <button key={mode} aria-pressed={draft.mode === mode} onClick={() => patch({ mode })}>{modes[mode]}</button>)}</div>
                {draft.mode === 'skill' && <label>写作技能<select className="field" value={draft.skill} onChange={e => patch({ skill: e.target.value })}>
                  <option value="">选择已安装的技能</option>{skills.map(skill => <option key={skill}>{skill}</option>)}
                </select></label>}
                {draft.mode !== 'original' && <input aria-label="补充写作要求" className="field" value={style} onChange={e => setStyle(e.target.value)}
                  placeholder={draft.mode === 'style' ? '保留作者风格，可补充语气、节奏等要求' : '补充写作要求（可选）'} />}
                <div className="ms-row">
                  <button className={btn} onClick={adapt} disabled={needsCreator || (draft.mode === 'skill' && !draft.skill)}><IconSkills size={14} />{draft.mode === 'original' ? '重新载入原文' : basis ? '从公众号稿改写为' + channel.label : '从原稿生成'}</button>
                  {undo && <button className={btn} onClick={() => { patch(undo); setUndo(undefined); setNotice('已恢复生成前的内容') }}>撤销生成</button>}
                  {draft.requestOnly && <span className="ms-warning">Agent 已请求改写，请生成后保存</span>}
                </div>
                {suggestion && <section aria-label="改写对照">
                  <strong>{suggestion.copy.title}</strong>
                  <p style={{ whiteSpace: 'pre-wrap' }}>{suggestion.copy.body}</p>
                  <p>{suggestion.copy.tags}</p>
                  {(suggestion.copy.generationContract || suggestion.copy.generationReport) &&
                    <RequirementsCheck label="候选交稿检查" generationContract={suggestion.copy.generationContract}
                      generationReport={suggestion.copy.generationReport} />}
                  <button className={btn} disabled={hold || JSON.stringify(draft) !== JSON.stringify(suggestion.before)}
                    onClick={() => adoptCopy(suggestion.copy)}>采用改写</button>
                  <button className={btn} onClick={() => setSuggestion(undefined)}>保留现稿</button>
                </section>}
              </div></details>}
            <label>话题<input className="field" value={draft.tags} placeholder="用逗号分隔" onChange={e => patch({ tags: e.target.value })} /></label>
            <div className="ms-editorial-labels">
              <span>内部标签</span>
              <EditorialLabels source={source} />
            </div>
            {!readOnly && <div><button className={btn} disabled={!draft.body.trim()} onClick={()=>
              void run('生成或查回话题…', async () => {
                const tags = await generateTopics()
                if (!active.current) return
                if (draft.tags.trim() && draft.tags !== tags && !window.confirm('保留现有话题，还是改用「' + tags + '」？确定后替换现有话题。')) return
                patch({ tags })
              })}>生成话题</button></div>}
          </div>
        </details>
        <details className="ms-fold ms-summary-edit" open={checkResult?.generationReport?.checks.some(row => row.kind === 'summary' && row.status === 'blocked')}>
          <summary>分享摘要<small>{draft.summary?.trim().length || 0} 字</small></summary>
          <textarea aria-label="分享摘要" className="sm-field" rows={3} maxLength={2000} placeholder="用短文概括这篇稿件"
            value={draft.summary ?? ''} onChange={e => patch({ summary: e.target.value })} />
        </details>
        {hint && <small>{hint}审核后可下载交接包，在官方平台手工发布。</small>}
        {mediaIssue && <p className="ms-warning" role="status">{mediaIssue}</p>}
        {needsCover && <p className="ms-warning" role="status">公众号文章待补封面。请制作新封面或导入一张新图并设为封面，保存后再审核。原稿正文图会保留。</p>}
        {draft.format === 'text' ? platform === 'twitter-x' ? null : <small>文字稿仅保留标题、正文和话题。如果平台要求配图，请切换到图文。</small> :
          <MediaEditor media={draft.media} canCover={article || draft.format === 'image'} layout={article ? { positions:layout,count:blockCount,place,captions,
            evidence: path => imageEvidenceFor(source, draft, path),
            setEvidence: (path, value) => patch({ imageEvidence: { ...draft.imageEvidence, [path]: value } }),
            caption:(path,value)=>patch({ captions:{ ...draft.captions,[path]:value } }) } : undefined} missingCover={needsCover} imagesOnly={draft.format === 'image' || draft.format === 'article'} change={changeMedia} />}
        {article && <details className="ms-fold ms-visual-review">
          <summary>正文图用途核对<small>{Object.values(layout).filter(position => position > 0).length} 处已定位</small></summary>
          {Object.values(layout).some(position => position > 0) ? <>
            <small>本次说明对应以下正文图。更换图片或调整图位后需重新核对。</small>
            {Object.entries(layout).filter(([, position]) => position > 0).map(([path, position]) =>
              <p key={path}>第 {position} 段后 · {path.split('/').pop()}</p>)}
            <label>图类<select className="sm-field" value={draft.visualReview?.kind ?? ''} onChange={event => {
              const kind = event.target.value as VisualReview['kind'] | ''
              patch({ visualReview: kind ? { kind, reason: draft.visualReview?.reason ?? '' } : null })
            }}>
              <option value="">尚未填写</option><option value="none">纯文字或无合适图片</option><option value="source">原始证据图</option>
              <option value="chart">数据图表</option><option value="illustration">示意插图</option>
            </select></label>
            {draft.visualReview && <label>选图依据<textarea className="sm-field" rows={3} maxLength={2000}
              value={draft.visualReview.reason} placeholder="至少 4 个文字，说明具体细节如何帮助读者理解正文"
              onChange={event => draft.visualReview && patch({ visualReview: { ...draft.visualReview, reason: event.target.value } })} /></label>}
          </> : <p>请在「封面与配图」添加正文图，并选定所在段落。封面单独保留。</p>}
        </details>}
        {article && !readOnly && <details className="ms-fold ms-origin-links">
          <summary>稿末原链<small>{footer.links.size} 条</small></summary>
          {session.locked ? <p>请在「协作改稿」解除正文锁定后补原链。</p> : <>
            <label>来源清单<textarea className="sm-field" rows={4} aria-label="稿末原链"
              value={footer.section} onChange={e => editBody(footer.replace(e.target.value))}/></label>
            <small>每行填写材料名、空格、·、空格和公开原链。自动同步到正文的「## 来源」。</small>
            {footer.malformed && <p className="ms-warning">有来源行缺少材料名、分隔符或有效网址。</p>}
            {footer.followed && <p className="ms-warning">来源后还有其他章节，请在正文中把来源移至稿末。</p>}
          </>}
        </details>}
        <PublicSources body={draft.body} />
        <SourceDetails source={source} />
        {!readOnly && !source.sourceBlock && draft.format !== 'text' && renderToolStage('production')}
      {sourceField(source, 'ideaId') && <p className="ms-origin"><a href="#/ideas">返回选题库</a> · 选题 v{String(source.metadata?.ideaRevision)}
        {sourceField(source, 'source') && ' · 来源 ' + sourceField(source, 'source')}</p>}
      </fieldset>
      {!version && (source.generationContract || source.generationUnavailable) && !draft.sourceGenerationId && <RequirementsCheck label="原稿交稿检查"
        generationUnavailable={source.generationUnavailable}
        generationContract={source.generationContract} generationReport={source.generationReport} stale={dirty} />}
      {version && <RequirementsCheck key={version.id} generationContract={checkResult?.generationContract}
        generationReport={checkResult?.generationReport} generationUnavailable={checkResult?.generationUnavailable}
        generationReviewHistory={checkResult?.generationReviewHistory}
        stale={dirty || stale || session.ahead || needsRecheck}
        disabled={!!busy || hold || draft.requestOnly || targetChanged || needsCreator}
        onEditBody={canEdit && !session.locked ? () => {
          if (preview) setPreview(false)
          requestAnimationFrame(() => { if (inspector.current) revealSection(inspector.current, 'body') })
        } : undefined}
        onCheck={checkResult?.generationContract && !needsRevision && !dirty && !stale && !readOnly && !source.sourceBlock ? checkGeneration : undefined} />}
      {version && !history && (!source.sourceBlock || readOnly) && <fieldset className="ms-handoff" disabled={!!busy || dirty || stale || draft.requestOnly || hold}>
        <h3 tabIndex={-1}>审稿与交付</h3>
        {!readOnly && (ready || article || !!version.accountId) && <div className="ms-row">
          <label>发布目标 <select aria-label="发布目标" className="field" value={target} onChange={e => setTarget(e.target.value)}>
            {savedTarget === 'unselected' && <option value="unselected">暂未选择</option>}
            <option value="">{version.accountId ? '无（仅人工交接）' : '无'}</option>
            {namedUnavailable && <option value={version.accountId} disabled>{accountName}（当前不可用）</option>}
            {platformTargets.map(account => <option key={account.accountId} value={account.accountId}>
              {account.displayName || account.accountId} · {account.accountId.slice(0, 8)}{account.subject && account.subject !== account.displayName ? ' · ' + account.subject : ''}
            </option>)}
          </select></label>
          <button className={btn} onClick={confirmTarget} disabled={needsCreator || !targetChanged || !targetValid}>确认发布目标</button>
          <small>{bindingChanged ? '账号已重新绑定。请确认当前发布目标。'
            : targetChanged ? '切换后按新账号核对，原排期和交接包需重新安排。'
              : namedUnavailable ? '此账号当前不可作为发布目标，请改选其他账号或「无」。'
                : manualOnly ? '可导出稿件，在官方后台发布后回本机标记。'
                  : currentTarget ? '账号已绑定，发送能力及登录状态以各渠道核对结果为准。'
                    : '可选「无」，也可指定本平台已授权账号。'}</small>
        </div>}
        {ready && article && !manualOnly && !canRelease && renderToolStage('release', true)}
        {!readOnly && !checksPassed && !mediaIssue && !checkResult?.generationReport && <p role="status">先完成本版交稿检查，仍可编辑和保存草稿。</p>}
        {readOnly ? <p>{version.receiptSource === 'calendar-manual' ? `${version.date} 已发 · 内容日历记录。` :
          version.receiptSource === 'manual-note' ? '已在本机标记为已发布。' : '已人工回填，平台状态未自动核验。'}
        {version.receiptSource === 'calendar-manual' && <a href={calendarManuscriptHref(source.id, version.id)}>查看日历登记</a>}
        {version.url && <a href={version.url} target="_blank" rel="noreferrer">查看作品</a>}</p> :
          !ready ? <>
            <p>{mediaIssue || '请核对正文、素材授权和平台要求。保存内容修改后需重新审核。'}</p>
            <button className={primary} disabled={!valid || !checksPassed || needsCover || targetChanged} onClick={confirmReview}>
              <IconCheck size={14} />{finalizeAndStore ? '确认定稿' : article ? '仅确认审核' : '我已核对，确认审核'}
            </button>
            {finalizeAndStore && <small>确认后存入「{accountName}」的公众号草稿箱。重新定稿会另存一份。</small>}
            {article && !finalizeAndStore && <small>选择并确认具备草稿权限的公众号后，可在定稿时一并存入草稿箱。</small>}
          </> : savedTarget === 'unselected' && !canRelease
            ? <p>请在上方选择并确认发布目标。仅人工交接可选「无」。</p> : canRelease && <>
            <p>{channel.label} · v{version.revision} 已通过审核。正式发布后，在内容日历登记。</p>
            {article && !manualOnly && renderToolStage('release')}
            <div className="ms-row"><a className={btn} href={calendarManuscriptHref(source.id, version.id)}>在日历登记发布 ↗</a></div>
            {!dirty && !stale && !hold && <PhoneHandoff source={source.id} variant={version} />}
            <details className="ms-package"><summary>排期与人工交接</summary>
            <small>发布时可按实际情况在官方页面勾选「含 AI 生成内容」。</small>
            {version.status !== 'handed_off' && <div className="ms-row">
              <input type="date" className="field" aria-label="排期日期" value={date} onChange={e => setDate(e.target.value)} />
              <input type="time" className="field" aria-label="排期时间" value={time} onChange={e => setTime(e.target.value)} />
              <button className={btn} disabled={!date || !time} onClick={() => action('schedule')}>{version.status === 'scheduled' ? '更新排期' : '加入日历'}</button>
            </div>}
            <div className="ms-row">

              {version.packagePath ? version.generationContract
                ? <button type="button" className={btn} onClick={downloadReviewedPackage}>下载交接包</button>
                : <a className={btn} download href={mediaUrl(version.packagePath)}>下载交接包</a> :
                <button className={btn} onClick={() => action('handoff')}>生成交接包并下载</button>}
              <a className={btn} target="_blank" rel="noreferrer" href={channel.url}>打开{channel.label}后台 ↗</a>
            </div>
            {article && <>
              <small>解压交接包后，保留 media 文件夹，打开 article.html 即可离线阅读。</small>
            </>}
            </details>
            {article && version.media[0] && !missingCover && <details className="ms-handoff-crops">
              <summary>另存封面横幅与分享方图</summary>
              <CoverCrops key={version.media[0]} path={version.media[0]} label="已审核版本的封面" downloadBanner />
            </details>}
          </>}
      </fieldset>}
    </aside>
    <ManuscriptLivePreview stateLabel={stateLabel} onBack={togglePreview}
      returnLabel={reviewTask && !bodyVisible ? '返回审校' : '返回编辑'} draft={draft} source={source} placements={layout} sourcePlacements={positions(source,source)}
      edit={article && canEdit && !session.locked ? { patch, checkpoint,
        upload: work=>void run('导入图片中…',async()=>{
          const update=await work()
          if(active.current){checkpoint();patch(update)}
        }) } : undefined}
      dirty={dirty} uploadError={article ? error : undefined}
      undo={snapshot && dirty && canEdit ? ()=>{updateDraft(snapshot);lastEdit.current = '';setSnapshot(undefined)} : undefined}
      save={canSave && valid && (dirty || needsRevision) ? save : undefined}
      author={accountName || eligible.find(a => a.accountId === draft.accountId)?.displayName} setCover={(draft.format === 'image' || article) && canEdit
        ? index => patch({ media: moveToCover(draft.media, index) }) : undefined} />
    </div>
  </>
}

/** Invalidate the whole prior editor, including its readers and in-flight saves, when ownership changes. */
export default function ManuscriptStudio(props: StudioProps) {
  const [change, setChange] = useState<{ epoch: number; source?: string; variant?: string; discardedSeed?: number }>({ epoch: 0 })
  useEffect(() => {
    const reset = () => {
      const match = location.hash.split('?')[0].match(/^#\/manuscripts\/([a-f0-9]{32})(?:\/([a-f0-9]{32}))?$/)
      setChange(previous => ({
        epoch: previous.epoch + 1,
        source: match?.[1] ?? props.initialSourceId,
        variant: match ? match[2] : props.initialVariantId,
        discardedSeed: props.seed?.nonce,
      }))
    }
    const stopSelection = onAccountSelectionChange(reset)
    const stopBinding = onAccountBindingChange(reset)
    return () => { stopSelection(); stopBinding() }
  }, [props.initialSourceId, props.initialVariantId, props.seed?.nonce])
  return <ScopedStudio key={change.epoch} {...props}
    initialSourceId={change.epoch ? change.source : props.initialSourceId}
    initialVariantId={change.epoch ? change.variant : props.initialVariantId}
    seed={props.seed?.nonce === change.discardedSeed ? undefined : props.seed} />
}

function RecoverLink({ accounts, retry, unassigned }: { accounts: Account[]; retry: () => void; unassigned?: boolean }) {
  const [choice, setChoice] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function switchAccount() {
    if ((!choice && !unassigned) || busy) return
    setBusy(true)
    try {
      const path = unassigned ? 'clear-selection' : encodeURIComponent(choice) + '/select'
      await request('/api/operating-accounts/' + path, { method: 'POST' })
    } catch (e) { setError(message(e)); setBusy(false) }
  }
  return <section className="ms-source" aria-label="恢复原稿链接">
    <h2>当前账号无法打开这条稿件链接</h2>
    {unassigned ? <p>此稿没有指定经营账号。清除当前账号选择后，工作室会重新读取原链接。</p> : <>
    <p>请选中稿件所属的经营账号，工作室会重新读取原链接。若仍无法打开，请核对版本和绑定状态。</p>
    <label>经营账号<select className="sm-field" value={choice} disabled={busy} onChange={e => setChoice(e.target.value)}>
      <option value="">请选择稿件所属账号</option>
      {accountChoices(accounts).map(({account:row, label}) => <option key={row.accountId} value={row.accountId}>
        {label}
      </option>)}
    </select></label>
    </>}
    <div className="ms-row">
      <button className={primary} disabled={busy || (!choice && !unassigned)} onClick={switchAccount}>
        {unassigned ? '清除账号选择并重试' : '切换账号并重试'}
      </button>
      <button className={btn} disabled={busy} onClick={retry}>按当前账号重试</button>
    </div>
    {error && <p role="alert">{error}</p>}
  </section>
}

function ScopedStudio({ persona, renderTools, children, seed, initialSourceId, initialVariantId, initialFocus, discussedRevision }: StudioProps) {
  const [items, setItems] = useState<Manuscript[]>([])
  const [selection, setSelection] = useState<string>()
  const [newSeed, setNewSeed] = useState<Seed>()
  const [platform, setPlatform] = useState<Channel>('wechat-oa')
  const [variantId, setVariantId] = useState<string | undefined>(initialVariantId)
  const [basisVersion, setBasisVersion] = useState<string>()
  const [query, setQuery] = useState('')
  const [sourceFilter, setSourceFilter] = useState('')
  const [day, setDay] = useState('')
  const [reading, setReading] = useState(false)
  const [collabId, setCollabId] = useState<string>()
  const [libraryOpen, setLibraryOpen] = useState(false)
  const [operationsOpen, setOperationsOpen] = useState(false)
  const [accounts, setAccounts] = useState<Account[]>([])
  const [scope, setScope] = useState('')
  const [publishTargets, setPublishTargets] = useState<PublishTarget[]>()
  const [skills, setSkills] = useState<string[]>([])
  const [retry, setRetry] = useState(0)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [warning, setWarning] = useState('')
  const [skillWarning, setSkillWarning] = useState('')
  const [notice, setNotice] = useState('')
  const generation = useRef(0)
  const firstRead = useRef(true)
  const [seedSeen, setSeedSeen] = useState<number>()
  const panel = useRef<HTMLDivElement>(null)
  const selectedAccount = accounts.find(account => scope === account.accountId + ':' + account.bindingGeneration)
  const manualPlatform = selectedAccount && isChannel(selectedAccount.platform)
    ? selectedAccount.platform : undefined
  const focusConsumed = useRef(false)
  const candidate = selection === 'new' ? undefined : items.find(i => i.id === selection)
  const linked = candidate?.variants.find(row => row.id === variantId)
  const requestedFocus = candidate?.id === initialSourceId && linked && linked.id === initialVariantId
    ? initialFocus : undefined
  const wrongOwner = !!requestedFocus && !!linked && !matchesTaskOwner(linked, selectedAccount)
  const source = wrongOwner || (variantId && variantId !== 'new' && !linked) ? undefined : candidate
  const versions = source?.variants.filter(v => v.platform === platform) ?? []
  const version = preferredVersion(versions, variantId)
  const showOriginal = reading || source?.title !== version?.title || !!source?.latestId && source.latestId !== source.id
  const activeVersions = versions.filter(v => !isHistory(v))
  const history = versions.filter(isHistory)
  const results = filterLibrary(items, sourceFilter, day, query)
  const days = [...new Set(items.filter(item => !sourceFilter || sourceFilter === item.source).map(editionDay).filter(Boolean))].sort().reverse()

  const [targetSeen, setTargetSeen] = useState('')
  // Retain the active saved revision on reload without triggering a second navigation.
  useEffect(() => {
    if (!source || !selection || source.id !== selection) return
    if (initialSourceId && targetSeen !== initialSourceId + ':' + (initialVariantId || '')) return
    const url = location.pathname + location.search + '#/manuscripts/' + source.id + (version ? '/' + version.id : '')
    const suffix = requestedFocus && version?.id === initialVariantId ? '?focus=' + requestedFocus +
      (requestedFocus === 'collaboration' && discussedRevision ? '&revision=' + discussedRevision : '') : ''
    window.history.replaceState(window.history.state, '', url + suffix)
  }, [source, selection, version, initialSourceId, initialVariantId, requestedFocus, discussedRevision, targetSeen])

  function filter(origin: string, date: string) {
    setSourceFilter(origin)
    setDay(date)
    const found = filterLibrary(items, origin, date, query)
    if (found.length && !found.some(i => i.id === selection)) choose(found[0].id)
  }
  function toggleReading() {
    setReading(!reading)
    panel.current?.scrollIntoView({ block: 'start' })
  }

  useEffect(() => {
    const token = ++generation.current
    let current = true
    Promise.all([
      manuscripts.list(),
      request<{ accounts: Account[]; active: string | null }>('/api/operating-accounts'),
    ]).then(([{ items }, directory]) => {
      if (!current || token !== generation.current) return
      const active = directory.accounts.find(row => row.accountId === directory.active)
      if (directory.active && !active) throw Error('经营账号已变化，请刷新后重试')
      setError('')
      setScope(active ? active.accountId + ':' + active.bindingGeneration : 'unselected')
      setAccounts(directory.accounts)
      setItems(items)
      setSelection(old => old ?? initialSourceId ?? items[0]?.id ?? 'new')
      if (firstRead.current && items[0] && !initialSourceId) {
        setPlatform(sourceChannel(items[0]) ?? (active && isChannel(active.platform) ? active.platform : 'wechat-oa'))
      }
      if (firstRead.current && initialSourceId && initialVariantId) {
        const target = items.find(item => item.id === initialSourceId)?.variants.find(row => row.id === initialVariantId)
        if (target) setPlatform(target.platform)
      }
      firstRead.current = false
    }).catch((e) => { if (current && token === generation.current) setError(message(e)) }).finally(() => { if (current) setLoading(false) })
    fetchSkills().then((list) => {
      if (current) { setSkillWarning(''); setSkills(list.map(s => s.name).sort()) }
    }).catch(() => { if (current) setSkillWarning('技能列表加载失败，请刷新后再选择技能') })
    const reload = () => setRetry(n => n + 1)
    window.addEventListener('manuscripts-changed', reload)
    return () => { current = false; window.removeEventListener('manuscripts-changed', reload) }
  }, [retry, initialSourceId, initialVariantId])

  useEffect(() => {
    let controller: AbortController | undefined
    function refreshTargets() {
      controller?.abort()
      controller = new AbortController()
      const { signal } = controller
      manuscripts.publishTargets(signal).then((data) => {
        if (!signal.aborted) { setWarning(''); setPublishTargets(data.accounts) }
      }).catch(() => {
        if (!signal.aborted) {
          setPublishTargets(undefined)
          setWarning('暂时无法读取可用发布账号。你仍可选择「无」。')
        }
      })
    }
    refreshTargets()
    window.addEventListener('focus', refreshTargets)
    return () => {
      controller?.abort()
      window.removeEventListener('focus', refreshTargets)
    }
  }, [retry])

  const [reveal, setReveal] = useState<ScrollLogicalPosition>()
  useEffect(() => {
    if (reveal) panel.current?.scrollIntoView({ block: reveal })
  }, [reveal, targetSeen, seedSeen])

  if (scope && seed && seedSeen !== seed.nonce) {
    setSeedSeen(seed.nonce)
    const owner = seed.accountId || seed.generationContract?.accountId
    const pinned = seed.generationContract?.bindingGeneration
    if (owner && (owner !== selectedAccount?.accountId || (pinned != null && pinned !== selectedAccount.bindingGeneration))) {
      setNotice('待导入原稿属于其他账号或绑定，请在原账号重新打开。')
    } else {
      setReading(false)
      setSourceFilter('')
      setQuery('')
      setDay('')
      setLibraryOpen(false)
      setOperationsOpen(false)
      setNewSeed(seed)
      setSelection('new')
      setNotice('创作内容已填入，保存后可制作各平台版本')
      setReveal('nearest')
    }
  }

  const target = initialSourceId && initialSourceId + ':' + (initialVariantId || '')
  if (!target && targetSeen) setTargetSeen('')
  if (target && target !== targetSeen) {
    const found = items.find(i => i.id === initialSourceId)
    const selected = found?.variants.find(v => v.id === initialVariantId)
    if (found && (!initialVariantId || selected)) {
      setTargetSeen(target)
      setReading(false)
      setSourceFilter('')
      setDay('')
      setQuery('')
      setLibraryOpen(false)
      setOperationsOpen(false)
      setSelection(found.id)
      setBasisVersion(undefined)
      setVariantId(selected?.id)
      setPlatform(selected?.platform ?? sourceChannel(found) ?? manualPlatform ?? 'wechat-oa')
      setNotice('')
      setReveal('start')
    } else if (selection !== initialSourceId || variantId !== initialVariantId) {
      setSelection(initialSourceId)
      setVariantId(initialVariantId)
    }
  }

  function choose(id: string) {
    if (target) setTargetSeen(target)
    setLibraryOpen(false)
    setOperationsOpen(false)
    if (id === 'new') {
      setReading(false)
      setQuery('')
      setDay('')
      setSourceFilter('')
    }
    setSelection(id)
    setBasisVersion(undefined)
    const next = items.find(i => i.id === id)
    if (next) setPlatform(sourceChannel(next) ?? manualPlatform ?? 'wechat-oa')
    setNotice('')
    setNewSeed(undefined)
    setVariantId(undefined)
    panel.current?.scrollIntoView({ block: 'nearest' })
  }
  function done(item: Manuscript, id = '', text = '原稿已保存，可按需生成平台版本') {
    generation.current++
    setItems(list => list.some(i => i.id === item.id)
      ? list.map(i => i.id === item.id ? { ...i, ...item } : i) : [item, ...list])
    setSelection(item.id)
    if (!id) setPlatform(sourceChannel(item) ?? (item.source === 'manual' && manualPlatform ? manualPlatform : 'wechat-oa'))
    setNewSeed(undefined)
    setVariantId(id || undefined)
    setNotice(text)
  }
  const issue = error || skillWarning || warning
  const importScope = scope === 'unselected' ? 'local' : chatScope(selectedAccount?.accountId, selectedAccount?.bindingGeneration)
  return <WorkspaceScope.Provider value={importScope ?? ''}><div className="ms-studio">
    <div className="ms-content">
      <div className="ms-top ms-row ms-between">
        <h1 aria-label="稿件工作室">
          <span className="ms-workspace-label">稿件工作室</span>
          <button className="sm-btn ms-library-switch" aria-expanded={libraryOpen}
            onClick={() => setLibraryOpen(!libraryOpen)}>稿库 · {items.length}</button>
        </h1>
        <div className="ms-row">
          <button className="sm-btn sm-btn--ghost" aria-expanded={operationsOpen}
            onClick={() => setOperationsOpen(!operationsOpen)} aria-label="运营与设置"><span>运营<span className="ms-ops-extra">与设置</span></span></button>
          <button className={btn} onClick={() => choose('new')} aria-label="新建原稿"><IconPlus size={14} /><span>新建<span className="ms-ops-extra">原稿</span></span></button>
        </div>
      </div>
      <div hidden={!operationsOpen} className="ms-operations">
        {children}
      </div>
      {issue && <p role="alert">{issue} <button className={btn} onClick={() => setRetry(n => n + 1)}>重试</button></p>}
      <div className="ms-workspace">
        <aside className="ms-library" data-open={libraryOpen}>
          <div className="ms-row ms-between">
            <h3>原稿 · {items.length}</h3>
            <button className="sm-btn sm-btn--ghost" disabled={loading} onClick={() => setRetry(n => n + 1)}><IconRefresh size={14} />刷新</button>
          </div>
          <div className="ms-filters">
            <select className="field" aria-label="原稿来源" value={sourceFilter}
              onChange={e => filter(e.target.value, '')}>
              <option value="">全部来源</option>
              {[...new Set(items.map(item => item.source).filter(Boolean))].sort().map(origin =>
                <option key={origin} value={origin}>{origin === 'manual' ? '手动创建' : origin}</option>)}
            </select>
            <select className="field" aria-label="创建日期" value={day} onChange={e => filter(sourceFilter, e.target.value)}>
              <option value="">全部日期</option>
              {days.map(d => <option key={d} value={d}>{d}</option>)}
            </select>
          </div>
          <input className="field" aria-label="搜索原稿" type="search" value={query} placeholder="搜索标题、正文或来源" onChange={e => setQuery(e.target.value)} />
          <div className="ms-list">
            {loading ? <p role="status">读取稿件中…</p> : !results.length && <p>{items.length ? '没有匹配的原稿' : '还没有原稿。可以直接新建，或由 Agent 导入。'}</p>}
            {!loading && !!items.length && !results.length && <div>
              <button className={btn} onClick={() => { setQuery(''); filter('', '') }}>清除筛选</button>
            </div>}
            {results.map(item => <button key={item.id} aria-pressed={source?.id === item.id} onClick={() => choose(item.id)}>
              <LibraryTitle item={item} />
            </button>)}
          </div>
        </aside>
        <div className="ms-panel" ref={panel}>
          {notice && <div className="ms-notice" role="status">{notice}</div>}
          {source ? <>
            {showOriginal && <div className="ms-row ms-between ms-source-title">
              <h2><small className="ms-original-label">原稿</small>{source.title || '未命名原稿'}</h2>
              <button className={btn} aria-expanded={reading} onClick={toggleReading}>{reading ? '返回编辑' : '阅读原稿'}</button>
              {source.latestId && source.latestId !== source.id && (
                <button className={btn} onClick={() => choose(source.latestId!)}>查看新版原稿</button>
              )}
            </div>}
            {source.manualPublication && <p className="ms-notice">{source.manualPublication.date} 已发 · 内容日历记录</p>}
            {reading && <Reader key={source.id} source={source} close={toggleReading} />}
            <div hidden={reading}>
              <div className="ms-tabs">
                <select className="sm-field" aria-label="目标平台" value={platform} onChange={event => {
                  const key = event.target.value as Channel
                  if (platform === 'wechat-oa' && version?.format === 'article' && !version.requestOnly) setBasisVersion(version.id)
                  setPlatform(key)
                  setVariantId(key === 'wechat-oa' ? basisVersion : undefined)
                  setNotice('')
                }}>
                  {(Object.keys(channels) as Channel[]).map(key => {
                    const count = source.variants.filter(v => v.platform === key && !isHistory(v)).length
                    return <option key={key} value={key}>{channels[key].label}{count > 1 ? ' · ' + count : ''}</option>
                  })}
                </select>
                {versions.length > 0 && <div className="ms-version">
                  <span aria-hidden="true">{version ? (accounts.find(a => a.accountId === version.accountId)?.displayName
                    || (version.accountId ? '账号 ' + version.accountId.slice(0, 8) : '未指定账号')) : '另建平台版本'}
                    <IconChevron size={14} /></span>
                  <select aria-label="平台版本" className="sm-field" value={version?.id ?? 'new'} onChange={(e) => {
                  setVariantId(e.target.value); setNotice('')
                }}>
                  {activeVersions.map((v, i) => <option value={v.id} key={v.id}>
                    {formats[v.format]}{activeVersions.length > 1 ? ' ' + (i + 1) : ''} · {accounts.find(a => a.accountId === v.accountId)?.displayName || (v.accountId ? '账号 ' + v.accountId.slice(0, 8) : '未指定账号')}
                    {v.id !== version?.id && ' · ' + (v.requestOnly ? '待改写' : variantLabel(v))}
                  </option>)}
                  <option value="new">＋ 另建平台版本</option>
                  {history.length > 0 && <optgroup label="历史版本 · 只读">
                    {history.map(v => <option value={v.id} key={v.id}>{formats[v.format]} · {v.title}</option>)}
                  </optgroup>}
                  </select>
                </div>}
                {!showOriginal && <button className="sm-btn sm-btn--ghost" aria-expanded={false} onClick={toggleReading}>阅读原稿</button>}
              </div>
              <Editor scope={scope} key={[scope, source.id, platform, version?.id, version?.revision, version?.calendarStamp].join(':')} source={source}
                discussedRevision={requestedFocus === 'collaboration' && version?.id === initialVariantId ? discussedRevision : undefined}
                initialFocus={version?.id === initialVariantId ? requestedFocus : undefined} focusConsumed={focusConsumed}
                collabOpen={!!version && collabId === version.id} onCollab={value => setCollabId(value ? version?.id : undefined)}
                basisVersion={basisVersion} version={version} platform={platform} accounts={accounts}
                publishTargets={publishTargets} skills={skills} persona={persona} renderTools={renderTools} done={done} />
            </div>
          </> : !loading && selection && selection !== 'new' ? <RecoverLink accounts={accounts} unassigned={wrongOwner && !!selectedAccount && !linked?.accountId} retry={() => setRetry(n => n + 1)} />
            : !loading && !!scope && <NewSource accounts={accounts} creator={manualPlatform ? selectedAccount : undefined} scope={scope} key={scope + ':' + (newSeed?.nonce ?? 'blank')} seed={newSeed} done={done} />}
        </div>
      </div>
    </div>
  </div></WorkspaceScope.Provider>
}
