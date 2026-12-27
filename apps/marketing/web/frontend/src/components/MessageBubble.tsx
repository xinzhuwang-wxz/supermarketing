// Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
import { useEffect, useMemo, useState } from 'react'
import type { ChatMessage } from '../lib/store'
import { renderMarkdown } from '../lib/sanitize'
import { linkifyOutputs, externalizeMediaLinks } from '../lib/linkifyOutputs'
import { IconCopy, IconCheck, IconRetry, IconChevron } from './icons'
import { extractArtifacts } from '../lib/artifacts'
import ArtifactGallery from './ArtifactGallery'

export interface BubbleActions {
  onCopy: () => Promise<void>
  onRetry?: () => void    // 仅最后一轮可用（append-only：不改写历史）
  canModify: boolean      // 流式中禁用 retry
}

interface MessageBubbleProps {
  message: ChatMessage
  isStreaming?: boolean
  draftOnly?: boolean
  awaitingReview?: boolean
  recoveryPending?: boolean
  stopping?: boolean
  thinking?: string
  activity?: string
  stillWorking?: string   // 防呆心跳提示（未卡住）；仅流式时的独立提示，不替代思考/活动
  record?: React.ReactNode
  actions?: BubbleActions
}

function ActionBar({ actions, draftOnly }: { actions: BubbleActions; draftOnly?: boolean }) {
  const [copyFeedback, setCopyFeedback] = useState<'copied' | 'failed' | null>(null)
  useEffect(() => {
    if (!copyFeedback) return
    const timer = setTimeout(() => setCopyFeedback(null), copyFeedback === 'failed' ? 3000 : 1200)
    return () => clearTimeout(timer)
  }, [copyFeedback])
  const copy = async () => {
    setCopyFeedback(null)
    try {
      await actions.onCopy()
      setCopyFeedback('copied')
    } catch {
      setCopyFeedback('failed')
    }
  }
  return (
    <div className="msg-actions">
      <button className="msg-action" onClick={copy} disabled={draftOnly} title={draftOnly ? '请先完成交稿检查' : '复制'}>
        {copyFeedback === 'copied' ? <IconCheck size={14} /> : <IconCopy size={14} />}
        <span aria-live="polite">{copyFeedback === 'copied' ? '已复制' : copyFeedback === 'failed' ? '复制失败' : '复制'}</span>
      </button>
      {actions.onRetry && actions.canModify && (
        <button className="msg-action" onClick={actions.onRetry} title="重新生成"><IconRetry size={14} /><span>重试</span></button>
      )}
    </div>
  )
}

const toolNames = new Map([
  ['search', '搜索资料'], ['web_search', '搜索网页'], ['web_fetch', '读取网页'], ['read', '读取文件'],
  ['read_file', '读取文件'], ['write', '写入文件'], ['write_file', '写入文件'], ['edit', '修改文件'],
  ['bash', '执行本机操作'], ['shell', '执行本机操作'], ['ask_user', '征求意见'], ['imagegen', '生成图片'],
])
const toolStates = new Map([['running', '进行中'], ['failed', '未完成'], ['completed', '已完成'], ['结果未确认', '结果待核对']])

function activityLabel(value: string) {
  const tool = /^工具：(.+) (running|failed|completed|结果未确认)$/.exec(value)
  if (!tool) return value
  return (toolNames.get(tool[1].toLowerCase()) ?? '工具操作') + ' · ' + toolStates.get(tool[2])
}

function ProcessingDetails({ title,text }:{ title:string;text:string }) {
  const [open,setOpen]=useState(false)
  return <details className="thinking-block" onToggle={event=>setOpen(event.currentTarget.open)}>
    <summary><IconChevron size={14}/>{title}</summary>
    {open&&<div className="thinking-text">{text}</div>}
  </details>
}

export default function MessageBubble({ message, draftOnly, isStreaming, awaitingReview, recoveryPending, stopping, thinking, activity,
  stillWorking, actions, record }: MessageBubbleProps) {
  const deferMedia = Boolean(draftOnly || (isStreaming && !awaitingReview))
  const rendered = useMemo(() => {
    if (message.role === 'user') return { html: '', artifacts: [], archives: [] }
    // 助手正文里裸露的产物路径先转成前端可用链接（文件直开、图片内联、目录跳内容库）。
    // 生成中先等路径完整，等待确认时预览已经生成，应和确认卡一同提供。
    const body = deferMedia ? message.content : linkifyOutputs(message.content)
    const html = externalizeMediaLinks(renderMarkdown(body, deferMedia))
    return deferMedia ? { html, artifacts: [], archives: [] } : extractArtifacts(html)
  }, [message.content, message.role, deferMedia])

  // ---- 用户消息 ----
  if (message.role === 'user') {
    // Attachment-only turns are intentionally invisible; the structured refs
    // remain in session state for retry but never leak paths into the chat UI.
    if (!message.content.trim()) return null
    return (
      <div className="message-row user">
        <div className="msg-col user">
          <div className="message-bubble user">{message.content}</div>
          {actions && <ActionBar actions={actions} />}
        </div>
      </div>
    )
  }

  // ---- 助手消息 ----
  // Keep the live status near the reply and completed activity with the response actions.
  const effThinking = isStreaming ? (thinking || '') : (message.thinking || '')
  const liveActivity = isStreaming ? (activity || '') : ''
  const liveHint = isStreaming ? (stillWorking || '') : ''   // 防呆「未卡住」提示，附着显示、不顶掉真实状态
  const doneSteps = !isStreaming ? (message.activity || '') : ''

  const tool = /^工具：(.+) (running|failed|completed|结果未确认)$/.exec(liveActivity)
  const task = tool && toolNames.get(tool[1].toLowerCase())
  const liveStatus = stopping ? '正在确认本轮是否已停止…'
    : recoveryPending ? '本轮结果待恢复'
      : awaitingReview ? '等待你回答'
        : liveActivity.includes('连接中断') && !liveActivity.includes('已找回') ? '连接中断，正在恢复…'
          : /接回|续接/.test(liveActivity) ? '正在恢复上次结果…'
            : /等待|排队/.test(liveActivity) ? '等待上一项任务完成…'
              : tool?.[2] === 'running' ? (task ? '正在' + task + '…' : '正在处理任务…')
                : tool?.[2] === 'failed' ? (task || '工具操作') + '未完成，请核对处理详情'
                  : tool?.[2] === '结果未确认' ? (task || '工具操作') + '结果待确认'
                    : message.content ? '正在生成回复…'
                      : effThinking || liveActivity.includes('思考') ? '正在思考…' : '正在处理…'
  const details = isStreaming ? [activityLabel(liveActivity), liveHint].filter(Boolean).join('\n')
    : doneSteps.split('\n').map(activityLabel).join('\n')
  const livePanel = (effThinking || details) ? (
    <div className="live-panel chat-event-log">
      {details&&<ProcessingDetails key="activity" title="查看处理详情" text={details}/>}
      {effThinking&&<ProcessingDetails key="thinking" title="查看思考过程" text={effThinking}/>}
    </div>
  ) : null

  return (
    <div className="message-row assistant">
      <div className="msg-col assistant">
        <div className="message-bubble assistant">
          {isStreaming&&<div role="status" className="live-activity">
            {!awaitingReview&&!recoveryPending&&!stopping&&<span className="live-pulse"/>}
            <span key={liveStatus}>{liveStatus}</span>
          </div>}
          {message.content && (draftOnly ? <div className="chat-draft-body">{message.content}</div>
            : <div dangerouslySetInnerHTML={{ __html: rendered.html }} />)}
          {!deferMedia && (rendered.artifacts.length > 0 || rendered.archives.length > 0) && (
            <ArtifactGallery artifacts={rendered.artifacts} archives={rendered.archives} />
          )}
        </div>
        <div className="chat-turn-tools">
          {actions && !isStreaming && <ActionBar actions={actions} draftOnly={draftOnly} />}
          {livePanel}
          {record}
        </div>
      </div>
    </div>
  )
}
