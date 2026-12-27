// Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
import ChatReceipt from './ChatReceipt'
import { useState, useRef, useEffect, useLayoutEffect, useCallback } from 'react'
import {
  ApiError, createSchedule, onAccountBindingChange, onAccountSelectionChange,
  accountWhoami, fetchAccounts, publishNow, publishStatus, submitPublishSms, retryPublishRecord, fetchPublishMedia,
  publicationPreviewUrl, request,
} from '../lib/api'
import type { AccountItem, OutputNode, PublishResult } from '../lib/api'
import { usePublishAdaptation } from '../lib/usePublishAdaptation'
import { usePublishDraft } from '../lib/usePublishDraft'
import { PLATFORMS, PUBLICATION_STATUS_LABELS } from '../lib/publicationPlatforms'
import { checkPublicationStorage, withPublicationIntent, preparePublication, rememberPublication, completePublication, pendingForReader, pendingPublications, pendingPublicationDraft, pendingPublicationTitle } from '../lib/publishRecovery'
import { renderMarkdown } from '../lib/sanitize'
import { linkifyOutputs } from '../lib/linkifyOutputs'
import { chatScope } from '../lib/store'
import { reviewResults } from '../lib/reviewResults'
import { reviewMedia, usePublicationMedia } from '../lib/publicationMedia'
import { usePublishReview } from '../lib/usePublishReview'
import PublishMediaPicker from './PublishMediaPicker'
import { EditorHeading, EmptyPreview, PreviewHeading, PreviewJump, TargetPicker } from './PublicationComposer'
import { usePreviewTarget } from '../lib/usePreviewTarget'
import { IconPublish, IconCopy, IconCheck, IconCalendar, IconSkills, IconEdit, IconStop, IconTrash } from './icons'

interface PublishPageProps {
  draftScope?: string
  persona: string
}

type DouyinTarget = { accountId: string; bindingGeneration: number; displayName: string; platform: string; bound: boolean }

// 能一键发布的平台（有后端 publisher）
const PUBLISHABLE = new Set(['xiaohongshu', 'douyin', 'kuaishou', 'weixin-channels', 'zhihu', 'juejin', 'bilibili', 'wechat-oa', 'twitter-x', 'toutiao'])
// 必须附带媒体的平台（无媒体发不了）——公众号需要一张封面图，也计入；X 纯文字推文合法，不计入
const MEDIA_REQUIRED = new Set(['xiaohongshu', 'douyin', 'kuaishou', 'weixin-channels', 'bilibili', 'wechat-oa'])
// 只能发视频的平台（抖音/视频号/B站：图文不走此链路，必须视频）
const VIDEO_ONLY = new Set(['douyin', 'weixin-channels', 'bilibili'])
const VIDEO_RE = /\.(mp4|mov|webm|mkv|avi|m4v|flv|ts)$/i

type PublicationObservation = NonNullable<PublishResult['publicationObservation']>

type PublicationIdentity = {
  platform: string
  title?: string
  idempotencyKey?: string
  operationId?: string
}

const publicationRowKey = ({ platform, idempotencyKey }: PublicationIdentity) =>
  idempotencyKey ? `request:${idempotencyKey}` : `platform:${platform}`

type PubState = PublicationIdentity & {
  status: 'publishing' | 'ok' | 'fail' | 'unknown' | 'publicly-observed' | 'record-pending' | 'retry-ready'
  msg: string
  publicationObservation?: PublicationObservation
  operatingAccount?: PublishResult['operatingAccount']
}

type PublishProgress = PublishResult & { challengeId?: string }

type PublishSmsPrompt = {
  platform: string
  name: string
  state: 'sms_required' | 'verifying'
  message: string
  operationId: string
  challengeId?: string
  code: string
  promptId: symbol
  submission?: symbol
  error?: string
}

export default function PublishPage({ persona, draftScope }: PublishPageProps) {
  const editor = usePublishDraft(undefined, 'automatic', draftScope)
  const { title, body, platforms, overrides, tags } = editor.draft
  const view = usePreviewTarget(PLATFORMS, platforms)
  const setTitle = editor.update('title')
  const setBody = editor.update('body')
  const setPlatforms = editor.update('platforms')
  const setOverrides = editor.update('overrides')
  const setTags = editor.update('tags')
  // 存草稿模式：只对声明了 draft 能力的平台（今日头条）生效，其余平台仍真发布
  const [asDraft, setAsDraft] = useState(false)
  const [editing, setEditing] = useState<string | null>(null)
  const [copied, setCopied] = useState('')
  const [toast, setToast] = useState('')
  const [checking, setChecking] = useState(false)
  const publishPolls = useRef(new Map<string, {
    done: Promise<void>
    check: () => Promise<void>
    stop: () => void
  }>())
  const refreshingPublications = useRef(new Map<string, symbol>())
  const aliveRef = useRef(true)

  // 发布相关
  const [accounts, setAccounts] = useState<AccountItem[]>([])
  const [douyinAccounts, setDouyinAccounts] = useState<DouyinTarget[]>([])
  const [reader, setReader] = useState<DouyinTarget | null>()
  const activeAccount = reader?.accountId
  const readerVersion = useRef(0)
  const savedDouyinTarget = editor.draft.douyinTarget
  const [setSavedDouyinTarget] = useState(() => editor.update('douyinTarget'))
  const [douyinDirectoryError, setDouyinDirectoryError] = useState(false)
  const [douyinSearch, setDouyinSearch] = useState('')
  const douyinId = savedDouyinTarget?.accountId ?? ''
  const douyinTarget = douyinAccounts.find(account => account.accountId === douyinId)
  const matchingDouyinAccounts = douyinAccounts.filter(account =>
    account.accountId === douyinId || [account.displayName, account.accountId]
      .some(value => value.toLowerCase().includes(douyinSearch.trim().toLowerCase())))
  const bindingChanged = douyinTarget && savedDouyinTarget?.bindingGeneration !== douyinTarget.bindingGeneration
  const douyinAccountKey = douyinTarget ? douyinTarget.accountId + ':' + douyinTarget.bindingGeneration : ''
  const namedCopy = savedDouyinTarget && JSON.stringify(['automated', persona, 'douyin',
    savedDouyinTarget.accountId, savedDouyinTarget.bindingGeneration])
  const targetVisible = !savedDouyinTarget || (!!douyinTarget && !bindingChanged && activeAccount === douyinId)
  const reviewScope = chatScope(reader === null ? '' : activeAccount, reader?.bindingGeneration)
  const adaptation = usePublishAdaptation('automated', persona, editor, PLATFORMS,
    namedCopy ? { douyin: namedCopy } : {}, !!reviewScope && (!draftScope || draftScope===reviewScope) && (!platforms.includes('douyin') || targetVisible), reviewScope)
  const adapting = adaptation.running
  const douyinTargetBlocker = !douyinTarget ? '原经营账号暂不可用，请重新选择'
    : bindingChanged ? '账号绑定已更新，请重新确认发布账号'
      : !targetVisible ? '请先切换到原经营账号'
        : !douyinTarget.bound ? '此经营账号尚未绑定 · 去账号页连接' : ''
  const [mediaFiles, setMediaFiles] = useState<OutputNode[]>([])
  const selectedMedia = editor.draft.automaticMedia ?? []
  const setSelectedMedia = editor.update('automaticMedia', [])
  const mediaReview = usePublicationMedia(selectedMedia)
  const [batchReview, setBatchReview] = useState('')
  const douyin = accounts.find(account => account.platform === 'douyin')
  const canSubmit = (key: string) => PUBLISHABLE.has(key) && (key !== 'douyin' || douyin?.supported === true)
  const targetOptions = PLATFORMS.filter(({ key }) => platforms.includes(key) && canSubmit(key))
  const namedVersion = namedCopy && targetVisible ? editor.draft.accountCopies?.[namedCopy] : undefined
  const selectionKey = JSON.stringify([persona, title, body, platforms, overrides, tags, selectedMedia,
    mediaReview.hashes, asDraft, savedDouyinTarget, namedVersion, activeAccount, reader?.bindingGeneration])
  if (batchReview && batchReview !== selectionKey) setBatchReview('')
  const batch = targetOptions.length > 1 && batchReview === selectionKey
  const publishTargets = targetOptions.filter(p => batch || p.key === view.active?.key)
  const reviewContentKey = JSON.stringify([selectionKey, publishTargets.map(p => p.key)])
  const publishDraftKey = JSON.stringify([reviewContentKey, asDraft, savedDouyinTarget, douyinAccountKey, targetVisible,
    editor.draft.manualDraftSource])
  const { available: canCheck, lookupReview, checkResult, setCheckResult, runAgent, executeSkill, archiveReviewReport } =
    usePublishReview('automatic', publishDraftKey, (!platforms.includes('douyin') || targetVisible) && !editor.error && !editor.conflict &&
      (!selectedMedia.length || mediaReview.hashes) ? reviewScope : undefined, persona)
  const publishDraftVersion = useRef(0)
  useLayoutEffect(() => {
    publishDraftVersion.current += 1
  }, [publishDraftKey])
  const [showPicker, setShowPicker] = useState(false)
  const [pub, setPub] = useState<Record<string, PubState>>({})
  const [publishing, setPublishing] = useState(false)
  const [visibleReader, setVisibleReader] = useState(reader)
  // 发布时的短信验证窗口（抖音风控条件触发；没触发就不弹）
  const [smsPrompts, setSmsPrompts] = useState<Record<string, PublishSmsPrompt>>({})
  const [activeSmsKey, setActiveSmsKey] = useState<string | null>(null)
  if (visibleReader !== reader) {
    setVisibleReader(reader)
    const unresolved: Record<string, PubState> = {}
    try {
      for (const pending of pendingForReader(reader)) {
        const { platform, idempotencyKey, operationId } = pending
        unresolved[publicationRowKey(pending)] = { platform, idempotencyKey, operationId,
          title: pendingPublicationTitle(pending), status: 'unknown', msg: '上次发布结果待核实，请先查询状态，勿重复提交。' }
      }
    } catch { /* Recovery below reports unreadable storage and submission checks it again. */ }
    setPub(unresolved)
    setSmsPrompts({})
    setActiveSmsKey(null)
    setPublishing(false)
    setCopied('')
  }
  const pubSms = activeSmsKey ? smsPrompts[activeSmsKey] : undefined
  const smsDialog = useRef<HTMLDialogElement>(null)
  const showSms = !!pubSms
  useEffect(() => {
    const modal = smsDialog.current
    if (!showSms || !modal) return
    const previous = document.activeElement
    modal.showModal()
    return () => {
      modal.close()
      if (previous instanceof HTMLElement && previous.isConnected) previous.focus({ preventScroll:true })
    }
  }, [showSms, activeSmsKey])

  const submitted = useRef(false)
  const resultsPanel = useRef<HTMLElement>(null)
  useEffect(() => {
    if (submitted.current && !publishing && !smsDialog.current?.open) {
      resultsPanel.current?.focus({ preventScroll:true })
      resultsPanel.current?.scrollIntoView({ block:'start' })
    }
    submitted.current = publishing
  }, [publishing])

  const cleanupPublishActivity = useCallback(() => {
    // 卸载时只中止浏览器轮询，原发布操作保留查回。
    aliveRef.current = false
    publishPolls.current.forEach(poll => poll.stop())
    refreshingPublications.current.clear()
  }, [])

  useEffect(() => {
    aliveRef.current = true
    return cleanupPublishActivity
  }, [cleanupPublishActivity])

  // 登录态 + 可选媒体列表
  useEffect(() => {
    let revision = 0
    const refresh = () => {
      const current = ++revision
      fetchAccounts().then((items) => { if (current === revision) setAccounts(items) })
        .catch(() => { if (current === revision) setAccounts([]) })
      request<{ accounts: DouyinTarget[]; active: string | null }>('/api/operating-accounts')
        .then((data) => {
          if (current !== revision) return
          const targets = data.accounts.filter(account => account.platform === 'douyin')
          setDouyinAccounts(targets)
          const selected = data.active === null ? null : data.accounts.find(account => account.accountId === data.active)
          setReader(previous => previous !== undefined && selected !== undefined && previous?.accountId === selected?.accountId
            && previous?.bindingGeneration === selected?.bindingGeneration && previous?.platform === selected?.platform
            ? previous : selected)
          setDouyinDirectoryError(false)
          const active = targets.find(account => account.accountId === data.active)
          setSavedDouyinTarget(previous => previous !== undefined ? previous : active
            ? { accountId: active.accountId, bindingGeneration: active.bindingGeneration } : null)
        })
        .catch(() => {
          if (current !== revision) return
          setReader(undefined)
          setDouyinDirectoryError(true)
        })
      fetchPublishMedia().then((files) => { if (current === revision) setMediaFiles(files) }).catch(() => {})
    }
    refresh()
    const invalidate = () => { setReader(undefined); setAccounts([]); setDouyinAccounts([]); setMediaFiles([]); refresh() }
    const stopSelection = onAccountSelectionChange(invalidate)
    const stopBinding = onAccountBindingChange(invalidate)
    window.addEventListener('focus', refresh)
    return () => {
      revision++
      stopSelection()
      stopBinding()
      window.removeEventListener('focus', refresh)
    }
  }, [setSavedDouyinTarget])

  const loginOf = (key: string) => accounts.find(a => a.platform === key)?.loggedIn ?? false

  const toggle = (k: string) =>
    setPlatforms(prev => prev.includes(k) ? prev.filter(x => x !== k) : [...prev, k])
  const showToast = (m: string) => { setToast(m); setTimeout(() => setToast(''), 2800) }
  const effective = (k: string) => k === 'douyin' && namedCopy ? namedVersion?.body ?? body : overrides[k] ?? body
  const empty = !title.trim() && !body.trim() && !publishTargets.some(p => effective(p.key).trim())
  const publishBlocker = ({ key, label }: typeof PLATFORMS[number]) => {
    if (reader === undefined) return douyinDirectoryError ? '读取账号失败，请刷新后重试' : '正在核对发布账号…'
    if (reader && (key !== 'douyin' || !douyinId)) return '请使用当前经营账号交接，使用原平台登录须先切回本地工作区'
    if (key === 'douyin' && douyinId) {
      if (douyinTargetBlocker) return douyinTargetBlocker
    } else if (!loginOf(key)) return '尚无登录记录 · 去账号页核验'
    if (selectedMedia.length && !mediaReview.hashes) return mediaReview.error || '正在核对媒体附件'
    if (MEDIA_REQUIRED.has(key) && selectedMedia.length === 0) return '需附带图片/视频'
    if (VIDEO_ONLY.has(key) && !selectedMedia.some(path => VIDEO_RE.test(path))) {
      return `${label}只能发视频，请从内容库选一个视频`
    }
    return ''
  }
  const readyTargets = publishTargets.filter(target => !publishBlocker(target))
  const canPublish = readyTargets.length > 0
  const isVideoPath = (p: string) => /\.(mp4|mov|flv|mkv|avi|webm|m4v|wmv|ts|mpe?g)$/i.test(p)
  const toggleMedia = (path: string) =>
    setSelectedMedia((prev) => {
      if (prev.includes(path)) return prev.filter(x => x !== path)
      // 通用规则：图片和视频不能同时；视频一次只发一个
      if (isVideoPath(path)) {
        if (prev.length && !prev.every(isVideoPath)) { showToast('图片和视频不能同时发布，请先取消已选图片'); return prev }
        return [path] // 视频单选
      }
      if (prev.some(isVideoPath)) { showToast('图片和视频不能同时发布，请先取消已选视频'); return prev }
      return [...prev, path] // 图片可多选（图文）
    })

  // A. 智能一稿多改。回读本轮结果后由用户采用。
  const adapt = () => {
    if (empty || platforms.length === 0 || adapting) return
    const sel = PLATFORMS.filter(p => platforms.includes(p.key))
    const prompt =
      `请执行 /skill-content-repurposing：把下面这条内容改编到这些平台：${sel.map(p => p.label).join('、')}。` +
      '务必参考该 SKILL 的 platform-specs 与改写配方，贴合各平台原生格式、语气与字数。\n' +
      '【硬性要求】输出各平台“可直接复制发布的纯文本正文”，禁止任何 Markdown 语法：不要 **加粗**、# 标题、---、表格、代码块、编号列表符号；' +
      '小红书可用 emoji 和 #话题标签，按平台习惯自然分行即可。\n' +
      '严格只按下面格式输出、每个平台之间用分隔线，不要任何额外说明：\n' +
      sel.map(p => `===${p.label}===\n<该平台纯文本正文>`).join('\n') +
      `\n\n原始内容：\n标题：${title}\n正文：${body}`

    void adaptation.start(prompt)
  }

  const performPrecheck = async () => {
    const drafts = publishTargets.length
      ? publishTargets.map(({ key, label }) => `${label}正文：${effective(key)}`).join('\n\n')
      : `正文：${body}`
    const content = `待审内容：\n标题：${title}\n${drafts}\n话题：${tags}`
    const prompt = '请返回文字内审报告。报告由发布中心保存，请不要声明已保存文件。'
      + '核对事实、夸大表达和标题正文一致性。只引用原文列出问题和编辑方向，不改写、不打分。'
      + '日期、地点、价格、效果、销量和身份以确认依据为准。原稿里的说法仍待核实。'
      + '没有授权与来源资料时，平台审核与版权均标未核验。仅做本地审稿，不联网、不发布。'
      + `\n\n${content}`
    const report = await reviewResults(
      runAgent(prompt),
      persona ? executeSkill('persona-check', `仅返回品牌调性审阅意见，报告由发布中心保存。不要代写或评分，不联网，不发布。\n\n${content}`) : null,
      true,
    )
    return archiveReviewReport(report)
  }

  // C. 发布前一键预检
  const check = async () => {
    if (empty || !canCheck) return
    if (!editor.current()) { showToast('草稿正在同步，请核对最新内容后再预检'); return }
    setChecking(true)
    try {
      if (selectedMedia.length && !await mediaReview.verify()) return
      if (checkResult) return await lookupReview()
      setCheckResult(await performPrecheck())
    } catch (e) {
      setCheckResult(e instanceof Error ? e.message : '预检失败')
    } finally { setChecking(false) }
  }

  // D. 一键发布（真发布，二次确认）
  const publishAll = async () => {
    if (empty || publishing || checking || !canPublish) return
    if (!editor.current()) { showToast('草稿正在同步或有冲突，请核对最新内容后再发布'); return }
    try { checkPublicationStorage() }
    catch (error) { showToast(error instanceof Error ? error.message : '无法读取发布记录'); return }
    const checkedReader = readerVersion.current
    const checkedVersion = publishDraftVersion.current
    const current = () => aliveRef.current && checkedVersion === publishDraftVersion.current && editor.current()
    setChecking(true)
    if (selectedMedia.length && !await mediaReview.verify()) {
      setChecking(false)
      return
    }
    let precheckSummary = '发布前预检结果已显示在页面中。审阅意见仅供提醒，请人工核对。'
    try {
      const report = await performPrecheck()
      if (checkedVersion === publishDraftVersion.current) setCheckResult(report)
    } catch (e) {
      if (checkedVersion === publishDraftVersion.current) setCheckResult(`预检失败：${e instanceof Error ? e.message : '未知错误'}\n\n预检未完成，请人工核对。`)
      precheckSummary = '预检未完成。请先人工核对稿件，确认后再继续。'
    }
    if (!current()) {
      setChecking(false)
      if (aliveRef.current) showToast('预检期间稿件或发布账号已修改，请重新预检后发布')
      return
    }
    let douyinName = ''
    try {
      if (readyTargets.some(target => target.key === 'douyin')) {
        let prefix = '/api'
        if (douyinTarget) {
          const { accountId, bindingGeneration } = douyinTarget
          const base = '/api/operating-accounts/' + encodeURIComponent(accountId)
          const binding = await request<{ state: string; actions: string[] }>(base + '/binding-status?generation=' + bindingGeneration)
          if (binding.state !== 'authentication' || !binding.actions.includes('publish')) {
            showToast('此抖音经营账号还没有发布授权')
            return
          }
          prefix = base + '/auth/' + bindingGeneration
        }
        const account = await accountWhoami('douyin', true, prefix)
        if (!account.loggedIn || !account.name.trim()) {
          showToast('未能核对这个抖音登录账号，请到账号页校验后重试')
          return
        }
        douyinName = account.name
      }
      if (selectedMedia.length && (!await mediaReview.verify() || !current())) return
    } catch {
      showToast('暂时无法核对抖音登录账号，请到账号页校验后重试')
      return
    } finally {
      setChecking(false)
    }
    if (!aliveRef.current) return
    if (!current()) {
      showToast('预检期间稿件或发布账号已修改，请重新预检后发布')
      return
    }
    // 存草稿只对声明 draft 能力的平台（今日头条）生效；其余平台一律真发布
    const draftTargets = readyTargets.filter(t => t.key === 'wechat-oa' || (asDraft && t.draft))
    const liveTargets = readyTargets.filter(t => !draftTargets.includes(t))
    const okToSend = window.confirm(
      `${precheckSummary}\n\n稿件：${title || '无标题'}\n` +
      (selectedMedia.length ? '已核对附件：' + selectedMedia.map(path => path.split('/').pop()).join('、') + '\n' : '') +
      (draftTargets.length
        ? `将【存入草稿箱】：${draftTargets.map(t => t.label).join('、')}（不公开发布）。\n`
        : '') +
      (liveTargets.length
        ? `即将【真实发布】到：${liveTargets.map(t => t.key === 'douyin' ? t.label + '（' + (douyinTarget ? douyinTarget.displayName + ' · ' : '平台账号：') + douyinName + '）' : t.label).join('、')}。\n` +
          '这会公开发布到你的账号，确定继续？'
        : '确认继续？'))
    if (!okToSend || !aliveRef.current) return

    setPublishing(true)
    for (const t of publishTargets) {
      if (!current()) break
      // 存草稿只对声明 draft 能力的平台生效（今日头条）；其余平台一律真发布
      const asDraftThis = asDraft && !!t.draft
      const blocker = publishBlocker(t)
      if (blocker) {
        updatePublication({ platform: t.key, status: 'fail', msg: blocker })
        continue
      }
      let identity: PublicationIdentity = { platform: t.key }
      let responseReceived = false
      let firstSubmission = false
      try {
        const payload = { title, body: effective(t.key), media: selectedMedia, tags, persona, draft: asDraftThis,
          ...(selectedMedia.length ? { mediaHashes: mediaReview.hashes } : {}),
          ...(t.key === 'douyin' && douyinTarget
            ? { accountId: douyinTarget.accountId, bindingGeneration: douyinTarget.bindingGeneration } : {}) }
        await withPublicationIntent(t.key, payload, async () => {
          const { request, created, lookupOnly } = await preparePublication(t.key, payload, current)
          if (readerVersion.current !== checkedReader) return
          firstSubmission = created
          identity = { platform: t.key, idempotencyKey: request.idempotencyKey, operationId: request.operationId, title }
          if (!created) {
            identity.operationId ??= pub[publicationRowKey(identity)]?.operationId
            if (lookupOnly) {
              updatePublication({ ...identity, status: 'unknown', msg: '无法确认上次提交的附件，请先核对平台结果。' })
              await refreshPublication(identity)
              return
            }
            if (request.completed) {
              updatePublication({ ...identity, status: 'ok', msg: '这份稿件已提交，正在查询结果。' })
              await refreshPublication(identity)
              return
            }
            const maySubmit = await refreshPublication(identity, true)
            if (!aliveRef.current || readerVersion.current !== checkedReader) return
            if (!maySubmit) return
          }
          if (!current()) {
            if (aliveRef.current) showToast('稿件或发布账号已变化，已停止后续提交')
            return
          }
          setPub((previous) => {
            const next = { ...previous, [publicationRowKey(identity)]: {
              ...identity, status: 'publishing' as const,
              msg: asDraftThis ? '存草稿中…可能需 1-2 分钟' : '发布中…可能需 1-2 分钟',
            } }
            delete next[publicationRowKey({ platform: t.key })]
            return next
          })
          const res = await publishNow(t.key, { ...payload, idempotencyKey: request.idempotencyKey })
          if (!aliveRef.current || readerVersion.current !== checkedReader) return
          responseReceived = true
          if (!matchesPublication(identity, res)) throw new Error('平台返回的结果与本次提交不符，请核对发布记录。')
          await persistOperationId(identity, res)
          if (!aliveRef.current || readerVersion.current !== checkedReader) return
          if (res.async && res.operationId && res.pending) {
            await pollAsyncPublish({ ...identity, operationId: res.operationId }, res)
            if (!aliveRef.current || readerVersion.current !== checkedReader) return
          } else {
            applyPublishResult(identity, res)
          }
        })
      } catch (e) {
        if (!aliveRef.current || readerVersion.current !== checkedReader) return
        if (selectedMedia.length && e instanceof ApiError && e.status === 409 && e.message.includes('媒体内容已变化')) {
          mediaReview.invalidate(e.message)
        }
        if (firstSubmission && identity.idempotencyKey && !responseReceived && e instanceof ApiError && e.status === 400) {
          try { await completePublication(identity.idempotencyKey, false) }
          catch { showToast('浏览器未能清理本次发布恢复记录。') }
        }
        const uncertain = identity.idempotencyKey && (!(e instanceof ApiError) || e.status >= 500)
        updatePublication({
          ...identity,
          status: uncertain ? 'unknown' : 'fail',
          msg: uncertain ? '平台尚未确认结果。请先查询状态，勿重复提交。'
            : e instanceof Error ? e.message : '发布失败',
        })
      }
    }
    setPublishing(false)

  }

  const updatePublication = (state: PubState) => {
    setPub(previous => ({ ...previous, [publicationRowKey(state)]: state }))
  }

  const matchesPublication = (identity: PublicationIdentity, result: PublishResult) =>
    (!result.idempotencyKey || result.idempotencyKey === identity.idempotencyKey)
    && (!result.operationId || !identity.operationId || result.operationId === identity.operationId)

  const persistOperationId = async (identity: PublicationIdentity, result: PublishResult) => {
    if (!identity.idempotencyKey || identity.operationId || !result.operationId) return
    try {
      const pending = pendingPublications().find(row => row.idempotencyKey === identity.idempotencyKey)
      if (pending) await rememberPublication(pending, result.operationId)
    } catch { showToast('本机未能保存发布编号，请展开记录并保留编号。') }
  }

  const applyPublishResult = (identity: PublicationIdentity, result: PublishResult) => {
    const publicationObservation = identity.platform === 'douyin' ? result.publicationObservation : undefined
    const awaitingPublicResult = publicationObservation && publicationObservation.status !== 'published'
    const recordPending = result.remoteSucceeded && result.localRecordState !== 'complete'
    updatePublication({
      ...identity,
      status: result.retryableBeforeSubmit && result.operationState === 'prepared' ? 'retry-ready'
        : awaitingPublicResult ? 'unknown' : recordPending ? 'record-pending' : result.ok ? 'ok'
          : publicationObservation?.status === 'published' ? 'publicly-observed' : result.pending ? 'publishing'
            : result.state === 'unknown' ? 'unknown' : 'fail',
      msg: awaitingPublicResult && publicationObservation.status === 'unknown'
        && (!result.message || result.message === '平台已返回作品记录，公开发表仍待核对。')
        ? '抖音已受理，公开状态待确认。'
        : result.ok && result.remoteSucceeded && !publicationObservation && result.receipt?.success !== false
          ? (result.receipt?.draft === true ? '已存入平台草稿箱，未公开' : '平台已受理，公开状态待确认')
            + (recordPending ? ' · 本地记录待补记' : '')
          : result.message || result.detail || '发布结果待核实，请先核对平台',
      operationId: result.operationId ?? identity.operationId,
      publicationObservation,
      operatingAccount: result.operatingAccount,
    })
    if (result.ok && !awaitingPublicResult && !recordPending && identity.idempotencyKey) {
      void completePublication(identity.idempotencyKey).catch(() => {
        if (aliveRef.current) showToast('已提交，但本机待处理记录未清除。请保留发布编号，勿重复提交。')
      })
    }
  }

  const updateSmsPrompt = (rowKey: string, update: (prompt: PublishSmsPrompt | undefined) => PublishSmsPrompt | undefined) => {
    setSmsPrompts((previous) => {
      const next = update(previous[rowKey])
      if (next === previous[rowKey]) return previous
      const prompts = { ...previous }
      if (next) prompts[rowKey] = next
      else delete prompts[rowKey]
      return prompts
    })
  }

  // Status checks always carry the operation ID, including after a page reload.
  const pollAsyncPublish = (identity: PublicationIdentity & { operationId: string }, initialResult: PublishProgress) => {
    const { platform, operationId } = identity
    const rowKey = publicationRowKey(identity)
    const existing = publishPolls.current.get(rowKey)
    if (existing) return existing.done

    const label = PLATFORMS.find(item => item.key === platform)?.label || platform
    const started = Date.now()
    let showingChallenge = false
    let inFlight: Promise<void> | undefined
    let finish!: () => void
    const done = new Promise<void>((resolve) => { finish = resolve })
    const clearSmsPrompt = () => {
      showingChallenge = false
      updateSmsPrompt(rowKey, () => undefined)
      setActiveSmsKey(current => current === rowKey ? null : current)
    }
    const accept = (result: PublishProgress) => {
      if (!matchesPublication(identity, result)) throw new Error('收到的状态与这份稿件不符，请核对发布记录。')
      applyPublishResult(identity, result)
      const { state, message } = result
      if (result.pending && (state === 'sms_required' || state === 'verifying')) {
        if (!showingChallenge) {
          setActiveSmsKey(current => current ?? rowKey)
          showingChallenge = true
        }
        updateSmsPrompt(rowKey, (current) => {
          const challengeId = result.challengeId ?? (state === 'verifying' ? current?.challengeId : undefined)
          const sameChallenge = current && current.challengeId === challengeId
          // A retry from a runner that supplies challenge IDs always has a new ID.
          if (sameChallenge && challengeId && current.state === 'verifying' && state === 'sms_required') return current
          const samePrompt = sameChallenge && current.state === state
          if (samePrompt && current.message === message) return current
          return {
            platform, name: label, state, message, operationId, challengeId,
            promptId: samePrompt ? current.promptId : Symbol(),
            code: samePrompt ? current.code : '',
            submission: samePrompt ? current.submission : undefined,
            error: samePrompt ? current.error : undefined,
          }
        })
      } else {
        clearSmsPrompt()
      }
      if (!result.pending) stop()
    }
    const check = () => {
      if (inFlight) return inFlight
      inFlight = publishStatus(platform, operationId).then((result) => {
        if (publishPolls.current.get(rowKey) === poll) accept(result)
      }).finally(() => { inFlight = undefined })
      return inFlight
    }
    const interval = setInterval(() => {
      if (Date.now() - started > 15 * 60 * 1000) {
        stop()
        clearSmsPrompt()
        updatePublication({ ...identity, status: 'unknown',
          msg: '发布结果待核实。恢复记录已保留，请先查询状态或核对平台。' })
        return
      }
      void check().catch(() => { /* 暂时无法查询，下次轮询重试 */ })
    }, 2500)
    const stop = () => {
      clearInterval(interval)
      publishPolls.current.delete(rowKey)
      finish()
    }
    const poll = { done, check, stop }
    publishPolls.current.set(rowKey, poll)
    accept(initialResult)
    return done
  }

  const refreshPublication = async (identity: PublicationIdentity, confirmedRetry = false, refreshWork = false, recovering = false) => {
    const rowKey = publicationRowKey(identity)
    const refreshing = refreshingPublications.current
    if (refreshing.has(rowKey)) return
    const token = Symbol()
    refreshing.set(rowKey, token)
    const isCurrent = () => aliveRef.current && refreshing.get(rowKey) === token
    try {
      const activePoll = publishPolls.current.get(rowKey)
      if (activePoll) {
        await activePoll.check()
        return
      }
      const result = await (refreshWork
        ? publishStatus(identity.platform, identity.operationId, identity.idempotencyKey, true)
        : publishStatus(identity.platform, identity.operationId, identity.idempotencyKey))
      if (!isCurrent()) return
      if (!matchesPublication(identity, result)) throw new Error('收到的状态与这份稿件不符，请核对发布记录。')
      await persistOperationId(identity, result)
      if (!isCurrent()) return
      if (confirmedRetry && result.retryableBeforeSubmit === true
          && result.operationState === 'prepared' && result.pending === false
          && identity.idempotencyKey && result.idempotencyKey === identity.idempotencyKey
          && result.operationId && !result.remoteSucceeded && !result.ok
          && !Object.keys(result.receipt || {}).length) {
        applyPublishResult(identity, result)
        return true
      }
      if (result.pending && result.operationId) {
        void pollAsyncPublish({ ...identity, operationId: result.operationId }, result)
      } else {
        applyPublishResult(identity, result)
      }
    } catch (error) {
      if (!isCurrent()) return
      if (confirmedRetry && identity.idempotencyKey && !identity.operationId
          && !publishPolls.current.has(rowKey) && error instanceof ApiError
          && error.status === 404 && error.message === '发布操作不存在') return true
      if (recovering) {
        updatePublication({ ...identity, status: 'unknown', msg: '上次发布结果待核实，请先查询状态，勿重复提交。' })
      }
      showToast(error instanceof Error ? error.message : '查询失败')
    } finally {
      if (refreshing.get(rowKey) === token) refreshing.delete(rowKey)
    }
  }

  const repairPublication = async (identity: PublicationIdentity & { operationId: string }) => {
    const version = readerVersion.current
    try {
      const result = await retryPublishRecord(identity.platform, identity.operationId)
      if (aliveRef.current && version === readerVersion.current && matchesPublication(identity, result)) applyPublishResult(identity,
        result)
    } catch (error) { if (aliveRef.current && version === readerVersion.current) showToast(error instanceof Error ? error.message : '补记失败') }
  }

  useEffect(() => {
    const version = readerVersion.current
    async function recover() {
      await Promise.all(pendingForReader(reader).map((pending) => {
        const { platform, idempotencyKey, operationId } = pending
        const identity = { platform, idempotencyKey, operationId, title: pendingPublicationTitle(pending) }
        return refreshPublication(identity, false, false, true)
      }))
    }
    void recover().catch((error) => {
      if (aliveRef.current && version === readerVersion.current) showToast(error instanceof Error ? error.message : '发布恢复记录无法读取')
    })
    const polls = publishPolls.current
    const refreshing = refreshingPublications.current
    return () => {
      readerVersion.current = version + 1
      polls.forEach(poll => poll.stop())
      refreshing.clear()
    }
    // Re-read the persisted requests only when the selected account or binding changes.
  }, [reader])

  const submitPubSms = async () => {
    if (!activeSmsKey || !pubSms || pubSms.state !== 'sms_required' || pubSms.submission) return
    const rowKey = activeSmsKey
    const { platform, code, operationId, challengeId, promptId } = pubSms
    if (code.length < 4) { showToast('验证码应为 4-8 位数字'); return }
    const submission = Symbol()
    updateSmsPrompt(rowKey, current => current?.promptId === promptId ? { ...current, submission, error: undefined } : current)
    try {
      await submitPublishSms(platform, code, operationId, challengeId)
      if (!aliveRef.current) return
      updateSmsPrompt(rowKey, current => current?.submission === submission
        ? { ...current, state: 'verifying', message: '正在验证验证码…', code: '', promptId: Symbol(), submission: undefined }
        : current)
    } catch (error) {
      if (!aliveRef.current) return
      updateSmsPrompt(rowKey, current => current?.submission === submission
        ? { ...current, error: error instanceof Error ? error.message : '提交失败', submission: undefined }
        : current)
    }
  }

  const copyFor = async (key: string) => {
    const text = (title ? title + '\n\n' : '') + effective(key)
    const version = publishDraftVersion.current
    const current = () => aliveRef.current && version === publishDraftVersion.current
    try {
      await navigator.clipboard.writeText(text)
      if (!current()) return
      setCopied(key)
      setTimeout(() => setCopied(previous => previous === key ? '' : previous), 1400)
    } catch {
      if (current()) showToast('复制失败，请选中文案手动复制')
    }
  }
  const addToCalendar = async (key: string) => {
    if (empty) return
    // 用本地日期（日历页按本地渲染）：toISOString 是 UTC，东八区 0-8 点会落到「昨天」
    const d = new Date()
    const date = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
    const accountId = key === 'douyin' ? savedDouyinTarget?.accountId : undefined
    try {
      await createSchedule({
        title: title.trim() || effective(key).slice(0, 20), date,
        platform: PLATFORMS.find(p => p.key === key)?.label || '', time: '', status: 'draft', note: effective(key),
        ...(accountId ? { accountId } : {}),
      })
      showToast('已存为草稿并加入今天的日历')
    } catch (error) {
      showToast(error instanceof Error ? error.message : '无法保存日历草稿，请重试')
    }
  }

  const restorePublicationDraft = async (state: PubState) => {
    try {
      const pending = pendingPublications().find(row =>
        row.idempotencyKey === state.idempotencyKey && row.platform === state.platform)
      const draft = pending && pendingPublicationDraft(pending)
      if (!draft || !pending) {
        showToast('无法恢复原稿，请保留原发布记录')
        return
      }
      if (draft.persona !== persona) {
        showToast('请先切回原稿使用的画像，再恢复发布草稿')
        return
      }
      if (draft.accountId && (activeAccount !== draft.accountId ||
        !douyinAccounts.some(account => account.accountId === draft.accountId && account.bindingGeneration === draft.bindingGeneration))) {
        showToast('请切换到原账号并核对绑定，再恢复原稿')
        return
      }
      if (draft.media.length) {
        if (!draft.mediaHashes) {
          showToast('无法核对原附件，请查回上次提交结果，重新选择素材后再审阅。')
          return
        }
        const version = publishDraftVersion.current
        try { await reviewMedia(draft.media, draft.mediaHashes) }
        catch { showToast('上次提交的素材已变化或不可用，保留当前稿件。'); return }
        if (publishDraftVersion.current !== version || !aliveRef.current || !editor.current()) return
      }
      if (!window.confirm('恢复原稿会替换当前发布草稿。继续吗？')) return
      setTitle(draft.title)
      setBody(draft.accountId ? '' : draft.body)
      setSelectedMedia(draft.media)
      setTags(draft.tags)
      if (!draft.accountId) setOverrides((previous) => {
        const next = { ...previous }
        delete next[pending.platform]
        return next
      })
      if (pending.platform === 'douyin' && draft.accountId && draft.bindingGeneration !== undefined) {
        const restored = JSON.stringify(['automated', persona, 'douyin', draft.accountId, draft.bindingGeneration])
        editor.update('accountCopies', {})(old => ({ ...old, [restored]: { body: draft.body } }))
      }
      setPlatforms([pending.platform])
      setAsDraft(draft.draft)
      setSavedDouyinTarget(draft.accountId && draft.bindingGeneration !== undefined
        ? { accountId: draft.accountId, bindingGeneration: draft.bindingGeneration } : null)
      showToast('已恢复原稿。确认上次未发出后再提交。')
    } catch {
      showToast('无法读取原稿，请保留原发布记录')
    }
  }

  const queryPublicationWork = async (state: PubState, refreshWork: boolean) => {
    if (refreshWork && state.operatingAccount) {
      const { accountId, bindingGeneration } = state.operatingAccount
      const original = douyinAccounts.find(account => account.accountId === accountId)
      if (!original?.bound || original.bindingGeneration !== bindingGeneration) {
        showToast('发布账号已换绑或暂不可用，已保留上次提交结果')
        return
      }
      if (activeAccount !== accountId) {
        showToast('请切回原发布经营账号核对')
        return
      }
    }
    if (aliveRef.current) await refreshPublication(state, false, refreshWork)
  }

  const publicationRows = Object.values(pub)
  const renderPublicationStatus = (ps: PubState) => {
    const rowKey = publicationRowKey(ps)
    const prompt = smsPrompts[rowKey]
    const needsDouyinVerification = ps.platform === 'douyin' && ps.status === 'unknown'
    const reference = ps.operationId || ps.idempotencyKey
    return (
      <div key={rowKey} className={`pv-pubstate ${ps.status}`} style={{ flexWrap: 'wrap', overflowWrap: 'anywhere' }}
        role={ps.status === 'unknown' || ps.status === 'publicly-observed' || ps.status === 'record-pending' || ps.status === 'retry-ready' ? 'status' : undefined}>
        {ps.title && <strong>{ps.title}</strong>}
        {ps.status === 'publishing' && <span className="live-pulse" />}
        <span className="pc-result-text">{ps.msg}</span>
        {ps.status === 'retry-ready' && <>
          <small>尚未发送，请恢复原稿并核对账号后再提交。</small>
          {ps.idempotencyKey && <button type="button" className="btn btn-sm" disabled={checking || publishing}
            onClick={() => restorePublicationDraft(ps)}>恢复原稿</button>}
        </>}
        {ps.publicationObservation && <small>
          抖音 · {PUBLICATION_STATUS_LABELS[ps.publicationObservation.status]}
        </small>}
        {ps.operatingAccount ? <small>
          经营账号 {douyinAccounts.find(account => account.accountId === ps.operatingAccount?.accountId)?.displayName
            || '原账号'}
        </small> : ps.platform === 'douyin' && ps.publicationObservation && <small>原平台登录账号</small>}
        {reference && <details><summary>{ps.operationId ? '发布编号' : '待确认编号'}</summary><code>{reference}</code></details>}
        {(ps.operationId || (ps.idempotencyKey && ps.status === 'unknown')) && <button className="btn btn-sm"
          title={needsDouyinVerification ? '只读查询抖音原作品状态' : undefined}
          disabled={!!ps.operatingAccount && (checking || publishing)}
          onClick={() => void queryPublicationWork(ps, needsDouyinVerification)}>
          {needsDouyinVerification ? (ps.operatingAccount ? '查询原账号作品' : '查询发布记录') : '查询状态'}
        </button>}
        {prompt && <button className="btn btn-sm" onClick={() => setActiveSmsKey(rowKey)}>
          {prompt.state === 'verifying' ? '查看短信验证' : '输入短信验证码'}
        </button>}
        {ps.publicationObservation && /^[0-9]{1,40}$/.test(ps.publicationObservation.workId) &&
          <a className="btn btn-sm" href={`https://www.douyin.com/video/${ps.publicationObservation.workId}`}
            target="_blank" rel="noopener noreferrer">打开抖音作品链接</a>}
        {needsDouyinVerification && <a className="btn btn-sm" href="https://creator.douyin.com/"
          target="_blank" rel="noopener noreferrer">前往抖音创作者中心核对</a>}
        {ps.status === 'record-pending' && ps.operationId && <button className="btn btn-sm"
          onClick={() => void repairPublication({ ...ps, operationId: ps.operationId! })}>仅补记本地记录</button>}
      </div>
    )
  }

  // 已选平台里支持存草稿的（目前只有今日头条）——没有就不显示开关，避免误导
  const draftCapable = PLATFORMS.filter(p => platforms.includes(p.key) && p.draft)

  if (draftScope && draftScope!==reviewScope) return <p role="status">请核对发布账号和绑定，原稿已保留。</p>
  return (
    <div className="publish-page pc-automatic">
      <section className="publish-editor" id="pc-composer" tabIndex={-1} aria-label="编辑母版">
        <EditorHeading />
        {editor.error && <p role="alert">{editor.error}</p>}
        {editor.conflict && <section role="alert" style={{ overflowWrap: 'anywhere' }}>
          <p>另一窗口也修改了这份草稿。本页修改已暂存，选择要保留的版本。</p>
          <details><summary>查看另一版本 · {editor.conflict.title || '未命名'}</summary>
            <p style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{editor.conflict.body}</p>
            <p>{editor.conflict.tags}</p>
          </details>
          <button type="button" className="btn btn-sm" onClick={() => editor.resolve(false)}>载入另一版本</button>
          <button type="button" className="btn btn-sm" onClick={() => editor.resolve(true)}>保留本页版本</button>
        </section>}
        <div className="pc-line"><h2>稿件内容</h2>{!editor.error && !editor.conflict && <small>自动暂存于本机</small>}</div>
        <div className="pc-paper">

          <label className="pc-hidden-label" htmlFor="publish-title">标题</label>
          <input id="publish-title" className="field" value={title} placeholder="标题（部分平台需要）"
            onChange={e => setTitle(e.target.value)} />
          <label className="pc-hidden-label" htmlFor="publish-body">正文（母版）</label>
          <textarea id="publish-body" className="field" rows={6} value={body}
            placeholder="输入文案，可按平台预览或使用 AI 改写…"
            onChange={e => setBody(e.target.value)} />

          <label className="pc-hidden-label" htmlFor="publish-tags">话题标签 <span style={{ color: 'var(--text-secondary)', fontWeight: 400, fontSize: 12 }}>（逗号分隔，如「AI,职场,干货」；小红书会用 # 联想真正绑定话题）</span></label>
          <input id="publish-tags" className="field" value={tags} placeholder="添加话题，用逗号分隔"
            onChange={e => setTags(e.target.value)} />

        </div>
        <TargetPicker options={PLATFORMS} selected={platforms} toggle={(key) => {
          if (!platforms.includes(key)) view.choose(key)
          toggle(key)
        }} />
        {platforms.includes('douyin') && !douyin?.supported && <p role="status">
          {douyin ? douyin.note || '当前未安装抖音适配器。' : '尚未确认抖音发布能力。'}
          <a href="#/publish/manual">转到人工审核发布</a>
        </p>}
        {douyin?.supported && platforms.includes('douyin') && (douyinAccounts.length > 0 || douyinId || douyinDirectoryError) && <div className="field-label">
          {douyinAccounts.length > 5 && <label>搜索抖音账号 <input className="field" type="search" value={douyinSearch}
            placeholder="账号名称或编号" onChange={event => setDouyinSearch(event.target.value)} /></label>}
          <label>抖音发布账号
            <select className="field" value={savedDouyinTarget === undefined ? 'unresolved' : douyinId} disabled={checking || publishing} onChange={(event) => {
              const account = douyinAccounts.find(row => row.accountId === event.target.value)
              setSavedDouyinTarget(account ? { accountId: account.accountId, bindingGeneration: account.bindingGeneration } : null)
            }}>
              {savedDouyinTarget === undefined && <option value="unresolved" disabled>请选择发布账号</option>}
              <option value="">原平台登录账号</option>
              {douyinId && !douyinTarget && <option value={douyinId} disabled>原经营账号暂不可用</option>}
              {matchingDouyinAccounts.map(account => <option key={account.accountId} value={account.accountId}>
                {account.displayName}
                {douyinAccounts.some(other => other !== account && other.displayName === account.displayName)
                  && ' · 账号 ' + (douyinAccounts.indexOf(account) + 1)}
              </option>)}
            </select>
          </label>
          {!targetVisible && !bindingChanged && douyinTarget && <button type="button" className="btn btn-sm"
            disabled={checking || publishing} onClick={async () => {
              try {
                await request('/api/operating-accounts/' + encodeURIComponent(douyinId) + '/select', { method: 'POST' })
              } catch { showToast('切换失败，请核对原账号') }
            }}>切换到此账号</button>}
          {bindingChanged && douyinTarget && <button type="button" className="btn btn-sm" disabled={checking || publishing}
            onClick={() => setSavedDouyinTarget({ accountId: douyinTarget.accountId, bindingGeneration: douyinTarget.bindingGeneration })}>
            确认当前绑定
          </button>}
          {douyinId && <span role="status">{douyinTargetBlocker || '提交前将核验此账号的授权和登录状态'}</span>}
        </div>}
        {draftCapable.length > 0 && (
          <label className="draft-toggle">
            <input type="checkbox" checked={asDraft} onChange={e => setAsDraft(e.target.checked)} />
            <span>{draftCapable.map(p => p.label).join('、')}仅存草稿，不公开
              {publishTargets.some(t => !t.draft && t.key !== 'wechat-oa') && '。其他可发布平台仍会公开提交'}</span>
          </label>
        )}

        <section className="pc-assets">
          <div className="pc-line"><h2>媒体附件 · 已选 {selectedMedia.length} 个</h2>
            <button type="button" className="btn btn-sm" aria-expanded={showPicker} onClick={() => setShowPicker(v => !v)}>
              {showPicker ? '收起' : '选择媒体'}
            </button>
          </div>
          <div className="pc-buttons">
            {selectedMedia.map((path, index) => (
              <button key={path} className="media-chip" onClick={() => toggleMedia(path)} title="点击移除"
                aria-label={'移除素材 ' + path.split('/').pop()}>
                {mediaReview.hashes && !VIDEO_RE.test(path)
                  ? <img src={publicationPreviewUrl(path, mediaReview.hashes[index])} alt="" /> : <span className="media-vid">{index + 1}</span>}
                <span className="media-x">×</span>
              </button>
            ))}
          </div>
          {selectedMedia.length > 0 && <div className="pc-files">
            {mediaReview.error ? <p role="alert">{mediaReview.error}</p> : !mediaReview.hashes ?
              <p role="status">正在核对附件内容…</p> :
              selectedMedia.map((path, index) => {
                const digest = mediaReview.hashes![index]
                const src = publicationPreviewUrl(path, digest)
                return <div key={path}>
                  <a href={src} target="_blank" rel="noreferrer">核对附件 {index + 1} · {path.split('/').pop()}</a>
                  {VIDEO_RE.test(path) && <video controls preload="metadata" src={src} style={{ width:'100%', maxHeight:240 }} />}
                </div>
              })}
            <button type="button" className="btn btn-sm" disabled={publishing || checking} onClick={mediaReview.refresh}>
              重新核对素材
            </button>
          </div>}
          {showPicker && <PublishMediaPicker files={mediaFiles} selected={selectedMedia} onToggle={toggleMedia} />}

          <details className="pc-rehearse">
            <summary>平台附件和话题规则</summary>
            <p>小红书、抖音、快手、视频号和 B 站需要素材。抖音、视频号和 B 站需要视频。今日头条会在正文中插图，知乎和掘金仅发送正文。小红书会用话题标签匹配平台话题。</p>
          </details>
        </section>
        <PreviewJump automatic />
        <div className="publish-actions">
          {adapting ? (
            <button className="btn btn-sm" onClick={adaptation.stop}><IconStop size={13} /> 停止生成</button>
          ) : (
            <button className="btn btn-sm" disabled={empty || platforms.length === 0 || !adaptation.ready || !!editor.error || !!editor.conflict} onClick={adapt}>
              <IconSkills size={14} /> {adaptation.transferred ? '新稿单独适配' : adaptation.ticket ? '重新适配各平台' : '一键适配各平台'}
            </button>
          )}
          <button className="btn btn-sm" disabled={empty || !canCheck || checking || adapting} onClick={check}>
            <IconCheck size={14} /> {checking ? '预检中…' : checkResult ? '查回原预检' : '发布前预检'}
          </button>
          <button className="btn btn-sm" disabled={empty} onClick={() => addToCalendar(view.active?.key || 'xiaohongshu')}>
            <IconCalendar size={14} /> 存草稿并排期
          </button>
          <button className="btn btn-sm btn-ghost" disabled={empty || adapting}
            onClick={() => {
              setTitle('')
              setBody('')
              setTags('')
              setOverrides({})
              if (namedCopy) editor.update('accountCopies', {})((old) => { const copies = { ...old }; delete copies[namedCopy]; return copies })
              setCheckResult('')
              setPub(previous => Object.fromEntries(Object.entries(previous).filter(([, row]) => row.idempotencyKey)))
              showToast('已清空')
            }}>
            <IconTrash size={13} /> 清空
          </button>
        </div>
        {adaptation.notice && <div className="panel" role="status">
          <p>{adaptation.notice}</p>
          {adaptation.ticket && <details><summary>排版记录</summary><code>{adaptation.ticket.turnId}</code></details>}
          {(adapting || adaptation.phase === 'unknown') && <button className="btn btn-sm" type="button"
            onClick={adaptation.lookup}>查回原排版</button>}
          {adaptation.review && adaptation.ticket && <ChatReceipt key={adaptation.ticket.turnId} review
            session={adaptation.ticket.sessionId} turn={adaptation.ticket.turnId} onReviewed={adaptation.lookup}/>}
          {adaptation.ticket?.reviews?.map((item, index)=><details key={item.turnId}>
            <summary>第 {index + 1} 次交接 · 待确认是否停止</summary>
            <ChatReceipt review session={item.sessionId} turn={item.turnId}/>
          </details>)}
          {adaptation.text && <details>
            <summary>查看候选稿</summary>
            <p style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{adaptation.text}</p>
            <button type="button" className="btn btn-sm" onClick={adaptation.apply}>采用候选稿</button>
          </details>}
        </div>}

        {checkResult && (
          <div className="panel" style={{ marginTop: 14 }}>
            <div className="panel-title"><IconCheck size={14} /> 发布前预检</div>
            <div className="skill-body-md" dangerouslySetInnerHTML={{ __html: renderMarkdown(linkifyOutputs(checkResult)) }} />
          </div>
        )}
      </section>

      <section className="publish-previews" id="pc-versions" tabIndex={-1} aria-label="平台预览与提交">
        {!!publicationRows.length && <section ref={resultsPanel} tabIndex={-1} className="pc-existing" aria-label="提交记录">
          <h2>提交记录 · {publicationRows.length}</h2>
          {publicationRows.map(row => <div key={publicationRowKey(row)} className="pc-result-row">
            <strong>{PLATFORMS.find(p => p.key === row.platform)?.label ?? row.platform}</strong>
            {renderPublicationStatus(row)}
          </div>)}
        </section>}
        <PreviewHeading view={view}>
          已选 {view.targets.length} 个平台
        </PreviewHeading>
        {platforms.length === 0 && <div className="dash-empty">选择至少一个平台查看预览</div>}
        {view.targets.filter(p => p === view.active).map((p) => {
          if (p.key === 'douyin' && !targetVisible) return <p key={p.key} role="status">{douyinTargetBlocker}，核对后可编辑本账号版本。</p>
          const text = effective(p.key)
          const over = text.length > p.bodyLimit
          const titleOver = p.titleLimit != null && title.length > p.titleLimit
          const scope = p.key === 'douyin' && namedCopy ? namedCopy : p.key
          const isEdit = editing === scope
          const publishable = canSubmit(p.key)
          const logged = loginOf(p.key)
          return (
            <div key={p.key} className={`card pv-card pv-${p.key}`}>
              <div className="pv-head">
                <span className="pv-plat">
                  {p.label}
                  {(p.key === 'douyin' && namedCopy ? namedVersion : overrides[p.key] != null) && <span className="pv-badge">独立版本</span>}
                  {p.key === 'douyin' && savedDouyinTarget
                    ? <span className="pv-badge">{douyinTarget?.displayName ?? '原账号不可用'}{bindingChanged && ' · 请重新确认账号'}</span>
                    : publishable && (logged
                      ? <span className="pv-badge pv-badge-ok">已登录</span>
                      : <span className="pv-badge">尚无登录记录</span>)}
                </span>
                <span className={`pv-count ${over ? 'over' : ''}`}>{text.length}/{p.bodyLimit}</span>
              </div>
              <div className="pv-body">
                {!isEdit && !title && !text ? <EmptyPreview platform={p.label} limit={p.bodyLimit} /> : <>
                  {p.titleLimit != null && (
                    <div className={`pv-title ${titleOver ? 'over' : ''}`}>{title || <span className="pv-ph">标题…</span>}</div>
                  )}
                  {isEdit
                    ? <textarea className="field" aria-label={p.label + '正文'} style={{ minHeight: 120 }} value={text} autoFocus
                      onChange={(event) => {
                        const value = event.target.value
                        if (p.key === 'douyin' && namedCopy) editor.update('accountCopies', {})(old => ({ ...old, [namedCopy]: { body: value } }))
                        else setOverrides(o => ({ ...o, [p.key]: value }))
                      }} />
                    : <div className="pv-text">{text || <span className="pv-ph">正文预览…</span>}</div>}
                </>}
              </div>
              <div className="pv-foot">
                <span className="pv-hint">{p.hint}{over ? ' · 已超字数' : ''}</span>
                <div className="pc-buttons">
                  <button className="pv-copy" onClick={() => setEditing(isEdit ? null : scope)}>
                    <IconEdit size={13} />{isEdit ? '完成' : '编辑'}
                  </button>
                  <button className="pv-copy" onClick={() => copyFor(p.key)}>
                    {copied === p.key ? <IconCheck size={13} /> : <IconCopy size={13} />}{copied === p.key ? '已复制' : '复制'}
                  </button>
                </div>
              </div>
            </div>
          )
        })}
        {!!publishTargets.length && <section className="pc-delivery">
          <div className="pc-line"><h2>{batch ? '批量提交' : '本次提交'}</h2><small>可提交 {readyTargets.length} / {publishTargets.length}</small></div>
          {targetOptions.length > 1 && <label className="pc-confirm">
            <input type="checkbox" checked={batch} disabled={checking || publishing}
              onChange={event => setBatchReview(event.target.checked ? selectionKey : '')} />
            批量提交已选的 {targetOptions.length} 个平台，跳过不符合条件的账号
          </label>}
          <ul className="pc-submit-list">{publishTargets.map((target) => {
            const blocker = publishBlocker(target)
            const draft = target.key === 'wechat-oa' || (target.draft && asDraft)
            return <li key={target.key}>
              <span>{target.label} · {target.key === 'douyin' && savedDouyinTarget ? douyinTarget?.displayName ?? '原账号不可用' : '平台登录账号'}</span>
              <span className={blocker ? 'pc-blocked' : draft ? '' : 'pc-live'}>{blocker || (draft ? '存入平台草稿箱' : '真实发布')}</span>
            </li>
          })}</ul>
          {publishTargets.some(t => t.key !== 'douyin') && <p className="pv-hint">按经营账号交接请用<a href="#/publish/manual">人工审核发布</a>，指定公众号存稿请到<a href="#/manuscripts">稿件工作室</a>。</p>}
          {publishTargets.some(t => !loginOf(t.key)) && <a href="#/accounts" className="pc-link">到账号页核验登录 ↗</a>}
          <button className="btn btn-sm btn-primary" disabled={empty || publishing || checking || !canCheck || !canPublish || !!editor.error || !!editor.conflict}
            title={canPublish ? '核对后提交到已选平台' : '请选择已登录且符合媒体要求的平台'}
            onClick={publishAll}>
            <IconPublish size={14} /> {publishing ? '提交中…' : checking ? '核对中…'
              : readyTargets.length && readyTargets.every(t => t.key === 'wechat-oa' || (asDraft && t.draft))
                ? '确认存入草稿箱' : '核对并发布'}
          </button>
        </section>}
      </section>

      {toast && <div className="toast" role="status">{toast}</div>}

      {activeSmsKey && pubSms && (
        <dialog className="pc-sms" ref={smsDialog} aria-labelledby="pc-code-title" onCancel={() => setActiveSmsKey(null)}
          onClick={(e) => { if (e.target === e.currentTarget) setActiveSmsKey(null) }}>
          <div>
            <h3 id="pc-code-title">发布验证 · {pubSms.name}</h3>
            <small>{pub[activeSmsKey]?.title}</small>
            <p style={{ fontSize: 13, color: pubSms.error || /错误|过期|失败|重新|未完成|不正确|失效/.test(pubSms.message || '') ? 'var(--red)' : 'var(--text-secondary)' }}>
              {pubSms.error || pubSms.message || '平台风控要求短信验证，验证码已发到你手机，请输入：'}
            </p>
            {pubSms.state === 'verifying' ? (
              <>
                <div className="dash-empty" style={{ padding: 16 }}>正在验证验证码…</div>
                <button className="btn btn-sm btn-ghost" onClick={() => setActiveSmsKey(null)}>关闭</button>
              </>
            ) : (
              <>
                <input className="publish-sms-code sm-field" aria-label="短信验证码" autoComplete="one-time-code" inputMode="numeric" autoFocus disabled={Boolean(pubSms.submission)}
                  placeholder="请输入手机收到的验证码" value={pubSms.code}
                  onChange={(e) => {
                    const code = e.target.value.replace(/\D/g, '').slice(0, 8)
                    updateSmsPrompt(activeSmsKey, current => current?.promptId === pubSms.promptId
                      ? { ...current, code, error: undefined } : current)
                  }}
                  onKeyDown={(e) => { if (e.key === 'Enter' && !e.repeat) void submitPubSms() }}
                  style={{ width: '100%', boxSizing: 'border-box', textAlign: 'center',
                    letterSpacing: 6, fontSize: 20, padding: '10px 12px', margin: '4px 0 10px',
                    border: '1px solid var(--border)', borderRadius: 8 }} />
                <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end' }}>
                  <button className="btn btn-sm btn-ghost" onClick={() => setActiveSmsKey(null)}>关闭</button>
                  <button className="btn btn-sm btn-primary" disabled={Boolean(pubSms.submission)} onClick={submitPubSms}>
                    {pubSms.submission ? '提交中…' : '提交验证码'}
                  </button>
                </div>
              </>
            )}
          </div>
        </dialog>
      )}
    </div>
  )
}
