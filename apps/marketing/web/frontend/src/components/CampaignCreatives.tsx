import { YuanInput } from './YuanInput'
import { formatFen, parseYuan } from '../lib/money'
import { scalarText, formText } from '../lib/inputText'
import { useCallback, useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { ApiError, onAccountSelectionChange, request } from '../lib/api'
import { pendingCommandKey, readPendingCommand, storePendingCommand } from '../lib/pendingCommand'
import { creativeDestinationKey, resolveCreativeWork, type CreativeDestination } from '../lib/creativeWorkspace'
import { pageSize, workPage, type CampaignReturn } from './campaignReturn'
import type { Directory } from './workspaceNavigation'
import type { PlanningAccount } from './planningAccount'
import { workStates } from './MatrixOperations'
import RequirementsCheck from './RequirementsCheck'
import type { GenerationResult, GenerationReview } from '../lib/generationContract'
import './CampaignCreatives.css'
import ManualCreativeDelivery from './ManualCreativeDelivery'
import { CreativeCatalogPicker, CreativeCatalogUse, type CatalogUse } from './CreativeCatalog'
import CreativeLineage from './CreativeLineage'
import { ReviewStageControl, ReviewSummary, ReviewLocation, type ReviewState, type ReviewStage } from './CreativeReviewState'
import CreativeReviewBatch from './CreativeReviewBatch'
import FeedbackLearning from './FeedbackLearning'
import WorkEffectRecovery from './WorkEffectRecovery'
import { IconChevron, IconRefresh, IconSearch } from './icons'

type FileRef = { key: string; name: string; mime: string; sha256: string; url: string }
type Summary = {
  versionId: string
  runId?: string
  number: number
  title: string
  format: string
  head: boolean
  approved: boolean
  sharedPreview?: string | null
  publicCoverUrl?: string
  publicExcerpt?: string
  sharingBlocked?: boolean
}
type Work = {
  workId: string
  accountId: string
  accountName: string
  signalId?: string
  opportunityId?: string
  state: string
  feedback?: { publicationId: string; workId: string; versionId: string; text: string; source: string }
  runs: { runId: string; state: string; branch?: string; packageVersion?: number }[]
  versions: Summary[]
}
type Receipt = Record<string, unknown>
type Handoff = {
  accountId: string
  workId: string
  versionId: string
  reviewId: string
  handoffState: 'prepared' | 'handed_off'
  archiveServedAt?: string
  manualConfirmed: boolean
  simulation?: boolean
  workLink: string
  platformVerification?: unknown
  events: { action: string; declaredOn: string; recipient: string }[]
}
type Version = Summary & GenerationResult & CatalogUse & {
  notes?: Record<string, string>
  reviewId: string | null
  runId: string
  files: FileRef[]
  materials?: { footage?: Footage[]; sku?: string; variant?: string; [key: string]: unknown }
  paragraphs: string[]
  method?: unknown
  sourceRun?: unknown
  providerCosts?: unknown
  expression: unknown
  mediaRecipe: unknown
  acceptancePlan: unknown
  coverage: Receipt[]
  parent?: string
  changedFiles?: string[]
  unchangedComponentReviews?: string[]
  contributions?: Receipt[]
  reviews: Receipt[]
  reviewRevision?: number
}
type Asset = { id: string; name: string; mime: string; revoked: number; sku: string; variant: string; use: string }
type Segment = { version: number; kind?: string; text?: string; seconds?: number[]; coverage?: string }
const post = (data: unknown) => ({
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(data),
})
const msg = (e: unknown) => (e instanceof Error ? e.message : '读取失败')
const formats: Record<string, string> = { cards: '教程图卡', article: '访谈长文', photo_cards: '纯图文卡片' }
const labels: Record<string, string> = {
  accountId: '账号',
  assetId: '素材',
  assetVersion: '素材版本',
  sourceSha256: '原件摘要',
  reason: '依据',
  audience: '读者',
  rules: '账号规则',
  direction: '表达要求',
  criterion: '验收项',
  passed: '检查结果',
  evidence: '证据',
  kind: '类型',
  node: '执行节点',
  state: '状态',
  actor: '作者',
  minutes: '分钟',
  cents: '费用',
  changes: '实际改动',
  part: '部件',
  decision: '审稿处置',
  approvalScopeId: '批次确认范围',
  note: '审稿意见',
  width: '宽度',
  height: '高度',
  fragments: '采用片段',
  interview: '访谈原件',
  packageVersion: '账号包版本',
  methodVersion: '方法版本',
  definitionVersion: '定义版本',
  compileId: '编译记录',
  mime: '格式',
  size: '字节',
  sourceReviewId: '原返工凭据', name: '名称', reviewId: '审稿凭据', versionId: '作品版本', created: '记录时间', parent: '前版',
  branch: '分支', manifestId: '上下文清单', skill: '技能', version: '版本', id: '编号', source: '来源',
  originalName: '原始文件', transform: '变换', sku: '商品编码', variant: '变体', replacementCover: '替换封面',
  photograph: '原图', detailPhoto: '局部图片', footage: '视频镜头', crop: '取景区域', verifiedFacts: '所用事实',
  capability: '能力', pixelBudget: '像素预算', sha256: '文件摘要', format: '作品形式', nodeReferences: '节点引用',
  requestId: '请求编号', feeStatus: '结算状态', feeCents: '费用', attempts: '执行记录', artifact: '产物',
}
function show(value: unknown, field?: string): string {
  if (field === 'cents' || field === 'feeCents') return formatFen(typeof value === 'number' ? value : null)
  if (value === null) return '待核实'
  if (value === true) return '通过'
  if (value === false) return '未通过'
  if (Array.isArray(value)) return value.map(item=>show(item)).join('；')
  if (typeof value === 'object')
    return Object.entries(value as Receipt)
      .map(([k, v]) => (labels[k] || k) + '：' + (k === 'interview' && v === null ? '未使用' : show(v,k)))
      .join(' · ')
  return scalarText(value)
}
function Evidence({ name, value }: { name: string; value: unknown }) {
  const rows = Array.isArray(value) ? value : [value]
  if (!rows.length || value == null) return null
  return <details className="creative-evidence">
    <summary>{name}{Array.isArray(value) && <small>{rows.length} 项</small>}</summary>
    {rows.map((v, i) => v && typeof v === 'object' && !Array.isArray(v)
      ? <dl key={i}>{Object.entries(v as Receipt).map(([field, entry]) => (
        <div key={field}><dt>{labels[field] || field}</dt><dd>{field === 'decision' ? entry === 'approve' ? '批准' : '提出修改'
          : field === 'part' && entry === 'whole' ? '组合成品' : show(entry,field)}</dd></div>
      ))}</dl>
      : <p key={i}>{show(v)}</p>)}
  </details>
}
type Footage = {
  description: string
  seconds: number[]
  actual: { speed?: number; requestedPercent?: number[] }
}

function MoviePicker({ clips, initial = 0 }: { clips: Footage[]; initial?: number }) {
  const [index, setIndex] = useState(initial)
  const clip = clips[index]
  const bounds = clip.actual.requestedPercent ?? [0, 0, 100, 100]
  return <>
    <label>修改镜头
      <select className="sm-field" name="index" value={index} onChange={e => setIndex(Number(e.target.value))}>
        {clips.map((item, i) => <option key={i} value={i}>镜头 {i + 1} · {item.seconds.join('–')} 秒</option>)}
      </select>
    </label>
    <label>播放速度（倍）
      <input className="sm-field" key={index} name="speed" type="number" min="0.5" max="2" step="0.01"
        defaultValue={clip.actual.speed ?? 1} required />
    </label>
    <p>{clip.description}。按原片宽高的百分比取景，左上角为零。只更新这一镜和成品预览，保存后需重新审阅。</p>
    {['left', 'top', 'right', 'bottom'].map((name, i) => <label key={index + name}>
      {['左边界', '上边界', '右边界', '下边界'][i]}（%）
      <input className="sm-field" name={name} type="number" min="0" max="100" step="0.01"
        defaultValue={bounds[i]} required />
    </label>)}
  </>
}

function ParagraphPicker({ paragraphs, edit = false, initial = 0 }: { paragraphs: string[]; edit?: boolean; initial?: number }) {
  const [index, setIndex] = useState(initial)
  const [changes, setChanges] = useState<Record<number, string>>({})
  return (
    <>
      <label>
        选择段落
        <select className="sm-field" name="index" required value={index} onChange={event => setIndex(Number(event.target.value))}>
          {paragraphs.map((text, i) => (
            <option key={i} value={i}>
              第 {i + 1} 段 · {text.slice(0, 40)}
            </option>
          ))}
        </select>
      </label>
      {edit && (
        <label>
          修订后的段落
          <textarea className="sm-field"
            name="text"
            value={changes[index] ?? paragraphs[index] ?? ''}
            onChange={event => setChanges({ ...changes, [index]: event.target.value })}
            required
          />
        </label>
      )}
    </>
  )
}

function fileType(file: FileRef) {
  if(file.mime.startsWith('image/'))return '图片'
  if(file.mime.startsWith('video/'))return '视频'
  if(file.mime.startsWith('audio/'))return '音频'
  return file.mime.startsWith('text/html')?'预览页':file.key==='body'?'正文':'附件'
}

function Storyboard({ detail }: { detail: Version }) {
  const cards=detail.files.filter(file=>/^card-\d+$/.test(file.key)&&file.mime.startsWith('image/'))
    .sort((a,b)=>a.key.localeCompare(b.key,undefined,{ numeric:true }))
  const clips=detail.materials?.footage??[]
  return <ol className="creative-story">
    {detail.paragraphs.map((text,i)=><li key={i}>
      {cards[i]&&<a href={cards[i].url} target="_blank" rel="noreferrer">
        <img src={cards[i].url} loading="lazy" alt={'图卡 '+(i+1)}/>
      </a>}
      <div><small>第 {i+1} 段</small><p>{text}</p></div>
    </li>)}
    {cards.slice(detail.paragraphs.length).map(card=><li key={card.key}>
      <a href={card.url} target="_blank" rel="noreferrer"><img loading="lazy" src={card.url} alt={card.name}/></a>
      <span>{card.name}</span>
    </li>)}
    {clips.map((clip,i)=><li key={'clip'+i}>
      <small>镜头 {i+1} · {clip.seconds.join('–')} 秒</small><p>{clip.description}</p>
    </li>)}
  </ol>
}

function CreativeFiles({ versionId, files, trace }: { versionId: string; files: FileRef[]; trace: (key: string) => void }) {
  const [checking, setChecking] = useState(false)
  const [verified, setVerified] = useState(false)
  const [error, setError] = useState('')
  const pending = useRef<AbortController | null>(null)
  useEffect(() => () => pending.current?.abort(), [])
  async function check() {
    const controller = new AbortController()
    pending.current?.abort()
    pending.current = controller
    const { signal } = controller
    setChecking(true)
    setVerified(false)
    try {
      const result = await request<{ versionId: string; fileCount: number }>(
        '/api/creatives/versions/' + encodeURIComponent(versionId) + '/file-integrity',
        { signal },
      )
      if (signal.aborted) return
      if (result.versionId !== versionId || result.fileCount !== files.length) {
        throw new Error('成品校验结果与当前版本不一致，请刷新后重试。')
      }
      setError('')
      setVerified(true)
    } catch (cause) {
      if (!signal.aborted) setError(msg(cause))
    } finally {
      if (!signal.aborted) setChecking(false)
    }
  }
  return (
    <details aria-label="成品文件">
      <summary>成品文件<small>{files.length} 件</small></summary>
      <button type="button" className="sm-btn" disabled={checking} onClick={() => void check()}>
        {checking ? '正在检查成品文件…' : '检查成品文件'}
      </button>
      {error && <p role="alert">{error}</p>}
      {verified && <p role="status">文件与保存的原件一致。</p>}
      {!error &&
        files.map(file => (
          <div key={file.key}>
            <a href={file.url} target="_blank" rel="noreferrer">
              {file.name}
            </a>
            <small>
              {fileType(file)}
            </small>
            {/^(?:photo|detail|cover|(?:video|audio|card)-[0-9]+)$/.test(file.key) &&
              <button type="button" className="sm-btn" onClick={() => trace(file.key)}
                aria-label={'查看来源 ' + file.name}>查看来源</button>}
          </div>
        ))}
    </details>
  )
}

function requestedChange(detail: Version) {
  // A later component approval does not clear a request for changes to the whole version.
  const latest = detail.reviews.findLast(review => review.part === 'whole' || review.decision === 'changes')
  return latest?.decision === 'changes' ? latest : undefined
}

function nextStep(detail: Version, handoff: Handoff | null | undefined | 'error') {
  if (!detail.head) return { label: '历史版本', action: '查看交接记录', section: 'manual-creative-delivery' }
  if (detail.catalogCheck?.ready === false) return { label: '商品引用待更新', action: '修订目录引用', section: 'creative-revise', issue: true }
  if (detail.generationReport?.reviewState === 'rework' || requestedChange(detail)) {
    return { label: '需返工', action: '修订成稿', section: 'creative-revise', issue: true }
  }
  if (detail.generationReport?.status === 'blocked') {
    return { label: '需修正', action: '查看未通过项', section: 'requirements-check', issue: true }
  }
  if (detail.generationReport?.status === 'review') {
    return { label: '待审校', action: '逐项审校', section: 'requirements-check' }
  }
  if (!detail.approved) return { label: '待审阅', action: '开始审阅', section: 'creative-review' }
  const section = 'manual-creative-delivery'
  if (handoff === 'error') return { label: '交接待核实', action: '核对交付记录', section, issue: true }
  if (handoff === undefined) return { label: '已批准', action: '查看交接', section }
  if (!handoff) return { label: '已批准', action: '准备交接', section }
  if (handoff.handoffState === 'prepared') {
    return { label: '交接包已生成', action: handoff.archiveServedAt ? '登记接收人' : '领取交接包', section }
  }
  if (handoff.simulation) {
    return { label: handoff.workLink?'已登记':'待补链接', action: handoff.workLink ? '查看交付' : '补记链接', section }
  }
  if (handoff.manualConfirmed) {
    return { label: '已交接', action: handoff.workLink ? '交接与反馈' : '补记作品链接', section }
  }
  return { label: '已交接', action: '登记发表情况', section }
}

const areas = [
  ['read', '正文'], ['review', '审稿'], ['revise', '修订'], ['delivery', '交付'],
  ['compose', '制作'], ['sources', '素材'],
] as const
type Area = typeof areas[number][0]
function stepArea(section: string): Area {
  switch (section) {
    case 'creative-revise': return 'revise'
    case 'creative-generate': return 'compose'
    case 'manual-creative-delivery': return 'delivery'
    default: return 'review'
  }
}

function WorkCard({
  work,
  campaign,
  targetRun,
  targetVersion,
  active,
  select,
  reload,
  comparison,
  visible = true,
  workActions,
}: {
  workActions?: HTMLElement | null
  work: Work
  campaign: string
  targetRun?: string
  targetVersion?: string
  comparison: boolean
  visible?: boolean
  active: string | null
  select: (id: string) => Promise<void>
  reload: () => Promise<void>
}) {
  const [versionId, setVersionId] = useState(targetVersion ?? '')
  const selected =
    work.versions.find(v => v.versionId === versionId) ?? work.versions.find(v => v.head) ?? work.versions[0]
  const [loadedVersion, setDetail] = useState<Version | null>(null)
  const [assets, setAssets] = useState<Asset[]>([])
  const [audio, setAudio] = useState('')
  const [format, setFormat] = useState('photo_cards')
  const photoOnly = format === 'photo_cards'
  const [segments, setSegments] = useState<Segment[]>([])
  const [include, setInclude] = useState<number[]>([])
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState('')
  const [refresh, setRefresh] = useState(0)
  const invalidate = useCallback(() => { setDetail(null); setRefresh(n => n + 1) }, [])
  const [part, setPart] = useState('cover')
  const [stage, setStage] = useState<ReviewStage>('delivery')
  const [state, setState] = useState<ReviewState>()
  const [stateError, setStateError] = useState('')
  const [baseline, setBaseline] = useState<{ version: string; revision: number }>()
  const [reviewChoice, setReviewChoice] = useState({ version: '', part: 'whole', region: '' })
  const region = reviewChoice.version === selected?.versionId ? reviewChoice.region : ''
  const reviewPart = reviewChoice.version === selected?.versionId ? reviewChoice.part : 'whole'
  const [rework, setRework] = useState<{ version: string; id: string; index?: number }>()
  const [cover, setCover] = useState('')
  const [selectedRun, setSelectedRun] = useState(targetRun ?? '')
  const deliveryRoute = !comparison && visible && !!selected && window.location.hash ===
    '#/ideas/campaign/' + campaign + '/' + work.workId + '/' + selected.versionId + '?focus=delivery'
  const [area, setArea] = useState<Area>(() =>
    deliveryRoute ? 'delivery' : !selected || targetRun && !targetVersion ? 'compose' : 'read')
  const [lastDeliveryRoute, setLastDeliveryRoute] = useState(deliveryRoute)
  // An open work can be revisited from a different task without remounting its forms.
  if (lastDeliveryRoute !== deliveryRoute) {
    setLastDeliveryRoute(deliveryRoute)
    setArea(deliveryRoute ? 'delivery' : 'read')
  }
  const [handoffRevision, setHandoffRevision] = useState(0)
  const deliveryChanged = useCallback(() => setHandoffRevision(n => n + 1), [])
  const article = useRef<HTMLElement>(null)
  const tabs = useRef<HTMLElement>(null)
  const [handoff, setHandoff] = useState<Handoff | null | 'error'>()

  const retry = useRef({ signature: '', id: '' })
  const owned = active === work.accountId
  const editing = owned && !comparison
  const base = '/api/creatives/works/' + work.workId
  const detail = editing && loadedVersion?.versionId === selected?.versionId &&
    loadedVersion?.approved === selected?.approved ? loadedVersion : null
  const current = detail
  useEffect(() => {
    if (!current?.catalogClaims || !current.catalogCheck?.ready) return
    const until = Math.min(...current.catalogClaims.observations.map(o => Date.parse(o.validUntil)))
    const delay = until - Date.parse(current.catalogCheck.checkedAt)
    if (!(delay > 0)) return
    const timer = setTimeout(() => setRefresh(n => n + 1), Math.min(2147483647, delay + 50))
    return () => clearTimeout(timer)
  }, [current])
  const reviewId = current?.reviewId
  const currentVersion = current?.versionId
  const [handoffWork, setHandoffWork] = useState(work)
  const handoffScope = editing && visible ? JSON.stringify([currentVersion, reviewId, handoffRevision]) : ''
  const [lastHandoffScope, setLastHandoffScope] = useState(handoffScope)
  if (lastHandoffScope !== handoffScope || handoffWork !== work) {
    setHandoffWork(work)
    setLastHandoffScope(handoffScope)
    setHandoff(undefined)
  }
  useEffect(() => {
    if (!editing || !visible || !currentVersion || !reviewId) return
    let pending: AbortController | undefined
    function read() {
      pending?.abort()
      pending = new AbortController()
      const { signal } = pending
      request<Handoff[]>(base + '/manual-deliveries', { signal }).then((rows) => {
        if (signal.aborted) return
        const matching = rows.filter(d => d.accountId === work.accountId && d.workId === work.workId &&
          d.versionId === currentVersion && d.reviewId === reviewId)
        setHandoff(matching.find(d => d.handoffState === 'handed_off') ?? matching[0] ?? null)
      }).catch(() => { if (!signal.aborted) setHandoff('error') })
    }
    read()
    return () => pending?.abort()
  }, [editing, visible, currentVersion, reviewId, work, base, handoffRevision])
  const [sourceFile, setSourceFile] = useState('')
  function showArea(next: Area, section?: string) {
    setSourceFile('')
    if (next === 'revise' && current?.catalogCheck?.ready === false) setPart('catalog')
    if (section === 'requirements-check') setStage('delivery')
    setArea(next)
    if (!section) return
    requestAnimationFrame(() => {
      const node = article.current?.querySelector<HTMLElement>('.' + section)
      if (node instanceof HTMLDetailsElement) node.open = true
      const focus = node?.querySelector<HTMLElement>('summary, h5') ?? node
      focus?.focus({ preventScroll: true })
      focus?.scrollIntoView({ block: 'nearest' })
    })
  }
  useEffect(() => {
    let live = true
    if (editing)
      request<{ assets: Asset[] }>('/api/sku-library')
        .then((r) => {
          if (live) setAssets(r.assets.filter(a => !a.revoked))
        })
        .catch((e) => {
          if (live) setStatus(msg(e))
        })
    return () => {
      live = false
    }
  }, [editing, work.accountId])
  useEffect(() => {
    if (!visible) return
    let live = true
    if (editing && selected)
      request<Version>('/api/creatives/versions/' + selected.versionId)
        .then((v) => {
          if (live) setDetail(v)
        })
        .catch((e) => {
          if (live) {
            setDetail(null)
            setStatus(msg(e))
          }
        })
    return () => {
      live = false
    }
  }, [editing, visible, selected, refresh])
  useEffect(() => {
    let live = true
    if (owned && audio)
      request<{ evidence: Segment[] }>('/api/sku-library/assets/' + audio)
        .then((r) => {
          if (live) setSegments(r.evidence.filter(s => s.kind === '转录' && s.seconds?.length === 2))
        })
        .catch((e) => {
          if (live) setStatus(msg(e))
        })
    return () => {
      live = false
    }
  }, [owned, audio])

  async function act(fn: () => Promise<void>) {
    setBusy(true)
    setStatus('')
    try {
      await fn()
    } catch (e) {
      setStatus(msg(e))
    } finally {
      setBusy(false)
    }
  }
  async function checkRequirements(review?: GenerationReview) {
    if (!detail || busy) return
    setBusy(true)
    try {
      const checked = await request<Version>('/api/creatives/versions/' + detail.versionId + '/requirements',
        post({ review: review ?? null }))
      if (checked.versionId !== detail.versionId || checked.runId !== detail.runId)
        throw new Error('检查对象已变化，请刷新本版记录')
      setDetail(checked)
      if (review) setStatus(checked.generationReport?.status === 'passed'
        ? '本版审校依据已保存，请在审阅中确认决定'
        : '已记录返工意见，请修订成新版后重新审校')
    } finally { setBusy(false) }
  }
  async function write(path: string, body: Record<string, unknown> | FormData) {
    const signature =
      path +
      JSON.stringify(
        body instanceof FormData
          ? Array.from(body.entries(), ([k, v]) => [k, v instanceof File ? [v.name, v.size, v.lastModified] : v])
          : body,
      )
    const key =
      path === '/reviews'
        ? await pendingCommandKey('sm_pending_creative_review', [work.accountId, work.workId, signature])
        : ''
    if (retry.current.signature !== signature) retry.current = { signature, id: crypto.randomUUID() }
    if (key) {
      retry.current.id = readPendingCommand(key) ?? retry.current.id
      storePendingCommand(key, retry.current.id)
    }
    const forget = () => {
      retry.current = { signature: '', id: '' }
      if (key) storePendingCommand(key, null)
    }
    let init: RequestInit
    if (body instanceof FormData) {
      body.set('commandId', retry.current.id)
      init = { method: 'POST', body }
    } else init = post({ ...body, commandId: retry.current.id })
    let result: { versionId?: string }
    try {
      result = await request<{ versionId?: string }>(base + path, init)
    } catch (e) {
      if (e instanceof ApiError && e.status < 500) {
        forget()
        if (e.status === 409 && (key || current?.catalogClaims)) setRefresh(n => n + 1)
      }
      else if (key) throw new Error('审阅结果暂无法确认，请按原内容重试，或刷新查看本版审稿记录。', { cause: e })
      throw e
    }
    try {
      await reload()
    } catch (error) {
      if (!key) {
        forget()
        throw error
      }
      setRefresh(n => n + 1)
      setStatus('审阅已保存，暂时无法刷新活动，请稍后重试或查看本版审稿记录。')
      return
    }
    forget()
    if (path === '/reviews') setBaseline(undefined)
    if (result.versionId) setVersionId(result.versionId)
    const revisedCatalog = path === '/revise' && body instanceof FormData && body.get('part') === 'catalog'
    if (path === '/revise' && body instanceof FormData && result.versionId) {
      const prefix = '#/ideas/campaign/' + campaign + '/' + work.workId + '/'
      if (window.location.hash === prefix + formText(body, 'expectedVersionId')) window.location.assign(prefix + result.versionId)
      setPart('cover')
    }
    if (path === '/versions' || path === '/revise') {
      setStage('delivery')
      setBaseline(undefined)
      setArea(path === '/revise' ? 'review' : 'read')
      article.current?.scrollIntoView({ block: 'start' })
    }
    setRefresh(n => n + 1)
    setStatus(revisedCatalog ? '新版已保存，原批准只保留在旧版。请先核对新版成品，再逐项审校和审阅。'
      : path === '/revise' ? '已保存新版，请重新核对改动和组合成品。'
        : path === '/reviews' && stage === 'preview' ? '已保存预览决定。交付需另行批准组合成品。' : '处置已记录')
  }
  const completed = work.runs.filter(r => r.state === 'completed')
  const chosen = selectedRun ? completed.find(r => r.runId === selectedRun) : completed[0]
  const original = work.runs.find(r => r.runId === selected?.runId)
  const trace = original ?? chosen ?? work.runs[0]
  const preview = current?.files.find(file => file.key === 'preview')
  const coverFile = current?.files.find(file => file.key === 'cover')
  const ready = typeof handoff === 'object' && handoff?.versionId === currentVersion &&
    handoff?.reviewId === reviewId ? handoff : null
  const change = editing && current?.head ? requestedChange(current) : undefined
  const linked = rework && rework.version === currentVersion ? current?.reviews.find(r => r.reviewId === rework.id) : undefined
  const clip = current?.files.find(file => file.key === reviewPart && /^(audio|video)-[0-9]+$/.test(file.key))
  const step = editing && current ? nextStep(current, typeof handoff === 'object' ? ready : handoff) : null
  const received = ready?.events.find(e => e.action === 'handoff')
  const workHref = work.signalId ? '#/ideas/signal/' + work.signalId + '/' + work.workId +
    (trace ? '/' + trace.runId : '') : undefined
  const newDraft = !!completed.length && (!selected ||
    (!!targetRun && !targetVersion && !work.versions.some(v => v.runId === targetRun)))
  const panel: Area = !selected && area !== 'sources' ? 'compose'
    : area === 'revise' && !selected?.head ? 'read' : area
  useEffect(() => {
    const nav = tabs.current
    if (!nav || !visible) return
    if (deliveryRoute && panel === 'delivery') {
      nav.querySelector<HTMLButtonElement>('[data-area=delivery]')?.focus({ preventScroll: true })
      nav.scrollIntoView({ block: 'nearest' })
    }
    const reveal = () => {
      const active = nav.querySelector<HTMLElement>('[aria-pressed=true]')
      if (!active) return
      const bounds = nav.getBoundingClientRect()
      const item = active.getBoundingClientRect()
      if (item.left < bounds.left) nav.scrollLeft -= bounds.left - item.left + 8
      if (item.right > bounds.right) nav.scrollLeft += item.right - bounds.right + 8
    }
    reveal()
    const resize = new ResizeObserver(reveal)
    resize.observe(nav)
    return () => resize.disconnect()
  }, [panel, visible, editing, deliveryRoute])
  const reviewVersion = selected?.versionId
  const reviewRevision = current?.reviewRevision ?? current?.reviews.length
  const reviewScope = panel === 'review' && editing && visible
    ? JSON.stringify([reviewVersion, refresh, reviewRevision]) : ''
  const [lastReviewScope, setLastReviewScope] = useState(reviewScope)
  if (lastReviewScope !== reviewScope) {
    setLastReviewScope(reviewScope)
    setStateError('')
    setState(undefined)
  }
  useEffect(() => {
    if (panel !== 'review' || !editing || !visible || !reviewVersion) return
    const controller = new AbortController()
    const { signal } = controller
    request<ReviewState>('/api/creatives/versions/' + reviewVersion + '/review-state', { signal }).then((data) => {
      if (signal.aborted) return
      if (data.versionId !== reviewVersion || data.accountId !== work.accountId || data.workId !== work.workId) {
        throw Error('审阅记录和当前账号、作品不一致，请重新读取')
      }
      setState(data)
    }).catch((e) => { if (!signal.aborted) setStateError(msg(e)) })
    return () => controller.abort()
  }, [editing, visible, panel, reviewVersion, work.accountId, work.workId, refresh, reviewRevision])
  const record = state?.versionId === reviewVersion ? state : undefined
  const conflict = !!record && (current && record.reviewRevision !== reviewRevision ||
    baseline?.version === record.versionId && baseline.revision !== record.reviewRevision)
  const intermediate = stage !== 'delivery'
  const previewOnly = stage === 'preview'
  const image = editing ? coverFile?.url : selected?.publicCoverUrl
  const previewLink = preview ? <a className="sm-btn sm-btn--ghost creative-preview-link"
    href={preview.url} target="_blank" rel="noreferrer">预览成品</a> : selected?.sharedPreview
    ? <a className="sm-btn sm-btn--ghost creative-preview-link" href={selected.sharedPreview} target="_blank" rel="noreferrer">查看共享成品</a> : null
  const toolbar = editing && visible && workActions
  const excerpt = editing ? current?.paragraphs?.[0] : selected?.publicExcerpt
  return (
    <article className="creative-work" data-creative-work={work.workId} ref={article}>
      {toolbar && previewLink && createPortal(previewLink, toolbar)}
      <header className="creative-heading">
        <div className="creative-byline">
          <h4>{selected?.title || trace?.branch || workTitle(work)}</h4>
          {panel!=='delivery'&&<span className="creative-phase" data-tone={step?.issue ? 'issue' : 'active'}>
            {step?.label ?? workProgress(work)}
          </span>}
        </div>
        <div className="creative-edition">
          <span className="creative-edition-owner" title={work.accountName}>{work.accountName}</span>
          {selected && <span>{formats[selected.format] || selected.format}</span>}
          {selected && (work.versions.length > 1 && editing ? <select className="sm-field" aria-label="作品版本"
            disabled={busy} value={selected.versionId} onChange={(e) => {
              window.location.hash = '#/ideas/campaign/' + campaign + '/' + work.workId + '/' + e.target.value
            }}>
            {work.versions.map(v => <option key={v.versionId} value={v.versionId}>
              第 {v.number} 版 · {v.head ? '当前' : '历史'}
            </option>)}
          </select> : <span>第 {selected.number} 版</span>)}
        </div>
        {selected && <div className="sm-actions creative-primary">
          {!toolbar && previewLink}
          {step && !newDraft && ((panel==='read'||panel==='sources') || panel==='review'&&step.section==='requirements-check') &&
            <button type="button" className="sm-btn sm-btn--primary" disabled={busy}
              onClick={() => showArea(stepArea(step.section), step.section)}>{step.action}</button>}
        </div>}
      </header>
      {editing && <nav ref={tabs} className="signal-tabs creative-tabs" aria-label="作品操作"
        onKeyDown={(event) => {
          const keys = ['ArrowLeft', 'ArrowRight', 'Home', 'End']
          if (!keys.includes(event.key)) return
          const buttons = Array.from(event.currentTarget.querySelectorAll<HTMLButtonElement>('button:enabled'))
          const index = buttons.findIndex(button => button === event.target)
          if (index < 0) return
          event.preventDefault()
          const next = event.key === 'Home' ? 0 : event.key === 'End' ? buttons.length - 1 :
            (index + (event.key === 'ArrowLeft' ? -1 : 1) + buttons.length) % buttons.length
          buttons[next].focus()
          showArea(buttons[next].dataset.area as Area)
        }}>
        {areas.map(([id, name]) => {
          if (!selected && id !== 'compose' && id !== 'sources' || id === 'revise' && !selected?.head) return null
          return <button className="sm-btn" type="button" key={id} data-area={id} aria-pressed={panel === id}
            disabled={busy} onClick={() => showArea(id)}>{name}</button>
        })}
      </nav>}
      {selected && editing && !current && !status && <p role="status">正在读取本版成品…</p>}
      {!editing && (image || excerpt) && <section className="creative-proof">
        {image && <img loading="lazy" src={image} alt={(selected?.title || work.accountName) + '封面'} />}
        {excerpt && <p>{excerpt}</p>}
      </section>}
      {change && (panel === 'review' || panel === 'revise' || panel === 'read' || panel === 'compose') && <div className="creative-change">
        <span>{String(change.actor)} 提出修改 · <ReviewLocation note={change}/></span><p>{String(change.note)}</p>
        {panel !== 'compose' && !!change.timeRange && completed.length > 0 &&
          <button className="sm-btn" type="button" disabled={busy} onClick={() => {
            if (!current) return
            setFormat(current.format)
            setSelectedRun(current.runId)
            showArea('compose', 'creative-generate')
          }}>重新选择片段制作</button>}
        {panel !== 'revise' && (change.part === 'cover' || /^(paragraph:|video-)/.test(String(change.part))) &&
          <button className="sm-btn" type="button" disabled={busy} onClick={() => {
            if (!current) return
            const [kind, number] = String(change.part).split(/[:-]/)
            setPart(kind)
            setRework({ version: current.versionId, id: String(change.reviewId),
              index: number ? Number(number) - (kind === 'video' ? 1 : 0) : undefined })
            setArea('revise')
            requestAnimationFrame(() => article.current?.querySelector<HTMLElement>('.creative-revise')?.focus())
          }}>按此意见修订</button>}
      </div>}
      {ready && panel === 'read' && <div className="creative-handoff-summary">
        {received && <span>{received.declaredOn} · 交给 {received.recipient}</span>}
        {ready.handoffState === 'handed_off' && <span>
          {ready.simulation ? '本机演练 · 未发布' : <>
            {ready.manualConfirmed ? '人工已确认发表' : '尚无发表声明'} · {ready.platformVerification ? '平台已核实' : '平台未核实'}
          </>}
        </span>}
      </div>}
      {owned && panel === 'read' && selected?.sharingBlocked && <p className="creative-meta">成品暂限本账号查看，请核对素材和工作上下文的共享许可。</p>}
      {status && <p role="status">{status}</p>}
      {editing && panel === 'read' && work.feedback && <section className="creative-feedback">
        <span>{work.feedback.source === 'simulation' ? '演练问题' : '读者问题'}</span>
        <p>{work.feedback.text}</p>
        <div className="sm-actions">
          <a href={'#/ideas/campaign/' + campaign + '/' + work.feedback.workId + '/' + work.feedback.versionId}>查看原稿与交付</a>
          <a href={'#/improvements/publication/' + work.feedback.publicationId}>查看原反馈</a>
        </div>
      </section>}
      {!comparison && !owned && (
        <button
          type="button"
          className="sm-btn"
          disabled={busy}
          onClick={() => void act(async () => {
            const origin = window.location.hash
            await select(work.accountId)
            if (window.location.hash === origin) window.location.hash = '#/ideas/campaign/' + campaign + '/' + work.workId
          })}
        >
          进入此账号审稿
        </button>
      )}
      {editing && <div className="creative-sections" aria-busy={busy}>
        {panel === 'review' && <div className="review-state-header">
          {stateError ? <p role="alert">{stateError} <button type="button" className="sm-btn" onClick={() => setRefresh(n => n + 1)}>重新读取审稿记录</button></p>
            : record ? <ReviewSummary state={record} notes={current?.reviews}/> : <p role="status">正在核对版本与交接资格…</p>}
          {conflict && <p role="alert">本版已有新审阅记录，请核对上方决定。
            <button type="button" className="sm-btn" onClick={() => { setBaseline(undefined); setRefresh(n => n + 1) }}>按最新记录重新核对</button>
          </p>}
        </div>}
        {detail && detail.versionId === selected?.versionId && <>
          {panel !== 'sources' && panel !== 'compose' && detail.catalogCheck?.ready === false &&
            <CreativeCatalogUse head={detail.head} catalogClaims={detail.catalogClaims} catalogCheck={detail.catalogCheck}/>}
          <section hidden={panel !== 'read'} aria-label="成品正文" className="creative-reading">
            {image && <a className="creative-art" href={preview?.url ?? image} target="_blank" rel="noreferrer">
              <img src={image} alt={detail.title + '封面'}/>
            </a>}
            <div className="creative-copy">
              {detail.notes?.summary && <p className="creative-deck">{detail.notes.summary}</p>}
              {detail.paragraphs.map((paragraph, index) => <p key={index}>{paragraph}</p>)}
              {!detail.paragraphs.length && <p>原版没有保存分段正文，请查看成品文件。</p>}
            </div>
            {detail.catalogCheck?.ready && <CreativeCatalogUse head={detail.head} catalogClaims={detail.catalogClaims}
              catalogCheck={detail.catalogCheck}/>}
            <CreativeFiles key={detail.versionId} versionId={detail.versionId} files={detail.files}
              trace={(key) => { setArea('sources'); setSourceFile(key) }}/>
          </section>
          <section hidden={panel !== 'review'} aria-label="本版审稿">
            {detail.parent && !detail.changedFiles && <p>
              <a href={'#/ideas/campaign/' + campaign + '/' + work.workId + '/' + detail.parent}>查看上版及审稿意见</a>
            </p>}
            {detail.parent && detail.changedFiles && <details className="creative-evidence">
              <summary>本次修订 · {detail.changedFiles.length} 份文件变化</summary>
              <p>原批准只适用于原版。请核对改动并重新审阅组合成品。</p>
              <p>改动文件 · {detail.files.filter(f => detail.changedFiles?.includes(f.key)).map(f => f.name).join('、') || '无'}</p>
              <p>保留文件 · {detail.files.filter(f => !detail.changedFiles?.includes(f.key)).map(f => f.name).join('、') || '无'}</p>
              {(!!detail.unchangedComponentReviews?.length||!!detail.contributions?.at(-1)?.sourceReviewId)&&
              <details><summary>原审阅记录</summary>
                {!!detail.unchangedComponentReviews?.length && <p>未改动部件的原审稿凭据：{detail.unchangedComponentReviews.join('、')}</p>}
                {!!detail.contributions?.at(-1)?.sourceReviewId && <p>原返工凭据：{String(detail.contributions?.at(-1)?.sourceReviewId)}</p>}
              </details>}
              <a href={'#/ideas/campaign/' + campaign + '/' + work.workId + '/' + detail.parent}>查看修订前版本</a>
            </details>}
            {detail.head && <div className="review-scope">
              <ReviewStageControl individual stage={stage} choose={(value) => {
                setStage(value); setReviewChoice({ version: detail.versionId, part: 'whole', region: '' })
              }} previewAvailable={!!preview}/>
              {stage === 'design' ? <>
                <p>只审结构与镜头顺序。通过后仍需核对成品。</p>
                <Storyboard detail={detail}/>
              </> : stage === 'technical' ? <>
                <p>逐件打开原文件，确认规格和内容。通过后仍需批准完整组合。</p>
                <div className="creative-originals">
                  {detail.files.map(file => <a key={file.key} href={file.url} target="_blank" rel="noreferrer">
                    {file.mime.startsWith('image/')&&<img src={file.url} alt="" loading="lazy"/>}
                    <span>{file.name}<small>{fileType(file)}</small></span>
                  </a>)}
                </div>
              </> : <p>{previewOnly
                ? '只确认当前预览的画面和表达，不产生交接资格。'
                : '单独批准封面或片段后，仍须审阅整件作品。'}</p>}
            </div>}
            <div hidden={intermediate}>
              {detail.generationContract && <RequirementsCheck key={detail.versionId}
                generationContract={detail.generationContract} generationReport={detail.generationReport}
                generationReviewHistory={detail.generationReviewHistory}
                disabled={busy} stale={detail.catalogCheck?.ready === false} onCheck={detail.head && detail.catalogCheck?.ready !== false && detail.generationReport?.reviewState !== 'rework'
                  ? checkRequirements : undefined} />}
            </div>
            {detail.head && <section className="creative-review" tabIndex={-1}>
              <h5>审阅第 {detail.number} 版</h5>
              <fieldset className="creative-fields" disabled={busy || !record?.head || conflict || (previewOnly && !preview)}>
                <form key={detail.versionId + ':' + stage} onChange={() => {
                  if (record && baseline?.version !== detail.versionId) setBaseline({ version: detail.versionId,
                    revision: record.reviewRevision })
                }}
                onSubmit={(e) => {
                  e.preventDefault()
                  const f = new FormData(e.currentTarget)
                  if (!record || !record.head || conflict) return
                  const target = intermediate ? 'whole' : ['paragraph', 'frame'].includes(reviewPart)
                    ? reviewPart + ':' + formText(f, 'index')
                    : reviewPart
                  void act(() =>
                    write('/reviews', {
                      versionId: detail.versionId,
                      stage: target === 'whole' ? stage : 'component',
                      expectedReviewRevision: record.reviewRevision,
                      decision: formText(f, 'decision'),
                      part: target,
                      region: formText(f, 'region') || undefined,
                      timeRange: clip ? { start: Number(f.get('start')), end: Number(f.get('end')) } : undefined,
                      actor: formText(f, 'actor'),
                      note: formText(f, 'note'),
                    }),
                  )
                }}
                >
                  <label hidden={intermediate}>
                    审阅部件{' '}
                    <select className="sm-field"
                      aria-label="审阅部件"
                      value={reviewPart}
                      onChange={e => setReviewChoice({ version: detail.versionId, part: e.target.value, region: '' })}
                    >
                      <option value="whole">组合成品</option>
                      <option value="cover">封面</option>
                      <option value="paragraph">正文段落</option>
                      {detail.files.filter(file => /^(audio|video)-[0-9]+$/.test(file.key)).map(file =>
                        <option key={file.key} value={file.key}>片段 · {file.name}</option>)}
                      {detail.files.some(file => /^card-\d+$/.test(file.key)) && (
                        <option value="frame">图卡</option>
                      )}
                    </select>
                  </label>
                  {clip && <>
                    {clip.mime.startsWith('audio/') ? <audio controls src={clip.url} style={{ maxWidth: '100%' }}/>
                      : <video controls src={clip.url} style={{ maxWidth: '100%' }}/>}
                    <label>开始秒数<input className="sm-field" required type="number" key={clip.key + '-start'} name="start" min="0" step="0.001"/></label>
                    <label>结束秒数<input className="sm-field" required type="number" key={clip.key + '-end'} name="end" min="0.001" step="0.001"/></label>
                  </>}
                  {(reviewPart === 'cover' || reviewPart === 'frame') &&
                    <label>返工区域<select className="sm-field" name="region" value={region}
                      onChange={event => setReviewChoice({ ...reviewChoice, region: event.target.value })}>
                      <option value="">整张图片</option>
                      {['左上','上中','右上','左中','中心','右中','左下','下中','右下'].map(r => <option key={r}>{r}</option>)}
                    </select></label>}
                  {reviewPart === 'paragraph' && (
                    <ParagraphPicker key={detail.versionId} paragraphs={detail.paragraphs} />
                  )}
                  {reviewPart === 'frame' && (
                    <label>
                      选择图卡
                      <select className="sm-field" name="index" required>
                        {detail.files
                          .filter(file => /^card-\d+$/.test(file.key))
                          .map((file) => {
                            const number = Number(file.key.slice(5))
                            return (
                              <option key={file.key} value={number - 1}>
                                第 {number} 张 · {file.name}
                              </option>
                            )
                          })}
                      </select>
                    </label>
                  )}
                  <label>
                    审阅决定{' '}
                    <select key={reviewPart + region} className="sm-field" name="decision">
                      <option value="changes">提出修改</option>
                      <option value="approve" disabled={!!clip || !!region || !intermediate && ((reviewPart === 'whole' && detail.catalogCheck?.ready === false) ||
                          !!detail.generationContract && detail.generationReport?.status!=='passed')}>批准</option>
                    </select>
                  </label>
                  <label>
                    审稿人 <input className="sm-field" key={detail.versionId} name="actor" defaultValue={intermediate ? undefined : detail.generationReport?.review?.actor} required />
                  </label>
                  <label>
                    审稿意见 <textarea className="sm-field" key={detail.versionId} name="note" defaultValue={intermediate ? undefined : detail.generationReport?.review?.evidence} required />
                  </label>
                  <button className="sm-btn sm-btn--primary">{stage === 'design' ? '提交方案审阅' : stage === 'technical' ? '提交实物检查' : previewOnly ? '提交预览审阅' : '提交版本审阅'}</button>
                </form>
              </fieldset>
            </section>}
            <FeedbackLearning key={'feedback-' + detail.versionId} account={work.accountId} versionId={detail.versionId}/>
          </section>
          {detail.head && <section hidden={panel !== 'revise'} className="creative-revise" tabIndex={-1}>
            <h5>修改第 {detail.number} 版</h5>
            <fieldset className="creative-fields" disabled={busy} key={detail.versionId}>
              <form
                onSubmit={(e) => {
                  e.preventDefault()
                  const f = new FormData(e.currentTarget)
                  if (part === 'catalog' && !f.has('catalogObservationIds') && !f.has('removeCatalog')) {
                    setStatus('请选择要使用的目录观察，或明确移除原段落。')
                    return
                  }
                  const target = part === 'video' ? 'video-' + (Number(f.get('index')) + 1)
                    : part === 'paragraph' ? 'paragraph:' + formText(f, 'index') : part
                  if (linked && linked.part === target) {
                    f.set('sourceReviewId', String(linked.reviewId))
                  }
                  const cents = parseYuan(formText(f,'cents'),1e10)
                  if (cents === null) return
                  f.set('cents',String(cents))
                  f.set('expectedVersionId', detail.versionId)
                  f.set('sharePreview', String(f.has('sharePreview')))
                  void act(async () => {
                    if (part === 'cover') {
                      const source = assets.find(a => a.id === cover)
                      if (!source) throw new Error('请选择已登记的封面资产')
                      const reply = await fetch('/api/sku-library/assets/' + cover + '/original', {
                        cache: 'no-store',
                      })
                      if (!reply.ok) throw new Error('封面原件无法读取，请复核素材权限')
                      f.set('file', await reply.blob(), source.name)
                      f.set('coverAssetId', cover)
                    }
                    await write('/revise', f)
                  })
                }}
              >
                <label>
                  修订部件{' '}
                  <select className="sm-field" name="part" value={part} onChange={e => setPart(e.target.value)}>
                    <option value="cover">封面</option>
                    <option value="paragraph">正文段落</option>
                    <option value="catalog">目录引用</option>
                    {!!detail.materials?.footage?.length && <option value="video">视频取景与速度</option>}
                  </select>
                </label>
                {part === 'video' && detail.materials?.footage?.length ? <MoviePicker
                  key={linked ? String(linked.reviewId) : detail.versionId}
                  initial={String(linked?.part).startsWith('video-') ? rework?.index : undefined} clips={detail.materials.footage}/> :
                  part === 'catalog' ? <CreativeCatalogPicker key={detail.versionId} account={work.accountId}
                    work={work.workId} run={detail.runId} revise previous={detail.catalogClaims}/> : part === 'cover' ? (
                    <label>
                      替换封面素材{' '}
                      <select className="sm-field" value={cover} onChange={e => setCover(e.target.value)} required>
                        <option value="">选择已登记的 PNG 原件</option>
                        {assets
                          .filter(
                            a =>
                              a.mime === 'image/png' &&
                                a.use === 'production' &&
                                (!detail.materials?.sku || a.sku === detail.materials.sku) &&
                                (!detail.materials?.variant || a.variant === detail.materials.variant),
                          )
                          .map(a => (
                            <option key={a.id} value={a.id}>
                              {a.name} · {a.sku}/{a.variant}
                            </option>
                          ))}
                      </select>
                    </label>
                  ) : (
                    <ParagraphPicker key={linked ? String(linked.reviewId) : detail.versionId}
                      initial={String(linked?.part).startsWith('paragraph:') ? rework?.index : undefined} paragraphs={detail.paragraphs} edit />
                  )}
                <label>
                  修改人 <input className="sm-field" name="actor" required />
                </label>
                <label>
                  修改原因 <input className="sm-field" name="reason" required />
                </label>
                <label>
                  耗时（分钟） <input className="sm-field" name="minutes" type="number" min="1" max="100000" inputMode="numeric" required />
                </label>
                <label>
                  人工成本（元）
                  <YuanInput className="sm-field" name="cents" maxFen={1e10} required />
                </label>
                <label>
                  <input type="checkbox" name="sharePreview" />
                  允许在本活动展示修订成品
                </label>
                <button className="sm-btn sm-btn--primary">{part === 'catalog' ? '保存新版并重新送审' : '保存局部新版'}</button>
              </form>
            </fieldset>
          </section>}
          <section hidden={panel !== 'delivery'} aria-label="交付与反馈">
            <ManualCreativeDelivery
              key={work.accountId + detail.versionId}
              account={work.accountId}
              work={work.workId}
              version={detail.versionId}
              review={detail.reviewId}
              approved={detail.head&&detail.approved}
              historical={!detail.head}
              expanded={panel === 'delivery'}
              onChanged={deliveryChanged}
            />
          </section>
        </>}
        <section hidden={panel !== 'compose'} className="creative-generate" tabIndex={-1}>
          <h5>{selected?'重新制作作品':'制作作品'}</h5>
          {workHref && <div className="creative-origin">
            <span>{trace?.branch || workStates[work.state] || '经营工作'}</span>
            <a href={workHref}>{work.state === 'adopted' ? '查看采用记录' : '查看原任务'}</a>
          </div>}
          <fieldset className="creative-fields" disabled={busy}>
            {completed.length === 0 ? (
              <p>请先完成原任务，再制作作品。</p>
            ) : (
              <form className="creative-compose"
                onSubmit={(e) => {
                  e.preventDefault()
                  const f = new FormData(e.currentTarget)
                  void act(() =>
                    write('/versions', {
                      expectedVersionId: work.versions.find(v => v.head)?.versionId ?? null,
                      runId: formText(f, 'runId'),
                      ...(f.has('catalogObservationIds') ? {
                        catalogPackageVersion: Number(formText(f, 'catalogPackageVersion')),
                        catalogObservationIds: f.getAll('catalogObservationIds').filter(item => typeof item === 'string'),
                      } : {}),
                      detailAssetId: formText(f, 'detailAssetId') || null,
                      format: formText(f, 'format'),
                      title: formText(f, 'title'),
                      notes: Object.fromEntries(['summary','photoCaption','photoLicense','detailCaption','detailLicense']
                        .map(key => [key, formText(f, key)]).filter(([,value]) => value)),
                      interviewAssetId: photoOnly ? null : audio,
                      fragments: photoOnly ? [] : include,
                      sharePreview: f.has('sharePreview'),
                    }),
                  )
                }}
              >
                <label>
                  使用哪次任务的内容{' '}
                  <select name="runId" required className="sm-field" value={chosen?.runId ?? ''}
                    onChange={e => setSelectedRun(e.target.value)}>
                    {!chosen && <option value="" disabled>请重新核对已完成记录</option>}
                    {completed.map((r,i) => (
                      <option key={r.runId} value={r.runId}>{r.branch||'已完成任务'}{completed.length>1&&' · 第 '+(i+1)+' 项'}</option>
                    ))}
                  </select>
                </label>
                <label>
                  作品形式{' '}
                  <select name="format" value={format} className="sm-field" onChange={e=>setFormat(e.target.value)}>
                    <option value="photo_cards">纯图文卡片</option>
                    <option value="cards">教程图卡</option>
                    <option value="article">访谈长文</option>
                  </select>
                </label>
                <label className="creative-wide">
                  作品标题 <input className="sm-field" name="title" required maxLength={150} />
                </label>
                <label>
                  局部配图{' '}
                  <select name="detailAssetId" defaultValue="" className="sm-field">
                    <option value="">沿用已采用的取景</option>
                    {assets
                      .filter(a => a.mime.startsWith('image/') && a.use === 'production')
                      .map(a => (
                        <option key={a.id} value={a.id}>
                          {a.name} · {a.variant}
                        </option>
                      ))}
                  </select>
                </label>
                {photoOnly ? <p className="creative-meta">沿用原任务的正文、封面和图片。</p> : <>
                  <label>
                    访谈原件{' '}
                    <select className="sm-field" value={audio} onChange={(e) => { setAudio(e.target.value); setSegments([]); setInclude([]) }} required>
                      <option value="">选择内容库音轨</option>
                      {assets
                        .filter(a => a.mime.startsWith('audio/'))
                        .map(a => (
                          <option key={a.id} value={a.id}>
                            {a.name}
                          </option>
                        ))}
                    </select>
                  </label>
                  {segments.map(s => (
                    <label key={s.version}>
                      <input
                        type="checkbox"
                        checked={include.includes(s.version)}
                        onChange={e =>
                          setInclude(old =>
                            e.target.checked ? [...old, s.version] : old.filter(v => v !== s.version),
                          )
                        }
                      />
                      采用片段 v{s.version} · {s.seconds?.join('–')} 秒 · {s.text}
                    </label>
                  ))}
                  {!audio && <p className="creative-meta">请选本次执行使用的访谈和片段。只有图片时，可改选「纯图文卡片」。</p>}
                </>}
                {chosen && <CreativeCatalogPicker key={chosen.runId} account={work.accountId} work={work.workId} run={chosen.runId}/>}
                <details className="creative-wide">
                  <summary>分享摘要、图注和许可说明</summary>
                  <label>分享摘要<textarea className="sm-field" name="summary" maxLength={1000}/></label>
                  <label>主图图注<input className="sm-field" name="photoCaption" maxLength={500}/></label>
                  <label>主图许可说明<input className="sm-field" name="photoLicense" maxLength={1000}/></label>
                  <label>局部图注<input className="sm-field" name="detailCaption" maxLength={500}/></label>
                  <label>局部图许可说明<input className="sm-field" name="detailLicense" maxLength={1000}/></label>
                </details>
                <label className="creative-check">
                  <input type="checkbox" name="sharePreview" />
                  允许在本活动展示本版成品
                </label>
                <button className="sm-btn sm-btn--primary" disabled={!chosen || (!photoOnly && !include.length)}>
                  生成作品
                </button>
              </form>
            )}
          </fieldset>
        </section>
        <section hidden={panel !== 'sources'} className="creative-sources">
          {selected && <CreativeLineage output={sourceFile} invalidate={invalidate} key={selected.versionId} active={panel === 'sources'} account={work.accountId} work={work.workId} version={selected.versionId}/>}
          {detail && detail.versionId === selected?.versionId && <>
            <h5>来源与费用</h5>
            {trace?.packageVersion!=null&&<p>制作时使用账号规则第 {trace.packageVersion} 版</p>}
            <Evidence name="人工贡献与成本" value={detail.contributions} />
            <Evidence name="服务费用" value={detail.providerCosts} />
            <details className="creative-evidence"><summary>制作依据与核对记录</summary>
              <Evidence name="选材单与采用片段" value={detail.materials} />
              <Evidence name="表达简报" value={detail.expression} />
              <Evidence name="媒体配方" value={detail.mediaRecipe} />
              <Evidence name="验收清单" value={detail.acceptancePlan} />
              <Evidence name="实际方法与固定版本" value={[detail.method, detail.sourceRun]} />
              <Evidence name="自动处理步骤" value={detail.coverage} />
            </details>
          </>}
          <h5>操作记录</h5>
          <WorkEffectRecovery work={work.workId} />
          <details className="creative-meta">
            <summary>追溯编号</summary>
            <p>工作 {work.workId}</p>
            {work.opportunityId && <p>机会 {work.opportunityId}</p>}
            {trace && <p>执行记录 {trace.runId}</p>}
            {selected && <p>作品版本 {selected.versionId}</p>}
          </details>
        </section>
      </div>}
    </article>
  )
}

function workTitle(work: Work) {
  const current = work.versions.find(v => v.head) ?? work.versions[0]
  return current?.title || work.runs[0]?.branch || workStates[work.state] || '待制作'
}

function deliveryStatus(work: Work) {
  const current = work.versions.find(v => v.head) ?? work.versions[0]
  if (current) return current.approved ? '已批准' : '待审阅'
  if (work.state === 'waiting') return '待补拍或补料'
  return workProgress(work)
}

function workProgress(work: Work) {
  const current = work.versions.find(v => v.head) ?? work.versions[0]
  if (current) return '第 ' + current.number + ' 版' + (current.approved ? ' · 已批准' : ' · 待审阅')
  if (work.runs.some(r => r.state === 'completed')) return '待制作成品'
  return work.runs.length ? '制作中' : workStates[work.state] ?? '待制作'
}

type GalleryProps = CreativeDestination & {
  workActions?: HTMLElement | null
  navigation: CampaignReturn
  owner?: PlanningAccount
  campaignQuery: string
  restoreCampaignQuery: (value: string) => void
}

function Gallery(destination: GalleryProps) {
  const { campaign, targetWork, targetRun, navigation, owner } = destination
  const [overview, setOverview] = useState<{ activeAccountId: string | null; works: Work[] }>()
  const [view, setView] = useState<'list' | 'compare' | 'batch'>('list')
  const [query, setQuery] = useState('')
  const [delivery, setDelivery] = useState('')
  const [requested, setRequested] = useState(1)
  const [switching, setSwitching] = useState('')
  const [opened, setOpened] = useState<CreativeDestination[]>([])
  const previousWork = useRef<string | undefined>(undefined)
  const [error, setError] = useState('')
  const epoch = useRef(0)
  const content = useRef<HTMLDivElement>(null)
  const load = useCallback(() => {
    const seq = ++epoch.current
    return request<{ campaignId: string; works: Work[]; activeAccountId: string | null }>(
      '/api/creatives/campaigns/' + campaign,
    ).then((data) => {
      if (seq !== epoch.current) return
      if (data.campaignId !== campaign) throw new Error('活动记录不一致，请刷新后重试。')
      if (data.activeAccountId !== (owner?.accountId ?? null)) throw new Error('账号已变化，请重新打开活动。')
      setOverview(data)
      setError('')
    }).catch((cause) => {
      if (seq === epoch.current) {
        navigation.gallery = undefined
        setOverview(undefined)
        setOpened([])
        setQuery('')
        setDelivery('')
        setRequested(1)
        setView('list')
        throw cause
      }
    })
  }, [campaign, navigation, owner?.accountId])
  const refresh = useCallback(() => void load().catch(e => setError(msg(e))), [load])
  useEffect(() => {
    const ref = epoch
    refresh()
    const reset = () => {
      setOverview(undefined)
      setOpened([]); setView('list'); setQuery(''); setDelivery(''); setRequested(1)
      refresh()
    }
    const unsubscribe = onAccountSelectionChange(reset)
    const changed = (event: StorageEvent) => {
      if (event.key === 'sm_material_rights_change') { navigation.clear(); reset() }
    }
    window.addEventListener('storage', changed)
    window.addEventListener('focus', refresh)
    return () => {
      ref.current++
      unsubscribe()
      window.removeEventListener('storage', changed)
      window.removeEventListener('focus', refresh)
    }
  }, [refresh, navigation])
  const active = overview?.activeAccountId ?? null
  const works = overview?.works ?? []
  const ready = !!overview
  const resolved = resolveCreativeWork(works, active, destination)
  const route = creativeDestinationKey(destination)
  if (targetWork && ready && !opened.some(entry => creativeDestinationKey(entry) === route)) {
    setOpened([...opened, { campaign, targetWork, targetRun, targetVersion: destination.targetVersion }])
  }
  const search = query.trim().toLowerCase()
  const statuses = [...new Set(works.map(deliveryStatus))]
  const matched = works.filter(w => (!delivery || deliveryStatus(w) === delivery) &&
    [w.accountName, workTitle(w), workProgress(w), deliveryStatus(w)].some(v => v.toLowerCase().includes(search)))
  const { page, count, offset } = workPage(matched.map(row => row.workId), requested)
  const compared = matched.filter(w => w.versions.length)
  const prefix = '#/ideas/campaign/' + campaign + '/'
  useEffect(() => {
    // The operator may return while the destination account is still loading.
    const pending = navigation.gallery
    if (!overview || !pending || pending.account !== active) return
    const saved = navigation.take(campaign, targetWork ?? pending.work, active, owner?.bindingGeneration, overview.works)
    if (!saved || resolved.error) return
    setQuery(saved.query)
    setDelivery(saved.delivery || '')
    setRequested(saved.page)
    setView(saved.view)
    destination.restoreCampaignQuery(saved.campaignQuery)
  }, [overview, campaign, targetWork, active, owner?.bindingGeneration, navigation, resolved.error, destination])
  const canBatch = active && works.some(w => w.accountId === active)
  useEffect(() => {
    const previous = previousWork.current
    if (!targetWork && previous && !ready) return
    if (!targetWork && previous && view === 'list') {
      const origin = workPage(matched.map(row => row.workId), requested, previous)
      if (origin.page !== page) { setRequested(origin.page); return }
    }
    previousWork.current = targetWork
    if (!targetWork) {
      if (previous) {
        const original = content.current?.querySelector<HTMLElement>('[data-work-choice="' + previous + '"]')
        if (!original) content.current?.querySelector<HTMLInputElement>('input[type="search"]')?.focus()
        original?.focus({ preventScroll: true })
        original?.scrollIntoView({ block: 'nearest' })
      }
      return
    }
    if (previous !== targetWork) content.current?.focus({ preventScroll: true })
  }, [campaign, targetWork, targetRun, destination.targetVersion, route, ready, page, requested, view, matched])
  async function select(id: string) {
    await request('/api/operating-accounts/' + id + '/select', { method: 'POST' })
  }
  async function switchTo(work: Work) {
    if (switching) return
    const origin = window.location.hash
    setSwitching(work.workId)
    setError('')
    try {
      const start = epoch.current
      const directory = await request<Directory>('/api/operating-accounts')
      if (start !== epoch.current || window.location.hash !== origin) return
      const source = directory.accounts.find(row => row.accountId === active)
      const next = directory.accounts.find(row => row.accountId === work.accountId)
      if (directory.active !== active || source?.bindingGeneration !== owner?.bindingGeneration ||
        next?.bindingGeneration == null) throw new Error('账号或绑定已变化，请刷新后重新选择。')
      const pending: NonNullable<CampaignReturn['gallery']> = { campaign, work: work.workId, account: work.accountId, generation: next.bindingGeneration,
        query, delivery, page, view: view === 'compare' ? 'compare' : 'list', campaignQuery: destination.campaignQuery }
      navigation.gallery = pending
      await select(work.accountId)
      if (window.location.hash === origin && navigation.gallery === pending) window.location.assign(prefix + work.workId)
    } catch (e) { navigation.gallery = undefined; setError(msg(e)) }
    finally { setSwitching('') }
  }
  return <div className="creative-gallery" ref={content} tabIndex={-1}>
    {error && <p role="alert">{error} <button className="sm-btn" onClick={refresh}>重试</button></p>}
    {!ready && !error && <p role="status">正在读取活动作品…</p>}
    {targetWork && ready && resolved.error && <p role="alert">{resolved.error}</p>}
    <div hidden={!!targetWork}>
      {ready && !works.length && <p className="signal-empty">还没有作品。请在「关联线索」中选择素材或需求，匹配账号并分配任务。</p>}
      {ready && !!works.length && <>
        <div className="signal-tools creative-tools">
          {view === 'list' ? <label className="creative-query">
            <IconSearch size={16}/><input className="sm-field" type="search" aria-label="搜索活动作品"
              placeholder="作品、账号或进度" value={query} onChange={(e) => { setRequested(1); setQuery(e.target.value) }}/>
          </label> : <button className="sm-btn sm-btn--ghost" onClick={() => setView('list')}><IconChevron className="creative-back" size={15}/>作品列表</button>}
          {view === 'list' && <label>交付状态
            <select className="sm-field" value={delivery} onChange={(e)=>{setDelivery(e.target.value); setRequested(1)}}>
              <option value="">全部状态</option>
              {delivery && !statuses.includes(delivery) && <option value={delivery}>{delivery}（0）</option>}
              {statuses.map(label=><option key={label}>{label}</option>)}
            </select>
          </label>}
          {view === 'list' && <div className="sm-actions">
            {compared.length > 0 && <button className="sm-btn" onClick={() => setView('compare')}>成品对照</button>}
            {canBatch && <button className="sm-btn" onClick={() => setView('batch')}>批量审稿</button>}
            <button className="sm-btn sm-btn--ghost" aria-label="刷新活动作品" title="刷新活动作品" onClick={refresh}><IconRefresh size={16}/></button>
          </div>}
        </div>
        {view === 'list' && <div className="creative-list" role="group" aria-label="活动工作清单">
          {matched.slice(offset, offset + pageSize).map((w) => {
            const selected = w.versions.find(v => v.head) ?? w.versions[0]
            const title = <><span><strong>{workTitle(w)}</strong><small>{w.accountName}
              {selected && ' · ' + (formats[selected.format] || selected.format)}</small></span>
            <small>{workProgress(w)}</small></>
            return w.accountId === active
              ? <a href={prefix + w.workId} key={w.workId} data-work-choice={w.workId}>
                {title}<IconChevron size={16}/></a>
              : <button type="button" key={w.workId} data-work-choice={w.workId} disabled={!!switching} onClick={() => void switchTo(w)}>
                {title}<span>{switching === w.workId ? '切换中…' : '切换账号查看'}</span>
              </button>
          })}
          {!matched.length && <p className="signal-empty">没有匹配的作品 <button className="sm-btn" onClick={() => { setRequested(1); setDelivery(''); setQuery('') }}>清除搜索</button></p>}
        </div>}
        {view === 'list' && count > 1 && <nav className="sm-actions creative-pages" aria-label="活动作品翻页">
          <button className="sm-btn" disabled={page === 1} onClick={() => setRequested(page - 1)}>上一页</button>
          <span aria-live="polite">第 {page} / {count} 页</span>
          <button className="sm-btn" disabled={page === count} onClick={() => setRequested(page + 1)}>下一页</button>
        </nav>}
        {view === 'compare' && <div className="creative-grid">
          {compared.map(w => <div key={w.workId}>
            <WorkCard campaign={campaign} work={w} active={active} select={select} reload={load} comparison/>
            {w.accountId === active ? <a className="sm-btn" data-work-choice={w.workId} href={prefix + w.workId}>打开作品</a> :
              <button className="sm-btn" disabled={!!switching} onClick={() => void switchTo(w)}>切换账号查看</button>}
          </div>)}
        </div>}
        {canBatch && <CreativeReviewBatch key={active} account={active} campaign={campaign}
          works={works} refresh={refresh} open={view === 'batch' && !targetWork}/>}
      </>}
    </div>
    {opened.map((entry) => {
      const key = creativeDestinationKey(entry)
      const { work, versionId } = resolveCreativeWork(works, active, entry)
      if (!work) return null
      return <div hidden={key !== route} key={key}>
        <WorkCard key={JSON.stringify([active, work.accountId])} campaign={campaign} work={work} visible={key === route}
          workActions={destination.workActions} targetRun={entry.targetRun} targetVersion={versionId}
          active={active} select={select} reload={load} comparison={false}/>
      </div>
    })}
  </div>
}

export default function CampaignCreatives(destination: GalleryProps) {
  return <section className="campaign-creatives" aria-label="逐号作品与审稿">
    <Gallery key={destination.campaign} {...destination}/>
  </section>
}
