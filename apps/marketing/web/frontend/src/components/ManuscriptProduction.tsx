import { useEffect, useState } from 'react'
import { mediaUrl, request } from '../lib/api'
import type { ManuscriptTools } from './ManuscriptStudio'
import WeChatDraftPreparation from './WeChatDraftPreparation'
import './ManuscriptProduction.css'
import ManuscriptCover from './ManuscriptCover'
import { artScope } from '../lib/editorialArtwork'
import { requestWechatLogin } from '../lib/wechatLoginReturn'

type Film = {
  video: string
  cover: string
  subtitles: string
  script: string
  audio: string
  storyboard: string
  duration: number
  scenes: { start: number; end: number; text: string }[]
}
type Review = { input: string; film: Film }
const imagePath = /\.(?:jpg|jpeg|png|webp|bmp|gif)$/i
const files = { video: '成片', cover: '封面', audio: '配音', subtitles: '字幕', script: '口播稿', storyboard: '分镜' }
const button = 'btn btn-sm'

type WorkMatch = { workId: string; versionId: string; reviewId: string; generation: number; number: number }
type Approval = { eligible: boolean; reason: string; matches: WorkMatch[] }

function AccountDraft({ draft }: { draft: ManuscriptTools }) {
  const [check, setCheck] = useState<Approval>()
  const [busy, setBusy] = useState(false)
  async function lookup() {
    setBusy(true)
    setCheck(undefined)
    try {
      const path = '/api/manuscripts/' + draft.sourceId + '/variants/' + draft.variantId
      setCheck(await request<Approval>(path + '/wechat-preparation?revision=' + draft.revision))
    } catch (e) {
      setCheck({ eligible:false, reason:e instanceof Error ? e.message : '无法读取已有审批', matches:[] })
    } finally { setBusy(false) }
  }
  return <div className="ms-production">
    <div><button className={button} disabled={busy} onClick={lookup}>{busy ? '正在核对…' : '核对公众号草稿授权'}</button></div>
    <small>{check?.reason || '仅复用本账号已有的整稿审批。普通来稿可直接使用人工交接包。'}</small>
    {check?.eligible && check.matches.map(work => <details key={work.reviewId}>
      <summary>核对已审作品 · 第 {work.number} 版</summary>
      <WeChatDraftPreparation {...work} />
    </details>)}
  </div>
}

/** Keep a render separate from editable media until the author explicitly adopts it. */
export default function ManuscriptProduction({ draft, allowDraft }: { draft: ManuscriptTools; allowDraft: boolean }) {
  if (draft.format === 'image') return ['xiaohongshu', 'douyin', 'kuaishou'].includes(draft.platform)
    ? <ManuscriptCover draft={draft} /> : null
  if (draft.format === 'article') {
    if (draft.platform !== 'wechat-oa') return null
    if (draft.toolStage === 'production') return <ManuscriptCover draft={draft} />
    if (draft.toolStage === 'release') return <ProductionTools draft={draft} allowDraft={allowDraft} />
    return <>
      <ManuscriptCover draft={draft} />
      <ProductionTools draft={draft} allowDraft={allowDraft} />
    </>
  }
  if (draft.format !== 'video' || !['wechat-oa', 'kuaishou', 'weixin-channels', 'bilibili'].includes(draft.platform)) return null
  return <ProductionTools draft={draft} allowDraft={allowDraft} />
}

function ProductionTools({ draft, allowDraft }: { draft: ManuscriptTools; allowDraft: boolean }) {
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState('')
  const [review, setReview] = useState<Review>()
  const [confirm, setConfirm] = useState(false)
  const { title, body, media, format } = draft
  const images = media.filter(path => imagePath.test(path))
  const { scope } = artScope(draft)
  const input = JSON.stringify([scope, title, body, media, format])
  const titleLimit = 120
  const mediaLimit = 32
  const film = review?.film
  const production = media.length === 1 && media[0].match(/^(vertical-[0-9a-f]{32}\/)vertical\.mp4$/)?.[1]
  const approved = !draft.dirty && ['reviewed', 'scheduled', 'handed_off'].includes(draft.status ?? '')
  const writeAllowed = allowDraft && !draft.receiptOnly
  const wordCount = Array.from(body).length

  async function render() {
    setBusy(true)
    setNotice('')
    try {
      const options = { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...scope, title, body, media: images }) }
      setReview({ input, film: await request<Film>('/api/manuscripts/video/render', options) })
    } catch (e) { setNotice(e instanceof Error ? e.message : '生成失败，请重试') }
    finally { setBusy(false) }
  }

  const draftRoute = '/api/manuscripts/' + draft.sourceId + '/variants/' + draft.variantId + '/wechat-draft'
  type DraftStatus = {
    draftId: string
    accountFingerprint?: string
    priorDraftId?: string
    priorDraftAccount?: 'unverified' | 'different' | 'current'
    historicalDraftIds?: string[]
    needsReconciliation?: boolean
    unavailableReason?: string
  }
  const [draftStatus, setDraftStatus] = useState<DraftStatus>()
  const [receiptError, setReceiptError] = useState('')
  const checkReceipt = (signal?: AbortSignal) =>
    request<DraftStatus>(draftRoute+'?revision='+draft.revision, { signal })
  useEffect(() => {
    if (!approved || format !== 'article' || draft.platform !== 'wechat-oa' || !draft.variantId ||
        (draft.accountId ? !draft.browserDraft : draft.publishTargetChosen)) return
    const controller = new AbortController()
    request<DraftStatus>(draftRoute+'?revision='+draft.revision, { signal:controller.signal })
      .then(setDraftStatus).catch((error) => {
        if (!controller.signal.aborted) setReceiptError(error instanceof Error ? error.message : '无法核对公众号草稿回执')
      })
    return () => controller.abort()
  }, [approved, draft.accountId, draft.browserDraft, draft.platform, draft.publishTargetChosen, draft.revision, draft.variantId,
    draftRoute, format])
  async function sendDraft() {
    setConfirm(false)
    setBusy(true)
    setNotice('')
    try {
      if (!draftStatus?.accountFingerprint) {
        throw new Error('请先在账号页核对公众号后台登录身份，或使用人工交接包。')
      }
      const result = await request<{
        ok?: boolean
        remoteSucceeded?: boolean
        message?: string
        receipt?: { draft?: boolean; media_id?: string }
      }>(
        draftRoute,
        { method:'POST', headers:{ 'Content-Type':'application/json' },
          body:JSON.stringify({
            confirmed:true, revision:draft.revision, priorDraftId:draftStatus.priorDraftId,
            expectedAccountFingerprint:draftStatus.accountFingerprint,
          }) },
      )
      if ((result.ok || result.remoteSucceeded) && result.receipt?.draft && result.receipt.media_id) {
        setDraftStatus({ draftId:result.receipt.media_id,accountFingerprint:draftStatus.accountFingerprint })
      }
      setNotice(result.ok ? '公众号后台已收到草稿，请在后台预览并亲自发布。' :
        result.message || '创建结果待核实，请先检查公众号草稿箱。')
    } catch (e) {
      setNotice(e instanceof Error ? e.message : '请先核实公众号后台草稿箱')
    } finally {
      try {
        setDraftStatus(await checkReceipt())
      } catch {
        setReceiptError('无法核对公众号草稿回执')
      }
      setBusy(false)
    }
  }

  if (format === 'article') {
    if (draft.missingCover || !approved || draft.platform !== 'wechat-oa') return null
    if (!draft.accountId && draft.publishTargetChosen) return null
    if (draftStatus?.draftId) return <div className="ms-production" role="status">
      <strong>已存入公众号草稿箱</strong>
      <details><summary>查看存稿记录</summary><code>{draftStatus.draftId}</code></details>
      <a href="https://mp.weixin.qq.com/" target="_blank" rel="noreferrer">打开公众号后台 ↗</a>
    </div>
    if (draft.receiptOnly) return <div className="ms-production"><small>当前交稿检查需修正；已有公众号回执会继续核对。</small></div>
    if (draft.accountId && !draft.browserDraft && !draft.draftPreparation)
      return <div className="ms-production"><small>此账号未提供公众号草稿写入授权，可导出稿件并在官方后台提交。</small></div>
    if (draft.accountId && !allowDraft) return <div className="ms-production"><small>当前工作区未开放直接存稿，已保留原稿及回执。</small></div>
    if (draft.accountId && !draft.browserDraft && (media.length > 1 || draft.tags.trim())) {
      return <div className="ms-production"><small>该账号的独立审批稿无法核对当前图位、图注和话题。请下载交接包，按预览在公众号后台核对后提交。</small></div>
    }
    if (draft.accountId && !draft.browserDraft) return <AccountDraft draft={draft} />
    if (draftStatus?.needsReconciliation) return <div className="ms-production" role="status">
      <strong>上一次存稿结果待核对</strong>
      <small>请先在公众号后台检查草稿箱。</small>
      <a href="https://mp.weixin.qq.com/" target="_blank" rel="noreferrer">打开公众号后台 ↗</a>
    </div>
    return <div className="ms-production">
      {draftStatus?.priorDraftId && <div role="status">已有旧草稿。{
        draftStatus.priorDraftAccount === 'different' ? '旧回执属于另一个公众号。' :
          draftStatus.priorDraftAccount === 'unverified' ? '旧回执的公众号身份未核明。' : '本地稿件内容已变化。'
      }请先到公众号后台核对旧稿。
      <details><summary>查看历史存稿记录</summary>
        <code>{draftStatus.historicalDraftIds?.join('、') ?? draftStatus.priorDraftId}</code>
      </details>
      </div>}
      {draftStatus && !draftStatus.accountFingerprint && <div className="ms-row" role="status">
        <small>{draftStatus.unavailableReason || '公众号草稿箱需要登录。'} 可直接使用下方的排期与人工交接。</small>
        {writeAllowed && draft.sourceId && draft.variantId && <button type="button" className={button} disabled={busy} onClick={() => {
          if (!requestWechatLogin(`#/manuscripts/${draft.sourceId}/${draft.variantId}`)) {
            setNotice('无法记录返回位置，请允许浏览器暂存后重试，或从账号页登录')
          }
        }}>扫码登录公众号</button>}
        <button className={button} disabled={busy} onClick={async () => {
          setBusy(true)
          try { setDraftStatus(await checkReceipt()); setReceiptError('') }
          catch { setReceiptError('无法核对公众号草稿回执') }
          finally { setBusy(false) }
        }}>重新核对</button>
      </div>}
      {receiptError && <div className="ms-row" role="status">
        <small>{receiptError}</small>
        <button className={button} disabled={busy} onClick={async () => {
          setBusy(true)
          try { setDraftStatus(await checkReceipt()); setReceiptError('') }
          catch (error) { setReceiptError(error instanceof Error ? error.message : '无法核对公众号草稿回执') }
          finally { setBusy(false) }
        }}>重新核对回执</button>
      </div>}
      {writeAllowed && images.length && images.length === media.length && title.trim() && title.length <= 64 ?
        <div className="ms-row">
          {confirm ? <>
            <span>将当前审核版存到公众号草稿箱，首图作为封面。</span>
            <button className={button} onClick={sendDraft}>{draftStatus?.priorDraftId ? '已核对旧草稿，确认新存当前版' : '确认只存草稿'}</button>
            <button className={button} onClick={() => setConfirm(false)}>取消</button>
          </> : <button className={button} disabled={busy || !draftStatus?.accountFingerprint} onClick={() => setConfirm(true)}>{busy || !draftStatus ? (receiptError ? '草稿回执待核对' : '正在核对草稿箱…') : '存入公众号草稿箱'}</button>}
        </div> : <small>{!writeAllowed ? '当前工作区未开放直接存稿，可复制富文本或导出交接包。' : '存入公众号后台需要有效标题和封面图，素材仅限图片。'}</small>}
      {notice && <div role="status">{notice}</div>}
    </div>
  }
  return <section className="ms-production" aria-label="口播成片">
    <div className="ms-row">
      <button className={button}
        disabled={busy || !body.trim() || title.length > titleLimit || wordCount > 1200 || images.length > mediaLimit}
        onClick={render}>{busy ? '本机制作中…' : '生成竖屏成片'}</button>
      <small>本机配音 · 同步字幕 · 竖屏视频 · {images.length} 张配图</small>
    </div>
    {production && <div className="ms-row">
      {Object.entries({ 'vertical.mp4': '成片', 'cover.jpg': '封面', 'voice.wav': '配音', 'captions.srt': '字幕',
        'script.txt': '口播稿', 'scenes.json': '分镜' }).map(([name, label]) =>
        <a key={name} href={mediaUrl(production + name)} download>{label}</a>)}
    </div>}
    {media.length !== images.length && <small>重新制作时仅使用图片和正文。保留现有视频可直接交接。</small>}
    {title.length > titleLimit && <small>制作前请把标题缩短到 {titleLimit} 字以内。</small>}
    {images.length > mediaLimit && <small>请先选择不超过 {mediaLimit} 张配图。</small>}
    {wordCount > 1200 && <small>请先将当前版本精简到 1200 字以内，原稿会保留。</small>}
    {notice && <div role="alert">{notice}</div>}
    {film && <><video controls preload="metadata" poster={mediaUrl(film.cover)} src={mediaUrl(film.video)} />
      <div className="ms-row">{Math.round(film.duration)} 秒 · {film.scenes.length} 个分镜
        {(Object.keys(files) as (keyof typeof files)[]).map(key =>
          <a key={key} href={mediaUrl(film[key])} download>{files[key]}</a>)}</div>
      <details><summary>查看分镜与旁白</summary>{film.scenes.map((s,i) =>
        <p key={i}>{s.start.toFixed(1)}–{s.end.toFixed(1)} 秒　{s.text}</p>)}</details></>}
    {review && <div className="ms-row">
      <button className={button} disabled={busy || review.input !== input}
        onClick={() => { draft.apply({ media: [review.film.video] }); setReview(undefined); setNotice('素材已替换，请保存平台稿并重新审核。') }}>
        将成片用作当前素材</button>
      {review.input !== input && <small>稿件已变化，请重新制作。</small>}
    </div>}
  </section>
}
