import { YuanInput } from './YuanInput'
import { formatFen, parseYuan, yuanText } from '../lib/money'
import { useEffect, useMemo, useRef, useState } from 'react'
import { ApiError, creativeVersionFileUrl, request } from '../lib/api'
import { renderChannelPreview } from '../lib/sanitize'
import { calendarScheduleHref, parseCalendarScheduleHash } from '../lib/calendarNavigation'
import './WeChatDraftPreparation.css'

interface DraftScope {
  workId: string
  versionId: string
  reviewId: string
  generation: number
}

interface Preparation extends DraftScope {
  preparationId: string
  draftContentSha256: string
  coverMediaId: string
  state: 'review_pending' | 'prepared' | 'invalid'
  reason: string
  channel?: boolean
  omissions?: string[]
}

interface ChannelAssets {
  images: { key: string; name: string; sha256: string }[]
  coverSha256: string
  omissions: string[]
}

interface ChannelReview {
  html: string
  draftContentSha256: string
  images: Record<string, string>
  omissions: string[]
  coverSha256: string
}

interface MediaCheckResult {
  status: 'verified' | 'blocked'
  reason: string
  component?: 'cover' | 'image' | 'scope'
  imageIndex?: number
  imageCount?: number
}

const endpoint = '/api/creative-calendar/wechat-draft-preparations'
const errorMessage = (error: unknown) => error instanceof Error ? error.message : String(error)
const preparationLabels: Record<Preparation['state'], string> = {
  review_pending: '渠道稿待复审',
  prepared: '已在本地准备',
  invalid: '准备已失效',
}

function isWeChatMediaUrl(text: string) {
  try {
    const url = new URL(text)
    return url.protocol === 'https:' && ['mmbiz.qpic.cn', 'mmbiz.qlogo.cn'].includes(url.host)
      && !url.username && !url.password && !/[\\\s]/.test(text)
  } catch {
    return false
  }
}

function mediaCheckMessage(result: MediaCheckResult) {
  const { status, component, imageIndex, imageCount } = result
  if (status === 'verified') {
    return Number.isSafeInteger(imageCount) && imageCount !== undefined && imageCount >= 0
      ? `本次核验通过，已核对封面和 ${imageCount} 张正文图片`
      : '本次封面和正文图片核验通过'
  }
  switch (component) {
    case 'cover':
      return '封面核验未通过。请确认永久封面素材属于目标公众号且与已审封面一致'
    case 'image': {
      const label = Number.isSafeInteger(imageIndex) && imageIndex !== undefined && imageIndex > 0
        ? `第 ${imageIndex} 张正文图片`
        : '正文图片'
      return `${label}核验未通过。请确认微信素材可读取且与已审原图一致`
    }
    case 'scope':
      return '当前渠道稿或公众号绑定无法核验。请刷新准备状态并确认目标公众号'
    default:
      return '媒体核验未通过。请确认目标公众号和素材后重试'
  }
}

function DraftMediaCheck({ base }: { base: string }) {
  const pending = useRef<AbortController | null>(null)
  const [checking, setChecking] = useState(false)
  const [message, setMessage] = useState('')

  useEffect(() => () => pending.current?.abort(), [])

  async function check() {
    if (pending.current) return
    const controller = new AbortController()
    pending.current = controller
    setChecking(true)
    setMessage('')
    try {
      const result = await request<MediaCheckResult>(base + '/check-media', {
        method: 'POST',
        signal: controller.signal,
      })
      if (!controller.signal.aborted) setMessage(mediaCheckMessage(result))
    } catch {
      if (!controller.signal.aborted) setMessage('暂时无法完成媒体核验，请重试')
    } finally {
      pending.current = null
      if (!controller.signal.aborted) setChecking(false)
    }
  }

  return <div>
    <p>此处只检查当前素材，到期存入公众号草稿箱前还会再检查一次。</p>
    <button className="btn btn-sm" type="button" disabled={checking} onClick={() => void check()}>
      核验封面和正文图片
    </button>
    <p role="status">{checking ? '正在核验封面和正文图片…' : message}</p>
  </div>
}

function DraftPreview({ review, versionId }: { review: ChannelReview; versionId: string }) {
  const html = useMemo(() => {
    const imageUrls = new Map<string, string | null>()
    for (const [key, url] of Object.entries(review.images)) {
      imageUrls.set(url, imageUrls.has(url) ? null : creativeVersionFileUrl(versionId, key))
    }
    return renderChannelPreview(review.html, imageUrls)
  }, [review, versionId])
  return <>
    <p>预览使用当前已审原图。微信素材的实际可读性请用上方核验按钮检查。</p>
    <article className="wechat-draft-preview" aria-label="渠道稿本机预览" tabIndex={0}
      dangerouslySetInnerHTML={{ __html: html }} />
    <details>
      <summary>最终渠道 HTML</summary>
      <pre tabIndex={0} className="wechat-draft-source">{review.html}</pre>
    </details>
  </>
}

function DraftChannelReview({ item, onReviewed, onCopy, copying }: {
  item: Preparation
  onReviewed: (item: Preparation) => void
  onCopy?: (review: ChannelReview) => void
  copying: boolean
}) {
  const [review, setReview] = useState<ChannelReview | null>(null)
  const [reviewer, setReviewer] = useState('')
  const [attested, setAttested] = useState(false)
  const [omissionsAccepted, setOmissionsAccepted] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const base = `${endpoint}/${encodeURIComponent(item.preparationId)}`

  async function load() {
    setBusy(true)
    setError('')
    setReview(null)
    setAttested(false)
    setOmissionsAccepted(false)
    try {
      const result = await request<ChannelReview>(base + '/channel')
      if (result.draftContentSha256 !== item.draftContentSha256) {
        throw new Error('草稿内容已变化，请刷新准备状态。')
      }
      setReview(result)
    } catch (error) {
      setError(errorMessage(error))
    } finally {
      setBusy(false)
    }
  }

  const canReview = item.state === 'review_pending' && review && reviewer.trim() && attested
    && (!review.omissions.length || omissionsAccepted)
  async function confirm() {
    if (busy || !canReview || !review) return
    setBusy(true)
    setError('')
    try {
      const result = await request<Preparation>(base + '/channel-review', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          draftContentSha256: review.draftContentSha256,
          reviewer: reviewer.trim(),
          mediaAttested: attested,
          omissionsAccepted,
        }),
      })
      onReviewed(result)
    } catch (error) {
      setError(errorMessage(error))
    } finally {
      setBusy(false)
    }
  }

  return <fieldset disabled={busy}>
    <legend>公众号渠道稿复审</legend>
    <button className="btn btn-sm" type="button" onClick={() => void load()}>
      {review ? '重新读取渠道稿' : '查看渠道稿'}
    </button>
    <DraftMediaCheck key={item.draftContentSha256} base={base} />
    {review && <>
      <details><summary>核对封面文件</summary><code>{review.coverSha256}</code></details>
      <p>永久封面素材编号 <code>{item.coverMediaId}</code></p>
      {!!Object.keys(review.images).length && <ul>
        {Object.entries(review.images).map(([key, url]) => <li key={key} style={{ overflowWrap: 'anywhere' }}>
          {key} · <code>{url}</code>
        </li>)}
      </ul>}
      {!!review.omissions.length && <ul>{review.omissions.map((note, index) =>
        <li key={index}>{note}</li>,
      )}</ul>}
      <DraftPreview review={review} versionId={item.versionId} />
      {onCopy && <button type="button" className="btn btn-sm" disabled={copying}
        onClick={() => onCopy(review)}>复制图片链接并更正</button>}
      {item.state === 'review_pending' && <>
        <p>请核对最终 HTML，并确认正文图片链接和封面编号 对应目标公众号素材。</p>
        <label>复审人{' '}
          <input className="sm-field" value={reviewer} maxLength={100} onChange={event => setReviewer(event.target.value)} />
        </label>{' '}
        <label><input type="checkbox" checked={attested} onChange={event => setAttested(event.target.checked)} />
          {' '}已核对图片链接、封面编号 和最终 HTML</label>{' '}
        {!!review.omissions.length && <label>
          <input type="checkbox" checked={omissionsAccepted}
            onChange={event => setOmissionsAccepted(event.target.checked)} />
          {' '}已核对并接受渠道稿的媒体移除
        </label>}{' '}
        <button type="button" className="btn btn-sm" disabled={!canReview}
          onClick={() => void confirm()}>确认渠道稿复审</button>
      </>}
    </>}
    {error && <p role="alert">{error}</p>}
  </fieldset>
}

const scheduleFields = [
  ['dueAt', '到期时间'],
  ['onTimeUntil', '正常窗口截至'],
  ['expiresAt', '最晚执行时间'],
] as const
const feeLimitCents = 1_000_000_000

interface ScheduleReadiness {
  status: 'configured' | 'local_only' | 'blocked'
  reason: string
  quotedFeeCents: number | null
  scheduleId: string | null
}

const readinessLabels = {
  configured: '当前执行条件已配置',
  local_only: '仅可保存本地排期',
  blocked: '当前执行条件受阻',
}

type ScheduledDraft = DraftScope & {
  scheduleId: string
  operationId: string
  action: string
  wechatDraftPreparationId: string
}

function OriginalSchedule({ id, item }: { id: string; item: Preparation }) {
  const active = useRef<AbortController | null>(null)
  const [reading, setReading] = useState(false)
  const [error, setError] = useState(false)
  useEffect(() => () => active.current?.abort(), [])
  async function open() {
    if (active.current) return
    const controller = new AbortController()
    active.current = controller
    setReading(true)
    setError(false)
    try {
      const { account, items } = await request<{
        account: { accountId: string; bindingGeneration: number; platform: string }
        items: ScheduledDraft[]
      }>('/api/creative-calendar', { signal:controller.signal, cache:'no-store' })
      if (controller.signal.aborted) return
      const row = items.find(r => r.scheduleId === id && r.action === 'draft' && r.wechatDraftPreparationId === item.preparationId &&
        r.versionId === item.versionId && r.reviewId === item.reviewId && r.workId === item.workId && r.generation === item.generation)
      if (!row || account.platform !== 'wechat-oa' || account.bindingGeneration !== item.generation) throw Error()
      const href = calendarScheduleHref({ accountId: account.accountId, operationId: row.operationId, scheduleId:id })
      if (!parseCalendarScheduleHash(href)) throw Error()
      window.location.hash = href
    } catch {
      if (!controller.signal.aborted) setError(true)
    } finally {
      active.current = null
      if (!controller.signal.aborted) setReading(false)
    }
  }
  return <>
    <button className="sm-btn sm-btn--ghost" type="button" disabled={reading} onClick={() => void open()}>
      {reading ? '核对中…' : '查看原排期'}
    </button>
    {error && <span role="alert">未找到对应排期，请核对公众号与原稿后再查。</span>}
  </>
}

function DraftSchedule({ item, onScheduled }: {
  item: Preparation
  onScheduled?: () => void
}) {
  const { preparationId } = item
  const [dates, setDates] = useState({ dueAt: '', onTimeUntil: '', expiresAt: '' })
  const [fee, setFee] = useState('0')
  const [scheduleId, setScheduleId] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [readiness, setReadiness] = useState<ScheduleReadiness | null>(null)
  const [checking, setChecking] = useState(false)
  const [checkError, setCheckError] = useState(false)
  const checkRequest = useRef<AbortController | null>(null)
  const pending = useRef(new Map<string, string>())
  const due = Date.parse(dates.dueAt)
  const normal = Date.parse(dates.onTimeUntil)
  const expiry = Date.parse(dates.expiresAt)
  const datesValid = [due, normal, expiry].every(Number.isFinite)
  const datesOrdered = due <= normal && normal <= expiry
  const maxFeeCents = parseYuan(fee,feeLimitCents)
  const feeValid = maxFeeCents !== null

  useEffect(() => () => checkRequest.current?.abort(), [preparationId])

  async function checkReadiness() {
    if (checkRequest.current) return
    const controller = new AbortController()
    checkRequest.current = controller
    setChecking(true)
    setCheckError(false)
    setReadiness(null)
    try {
      const data = await request<ScheduleReadiness>(
        `${endpoint}/${encodeURIComponent(preparationId)}/schedule-readiness`,
        { signal: controller.signal },
      )
      if (!controller.signal.aborted) setReadiness(data)
    } catch {
      if (!controller.signal.aborted) setCheckError(true)
    } finally {
      checkRequest.current = null
      if (!controller.signal.aborted) setChecking(false)
    }
  }

  async function schedule() {
    if (busy || scheduleId || !datesValid || !datesOrdered || !feeValid) return
    setBusy(true)
    setError('')
    const body = {
      dueAt: new Date(due).toISOString(),
      onTimeUntil: new Date(normal).toISOString(),
      expiresAt: new Date(expiry).toISOString(),
      maxFeeCents,
    }
    const signature = JSON.stringify(body)
    const intentId = pending.current.get(signature) ?? crypto.randomUUID()
    pending.current.set(signature, intentId)
    try {
      const row = await request<{ scheduleId: string }>(`${endpoint}/${encodeURIComponent(preparationId)}/schedule`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...body, intentId }),
      })
      if (!row.scheduleId) throw new Error('暂时无法确认是否已排期。')
      pending.current.delete(signature)
      setScheduleId(row.scheduleId)
    } catch (error) {
      const rejected = error instanceof ApiError && error.status >= 400 && error.status < 500 && error.status !== 408
      if (rejected) pending.current.delete(signature)
      setError(rejected ? errorMessage(error) : `排期结果待确认。请先查回原排期。如需重试，保持原时间和上限 ${formatFen(maxFeeCents)}。 ${errorMessage(error)}`)
      return
    } finally {
      setBusy(false)
    }
    onScheduled?.()
  }

  if (scheduleId) return <p role="status">
    已保存本地排期，上限 {formatFen(maxFeeCents)}，尚未存入公众号 <OriginalSchedule id={scheduleId} item={item} />
  </p>

  return <fieldset disabled={busy}>
    <legend>加入微信公众号草稿队列</legend>
    <p>先在本机保存排期，到期后会再次确认公众号存稿授权。</p>
    <button type="button" className="btn btn-sm" disabled={checking}
      onClick={() => void checkReadiness()}>检查排期执行条件</button>
    <div role="status">
      {checking && <p>正在检查排期执行条件…</p>}
      {checkError && <p>无法读取执行条件，请重试。</p>}
      {readiness && <>
        <p>{readinessLabels[readiness.status]}。{readiness.reason}</p>
        {readiness.scheduleId && <p>
          已有排期，请勿重复安排 <OriginalSchedule id={readiness.scheduleId} item={item} />
        </p>}
        {readiness.quotedFeeCents !== null && <p>当前配置费用 {formatFen(readiness.quotedFeeCents)}。</p>}
        {feeValid && readiness.quotedFeeCents !== null && maxFeeCents < readiness.quotedFeeCents &&
          <p>费用上限低于当前配置。执行时仍会检查费用上限。</p>}
      </>}
    </div>
    <p>{scheduleFields.map(([field, label]) => <label key={field}>{label}{' '}
      <input className="sm-field" type="datetime-local" step="1" value={dates[field]}
        onChange={event => setDates({ ...dates, [field]: event.target.value })} />{' '}
    </label>)}</p>
    {datesValid && !datesOrdered && <p role="status">请按到期、正常窗口截至、最晚执行时间排序。</p>}
    <label>本次费用上限（元）{' '}
      <YuanInput className="sm-field" required maxFen={feeLimitCents} value={fee} onChange={event => setFee(event.target.value)} />
    </label>{' '}
    <button className="btn btn-sm" disabled={!datesValid || !datesOrdered || !feeValid}
      onClick={() => void schedule()}>加入本地排期</button>
    {!feeValid && <p role="status">费用上限应为 0 至 {yuanText(feeLimitCents)} 元，最多两位小数。</p>}
    {error && <p role="alert">{error}</p>}
  </fieldset>
}

async function listPreparations(workId: string, signal?: AbortSignal) {
  const query = new URLSearchParams({ workId })
  return request<{ items: Preparation[] }>(endpoint + '?' + query, { signal })
}

export default function WeChatDraftPreparation({
  workId, versionId, reviewId, generation, onScheduled,
}: DraftScope & { onScheduled?: () => void }) {
  const [cover, setCover] = useState('')
  const [items, setItems] = useState<Preparation[] | null>(null)
  const [busy, setBusy] = useState(true)
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  const [assets, setAssets] = useState<ChannelAssets | null>(null)
  const [mediaUrls, setMediaUrls] = useState<Record<string, string>>({})
  const [omitAv, setOmitAv] = useState(false)
  const [assetBusy, setAssetBusy] = useState(false)
  const [assetError, setAssetError] = useState('')
  const [copiedMapping, setCopiedMapping] = useState<{ cover: string; images: Record<string, string> } | null>(null)
  const mappingForm = useRef<HTMLDetailsElement>(null)
  const coverInput = useRef<HTMLInputElement>(null)
  const assetRequest = useRef<AbortController | null>(null)
  const pending = useRef(new Map<string, string>())
  const coverMediaId = cover.trim()
  const copiedMappingChanged = !copiedMapping || coverMediaId !== copiedMapping.cover
    || assets?.images.some(image => mediaUrls[image.key]?.trim() !== copiedMapping.images[image.key])
  const channelReady = assets && assets.images.every(image => isWeChatMediaUrl(mediaUrls[image.key]?.trim() ?? ''))
    && (!assets.omissions.length || omitAv)

  useEffect(() => () => assetRequest.current?.abort(), [])
  useEffect(() => {
    if (copiedMapping) coverInput.current?.focus()
  }, [copiedMapping])

  useEffect(() => {
    const controller = new AbortController()
    void listPreparations(workId, controller.signal).then((result) => {
      if (!controller.signal.aborted) setItems(result.items)
    }).catch((error) => {
      if (!controller.signal.aborted) setError(errorMessage(error))
    }).finally(() => {
      if (!controller.signal.aborted) setBusy(false)
    })
    return () => controller.abort()
  }, [workId])

  async function refresh() {
    setBusy(true)
    setError('')
    try {
      setItems((await listPreparations(workId)).items)
    } catch (error) {
      setError(errorMessage(error))
    } finally {
      setBusy(false)
    }
  }

  async function loadAssets(copy?: { item: Preparation; review: ChannelReview }) {
    if (assetRequest.current || busy) return
    const controller = new AbortController()
    assetRequest.current = controller
    setAssetBusy(true)
    setAssetError('')
    if (copy && mappingForm.current) mappingForm.current.open = true
    try {
      const query = new URLSearchParams({ workId, versionId, reviewId })
      const result = await request<ChannelAssets>('/api/creative-calendar/wechat-channel-assets?' + query,
        { signal: controller.signal })
      if (controller.signal.aborted) return
      const images = copy?.review.images ?? {}
      if (copy && (result.coverSha256 !== copy.review.coverSha256
        || result.images.length !== Object.keys(images).length
        || result.images.some(image => !Object.hasOwn(images, image.key)))) {
        throw new Error('已审素材与原渠道稿不一致，请刷新后核对当前审批。')
      }
      setAssets(result)
      setMediaUrls(images)
      setOmitAv(false)
      setCopiedMapping(copy ? { cover: copy.item.coverMediaId, images } : null)
      if (copy) setCover(copy.item.coverMediaId)
    } catch (error) {
      if (!controller.signal.aborted) setAssetError(errorMessage(error))
    } finally {
      assetRequest.current = null
      if (!controller.signal.aborted) setAssetBusy(false)
    }
  }

  function showPreparation(item: Preparation) {
    setItems(previous => [item, ...(previous ?? []).filter(row => row.preparationId !== item.preparationId)])
  }

  async function prepare(channel = false) {
    if (busy || assetBusy || !coverMediaId || (channel && (!channelReady || !copiedMappingChanged))) return
    setBusy(true)
    setError('')
    setNotice('')
    const body = {
      workId, versionId, reviewId, generation, coverMediaId,
      ...(channel && assets ? {
        channelMediaUrls: Object.fromEntries(assets.images.map(image => [image.key, mediaUrls[image.key].trim()])),
        omitAv,
      } : {}),
    }
    const signature = JSON.stringify(body)
    const intentId = pending.current.get(signature) ?? crypto.randomUUID()
    pending.current.set(signature, intentId)
    try {
      const item = await request<Preparation>(endpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...body, intentId }),
      })
      pending.current.delete(signature)
      if (channel) setCopiedMapping(null)
      showPreparation(item)
      setNotice(channel
        ? item.state === 'review_pending' ? '渠道稿已保存在本地。请查看最终 HTML 并复审。'
          : '相同内容已有复审记录。请核对该记录和已有排期。'
        : '已保存本地草稿准备记录。')
    } catch (error) {
      const rejected = error instanceof ApiError && error.status >= 400 && error.status < 500 && error.status !== 408
      if (rejected) pending.current.delete(signature)
      setError(errorMessage(error))
      if (!rejected) setNotice('准备结果待确认。可刷新记录，或用相同素材设置重试。')
    } finally {
      setBusy(false)
    }
  }

  return <fieldset className="wechat-draft-preparation">
    <legend>微信公众号本地草稿准备</legend>
    <p>仅在本机准备草稿，尚未提交至公众号。</p>
    <label>永久封面素材编号{' '}
      <input className="sm-field" ref={coverInput} value={cover} onChange={event => setCover(event.target.value)} disabled={busy || assetBusy} />
    </label>{' '}
    <button className="btn btn-sm" disabled={busy || assetBusy || !coverMediaId} onClick={() => void prepare()}>准备本地草稿</button>{' '}
    <button className="btn btn-sm" disabled={busy} onClick={() => void refresh()}>刷新准备状态</button>
    <details ref={mappingForm}>
      <summary>正文配图与渠道稿复审</summary>
      <p>使用目标公众号的正文图片链接准备渠道稿。原作品及原审批继续保留。</p>
      <button type="button" className="btn btn-sm" disabled={assetBusy || busy}
        onClick={() => void loadAssets()}>读取已审素材</button>
      {assetError && <p role="alert">{assetError}</p>}
      {copiedMapping && <p role="status">
        已复制原渠道稿的封面和图片链接。修改后可保存为待复审稿，原记录和已有排期继续保留。
      </p>}
      {assets && <fieldset disabled={busy || assetBusy}>
        <legend>公众号正文图片链接</legend>
        <details><summary>核对原封面文件</summary><code>{assets.coverSha256}</code></details>
        {assets.images.map(image => <div key={image.key}>
          <label>{image.name} 微信图片链接{' '}
            <input className="sm-field" type="url" value={mediaUrls[image.key] ?? ''}
              onChange={event => setMediaUrls(previous => ({ ...previous, [image.key]: event.target.value }))} />
          </label>
          <details><summary>核对已审文件</summary><code>{image.sha256}</code></details>
          <p>
            <a href={creativeVersionFileUrl(versionId, image.key)}
              target="_blank" rel="noreferrer">查看已审原图 {image.name}</a></p>
        </div>)}
        {!!assets.omissions.length && <>
          <ul>{assets.omissions.map((note, index) => <li key={index}>{note}</li>)}</ul>
          <label><input type="checkbox" checked={omitAv} onChange={event => setOmitAv(event.target.checked)} />
            {' '}同意在渠道稿中移除已列出的音视频</label>{' '}
        </>}
        <button type="button" className="btn btn-sm" disabled={!channelReady || !coverMediaId || !copiedMappingChanged}
          onClick={() => void prepare(true)}>准备公众号渠道稿</button>
      </fieldset>}
    </details>
    {notice && <p role="status">{notice}</p>}
    {error && <p role="alert">{error}</p>}
    {items?.length === 0 && <p>该作品暂无本地准备记录。</p>}
    {items?.map((item, index) => <div key={item.preparationId}>
      <details>
        <summary>{preparationLabels[item.state]} · {item.channel ? '图文稿' : '基础稿'} · 第 {index + 1} 份</summary>
        <p>永久封面素材编号 <code>{item.coverMediaId}</code></p>
        <p>{item.generation === generation ? '本次绑定后准备' : '重新绑定前准备，请重新审核'}</p>
        <details><summary>操作记录</summary>
          <p>记录 {item.preparationId}</p>
          <p>版本 {item.versionId} · 审批 {item.reviewId}</p>
          <p>草稿内容校验值 <code style={{ overflowWrap: 'anywhere' }}>{item.draftContentSha256}</code></p>
        </details>
        {item.channel && item.state !== 'invalid' && <DraftChannelReview item={item} onReviewed={showPreparation}
          copying={busy || assetBusy}
          onCopy={item.workId === workId && item.versionId === versionId && item.reviewId === reviewId
            && item.generation === generation ? review => void loadAssets({ item, review }) : undefined} />}
        {item.state === 'prepared' && <DraftSchedule item={item} onScheduled={onScheduled} />}
      </details>
      {item.reason && <p role="status">{item.reason}</p>}
    </div>)}
  </fieldset>
}
