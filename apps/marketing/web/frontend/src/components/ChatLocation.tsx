import { useEffect, useRef, useState } from 'react'
import { mediaUrl, onAccountBindingChange, onAccountSelectionChange, request } from '../lib/api'
import { locationLabel, openDiscussion, type ChatObject } from '../lib/chatObject'
import { IdeaDialog } from './IdeaDraft'
import './ChatLocation.css'

type Choices = { paragraphs: { key: string; text: string }[]; mediaCount: number }
type Media = { key: string; number: number; path: string; width: number; height: number; kind: 'image' | 'video'; durationMs?: number }
const url = '/api/chat/editorial/locations'
const post = (object: ChatObject, signal: AbortSignal) => ({
  method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(object.ref), signal,
})

export default function ChatLocation({ target, disabled, account, selected, previous = [] }: {
  target: (signal: AbortSignal) => Promise<ChatObject>
  disabled: boolean
  account: string
  selected?: string
  previous?: string[]
}) {
  const [open, setOpen] = useState(false)
  const [object, setObject] = useState<ChatObject>()
  const [choices, setChoices] = useState<Choices>()
  const [key, setKey] = useState('')
  const [media, setMedia] = useState<Media>()
  const [ready, setReady] = useState(false)
  const [bounds, setBounds] = useState<number[]>([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const current = useRef<AbortController | null>(null)
  const video = useRef<HTMLVideoElement>(null)
  const paragraph = choices?.paragraphs.find(row => row.key === key)
  const duration = media?.durationMs || 0
  const [x, y, width, height] = bounds
  const valid = bounds.every(n => Number.isSafeInteger(n) && n >= 0) &&
    (media?.kind === 'video' ? x < y && y <= duration : width > 0 && height > 0 && x + width <= 100 && y + height <= 100)
  const location = paragraph?.key || (media && valid && ready ? media.key + ':' + bounds.join(':') : '')

  function close() {
    current.current?.abort()
    setOpen(false)
    setChoices(undefined)
    setObject(undefined)
    setMedia(undefined)
  }

  useEffect(() => {
    if (!open) return
    if (disabled) { close(); return }
    const selection = onAccountSelectionChange(close)
    const binding = onAccountBindingChange(close)
    return () => { selection(); binding(); current.current?.abort() }
  }, [open, disabled])

  async function load(value?: string) {
    current.current?.abort()
    const controller = new AbortController()
    const { signal } = controller
    current.current = controller
    setOpen(true)
    setError('')
    setReady(false)
    setMedia(undefined)
    setBusy(true)
    setKey(value ?? '')
    try {
      const owner = object ?? await target(signal)
      if (signal.aborted) return
      setObject(owner)
      const selection = value ?? selected
      let available = choices
      if (!value) {
        const result = await request<Choices>(url, post(owner, signal))
        if (signal.aborted) return
        setChoices(result)
        available = result
      }
      if (!selection) return
      if (selection.startsWith('p:')) {
        if (!available?.paragraphs.some(row => row.key === selection)) {
          throw Error('原选段已变化，请重新核对。')
        }
        setKey(selection)
        return
      }
      const index = selection.split(':')[1]
      setKey('m:' + index)
      const info = await request<Media>(url + '?media=' + encodeURIComponent(index), post(owner, signal))
      if (signal.aborted) return
      if (!selection.startsWith('m:') && !selection.startsWith(info.key + ':')) {
        throw Error('原媒体已变化，请回到稿件重新核对。')
      }
      setBounds(selection.startsWith(info.key + ':') ? selection.split(':').slice(3).map(Number)
        : info.kind === 'image' ? [0, 0, 100, 100] : [0, info.durationMs || 0])
      setMedia(info)
    } catch (cause) {
      if (!signal.aborted) setError(cause instanceof Error ? cause.message : '无法读取稿件位置')
    } finally {
      if (!signal.aborted) setBusy(false)
    }
  }

  function change(index: number, n: number) {
    setBounds(bounds.map((value, i) => i === index ? n : value))
  }
  function choose(position?: string) {
    if (!object || busy || disabled) return
    close()
    openDiscussion(object, position)
  }
  const failed = () => { setReady(false); setError('本机无法预览这份媒体，请核对格式与读取权限。') }

  return <>
    <button type="button" className="sm-btn sm-btn--ghost" aria-haspopup="dialog" disabled={disabled}
      onClick={() => load()}>{selected ? '查看或更换引用位置' : '选择稿件位置'}</button>
    {open && <IdeaDialog title="选择稿件位置" busy={false} close={close}>
      <div className="chat-location">
        <p>{account}</p>
        {object && <strong>{object.title} · v{object.ref.revision}</strong>}
        {choices && <>
          {previous.length > 0 && <label>本版讨论位置
            <select className="sm-field" value={previous.includes(location) ? location : ''}
              onChange={event => load(event.target.value)}>
              <option disabled value="">选择已有讨论</option>
              {previous.map(point => <option key={point} value={point}>{locationLabel(point)}</option>)}
            </select>
          </label>}
          <label>正文或媒体
            <select className="sm-field" value={key} onChange={event => load(event.target.value)}>
              <option disabled value="">请选择</option>
              {choices.paragraphs.map((row, i) => <option key={row.key} value={row.key}>
                第 {i + 1} 段 · {row.text.slice(0, 34)}
              </option>)}
              {Array.from({ length: choices.mediaCount }, (_, i) =>
                <option key={i} value={'m:' + (i + 1)}>媒体 {i + 1}</option>)}
            </select>
          </label>
          {paragraph && <pre>{paragraph.text}</pre>}
          {media && <>
            {media.kind === 'image' ? <div className="chat-location-image">
              <img alt={'本稿图片 ' + media.number} src={mediaUrl(media.path)} onLoad={() => setReady(true)} onError={failed} />
              {valid && <span style={{ left: x + '%', top: y + '%', width: width + '%', height: height + '%' }} />}
            </div> : <video controls ref={video} src={mediaUrl(media.path)} onLoadedMetadata={(event) => {
              if (valid) event.currentTarget.currentTime = x / 1000
              setReady(true)
            }}
            onError={failed} />}
            <div className="chat-location-grid">
              {(duration ? ['开始（秒）', '结束（秒）'] : ['左边距 %', '上边距 %', '宽度 %', '高度 %']).map((name, i) =>
                <label key={name}>{name}
                  <input className="sm-field" type="number" min={0} max={duration ? duration / 1000 : 100}
                    step={duration ? 0.001 : 1} value={Number.isNaN(bounds[i]) ? '' : bounds[i] / (duration ? 1000 : 1)}
                    onChange={event => change(i, duration ? Math.round(event.target.valueAsNumber * 1000) : event.target.valueAsNumber)} />
                  {!!duration && <button type="button" className="sm-btn" onClick={() =>
                    change(i, Math.round((video.current?.currentTime ?? 0) * 1000))}>用当前时间</button>}
                </label>)}
            </div>
            {!valid && <p role="alert">{duration ? '请在视频时长内选择有效的起止时间。' : '请在图片范围内设置非空区域。'}</p>}
          </>}
          {duration > 0 && valid && ready && <button type="button" className="sm-btn"
            onClick={() => {
              if (!video.current) return
              video.current.pause()
              video.current.currentTime = x / 1000
            }}>定位到片段起点</button>}
          {location && <strong>{locationLabel(location)}</strong>}
          <p>对话只读任务摘要{media ? '和媒体位置、尺寸，原文件留在本机。请在问题里说明画面。' : '和所选段落。长段按 1600 字分段。'}
            每个位置单独讨论，原对话和草稿保留。</p>
        </>}
        {busy && <p role="status">正在核对稿件版本和读取权限…</p>}
        {error && <p role="alert">{error}</p>}
        <footer>
          {selected && <button type="button" className="sm-btn" disabled={busy || !object} onClick={() => choose()}>返回默认讨论</button>}
          <button type="button" className="sm-btn sm-btn--primary" disabled={busy || !location || !!error}
            onClick={() => choose(location)}>
            {previous.includes(location) ? '回到原讨论' : '引用此处讨论'}
          </button>
        </footer>
      </div>
    </IdeaDialog>}
  </>
}
