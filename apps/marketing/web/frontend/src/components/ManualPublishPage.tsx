// Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
import ChatReceipt from './ChatReceipt'
import { useEffect, useEffectEvent, useRef, useState } from 'react'
import { importMediaBatch } from '../lib/importMedia'
import { chatScope } from '../lib/store'
import { onAccountBindingChange, onAccountSelectionChange, publicationPreviewUrl, exportManualPackage, fetchPublishMedia, mediaUrl, recordManualPublication, request, saveManualPublishDraft } from '../lib/api'
import type { OutputNode, ScheduleItem } from '../lib/api'
import { usePublishAdaptation } from '../lib/usePublishAdaptation'
import { usePublishDraft } from '../lib/usePublishDraft'
import type { PublishDraft } from '../lib/store'
import { renderMarkdown } from '../lib/sanitize'
import { linkifyOutputs } from '../lib/linkifyOutputs'
import { reviewResults, IncompleteReview } from '../lib/reviewResults'
import { usePublicationMedia } from '../lib/publicationMedia'
import { usePublishReview } from '../lib/usePublishReview'
import PublishMediaPicker from './PublishMediaPicker'
import { IconCalendar, IconCheck, IconCopy, IconEdit, IconImage, IconPlus, IconSkills, IconStop, IconTrash } from './icons'

import { EditorHeading, EmptyPreview, PreviewHeading, PreviewJump, TargetPicker } from './PublicationComposer'
import { usePreviewTarget } from '../lib/usePreviewTarget'
import { accountLabel, accountPrefix } from './workspaceNavigation'

const PLATFORMS = [
  { key: 'xiaohongshu', label: '小红书', titleLimit: 20, bodyLimit: 1000, url: 'https://creator.xiaohongshu.com/publish/publish?source=official', hint: '在官方创作平台选择图文或视频，核对封面与话题。' },
  { key: 'douyin', label: '抖音', titleLimit: 55, bodyLimit: 55, url: 'https://creator.douyin.com/', hint: '进入官方创作者中心，选择发布体裁并上传素材。' },
  { key: 'kuaishou', label: '快手', titleLimit: 30, bodyLimit: 1000, url: 'https://cp.kuaishou.com/article/publish/video', hint: '在官方发布页核对描述、封面与素材。' },
  { key: 'weixin-channels', label: '视频号', titleLimit: 0, bodyLimit: 1000, url: 'https://channels.weixin.qq.com/platform/post/create', hint: '在视频号助手登录，上传视频并检查预览。' },
  { key: 'zhihu', label: '知乎', titleLimit: 0, bodyLimit: 5000, url: 'https://zhuanlan.zhihu.com/write', hint: '打开官方文章编辑器，粘贴正文后检查排版。' },
  { key: 'juejin', label: '掘金', titleLimit: 100, bodyLimit: 20000, url: 'https://juejin.cn/editor/drafts/new?v=2', hint: '在官方编辑器粘贴 Markdown，选择分类与标签，检查摘要后发布。' },
  { key: 'toutiao', label: '今日头条', titleLimit: 30, bodyLimit: 10000, url: 'https://mp.toutiao.com/profile_v4/graphic/publish', hint: '在头条号后台检查图文、封面和话题，再亲自保存或发布。' },
  { key: 'twitter-x', label: '推特 X', titleLimit: 0, bodyLimit: 280, url: 'https://x.com/compose/post', hint: '将标题与正文合并到官方发帖框，按平台计数检查长度后亲自发布。' },
  { key: 'bilibili', label: 'B站', titleLimit: 80, bodyLimit: 2000, url: 'https://member.bilibili.com/', hint: '进入官方创作中心投稿，核对分区、简介和封面。' },
  { key: 'wechat-oa', label: '公众号', titleLimit: 64, bodyLimit: 20000, url: 'https://mp.weixin.qq.com/', hint: '在官方后台新建草稿，上传图片并检查手机版预览。' },
]

function today() {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

type Account = { accountId: string; platform: string; displayName: string; bindingGeneration: number }

function confirmedAccount(accounts: Account[], id?: string | null) {
  if (!id) return
  const matches = accounts.filter(row => row.accountId === id)
  if (matches.length !== 1) return
  const [account] = matches
  if (Number.isSafeInteger(account.bindingGeneration) && account.bindingGeneration >= 0 &&
      PLATFORMS.some(item => item.key === account.platform)) return account
}

function manualGeneration(draft: PublishDraft, key: string, accounts: Account[]) {
  const id = draft.manualAccounts?.[key]
  const account = confirmedAccount(accounts, id)
  if (!account || account.platform !== key) return
  const source = draft.manualDraftSource
  // Calendar records predating binding metadata belong to generation zero
  // (the server's _schedule_generation rule). A loose account ID has no such contract.
  if (source?.platform === key && source.accountId === id) {
    return (source.bindingGeneration ?? 0) === account.bindingGeneration ? account.bindingGeneration : undefined
  }
  const binding = draft.manualBindings?.[key]
  if (binding?.accountId === account.accountId && binding.bindingGeneration === account.bindingGeneration) {
    return account.bindingGeneration
  }
}

type ManualProps = { draftScope?:string; persona: string; outputsUnavailable?: boolean; recoveredDraft?: ScheduleItem }

export default function ManualPublishPage(props: ManualProps) {
  const [temporary, setTemporary] = useState(false)
  return <ManualEditor key={temporary ? 'temporary' : 'manual'} {...props}
    recoveredDraft={temporary ? undefined : props.recoveredDraft}
    temporary={temporary} leave={() => setTemporary(true)} />
}

function ManualEditor({ draftScope, persona, outputsUnavailable = false, recoveredDraft, temporary, leave }:
  ManualProps & { temporary: boolean; leave: () => void }) {
  const [initial] = useState<PublishDraft | undefined>(() => {
    const media = recoveredDraft?.manualDraft
    if (!recoveredDraft || !media || !recoveredDraft.manualDraftKey) return undefined
    const accountId = recoveredDraft.accountId || ''
    if (draftScope && !accountId && draftScope !== 'local') return undefined
    return { title: recoveredDraft.title, body: recoveredDraft.note, platforms: [media.platform], overrides: {},
      tags: media.tags, manualMedia: media.media, manualAccounts: { [media.platform]: accountId },
      manualDraftSource: { id: recoveredDraft.id, revision: recoveredDraft.manualDraftKey, platform: media.platform, accountId,
        bindingGeneration: accountId ? recoveredDraft.bindingGeneration ?? 0 : undefined } }
  })
  const editor = usePublishDraft(initial, temporary ? 'temporary' : 'manual', draftScope)
  const { title, body, platforms, overrides, tags } = editor.draft
  const view = usePreviewTarget(PLATFORMS, platforms)
  const setTitle = editor.update('title')
  const setBody = editor.update('body')
  const setPlatforms = editor.update('platforms')
  const setOverrides = editor.update('overrides')
  const setTags = editor.update('tags')
  const [mediaFiles, setMediaFiles] = useState<OutputNode[]>([])
  const selectedMedia = editor.draft.manualMedia ?? []
  const setSelectedMedia = editor.update('manualMedia', [])
  const [showPicker, setShowPicker] = useState(false)
  const [importing, setImporting] = useState(false)
  const [editing, setEditing] = useState<string | null>(null)
  const [reviewed, setReviewed] = useState<Record<string, { snapshot: string; operationId: string; mediaHashes?: string[] }>>({})
  const scopeEpoch = useRef(0)
  const [links, setLinks] = useState<Record<string, string>>({})
  const [accounts, setAccounts] = useState<Account[]>([])
  const [activeAccount, setActiveAccount] = useState<string | null>()
  const currentAccountRow = confirmedAccount(accounts, activeAccount)
  const importScope = chatScope(activeAccount === null ? '' : currentAccountRow?.accountId, currentAccountRow?.bindingGeneration)
  const [switching, setSwitching] = useState(false)
  const [packages, setPackages] = useState<Record<string, string>>({})
  const receiptAccounts = editor.draft.manualAccounts ?? {}
  const setAccountCopies = editor.update('accountCopies', {})
  const setReceiptAccounts = editor.update('manualAccounts', {})
  const [accountSearch, setAccountSearch] = useState<Record<string, string>>({})
  const [directoryError, setDirectoryError] = useState(false)
  const [directoryAttempt, setDirectoryAttempt] = useState(0)
  const [recorded, setRecorded] = useState<Record<string, string>>({})
  const [copied, setCopied] = useState('')
  const [toast, setToast] = useState('')
  const draftSource = editor.draft.manualDraftSource
  const matchingOrigin = (key: string) => draftSource?.platform === key && draftSource.accountId === (receiptAccounts[key] || '')
    ? draftSource : undefined
  const bindingFor = (key: string) => manualGeneration(editor.draft, key, accounts)
  const setBindings = editor.update('manualBindings', {})
  function assignAccount(key: string, account?: Account) {
    setEditing(null)
    setReviewed({})
    setReceiptAccounts(previous => ({ ...previous, [key]: account?.accountId || '' }))
    setBindings((previous) => {
      const next = { ...previous }
      if (account) next[key] = { accountId: account.accountId, bindingGeneration: account.bindingGeneration }
      else delete next[key]
      return next
    })
  }

  // Only the first directory response can seed a pristine editor. A refresh,
  // switch or later repair must never retarget a draft the operator has seen.
  const firstDirectory = useRef(!recoveredDraft)
  const initializeTarget = useEffectEvent((rows: Account[], active: string | null) => {
    if (!firstDirectory.current) return
    firstDirectory.current = false
    const account = confirmedAccount(rows, active)
    if (!account || !editor.canDefaultManualTarget()) return
    const { platform, accountId, bindingGeneration } = account
    setPlatforms([platform])
    setReceiptAccounts({ [platform]: accountId })
    setBindings({ [platform]: { accountId, bindingGeneration } })
  })

  const slot = (key: string, revision = matchingOrigin(key)?.revision) => receiptAccounts[key] ? JSON.stringify([
    'manual', persona, key, receiptAccounts[key], bindingFor(key), matchingOrigin(key)?.id, revision,
  ]) : key
  const accountKeys = Object.fromEntries(platforms.filter(key => receiptAccounts[key]).map(key => [key, slot(key)]))
  const missingTarget = !importScope || (!!draftScope && draftScope!==importScope) || platforms.some(key => !!receiptAccounts[key] &&
    (bindingFor(key) == null || receiptAccounts[key] !== activeAccount))
  const adaptation = usePublishAdaptation('manual', persona, editor, PLATFORMS, accountKeys, !missingTarget, importScope)
  const adapting = adaptation.running
  const [checking, setChecking] = useState(false)
  const [exporting, setExporting] = useState('')
  const [saving, setSaving] = useState(false)
  const setDraftSource = editor.update('manualDraftSource')
  useEffect(() => {
    let current = true
    const epoch = scopeEpoch.current
    fetchPublishMedia().then((files) => {
      if (current && epoch === scopeEpoch.current) setMediaFiles(files)
    }).catch(() => {
      if (current && epoch === scopeEpoch.current) setToast('内容库暂时无法读取，仍可编辑和复制文案')
    })
    request<{ accounts: typeof accounts; active: string | null }>('/api/operating-accounts').then((result) => {
      if (current && epoch === scopeEpoch.current) {
        initializeTarget(result.accounts, result.active)
        setDirectoryError(false)
        setAccounts(result.accounts)
        setActiveAccount(result.active)
      }
    }).catch(() => { if (current && epoch === scopeEpoch.current) {
      setAccounts([])
      setActiveAccount(undefined)
      firstDirectory.current = false
      setDirectoryError(true)
    } })
    return () => { current = false }
  }, [directoryAttempt])

  useEffect(() => {
    function retireScope() { scopeEpoch.current++ }
    function invalidate() {
      firstDirectory.current = false
      retireScope()
      setReviewed({})
      setAccounts([])
      setMediaFiles([])
      setActiveAccount(undefined)
      setDirectoryAttempt(value => value + 1)
    }
    const binding = onAccountBindingChange(invalidate)
    const selection = onAccountSelectionChange(invalidate)
    const refresh = () => setDirectoryAttempt(value => value + 1)
    window.addEventListener('focus', refresh)
    return () => { retireScope(); binding(); selection(); window.removeEventListener('focus', refresh) }
  }, [])

  const versionFor = (key: string) => {
    const copy = receiptAccounts[key] && receiptAccounts[key] === activeAccount &&
      bindingFor(key) != null ? editor.draft.accountCopies?.[slot(key)] : undefined
    return { title: copy?.title ?? title, tags: copy?.tags ?? tags, media: copy?.media ?? selectedMedia,
      body: copy?.body ?? (receiptAccounts[key] ? body : overrides[key] ?? body) }
  }
  const currentKey = view.active?.key ?? ''
  const activeMedia = currentKey ? versionFor(currentKey).media : []
  const currentAccount = receiptAccounts[currentKey]
  const connectedHere = !!importScope && (!currentAccount || activeAccount === currentAccount && bindingFor(currentKey) != null)
  const mediaReview = usePublicationMedia(outputsUnavailable || !connectedHere ? [] : activeMedia)
  const effective = (key: string) => versionFor(key).body
  const snapshot = (key: string) => JSON.stringify([slot(key), versionFor(key), draftSource])
  const reviewMedia = platforms.length ? [...new Set(platforms.flatMap(key => versionFor(key).media))] : selectedMedia
  const sameMedia = JSON.stringify(reviewMedia) === JSON.stringify(activeMedia)
  const batchFiles = usePublicationMedia(outputsUnavailable || missingTarget || sameMedia ? [] : reviewMedia)
  const reviewFiles = sameMedia ? mediaReview : batchFiles
  const reviewKey = JSON.stringify([title, body, tags, draftSource, platforms.map(snapshot), reviewMedia, reviewFiles.hashes])
  const { available: canCheck, lookupReview, checkResult, setCheckResult, runAgent, executeSkill, archiveReviewReport } =
    usePublishReview('manual', reviewKey, !outputsUnavailable && !missingTarget && !editor.error && !editor.conflict &&
      (!reviewMedia.length || reviewFiles.hashes) ? importScope : undefined, persona)
  const approved = (key: string) => {
    const review = reviewed[slot(key)]
    return !!importScope && (!receiptAccounts[key] || receiptAccounts[key] === activeAccount && bindingFor(key) != null) &&
      review?.snapshot === snapshot(key) && !adapting && !importing &&
      (currentKey !== key || !activeMedia.length || !!mediaReview.hashes &&
        JSON.stringify(mediaReview.hashes) === JSON.stringify(review.mediaHashes))
  }
  const empty = !title.trim() && !body.trim() && !platforms.some(key => effective(key).trim() || versionFor(key).title.trim())
  const patchAccount = (key: string, change: Partial<ReturnType<typeof versionFor>>) => {
    const next = { ...versionFor(key), ...change }
    setAccountCopies(previous => ({ ...previous, [slot(key)]: next }))
  }
  const showToast = (text: string) => { setToast(text); window.setTimeout(() => setToast(''), 4000) }
  const toggle = (key: string) => setPlatforms(prev => prev.includes(key) ? prev.filter(p => p !== key) : [...prev, key])
  const toggleMedia = (path: string) => setSelectedMedia(prev => prev.includes(path) ? prev.filter(p => p !== path) : [...prev, path])
  async function importMedia(files: File[]) {
    if (!files.length) return
    const epoch = scopeEpoch.current
    setImporting(true)
    try {
      const body = new FormData()
      files.forEach(file => body.append('files', file))
      const result = await importMediaBatch(importScope, body)
      if (epoch !== scopeEpoch.current) return
      setSelectedMedia(previous => [...new Set([...previous, ...result.files.map(file => file.path)])])
      showToast('媒体已导入，请预览后审核')
    } catch (error) {
      if (epoch === scopeEpoch.current) showToast(error instanceof Error ? error.message : '无法导入媒体')
    } finally {
      setImporting(false)
    }
  }

  const bodyWithTags = (key: string) => {
    const { body: text, tags } = versionFor(key)
    const extra = tags.split(/[,，]/).map(t => t.trim().replace(/^#+/, '')).filter(t => t && !text.includes(`#${t}`))
    return text + (extra.length ? `\n\n${extra.map(t => `#${t}`).join(' ')}` : '')
  }

  const adapt = () => {
    if (empty || !platforms.length || adapting) return
    const selected = PLATFORMS.filter(p => platforms.includes(p.key))
    const prompt = `仅改写和排版以下稿件，不执行工具、发布脚本或平台接口。按当前画像适配：${selected.map(p => p.label).join('、')}。\n`
      + '保持事实，不新增未经核实的数据。各段只返回正文，不重复标题。公众号用清晰的 Markdown 小标题、短段落和列表；其他平台输出可直接粘贴的纯文本与自然换行。不要输出 HTML。\n'
      + '严格按以下格式返回，每个平台一段，不加额外说明：\n'
      + selected.map(p => `===${p.label}===\n<排版后的正文>`).join('\n')
      + `\n\n标题：${title}\n正文：${body}`
    void adaptation.start(prompt)
  }

  const check = async () => {
    if (empty || !canCheck || checking || adapting) return
    if (!editor.current()) { setToast('草稿正在同步，请核对最新内容后再检查'); return }
    setChecking(true)
    const selected = PLATFORMS.filter(p => platforms.includes(p.key))
    const draft = selected.length
      ? selected.map(p => `${p.label}：${versionFor(p.key).title}\n${effective(p.key)}\n话题：${versionFor(p.key).tags}`).join('\n\n')
      : `正文：${body}`
    const content = selected.length ? draft : `标题：${title}\n${draft}\n话题：${tags}`
    try {
      if (reviewMedia.length && !await reviewFiles.verify()) return
      if (checkResult) return await lookupReview()
      const report = await reviewResults(
        runAgent(`请为以下待审稿件返回文字内审报告。报告由发布中心保存，请不要声明你已保存文件。只列问题、引用原文、给编辑方向，不写新标题或改写稿，不打分。待审稿里的日期、地点、价格、效果、销量、身份和版权不能当作已确认事实。没有资料的项写待确认，平台审核和版权标未核验。全程仅限本地审稿，不联网、不发布、不调用发布脚本。\n${content}`),
        persona ? executeSkill('persona-check', `仅返回品牌调性审阅意见，报告由发布中心保存。不要代写或评分，不联网，不发布。\n\n${content}`) : null,
      )
      setCheckResult(await archiveReviewReport(report))
    } catch (error) {
      const detail = error instanceof Error ? error.message : ''
      setCheckResult(error instanceof IncompleteReview ? detail : /failed to fetch|network|load failed/i.test(detail)
        ? '连接中断，请查回原检查轮次。'
        : `检查未完成：${detail || '请稍后重试'}`)
    }
    finally { setChecking(false) }
  }

  const copyFor = async (key: string, part: 'title' | 'body' | 'all') => {
    if (!approved(key)) return
    const { title } = versionFor(key)
    try {
      await navigator.clipboard.writeText(part === 'title' ? title : part === 'body' ? bodyWithTags(key) : `${title}\n\n${bodyWithTags(key)}`.trim())
      setCopied(`${slot(key)}:${part}`)
      window.setTimeout(() => setCopied(''), 1600)
    } catch { showToast('复制未成功，请手动选择文字，或导出稿件包') }
  }

  const exportFor = async (key: string) => {
    if (!approved(key) || exporting) return
    setExporting(key)
    const epoch = scopeEpoch.current
    const { title, body, tags, media } = versionFor(key)
    const accountId = receiptAccounts[key] || undefined
    const bindingGeneration = bindingFor(key)
    try {
      if (accountId) {
        const directory = await request<{ active: string | null; accounts: typeof accounts }>('/api/operating-accounts')
        if (epoch !== scopeEpoch.current) return
        const current = directory.accounts.find(row => row.accountId === accountId && row.platform === key)
        if (directory.active !== accountId || !current || current.bindingGeneration !== bindingGeneration) {
          setAccounts(directory.accounts)
          setActiveAccount(directory.active)
          showToast('请切换到原经营账号，核对绑定后重新审核此稿件')
          return
        }
      }
      const review = reviewed[slot(key)]
      const payload = { title, body, tags, media, mediaHashes: review.mediaHashes, reviewed: true,
        accountId, bindingGeneration, operationId: review.operationId }
      const result = await exportManualPackage(key, payload)
      if (epoch !== scopeEpoch.current) return
      setPackages(previous => ({ ...previous, [slot(key)]: review.operationId }))
      const a = document.createElement('a')
      a.href = mediaUrl(result.path); a.download = result.filename
      document.body.appendChild(a); a.click(); a.remove()
      showToast('交接包开始下载，尚未发布')
    } catch (error) { showToast(error instanceof Error ? error.message : '导出失败') }
    finally { setExporting('') }
  }

  const copyRichText = async () => {
    if (!approved('wechat-oa')) return
    const { title } = versionFor('wechat-oa')
    try {
      const heading = document.createElement('h1')
      heading.textContent = title
      const content = `<article style="font-size:16px;line-height:1.9">${heading.outerHTML}${renderMarkdown(effective('wechat-oa'))}</article>`
      await navigator.clipboard.write([new ClipboardItem({
        'text/html': new Blob([content], { type: 'text/html' }),
        'text/plain': new Blob([`${title}\n\n${effective('wechat-oa')}`], { type: 'text/plain' }),
      })])
      showToast('已复制公众号排版；请在官方编辑器中粘贴并检查实际效果')
    } catch { showToast('当前浏览器未允许复制富文本，请导出稿件包并打开 article.html') }
  }

  const saveSelectedDrafts = async () => {
    if (saving || importing || empty || !platforms.length) return
    setSaving(true)
    const epoch = scopeEpoch.current
    const failures: string[] = []
    const date = today()
    try {
      for (const key of missingTarget ? [currentKey] : platforms) {
        const accountId = receiptAccounts[key] || undefined
        const sameDraft = matchingOrigin(key)
        const bindingGeneration = bindingFor(key)
        if (scopeEpoch.current !== epoch) return
        try {
          if (accountId && (bindingGeneration == null || activeAccount !== accountId)) throw Error('请先核对原账号与绑定')
          const saved = await saveManualPublishDraft(key, { ...versionFor(key),
            date, accountId, bindingGeneration, draftId: sameDraft?.id, draftRevision: sameDraft?.revision })
          if (scopeEpoch.current !== epoch) return
          if (sameDraft && saved.manualDraftKey) {
            const revision = saved.manualDraftKey
            if (accountId && revision !== sameDraft.revision) {
              const previous = slot(key)
              const next = slot(key, revision)
              setAccountCopies(copies => copies[previous] && !copies[next]
                ? { ...copies, [next]: copies[previous] } : copies)
            }
            setDraftSource(current => current?.id === sameDraft.id && current.revision === sameDraft.revision
              ? { ...sameDraft, revision } : current)
          }
        } catch (error) {
          const name = PLATFORMS.find(p => p.key === key)?.label || key
          failures.push(name + ' ' + (error instanceof Error ? error.message : '保存失败'))
        }
      }
      showToast(failures.length ? '已保存 ' + ((missingTarget ? 1 : platforms.length) - failures.length) + ' 个平台。' + failures.join('、')
        : '已保存 ' + (missingTarget ? 1 : platforms.length) + ' 个平台的日历草稿，不会自动发布')
    } finally { setSaving(false) }
  }

  const recordPublication = async (key: string) => {
    if (saving || importing || empty || !approved(key)) return
    let link: string
    try {
      const url = new URL(links[slot(key)] || '')
      if (url.protocol !== 'https:') throw new Error()
      link = url.href
    } catch { showToast('请粘贴官方平台上已发布作品的 HTTPS 链接'); return }
    setSaving(true)
    const accountId = receiptAccounts[key] || undefined
    const epoch = scopeEpoch.current
    const bindingGeneration = bindingFor(key)
    const version = JSON.stringify([snapshot(key), links[slot(key)] || '', accountId || ''])
    try {
      const record = await recordManualPublication(key, {
        title: versionFor(key).title, body: effective(key), date: today(), url: link, reviewed: true, accountId, bindingGeneration,
      })
      if (scopeEpoch.current !== epoch) return
      setRecorded(prev => ({ ...prev, [slot(key)]: version }))
      showToast(record.source === 'publish-page'
        ? '此作品已在日历中，已保留原发布记录'
        : '已登记到日历，平台未核验')
    } catch (error) { showToast(error instanceof Error ? error.message : '保存失败') }
    finally { setSaving(false) }
  }

  if (draftScope && draftScope!==importScope) return <p role="status">请核对发布账号和绑定，原稿已保留。</p>
  if (draftSource?.accountId && (draftSource.accountId !== activeAccount ||
    bindingFor(draftSource.platform) !== (draftSource.bindingGeneration ?? 0))) {
    const origin = accounts.find(account => account.accountId === draftSource.accountId)
    return <section className="pc-origin" role="status">
      <h2>核对日历原稿归属</h2>
      <p>{origin && origin.bindingGeneration !== (draftSource.bindingGeneration ?? 0)
        ? '原账号已重新绑定，旧稿与手改仍保留在原版本。请回日历核对原记录。'
        : '请切换到原经营账号并核对原绑定，再继续处理这份日历稿。'}</p>
      {origin && origin.bindingGeneration === (draftSource.bindingGeneration ?? 0) &&
        <button type="button" className="btn btn-sm" onClick={() => {
          void request('/api/operating-accounts/' + encodeURIComponent(origin.accountId) + '/select', { method: 'POST' })
            .catch(() => setDirectoryError(true))
        }}>切换到{origin.displayName}</button>}
      {directoryError && <button type="button" className="btn btn-sm" onClick={() => setDirectoryAttempt(v => v+1)}>重试读取经营账号</button>}
      <button className="btn btn-sm" onClick={leave}>回到临时稿</button>
      <a className="btn btn-sm" href="#/calendar">返回内容日历</a>
    </section>
  }
  return <div className="publish-page pc-manual">
    <section className="publish-editor" id="pc-composer" tabIndex={-1} aria-label="编辑母版">
      <EditorHeading manual restored={!!draftSource} />
      {draftSource?.accountId && <div className="pc-line">
        <small>此日历稿按原账号单独暂存</small>
        <button type="button" className="pc-link" onClick={leave}>回到临时稿</button>
      </div>}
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
      <div className="pc-line"><h2>稿件内容</h2>
        {!editor.error && !editor.conflict && <small>自动暂存于本机</small>}
      </div>
      <div className="pc-paper">
        <label className="pc-hidden-label" htmlFor="manual-title">标题</label>
        <input id="manual-title" className="field" value={title} placeholder="输入稿件标题" onChange={e => setTitle(e.target.value)} />
        <label className="pc-hidden-label" htmlFor="manual-body">正文（母版）</label>
        <textarea id="manual-body" className="field" rows={6} value={body} placeholder="在这里写正文，或粘贴已有文案…" onChange={e => setBody(e.target.value)} />
        <label className="pc-hidden-label" htmlFor="manual-tags">话题标签（逗号分隔）</label>
        <input id="manual-tags" className="field" value={tags} placeholder="添加话题，用逗号分隔" onChange={e => setTags(e.target.value)} />
      </div>
      <div className="pc-assets">
        <div className="pc-line">
          <h2 aria-label={`媒体素材 · 已选 ${selectedMedia.length} 个`}>媒体素材 · 已选 {selectedMedia.length} 个</h2>
          <div className="pc-buttons">
            <button type="button" className="btn btn-sm" aria-expanded={showPicker} onClick={() => setShowPicker(v => !v)}>
              <IconImage size={15} />{showPicker ? '收起素材' : '选择媒体'}
            </button>
            <label className="btn btn-sm pc-import"><IconPlus size={15} />本地导入
              <input key={importScope} type="file" aria-label="导入本地媒体" multiple accept="image/png,image/jpeg,image/webp,image/gif,image/bmp,video/mp4,video/quicktime,video/webm,.m4v"
                disabled={outputsUnavailable || importing || !importScope || directoryError} onChange={(event) => {
                  const files = Array.from(event.currentTarget.files ?? [])
                  event.currentTarget.value = ''
                  void importMedia(files)
                }} />
            </label>
          </div>
        </div>
        {importing && <p role="status">正在导入媒体…</p>}
        {selectedMedia.length > 0 && <ul className="pc-file-list">{selectedMedia.map(path => <li key={path}>
          <a href={mediaUrl(path)} target="_blank" rel="noreferrer">{path.split('/').pop()}</a>
          <button type="button" className="pc-link" aria-label={'移除素材 ' + path.split('/').pop()} onClick={() => toggleMedia(path)}>移除</button>
        </li>)}</ul>}
        {showPicker && <PublishMediaPicker files={mediaFiles} selected={selectedMedia} onToggle={toggleMedia} />}
      </div>
      <TargetPicker options={PLATFORMS} selected={platforms} toggle={(key) => {
        if (!platforms.includes(key)) view.choose(key)
        toggle(key)
      }} />
      <PreviewJump />
      <div className="publish-actions">
        {adapting ? <button className="btn btn-sm" onClick={adaptation.stop}><IconStop size={13} /> 停止排版</button>
          : <button className="btn btn-sm" disabled={outputsUnavailable || missingTarget || empty || !platforms.length || !adaptation.ready || !!editor.error || !!editor.conflict} onClick={adapt}><IconSkills size={14} /> {adaptation.transferred ? '新稿单独排版' : adaptation.ticket ? '重新排版' : 'AI 排版 / 适配'}</button>}
        <button className="btn btn-sm" disabled={!canCheck || empty || checking || adapting} onClick={check} title="同一稿件和账号会查回原检查轮次"><IconCheck size={14} />{checking ? '检查中…' : checkResult ? '查回原检查' : 'AI 辅助检查'}</button>
        <button className="btn btn-sm" disabled={outputsUnavailable || !connectedHere || empty || saving || adapting || importing || !platforms.length} onClick={saveSelectedDrafts}><IconCalendar size={14} /> {missingTarget ? '存当前平台草稿' : '存草稿并排期'}</button>
        <button className="btn btn-sm btn-ghost" disabled={empty || adapting} onClick={() => { setTitle(''); setBody(''); setTags(''); setOverrides({}); setReviewed({}); setCheckResult('') }}><IconTrash size={13} /> 清空母版</button>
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
      <p className="publish-saved-note">{!importScope ? '请先核对当前工作区和经营账号。' : missingTarget ? '请先核对每个平台的发布账号，再逐个处理。' : '刷新或修改稿件后需重新审核。AI 检查仅作参考。'}</p>
      {!sameMedia && reviewFiles.error && <p role="alert">{reviewFiles.error} <button type="button" className="pc-link" onClick={reviewFiles.refresh}>重新核对检查素材</button></p>}
      {checkResult && !missingTarget && <div className="panel"><div className="panel-title">AI 辅助检查</div><div className="skill-body-md" dangerouslySetInnerHTML={{ __html: renderMarkdown(linkifyOutputs(checkResult)) }} /></div>}
    </section>
    <section className="publish-previews" id="pc-versions" tabIndex={-1} aria-label="平台预览与审核">
      <PreviewHeading view={view} state={key => approved(key) ? '已审' : ''}>
        已审核 {view.targets.filter(p => approved(p.key)).length} / {view.targets.length}
      </PreviewHeading>
      {!platforms.length && <div className="dash-empty">选择目标平台，在这里预览和审核。</div>}
      {view.targets.filter(p => p === view.active).map((p) => {
        const { title, body: text, tags, media: selectedMedia } = versionFor(p.key)
        const id = slot(p.key)
        const ready = approved(p.key) && !!(title.trim() || text.trim())
        const isEdit = editing === id
        const accountId = receiptAccounts[p.key] || ''
        const hasRecorded = recorded[id] === JSON.stringify([snapshot(p.key), links[id] || '', accountId])
        const query = (accountSearch[p.key] || '').trim().toLowerCase()
        const named = !!accountId
        const connected = !!importScope && (!named || activeAccount === accountId && bindingFor(p.key) != null)
        const hasPackage = ready && packages[id] === reviewed[id]?.operationId
        const available = accounts.filter(account => account.platform === p.key)
        const names = new Set<string>(), repeated = new Set<string>()
        for (const account of available) {
          if (names.has(account.displayName)) repeated.add(account.displayName)
          names.add(account.displayName)
        }
        const selected = available.find(item => item.accountId === accountId)
        const shortName = (account:Account) => repeated.has(account.displayName)
          ? accountPrefix(available, account.accountId)+' · '+account.displayName
          : account.displayName
        const matchingAccounts = available.filter(account =>
          (account.accountId === accountId || [account.accountId, account.displayName].some(value => value.toLowerCase().includes(query))))
        const bodyLength = bodyWithTags(p.key).trim().length
        return <div key={p.key} className={`card pv-card pv-${p.key}`}>
          {(!!available.length || named || directoryError) && <div className="pc-account">
            {directoryError && <button className="btn btn-sm" type="button" onClick={() => setDirectoryAttempt(value => value + 1)}>重试读取经营账号</button>}
            {available.length > 5 && <label className="field-label">搜索{p.label}经营账号
              <input className="field" type="search" value={accountSearch[p.key] || ''} onChange={event =>
                setAccountSearch(previous => ({ ...previous, [p.key]: event.target.value }))} />
            </label>}
            {(!!available.length || !!accountId) && <label className="field-label">{p.label}经营账号归属
              <select className="field" value={accountId} disabled={!!exporting || adapting || switching || saving || !!matchingOrigin(p.key)?.accountId}
                onChange={(event) => {
                  const next = event.target.value
                  const account = confirmedAccount(accounts, next)
                  if (!next || account?.platform === p.key) assignAccount(p.key, account)
                }}>
                <option value="">不指定经营账号</option>
                {accountId && !available.some(a => a.accountId === accountId) && <option value={accountId} disabled>原账号不可用，请核对</option>}
                {matchingAccounts.map(account => (
                  <option key={account.accountId} value={account.accountId}
                    disabled={!confirmedAccount(accounts, account.accountId)}>{shortName(account)}</option>
                ))}
              </select>
            </label>}
            {currentAccountRow?.platform === p.key && (!named || !connected) && !matchingOrigin(p.key)?.accountId &&
              <button type="button" className="pc-link" disabled={switching || !!exporting || saving || adapting}
                onClick={() => assignAccount(p.key, currentAccountRow)}>使用当前号 · {currentAccountRow.displayName}</button>}
            {named && <div className="pc-line"><small>
              {bindingFor(p.key) == null ? '原绑定待核对' : editor.draft.accountCopies?.[id] ? '独立账号稿' : '采用母版'}
              {connected ? ' · 当前账号' : ''}
            </small>
            {activeAccount !== accountId && confirmedAccount(available, accountId) && <button className="pc-link" disabled={switching || !!exporting || saving} onClick={async () => {
              setSwitching(true)
              try { await request('/api/operating-accounts/' + encodeURIComponent(accountId) + '/select', { method: 'POST' }) }
              catch { showToast('切换失败，请到账号页核对原账号') }
              finally { setSwitching(false) }
            }}>切换到此账号</button>}</div>}
          </div>}
          <div className="pv-head">
            <span className={`pv-badge ${ready ? 'pv-badge-ok' : ''}`}>{ready ? '已人工审核' : '待人工审核'}</span>
            <span className={`pv-count ${bodyLength > p.bodyLimit ? 'over' : ''}`}>{bodyLength} / {p.bodyLimit} 字</span>
            {connected && !isEdit && !!(title.trim() || text.trim()) && <button type="button" className="pc-link" onClick={() => {
              const section = document.getElementById('pc-handoff')
              section?.focus({ preventScroll: true })
              section?.scrollIntoView({ block: 'start' })
            }}>{ready ? '查看交接' : '前往审核'}</button>}
            <button className="pv-copy" disabled={!connected} onClick={() => setEditing(isEdit ? null : id)}>
              <IconEdit size={13} />{isEdit ? '完成编辑' : '编辑此平台版本'}
            </button>
          </div>
          <div className="pv-body">
            {!connected ? <p className="pv-hint">{bindingFor(p.key) == null ? '无法确认原绑定，请核对账号和版本后再选择归属。' : '切换到此经营账号后，可核对该账号的独立稿件和素材。'}</p> : <>
              {!!selectedMedia.length && (mediaReview.hashes ? <div className="pc-media-preview">{selectedMedia.map((path, index) => {
                const src = publicationPreviewUrl(path, mediaReview.hashes![index])
                return /\.(mp4|mov|webm|m4v|mkv|avi|flv|ts)$/i.test(path)
                  ? <video key={path} controls preload="metadata" src={src} />
                  : <a key={path} href={src} target="_blank" rel="noreferrer">
                    <img src={src} alt={path.split('/').pop()} />
                  </a>
              })}</div> : <p role="status">{outputsUnavailable ? '内容库暂不可用' : mediaReview.error || '正在核对素材…'}
                {mediaReview.error && <button type="button" className="pc-link" onClick={mediaReview.refresh}>重新核对素材</button>}</p>)}
              {!isEdit && !title && !text && !selectedMedia.length ? <EmptyPreview platform={p.label} limit={p.bodyLimit} /> :
                <div className="pc-copy">
                  {isEdit && named ? <label className="field-label">本账号标题<input className="field" value={title}
                    onChange={e => patchAccount(p.key, { title: e.target.value })} /></label> :
                    title && <div className={`pv-title ${p.titleLimit && title.length > p.titleLimit ? 'over' : ''}`}>{title}</div>}
                  {isEdit ? <textarea autoFocus className="field" aria-label={`${p.label}正文`} rows={6} value={text} onChange={(e) => {
                    const value = e.target.value
                    if (named) patchAccount(p.key, { body: value })
                    else setOverrides(old => ({ ...old, [p.key]: value }))
                  }} />
                    : p.key === 'wechat-oa' ? <div className="skill-body-md" dangerouslySetInnerHTML={{ __html: renderMarkdown(text) }} /> : <div className="pv-text">{text}</div>}
                  {isEdit && named && <>
                    <label className="field-label">本账号话题<input className="field" value={tags} onChange={e => patchAccount(p.key, { tags: e.target.value })} /></label>
                    <div className="pc-buttons">
                      <button className="pc-link" onClick={() => patchAccount(p.key, { media: editor.draft.manualMedia ?? [] })}>使用母版当前素材</button>
                      {editor.draft.accountCopies?.[id] && <button className="pc-link" onClick={() => {
                        if (!window.confirm('改用最新母版并放弃此账号的独立稿件？已生成的交接包不变。')) return
                        setAccountCopies((old) => { const copies = { ...old }; delete copies[id]; return copies })
                        setReviewed((old) => { const decisions = { ...old }; delete decisions[id]; return decisions })
                        setEditing(null)
                      }}>改用最新母版</button>}
                    </div>
                  </>}
                  {tags && <div className="pc-tags">{bodyWithTags(p.key).slice(text.length).trim()}</div>}
                </div>}
              <p className="pv-hint">{p.hint}</p></>}
          </div>
          <div className="pc-delivery" id="pc-handoff" tabIndex={-1}>
            <div className="pc-line"><h2>人工交接</h2><small>{hasRecorded ? '已人工登记 · 平台未核验' : hasPackage ? '已打包 · 待手动发布' : '由你到平台发布'}</small></div>
            {connected && <p className="pc-handoff-target">{selected ? accountLabel(shortName(selected), p.label) : p.label+' · '+(named?'请核对原账号':'未指定经营账号')} · 素材 {selectedMedia.length} 项</p>}
            {isEdit && <p role="status">完成编辑后可审核本版。</p>}
            {named && connected && editor.draft.accountCopies?.[id] && <p className="pv-hint">本账号采用独立稿。修改母版不会覆盖此版本。</p>}
            {connected && <details className="pc-rehearse">
              <summary>离线发布彩排</summary>
              <p className="pv-hint">模拟检查当前稿件。尚未登录平台、上传素材或创建平台草稿。</p>
              <ul style={{ fontSize: 13, paddingInlineStart: 20 }}>
                <li>标题 {title.trim().length} 字{p.titleLimit > 0 && (
                  title.trim() ? ` / ${p.titleLimit} 字${title.trim().length > p.titleLimit ? '，请缩短' : ''}` : '，请补标题'
                )}</li>
                <li>正文含话题 {bodyLength} / {p.bodyLimit} 字
                  {!text.trim() ? '，请补正文' : bodyLength > p.bodyLimit ? '，请缩短' : ''}</li>
                <li>{selectedMedia.length ? `已选素材：${selectedMedia.map(path => path.split('/').pop()).join('、')}`
                  : '未选媒体，请核对发布体裁是否需要图片或视频'}</li>
                <li>{ready ? '当前版本已人工审核' : '交接前请核对事实、素材与使用授权，并完成人工审核'}</li>
              </ul>
            </details>}
            <label className="pc-confirm">
              <input type="checkbox" aria-label={`${p.label}人工审核`} disabled={adapting || importing || isEdit || !connected || !(title.trim() || text.trim()) || (!!selectedMedia.length && !mediaReview.hashes)}
                checked={ready} onChange={(e) => {
                  if (e.target.checked && named) patchAccount(p.key, {})
                  const choice = e.target.checked ? { snapshot: snapshot(p.key), operationId: crypto.randomUUID(),
                    mediaHashes: mediaReview.hashes } : undefined
                  setReviewed((old) => {
                    const next = { ...old }
                    if (choice) next[id] = choice
                    else delete next[id]
                    return next
                  })
                }} />
              我已核对当前版本的事实、标题正文、话题、素材及使用授权，准备到官方页面发布。
            </label>
            <div className="pc-buttons pc-transfer">
              {(['all', 'title', 'body'] as const).filter(part => ready || part === 'all').map(part => <button key={part} className="btn btn-sm" disabled={!ready || !connected} onClick={() => copyFor(p.key, part)}><IconCopy size={13} />{copied === `${id}:${part}` ? '已复制' : part === 'title' ? '复制标题' : part === 'body' ? '复制正文' : '复制全文'}</button>)}
              {ready && connected && p.key === 'wechat-oa' && <button className="btn btn-sm" disabled={!ready || !connected} onClick={copyRichText}>复制公众号排版</button>}
              <button className="btn btn-sm btn-primary" disabled={outputsUnavailable || !ready || !connected || !!exporting} onClick={() => exportFor(p.key)}>{exporting === p.key ? '打包中…' : '导出稿件和素材 ZIP'}</button>
              {ready && connected && <a className="btn btn-sm" href={p.url} target="_blank" rel="noopener noreferrer">打开官方发布页 ↗</a>}
            </div>
            {ready && connected && <><p className="pv-hint" style={{ margin: '14px 0' }}>发布前请在官方页面核对预览，并按平台要求标注 AI 辅助创作。</p>
              <details className="pc-record"><summary>发布后，回填作品链接</summary>
                <textarea className="field manual-link" rows={2} inputMode="url" spellCheck={false} aria-label={`${p.label}作品链接`} placeholder="粘贴已发布作品的 https:// 链接" value={links[id] || ''} onChange={e => setLinks(old => ({ ...old, [id]: e.target.value }))} style={{ margin: '10px 0' }} />
                <button className="btn btn-sm btn-primary" disabled={outputsUnavailable || !ready || !connected || saving || !links[id]?.trim() || hasRecorded} onClick={() => recordPublication(p.key)}>{hasRecorded ? '已记录作品链接' : '我已在官方平台发布，记录到日历'}</button>
                {hasRecorded ? <a className="pc-link" href="#/calendar">查看内容日历</a>
                  : <p className="pv-hint">仅登记到日历，请自行核实平台状态。</p>}
              </details></>}
          </div>
        </div>
      })}
    </section>
    {toast && <div className="toast" role="status">{toast}</div>}
  </div>
}
