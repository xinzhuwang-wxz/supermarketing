import { useEffect, useRef, useState } from 'react'
import { request } from '../lib/api'
import type { Variant } from '../lib/manuscripts'

type Link = { id: string; qr: string; url: string; seconds: number }
const button = 'sm-btn'
async function closeLink(id: string) {
  const result = await request<{ closed: boolean }>('/api/manuscripts/phone/' + id, { method:'DELETE', keepalive:true })
  if (!result.closed) throw Error('未确认关闭')
}

/** Reserve the cancellation ID before POST, independently of the secret QR URL. */
function openHandoff(source: string, variant: Pick<Variant, 'id' | 'revision'>) {
  const operationId = crypto.randomUUID().replaceAll('-', '')
  let closing: Promise<void> | undefined
  const close = () => closing ??= closeLink(operationId).catch((error) => {
    closing = undefined
    throw error
  })
  const ready = request<Link>('/api/manuscripts/' + source + '/variants/' + variant.id + '/phone', {
    method:'POST', headers:{ 'Content-Type':'application/json' },
    body: JSON.stringify({ revision:variant.revision, confirmed:true, operationId }),
  }).then(async (link) => {
    if (link.id !== operationId) {
      if (/^[a-f0-9]{32}$/.test(link.id)) await closeLink(link.id)
      throw Error('手机交接结果与本次稿件不符，请重新核对')
    }
    return link
  })
  return { ready, close }
}

export default function PhoneHandoff({ source, variant }: { source: string; variant: Variant }) {
  const [link,setLink] = useState<Link & { expires: number }>()
  const [remaining,setRemaining] = useState(0)
  const [notice,setNotice] = useState('')
  const [busy,setBusy] = useState(false)
  const [uncertain,setUncertain] = useState(false)
  const current = useRef<ReturnType<typeof openHandoff> | undefined>(undefined)

  useEffect(() => {
    const leave = () => {
      const previous = current.current
      current.current = undefined
      setLink(undefined)
      setBusy(false)
      setUncertain(false)
      if (previous) void previous.close().catch(() => {
        // The process-owned expiry timer still revokes an unreachable listener.
      })
    }
    window.addEventListener('pagehide', leave)
    return () => { window.removeEventListener('pagehide', leave); leave() }
  }, [source, variant.id, variant.revision])

  useEffect(() => {
    if (!link) return
    const tick = () => {
      const left = Math.max(0, Math.ceil((link.expires - Date.now()) / 1000))
      setRemaining(left)
      if (left) return
      current.current = undefined
      setLink(undefined)
      setUncertain(false)
      setBusy(false)
      setNotice('手机交接已到期。')
    }
    const timer = window.setInterval(tick, 1000)
    document.addEventListener('visibilitychange', tick)
    return () => {
      window.clearInterval(timer)
      document.removeEventListener('visibilitychange', tick)
    }
  },[link])

  async function revoke(message = '链接已关闭') {
    const intent = current.current
    if (!intent) return
    setBusy(true)
    try {
      await intent.close()
      if (current.current !== intent) return
      current.current = undefined
      setLink(undefined)
      setUncertain(false)
      setNotice(message)
    } catch {
      if (current.current !== intent) return
      setUncertain(true)
      setNotice('未确认关闭，请重试或等待到期。')
    } finally { if (!current.current || current.current === intent) setBusy(false) }
  }

  async function start() {
    if (busy || current.current) return
    setBusy(true)
    setNotice('')
    const intent = openHandoff(source, variant)
    current.current = intent
    try {
      const result = await intent.ready
      if (current.current !== intent) {
        await intent.close()
        return
      }
      setRemaining(result.seconds)
      setLink({ ...result, expires: Date.now() + result.seconds * 1000 })
      setBusy(false)
    } catch (error) {
      if (current.current === intent) await revoke(error instanceof Error ? error.message : '生成失败，仍可使用交接包。')
    }
  }
  const mediaCount = Array.isArray(variant.media) && variant.media.every(file => typeof file === 'string' && file.trim())
    ? variant.media.length : null
  const video = variant.format === 'video' && mediaCount !== null && mediaCount > 0
  return <details className="ms-phone">
    <summary>扫码交给手机{video && ' · 播放或保存成片'}</summary>
    <p>当前交接 v{variant.revision} · {mediaCount === null ? '素材数量待核对' : mediaCount + ' 项素材'}。链接有效 10 分钟，离开编辑页即关闭。持码人可以读取文案和附件，传输未加密，请仅在可信 Wi-Fi 下使用。</p>
    {video && <p>请在有效期内保存成片。大文件也可在下方下载交接包。</p>}
    {uncertain ? <button className={button} disabled={busy} onClick={() => revoke()}>重试关闭原链接</button> : !link ? <button className={button} disabled={busy} onClick={start}>{busy?'生成中…':'确认在可信网络生成二维码'}</button> :
      <div className="ms-phone-code">
        <time role="timer">剩余 {Math.floor(remaining / 60)}:{String(remaining % 60).padStart(2, '0')}</time>
        <img width={208} height={208} src={link.qr} alt="手机交接二维码" />
        <div className="ms-row">
          <button className={button} disabled={busy} onClick={async()=>{
            try { await navigator.clipboard.writeText(link.url);setNotice('已复制临时链接') }
            catch { setNotice('复制失败，请直接扫码。') }
          }}>复制临时链接</button>
          <button className={button} disabled={busy} onClick={() => revoke()}>关闭链接</button>
        </div></div>}
    {notice && <p role="status">{notice}</p>}
  </details>
}
