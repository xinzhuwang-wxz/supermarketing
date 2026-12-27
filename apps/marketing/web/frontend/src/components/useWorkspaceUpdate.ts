import { useCallback, useEffect, useRef, useState } from 'react'
import { canLeave } from '../lib/pageNavigation'

/** Compare only Vite's single hashed entry in this installation's asset directory. */
function entry(root: ParentNode, home: URL) {
  const scripts = root.querySelectorAll('script[type="module"][src]')
  if (scripts.length !== 1 || root.querySelector('base') ||
    root.querySelector('title')?.textContent?.trim() !== 'SuperMarketing' && root !== document ||
    !root.querySelector('div#root')) return
  const src = scripts[0].getAttribute('src')
  if (!src) return
  const url = new URL(src, home)
  const assets = new URL('assets/', home)
  if (url.origin !== home.origin || url.username || url.password || url.search || url.hash ||
    !url.pathname.startsWith(assets.pathname) || !/^index-[\w-]{6,64}\.js$/.test(url.pathname.slice(assets.pathname.length))) return
  return url.href
}

function installation() {
  if (!import.meta.env.PROD || !/^https?:$/.test(location.protocol) || !/\/(?:index\.html)?$/.test(location.pathname)) return
  const home = new URL('./', location.href)
  const current = entry(document, home)
  if (current) return { home, current }
}

export function useWorkspaceUpdate() {
  const [site] = useState(installation)
  const [available, setAvailable] = useState('')
  const [message, setMessage] = useState('')
  const [checking, setChecking] = useState(false)
  const pending = useRef<AbortController | null>(null)
  const dismissed = useRef('')

  const check = useCallback(async (manual: boolean) => {
    if (!site || pending.current) return
    const controller = new AbortController()
    pending.current = controller
    if (manual) { setChecking(true); setMessage('') }
    try {
      const response = await fetch(site.home, {
        cache: 'no-store', mode: 'same-origin', redirect: 'error', referrerPolicy: 'no-referrer', signal: controller.signal,
      })
      if (response.status !== 200 || response.url !== site.home.href ||
        !/^text\/html(?:;|$)/i.test(response.headers.get('content-type') ?? '')) throw Error()
      // Template contents stay detached and inert. Never load scripts or assets from the response.
      const template = document.createElement('template')
      template.innerHTML = await response.text()
      const next = entry(template.content, site.home)
      if (!next) throw Error()
      if (controller.signal.aborted) return
      const changed = next !== site.current
      setAvailable(changed && (manual || next !== dismissed.current) ? next : '')
      if (manual) setMessage(changed ? '发现新版，关闭设置后可刷新' : '工作台已是最新版')
    } catch {
      if (manual && !controller.signal.aborted) setMessage('未能核对版本，请稍后重试')
    } finally {
      if (manual && !controller.signal.aborted) setChecking(false)
      if (pending.current === controller) pending.current = null
    }
  }, [site])

  useEffect(() => {
    if (!site) return
    function focus() {
      if (document.visibilityState === 'visible' && !document.querySelector('dialog[open], [aria-modal="true"], .overlay')) {
        void check(false)
      }
    }
    window.addEventListener('focus', focus)
    return () => { window.removeEventListener('focus', focus); pending.current?.abort() }
  }, [site, check])

  return {
    enabled: !!site, available, checking, message,
    check: () => check(true),
    later() { dismissed.current = available; setAvailable(''); setMessage('') },
    reload() { if (canLeave(window.location.hash)) window.location.reload() },
  }
}
