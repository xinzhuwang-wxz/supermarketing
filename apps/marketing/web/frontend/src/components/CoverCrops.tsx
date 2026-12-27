import { useEffect, useRef, useState } from 'react'
import { mediaUrl } from '../lib/api'
import { drawCoverCrops } from '../lib/coverCrops'
import './ManuscriptCover.css'

/** Downloads use the preview pixels and never change manuscript media. */
export default function CoverCrops({ path, label, downloadBanner = false }: { path: string; label: string; downloadBanner?: boolean }) {
  const banner = useRef<HTMLCanvasElement>(null)
  const square = useRef<HTMLCanvasElement>(null)
  const [result, setResult] = useState<{ path: string; href?: string }>()
  useEffect(() => {
    let active = true
    let href = ''
    const image = new Image()
    const fail = () => { if (active) setResult({ path }) }
    image.onload = () => {
      if (!active || !banner.current || !square.current) return
      try {
        drawCoverCrops(image, banner.current, square.current)
        square.current.toBlob((blob) => {
          if (!active) return
          if (!blob) return fail()
          href = URL.createObjectURL(blob)
          setResult({ path, href })
        }, 'image/png')
      } catch {
        fail()
      }
    }
    image.onerror = fail
    image.src = mediaUrl(path)
    return () => {
      active = false
      if (href) URL.revokeObjectURL(href)
    }
  }, [path])
  function saveBanner() {
    const canvas = banner.current
    if (!canvas) return
    const link = document.createElement('a')
    link.href = canvas.toDataURL('image/png')
    link.download = '公众号横幅-1880x800.png'
    link.click()
  }
  const ready = result?.path === path
  return <section className="mc-crops" aria-label={label + '裁切核对'}>
    <strong>{label}</strong>
    <div className="mc-crop-frames" hidden={!ready || !result?.href}>
      <div><canvas ref={banner} role="img" aria-label="公众号横幅 2.35 比 1" />横幅 · 2.35:1</div>
      <div><canvas ref={square} role="img" aria-label="居中分享图 1 比 1" />分享 · 1:1</div>
    </div>
    {!ready ? <span role="status">正在准备裁切预览…</span> : !result?.href ?
      <span role="alert">无法读取封面或导出方图，请检查原图。</span> :
      <div className="mc-crop-actions">
        <small>居中裁切，原图不变</small>
        {downloadBanner && <button type="button" className="sm-btn sm-btn--ghost" onClick={saveBanner}>下载横幅 1880×800</button>}
        <a download="公众号分享方图-800x800.png" href={result.href}>下载方图 800×800</a>
      </div>}
  </section>
}
