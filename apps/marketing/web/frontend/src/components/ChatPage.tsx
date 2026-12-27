// Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
import { joinTask, readableTask, splitTask } from '../lib/skillMaterials'
import TaskMaterials from './TaskMaterials'
import { useState, useRef, useEffect, useLayoutEffect } from 'react'
import WorkRoute from './WorkRoute'
import ChatFragmentActions from './ChatFragmentActions'
import ChatReceipt from './ChatReceipt'
import MessageBubble, { type BubbleActions } from './MessageBubble'
import QuestionCards from './QuestionCards'
import DiscussionIdea from './DiscussionIdea'
import { routeIntent, takeDiscussion } from '../lib/chatObject'
import ChatEditorial from './ChatEditorial'
import ChatObjectCard from './ChatObjectCard'
import BrushEntry, { TaskName } from './BrushEntry'
import { chatDraft, saveChatDraft, type ChatSession, type ChatMessage, type StreamState } from '../lib/store'
import { ApiError, request, uploadFiles, downloadAttachment, adoptOversize, fetchHarnessSettings, fetchModelChannels } from '../lib/api'
import type { UploadedFile, GenerationSelection } from '../lib/api'
import { generationIntent, useChatRequirements } from './useChatRequirements'
import { ChatChecks } from './ChatRequirements'
import { IconArrowUp, IconStop, IconPlus, IconFile, IconChevron, IconTrendingTopics, IconEdit, IconImage, IconMic } from './icons'
import './ChatPage.css'

interface ChatPageProps {
  scope: string
  persona?: string
  apiDirect: boolean
  settingsOpen: boolean
  onModelSettings: (trigger: HTMLButtonElement) => void
  session: ChatSession
  discussionLocations?: string[]
  accountName: string
  onDetach: (input: string) => void
  stream?: StreamState          // 进行中的流式态（来自 App，切页也不丢）
  onSend: (displayText: string, attachments?: UploadedFile[], generation?: GenerationSelection, agentText?: string) => void
  onStop: () => void
  onRecover: () => void
  deleting: boolean
  onResend: (
    userIndex: number,
    displayText: string,
    attachments?: UploadedFile[],
    legacyAgentText?: string,
  ) => void // 重试：仅对最后一轮
  onQuestionAnswered?: (questionId: string, resumeTurnId?: string) => void   // 某道问答题提交成功（App 记录答过，重放不再出现）
  onQuestionClosed?: (id: string, status: string) => void
}

const TASK_STARTERS = [
  { title:'核对进度',prompt:'根据这项任务的已知记录，说明已完成的部分、还缺什么证据，以及哪些结果暂时无法确认。' },
  { title:'给出修改建议',prompt:'围绕当前版本，按优先级列出具体修改建议。缺少的材料请直接说明。' },
  { title:'整理下一步',prompt:'结合当前状态，给出下一步操作和需要我决定的问题。' },
]

const SUGGESTIONS = [
  { icon: IconTrendingTopics, title: '找热点', prompt: '查找微博和抖音的热门话题，推荐三个适合我创作的选题，并说明理由。' },
  { icon: IconEdit, title: '写小红书文案', prompt: '帮我写一条小红书种草文案，先问我想介绍的产品和目标读者。', direct: true },
  { icon: IconImage, title: '做金句卡片', prompt: '把一句话做成适合发朋友圈的金句卡片，先问我文案和风格。' },
  { icon: IconMic, title: '写口播脚本', prompt: '帮我写一条 60 秒的口播短视频脚本，先问我主题和受众。', direct: true },
]

// The harness override takes precedence over the provider's configured default.
async function configuredModel() {
  const { runtime, models } = await fetchHarnessSettings()
  if (models[runtime]) return models[runtime]
  if (!['api', 'openclaw', 'dsh'].includes(runtime)) return '默认模型'
  const { primary } = await fetchModelChannels(runtime)
  return primary && !primary.endsWith('/') ? primary : ''
}

export default function ChatPage({
  scope, persona, accountName, discussionLocations, onDetach, apiDirect, settingsOpen, onModelSettings,
  session, stream, onSend, onStop, onRecover,
  deleting, onResend, onQuestionAnswered, onQuestionClosed,
}: ChatPageProps) {
  const [draft] = useState(() => {
    const saved = chatDraft(session.id)
    if (!saved || saved.taskSkill || saved.count != null) return saved
    // Older skill drafts embedded the routing line. Keep newly authored slash text intact.
    const prefix = saved.input.match(/^请执行 \/([a-zA-Z0-9_-]+)。(?:\n\n|$)/)
    return prefix ? { ...saved, taskSkill: prefix[1], input: saved.input.slice(prefix[0].length) } : saved
  })
  const [input, setInput] = useState(draft?.input ?? '')
  const [count, setCount] = useState(() => draft?.count ?? (draft?.taskSkill ? splitTask(input).records.length : 0))
  const task = splitTask(input, count)
  const [attachments, setAttachments] = useState<UploadedFile[]>(draft?.attachments ?? [])
  const [taskSkill, setTaskSkill] = useState(draft?.taskSkill)
  // A typed slash command is author text. Only explicit task picks carry separate routing metadata.
  const agentText = taskSkill ? `请执行 /${taskSkill}。\n\n${input}` : input
  const requirements = useChatRequirements(generationIntent(agentText), draft?.generation, undefined, scope, agentText)
  useEffect(() => {
    saveChatDraft(session.id, input, attachments, requirements.selection, taskSkill, count)
  }, [session.id, input, attachments, requirements.selection, taskSkill, count])
  const [uploading, setUploading] = useState(false)
  const [uploadError, setUploadError] = useState('')
  const [retryFiles, setRetryFiles] = useState<File[]>([])
  const [dragOver, setDragOver] = useState(false)
  const [maxMb, setMaxMb] = useState(50)
  const [model, setModel] = useState('')
  const [showJump, setShowJump] = useState(false)
  const [restored,setRestored]=useState(!!(draft?.input || draft?.attachments?.length))
  const [questions,setQuestions]=useState(0)
  const account=accountName?.split(' · ').filter((part,index,parts)=>
    index!==parts.length-1||parts.indexOf(part)===index).join(' · ')
  const followLatest = useRef(true)
  const discussionTurn = useRef<string | undefined>(undefined)
  const viewport = useRef<HTMLDivElement>(null)
  const thread = useRef<HTMLDivElement>(null)
  const textareaRef = useRef<HTMLTextAreaElement>(null)
  const fileInputRef = useRef<HTMLInputElement>(null)
  const isComposingRef = useRef(false)

  const reviewPending = session.messages.some(message => message.stopReviewPending)
  const isStreaming = !!stream
  const isEmpty = session.messages.length === 0 && !isStreaming
  const stopping = stream?.stillWorking === '正在确认本轮是否已停止…'
  const awaitingReview = stream?.questions.some(q => !q.status || q.status === 'pending')

  useEffect(() => {
    if (settingsOpen) return
    let active = true
    configuredModel().then((value) => { if (active) setModel(value) })
      .catch(() => { if (active) setModel('') })
    return () => { active = false }
  }, [settingsOpen])

  useEffect(() => {
    request<{ max_mb: number }>('/api/upload/limits')
      .then((d) => { if (Number.isFinite(d.max_mb) && d.max_mb > 0) setMaxMb(d.max_mb) }).catch(() => {})
  }, [])

  // A late upload updates only the original tab draft, even if that composer has remounted.
  useEffect(() => {
    const uploaded = (event: Event) => {
      const result = (event as CustomEvent<{ id: string; files: UploadedFile[] }>).detail
      if (result?.id === session.id) setAttachments(previous => [...previous, ...result.files])
    }
    window.addEventListener('sm:chat-upload', uploaded)
    return () => window.removeEventListener('sm:chat-upload', uploaded)
  }, [session.id])

  const keepUpload = (files: UploadedFile[]) => {
    const current = chatDraft(session.id)
    saveChatDraft(session.id, current?.input ?? '', [...(current?.attachments ?? []), ...files],
      current?.generation, current?.taskSkill, current?.count)
    window.dispatchEvent(new CustomEvent('sm:chat-upload', { detail: { id: session.id, files } }))
  }

  const doUpload = async (fs: FileList | File[]) => {
    const arr = Array.from(fs)
    if (!arr.length || reviewPending) return
    if (session.object) {
      setUploadError('关联讨论只读取当前任务。请移除关联后再添加其他素材。')
      return
    }
    if (uploading || isStreaming) {
      setUploadError(uploading ? '请等当前素材上传完成后再添加' : '请等本轮结束后再添加素材')
      return
    }
    if (retryFiles.length && fs !== retryFiles) {
      setUploadError('请先重试或跳过未接收的素材，再添加其他文件。')
      return
    }
    setUploadError('')
    setRetryFiles([])
    setUploading(true)
    const cap = maxMb * 1024 * 1024
    const failed: File[] = []
    const issues: string[] = []
    try {
      for (const local of [true, false]) {
        const group = arr.filter(file => (file.size > cap) === local)
        if (!group.length) continue
        try {
          const upload = local ? adoptOversize : uploadFiles
          keepUpload(await upload(group, session.id))
        } catch (error) {
          failed.push(...group)
          const reason = error instanceof ApiError
            ? error.status === 413 ? '接收端拒绝了文件大小，请缩小文件或检查网关限制' : error.message
            : '接收中断，未取得附件回执。请检查连接后重试'
          const label = group.length > 1 ? `${group[0].name} 等 ${group.length} 个文件` : group[0].name
          issues.push(`${label}：${reason}`)
        }
      }
    } finally {
      setUploading(false)
      setRetryFiles(failed)
      setUploadError(issues.join('；'))
    }
  }
  const onDrop = (e: React.DragEvent) => {
    e.preventDefault(); setDragOver(false)
    if (e.dataTransfer.files?.length) void doUpload(e.dataTransfer.files)
  }
  const onPaste = (e: React.ClipboardEvent) => {
    if (e.clipboardData.files?.length) { e.preventDefault(); void doUpload(e.clipboardData.files) }
  }
  const removeAttachment = (path: string) => setAttachments(a => a.filter(x => x.path !== path))

  function jumpToQuestion() {
    const first=thread.current?.querySelector<HTMLElement>('[data-awaiting-answer="true"]')
    if(!first)return
    followLatest.current=false
    first.focus({ preventScroll:true })
    first.scrollIntoView({ block:'start' })
  }

  const jumpToLatest = () => {
    followLatest.current = true
    setShowJump(false)
    const el = viewport.current
    if (el) el.scrollTop = el.scrollHeight
  }
  const trackPosition = () => {
    const el = viewport.current
    if (!el) return
    followLatest.current = el.scrollHeight - el.clientHeight - el.scrollTop <= 32
    setShowJump(!followLatest.current)
  }

  // Follow actual layout changes, including delayed media and composer resizes.
  useLayoutEffect(() => {
    const el = viewport.current
    const body = thread.current
    if (!el || !body) return
    const observer = new ResizeObserver(() => {
      if (followLatest.current) el.scrollTop = el.scrollHeight
      else trackPosition()
    })
    observer.observe(el)
    observer.observe(body)
    const count=()=>setQuestions(body.querySelectorAll('[data-awaiting-answer="true"]').length)
    const cards=new MutationObserver((changes)=>{
      if(changes.some(change=>change.type==='attributes'||[...change.addedNodes,...change.removedNodes].some(node=>
        node instanceof HTMLElement&&(node.hasAttribute('data-awaiting-answer')||node.querySelector('[data-awaiting-answer]')))))count()
    })
    cards.observe(body,{ subtree:true,childList:true,attributes:true,attributeFilter:['data-awaiting-answer'] })
    count()
    discussionTurn.current ??= takeDiscussion(session.id)
    const target = discussionTurn.current && Array.from(body.querySelectorAll<HTMLElement>('[data-discussion]'))
      .find(row => row.dataset.discussion === discussionTurn.current)
    if (target) {
      followLatest.current = false
      target.focus({ preventScroll: true })
      target.scrollIntoView({ block: 'start' })
    } else el.scrollTop = el.scrollHeight
    return () => {observer.disconnect();cards.disconnect()}
  }, [isEmpty, session.id])

  useLayoutEffect(() => {
    const el = textareaRef.current
    if (!el) return
    el.style.height = 'auto'
    el.style.height = el.scrollHeight + 'px'
  }, [input, isEmpty])

  const addPrompt = (prompt: string, skill?: string) => {
    if (skill) setTaskSkill(skill)
    const body = !task.text.trim() ? prompt : skill ? task.text : task.text + '\n' + prompt
    setInput(joinTask(body, task.records))
    requestAnimationFrame(() => {
      const el = textareaRef.current
      el?.focus()
      if (el) el.setSelectionRange(el.value.length, el.value.length)
    })
  }

  const [routing, setRouting] = useState(false)
  const handleSend = (confirmed = false) => {
    const trimmed = input.trim()
    if (reviewPending) return
    if ((!trimmed && attachments.length === 0) || isStreaming || uploading || retryFiles.length || deleting || requirements.pending) return
    if (!confirmed && !taskSkill && !session.object && !attachments.length && routeIntent(task.text.trim())) {
      setRouting(true)
      return
    }
    // 附件通过结构化字段发送；用户消息气泡只显示用户实际输入的文字。
    jumpToLatest()
    onSend(readableTask(trimmed, count), attachments, requirements.selection, taskSkill || count ? agentText.trim() : undefined)
    setCount(0)
    setTaskSkill(undefined)
    setRestored(false)
    setInput('')
    setAttachments([])
    setUploadError('')
    requestAnimationFrame(() => textareaRef.current?.focus({ preventScroll: true }))
  }

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    // 输入法确认候选词/英文的回车交给输入法处理，不能触发发送。
    // 部分浏览器先触发 compositionend，此时仍需用 229 识别输入法按键。
    if (isComposingRef.current || e.nativeEvent.isComposing || e.nativeEvent.keyCode === 229) return
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      handleSend()
    }
  }

  const inputBox = (hero: boolean) => (
    <div className={`composer ${hero ? 'composer-hero' : ''} ${dragOver ? 'composer-drag' : ''}`}
      onDragOver={(e) => {
        if (!e.dataTransfer.types.includes('Files')) return
        e.preventDefault()
        setDragOver(true)
      }}
      onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDragOver(false) }}
      onDrop={onDrop}>
      {restored&&(input||attachments.length>0)&&<small className="chat-restored" role="status">已恢复未发送的草稿{attachments.length?' · '+attachments.length+' 份素材':''}</small>}
      {taskSkill && <div className="chat-picked">
        <span>使用技能 · <TaskName skill={taskSkill} /></span>
        <button className="sm-btn sm-btn--ghost" type="button" onClick={() => {
          setTaskSkill(undefined)
          textareaRef.current?.focus()
        }}>移除技能</button>
      </div>}
      {!!task.records.length && <TaskMaterials records={task.records} remove={index => {
        setInput(joinTask(task.text, task.records.filter((_, i) => i !== index)))
        setCount(task.records.length - 1)
        setRestored(false)
      }} />}
      {requirements.panel}
      {routing && <WorkRoute scope={scope} question={readableTask(input, count).trim()} close={() => setRouting(false)}
        send={() => { setRouting(false); handleSend(true) }} />}
      {dragOver && <div className="chat-drop" role="status">松开以添加素材</div>}
      {uploadError && <div className="notice-error" role="alert" style={{ overflowWrap: 'anywhere' }}>
        {uploadError}
        {!!retryFiles.length && <div className="sm-actions">
          <button type="button" className="sm-btn" disabled={uploading || isStreaming}
            onClick={() => void doUpload(retryFiles)}>重试未接收的素材</button>
          <button type="button" className="sm-btn sm-btn--ghost"
            onClick={() => { setRetryFiles([]); setUploadError('') }}>跳过这些素材</button>
        </div>}
      </div>}
      {attachments.length > 0 && (
        <div className="composer-attachments">
          {attachments.map(a => (
            <span key={a.path} className="attach-chip" title={a.name}>
              <IconFile size={16} />
              <button type="button" className="attach-name" aria-label={`下载 ${a.name}`}
                style={{ border: 0, padding: 0, background: 'none', color: 'inherit', cursor: 'pointer', font: 'inherit', textDecoration: 'underline' }}
                title="下载原文件" onClick={() => downloadAttachment(session.id, a)}>{a.name}</button>
              <button className="attach-x" onClick={() => removeAttachment(a.path)} title="移除" aria-label={`移除 ${a.name}`}>×</button>
            </span>
          ))}
        </div>
      )}
      <div className="composer-top">
        <textarea
          ref={textareaRef}
          className="chat-input"
          aria-label="发消息"
          placeholder={session.object ? '对这项任务有什么问题？' : hero ? '描述你的想法，或拖入图片和文档' : isStreaming ? '可以先写下一条消息' : '发消息…'}
          value={task.text}
          onChange={(e) => { setRestored(false); setInput(joinTask(e.target.value, task.records)) }}
          onCompositionStart={() => { isComposingRef.current = true }}
          onCompositionEnd={() => { isComposingRef.current = false }}
          onBlur={() => { isComposingRef.current = false }}
          onKeyDown={handleKeyDown}
          onPaste={onPaste}
          rows={1}
          autoFocus={hero && window.matchMedia('(pointer: fine)').matches}
        />
      </div>
      <input ref={fileInputRef} type="file" multiple hidden
        onChange={(e) => { if (e.target.files) void doUpload(e.target.files); e.target.value = '' }} />
      <div className="composer-bar">
        {!session.object && <button type="button" className="composer-attach-btn sm-btn sm-btn--ghost" onClick={() => fileInputRef.current?.click()}
          disabled={isStreaming || uploading || !!retryFiles.length} aria-label="添加素材" title={`添加素材（图片或文档）。超过 ${maxMb}MB 的文件将先存为本地素材`}>
          <IconPlus size={19} /><span>素材</span>
        </button>}
        {!session.object && !taskSkill && !attachments.length && input.trim() && !isStreaming &&
          <button type="button" className="sm-btn sm-btn--ghost" disabled={uploading}
            onClick={() => setRouting(true)}>找任务</button>}
        {!session.object && !apiDirect && <BrushEntry onPick={addPrompt} />}
        <button type="button" className="chat-model sm-btn sm-btn--ghost" aria-haspopup="dialog" onClick={event => onModelSettings(event.currentTarget)}
          aria-label={model ? `选择模型，当前配置 ${model}` : '选择模型'} title={model ? `配置对话服务 · ${model}` : '选择模型'}>
          <span>{model.replace(/^[^/]+\//, '') || '选择模型'}</span><IconChevron size={14} />
        </button>
        {uploading && <span role="status" className="composer-hint">上传中…</span>}
        {!isStreaming && !uploading && <span className="composer-hint composer-shortcut">Shift + Enter 换行</span>}
        {isStreaming ? (
          <button type="button" className="send-btn chat-stop" onClick={onStop} disabled={stopping}
            aria-label={stopping ? '正在确认停止' : '停止生成'} title="停止生成"><IconStop size={16} /></button>
        ) : (
          <button type="button" className="send-btn" onClick={() => handleSend()} disabled={(!input.trim() && !attachments.length) || uploading || !!retryFiles.length || requirements.pending}
            aria-label="发送" title="发送"><IconArrowUp size={21} /></button>
        )}
      </div>
    </div>
  )

  // ---- 空态：居中欢迎页 ----
  if (isEmpty) {
    return (
      <div className="chat-page" inert={deleting}>
        <div className="chat-hero">
          <div className="chat-prompt-heading">
            <h1 className="chat-hero-title">{session.object ? '讨论这项任务' : '今天想创作什么？'}</h1>
            {!session.object&&account&&<p className="chat-owner">{account}{persona&&' · 共享画像 '+persona}</p>}
          </div>
          {session.object&&<ChatObjectCard object={session.object} account={account}
            locations={discussionLocations} busy={false} detach={()=>onDetach(input)}/>}
          {inputBox(true)}
          {!session.object && <div className="suggestions" role="group" aria-label="选择示例填入草稿">
            {SUGGESTIONS.filter(item => !apiDirect || item.direct).map(({ title, prompt, icon: Icon }) => (
              <button key={title} type="button" className="sm-btn suggestion-card" title={`填入草稿 · ${prompt}`}
                onClick={() => addPrompt(prompt)}>
                <Icon size={17} />{title}
              </button>
            ))}
          </div>}
          {session.object&&!apiDirect&&<div className="suggestions chat-object-starters" role="group" aria-label="填入讨论问题">
            {(session.object.ref.kind === 'manuscript' ? [
              TASK_STARTERS[0],
              { title: '拟一个新标题', prompt: '请改稿，只拟一个新标题，用“建议标题：”开头。' },
              session.object.ref.location && !session.object.ref.location.startsWith('p:')
                ? { title: '说明画面', prompt: '请针对所选位置提出改进建议。画面内容是' }
                : { title: session.object.ref.location ? '改这段' : '精修改稿',
                  prompt: '请改好一处文字。第一行用“原句：”标明唯一的原句，下一行用“改为：”给出新写法。' },
            ] : TASK_STARTERS).map(item=><button key={item.title} type="button" className="sm-btn suggestion-card"
              title={item.prompt} onClick={()=>addPrompt(item.prompt)}>{item.title}</button>)}
          </div>}
          {session.object && apiDirect && <p className="chat-hero-sub">请在模型设置中选择支持任务讨论的服务。</p>}
          {!session.object && apiDirect && <p className="chat-hero-sub">当前模型可分析文字和附件，未启用本机工具和自动发布。</p>}
        </div>
      </div>
    )
  }

  // ---- 对话态 ----
  const displayMessages: ChatMessage[] = [...session.messages]
  if (isStreaming) displayMessages.push({ role: 'assistant', turnId: session.pendingTurnId, content: stream!.content || '' })

  return (
    <div className="chat-page" inert={deleting}>
      {session.object?<ChatObjectCard object={session.object} account={account}
        locations={discussionLocations} busy={isStreaming || reviewPending} detach={()=>onDetach(input)}/>:
        <div className="chat-session-context" data-persona={!!persona}>
          <strong>{session.title || '对话'}</strong>
          <span title={account}>{[account,persona&&'共享画像 '+persona].filter(Boolean).join(' · ')}</span>
        </div>}
      <div className="chat-messages" ref={viewport} onScroll={trackPosition} role="region" aria-label="对话记录" tabIndex={0}>
        <div className="chat-thread" ref={thread}>
          {displayMessages.map((msg, i) => {
            const isLast = i === displayMessages.length - 1
            const live = isStreaming && isLast && msg.role === 'assistant'
            const isFinal = !live && i < session.messages.length
            // Earlier versions saved a serialized skill request in both fields. Keep the original for retries.
            const legacy = msg.role === 'user' && !msg.taskPresented && typeof msg.agentContent === 'string' &&
              msg.agentContent.match(/^请执行 \/[a-zA-Z0-9_-]+(?:。|，内容如下：)\n\n/)?.[0]
            const visible = legacy && msg.agentContent === legacy + msg.content
              ? { ...msg, content: readableTask(msg.content, Infinity) } : msg
            let actions: BubbleActions | undefined
            if (isFinal) {
              const copy = () => navigator.clipboard.writeText(visible.content)
              // 只允许对「最后一轮」重试，契合 OpenClaw append-only 模型（不改写历史）；已移除编辑
              const isLastFinal = i === session.messages.length - 1
              if (msg.role === 'user') {
                actions = {
                  onCopy: copy,
                  onRetry: isLastFinal && !msg.failedRetryTurnId
                    ? () => onResend(i, msg.content, msg.attachments, msg.agentContent)
                    : undefined,
                  canModify: !isStreaming,
                }
              } else {
                const pi = i - 1
                const prevUser = pi >= 0 && session.messages[pi]?.role === 'user' ? session.messages[pi] : null
                actions = {
                  onCopy: copy,
                  onRetry: (isLastFinal && prevUser && !msg.uncertain && !msg.failedRetryTurnId)
                    ? () => onResend(pi, prevUser.content, prevUser.attachments, prevUser.agentContent)
                    : undefined,
                  canModify: !isStreaming,
                }
              }
            }
            const previous = displayMessages[i - 1]
            const assigned = msg.role === 'user' && msg.agentContent?.match(/^请执行 \/([a-zA-Z0-9_-]+)(?:。|，内容如下：)\n\n/)?.[1]
            const unverified = !live && msg.role === 'assistant' && !msg.generationTurnId && previous?.role === 'user' &&
              generationIntent(previous.agentContent || previous.content) !== null
            const bubble = (draftOnly = false) => (
              <MessageBubble
                key={`${i}-${msg.role}`}
                draftOnly={draftOnly}
                message={visible}
                isStreaming={live}
                awaitingReview={live && awaitingReview}
                recoveryPending={live && !!stream?.recoveryNotice}
                stopping={live && stopping}
                thinking={live ? stream!.thinking : ''}
                activity={live ? stream!.activity : ''}
                stillWorking={live ? stream!.stillWorking : ''}
                actions={actions}
                record={msg.role === 'assistant' && msg.turnId && !msg.turnId.startsWith('question-reply-') &&
                  <ChatReceipt review={msg.stopReviewPending} onIndependent={() => onDetach('')}
                    key={JSON.stringify([scope, session.id, msg.turnId, live])} session={session.id} turn={msg.turnId} />}
              />
            )
            return (
              <div key={`${i}-${msg.role}`} data-discussion={session.object && msg.turnId}
                tabIndex={session.object && msg.turnId ? -1 : undefined}>
                {assigned && <p className="chat-skill-used">使用技能 · <TaskName skill={assigned} /></p>}
                {!live && msg.role === 'assistant' && msg.generationTurnId
                  ? <ChatChecks key={msg.generationTurnId} turn={msg.generationTurnId} session={session.id}
                    reply={msg.content}>{bubble}</ChatChecks>
                  : bubble(unverified)}
                {msg.failedRetryTurnId && <ChatReceipt label="查回未完成的重试"
                  key={JSON.stringify([scope, session.id, msg.failedRetryTurnId])} session={session.id} turn={msg.failedRetryTurnId} />}
                {unverified && <p className="chat-draft-state">没有匹配的交稿记录，无法确认已满足原要求。请核对后再发起新任务。</p>}
                {msg.role === 'user' && msg.content.includes('【取材:') && <ChatFragmentActions text={msg.content} />}
                {msg.role === 'user' && msg.attachments?.some(file => file.name && file.id) && (
                  <details className="thinking-block">
                    <summary><IconChevron size={14} />原会话附件（{msg.attachments.length}）</summary>
                    {msg.attachments.map(file => file.name && file.id && <button key={file.id} type="button"
                      className="sm-btn sm-btn--ghost" onClick={() => downloadAttachment(session.id, file)}>
                      下载 {file.name.split(/[\\/]/).at(-1)}
                    </button>)}
                  </details>
                )}
                {!live&&!reviewPending&&session.object&&msg.role==='assistant'&&!msg.uncertain&&msg.turnId&&<div className="chat-discussion-actions">
                  {msg.content && session.object.ref.kind === 'manuscript' &&
                    <ChatEditorial key={'edit-' + msg.turnId} account={account} title={session.object.title}
                      discussion={{ sessionId: session.id, turnId: msg.turnId, objectRef: session.object.ref }} />}
                  {msg.content&&<DiscussionIdea key={msg.turnId} account={account} object={session.object}
                    sessionId={session.id} turnId={msg.turnId} reply={msg.content} question={previous?.content}/>}
                  <details className="thinking-block">
                    <summary>关联记录</summary>
                    <p>{session.object.ref.id} · 对话轮次 {msg.turnId}</p>
                  </details>
                </div>}
                {!live && !reviewPending && msg.questions && (
                  <QuestionCards questions={msg.questions} onDone={onQuestionAnswered} onClosed={onQuestionClosed} />
                )}
              </div>
            )
          })}
          {isStreaming && (stream!.questions?.length ?? 0) > 0 && (
            <div inert={stopping || !!stream?.recoveryNotice}>
              <QuestionCards questions={stream!.questions || []} onDone={onQuestionAnswered} onClosed={onQuestionClosed} />
            </div>
          )}
        </div>
      </div>

      <div className="chat-input-area">
        <div className="chat-input-inner">
          {stopping && <div className="chat-pending" role="status">
            正在取消本轮，等待确认。此前的回复和记录仍可查看。
          </div>}
          {questions>0&&(showJump || questions>1)&&!stream?.recoveryNotice&&!stopping&&<div className="chat-pending sm-actions">
            <span role="status">{questions} 组问题待回答</span>
            <button type="button" className="sm-btn sm-btn--ghost" onClick={jumpToQuestion}>查看待回答问题 <IconChevron size={14}/></button>
          </div>}
          {showJump && !questions && <button type="button" className="chat-jump sm-btn" onClick={jumpToLatest}>
            <IconArrowUp size={17} />回到最新消息
          </button>}
          {stream?.recoveryNotice && <div className="chat-recovery sm-actions">
            <div role="status"><strong>恢复当前对话</strong><p>{stream.recoveryNotice}</p></div>
            <button type="button" className="sm-btn" disabled={stream.recoveryNotice === '正在查回本轮结果…'} onClick={onRecover}>
              查回本轮结果
            </button>
          </div>}
          {reviewPending ? <div className="chat-pending" role="status">
            此对话暂时只读。请先核对停止结果。
            {input&&<details><summary>查看保留的输入草稿</summary><p>{readableTask(input, count)}</p></details>}
          </div> : inputBox(false)}
        </div>
      </div>
    </div>
  )
}
