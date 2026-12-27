import { renderMarkdown } from '../lib/sanitize'

/** Shorten only a standalone source line, never the saved text or ordinary prose. */
export function renderArticleText(text: string) {
  const html = renderMarkdown(text, true)
  if (!html.includes('<a ')) return html
  const template = document.createElement('template')
  template.innerHTML = html
  for (const link of template.content.querySelectorAll<HTMLAnchorElement>('a[href]')) {
    const href = link.getAttribute('href')!
    link.removeAttribute('ping')
    link.removeAttribute('referrerpolicy')
    link.rel = 'noopener noreferrer'
    let url: URL
    try { url = new URL(href, location.href) } catch { continue }
    if (!/^https?:$/.test(url.protocol) || url.username || url.password) {
      link.removeAttribute('href')
      continue
    }
    if (url.origin !== location.origin) link.target = '_blank'
    const prefix = link.previousSibling
    if (prefix?.nodeType === Node.TEXT_NODE && /(?:^|\n)查看原文\s*·\s*$/.test(prefix.textContent ?? '') &&
        link.textContent === href && (!link.nextSibling || link.nextSibling.nodeName === 'BR')) {
      prefix.textContent = prefix.textContent!.replace(/查看原文\s*·\s*$/, '')
      link.textContent = '查看原文 · ' + url.host
    }
  }
  return template.innerHTML
}

/** Measure the same wrapped lines as the editor. Textarea values normalize CRLF. */
export function focusArticleBody(pane: HTMLElement, paragraph: number) {
  const field = pane.querySelector<HTMLTextAreaElement>('.ms-body')
  if (!field) return
  const text = field.value.trimStart()
  const separator = paragraph > 1 ? Array.from(text.matchAll(/\n(?:[ \t]*\n)+/g))[paragraph - 2] : undefined
  field.focus({ preventScroll: true })
  if (!separator) {
    pane.scrollIntoView({ block: 'start' })
    return
  }
  const offset = field.value.length - text.length + separator.index + separator[0].length
  field.setSelectionRange(offset, offset)
  field.scrollIntoView({ block: 'start' })
  const marker = field.cloneNode() as HTMLTextAreaElement
  marker.value = field.value.slice(0, offset) + '行'
  marker.style.cssText = 'position:absolute;visibility:hidden;min-height:0;width:' + field.clientWidth + 'px'
  field.after(marker)
  const delta = marker.scrollHeight - parseFloat(getComputedStyle(field).lineHeight)
  marker.remove()
  const scroll = field.scrollHeight > field.clientHeight + 1 ? field
    : pane.scrollHeight > pane.clientHeight ? pane : pane.closest('.ms-studio')
  if (scroll) scroll.scrollTop += delta
}
