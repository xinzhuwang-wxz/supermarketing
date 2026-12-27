import { useState } from 'react'
import { request } from '../lib/api'

type MediaTool = { state: 'ready' | 'missing' | 'error'; version: string | null }
type MediaCapabilities = {
  state: 'ready' | 'limited' | 'unavailable'
  source: 'configured' | 'system'
  tools: { ffmpeg: MediaTool; ffprobe: MediaTool }
  framehash: boolean | null
  missingFilters: string[] | null
}

const toolStatus = { ready: '可用', missing: '未找到', error: '无法运行' }
const capabilityStatus = { ready: '可用', limited: '部分能力可用', unavailable: '不可用' }

export default function CaptureMediaDiagnostics() {
  const [capabilities, setCapabilities] = useState<MediaCapabilities | null>(null)
  const [checking, setChecking] = useState(false)
  const [failed, setFailed] = useState(false)

  async function check() {
    setChecking(true)
    setFailed(false)
    setCapabilities(null)
    try {
      setCapabilities(await request<MediaCapabilities>('/api/capture/media-capabilities'))
    } catch {
      setFailed(true)
    } finally {
      setChecking(false)
    }
  }

  const videoReady = capabilities?.tools.ffmpeg.state === 'ready'
    && capabilities.tools.ffprobe.state === 'ready' && capabilities.framehash === true
  return <div className="capture-diagnostics" aria-busy={checking}>
    <button type="button" className="sm-btn sm-btn--ghost" onClick={() => void check()} disabled={checking}>
      {checking?'正在检查…':'检查视频验收条件'}
    </button>
    {failed&&<p role="alert">暂时无法核对视频验收条件，请重试。</p>}
    {capabilities&&<div role="status">
      <p>{videoReady?'可以验收视频。':'本机暂时无法验收视频，请联系管理员核对媒体工具后重试。'}</p>
      <p>{capabilities.missingFilters===null?'字幕制作能力待核对。':
        capabilities.missingFilters.length?'部分字幕或文字制作功能不可用。':'可以制作字幕和文字。'}</p>
      <details><summary>查看检查结果</summary>
        <p>{capabilityStatus[capabilities.state]}</p>
        {Object.entries(capabilities.tools).map(([name,tool])=><p key={name}>{name} · {toolStatus[tool.state]}</p>)}
        <p>视频逐帧校验 · {capabilities.framehash===null?'待确认':capabilities.framehash?'可用':'缺失'}</p>
        {!!capabilities.missingFilters?.length&&<p>缺少滤镜 {capabilities.missingFilters.join('、')}</p>}
      </details>
    </div>}
  </div>
}
